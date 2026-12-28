"""線の素性(介入#90・#91): 導体数の根拠の順、両端だけが公表された線の道筋、地中・推定の延長、候補の線。"""
import json
import os

import pytest

from src.powerflow import line_media as lm

ROOT = os.path.join(os.path.dirname(__file__), "..")
CANON = os.path.join(ROOT, "docs", "data", "built", "all.json")
REF = os.path.join(ROOT, "data", "reference")


@pytest.mark.parametrize("wires,classes,want", [
    ("quad", [500.0], {500.0: 4}), ("2", [275.0], {275.0: 2}), ("double;single", [275.0, 66.0], {275.0: 2, 66.0: 1}),
    ("double", [275.0, 66.0], {275.0: 2}),          # 1 つだけのとき、2 導体以上は上の級のもの
    ("single", [154.0, 66.0], {154.0: 1, 66.0: 1}), ("", [154.0], {}), ("たくさん", [154.0], {})])
def test_wires_tag(wires, classes, want):
    assert lm.tagged_wires({"wires": wires}, classes) == want


def test_order_of_evidence_for_the_number_of_conductors():
    """公表のインピーダンス → この地物のタグ → 同じ線のほかの区間のタグ・公表の設備容量。根拠が無ければ欄を作らない(#90)。"""
    table = {("tokyo", "甲線", 275.0): (4, "impedance"), ("tokyo", "乙線", 275.0): (2, "osm"), ("tokyo", "丙線", 154.0): (1, "capacity")}
    of = lambda name, kv, **p: lm.wires_of(p, [kv], [name], "tokyo", table).get(kv)
    assert of("甲線", 275.0, wires="double") == (4, "impedance")
    assert of("乙線", 275.0, wires="quad") == (4, "tag")
    assert of("乙線", 275.0) == (2, "osm")
    assert of("丙線1・2L", 154.0) == (1, "capacity")                 # 回線の番号は線名から落として引く
    assert of("丁線", 154.0) is None
    # 県境の線は隣の地域の取り出しにも入る → 会社の地域で引く
    assert lm.wires_of({"operator": "東京電力パワーグリッド"}, [154.0], ["丙線"], "chubu", table)[154.0] == (1, "capacity")
    # 併架は、線名の並びと級の並びをそろえて引く
    assert lm.wires_of({}, [275.0, 154.0], ["乙線", "丙線"], "tokyo", table) == {275.0: (2, "osm"), 154.0: (1, "capacity")}


def test_route_of_a_line_whose_ends_only_are_published():
    """道路などに沿わせた道筋の途中の頂点は、網の点にしない(そこを通る別の線とはつながっていない)。"""
    co = [[139.0, 35.0], [139.01, 35.0], [139.01, 35.01]]
    feat = {"type": "Feature", "geometry": {"type": "LineString", "coordinates": co}, "properties": {"medium_basis": "no_overhead"}}
    ends = lm.as_ends(feat)
    assert ends["geometry"]["coordinates"] == [co[0], co[-1]] and ends["properties"]["_route"] == co
    path, km = lm.routes_of(ends["properties"], [(35.0, 139.0), (35.01, 139.01)], {})[1]
    assert len(path) == 3 and km == pytest.approx(lm.path_km([(y, x) for x, y in co]))
    plain = {**feat, "properties": {"ends_only": "yes"}}              # 地理院・OSM の線形をたどった線は、鉄塔に別の線が着く
    assert lm.as_ends(plain) is plain


def test_simplified_cable_section_takes_the_road(monkeypatch, tmp_path):
    row = {"osm_id": 7, "path": [[139.0, 35.0], [139.01, 35.0], [139.01, 35.01]]}
    f = tmp_path / "sections.jsonl"
    f.write_text(json.dumps(row) + "\n", encoding="utf-8")
    sec = lm.cable_sections(str(f))
    ends = [(35.0, 139.0), (35.01, 139.01)]
    for co in (ends, ends[::-1]):                                     # way の向きに依らない
        path, km = lm.routes_of({"osm_id": 7}, co, sec)[1]
        assert (path[0], path[-1], len(path)) == (co[0], co[1], 3) and km > lm.path_km(co)
    assert lm.routes_of({"osm_id": 8}, ends, sec) == {}
    monkeypatch.setenv("AGJ_LINE_ROUTES", "straight")
    assert lm.routes_of({"osm_id": 7}, ends, sec) == {}


def test_summary_of_a_joined_branch():
    """(地中か, 導体数, 根拠, 推定か) → 延長 km の内訳を足し合わせ、いちばん長い導体数とその根拠を枝に書く。"""
    mix = lm.add_up({(False, 2, "tag", False): 3.0, (True, 0, None, True): 1.0}, {(False, 1, "osm", False): 1.0, (False, 2, "capacity", False): 0.5})
    assert lm.summary(mix) == {"cable_km": 1.0, "wires": 2, "wires_src": "tag", "est_km": 1.0}


def test_candidates_are_not_in_the_network_unless_asked(monkeypatch):
    """接続の公表も地図の線も無いつなぎは、候補の表に置くだけ(先生「無理やり繋ぐのは危険なこともある」)。"""
    path = os.path.join(REF, "connection_candidates.jsonl")
    assert lm.candidate_lines(path, "tokyo") == []
    monkeypatch.setenv("AGJ_CANDIDATES", "on")
    got = lm.candidate_lines(path, "tokyo")
    assert got and all(f["properties"]["supplement_source"] == "assumed" and f["geometry"]["type"] == "LineString" for f in got)
    with open(path, encoding="utf-8") as fh:
        rows = [json.loads(x) for x in fh]
    assert len({r["id"] for r in rows}) == len(rows) and all(r["note"] for r in rows)
    with open(CANON, encoding="utf-8") as fh:
        ways = {w for e in json.load(fh)["edges"] for w in e.get("ways") or ()}
    assert not ways & {r["id"] for r in rows}


def test_canon_says_what_it_does_not_know():
    """枝の欄は、値のあるときだけ。根拠は決まった語だけで、地中・推定の延長は枝の長さを超えない(#85・#89〜#91)。"""
    with open(CANON, encoding="utf-8") as fh:
        edges = json.load(fh)["edges"]
    for e in edges:
        assert ("wires" in e) == ("wires_src" in e), e["id"]
        assert e.get("wires_src") in (None, "impedance", "tag", "osm", "capacity"), e["id"]
        assert e.get("par_src") in (None, "tag", "cables", "published", "manual", "adjacent"), e["id"]
        km = lm.path_km(e.get("path") or [e["a"], e["b"]])
        # 変電所の点は、着いた線の端の平均に置くので、枝の線形は地物の長さと少し違う
        assert max(e.get("cable_km") or 0, e.get("est_km") or 0) <= km + 0.25, (e["id"], km)
    km = lambda rows: sum(lm.path_km(e.get("path") or [e["a"], e["b"]]) for e in rows)
    over = [e for e in edges if e["kv"] and e["a"] != e["b"]]
    assert km(e for e in over if e.get("par_src")) / km(over) > 0.93
    assert km(e for e in over if e.get("wires")) / km(over) > 0.6
