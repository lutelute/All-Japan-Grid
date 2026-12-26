"""発電所の出口(介入#83)と所属(介入#84)。印の付け方・ビルダーが運ぶこと・発電機の繋ぎ先を、合成の網で確かめる。"""
from __future__ import annotations

import io
import json
import math
import re
from pathlib import Path

import pytest

pp = pytest.importorskip("pandapower")
pytest.importorskip("shapely")
import scripts.mark_plant_sites as mark  # noqa: E402
import src.powerflow.full_from_built as pf  # noqa: E402
from src.powerflow import plant_terminals as pt  # noqa: E402
from src.powerflow.service_state import idle_plant  # noqa: E402
from src.powerflow.snapped_topology import build_network_snapped  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LAT = 1 / 110.95                                   # 1 km あたりの緯度
LON = 1 / (111.32 * math.cos(math.radians(35.0)))  # 1 km あたりの経度(北緯 35 度)


# ── 印の付け方(scripts/mark_plant_sites.py) ─────────────────────────────────
def _line(coords, num, **props):
    return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {"power": "line", "voltage": "154000", "osm_type": "way", "osm_id": num, **props}}


def _point(lon, lat, num=None, **props):
    p = dict(props)
    if num:
        p.update(osm_type="way", osm_id=num)
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": p}


