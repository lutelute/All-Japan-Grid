"""網を組むときの「根拠の要る」決まり(介入#66〜#87)を、合成の小さな網で確かめる(2026-12-22)。"""
import json

import pytest

from scripts.check_unverified_lines import adjacent_blocks
from src.powerflow import freq_membership as fm
from src.powerflow import snapped_topology as st
from src.powerflow.connectivity import compute_connectivity
from src.powerflow.service_state import out_of_service
from src.powerflow.snapped_topology import build_network_snapped
from src.powerflow.way_sections import split_sections
from src.topology.region_dedup import drop_copied_fragments, drop_covered_copies
from src.utils.voltage import parse_voltage_kv, voltage_values_kv

KM_LAT = 1 / 110.95                         # 1 km あたりの緯度


def _fc(features):
    return {"type": "FeatureCollection", "features": features}


def _line(coords, osm_id=None, **props):
    p = {"power": "line", **props}
    if osm_id:
        p.update(osm_id=osm_id, osm_type="way")
    return {"type": "Feature", "properties": p, "geometry": {"type": "LineString", "coordinates": coords}}


def _sub(lon, lat, osm_id=None, **props):
    p = {"power": "substation", **props}
    if osm_id:
        p.update(osm_id=osm_id, osm_type="node")
    return {"type": "Feature", "properties": p, "geometry": {"type": "Point", "coordinates": [lon, lat]}}


def _yard(lon, lat, osm_id=None, half=0.0005, **props):
    f = _sub(lon, lat, osm_id, **props)
    ring = [[lon - half, lat - half], [lon + half, lat - half], [lon + half, lat + half],
            [lon - half, lat + half], [lon - half, lat - half]]
    f["geometry"] = {"type": "Polygon", "coordinates": [ring]}
    return f


def _net(tmp_path, subs, lines, lines_supplement=(), region="testreg", **kw):
    d = tmp_path / "data"
    d.mkdir(exist_ok=True)
    (d / f"{region}_substations.geojson").write_text(json.dumps(_fc(subs)))
    (d / f"{region}_lines.geojson").write_text(json.dumps(_fc(lines)))
    if lines_supplement:
        (d / f"{region}_lines_supplement.geojson").write_text(json.dumps(_fc(list(lines_supplement))))
    return build_network_snapped(region, data_dir=str(d), **kw)


def _linked(net, sub_index):
    """その変電所に着いた線(変電所の中の変圧器は除く)。"""
    key = f"testreg_sub_{sub_index}"
    return [ln for ln in net.transmission_lines if "_xfmr_" not in ln.id
            and any(e.split("@")[0] == key for e in (ln.from_substation_id, ln.to_substation_id))]


# ── 電圧タグの読み方 ─────────────────────────────────────────────────────
@pytest.mark.parametrize("raw,values", [
    ("66000", [66.0]), ("66000;6600", [66.0, 6.6]), ("66000:6600", [66.0, 6.6]),
    ("66000；6000", [66.0, 6.0]), ("154000/66000", [154.0, 66.0]), ("154", [154.0]),
    ("100", [0.1]), ("50", []), ("60", []), ("dc1500", []), (None, []), ("", []),
])
def test_voltage_tag_values(raw, values):
    assert voltage_values_kv(raw) == values
    assert parse_voltage_kv(raw) == (max(values) if values else None)


# ── 1 本の way の区間ごとの電圧(#74) ───────────────────────────────────────
def test_way_is_split_by_voltage_sections():
    co = [[135.0 + 0.01 * i, 35.0] for i in range(5)]
    sec = [{"from": co[0], "to": co[2], "voltage": "154000", "name": "甲線"},
           {"from": co[2], "to": co[3], "voltage": "cut"}]
    out = split_sections([_line(co, 1, voltage_sections=json.dumps(sec))])
    got = [(f["properties"].get("voltage"), f["properties"].get("name"), len(f["geometry"]["coordinates"]))
           for f in out]
    assert got == [("154000", "甲線", 3), (None, None, 2)]          # 継ぎ目の区間は線にしない。残りは電圧なしのまま
    assert all("voltage_sections" not in f["properties"] for f in out)


def test_way_that_is_cut_as_a_whole_leaves_no_line():
    """二重に描かれた線や、写真でも公表の表でも確かめられない線は、全体を cut にして網に入れない(#74)。"""
    co = [[135.0 + 0.01 * i, 35.0] for i in range(4)]
    whole = [{"from": co[0], "to": co[-1], "voltage": "cut"}]
    assert split_sections([_line(co, 1, voltage="500000", voltage_sections=json.dumps(whole))]) == []
    elsewhere = [{"from": [136.0, 35.0], "to": [136.1, 35.0], "voltage": "cut"}]      # way の形が変わって当たらない
    assert len(split_sections([_line(co, 1, voltage="500000", voltage_sections=json.dumps(elsewhere))])) == 1


def test_sections_carry_their_own_circuits_and_public_names():
    """区間ごとに、公表の回線数(併架は電圧の並びの順)と線名を持つ。無い区間は way のタグのまま(#74・#85)。"""
    co = [[135.0 + 0.01 * i, 35.0] for i in range(5)]
    sec = [{"from": co[0], "to": co[2], "voltage": "77000;22000", "name": "甲線;乙線", "circuits": "2;1"},
           {"from": co[2], "to": co[3], "voltage": "22000", "name": "乙線"}]
    out = split_sections([_line(co, 1, name="丙線", circuits="4", voltage_sections=json.dumps(sec))])
    got = [(p.get("voltage"), p["name"], p.get("_name_source"), p["circuits"])
           for p in (f["properties"] for f in out)]
    assert got == [("77000;22000", "甲線;乙線", "utility_disclosure", "2;1"),
                   ("22000", "乙線", "utility_disclosure", "4"), (None, "丙線", None, "4")]


@pytest.mark.parametrize("source,kept", [("utility_disclosure", "utility_disclosure"), (None, None)])
def test_circuits_of_a_section_carry_the_source_of_the_sections(source, kept):
    """区間の回線数の出どころは、区間を決めた資料。way のタグの回線数は元の値として残す(#85)。"""
    co = [[135.0 + 0.01 * i, 35.0] for i in range(5)]
    sec = [{"from": co[0], "to": co[2], "voltage": "77000", "name": "甲線", "circuits": "2"},
           {"from": co[2], "to": co[3], "voltage": "77000", "name": "乙線"}]
    props = {"_src:voltage_sections": source} if source else {}
    first, second, rest = (f["properties"] for f in split_sections(
        [_line(co, 1, name="丙線", voltage="77000", circuits="4", voltage_sections=json.dumps(sec), **props)]))
    assert (first["circuits"], first.get("_src:circuits")) == ("2", kept)
    assert first.get("_osm:circuits") == ("4" if source else None)
    assert [(p["circuits"], p.get("_src:circuits")) for p in (second, rest)] == [("4", None)] * 2      # 回線数を決めていない区間


def test_section_with_a_voltage_is_a_line_in_use():
    """way 全体に「使っている線か確かめられない」印があっても、電圧を確かめた区間には効かない(#74・#86)。"""
    co = [[135.0 + 0.01 * i, 35.0] for i in range(4)]
    sec = [{"from": co[0], "to": co[1], "voltage": "77000", "name": "甲線"}]
    out = split_sections([_line(co, 1, service_state="unverified", voltage_sections=json.dumps(sec))])
    assert [(p.get("voltage"), p.get("service_state")) for p in (f["properties"] for f in out)] == [
        ("77000", None), (None, "unverified")]
    idle, _ = split_sections([_line(co, 1, service_state="out_of_service", voltage_sections=json.dumps(sec))])
    assert idle["properties"]["service_state"] == "out_of_service"         # いまは無い線は、区間があっても無い


# ── 周波数の所属(#66・#67) ──────────────────────────────────────────────
def test_wrong_frequency_tag_loses_to_operator_and_place():
    aichi = (35.0, 137.1)
    p = {"frequency": "50", "operator": "中部電力パワーグリッド"}
    assert fm.own_evidence(p, aichi) == {60}
    assert fm.own_evidence({"frequency": "50"}, aichi) == {50}       # 会社名が無ければタグに従う
    assert fm.own_evidence({**p, "_src:frequency": "utility_disclosure"}, aichi) == {50}     # 根拠つきの値は覆さない


