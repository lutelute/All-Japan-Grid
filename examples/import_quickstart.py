#!/usr/bin/env python3
"""Load a Japanese synchronous island into your own tools in ~1 line (Pillar 2: interop).

The canonical network (``docs/data/built/all.json``) is published in two
standard exchange formats, CIM/CGMES 2.4.15 and MATPOWER, for its four
synchronous islands: ``okinawa`` (60 Hz), ``hokkaido`` (50 Hz), ``east``
(50 Hz) and ``west`` (60 Hz). This script loads one island from each format
into pandapower and runs an AC power flow, to prove the files load and solve.

    PYTHONPATH=. python3 examples/import_quickstart.py            # okinawa
    PYTHONPATH=. python3 examples/import_quickstart.py hokkaido

──────────────────────────────────────────────────────────────────────────────
One-line recipes (copy/paste into your own code)
──────────────────────────────────────────────────────────────────────────────

pandapower ← CGMES / CIM Level 2 (okinawa and the boundary set are tracked in
``dist/cim_canonical/``; write the others with ``ajgrid cim --regions east``):

    from pandapower.converter.cim.cim2pp.from_cim import from_cim
    net = from_cim(file_list=["dist/cim_canonical/okinawa_L2.zip",
                              "dist/cim_canonical/AllJapan_BD.zip"])

pandapower ← MATPOWER ``.mat`` (write the cases with ``ajgrid matpower``):

    from pandapower.converter.matpower.from_mpc import from_mpc
    net = from_mpc("dist/matpower_national/okinawa.mat", f_hz=60)

MATLAB / Octave MATPOWER (needs MATPOWER installed) — *not auto-tested here*:

    mpc = loadcase('okinawa.mat');   results = runpf(mpc);

PyPSA (``pip install pypsa``) via the PYPOWER bridge — *documented, see
docs/INTEROP.md; not auto-tested here because pypsa is an optional dep*:

    import pypsa
    from pandapower.converter.pypower.to_ppc import to_ppc
    n = pypsa.Network(); n.import_from_pypower_ppc(to_ppc(net))

See docs/INTEROP.md for the full matrix (PowSyBl, PSS/E, PowerFactory, etc.),
docs/CIM_PROFILE.md for the class mapping, and the caveat: this is a network
assembled from public data, with estimated loads, dispatch and per-class line
constants. Trends are meaningful; individual-asset operation is not.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import warnings

warnings.filterwarnings("ignore")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

ISLANDS = {"okinawa": 60, "hokkaido": 50, "east": 50, "west": 60}      # island -> Hz
CIM_DIR = os.path.join(ROOT, "dist", "cim_canonical")
MAT_DIR = os.path.join(ROOT, "dist", "matpower_national")
BOUNDARY = "AllJapan_BD.zip"


def load_island_from_cgmes(island: str = "okinawa", cim_dir: str = CIM_DIR):
    """Load an island's CGMES set (one zip plus the shared boundary zip) into pandapower."""
    from pandapower.converter.cim.cim2pp.from_cim import from_cim

    files = [os.path.join(cim_dir, name) for name in (f"{island}_L2.zip", BOUNDARY)]
    missing = [f for f in files if not os.path.exists(f)]
    if missing:
        raise FileNotFoundError(f"{os.path.relpath(missing[0], ROOT)} is not there — "
                                f"write it with `ajgrid cim --regions {island}`")
    return from_cim(file_list=files)


def load_island_from_matpower(island: str = "okinawa", mat_path: str | None = None):
    """Load an island's MATPOWER ``.mat`` into pandapower.

    ``dist/matpower_national/`` is a build output (not tracked). If the case is
    not there, it is written to a temporary directory from the canonical network.
    """
    from pandapower.converter.matpower.from_mpc import from_mpc

    path = mat_path or os.path.join(MAT_DIR, f"{island}.mat")
    if mat_path is None and not os.path.exists(path):
        path = _write_matpower(island)
    return from_mpc(path, f_hz=ISLANDS.get(island, 50))


def _write_matpower(island: str) -> str:
    """Write the canonical MATPOWER case of ``island`` and return the path of the ``.mat``."""
    out = tempfile.mkdtemp(prefix="ajgrid_mpc_")
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "export_matpower_canonical.py"),
                    "--islands", island, "--out", out, "--no-validate"],
                   cwd=ROOT, check=True, capture_output=True, env={**os.environ, "PYTHONPATH": ROOT})
    return os.path.join(out, f"{island}.mat")


def _summarise(net) -> str:
    n_gen = len(net.gen) + len(net.sgen) + len(net.ext_grid)
    return (f"{len(net.bus)} buses, {len(net.line)} lines, "
            f"{len(net.trafo)} trafos, {n_gen} gens (incl. {len(net.ext_grid)} slack)")


def _run_pf(net) -> str:
    import pandapower as pp
    try:
        pp.runpp(net, max_iteration=100)
        return (f"AC converged, vmin={net.res_bus.vm_pu.min():.3f} / "
                f"vmax={net.res_bus.vm_pu.max():.3f} pu")
    except Exception as exc:  # noqa: BLE001
        try:
            pp.rundcpp(net)
            return f"AC failed ({type(exc).__name__}); DC OK"
        except Exception as exc2:  # noqa: BLE001
            return f"power flow failed: {type(exc2).__name__}"


def main(argv=None) -> int:
    """Load one island from each published format and solve it."""
    island = (argv or sys.argv[1:] or ["okinawa"])[0]
    if island not in ISLANDS:
        print(f"unknown island '{island}'. Choose one of: {', '.join(ISLANDS)}")
        return 2
    print(f"\n=== Loading '{island}' into pandapower from the published formats ===\n")
    for title, load in (("[1] CIM / CGMES Level 2  (dist/cim_canonical/)", load_island_from_cgmes),
                        ("[2] MATPOWER .mat  (dist/matpower_national/, or written now)", load_island_from_matpower)):
        print(title)
        try:
            net = load(island)
            print(f"    {_summarise(net)}\n    {_run_pf(net)}\n")
        except Exception as exc:  # noqa: BLE001
            print(f"    SKIP: {type(exc).__name__}: {str(exc)[:160]}\n")
    print("Standard files → standard solver, no repo internals.\n"
          "See docs/INTEROP.md for PyPSA / PowSyBl / MATLAB / PSS-E.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