def _sites(tmp_path, *plants):
    """(番号, 東へ km, 北へ km, 種類, 名前, 半幅 km) の四角い敷地。"""
    rows = []
    for num, x, y, source, name, half in plants:
        lon, lat = 135 + x * LON, 35 + y * LAT
        a, b = half * LON, half * LAT
        ring = [[lon - a, lat - b], [lon + a, lat - b], [lon + a, lat + b], [lon - a, lat + b], [lon - a, lat - b]]
        rows.append({"type": "Feature", "id": f"a{2 * num}", "properties": {
            "power": "plant", "plant:source": source, "name": name},
            "geometry": {"type": "Polygon", "coordinates": [ring]}})
    path = tmp_path / "plants.geojsonseq"
    path.write_text("".join("\x1e" + json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return mark.Sites(mark.read_plants(str(path)))


def _xy(x, y):
    return [135 + x * LON, 35 + y * LAT]


def _marked(rows):
    return {i: [r["site"] for r in v] for i, v in rows.items()}


@pytest.mark.parametrize("source,km,hit", [
    ("coal", 0.14, True), ("coal", 0.2, False),
    ("hydro", 0.28, True), ("hydro", 0.35, False),        # 水力は建物だけを描いていることが多い
    ("solar", 0.05, True), ("solar", 0.1, False)])        # 数が多く、偶然当たる
def test_dead_end_near_the_yard_is_the_outlet(tmp_path, source, km, hit):
    sites = _sites(tmp_path, (1, 0, 0, source, "甲", 0.1))
    got = mark.mark_lines([_line([_xy(0.1 + km, 0), _xy(5, 0)], 11)], sites)
    assert _marked(got) == ({0: ["w1"]} if hit else {})


def test_joint_of_the_same_line_inside_a_yard_is_not_an_outlet(tmp_path):
    """構内を通り抜ける線の way の継ぎ目には付けず、名前か電圧の違う線と会う端には付ける。"""
    sites = _sites(tmp_path, (1, 0, 0, "gas", "甲", 0.3))
    west, east = [_xy(-5, 0), _xy(0, 0)], [_xy(0, 0), _xy(5, 0)]
    assert mark.mark_lines([_line(west, 11, name="乙線"), _line(east, 12, name="乙線")], sites) == {}
    got = mark.mark_lines([_line(west, 11, name="乙線"), _line(east, 12, name="丙線")], sites)
    assert _marked(got) == {0: ["w1"], 1: ["w1"]}


def test_end_that_meets_only_yard_busbars_counts_as_a_dead_end(tmp_path):
    sites = _sites(tmp_path, (1, 0, 0, "gas", "甲", 0.3))
    lines = [_line([_xy(0.2, 0), _xy(5, 0)], 11, name="乙線"), _line([_xy(0.2, 0), _xy(0.1, 0)], 12)]
    assert _marked(mark.mark_lines(lines, sites))[0] == ["w1"]


def test_substation_in_the_yard_is_marked_but_not_for_solar(tmp_path):
    sites = _sites(tmp_path, (1, 0, 0, "gas", "甲", 0.3), (2, 3, 0, "solar", "乙", 0.3))
    subs = [_point(*_xy(0.2, 0), 21), _point(*_xy(3, 0), 22), _point(*_xy(0.5, 0), 23)]
    assert mark.mark_substations(subs, sites) == {0: ["w1"]}


def test_copy_of_a_plant_is_matched_by_place_kind_and_name(tmp_path):
    sites = _sites(tmp_path, (1, 0, 0, "gas", "甲火力発電所", 0.2), (2, 0.05, 0, "solar", "屋根の太陽光", 0.05))
    feats = [_point(*_xy(0.1, 0.1), name="甲", fuel_type="gas"),              # 番号の無い写し
             _point(*_xy(0.05, 0), name="屋根", fuel_type="solar"),
             _point(*_xy(0.6, 0), name="甲発電所", fuel_type="gas"),          # 敷地の外だが名前が同じ
             _point(*_xy(0.6, 0), name="丁発電所", fuel_type="gas")]          # 近いだけの別の発電所
    assert mark.mark_plants(feats, sites, {}) == {0: ("w1", "inside"), 1: ("w2", "inside"), 2: ("w1", "name")}


def _run(tmp_path, monkeypatch, sites, plants=(), lines=(), subs=(), subs_supplement=(), manual=()):
    """1 つの地域のファイルに印を書いて、読み直す。"""
    monkeypatch.setattr(mark, "REGIONS", ["testreg"])
    d = tmp_path / "data"
    d.mkdir(exist_ok=True)
    for name, feats in (("plants", plants), ("lines", lines), ("substations", subs),
                        ("substations_supplement", subs_supplement)):
        (d / f"testreg_{name}.geojson").write_text(json.dumps({"features": list(feats)}), encoding="utf-8")
    rows, _, _ = mark.run(str(d), sites, list(manual), write=True)
    out = {}
    for name in ("plants", "lines", "substations", "substations_supplement"):
        out[name] = [f["properties"] for f in json.loads((d / f"testreg_{name}.geojson").read_text())["features"]]
    return rows, out


@pytest.mark.parametrize("outer, inner, same", [
    ("勿来発電所", "勿来IGCCパワー", False),                     # 敷地の中の別の発電所。前は勿来の 1,450 MW が消えていた
    ("西吉野第一発電所", "電源開発(株)西吉野第一発電所", True),  # 頭に会社の名前が付いただけ
    ("甲火力発電所", "", True), ("甲火力発電所", "甲発電所", True), ("第二甲発電所", "甲発電所", False)])
def test_two_drawings_are_one_plant_only_when_the_name_agrees(tmp_path, outer, inner, same):
    sites = _sites(tmp_path, (1, 0, 0, "gas", outer, 0.3), (2, 0.1, 0, "gas", inner, 0.1))
    assert mark.same_sites(sites) == ({"w2": "w1"} if same else {})


def test_inside_two_yards_the_smaller_named_one_is_meant(tmp_path):
    """勿来発電所の中の勿来 IGCC に立つ点は IGCC のもの。名前の無い内側の面は、外の発電所の一部。"""
    named = _sites(tmp_path, (1, 0, 0, "coal", "甲発電所", 0.3), (2, 0.1, 0, "coal", "乙発電所", 0.05))
    blank = _sites(tmp_path, (1, 0, 0, "coal", "甲発電所", 0.3), (2, 0.1, 0, "coal", "", 0.05))
    line = [_line([_xy(0.1, 0), _xy(0.1, 9)], 11)]
    assert [_marked(mark.mark_lines(line, s)) for s in (named, blank)] == [{0: ["w2"]}, {0: ["w1"]}]


def test_pair_decided_the_other_way_by_the_ledger_is_not_reversed():
    """台帳が w1 → w2 と決めた組を、形からの判定で w2 → w1 とすると、2 つが互いを指して 2 回数えられる。"""
    layer = [_point(135, 35, 1, plant_site="w2", **{"_src:plant_site": "manual"}), _point(135, 35, 2)]
    assert mark.drop_reversed({"w2": "w1", "w4": "w3"}, [layer]) == {"w4": "w3"}


def test_plant_added_by_the_ledger_is_a_site_at_its_point(tmp_path, monkeypatch):
    """OSM に敷地の形が無い発電所は、点を敷地とみて出口を付ける。廃止・非常用には付けない。"""
    sites = _sites(tmp_path)
    plants = [_point(*_xy(0, 0), agj_id="agj:p:甲発電所", name="甲発電所", fuel_type="gas"),
              _point(*_xy(9, 0), agj_id="agj:p:乙発電所", name="乙発電所", fuel_type="gas", service_state="standby")]
    lines = [_line([_xy(0.1, 0), _xy(5, 0)], 11), _line([_xy(9, 0.1), _xy(9, 5)], 12)]
    rows, out = _run(tmp_path, monkeypatch, sites, plants, lines)
    assert [m["site"] for m in json.loads(out["lines"][0]["plant_sites"])] == ["agj:p:甲発電所"]
    assert "plant_sites" not in out["lines"][1]
    assert [(r["feature_key"], r["field"], r["source"]) for r in rows] == [("w11", "plant_sites", "osm_plant_site")]


def test_same_site_decided_by_the_ledger_is_kept_and_followed(tmp_path, monkeypatch):
    """台帳で「同じ敷地」と決めた対応は消さず、線の印も残すほうの番号で付く。"""
    sites = _sites(tmp_path, (1, 0, 0, "gas", "甲", 0.2), (2, 1, 0, "gas", "甲の別棟", 0.1))
    second = _point(*_xy(1, 0), 2, name="甲の別棟", fuel_type="gas", plant_site="w1", **{"_src:plant_site": "manual"})
    _, out = _run(tmp_path, monkeypatch, sites, [_point(*_xy(0, 0), 1, name="甲", fuel_type="gas"), second],
                  [_line([_xy(1, 0.1), _xy(1, 5)], 11)])
    assert out["plants"][1]["plant_site"] == "w1" and "plant_site" not in out["plants"][0]
    assert [m["site"] for m in json.loads(out["lines"][0]["plant_sites"])] == ["w1"]


def test_manual_outlet_replaces_the_automatic_one(tmp_path, monkeypatch):
    """手で決めた出口は、同じ点・同じ変電所の自動の印を置き換える。2 か所で使うときは両方を書く。"""
    sites = _sites(tmp_path, (1, 0, 0, "gas", "甲", 0.2), (2, 3, 0, "gas", "乙", 0.2))
    lines = [_line([_xy(0, 0), _xy(0, 9)], 11)]
    subs = [_point(*_xy(0.1, 0), 21)]
    lon, lat = _xy(5, 5)
    supplement = [_point(lon, lat, voltage="154000", name="丙開閉所")]
    manual = [{"site": "w2", "line": "w11", "at": [35.0, 135.0], "evidence": "図"},
              {"site": "w1", "substation": "w21", "evidence": "図"}, {"site": "w2", "substation": "w21", "evidence": "図"},
              {"site": "w2", "substation": f"p:{lat:.5f},{lon:.5f}", "evidence": "番号の無い補足の変電所"}]
    rows, out = _run(tmp_path, monkeypatch, sites, (), lines, subs, supplement, manual)
    assert [m["site"] for m in json.loads(out["lines"][0]["plant_sites"])] == ["w2"]
    assert json.loads(out["substations"][0]["plant_sites"]) == ["w1", "w2"]
    assert json.loads(out["substations_supplement"][0]["plant_sites"]) == ["w2"]
    assert {r["source"] for r in rows} == {"manual"} and all(r["quote"] for r in rows)


# ── 属性の読み取りとビルダー ─────────────────────────────────────────────────
def test_marks_are_read_by_place_not_by_index():
    coords = [(35.0, 135.0), (35.01, 135.0), (35.02, 135.0)]
    props = {"plant_sites": json.dumps([{"at": [135.0, 35.02], "site": "w1"}, {"at": [135.0, 35.02], "site": "w2"},
                                        {"at": [136.0, 36.0], "site": "w3"}])}          # 線から離れた印は使わない
    assert pt.line_marks(props, coords) == {(35.02, 135.0): frozenset({"w1", "w2"})}
    assert pt.line_marks({"plant_sites": "こわれた値"}, coords) == {}
    assert pt.site_list({"plant_sites": '["w1"]'}) == ("w1",)


def test_plant_key_prefers_the_stable_id():
    assert pt.plant_key({"osm_type": "way", "osm_id": 5}, 35, 135) == "w5"
    assert pt.plant_key({"agj_id": "agj:p:甲", "osm_type": "way", "osm_id": 5}, 35, 135) == "agj:p:甲"
    assert pt.plant_key({}, 35, 135) == "@35.0000,135.0000"
    assert pt.plant_site({"osm_type": "way", "osm_id": 5, "plant_site": "w9"}, 35, 135) == "w9"


def test_builder_keeps_the_point_where_two_lines_meet_at_a_plant(tmp_path):
    """発電所の構内で 2 本の線が会うだけの点は、印があれば縮約せずに残し、敷地の番号を持たせる。"""
    def net(marked):
        d = tmp_path / f"data{marked}"
        d.mkdir()
        a, b, mid = [135.0, 35.0], [135.0, 35.2], [135.0, 35.1]
        subs = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": c},
                 "properties": {"power": "substation", "voltage": "154000", "name": n, "osm_type": "node", "osm_id": i,
                                **({"plant_sites": '["w7"]'} if marked and i == 2 else {})}}
                for i, (c, n) in enumerate([(a, "甲"), (b, "乙")], 1)]
        mark_ = {"plant_sites": json.dumps([{"at": mid, "site": "w1"}])} if marked else {}
        lines = [_line([a, mid], 11, **mark_), _line([mid, b], 12)]
        (d / "testreg_substations.geojson").write_text(json.dumps({"features": subs}))
        (d / "testreg_lines.geojson").write_text(json.dumps({"features": lines}))
        return build_network_snapped("testreg", data_dir=str(d))

    plain, marked = net(False), net(True)
    assert len(plain.transmission_lines) == 1 and len(marked.transmission_lines) == 2
    got = {frozenset(s.plants) for s in marked.substations if getattr(s, "plants", ())}
    assert got == {frozenset({"w1"}), frozenset({"w7"})}