def test_shared_tower_does_not_tell_the_frequency_of_another_class():
    """級の違う線は、同じ鉄塔を通っていてもつながっていないので、周波数の手がかりにしない(#67)。富士川の東の岩渕-沼津線
    (JR 東海、77 kV、60 Hz)は、154 kV の富士川線(50 Hz)と鉄塔を 1 基共用していて、東西の両方の網に入っていた。"""
    def member(hz, region, *others):
        return fm.line_membership([way, *others], lambda f: [(y, x) for x, y in f["geometry"]["coordinates"]], hz, region)[0]
    way = _line([[138.85, 35.16], [138.70, 35.20], [138.61, 35.135]], 1, voltage="77000", operator="東海旅客鉄道")
    end = _line([[138.61, 35.135], [138.50, 35.14]], 2, voltage="154000;77000", frequency="60")
    tower = [[138.70, 35.25], [138.70, 35.20], [138.70, 35.10]]
    upper = _line(tower, 3, voltage="154000", frequency="50")
    assert (member(50, "tokyo", end, upper), member(60, "chubu", end, upper)) == (False, True)
    same = _line(tower, 3, voltage="77000", frequency="50")            # 級が同じなら、つながっているかもしれない → 場所で決める
    assert member(50, "tokyo", end, same) and member(60, "chubu", end, same)


def test_facility_on_the_other_island_is_left_to_its_own_region():
    shimokita, sapporo = (41.3, 141.2), (43.0, 141.35)
    assert fm.in_other_island([shimokita], "hokkaido") and not fm.in_other_island([shimokita], "tohoku")
    assert fm.in_other_island([sapporo], "tohoku") and not fm.in_other_island([sapporo], "hokkaido")
    assert not fm.in_other_island([sapporo], "testreg") and not fm.enabled("testreg")


# ── 推測の引込(#77) ─────────────────────────────────────────────────────
def _tip(km):
    """変電所(35.0)の北に、南の端が km だけ離れた 66 kV の線。"""
    return [[135.0, 35.0 + km * KM_LAT], [135.0, 35.0 + (km + 3) * KM_LAT], [135.0, 35.0 + (km + 6) * KM_LAT]]


@pytest.mark.parametrize("km,rules,linked", [
    (0.8, None, True), (1.2, None, False), (1.2, "legacy", True)])
def test_tip_is_led_in_only_within_the_supported_distance(tmp_path, km, rules, linked):
    """敷地から 0.6 km までは線の端がそのまま着く。その先 0.75 km までが「推測の引込」。"""
    net = _net(tmp_path, [_yard(135.0, 35.0, 1, name="甲山変電所", voltage="66000")],
               [_line(_tip(km), 11, voltage="66000")], leadin_rules=rules)
    assert bool(_linked(net, 0)) is linked
    assert [x["kind"] for x in net.leadins] == (["tip"] if linked else [])


@pytest.mark.parametrize("rule,circuits", [(None, 2), ("legacy", 1)])
def test_led_in_end_keeps_the_circuits_of_its_line(tmp_path, monkeypatch, rule, circuits):
    """線の端から変電所までの推測の引込は同じ線の続きなので、回線数も線に合わせる(#85)。発電所の構内の点は縮約しない
    ので、引込が 1 本の枝として残る。前の決め方は、2 回線の線の最後の数百 m を 1 回線にしていた。"""
    if rule:
        monkeypatch.setenv("AGJ_CIRCUIT_RULE", rule)
    at_plant = json.dumps([{"at": _tip(0.8)[0], "site": "w7"}])
    line = _line(_tip(0.8), 11, voltage="66000", circuits="2", plant_sites=at_plant)
    net = _net(tmp_path, [_yard(135.0, 35.0, 1, name="甲山変電所", voltage="66000")], [line])
    assert [(ln.name, ln.num_parallel) for ln in _linked(net, 0)] == [("leadin", circuits)]


def test_tip_does_not_enter_a_substation_without_that_class(tmp_path):
    subs = [_yard(135.0, 35.0, 1, name="甲山変電所", voltage="66000;6600")]
    lines = [_line(_tip(0.8), 11, voltage="220000")]
    assert _linked(_net(tmp_path, subs, lines), 0) == []
    assert _linked(_net(tmp_path, subs, lines, leadin_rules="legacy"), 0)      # 前の決め方は 66 kV の所に 220 kV を入れていた


def test_machine_made_line_name_is_not_connection_evidence(tmp_path):
    subs = [_yard(135.0, 35.0, 1, name="甲山変電所", voltage="66000"),
            _yard(135.0, 35.2, 2, name="乙川変電所", voltage="66000")]
    co = _tip(2.5)
    made = [_line(co, 11, voltage="66000", name="甲山変電所~乙川変電所線", _name_source="endpoints")]
    real = [_line(co, 11, voltage="66000", name="甲山変電所~乙川変電所線")]
    assert _linked(_net(tmp_path, subs, made, leadin_rules="wide"), 0) == []
    assert _linked(_net(tmp_path, subs, real, leadin_rules="wide"), 0)
    assert _linked(_net(tmp_path, subs, made, leadin_rules="legacy"), 0)


def test_name_from_the_public_table_is_shown_but_is_not_connection_evidence(tmp_path):
    """公表の表から付けた線名は枝の名前になるが、同じ名前の変電所へ線を延ばす証拠にはしない。
    同じ名前を実名として持つ別の線の扱いは変わらない。"""
    subs = [_yard(135.0, 35.0, 1, name="甲山変電所", voltage="66000"),
            _yard(135.0, 35.4, 2, name="乙川変電所", voltage="66000")]
    given = _line(_tip(2.5), 11, voltage="66000", name="甲山線", _name_source="utility_disclosure")
    real = _line([[135.0, 35.4 + k * KM_LAT] for k in (2.5, 5.5, 8.5)], 12, voltage="66000", name="乙川線")
    twin = _line([[135.3, 35.4], [135.3, 35.45]], 13, voltage="66000", name="乙川線", _name_source="utility_disclosure")
    net = _net(tmp_path, subs, [given, real, twin], leadin_rules="wide")
    assert _linked(net, 0) == [] and _linked(net, 1)
    assert {"甲山線", "乙川線"} <= {ln.name for ln in net.transmission_lines}


def test_real_line_name_wins_over_machine_made_name():
    made, public = st._MadeName("東京電力パワーグリッド 66.0kV線"), st._PublicName("甲線")
    assert st._better_name(made, "乙線") == "乙線" and st._better_name(made, public) == "甲線"
    assert st._better_name("乙線", public) == "乙線" and st._better_name(public, "乙線") == "甲線"      # どちらも実在の線名なら先のもの
    assert st._better_name(None, made) == made and st._better_name(made, None) == made


@pytest.mark.parametrize("km,volt,sub_volt,name,linked", [
    (0.25, "66000", None, "丙野変電所", True),        # 級は分からないが、66 kV の線がすぐ脇を通る
    (0.25, "275000", None, "丙野変電所", False),      # 級の分からない変電所を 275 kV の線には着けない
    (0.25, "275000", "275000", "丙野変電所", True),
    (0.6, "66000", "66000", "丙野変電所", False),
    (0.25, "66000", None, "丙野き電区分所", False)])   # き電区分所は送電線から受電しない
def test_substation_without_line_taps_only_a_line_beside_it(tmp_path, km, volt, sub_volt, name, linked):
    y = 35.0 + km * KM_LAT
    lines = [_line([[134.95, y], [134.98, y], [135.02, y], [135.05, y]], 11, voltage=volt)]
    subs = [_yard(135.0, 35.0, 1, name=name, **({"voltage": sub_volt} if sub_volt else {}))]
    assert bool(_linked(_net(tmp_path, subs, lines, leadin_rules="wide"), 0)) is linked
    assert _linked(_net(tmp_path, subs, lines), 0) == []          # 裏付けは 0.3 km でも半分ほどなので、既定では着けない


@pytest.mark.parametrize("shape", [_sub, _yard])
def test_high_voltage_line_passing_near_is_not_a_supply(tmp_path, shape):
    """級の手がかりが「0.25 km 先を通る 275 kV の線」しか無い変電所(地下鉄の変電所など)には、その線を着けない。

    0.28 km 先を 66 kV の線が通っていれば、そちらから受ける(#77)。
    """
    subs = [shape(135.0, 35.0, 1, name="丙野変電所"), _yard(135.5, 35.5, 2, name="遠野変電所")]
    trunk = _beside("275000", 11, 35.0 + 0.25 * KM_LAT)
    assert _linked(_net(tmp_path, subs, [trunk], leadin_rules="wide"), 0) == []
    net = _net(tmp_path, subs, [trunk, _beside("66000", 12, 35.0 - 0.28 * KM_LAT)], leadin_rules="wide")
    assert _linked(net, 0) and {round(ln.voltage_kv) for ln in _linked(net, 0)} == {66}


