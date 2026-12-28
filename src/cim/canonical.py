"""正典(docs/data/built/all.json)の欄のうち、潮流の網に写らないものを網の表に足す。

網を組む src/powerflow/full_from_built.py は、母線と線に正典の番号(``canon_id``)を付ける。CIM に書くには、ほかに
次の欄が要る。ここで足す列は :mod:`src.cim.structure`・:mod:`src.cim.level2` が読む(どれも、無ければ無いなりに動く)。

================  =====================================================================
net.bus.uid       元の設備の番号。母線の ``canon_id`` は通し番号で、正典を作り直すと変わるので、CIM の番号は
                  これと電圧から作る
net.bus.kind      敷地の種類(``converter``・``switching`` など)
net.line.cim_role ``dc`` = 直流連系線、``tie`` = 地域間連系線の境を 1 本で表した枝。どちらも ACLineSegment にしない
net.line.geo      線の道筋(GeoJSON の LineString。経度・緯度の順)
net.gen.plant_id  発電所の元の番号(OSM の way・node・relation、または足した発電所の番号)
================  =====================================================================

正典の枝に線の素性の欄(``wires``・``wires_src``・``cable_km``・``est_km``)があれば、:mod:`src.cim.asset` が読む列
(``n_conductors``・``conductors_src``・``cable_km``・``est_km``)に写す。網にもうその列があるときは、網のほうを使う。
"""

from __future__ import annotations

import json
import os
import re
from typing import Dict, Iterable, List

from .core import DATA_DIR
from .structure import column, table, text

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUILT_JSON = os.path.join(_ROOT, "docs", "data", "built", "all.json")

# 介入 #32 で 2 つに分けた母線の名前(``南福光連系所(中部側)``)。正典には分ける前の点しか無い
_SPLIT_BUS = re.compile(r"^(?P<parent>.+)\([^()]+側\)$")
_PLANT = re.compile(r"^(?P<region>[a-z]+)_g(?P<no>\d+)$")
# 線の素性: 網の列 -> (正典の枝の欄, 欄が無いときの値)。正典は、0 や空の欄を書かない
_LINE_FACTS = {"n_conductors": ("wires", 0), "conductors_src": ("wires_src", ""), "cable_km": ("cable_km", 0.0),
               "est_km": ("est_km", 0.0)}


def annotate(net, nodes: Iterable[dict], edges: Iterable[dict], data_dir: str = DATA_DIR) -> None:
    """正典の点と枝を見て、``net`` の表に列を足す(その場で書き換える)。

    Args:
        net: 正典から組んだ網(``canon_id`` の列があるもの)。
        nodes: all.json の ``nodes``。
        edges: all.json の ``edges``。
        data_dir: 発電所の地物(``<地域>_plants.geojson``)の場所。
    """
    _buses(net, {n["id"]: n for n in nodes})
    _lines(net, {e["id"]: e for e in edges if "id" in e})
    _plants(net, data_dir)


def _buses(net, node: Dict[str, dict]) -> None:
    bus = net.bus
    canon = [text(c) for c in column(bus, "canon_id")]
    uid = [text(node[c].get("uid")) if c in node else "" for c in canon]
    kind = [text(node[c].get("kind")) if c in node else "" for c in canon]
    names, kvs = [text(n) for n in bus["name"]], bus["vn_kv"].tolist()
    at = {(nm, kv): n for n, (nm, kv, u) in enumerate(zip(names, kvs, uid)) if u}
    for n, name in enumerate(names):
        split = _SPLIT_BUS.match(name) if not canon[n] else None
        parent = at.get((split["parent"], kvs[n])) if split else None
        if parent is not None:
            uid[n], kind[n] = uid[parent], kind[parent]
    bus["uid"], bus["kind"] = uid, kind


def _lines(net, edge: Dict[str, dict]) -> None:
    canon = [text(c) for c in column(net.line, "canon_id")]
    # どの枝にも欄が無い正典(2026-12-24 より前)では、列を作らない(0 km と「欄が無い」を混ぜない)
    if any(field in e for e in edge.values() for field, _default in _LINE_FACTS.values()):
        for col, (field, default) in _LINE_FACTS.items():
            if col not in net.line.columns:
                net.line[col] = [edge.get(c, {}).get(field, default) for c in canon]
    roles: List[str] = []
    shapes: List[object] = []
    for c in canon:
        e = edge.get(c, {})
        roles.append("dc" if e.get("dc_tie") else "tie" if e.get("tie") else "")
        path = e.get("path")
        shapes.append(json.dumps({"type": "LineString", "coordinates": [[lon, lat] for lat, lon in path]},
                                 separators=(",", ":")) if path and len(path) >= 2 else None)
    net.line["cim_role"] = roles
    net.line["geo"] = shapes


def _plants(net, data_dir: str) -> None:
    gen = table(net, "gen")
    if gen is None:
        return
    layers: Dict[str, list] = {}
    out = []
    for ref in map(text, column(gen, "src_feature")):
        m = _PLANT.match(ref)
        if not m:
            out.append("")
            continue
        region = m["region"]
        if region not in layers:
            path = os.path.join(data_dir, f"{region}_plants.geojson")
            with open(path, encoding="utf-8") as fh:
                layers[region] = json.load(fh)["features"]
        p = layers[region][int(m["no"])]["properties"]
        kind, number = text(p.get("osm_type")), text(p.get("osm_id"))
        out.append(f"{kind[0]}{number}" if kind and number else text(p.get("agj_id")))
    net.gen["plant_id"] = out