# ── 出口の選び方(TerminalPicker) ───────────────────────────────────────────
def _picker(cap, connected=None, sub=()):
    kv = {0: 500.0, 1: 154.0, 2: 66.0}
    nodes = [{"lat": 35.0, "lon": 135.0, "sub": int(i in sub), "plants": ["w1"]} for i in range(3)]
    return pt.TerminalPicker(nodes, {i: i for i in range(3)}, kv.get, cap, None, connected)


@pytest.mark.parametrize("mw,cap,bus", [
    (1000.0, {0: 3000, 1: 600, 2: 70}, 0),       # 大きい発電所は、いちばん電圧の高い出口
    (30.0, {0: 3000, 1: 600, 2: 70}, 2),         # 小さい発電所は、いちばん低い出口(隣の変電所の 500 kV に着けない)
    (45.0, {0: 3000, 1: 600, 2: 40}, 1),         # その線で運べなければ、次の電圧
    (400.0, {0: 100, 1: 600, 2: 70}, 1),         # 電圧が高くても、容量の 2 倍を超える出口は選ばない
    (None, {}, 0)])
def test_outlet_follows_size_and_capacity(mw, cap, bus):
    assert _picker(cap).pick("w1", mw)[0] == bus


def test_outlet_off_the_main_grid_is_not_used():
    p = _picker({0: 3000, 1: 600, 2: 70}, connected={1, 2})
    assert p.pick("w1", 1000.0)[0] == 1
    assert _picker({}, connected=set()).pick("w1", 10.0) is None
    assert _picker({}, connected=set()).marked("w1") and not _picker({}).marked("w9")