# ── 点と線の距離の測り方 ────────────────────────────────────────────────
def _slanted(deg, km, reach=(-2.0, 1.0)):
    """(35.0, 135.0) から km だけ離れて、東から反時計回りに deg 度の向きへ通る直線の両端 [経度, 緯度]。"""
    import math
    u, k = (math.cos(math.radians(deg)), math.sin(math.radians(deg))), 111.32 * math.cos(math.radians(35.0))
    return [[135.0 + (t * u[0] + km * u[1]) / k, 35.0 + (t * u[1] - km * u[0]) * KM_LAT] for t in reach]


@pytest.mark.parametrize("deg", [0, 28, 60, 90, 118, 150])
def test_distance_to_a_line_does_not_depend_on_its_direction(deg):
    p, q = ((la, lo) for lo, la in _slanted(deg, 0.3))
    d, t = st._segment_distance_km(35.0, 135.0, p, q)
    assert d == pytest.approx(0.3, rel=1e-3) and t == pytest.approx(2 / 3, rel=1e-3)
    d, t = st._segment_distance_km(35.0, 135.0, q, p)
    assert d == pytest.approx(0.3, rel=1e-3) and t == pytest.approx(1 / 3, rel=1e-3)
    grid = st._SegmentGrid([(p, q), ((36.0, 135.0), (36.1, 135.0))], 0.3)
    assert list(grid.near(35.0, 135.0)) == [0]


@pytest.mark.parametrize("deg,km,linked", [
    (90, 0.10, True), (90, 0.18, False),        # 南北の線。前の式では 0.18 km を 0.11 km と測っていた
    (28, 0.10, True), (28, 0.18, False),        # 前の式では 0.10 km を 0.19 km と測っていた
    (0, 0.10, True), (0, 0.18, False)])
def test_end_of_a_line_joins_a_passing_line_by_the_real_distance(tmp_path, deg, km, linked):
    """線の端から 0.12 km 以内を通る同じ級の線にだけ着ける。線の向きで変わらない。"""
    away = _slanted(deg + 90, 0.0, (0.0, 3.0))                  # 通り過ぎる線から離れていく向き
    net = _net(tmp_path, [], [_line(_slanted(deg, km), 1, voltage="66000"), _line(away, 2, voltage="66000")])
    assert _reach(net, "w1", "w2") is linked


def test_end_of_a_line_does_not_turn_back_to_its_own_line(tmp_path, monkeypatch):
    """短い区間でできた線の端を、自分の線の手前の頂点へ寄せない(#77)。寄せると輪ができるだけで、変電所への引込が試されない。"""
    cable = [[135.0, 35.0 - (0.72 + 0.05 * i) * KM_LAT] for i in range(8, -1, -1)]     # 敷地の 0.67 km 手前で終わる
    subs = [_yard(135.0, 35.0, 1, name="丙野変電所", voltage="66000")]
    lines = [_line([[135.0, 34.9], *cable], 11, voltage="66000")]
    net = _net(tmp_path, subs, lines)
    assert net.tees == [] and [x["kind"] for x in net.leadins] == ["tip"] and _linked(net, 0)
    monkeypatch.setenv("AGJ_LEADIN", "legacy")
    assert [x["kind"] for x in _net(tmp_path, subs, lines).tees] == ["tap"]


@pytest.mark.parametrize("ahead,joined", [(0.0, False), (1.5, True)])
def test_end_of_a_line_joins_only_a_line_it_has_not_reached_yet(tmp_path, ahead, joined):
    """すぐ手前で分かれてきた線へは戻らない。ずっと先で触れているだけの線には、端から 0.12 km 以内なら着ける。"""
    y = lambda km: 35.0 + km * KM_LAT                           # noqa: E731
    main = [[134.95, 35.0], [135.0, 35.0], [135.05, 35.0]]
    spur = [[135.0, 35.0], [135.0 + 0.0002, y(0.05)], [135.0 + 0.0004, y(0.1)]]
    if ahead:                                                   # 大回りして、本線の別の所の 0.1 km 手前まで戻る線
        spur = [[135.0, 35.0], [135.0, y(ahead)], [135.03, y(ahead)], [135.03, y(0.1)]]
    net = _net(tmp_path, [], [_line(main, 11, voltage="66000"), _line(spur, 12, voltage="66000")])
    assert bool(net.tees) is joined


def test_end_of_a_line_is_not_led_back_to_the_substation_it_came_from(tmp_path, monkeypatch):
    """線の端が、自分の出てきた変電所の近くに戻って終わっても、そこへは引き込まない(#77)。端の行き先は別にある。
    別の変電所から来た線の端なら、これまでどおり引き込む。"""
    y = lambda km: 35.0 + km * KM_LAT                           # noqa: E731
    subs = [_yard(135.0, 35.0, 1, name="甲山変電所", voltage="66000"),
            _yard(135.1, 35.0, 2, name="乙川変電所", voltage="66000")]
    back = _line([[135.0, 35.0], [135.04, 35.0], [135.04, y(0.75)], [135.0, y(0.75)]], 11, voltage="66000")
    assert _net(tmp_path, subs, [back]).leadins == []
    two = [_line([[135.0, 35.0], [135.1, 35.0]], 12, voltage="66000"),
           _line([[135.1, 35.0], [135.1, y(3)], [135.0, y(3)], [135.0, y(0.75)]], 13, voltage="66000")]
    net = _net(tmp_path, subs, two)
    assert [(x["kind"], x["sub"]) for x in net.leadins] == [("tip", "testreg_sub_0")]
    monkeypatch.setenv("AGJ_LEADIN", "legacy")
    assert [x["kind"] for x in _net(tmp_path, subs, [back]).leadins] == ["tip"]


def test_name_binds_the_end_to_the_other_substation_of_the_name(tmp_path):
    """「甲山変電所~乙川変電所線」の端は、線が出てきた甲山ではなく、まだ着いていない乙川へ結ぶ(#77)。"""
    subs = [_yard(135.0, 35.0, 1, name="甲山変電所", voltage="66000"),
            _yard(135.05, 35.0, 2, name="乙川変電所", voltage="66000")]
    line = _line([[135.0, 35.0], [135.01, 35.0], [135.0165, 35.0]], 11, voltage="66000", name="甲山変電所~乙川変電所線")
    net = _net(tmp_path, subs, [line], leadin_rules="wide")
    assert [(x["kind"], x["sub"]) for x in net.leadins] == [("name", "testreg_sub_1")]
    assert _net(tmp_path, subs, [line]).leadins == []             # 線名だけの結びも、既定では入れない


@pytest.mark.parametrize("region,guessed", [("kansai", True), ("chugoku", False)])
def test_line_cut_at_the_regional_border_is_not_guessed(tmp_path, region, guessed):
    """地域のファイルは四角い抜き出しなので、隣の地域に入った所で線が途切れて見える。続きは領土の地域のファイルに
    あるので、推測の寄せ・引込は領土(ここでは関西)の網でだけ行う(#77)。"""
    y = lambda km: 35.0 + km * KM_LAT                           # noqa: E731
    subs = [_yard(135.0, 35.0, 1, name="甲山変電所", voltage="66000"),                       # 線の端 → 変電所
            _yard(135.1, 35.0, 2, name="乙川変電所", voltage="66000")]                       # 変電所 → 通る線
    lines = [_line(_tip(0.8), 11, voltage="66000"),
             _line([[135.05, y(0.2)], [135.15, y(0.2)]], 12, voltage="66000"),
             _line([[135.2, 35.0], [135.25, 35.0]], 13, voltage="66000"),
             _line([[135.225, y(5)], [135.225, y(0.08)]], 14, voltage="66000")]              # 線の端 → 通る線
    for rules, kinds in (("wide", ["tap", "tip"]), (None, ["tip"])):      # 変電所 → 通る線(tap)は広い決まりだけ
        net = _net(tmp_path, subs, lines, region=region, leadin_rules=rules)
        assert sorted(x["kind"] for x in net.leadins) == (kinds if guessed else [])
        assert [x["kind"] for x in net.tees] == (["tap"] if guessed else [])


@pytest.mark.parametrize("deg,km,linked", [(90, 0.25, True), (90, 0.45, False), (28, 0.25, True), (28, 0.45, False)])
def test_substation_taps_a_passing_line_by_the_real_distance(tmp_path, deg, km, linked):
    net = _net(tmp_path, [_yard(135.0, 35.0, 1, name="丙野変電所", voltage="66000")],
               [_line(_slanted(deg, km), 1, voltage="66000")], leadin_rules="wide")
    assert bool(_linked(net, 0)) is linked


