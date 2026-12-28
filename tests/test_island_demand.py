"""介入#88: 本土とつながる島の需要は、県の需要 × 国勢調査の人口の割合。"""
import os
import sys

import pandapower as pp
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.powerflow import full_from_built as F  # noqa: E402
from src.powerflow import island_demand as I  # noqa: E402
from src.powerflow.region_attribution import prefecture_of  # noqa: E402


def test_table_is_consistent():
    rows = I.load_islands()
    assert len({r["name"] for r in rows}) == len(rows) >= 8
    for r in rows:
        assert 0 < r["population"] < r["pref_population"] and 0 < r["share"] < 0.1, r["name"]
        assert r["area"].is_valid and r["area"].area < 1.0, r["name"]
        c = r["area"].representative_point()
        assert I.island_of(r["pref"], c.y, c.x) == r["name"]
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            assert a["pref"] != b["pref"] or a["area"].intersection(b["area"]).area == 0, (a["name"], b["name"])


@pytest.mark.parametrize("lat, lon, name", [
    (32.695, 128.845, "五島列島"),            # 福江
    (33.194, 129.061, "五島列島"),            # 小値賀
    (32.750, 129.870, None),                  # 長崎市
    (34.480, 134.185, "小豆島・豊島"),        # 土庄
    (34.340, 134.046, None),                  # 高松
    (34.340, 134.895, "淡路島"),              # 洲本
    (34.650, 134.990, None),                  # 明石
    (32.211, 130.401, None),                  # 水俣(天草の対岸)
    (32.455, 130.190, "天草"),                # 本渡
    (34.245, 132.560, None),                  # 呉
])
def test_island_of(lat, lon, name):
    assert I.island_of(prefecture_of(lat, lon), lat, lon) == name


CFG = {"regional_peak_demand_mw": {"kyushu": 1000.0}, "load_factor": 1.0, "power_factor": 0.95,
       "voltage_weights": {66: 1.0}}


def _net():
    net = pp.create_empty_network()
    for name, lat, lon in (("長崎A", 32.75, 129.87), ("長崎B", 32.90, 129.95), ("福江", 32.69, 128.85),
                           ("奈良尾", 32.85, 129.05), ("佐賀A", 33.25, 130.30)):
        pp.create_bus(net, 66.0, name=name, zone="kyushu", type="b", geodata=(lon, lat))
    return net


def _by_name(net):
    p = net.load.groupby("bus").p_mw.sum()
    return {net.bus.name[b]: float(v) for b, v in p.items()}


def test_island_gets_its_share_and_total_is_kept(monkeypatch):
    """島の分は人口の割合、県と区域の合計は変わらない。切ると、これまでどおり等分に戻る。"""
    from src.powerflow.pref_demand import load_pref_demand
    gwh = {p: load_pref_demand()["prefectures"][p]["total_gwh"] for p in ("長崎県", "佐賀県")}
    want = {("kyushu", p): v for p, v in gwh.items()}
    nagasaki = 1000.0 * gwh["長崎県"] / sum(gwh.values())
    share = next(r["share"] for r in I.load_islands() if r["name"] == "五島列島")

    monkeypatch.delenv("AJG_ISLAND_DEMAND", raising=False)
    net = _net()
    assert F.allocate_loads(net, CFG, pref_gwh=want) == pytest.approx(1000.0)
    got = _by_name(net)
    assert got["福江"] + got["奈良尾"] == pytest.approx(nagasaki * share)
    assert sum(v for k, v in got.items() if k != "佐賀A") == pytest.approx(nagasaki)
    assert got["長崎A"] == pytest.approx(got["長崎B"])
    row, = net._island_demand_ledger
    assert row["name"] == "五島列島" and row["n_bus"] == 2 and row["even_mw"] == pytest.approx(nagasaki / 2, abs=0.1)

    monkeypatch.setenv("AJG_ISLAND_DEMAND", "0")
    net = _net()
    assert F.allocate_loads(net, CFG, pref_gwh=want) == pytest.approx(1000.0)
    assert _by_name(net)["福江"] == pytest.approx(nagasaki / 4) and not hasattr(net, "_island_demand_ledger")


def test_split_when_the_area_has_only_the_islands():
    """区域の中の県の母線がすべて島にあるとき、島の分は県全体の需要から決め、残りは作らない(中国電力が送る愛媛県の島)。"""
    at = {1: (133.00, 34.25), 2: (133.10, 34.22)}.__getitem__
    (name, gwh, buses), = I.split_pref("愛媛県", 208.0, 8183.0, [1, 2], at)
    share = next(r["share"] for r in I.load_islands() if r["pref"] == "愛媛県")
    assert name.startswith("大三島") and gwh == pytest.approx(8183.0 * share) and buses == [1, 2]
    assert I.split_pref("愛媛県", 1.0, 8183.0, [1, 2, 3], {**{1: (133.00, 34.25), 2: (133.10, 34.22)},
                                                          3: (132.77, 33.84)}.__getitem__) == [(None, 1.0, [1, 2, 3])]


@pytest.mark.skipif(not os.path.isdir("data/external/estat"), reason="国勢調査のメッシュは git の外")
def test_population_matches_the_census_mesh():
    for r in I.recount():
        assert (r["population"], r["pref_population"]) == r["table"], r["name"]
