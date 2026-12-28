"""End-to-end smoke test for the power-flow pipeline (build_and_solve).

This is the safety net for the Phase C (3) pipeline-promotion refactor:
it pins the current behaviour of ``build_and_solve`` on the small okinawa
region so that moving the pipeline functions from
examples/scripts into ``src/powerflow`` (with back-compat re-exports) can
be verified behaviour-preserving. The import path is the public one
``scripts.export_powerflow_pages`` which must keep working across the
refactor.
"""

import pytest

pytest.importorskip("pandapower")

from scripts.export_powerflow_pages import build_and_solve  # noqa: E402
from src.powerflow.load_estimator import load_demand_config  # noqa: E402


@pytest.fixture(scope="module")
def okinawa_solved():
    cfg = load_demand_config()
    return build_and_solve("okinawa", cfg, topology="snapped", reconnect=True)


def test_returns_six_tuple(okinawa_solved):
    assert len(okinawa_solved) == 6


def test_build_info_shape(okinawa_solved):
    _dc, _dcr, _ac, _acr, info, _geom = okinawa_solved
    # Pinned from the multi-voltage + evidence-based snapped build
    # (2026-06-10): one bus per voltage class with intra-substation
    # transformer stubs (no line swallowing), circuits/cables tags drive
    # parallel counts, fixed 20 km plant lookup (gens 16 -> 22).
    # 2026-06-12 OSM-faithful binding ON (ledger 85): polygon-first
    # binding keeps out-of-radius mid-vertices as junction buses instead
    # of fusing them into substations (89 -> 102 buses, 79 -> 92 lines).
    # 2026-06-12 name-evidence tip binding (ledger 91): named tips join
    # their substations, absorbing stub junctions (102 -> 96 buses,
    # 92 -> 84 lines; ledger 98: name-claimed class adoption joins one more tip) and adding two class nodes' trafos (14 -> 16).
    assert info["topology"] == "snapped"
    # 2026-06-13 (ledger 106): mixed-voltage class expansion default-on
    # (expand_mixed_voltage) restores 154;66 etc. under-built circuits to each
    # class: 96 -> 99 buses, 84 -> 98 lines, 16 -> 18 trafos.
    # 2026-08-16 OSM再抽出の基底データ刷新(0e1bd177 +524ノード / ec57bc3d 幽霊端点治癒)
    # がピン後(06-13)に入り、沖縄の基底が動いた。孤立6件(奥間/与根/宮古島市/
    # 竹富配電塔/知念久手堅/美浜三丁目)はいずれも離島または線路未マッピングで、
    # 主成分シェアは 0.941(floor 0.80)を維持している。
    # (99->101 buses, 98->100 lines)。n_gens / n_trafos は不変。
    # 2026-12-24 網の完成(docs/reports/network_completion_2026-12-24.md): 公表の一覧の変電所・線を補い
    # (101->152 buses, 100->156 lines, 22->27 gens)、公表に無い 132 kV の級を外したので変圧器は
    # 18 -> 9 台(#73・#78。実在しない 132/66 kV の変圧器が消えた)。
    # 2026-12-26: 鉄塔を共用するだけの線を分け(#94)、推測の引込を網から外した(#79 の見直し)ので 152->148・156->153。
    assert info["n_buses"] == 148
    assert info["n_lines"] == 153
    assert info["n_gens"] == 27
    assert info["n_trafos"] == 9


def test_dc_and_ac_converge(okinawa_solved):
    _dc, dc_res, net_ac, ac_res, _info, _geom = okinawa_solved
    assert dc_res["converged"] is True
    assert ac_res["converged"] is True
    assert len(net_ac.bus) == 148
    vmin = float(net_ac.res_bus.vm_pu.min())
    # 0.770 measured (2026-08-16 の基底刷新前は 0.647): voltage propagation
    # typed the northern 66 kV spur
    # that previously hid at an inferred higher class — honest sag on an
    # uncompensated radial (the backbone product model sits at 1.006)
    # 2026-12-24: 0.934。公表の回線数と欠けていた線を入れて、北部の 66 kV の落ち込みが無くなった
    assert 0.90 < vmin <= 1.05