@pytest.mark.parametrize("kind,linked", [("distribution", True), ("minor_distribution", False)])
def test_small_distribution_box_is_not_guessed_onto_a_grid_line(tmp_path, kind, linked):
    """配電用の小さな箱・小屋には、そばを通る送電線を推測で着けない(#77)。線の端が敷地にあれば、これまでどおり着く。"""
    box = _yard(135.0, 35.0, 1, name="丙野配電塔", voltage="66000", substation=kind)
    near = [_beside("66000", 11, 35.0 + 0.25 * KM_LAT)]
    assert bool(_linked(_net(tmp_path, [box], near, leadin_rules="wide"), 0)) is linked
    assert _linked(_net(tmp_path, [box], [_line([[135.0, 35.0], [135.0, 34.95]], 12, voltage="66000")]), 0)


def test_railway_feeder_of_25_kv_is_not_a_grid_line(tmp_path):
    """25 kV は新幹線の電車線の電圧(単相)で、三相の送電線には無い(#71)。22 kV の線は入れる。"""
    lines = [_line([[135.0, 35.0 + i / 10], [135.1, 35.0 + i / 10]], i + 1, voltage=v)
             for i, v in enumerate(("66000", "25000", "22000"))]
    assert {w for ln in _net(tmp_path, [], lines).transmission_lines for w in ln.ways} == {"w1", "w3"}


# ── 変電所のそばを通り過ぎる線(#73・#78) ─────────────────────────────────
def _beside(volt, osm_id, y=35.0 + 0.1 * KM_LAT):
    """変電所(135.0, 35.0)の 0.1 km 北を東西に通り過ぎる線。鉄塔が変電所の真横にある。"""
    return _line([[134.95, y], [135.0, y], [135.05, y]], osm_id, voltage=volt)


def _classes(net):
    return sorted({round(s.voltage_kv) for s in net.substations if s.id.split("@")[0] == "testreg_sub_0"
                   and _linked(net, 0)})


def test_passing_line_of_an_unlisted_class_does_not_make_a_bus(tmp_path, monkeypatch):
    """公表の電圧が 66 kV の変電所の脇を 275 kV の線が通っても、275 kV の母線と変圧器は作らない(#73)。"""
    into = _line([[135.0, 35.0], [135.0, 34.95]], 12, voltage="66000")
    subs = [_yard(135.0, 35.0, 1, name="甲山変電所", listed_voltage="66000")]
    assert _classes(_net(tmp_path, subs, [_beside("275000", 11), into])) == [66]
    monkeypatch.setenv("AGJ_LISTED_VOLTAGE", "off")
    monkeypatch.setenv("AGJ_SITE_CLASS", "off")
    assert _classes(_net(tmp_path, subs, [_beside("275000", 11), into])) == [66, 275]


def test_unlisted_substation_takes_the_class_of_the_line_ending_there(tmp_path):
    """公表の一覧に無い変電所は、そこで終わる線の級だけを持つ(#78)。"""
    into = _line([[135.0, 35.0], [135.0, 34.95]], 12, voltage="66000")
    subs = [_yard(135.0, 35.0, 1, name="丙野変電所")]
    assert _classes(_net(tmp_path, subs, [_beside("275000", 11), into])) == [66]
    # 終わる線が無ければ、そばを通る線のうち低いほうから受ける
    y = 35.0 - 0.1 * KM_LAT
    assert _classes(_net(tmp_path, subs, [_beside("275000", 11), _beside("66000", 12, y)])) == [66]
    # 電圧タグのある変電所は、タグの級と、敷地の中で終わる線の級
    subs = [_yard(135.0, 35.0, 1, name="丙野変電所", voltage="154000")]
    assert _classes(_net(tmp_path, subs, [_beside("275000", 11), _beside("154000", 13, y), into])) == [66, 154]


def test_supplement_line_ends_exactly_where_it_says(tmp_path):
    """根拠つきで足した線の端は、近くの変電所へ寄せない(需要家の端が隣の変電所に化けない)。"""
    subs = [_yard(135.0, 35.0, 1, name="甲変電所", voltage="66000")]
    far = _line([[135.1, 35.0], [135.0, 35.0 + 0.5 * KM_LAT]], voltage="66000", supplement_source="utility_disclosure")
    net = _net(tmp_path, subs, [], [far])
    assert _linked(net, 0) == [] and net.leadins == []
    into = _line([[135.1, 35.0], [135.0, 35.0]], voltage="66000", supplement_source="gsi_trace")
    assert _linked(_net(tmp_path, subs, [], [into]), 0)


@pytest.mark.parametrize("source,ends_only,rules,linked", [
    ("gsi", None, "wide", True), ("straight", None, "wide", False), ("gsi", "yes", "wide", False),
    ("straight", None, "legacy", True), ("gsi", "yes", "legacy", True)])
def test_nothing_is_tapped_to_a_line_drawn_straight(tmp_path, source, ends_only, rules, linked):
    """道筋が分からず直線で引いた線は、そこを通っていない。そばの変電所も行き止まりの線も寄せない(#77)。

    線形はあっても両端だけをつなぐと決めた線(``ends_only``)も同じ。
    """
    y = 35.0 + 0.2 * KM_LAT
    link = _line([[134.95, y], [135.05, y]], voltage="66000", supplement_source="utility_disclosure",
                 geometry_source=source, ends_only=ends_only)
    net = _net(tmp_path, [_yard(135.0, 35.0, 1, name="丙野変電所", voltage="66000")], [], [link], leadin_rules=rules)
    assert bool(_linked(net, 0)) is linked
    stub = _line([[134.98, y - 0.05 * KM_LAT], [134.98, 34.95]], 12, voltage="66000")      # 0.05 km 手前で終わる線
    net = _net(tmp_path, [], [stub], [link], leadin_rules=rules)
    joined = any("w12" in ln.ways and len(ln.ways) > 1 for ln in net.transmission_lines)
    assert joined is linked                                 # 寄せれば、2 つの線が 1 本につながる


@pytest.mark.parametrize("location,step,rules,linked", [
    ("underground", 0.1, "wide", False), ("underground", 0.1, "legacy", True),
    ("underground", 0.002, "wide", True), ("overhead", 0.1, "wide", True)])
def test_nothing_is_tapped_to_a_long_straight_cable(tmp_path, location, step, rules, linked):
    """両端の変電所を直線で結んだだけの地中線には、そばの変電所を着けない。頂点が細かく打たれた地中線と架空線は別(#77)。"""
    y = 35.0 + 0.2 * KM_LAT
    n = round(0.1 / step)
    way = _line([[134.95 + step * i, y] for i in range(n + 1)], 11, voltage="66000", location=location)
    net = _net(tmp_path, [_yard(135.0, 35.0, 1, name="丙野変電所", voltage="66000")], [way], leadin_rules=rules)
    assert bool(_linked(net, 0)) is linked


@pytest.mark.parametrize("km, tag, linked", [(0.25, None, True), (0.35, None, False), (0.35, "66000", True)])
def test_point_site_is_not_guessed_onto_a_far_passing_line(tmp_path, km, tag, linked):
    """敷地の形が無く、電圧も分からない点だけの変電所には、0.3 km より遠くを通る線を推測で着けない(#77)。"""
    y = 35.0 + km * KM_LAT
    way = _line([[134.95, y], [135.0, y], [135.05, y]], 11, voltage="66000")
    subs = [_sub(135.0, 35.0, 1, name="点だけの変電所", **({"voltage": tag} if tag else {})),
            _yard(135.5, 35.0, 2)]
    assert bool(_linked(_net(tmp_path, subs, [way]), 0)) is linked


@pytest.mark.parametrize("rule,through", [("on", True), ("off", False)])
def test_line_known_to_pass_by_is_not_landed(tmp_path, monkeypatch, rule, through):
    """公表の表で行き先に入っていない変電所には、敷地の中で way が継がれていても着けない(#81)。"""
    monkeypatch.setenv("AGJ_PASS_BY", rule)
    subs = [_yard(135.0, 35.0, 1), _yard(135.05, 35.0, 2), _yard(135.1, 35.0, 3), _yard(135.05, 35.05, 4)]
    lines = [_line([[135.0, 35.0], [135.0497, 35.0]], 10, voltage="275000", name="甲乙線", passes_by="n2"),
             _line([[135.0503, 35.0], [135.1, 35.0]], 11, voltage="275000", name="甲乙線", passes_by="n2;n99"),
             _line([[135.05, 35.05], [135.05, 35.0]], 12, voltage="275000", name="丙線")]
    net = _net(tmp_path, subs, lines)
    assert [sorted(ln.ways) for ln in _linked(net, 1)] == ([["w12"]] if through else [["w10"], ["w11"], ["w12"]])
    ends = [{ln.from_substation_id, ln.to_substation_id} for ln in net.transmission_lines
            if {"w10", "w11"} <= set(ln.ways)]
    assert ends == ([{"testreg_sub_0", "testreg_sub_2"}] if through else [])