# ── 発電機の繋ぎ先(attach_generators) ───────────────────────────────────────
def _grid():
    """最寄りは 66 kV の変電所(1 km)。自分の線の先は 500 kV(0.1 km)と 66 kV(0.2 km)、離れ島の 154 kV。"""
    net = pp.create_empty_network()
    nodes, bus_of = [], {}

    def bus(name, kv, km, sub, plants=()):
        b = bus_of[len(nodes)] = pp.create_bus(net, vn_kv=kv, name=name)
        nodes.append({"lat": 35.0 + km * LAT, "lon": 139.0, "sub": sub, "plants": list(plants), "main": 1,
                      "region": "testregion"})
        return b

    def line(a, b, ka):
        pp.create_line_from_parameters(net, a, b, length_km=5.0, r_ohm_per_km=0.02, x_ohm_per_km=0.3, c_nf_per_km=0.0,
                                       max_i_ka=ka)

    a500, a66 = bus("甲500", 500.0, 6.0, 1), bus("甲66", 66.0, 6.0, 1)
    pp.create_transformer_from_parameters(net, a500, a66, sn_mva=300.0, vn_hv_kv=500.0, vn_lv_kv=66.0, vk_percent=12.0,
                                          vkr_percent=0.3, pfe_kw=0.0, i0_percent=0.0)
    line(a66, bus("乙66", 66.0, 1.0, 1), 0.6)
    line(a500, bus("端500", 500.0, 0.1, 0, ["w1"]), 4.0)          # 約 3,460 MVA
    line(a66, bus("端66", 66.0, 0.2, 0, ["w1"]), 0.6)              # 約 69 MVA
    line(bus("離れ154", 154.0, 0.1, 0, ["w2"]), bus("離れ154b", 154.0, 3.0, 0), 1.0)
    return net, nodes, bus_of


