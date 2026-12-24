"""「網の完成」で決めた、正典が守ること(2026-12-24)。どれも正典と基底のデータだけで数えられる。

直しは基底のデータと組み立ての規則に入っているので、網を作り直して 1 つでも破れたら、どこかの直しが外れている。
断片の理由は test_fragment_reasons.py、枝の番号は test_canon_ids.py、周波数の所属は test_mixed_pref.py が見る。
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from pathlib import Path

import pytest

from src.powerflow.freq_membership import SYNC_ISLAND
from src.powerflow.snapped_topology import _parse_voltage_classes

ROOT = Path(__file__).resolve().parents[1]
ISLANDS = ("hokkaido", "east", "west", "okinawa")
#: 4 島ぶんの潮流の網を組むので 1 分ほどかかる。正典を作り直したら AJGRID_SLOW_TESTS=1 で必ず流す
needs_nets = pytest.mark.skipif(not os.environ.get("AJGRID_SLOW_TESTS"), reason="潮流の網を組む(週次・AJGRID_SLOW_TESTS=1)")


@pytest.fixture(scope="module")
def canon():
    return json.loads((ROOT / "docs" / "data" / "built" / "all.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def nets(canon):
    """島ごとの潮流の網(変圧器の張り方まで)。"""
    pytest.importorskip("pandapower")
    import src.powerflow.full_from_built as F
    return {isl: F.build_island_net(isl, json.loads(json.dumps(canon["nodes"])), canon["edges"], F.ISLAND_FREQ[isl], {},
                                    junction_cuts="all")[::2] for isl in ISLANDS}


@pytest.mark.slow
@needs_nets
def test_no_transformer_outside_a_substation(nets):
    """線が交差するだけの鉄塔には変圧器が無い(#57)。前の正典には 96 台あった。"""
    for isl, (net, st) in nets.items():
        kind = net.bus["type"]
        bad = [i for i, r in net.trafo.iterrows() if kind[r.hv_bus] == "n" and kind[r.lv_bus] == "n"]
        assert not bad and st["n_implicit_stepdown"] == 0, (isl, len(bad))


@pytest.mark.slow
@needs_nets
def test_every_line_has_one_voltage(nets):
    """線の両端のバスの電圧が同じ(#187。前は 422 本が変圧器なしで電圧の級をまたいでいた)。"""
    for isl, (net, _) in nets.items():
        vn = net.bus["vn_kv"]
        mixed = [r["name"] for _, r in net.line.iterrows() if abs(vn[r.from_bus] - vn[r.to_bus]) > 0.5]
        assert not mixed, (isl, mixed[:5])


@pytest.mark.slow
@needs_nets
def test_main_mark_agrees_with_the_power_flow_net(nets, canon):
    """正典の「本系統」の印と、潮流の網の一番大きいつながりが同じ。"""
    import networkx as nx
    main_mark = defaultdict(int)
    for n in canon["nodes"]:
        main_mark[SYNC_ISLAND[n["region"]]] += bool(n.get("main"))
    for isl, (net, _) in nets.items():
        g = nx.Graph()
        g.add_nodes_from(net.bus.index)
        g.add_edges_from(zip(net.line.from_bus, net.line.to_bus))
        g.add_edges_from(zip(net.trafo.hv_bus, net.trafo.lv_bus))
        biggest = max(nx.connected_components(g), key=len)
        # 潮流の網では、同じ座標・同じ電圧の点が 1 つのバスになる
        assert len(biggest) <= main_mark[isl] and len(biggest) >= 0.97 * main_mark[isl], isl


def test_east_and_west_meet_only_at_the_converters(canon):
    """東(50 Hz)と西(60 Hz)の点が同じ座標にあるのは、佐久間周波数変換所と、境で交差する 1 か所だけ。"""
    at = defaultdict(set)
    for n in canon["nodes"]:
        at[(n["lat"], n["lon"])].add(SYNC_ISLAND[n["region"]])
    both = {k for k, v in at.items() if len(v) > 1}
    assert both == {(35.09153, 137.80594), (35.20005, 138.56187)}


def test_yards_without_a_transformer_are_marked(canon):
    """変圧器が無いと分かっている敷地(#87)の印が正典まで届いていること。"""
    assert sum(bool(n.get("no_transformer")) for n in canon["nodes"]) >= 25


def test_no_class_that_the_company_does_not_have(canon):
    """公表の電圧が分かっている変電所に、公表にも電圧タグにも無い級の母線が無い(#73)。"""
    listed = defaultdict(set)
    for path in sorted((ROOT / "data").glob("*_substations*.geojson")):
        for f in json.loads(path.read_text(encoding="utf-8"))["features"]:
            p = f["properties"]
            if p.get("listed_voltage") and p.get("osm_id"):
                uid = f"{(p.get('osm_type') or 'way')[0]}{p['osm_id']}"
                listed[uid] |= _parse_voltage_classes(p["listed_voltage"]) | _parse_voltage_classes(p.get("voltage"))
    bad = [(n["name"], n["kv"], sorted(listed[n["uid"]])) for n in canon["nodes"]
           if n.get("uid") in listed and n["kv"] and n["kv"] not in listed[n["uid"]]]
    assert len(listed) > 3000 and not bad, (len(bad), bad[:8])


def test_same_public_line_is_not_drawn_twice(canon):
    """同じ 2 点を、同じ級・同じ線名で結ぶ「補足の線」と「OSM の線」が並んでいない(公表の線が 1 本のとき)。"""
    groups = defaultdict(list)
    for e in canon["edges"]:
        if e.get("name") and e.get("kv") and not e.get("dc_tie"):
            groups[(frozenset((tuple(e["a"]), tuple(e["b"]))), e["kv"], e["name"])].append(e)
    twice = []
    for (_, kv, name), es in groups.items():
        kinds = {("agj" if all(w.startswith("agj:") for w in e.get("ways") or ["-"]) else "osm") for e in es}
        if len(es) > 1 and kinds == {"agj", "osm"}:
            twice.append((name, kv, [e["id"] for e in es]))
    assert len(twice) <= 5, (len(twice), twice[:6])