@pytest.mark.parametrize("passes,through", [("n2", True), ("", False)])
def test_service_line_from_a_passing_line_keeps_its_joint(tmp_path, passes, through):
    """幹線が変電所の脇を通り過ぎ、脇の鉄塔から引込線が下りる(姫島・樽川水力)。幹線に着けた引込線の端を
    変電所に着けると、引込線の両端が同じ変電所になって消え、変電所が孤立する(#81)。"""
    tower = [135.05, 35.0 + 0.06 * KM_LAT]                    # 敷地の縁から 10 m ほど
    subs = [_yard(135.0, 35.0, 1), _yard(135.05, 35.0, 2), _yard(135.1, 35.0, 3)]
    trunk = _line([[135.0, 35.0], tower, [135.1, 35.0]], 10, voltage="77000", passes_by=passes)
    lead = _line([tower, [135.05, 35.0]], voltage="77000", name="丙支線", geometry_source="straight",
                 supplement_source="utility_disclosure")
    net = _net(tmp_path, subs, [trunk], [lead])
    into = _linked(net, 1)
    assert [ln.name for ln in into if "w10" not in ln.ways] == (["丙支線"] if through else [])
    assert any("w10" in ln.ways for ln in into) is not through      # 幹線そのものは着かない
    assert _linked(net, 0) and _linked(net, 2)


@pytest.mark.parametrize("passes, near, far", [("", 1, 0), ("n1", 0, 0), ("n9", 1, 0)])
def test_end_of_a_passing_line_is_not_guessed_to_the_next_yard(tmp_path, passes, near, far):
    """いちばん近い変電所に着けないと決めた線の端は、次に近い変電所へも推測で引き込まない(#81)。

    豊島変電所の脇で終わる公表に無い線を素通りにすると、0.6 km 先の地下鉄の変電所へ着いていた。
    """
    tip = [135.0, 35.0 + 0.2 * KM_LAT]
    subs = [_yard(135.0, 35.0, 1, name="甲変電所", listed_voltage="275000"),
            _yard(135.0, 35.0 + 0.7 * KM_LAT, 2, name="地下鉄乙変電所")]
    into = _line([[135.1, 35.0], tip], 10, voltage="275000", passes_by=passes)
    net = _net(tmp_path, subs, [into])
    assert (len(_linked(net, 0)), len(_linked(net, 1))) == (near, far)


@pytest.mark.parametrize("passes,landed", [("", [66, 154]), ("n1@154", [66]), ("n1@66", [154]), ("n1", [])])
def test_pass_by_can_name_one_voltage_of_a_shared_line(tmp_path, passes, landed):
    """1 本の地物に 2 つの級の線が載っていて、片方だけが通り過ぎる(新座に着く 275 kV 新座線と、通り過ぎる 154 kV 下清戸線など。#81)。"""
    into = _line([[135.0, 35.0], [135.0, 34.95]], 12, voltage="154000;66000", passes_by=passes)
    yard = _yard(135.0, 35.0, 1, name="甲変電所", listed_voltage="154000;66000")
    assert _classes(_net(tmp_path, [yard], [into])) == landed


def test_traction_supply_voltage_is_not_a_grid_class(tmp_path):
    """鉄道の変電所の 25 kV は電車線の電圧。タグの級に数えると、着いている 66 kV の線を断ってしまう(#71)。"""
    into = _line([[135.0, 35.0], [135.0, 34.95]], 12, voltage="66000")
    near = _beside("66000", 13, 35.0 - 0.1 * KM_LAT)
    rail = [_yard(135.0, 35.0, 1, name="甲き電変電所", substation="traction", voltage="25000")]
    assert _classes(_net(tmp_path, rail, [into])) == [66]
    assert _classes(_net(tmp_path, rail, [near])) == [66]
    grid = [_yard(135.0, 35.0, 1, name="甲変電所", voltage="22000")]          # 電力会社の変電所のタグはそのまま使う
    assert _classes(_net(tmp_path, grid, [near])) == []


@pytest.mark.parametrize("name, km, copies, left", [
    ("東内幸町変電所", 0.1, "1", 1),        # 敷地と点の両方で描かれた同じ変電所
    ("東内幸町変電所", 0.1, "0", 2),
    ("東内幸町変電所", 0.3, "1", 2),        # 離れていれば別の施設かもしれない
    ("西新橋変電所", 0.1, "1", 2),
])
def test_point_copy_of_a_yard_is_not_a_second_substation(tmp_path, monkeypatch, name, km, copies, left):
    monkeypatch.setenv("AJG_SUBSTATION_COPIES", copies)
    subs = [_yard(139.0, 35.0, 1, name="東内幸町変電所", voltage="275000"),
            _sub(139.0, 35.0 + km * KM_LAT, 2, name=name, voltage="275000")]
    net = _net(tmp_path, subs, [_line([[139.0, 35.0], [139.1, 35.0]], 3, voltage="275000")])
    assert len({s.uid for s in net.substations if s.uid}) == left


@pytest.mark.parametrize("second,copies,left", [
    (dict(at=0.0003, half=0.0001, name="甲変電所"), None, 2),                                   # 敷地の中の建物
    (dict(at=0.0003, half=0.0001, name="丙町変電所", _name_source="geocoded"), None, 2),          # 住所から付けた名前は証拠にしない
    (dict(at=0.0011, half=0.0005, name="甲変電所"), None, 2),                                   # 柵 1 つ(約 9 m)を挟んで隣り合う
    (dict(at=0.0003, half=0.0001, name="乙変電所"), None, 3),                                   # 実名が別
    (dict(at=0.0003, half=0.0001, name="甲変電所", substation="traction"), None, 3),             # 鉄道と電力会社
    (dict(at=0.0003, half=0.0001, name="甲変電所", operator="別会社"), None, 3),
    (dict(at=0.0014, half=0.0005, name="甲変電所"), None, 3),                                   # 36 m 離れている
    (dict(at=0.0003, half=0.0001, name="甲変電所"), "0", 3),                                    # 無効化
])
def test_second_outline_of_the_same_yard_is_not_a_second_substation(tmp_path, monkeypatch, second, copies, left):
    if copies is not None:
        monkeypatch.setenv("AJG_SUBSTATION_COPIES", copies)
    second = dict(second)
    at, half = second.pop("at"), second.pop("half")
    subs = [_yard(139.0, 36.0, 1, name="甲変電所", operator="会社", voltage="66000"),
            _yard(139.0 + at, 36.0, 2, half=half, **second),
            _yard(138.9, 36.0, 3, name="相手変電所", operator="会社", voltage="66000")]
    net = _net(tmp_path, subs, [_line([[138.9005, 36.0], [138.95, 36.0], [138.9995, 36.0]], 11, voltage="66000")])
    assert len([s for s in net.substations if "_sub_" in s.id]) == left
    assert net.site_twins == ([("n2", "n1")] if left == 2 else [])


@pytest.mark.parametrize("part_of,copies,uids", [
    ("n2", "1", {"n2", "n3"}), (None, "1", {"n1", "n2", "n3"}), ("n9", "1", {"n1", "n2", "n3"}), ("n2", "0", {"n1", "n2", "n3"})])
def test_station_drawn_as_two_yards_is_one_station(tmp_path, monkeypatch, part_of, copies, uids):
    """1 つの変電所が 2 つの敷地に描き分けられていて、part_of にもう片方の番号があれば、1 つの変電所にする(#75)。"""
    monkeypatch.setenv("AJG_SUBSTATION_COPIES", copies)
    south = _yard(139.0, 36.0, 1, name="甲変電所", voltage="66000", plant_sites='["w7"]')
    if part_of:
        south["properties"]["part_of"] = part_of
    subs = [south, _yard(139.0, 36.002, 2, name="甲変電所", voltage="275000;66000"),       # 残すほうが後に並んでいても同じ
            _yard(138.9, 36.0, 3, name="相手変電所", voltage="66000")]
    net = _net(tmp_path, subs, [_line([[138.9, 36.0], [139.0, 36.0]], 11, voltage="66000"),
                                _line([[139.0, 36.002], [139.0, 36.1]], 12, voltage="275000")])
    assert {s.uid for s in net.substations if s.uid} == uids
    if len(uids) == 2:
        assert [ln.ways for ln in _linked(net, 1) if ln.voltage_kv == 66.0] == [("w11",)]
        assert {p for s in net.substations if s.uid == "n2" for p in s.plants} == {"w7"}