def _attach(monkeypatch, mw, num=1, ledger=None, terminals=True, **props):
    net, nodes, bus_of = _grid()
    monkeypatch.setattr(pf, "ISLAND_OF", {"testregion": ("testisland", 50.0)}, raising=False)
    monkeypatch.setattr(pf.os.path, "exists", lambda p: "testregion_plants" in str(p))
    payload = json.dumps({"features": [_point(139.0, 35.0, num, name="試験火力", fuel_type="gas", capacity_mw=mw, **props)]})
    real_open = open
    monkeypatch.setattr("builtins.open", lambda p, *a, **k: io.StringIO(payload)
                        if "testregion_plants" in str(p) else real_open(p, *a, **k))
    info = pf.attach_generators(net, bus_of, nodes, "testisland", territory=False, attach_mode="nearest", stats=True,
                                use_sourced=False, plant_ledger=ledger, plant_terminals=terminals)
    monkeypatch.setattr("builtins.open", real_open)
    return info, (str(net.bus.at[int(net.gen.at[0, "bus"]), "name"]) if len(net.gen) else None)


@pytest.mark.parametrize("mw,terminals,bus", [
    (1000.0, False, "乙66"), (1000.0, True, "端500"), (30.0, True, "端66")])
def test_plant_is_connected_at_the_end_of_its_own_line(monkeypatch, mw, terminals, bus):
    assert _attach(monkeypatch, mw, terminals=terminals)[1] == bus


def test_outlet_that_cannot_carry_the_output_is_doubted(monkeypatch):
    """出力が線の容量の 2 倍を超えるときは、見立てか出力の誤りとみて規則に戻し、帳簿に残す。"""
    info, bus = _attach(monkeypatch, 8000.0)
    assert bus == "乙66" and [r["name"] for r in info["plant_terminals"]["over"]] == ["試験火力"]


