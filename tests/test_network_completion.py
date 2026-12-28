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


@pytest.mark.slow
@needs_nets
def test_listed_substations_have_only_the_listed_transformers(nets, canon):
    """会社の一覧に載る変電所の変圧器は、一覧の組か、理由つきの表の組だけ(#92 の追補)。前は梯子の変圧器が 52 台あった。"""
    from src.model.site_transformers import load_banks, load_unlisted_pairs, resolve_banks
    drawn = {"w618492952": {(66, 33)}, "w753061912": {(110, 66)}}      # 忠別川・日向: OSM に変圧器が描いてある
    uid = {n["id"]: n.get("uid") for n in canon["nodes"]}
    banks, unlisted = load_banks(), load_unlisted_pairs()
    found, bad = {}, []
    for isl, (net, _) in nets.items():
        vn, canon_id, pairs = net.bus["vn_kv"], net.bus["canon_id"], defaultdict(dict)
        levels = defaultdict(set)
        for b, c in canon_id.items():
            if uid.get(c) in banks:
                levels[uid[c]].add(float(vn[b]))
        for _, t in net.trafo.iterrows():
            u = uid.get(canon_id[t.hv_bus])
            if u in banks:
                pairs[u][int(vn[t.hv_bus]), int(vn[t.lv_bus])] = int(t.parallel)
        for u in levels:
            want = resolve_banks(banks[u][1], sorted(levels[u], reverse=True))
            extra = set(pairs[u]) - set(want) - set(unlisted.get(u, ())) - drawn.get(u, set())
            if extra or set(want) - set(pairs[u]):
                bad.append((isl, u, sorted(pairs[u]), sorted(want)))
        found.update({u: p for u, p in pairs.items() if p})          # 東西の両方に点のある変電所(新信濃・田海)は、片方の島にだけある
    assert len(found) > 800 and not bad, (len(bad), bad[:8])
    at = {n["name"].split(" ")[0]: n["uid"] for n in canon["nodes"] if n["name"].startswith(("下川変電所", "高知変電所"))}
    assert (110, 22) in found[at["下川変電所"]]            # #49 の古い表の 100 kV が残っていて、変圧器ごと消えていた
    assert (187, 110) in found[at["高知変電所"]]           # 一覧に行の無い組


def test_east_and_west_meet_only_at_the_converters(canon):
    """東(50 Hz)と西(60 Hz)の点が同じ座標にあるのは、佐久間周波数変換所と、境で交差する 1 か所だけ。"""
    at = defaultdict(set)
    for n in canon["nodes"]:
        at[(n["lat"], n["lon"])].add(SYNC_ISLAND[n["region"]])
    both = {k for k, v in at.items() if len(v) > 1}
    assert both == {(35.09153, 137.80594), (35.20005, 138.56187)}


def _reached(canon, name, kv, start):
    """線名に name を含む kV の枝だけをたどって、変電所 start からつながる変電所。"""
    label = {(n["lat"], n["lon"]): n["name"].split(" ")[0] for n in canon["nodes"] if n.get("sub")}
    near = defaultdict(set)
    for e in canon["edges"]:
        if e["kv"] == kv and name in str(e.get("name") or ""):
            a, b = tuple(e["a"]), tuple(e["b"])
            near[a].add(b)
            near[b].add(a)
    todo = [p for p in near if label.get(p) == start]
    seen = set(todo)
    while todo:
        new = near[todo.pop()] - seen
        seen |= new
        todo += new
    return {label[p] for p in seen if p in label}


@pytest.mark.parametrize("name, kv, start, reached", [
    ("山中線", 66.0, "谷村変電所", {"鹿留変電所", "富士吉田変電所", "鐘ヶ渕変電所", "上吉田変電所", "山中変電所"}),   # OSM では一部が「河口湖線」
    ("海南金屋線", 33.0, "海南変電所", {"金屋変電所"}),              # 海南港変電所につないでいた。公表の元は海南
    ("南阿波幹線", 500.0, "阿波変電所", {"阿南周波数変換所"}),       # 橘湾火力へつないでいた
    ("武豊火力", 154.0, "知多変電所", {"武豊火力変電所"})])           # 武豊(火力)変電所の線を、新しい火力の構内へつないでいた
def test_line_joins_the_substations_the_company_lists(canon, name, kv, start, reached):
    """2026-12-26 の点検で直した、つなぎ先の取り違えと、線名の書き方の違いで切れていた線。"""
    got = _reached(canon, name, kv, start)
    assert start in got and got - {start} == reached


def test_no_supplement_line_is_drawn_twice(canon):
    """公表から足した線どうしが、同じ 2 点を同じ級・同じ線名で結んでいない(154 kV の南関内線・北関内線が 2 回ずつあった)。"""
    seen = defaultdict(set)
    for e in canon["edges"]:
        if e.get("name") and all(w.startswith("agj:") for w in e.get("ways") or ["-"]):
            seen[frozenset((tuple(e["a"]), tuple(e["b"]))), e["kv"], e["name"]].add(tuple(e["ways"]))     # 地物の番号の組
    assert len(seen) > 1000 and not [v for v in seen.values() if len(v) > 1]
    kannai = [e for e in canon["edges"] if "関内線" in str(e.get("name")) and e["kv"] == 154.0]
    assert sorted(e["name"] for e in kannai) == ["北関内線1・2・3L", "南関内線1・2・3L", "南関内線5・6・7L", "南関内線5・6・7L"]


def test_plant_added_by_the_ledger_reaches_its_own_yard(canon):
    """奥清津第二発電所は、奥清津発電所と同じ構内の 500 kV の線の端。書かないと、4 km 離れた 154 kV の変電所に付く。"""
    at = [n for n in canon["nodes"] if "agj:p:奥清津第二発電所" in (n.get("plants") or [])]
    assert [n["kv"] for n in at] == [500.0] and "r13413356" in at[0]["plants"] and at[0]["main"]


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