@pytest.mark.parametrize("km,rules,linked", [(0.12, None, True), (0.3, None, False), (0.3, "legacy", True)])
def test_passing_vertex_binds_by_the_yard_not_by_the_centre(tmp_path, km, rules, linked):
    """敷地の形が分かっている変電所には、敷地から離れた途中の頂点を着けない(#77)。"""
    y = 35.0 + 0.0005 + km * KM_LAT                         # 敷地の縁からの距離
    subs = [_yard(135.0, 35.0, 1, name="甲変電所", voltage="66000")]
    net = _net(tmp_path, subs, [_beside("66000", 11, y)], leadin_rules=rules, tap_snap_km=0.0)
    passing = [ln for ln in _linked(net, 0) if ln.ways == ("w11",)]
    assert (len(passing) == 2) is linked                    # 着けば、その頂点で線が 2 本に分かれる


def test_supplement_line_does_not_enter_a_yard_without_that_class(tmp_path):
    """根拠つきで足した線でも、その変電所に無い級の線は、敷地の中で終わっていても着けない(#73)。"""
    into = _line([[135.1, 35.0], [135.0, 35.0]], voltage="154000", supplement_source="gsi_trace")
    assert _linked(_net(tmp_path, [_yard(135.0, 35.0, 1, name="甲変電所", listed_voltage="66000")], [], [into]), 0) == []
    assert _linked(_net(tmp_path, [_yard(135.0, 35.0, 1, name="甲変電所", listed_voltage="154000;66000")], [], [into]), 0)


# ── 地域のファイルの写し(#75) ───────────────────────────────────────────
def _node(lat, lon, region, sub=None):
    n = {"lat": lat, "lon": lon, "kv": 66.0, "region": region, "name": sub or ""}
    return dict(n, sub=1, uid=f"n{sub}") if sub else n


def _edge(a, b, *ways):
    return {"a": list(a), "b": list(b), "path": [list(a), list(b)], "kv": 66.0, "ways": list(ways)}


def _two_files():
    """本系統(東京の 4 点)と、同じ way w3 が東北のファイルで切れ端になったもの。"""
    p = [(37.0, 140.0 + 0.1 * i) for i in range(4)]
    frag = [(37.0, 140.2), (37.0, 140.2995)]                 # w3 の途中まで。端の点が違うので #58〜#60 では寄らない
    tokyo = {"nodes": [_node(*q, "tokyo") for q in p], "edges": [_edge(p[i], p[i + 1], f"w{i + 1}") for i in range(3)]}
    tohoku = {"nodes": [_node(*q, "tohoku") for q in frag], "edges": [_edge(*frag, "w3")]}
    return {"tokyo": tokyo, "tohoku": tohoku}, p, frag


def test_fragment_that_is_only_a_copy_is_dropped():
    col, p, frag = _two_files()
    main = {"east": {(round(a, 5), round(b, 5)) for a, b in p[:2] + p[3:]} | {(37.0, 140.2)}}
    col["tohoku"]["nodes"][0]["lat"] = frag[0][0] + 0.0001    # 本系統の点とは別の点
    col["tohoku"]["edges"][0]["a"] = [frag[0][0] + 0.0001, frag[0][1]]
    col["tohoku"]["edges"][0]["path"][0] = [frag[0][0] + 0.0001, frag[0][1]]
    out, led = drop_copied_fragments(col, main)
    assert led["n_fragments"] == 1 and out["tohoku"]["edges"] == [] and out["tohoku"]["nodes"] == []
    assert len(out["tokyo"]["edges"]) == 3


def test_fragment_with_a_line_of_its_own_is_kept():
    """1 本でも写しの無い線があれば、その塊は本物の切れ端なので残す。"""
    col, p, frag = _two_files()
    a = (37.0001, 140.2)
    col["tohoku"] = {"nodes": [_node(*a, "tohoku"), _node(*frag[1], "tohoku"), _node(37.05, 140.3, "tohoku")],
                     "edges": [_edge(a, frag[1], "w3"), _edge(frag[1], (37.05, 140.3), "w9")]}
    out, led = drop_copied_fragments(col, {"east": {(round(x, 5), round(y, 5)) for x, y in p}})
    assert led["n_fragments"] == 0 and len(out["tohoku"]["edges"]) == 2


def _two_overlapping_files(tohoku_goes_on=False, sub_at_end=False):
    """tokyo の線 A—B—C に、tohoku の抜き出しで切れた同じ線 A—B が重なっている。"""
    a, b, c = (36.0, 140.0), (36.1, 140.0), (36.3, 140.0)
    tokyo = {"nodes": [_node(*a, "tokyo", "甲変電所"), _node(*c, "tokyo", "乙変電所")],
             "edges": [dict(_edge(a, c, "w1"), path=[list(a), list(b), list(c)])]}
    tohoku = {"nodes": [_node(*a, "tohoku", "甲変電所"), _node(*b, "tohoku", "丙変電所" if sub_at_end else None)],
              "edges": [_edge(a, b, "w1")]}
    if tohoku_goes_on:
        d = (36.1, 140.2)
        tohoku["nodes"].append(_node(*d, "tohoku", "丁変電所"))
        tohoku["edges"].append(_edge(b, d, "w9"))
    return {"tokyo": tokyo, "tohoku": tohoku}


def test_copy_cut_at_the_edge_of_a_file_is_counted_once():
    out, led = drop_covered_copies(_two_overlapping_files())
    assert led["n_edges"] == 1 and out["tohoku"]["edges"] == []
    assert len(out["tokyo"]["edges"]) == 1 and [n["sub"] for n in out["tohoku"]["nodes"]] == [1]


@pytest.mark.parametrize("kw", [{"tohoku_goes_on": True}, {"sub_at_end": True}])
def test_overlapping_copy_that_leads_somewhere_is_kept(kw):
    out, led = drop_covered_copies(_two_overlapping_files(**kw))
    assert led["n_edges"] == 0 and out["tohoku"]["edges"]


def _copy_net(main, copy, *more):
    """tokyo の枝 main と、tohoku の写し copy。どの端も変電所ではない。more は、ほかの枝(地域, 枝)。"""
    col = {"tokyo": {"nodes": [], "edges": [main]}, "tohoku": {"nodes": [], "edges": [copy]}}
    for region, e in more:
        col[region]["edges"].append(e)
    for region, v in col.items():
        v["nodes"] = [_node(*q, region) for q in dict.fromkeys(tuple(e[x]) for e in v["edges"] for x in ("a", "b"))]
    return col


A36, B36, C36 = (36.0, 140.0), (36.1, 140.0), (36.3, 140.0)


def test_partner_without_a_path_also_covers_a_copy():
    """頂点が両端だけの枝は path を持たない。それも相手に数える。"""
    main = {"a": list(A36), "b": list(C36), "kv": 66.0, "ways": ["w1"]}
    out, led = drop_covered_copies(_copy_net(main, _edge(A36, B36, "w1")))
    assert led["n_edges"] == 1 and out["tohoku"]["edges"] == [] and len(out["tokyo"]["edges"]) == 1


def test_copy_that_runs_into_the_yard_is_covered():
    """変電所が片方の抜き出しにしか無いと、もう片方の写しにだけ構内の頂点が残る。相手の端の点までの区間も線形に数える。"""
    gate = (36.095, 140.0)                                    # 構内の入口。端の点 B36 まで 0.55 km
    main = dict(_edge(A36, B36, "w1"), path=[list(A36), list(gate)])
    copy = dict(_edge(A36, B36, "w1"), path=[list(A36), list(gate), list(B36)])
    out, led = drop_covered_copies(_copy_net(main, copy))
    assert led["n_edges"] == 1 and len(out["tokyo"]["edges"]) + len(out["tohoku"]["edges"]) == 1


def test_other_voltage_on_the_same_towers_is_not_a_copy():
    """併架の way は、電圧ごとに 1 本ずつ枝になる。番号と線形が同じでも、電圧が違えば別の線。"""
    out, led = drop_covered_copies(_copy_net(_edge(A36, C36, "w1"), dict(_edge(A36, B36, "w1"), kv=154.0)))
    assert led["n_edges"] == 0 and out["tohoku"]["edges"]


@pytest.mark.parametrize("other_class,dropped", [(True, 1), (False, 0)])
def test_unknown_line_at_the_end_of_a_copy(other_class, dropped):
    """写しの端に電圧不明の枝が着いている。別の電圧の枝もそこにあれば、どちらの続きか決まらないので数えない。"""
    more = [("tohoku", dict(_edge(B36, (36.1, 140.1), "w8"), kv=0.0))]
    if other_class:
        more.append(("tohoku", dict(_edge(B36, (36.1, 139.9), "w9"), kv=110.0)))
    _, led = drop_covered_copies(_copy_net(_edge(A36, C36, "w1"), _edge(A36, B36, "w1"), *more))
    assert led["n_edges"] == dropped


