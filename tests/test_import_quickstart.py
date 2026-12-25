"""docs/INTEROP.md に書いた取り込み方が、書いてあるとおりに動く。

CIM/CGMES と MATPOWER を公開する目的は、外の人が 1 行で島を読み込めること。文書が使えと書いている pandapower の関数が
同じ場所にあることと、追跡している見本(沖縄・正典)を読み込んで解けることを確かめる。
"""
import subprocess
import sys
from pathlib import Path

import pytest

pp = pytest.importorskip("pandapower")

from examples import import_quickstart as q  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def test_documented_import_paths_exist():
    from pandapower.converter.cim.cim2pp.from_cim import from_cim  # noqa: F401
    from pandapower.converter.matpower.from_mpc import from_mpc  # noqa: F401
    from pandapower.converter.pypower.to_ppc import to_ppc  # noqa: F401


def test_sample_files_named_in_the_docs_are_tracked():
    """文書と例が挙げる見本は、clone しただけで手元にある"""
    names = ("dist/cim_canonical/okinawa_L2.zip", "dist/cim_canonical/AllJapan_BD.zip")
    text = (ROOT / "docs/INTEROP.md").read_text(encoding="utf-8")
    for name in names:
        assert name in text and (ROOT / name).is_file(), name
        assert subprocess.run(["git", "check-ignore", "-q", name], cwd=ROOT).returncode != 0, f"{name} は追跡しない設定になっている"


def test_load_okinawa_from_cgmes_is_solvable():
    net = q.load_island_from_cgmes("okinawa")
    assert len(net.bus) > 100 and len(net.line) > 100 and len(net.ext_grid) >= 1
    pp.runpp(net, max_iteration=100)
    assert net.converged and 0.9 < net.res_bus.vm_pu.min() <= net.res_bus.vm_pu.max() < 1.1


def test_missing_island_says_how_to_write_it(tmp_path):
    with pytest.raises(FileNotFoundError, match="ajgrid cim --regions east"):
        q.load_island_from_cgmes("east", str(tmp_path))


def test_unknown_island_is_refused(capsys):
    assert q.main(["kansai"]) == 2 and "okinawa, hokkaido, east, west" in capsys.readouterr().out


def test_help_text_matches_the_code():
    out = subprocess.run([sys.executable, "-c", "import examples.import_quickstart as q; print(q.__doc__)"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert all(i in out for i in q.ISLANDS) and "cim_canonical" in out and "cim_level2" not in out