def test_outlet_on_an_island_of_lines_goes_back_to_the_rule(monkeypatch):
    info, bus = _attach(monkeypatch, 100.0, num=2)
    assert bus == "乙66" and [r["site"] for r in info["plant_terminals"]["isolated"]] == ["w2"]


def test_published_voltage_picks_the_outlet_before_the_counterpart(monkeypatch):
    """公表の電圧(#55)は、まず自分の敷地の出口から探す。相手の変電所へ直に繋ぐのは、その電圧の出口が無いときだけ。"""
    led = {"試験火力": {"kv": 500.0, "to": ["甲500"], "at": None}}
    info, bus = _attach(monkeypatch, 30.0, ledger=led)                    # 出力だけなら 66 kV の出口になる(#83)
    assert bus == "端500" and info["plant_ledger"]["changed"][0]["by"] == "own"
    assert _attach(monkeypatch, 8000.0, ledger=led)[1] == "端500"         # 公表の電圧は、線の容量の代表値より信じる
    assert _attach(monkeypatch, 30.0, num=9, ledger=led)[1] == "甲500"    # 出口の印が無い発電所
    assert _attach(monkeypatch, 30.0, ledger=led, terminals=False)[1] == "甲500"
    led["試験火力"]["kv"] = 154.0                                         # 154 kV の出口は離れ島の線にしか無い
    info, bus = _attach(monkeypatch, 30.0, num=2, ledger=led)
    assert bus == "乙66" and info["plant_ledger"]["unresolved"] == ["試験火力"]


@pytest.mark.parametrize("props", [{"service_state": "standby"}, {"service_state": "out_of_service"},
                                   {"_osm_removed": "2026-12-21"}])
def test_idle_plants_are_not_generators(monkeypatch, props):
    assert idle_plant(props) and _attach(monkeypatch, 100.0, **props)[0]["n_gen"] == 0


def test_second_feature_of_a_stopped_plant_is_stopped_too():
    """長期停止中の発電所の構内にある別の地物を、動いている発電所にしない。OSM で描き直されただけの敷地は止まっていない。"""
    second = _point(139.7, 35.7, 2, name="甲の別棟", plant_site="w1")
    stopped = _point(139.7, 35.7, 1, name="甲", service_state="out_of_service")
    redrawn = _point(139.7, 35.7, 1, name="甲", _osm_removed="2026-12-21")
    running, idle = pt.split_idle([("tokyo", stopped), ("tokyo", second)])
    assert running == [] and [r[0] for r in idle] == ["service_state", "idle_site"]
    running, idle = pt.split_idle([("tokyo", redrawn), ("tokyo", second)])
    assert running == [("tokyo", second)] and [r[0] for r in idle] == ["osm_removed"]


def test_area_decided_with_evidence_wins_over_the_operator(monkeypatch):
    net, nodes, bus_of = _grid()
    seen = {}
    real = pf.pp.create_gen
    monkeypatch.setattr(pf.pp, "create_gen", lambda n, **k: seen.setdefault("net", n) is None or real(n, **k))
    monkeypatch.setattr(pf, "_operator_region", lambda: {"東北電力": "tohoku"})
    _attach(monkeypatch, 100.0, operator="東北電力", grid_area="testregion")
    assert list(seen["net"].gen["zone_src"]) == ["testregion"]


# ── 1 つの同期島に 1 回だけ(#84) ───────────────────────────────────────────
NAGOYA, TOKYO = (136.9, 35.18), (139.7, 35.69)


def _once(island, feats, **kw):
    kept, led = pt.once_per_plant(feats, island, **kw)
    return [(r, f["properties"].get("name")) for r, f in kept], led


def test_plant_in_two_files_is_connected_once_to_its_own_island():
    feats = [("tokyo", _point(*NAGOYA, 1, name="甲")), ("chubu", _point(*NAGOYA, 1, name="甲"))]
    kept, led = _once("west", feats)
    assert kept == [("chubu", "甲")] and led["copies_dropped"] == 1          # 領土の地域のファイルの写しを残す
    kept, led = _once("east", feats)
    assert kept == [] and led["to_other_island"] == 1