def test_unknown_line_on_its_own_point_does_not_continue_a_copy():
    """電圧の分からない枝は、同じ座標にある電圧の分からない点に着く(介入#86)。写しの続きではないので、写しは消せる。"""
    col = _copy_net(_edge(A36, C36, "w1"), _edge(A36, B36, "w1"), ("tohoku", dict(_edge(B36, (36.1, 140.1), "w8"), kv=0.0)))
    col["tohoku"]["nodes"].append(dict(_node(*B36, "tohoku"), id="unknown", kv=0.0))
    out, led = drop_covered_copies(col)
    assert led["n_edges"] == 1 and [e["kv"] for e in out["tohoku"]["edges"]] == [0.0]


def test_main_system_is_judged_per_island():
    """東西の境では同じ座標に両方の島の点がある。東で本系統でも、西で本系統とは限らない。"""
    seam = (35.2, 138.6)
    east = [(35.2, 138.6 + 0.1 * i) for i in range(3)]
    west = [(35.0, 137.0 + 0.1 * i) for i in range(4)]
    nodes = ([_node(*q, "tokyo") for q in east] + [_node(*q, "chubu") for q in west] + [_node(*seam, "chubu")])
    edges = [_edge(a, b) for line in (east, west) for a, b in zip(line, line[1:])]
    got = compute_connectivity(nodes, edges)["main_by_island"]
    assert seam in got["east"] and seam not in got["west"]


# ── 休止・廃止・建設中(#80) ─────────────────────────────────────────────
@pytest.mark.parametrize("props,why", [
    ({"voltage": "66000", "disused": "yes"}, "disused"),
    ({"voltage": "66000", "disused:power": "yes"}, "disused:power"),
    ({"abandoned": "yes"}, "abandoned"),
    ({"power": "line", "voltage": "66000", "demolished:power": "line"}, "demolished:power"),
    ({"voltage": "0", "name": "西谷八幡線(廃線)"}, "voltage=0"),
    ({"name": "(休止線)"}, "name"),
    ({"voltage": "275000", "name": "東清水線【建設中】"}, "name"),
    ({"name": "中央新幹線 新中津川変電所計画地"}, "name"),
    ({"voltage": "275000;0", "name": "東京西線;青梅線（廃線）"}, None),        # 片方は使っている
    ({"name": "五井火力線／北五井火力線（休止中）"}, None),
    ({"voltage": "275000", "name": "佐久間東幹線（山線）1L【増強後廃線】"}, None),  # いまは使っている
    ({"voltage": "154000", "name": "猪苗代旧幹線"}, None),                      # 旧の付く現役の線
    ({"voltage": "66000", "disused": "no"}, None),
    ({"name": "甲変電所~乙変電所計画地線"}, None),                              # 機械で付けた線名
    ({"name": "丙線（建設中）", "service_state": "in_service"}, None),
    ({"name": "丙線", "voltage": "66000", "service_state": "out_of_service"}, "service_state"),
])
def test_idle_facility_is_recognised(props, why):
    assert out_of_service(props) == why


def test_idle_line_does_not_connect(tmp_path, monkeypatch):
    subs = [_yard(135.0, 35.0, 1, name="甲変電所", voltage="66000"), _yard(135.2, 35.0, 2, name="乙変電所", voltage="66000"),
            _yard(135.4, 35.0, 3, name="丙変電所（建設中）", voltage="66000")]
    lines = [_line([[135.0, 35.0], [135.2, 35.0]], 11, voltage="66000", name="甲乙線"),
             _line([[135.2, 35.0], [135.4, 35.0]], 12, voltage="66000", name="乙丙線（建設中）")]
    net = _net(tmp_path, subs, lines)
    assert [ln.ways for ln in net.transmission_lines] == [("w11",)] and len(net.substations) == 2
    assert sorted(x[0] for x in net.idle_facilities) == ["lines", "substations"]
    monkeypatch.setenv("AGJ_SERVICE_STATE", "off")
    net = _net(tmp_path, subs, lines)
    assert len(net.transmission_lines) == 2 and len(net.substations) == 3


# ── 変わらない番号(#188) ────────────────────────────────────────────────
def test_nodes_and_branches_carry_the_source_ids(tmp_path):
    subs = [_yard(135.0, 35.0, 1, name="甲変電所", voltage="66000"), _yard(135.2, 35.0, 2, name="乙変電所", voltage="66000")]
    lines = [_line([[135.0, 35.0], [135.1, 35.0]], 11, voltage="66000"),
             _line([[135.1, 35.0], [135.2, 35.0]], 12, voltage="66000")]
    net = _net(tmp_path, subs, lines)
    assert {s.uid for s in net.substations} == {"n1", "n2"}
    assert [ln.ways for ln in net.transmission_lines] == [("w11", "w12")]    # 途中の継ぎ目で縮約しても、もとの線を全部持つ


# ── 級の分からない線(#86) ───────────────────────────────────────────────
def _unknown_between(left, right, touch="end"):
    """x=135.1 で left kV の線に、x=135.2 で right kV の線に触れる、電圧のタグの無い線(way 9)。

    touch="end" は相手の線の端と触れ、"middle" は相手の線の途中の塔を通る。
    """
    y2 = {"end": 35.0, "middle": 34.9}[touch]
    return [_line([[135.1, 35.1], [135.1, 35.0]], 1, voltage=str(left * 1000)),
            _line([[135.2, 35.1], [135.2, 35.0], [135.2, y2]], 2, voltage=str(right * 1000)),
            _line([[135.1, 35.0], [135.15, 35.0], [135.2, 35.0]], 9)]


def _reach(net, way_a, way_b):
    import networkx as nx
    g, at = nx.Graph(), {}
    for ln in net.transmission_lines:
        g.add_edge(ln.from_substation_id, ln.to_substation_id)
        at.update({w: ln.from_substation_id for w in ln.ways})
    return nx.has_path(g, at[way_a], at[way_b])


@pytest.mark.parametrize("left,right,rule,joined", [(154, 66, "", False), (154, 66, "legacy", True), (66, 66, "", True)])
def test_unknown_line_does_not_join_different_voltages(tmp_path, monkeypatch, left, right, rule, joined):
    """級の分からない線が、154 kV の線と 66 kV の線をつないでしまわない。相手の級がそろっていれば、その級の線。"""
    monkeypatch.setenv("AGJ_UNKNOWN_BRIDGE", rule)
    net = _net(tmp_path, [], _unknown_between(left, right))
    assert _reach(net, "w1", "w2") is joined
    if rule != "legacy" and not joined:
        row, = net.unknown_lines
        assert (row["how"], row["cls"], row["ways"]) == ("none", [], ["w9"])
        assert [ln.voltage_kv for ln in net.transmission_lines if ln.ways == ("w9",)] == [0.0]


def test_unknown_line_follows_the_line_it_continues(tmp_path):
    """端で触れるのは続きや分岐、途中の塔で触れるのは交差のことが多い。端の相手の級だけで決まるなら、その級とみる。"""
    lines = [_line([[135.1, 35.1], [135.1, 35.0]], 1, voltage="110000"),
             _line([[135.15, 35.1], [135.15, 35.0], [135.15, 34.9]], 2, voltage="220000"),    # 途中の塔で交差する
             _line([[135.1, 35.0], [135.15, 35.0], [135.2, 35.0]], 9)]
    net = _net(tmp_path, [], lines)
    row, = net.unknown_lines
    assert (row["how"], row["cls"]) == ("ends", [110.0])
    assert _reach(net, "w1", "w9") and not _reach(net, "w2", "w9")


def test_unknown_line_between_two_substations_takes_their_common_class(tmp_path):
    subs = [_yard(135.0, 35.0, 1, name="甲変電所", listed_voltage="154000;66000", voltage="154000;66000"),
            _yard(135.1, 35.0, 2, name="乙変電所", listed_voltage="66000;6600", voltage="66000;6600")]
    feed = [_line([[134.9, 35.0], [135.0, 35.0]], 3, voltage="154000"), _line([[135.0, 35.1], [135.0, 35.0]], 4, voltage="66000"),
            _line([[135.1, 35.1], [135.1, 35.0]], 5, voltage="66000")]
    net = _net(tmp_path, subs, [*feed, _line([[135.0, 35.0], [135.1, 35.0]], 9)])
    assert [ln.voltage_kv for ln in net.transmission_lines if "w9" in ln.ways] == [66.0]
    # 共通の級が無ければ、2 つの変電所もつながない
    subs[1]["properties"].update(listed_voltage="77000;6600", voltage="77000;6600")
    feed[2]["properties"]["voltage"] = "77000"
    net = _net(tmp_path, subs, [*feed, _line([[135.0, 35.0], [135.1, 35.0]], 9)])
    assert not _reach(net, "w3", "w5")


