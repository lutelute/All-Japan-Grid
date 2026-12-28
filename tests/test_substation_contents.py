"""変電所の中の数(線・回線数・導体数・地中・変圧器の台数)を、正典から数えるところ。

src/model/canon_sites.py と scripts/build_substation_properties.py。地図のカード・単線結線図・正典の点の ``sub_props`` が
この数を使うので、正典の回線数と食い違わないことと、数えてはいけないもの(切れ端・構内のつなぎ・連系の印)を見る。
"""
import json
from pathlib import Path

import pytest

from scripts import build_substation_properties as props
from src.model import canon_sites as cs

ROOT = Path(__file__).resolve().parent.parent
A, B, C, J = [35.0, 139.0], [35.0, 139.2], [35.2, 139.0], [35.0, 139.1]


def node(uid, at, kv, name="", sub=True, **more):
    return {"id": f"{uid}@{kv}", "uid": uid, "lat": at[0], "lon": at[1], "kv": kv, "sub": sub, "name": name, "region": "tokyo", **more}


def edge(a, b, kv, name="", par=1, **more):
    return {"a": a, "b": b, "kv": kv, "name": name, "par": par, "path": [a, b], **more}


def net(*edges, extra=()):
    return {"nodes": [node("wA", A, 275.0, "甲 275kV"), node("wA", A, 66.0, "甲 66kV"), node("wB", B, 275.0, "乙 275kV"),
                      node("wC", C, 275.0, "丙 275kV"), node("nJ", J, 275.0, sub=False), *extra], "edges": list(edges)}


def test_a_site_keeps_its_levels_together_and_sees_past_a_junction():
    sites = cs.sites_of(net(edge(A, J, 275.0, "甲乙線", par=2, wires=4), edge(J, B, 275.0, "甲乙線", par=2),
                            edge(J, C, 275.0, "丙支線", cable_km=3.0)))
    a = sites["wA"]
    assert (a.name, a.top_kv, sorted(a.levels)) == ("甲", 275.0, [66.0, 275.0]) and a.levels[66.0] == []
    (end,) = a.levels[275.0]
    assert (end.far, end.circuits, end.conductors, end.cable) == ({"wB", "wC"}, 2, 4, False)
    assert sites["wC"].levels[275.0][0].cable and sites["wB"].levels[275.0][0].conductors is None   # 根拠の無い線は数を出さない


def test_ties_and_wiring_inside_the_yard_are_not_lines():
    sites = cs.sites_of(net(edge(A, A, 275.0), edge(A, B, 275.0, tie=True), edge(A, C, 275.0, dc_tie=True)))
    assert all(not ends for s in sites.values() for ends in s.levels.values())


@pytest.mark.parametrize("name, tip, counted", [
    ("甲乙線", [35.0, 138.995], 1),       # 構内を通り抜けて描かれた同じ線の切れ端(約 0.5 km)→ 数えない
    ("別の線", [35.0, 138.995], 2),       # 同じ長さでも別の線なら数える
    ("甲乙線", [35.0, 138.98], 2),        # 1 km より長ければ数える
])
def test_a_tail_of_the_same_line_is_not_a_second_line(name, tip, counted):
    a = cs.sites_of(net(edge(A, B, 275.0, "甲乙線"), edge(A, tip, 275.0, name)))["wA"]
    assert len(a.levels[275.0]) == counted and len(a.stubs.get(275.0, ())) == 2 - counted


def test_two_tails_of_one_line_do_not_erase_each_other():
    a = cs.sites_of(net(edge(A, [35.0, 138.995], 275.0, "甲線"), edge(A, [35.0, 139.005], 275.0, "甲線")))["wA"]
    assert len(a.levels[275.0]) == 1 and len(a.stubs[275.0]) == 1


def test_bank_counts_need_the_upper_level_at_the_site():
    a = cs.sites_of(net())["wA"]
    banks = {"wA": ("tokyo", [(500, 275, 2), (275, 66, 3), (66, 6, 4)])}         # 500 kV は甲に無い(同名の別の変電所かもしれない)
    assert cs.banks_of(a, banks) == [(275, 66, 3), (66, 6, 4)] and cs.banks_of(a, {}) == []


def test_labels_for_the_map_card():
    a = cs.sites_of(net(edge(A, B, 275.0, "甲乙線", par=2, wires=4), edge(A, C, 275.0, "甲丙線", par=2, wires=2, cable_km=1.0)))["wA"]
    assert cs.label_levels(a) == "275:2/4/2-4/1"                                  # 線の着かない 66 kV は出さない
    assert cs.label_banks([(275, 66, 3), (66, 6, 4)]) == "275/66x3;66/6x4"


def test_properties_hold_the_same_numbers_with_their_sources():
    built = net(edge(A, B, 275.0, "甲乙線", par=2, wires=4))
    out, by_level = props.build(built, {"wA": ("tokyo", [(275, 66, 3)])}, {"wA": "https://example.org/list"}, {"wA": {"busbars": 2}})
    a = next(r for r in out["sites"] if r["uid"] == "wA")
    assert (a["banks"], a["banks_source"], a["yard"]) == ([[275, 66, 3]], "https://example.org/list", {"busbars": 2})
    assert by_level["wA"][275.0]["banks"] == by_level["wA"][66.0]["banks"] == [[275, 66, 3]] and "banks" not in by_level["wB"][275.0]
    cover = out["coverage"]
    assert (cover["sites"], cover["sites_with_banks"], cover["banks"], cover["line_ends"], cover["circuit_ends"]) == (3, 1, 3, 2, 4)


def test_a_yard_seen_from_two_regions_is_counted_once_and_split_yards_are_added():
    def load(region):
        bus = {"osm_way_keys": ["w1"]}
        one = {"site": {"uid": "wA", "osm_keys": ["w9"]}, "busbars": [bus] * {"tokyo": 2, "chubu": 1}[region], "bays": [], "transformers": []}
        part = {"site": {"uid": "wA", "osm_keys": ["w8"]}, "busbars": [], "bays": [1], "transformers": [{"source": "osm-observed"}, {"source": "ladder"}]}
        return {"structures": [one, part] if region == "tokyo" else [one]}
    assert props.yards(("tokyo", "chubu"), load) == {"wA": {"busbars": 2, "bays": 1, "transformers": 1}}


def test_the_published_file_matches_the_canon():
    """公開している表の回線数が、正典の点の ``sub_props`` と同じ(どちらかだけ作り直していない)。"""
    built = json.loads((ROOT / "docs/data/built/all.json").read_text(encoding="utf-8"))
    table = json.loads((ROOT / "docs/data/substation_properties.json").read_text(encoding="utf-8"))
    want = {(r["uid"], p["kv"]): (p["lines"], p["circuits"]) for r in table["sites"] for p in r["levels"]}
    have = {(str(n.get("uid") or n["id"]), float(n["kv"] or 0)): (n["sub_props"]["lines"], n["sub_props"]["circuits"])
            for n in built["nodes"] if n.get("sub_props")}
    assert len(have) > 9000 and all(want[k] == v for k, v in have.items())
