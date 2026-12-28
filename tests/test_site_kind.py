"""介入#82: 需要の無い敷地(発電所の構内・開閉所・変換所・ケーブルの立ち上がりなど)に需要を配らない(2026-12-23)。"""
from __future__ import annotations

import json

import pytest

pytest.importorskip("pandapower")

import src.powerflow.full_from_built as F  # noqa: E402
from src.powerflow.site_kind import NO_LOAD_KINDS, no_load_kind  # noqa: E402
from src.server.built_view import built_view  # noqa: E402

LAT, LON = 26.33, 127.80   # 沖縄市のあたり
CFG = {"regional_peak_demand_mw": {"okinawa": 100.0}, "load_factor": 1.0, "power_factor": 0.95,
       "voltage_weights": {66: 0.5, 132: 0.25}}


@pytest.mark.parametrize("props,kind", [
    ({"substation": "switching"}, "switching"),
    ({"substation": "transition", "name": "甲変電所"}, "transition"),
    ({"substation": "distribution"}, None),
    ({"name": "乙開閉所"}, "switching"),
    ({"name": "乙開閉所", "substation": "distribution"}, "switching"),      # 種類のタグより、施設の名前のほうを信じる
    ({"name": "乙開閉所", "substation": "distribution", "_osm:substation": "switching"}, None),   # 公表の一覧で直したもの
    ({"name": "丙変換所"}, "converter"),
    ({"name": "丁変電所"}, None),
    ({"name": "丁変電所", "plant_sites": '["w1"]'}, "plant"),               # 発電所の構内の開閉設備
    ({"name": "丁変電所", "plant_sites": '["w1"]', "listed_voltage": "66000"}, None),             # 会社の変電所の一覧にある
    ({"name": "丁変電所", "plant_sites": '["w1"]', "substation": "industrial"}, None),            # 需要家の受電設備
    ({}, None)])
def test_kind_of_a_site(props, kind):
    assert no_load_kind(props) == kind
    assert kind is None or kind in NO_LOAD_KINDS


def _view(tmp_path, *kinds):
    """66 kV の 1 本の線の上に、種類の違う敷地が 0.02 度おきに並ぶ網。"""
    subs, xs = [], [LON + 0.02 * i for i in range(len(kinds))]
    for i, (x, props) in enumerate(zip(xs, kinds), 1):
        h = 0.0005
        ring = [[x - h, LAT - h], [x + h, LAT - h], [x + h, LAT + h], [x - h, LAT + h], [x - h, LAT - h]]
        subs.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
                     "properties": {"power": "substation", "osm_id": i, "osm_type": "way", "voltage": "66000", **props}})
    lines = [{"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[a, LAT], [b, LAT]]},
              "properties": {"power": "line", "voltage": "66000", "osm_id": 100 + i, "osm_type": "way"}}
             for i, (a, b) in enumerate(zip(xs, xs[1:]))]
    for layer, feats in (("substations", subs), ("lines", lines)):
        (tmp_path / f"okinawa_{layer}.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    v = built_view("okinawa", data_dir=str(tmp_path))
    for x in v["nodes"] + v["edges"]:
        x["region"] = "okinawa"
    return v


def _loads(v):
    net, bus_of, _ = F.build_island_net("okinawa", v["nodes"], v["edges"], 60.0, {}, nameplates=None)
    total = F.allocate_loads(net, CFG)
    by = net.load.groupby("bus").p_mw.sum()
    return net, total, {n["name"]: round(float(by.get(bus_of[i], 0.0)), 3) for i, n in enumerate(v["nodes"]) if n["sub"]}


SITES = ({"name": "甲変電所"}, {"name": "乙開閉所"}, {"name": "丙変電所", "substation": "transition"}, {"name": "丁変電所"})


def test_demand_goes_only_to_sites_that_can_have_it(tmp_path, monkeypatch):
    """種類は地物 → 正典の点 → 潮流計算のバスと渡り、需要の合計は変えずに、残りの変電所へ配る。"""
    v = _view(tmp_path, *SITES)
    assert {n["name"]: n.get("kind") for n in v["nodes"]} == {
        "甲変電所": None, "乙開閉所": "switching", "丙変電所": "transition", "丁変電所": None}
    net, total, load = _loads(v)
    assert total == pytest.approx(100.0) and load == {"甲変電所": 50.0, "乙開閉所": 0.0, "丙変電所": 0.0, "丁変電所": 50.0}
    assert net._no_load_ledger == {"n_bus": 2, "by_kind": {"switching": 1, "transition": 1}}
    monkeypatch.setenv("AJG_NO_LOAD_KINDS", "0")
    net, total, load = _loads(v)
    assert total == pytest.approx(100.0) and set(load.values()) == {25.0} and not hasattr(net, "_no_load_ledger")


def test_observed_demand_and_shared_bus_are_kept(tmp_path):
    """観測の地点需要で留めたバスは、種類にかかわらず観測のとおり。同じバスにふつうの変電所の点があれば、需要を配る。"""
    v = _view(tmp_path, *SITES)
    net, bus_of, _ = F.build_island_net("okinawa", v["nodes"], v["edges"], 60.0, {}, nameplates=None)
    at = {n["name"]: bus_of[i] for i, n in enumerate(v["nodes"])}
    assert F.allocate_loads(net, CFG, point_demand={at["乙開閉所"]: 30.0}) == pytest.approx(100.0)
    by = net.load.groupby("bus").p_mw.sum()
    assert by[at["乙開閉所"]] == 30.0 and by[at["甲変電所"]] == pytest.approx(35.0) and at["丙変電所"] not in by
    twin = [dict(n, id="twin", name="乙変電所") for n in v["nodes"] if n["name"] == "乙開閉所"]
    twin[0].pop("kind")
    net, bus_of, _ = F.build_island_net("okinawa", v["nodes"] + twin, v["edges"], 60.0, {}, nameplates=None)
    assert bus_of[len(v["nodes"])] == bus_of[[n["name"] for n in v["nodes"]].index("乙開閉所")]
    assert sorted(net.bus["kind"]) == ["", "", "", "transition"]
