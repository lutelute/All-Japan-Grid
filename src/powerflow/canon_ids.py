"""正典の枝に、作り直しても変わらない番号を付ける(issue #188)。

番号は ``{端}~{端}@{電圧の級}``。端は、変電所なら元の地物の番号(点の ``uid``。OSM は ``w194288281``、補足は
``agj:s:…``)、分岐点なら座標。どちらも、地物を並べた順や変電所の名前には依らない。同じ 2 点を同じ級で結ぶ別の線が
あるときは、2 本目から ``#2``・``#3`` を付ける。順番は OSM の way の番号の小さいほうから(あとから描かれた線ほど番号が
大きいので、線が増えても、前からある線の番号は変わりにくい)。

潮流の網には ``net.bus``・``net.line``・``net.trafo`` の ``canon_id`` として写る(``full_from_built.build_island_net``)。
"""
from __future__ import annotations

from collections import defaultdict


def _k5(p):
    return round(p[0], 5), round(p[1], 5)


def _way_order(edge):
    ways = edge.get("ways") or []
    osm = [int(w[1:]) for w in ways if w[:1] == "w" and w[1:].isdigit()]
    return (0, min(osm)) if osm else (1, 0), sorted(ways), edge.get("path") or []


def edge_ids(nodes, edges):
    """枝の並びと同じ順の番号のリスト。"""
    site = {}
    for n in nodes:
        if n.get("uid"):
            key = _k5((n["lat"], n["lon"]))
            site[key] = min(site.get(key, n["uid"]), n["uid"])
    groups = defaultdict(list)
    for i, e in enumerate(edges):
        ends = sorted(site.get(k) or "{:.5f},{:.5f}".format(*k) for k in (_k5(e["a"]), _k5(e["b"])))
        groups["{}~{}@{:g}".format(*ends, float(e.get("kv") or 0))].append(i)
    out = [""] * len(edges)
    for base, members in groups.items():
        for rank, i in enumerate(sorted(members, key=lambda i: _way_order(edges[i])), 1):
            out[i] = base if rank == 1 else f"{base}#{rank}"
    return out