def test_plant_only_in_the_neighbours_file_is_still_connected():
    kept, led = _once("west", [("tokyo", _point(*NAGOYA, 1, name="甲"))])
    assert kept == [("tokyo", "甲")] and led["from_other_island"] == 1


def test_own_line_decides_the_island_before_the_place():
    feats = [("chubu", _point(*NAGOYA, 1, name="甲"))]
    assert _once("east", feats, terminal_islands=lambda site: {"east"})[0] == [("chubu", "甲")]
    assert _once("west", feats, terminal_islands=lambda site: {"east"})[0] == []


def test_second_feature_of_the_same_yard_is_counted_once_and_the_known_capacity_is_kept():
    feats = [("tokyo", _point(*TOKYO, 1, name="甲")), ("tokyo", _point(*TOKYO, 2, name="甲の別棟", plant_site="w1", capacity_mw=80))]
    assert _once("east", feats)[0] == [("tokyo", "甲の別棟")]
    both = [feats[0], ("tokyo", _point(139.75, 35.6, 2, name="隣の発電所"))]
    assert len(_once("east", both)[0]) == 2
    # 本体の出力も分かっていれば本体を残す(2 つ目の地物の出力は、発電所の一部のことがある)。出典の台帳に載るのが 2 つ目でも同じ
    feats[0][1]["properties"]["capacity_mw"] = 1450
    assert _once("east", feats)[0] == [("tokyo", "甲")]
    assert _once("east", feats[::-1], has_source=lambda region, lon, lat: False)[0] == [("tokyo", "甲")]


# ── 手の表とデータ ─────────────────────────────────────────────────────────
def test_manual_table_is_well_formed_and_carries_no_values():
    rows = mark.load_manual()
    assert len(rows) >= 25
    for r in rows:
        assert r.get("evidence") and bool(r.get("line")) != bool(r.get("substation")), r["site"]
        assert not r.get("line") or (20 < r["at"][0] < 46 and 122 < r["at"][1] < 154), r["site"]
        assert not re.search(r"\d\s*(MW|kW|万\s*kW)", r["evidence"]), r["site"]      # 公表の出力・潮流の値は書かない


def test_manual_table_points_at_features_that_exist():
    """表の番号と頂点が、データに本当にある(OSM の更新で番号が変わったら気づけるように)。"""
    lines, subs, plants = {}, set(), set()
    for region in mark.REGIONS:
        for layer in ("lines", "substations", "plants"):
            for name in (f"{region}_{layer}.geojson", f"{region}_{layer}_supplement.geojson"):
                doc = mark._read(str(ROOT / "data" / name))
                for f in (doc or {}).get("features") or []:
                    uid = mark._uid(f["properties"]) or mark._place_uid(f)
                    if layer == "lines":
                        lines[uid] = f["geometry"]["coordinates"]
                    else:
                        (subs if layer == "substations" else plants).add(uid)
    for r in mark.load_manual():
        assert str(r["site"]) in plants, r["site"]
        if r.get("substation"):
            assert str(r["substation"]) in subs, r["substation"]
        else:
            d = min(pt._km((c[1], c[0]), r["at"]) for c in lines[str(r["line"])])
            assert d <= pt.MATCH_KM, (r["line"], d)


def test_model_building_paths_use_the_outlets():
    kw = pf.model_attach_kwargs("east")
    assert kw["plant_terminals"] is True and kw["plant_home"] is True


@pytest.mark.parametrize("env,key", [("AJG_PLANT_TERMINALS", "plant_terminals"), ("AJG_PLANT_HOME", "plant_home")])
def test_switches_turn_the_interventions_off(monkeypatch, env, key):
    tag = pf.model_recipe_tag()
    monkeypatch.setenv(env, "0")
    assert pf.model_attach_kwargs("east")[key] is False
    assert pf.model_recipe_tag() != tag                    # 断面を使い回してよいかの印も変わる