def test_stretch_of_unknown_voltage_keeps_its_own_edge(tmp_path):
    """154 kV と 77 kV の線の両方が終わる塔から先の、級の分からない線。いちばん高い級の線に着けるが、154 kV の線には見せない。"""
    lines = [_line([[135.0, 35.0], [135.1, 35.0]], 1, voltage="154000"), _line([[135.1, 35.1], [135.1, 35.0]], 2, voltage="77000"),
             _line([[135.1, 35.0], [135.2, 35.0]], 9)]
    net = _net(tmp_path, [], lines)
    kv = {ln.ways: ln.voltage_kv for ln in net.transmission_lines}
    assert kv == {("w1",): 154.0, ("w2",): 77.0, ("w9",): 0.0}
    assert _reach(net, "w1", "w9") and not _reach(net, "w2", "w9")


def test_line_not_known_to_be_in_use_is_drawn_but_not_connected(tmp_path, monkeypatch):
    """使っている線か確かめられない線(service_state=unverified)は、描いてはおくが、線にも変電所にもつながない(#86)。"""
    lines = _unknown_between(66, 66)
    lines[2]["properties"]["service_state"] = "unverified"
    yard = [_yard(135.15, 35.0, 1, name="甲変電所", voltage="66000")]
    for subs in ([], yard):
        net = _net(tmp_path, subs, lines)
        assert not _reach(net, "w1", "w2") and not _reach(net, "w1", "w9")
        assert [ln.voltage_kv for ln in net.transmission_lines if "w9" in ln.ways] == [0.0]
        assert not net.idle_facilities                                     # 「いまは無い線」としては数えない
        if subs:
            assert not _linked(net, 0)
    monkeypatch.setenv("AGJ_SERVICE_STATE", "off")
    assert _reach(_net(tmp_path, [], lines), "w1", "w2")


def test_class_taken_from_the_next_line_is_marked(tmp_path):
    """電圧の書かれていない線に、つながる先の線の級を当てた枝は、そうと分かる印を持つ(#86)。"""
    through = [_line([[135.0, 35.0], [135.1, 35.0]], 1, voltage="66000"), _line([[135.1, 35.0], [135.2, 35.0]], 2, voltage="66000")]
    net = _net(tmp_path, [], [*through, _line([[135.1, 35.0], [135.1, 35.1]], 9)])
    assert {ln.ways: (ln.voltage_kv, ln.voltage_src) for ln in net.transmission_lines} == {
        ("w1",): (66.0, ""), ("w2",): (66.0, ""), ("w9",): (66.0, "adjacent")}
    # タグのある線とひと続きの枝になれば、級はタグの値なので印は付かない
    net = _net(tmp_path, [], [through[0], _line([[135.1, 35.0], [135.2, 35.0]], 9)])
    assert [(set(ln.ways), ln.voltage_kv, ln.voltage_src) for ln in net.transmission_lines] == [({"w1", "w9"}, 66.0, "")]


def _small_canon(*edges, yards="ABC"):
    """変電所 A(135.0)・B(135.1)・C(135.2) と、変電所の外の点 p・q・r。枝は「端 端 way 印」。"""
    at = {"A": 135.0, "B": 135.1, "C": 135.2, "p": 135.02, "q": 135.08, "r": 135.3}
    return {"nodes": [{"lat": 35.0, "lon": x, "kv": 66, "sub": k in yards} for k, x in at.items()],
            "edges": [{"id": f"{a}{b}{w}", "a": [35.0, at[a]], "b": [35.0, at[b]], "kv": 66, "ways": [w] if w else [],
                       **({"kv_src": "adjacent"} if how else {})} for a, b, w, how in edges]}


@pytest.mark.parametrize("edges,kinds", [
    ([("A", "p", "w1", 0), ("p", "q", "w2", 0), ("q", "B", "w3", 0), ("p", "q", "w9", 1)], ["parallel"]),      # 線の途中の 2 点を並べて結ぶ
    ([("A", "B", "w1", 0), ("A", "B", "w9", 1)], ["parallel"]),                      # 2 つの変電所を並べて結ぶ
    ([("A", "p", "w1", 0), ("p", "B", "w2", 0), ("p", "r", "w9", 1)], ["branch"]),   # 先が行き止まり
    ([("A", "p", "w1", 0), ("A", "B", "w2", 0), ("p", "B", "w9", 1)], ["extends"]),  # 行き止まりの端 p から続く
    ([("A", "B", "w1", 0), ("B", "C", "w9", 1)], ["feeds"]),                         # C にほかの線が無い
    ([("A", "p", "w1", 0), ("A", "p", "w2", 0), ("B", "q", "w3", 0), ("B", "q", "w4", 0), ("p", "q", "w9", 1)], ["only"]),
    ([("A", "p", "w1", 0), ("p", "B", "w2", 0), ("p", "q", "w8", 1), ("q", "B", "w9", 1)], ["parallel"]),    # 2 本で 1 つの塊
])
def test_check_lists_the_unknown_lines_that_only_run_beside_the_net(edges, kinds):
    rows = adjacent_blocks(_small_canon(*edges), 60.0)
    assert [r["kind"] for r in rows] == kinds
    assert rows[0]["ways"] == sorted(w for _, _, w, how in edges if how)
    assert adjacent_blocks(_small_canon(*edges), 70.0) == []                         # 公表の一覧に載らない級は見ない


# ── 変圧器の無い敷地と、線の無い母線(#87) ────────────────────────────────────
def _riser(**props):
    """275 kV の線が終わる敷地で、西と東から来た 66 kV の線もつながる(ケーブルの立ち上がりや開閉所)。"""
    lines = [_line([[135.0, 35.1], [135.0, 35.0]], 1, voltage="275000"), _line([[134.9, 35.0], [135.0, 35.0]], 2, voltage="66000"),
             _line([[135.0, 35.0], [135.1, 35.0]], 3, voltage="66000")]
    return [_yard(135.0, 35.0, 1, name="甲開閉所", voltage="275000;66000", **props)], lines


@pytest.mark.parametrize("mark,rule,joined", [("yes", None, False), (None, None, True), ("yes", "off", True)])
def test_yard_without_a_transformer_keeps_the_voltages_apart(tmp_path, monkeypatch, mark, rule, joined):
    if rule:
        monkeypatch.setenv("AGJ_NO_TRANSFORMER", rule)
    net = _net(tmp_path, *_riser(**({"no_transformer": mark} if mark else {})))
    buses = [s for s in net.substations if "_sub_" in s.id]
    assert sorted(s.voltage_kv for s in buses) == [66.0, 275.0]                 # 母線は級ごとにある
    assert all(s.no_transformer is (not joined) for s in buses)
    assert _reach(net, "w2", "w3") and _reach(net, "w1", "w2") is joined        # 66 kV の線は敷地で続く


@pytest.mark.parametrize("props,rule,classes", [
    ({}, None, [275]),                                              # 構内の線の級だけが残っても、母線は作らない
    ({"listed_voltage": "275000;22000"}, None, [22, 275]),          # 公表の一覧にあれば、線が地図に無くても母線はある
    ({"voltage": "275000;22000"}, None, [22, 275]),
    ({"voltage": "275000;22000", "substation": "traction"}, None, [22, 275]),   # 22 kV は電車線の電圧ではない
    ({"voltage": "275000;25000", "substation": "traction"}, None, [275]),
    ({}, "off", [22, 275]),
])
def test_bus_without_a_line_is_not_made(tmp_path, monkeypatch, props, rule, classes):
    if rule:
        monkeypatch.setenv("AGJ_NO_TRANSFORMER", rule)
    lines = [_line([[135.1, 35.0], [135.0, 35.0]], 1, voltage="275000"),
             _line([[135.0001, 35.0001], [135.0003, 35.0003]], 2, voltage="22000")]
    net = _net(tmp_path, [_yard(135.0, 35.0, 1, name="甲変電所", **props)], lines)
    buses = [s for s in net.substations if "_sub_" in s.id]
    assert sorted(s.voltage_kv for s in buses) == classes
    assert (sum("_xfmr_" in ln.id for ln in net.transmission_lines) == 1) is (len(classes) == 2)
