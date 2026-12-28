"""行き止まりの先の負荷を数える道具(scripts/audit_dead_end_load.py)。"""
from __future__ import annotations

import pandapower as pp
import pytest

from scripts.audit_dead_end_load import dead_ends


def test_counts_the_net_load_behind_a_single_link():
    net = pp.create_empty_network()
    hub, ring, other, tip, end = (pp.create_bus(net, vn_kv=66.0, name=n) for n in ("hub", "ring", "other", "tip", "end"))
    low = pp.create_bus(net, vn_kv=22.0, name="low")
    pp.create_ext_grid(net, hub)

    def line(a, b, parallel=1):
        pp.create_line_from_parameters(net, a, b, length_km=1.0, r_ohm_per_km=0.1, x_ohm_per_km=0.4, c_nf_per_km=0.0,
                                       max_i_ka=0.5, parallel=parallel)
    line(hub, ring)                                     # hub・ring・other は輪になっているので、行き止まりではない
    line(ring, other)
    line(other, hub)
    line(ring, tip, parallel=2)
    line(tip, end)
    pp.create_transformer_from_parameters(net, end, low, sn_mva=10.0, vn_hv_kv=66.0, vn_lv_kv=22.0, vkr_percent=0.5,
                                          vk_percent=12.0, pfe_kw=0.0, i0_percent=0.0)
    pp.create_load(net, end, p_mw=80.0)
    pp.create_load(net, low, p_mw=5.0)
    pp.create_sgen(net, tip, p_mw=30.0)

    rows = dead_ends(net)
    one = 3 ** 0.5 * 66.0 * 0.5                         # 1 回線の容量(MVA)
    assert [(r["bus"], r["from"], r["circuits"], r["buses"]) for r in rows] == [("end", "tip", 1, 2), ("tip", "ring", 2, 3)]
    assert [r["mw"] for r in rows] == pytest.approx([85.0, 55.0])         # tip の先は 85 - 30
    assert [r["mva"] for r in rows] == pytest.approx([one, 2 * one])
    assert [r["bus"] for r in rows if r["mw"] > r["mva"]] == ["end"]
