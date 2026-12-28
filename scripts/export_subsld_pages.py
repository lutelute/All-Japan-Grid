#!/usr/bin/env python3
"""SubSLD(変電所の中の図 docs/subsld.html)のデータを 1 つの JSON に書き出す(オーナー指示 2026-08-27)。

PNG の図(5 GB)は Pages に載らないので、全部の変電所を 1 つの JSON にし、ブラウザが単線結線図を SVG で描き、
構内の図は地理院の写真に重ねる。

中身と出どころ(2026-12-24 から、変電所の一覧と線・変圧器は正典から取る。それまでは OSM の構内の線の端をまとめた
ものだったので、公表から足した変電所 1,900 か所が無く、回線数も正典と合わなかった):

  - 変電所・電圧の級・線(線名・回線数・1 相の導体数・地中・道筋が推定か)…… 正典 docs/data/built/all.json
  - 変圧器の組と台数 …… 各社の公表一覧(data/reference/transformer_bank_counts.jsonl・介入 #92)。一覧に無い変電所は、
    構造 DB の組(OSM の観測か、級を隣どうしで結ぶ仮定)で、台数は不明(0)
  - 母線の本数・開閉器(ベイから推した位置)・線の着く母線・敷地の輪郭・線の端の印 …… 構造 DB data/structures(OSM)

出力: docs/data/subsld_pages.json
  sites[]: {i: 正典の uid, n: 名前, r: 地域, ty: 種類, la, lo,
            pg: [[lat,lon]..]  簡略化した敷地の輪郭(24 点まで。無ければ省く),
            vl: [{k: kV, b: 母線の数(0 = OSM に描かれていない), thru: 変圧器の無い級か,
                  g: [[線名, 回線数, 向き(0=流入,1=流出,2=不明), 道筋が推定か, 母線の番号, 1 相の導体数(0=不明), 地中か], ...],
                  sw: [[種類, 普段開か, 母線の番号], ...]}],
            tr: [[上位 kV, 下位 kV, 台数(0 = 不明)], ...], tp: 台数が公表か(1/0),
            tm: [[lat, lon, 印], ...]}

向きの推定: 線の先(分岐点の向こうも含む)の変電所の最高電圧が、その級より高いか、その級が変電所のいちばん高い級なら流入。
"""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from scripts.build_substation_properties import ensure_structures  # noqa: E402
from scripts.build_substation_structure import _geom_key, prepare_ways  # noqa: E402
from scripts.substation_scope import load as load_region  # noqa: E402
from src.model.canon_sites import banks_of, sites_of       # noqa: E402
from src.model.site_transformers import load_banks         # noqa: E402
from src.regions import REGIONS                            # noqa: E402

BUILT = os.path.join("docs", "data", "built", "all.json")
OUT = os.path.join("docs", "data", "subsld_pages.json")
BIND = {"vertex-shared": 0, "polygon": 1, "leadin": 2}
SWITCH = {"coupler": 0, "feeder": 1, "trafo": 2}


def site_ring(feature):
    """敷地の輪郭 [[lat, lon], ...](24 点まで)。点の変電所と、形の壊れた敷地は None。"""
    from shapely.geometry import shape
    poly = shape(feature["geometry"])
    if poly.geom_type == "Point":
        return None
    if not poly.is_valid:
        poly = poly.buffer(0)
    g = poly.simplify(0.00012)
    if g.geom_type == "MultiPolygon":
        g = max(g.geoms, key=lambda p: p.area)
    return [[round(y, 5), round(x, 5)] for x, y in g.exterior.coords][:24]


def rings_of(region, features):
    from shapely.geometry import shape
    out = {}
    for ft in features:
        c = shape(ft["geometry"]).centroid
        nm = (ft.get("properties") or {}).get("name") or ""
        ring = site_ring(ft)
        if ring:
            out[f"{region}_site_{_geom_key([[c.x, c.y]], nm)[2:]}"] = ring
    return out


def yard_of(st, ways, ring):
    """構造 DB の 1 か所 → 母線・開閉器・線の着く母線・線の端の印。"""
    kv_of = {v["vl_id"]: v.get("nominal_kv") or 0 for v in st["voltage_levels"]}
    sections = defaultdict(dict)                        # 級 → {母線の id: 番号}(OSM に描かれた母線だけ)
    for b in st["busbars"]:
        if b.get("osm_way_keys"):
            sections[kv_of[b["vl_id"]]].setdefault(b["busbar_id"], len(sections[kv_of[b["vl_id"]]]))
    bus_of_bay = {b["bay_id"]: (b["busbar_ids"][0] if b.get("busbar_ids") else None) for b in st["bays"]}
    bus_of_way, marks = {}, set()
    lat, lon = st["site"]["lat"], st["site"]["lon"]
    for t in st["terminals"]:
        way = ways.get(t["line_key"])
        if not way:
            continue
        bus = t["attach_id"] if t["attach_kind"] == "busbar" else bus_of_bay.get(t["attach_id"])
        kv = kv_of.get(t["vl_id"], 0)
        if bus in sections.get(kv, {}) and way["props"].get("osm_id"):
            bus_of_way[kv, f"w{way['props']['osm_id']}"] = sections[kv][bus]
        if t["binding"] in BIND:                        # 線の両端のうち、敷地に近いほうに印を付ける
            ends = [way["coords"][0], way["coords"][-1]]
            x = min(ends, key=lambda c: (c[1] - lat) ** 2 + (c[0] - lon) ** 2)
            marks.add((round(x[1], 5), round(x[0], 5), BIND[t["binding"]]))
    switches = defaultdict(list)
    for sw in st["switches"]:
        kv = kv_of.get(sw["vl_id"], 0)
        secs = sorted({sections[kv][b] for b in sw.get("busbar_ids") or [] if b in sections.get(kv, {})})
        switches[kv].append([SWITCH.get(sw["kind"], 1), int(bool(sw.get("normal_open"))), secs])
    links = [(round(kv_of.get(t["hv_vl_id"], 0)), round(kv_of.get(t["lv_vl_id"], 0))) for t in st["transformers"]]
    return {"sections": {kv: len(v) for kv, v in sections.items()}, "switches": switches, "bus_of_way": bus_of_way,
            "marks": sorted(marks), "ring": ring, "links": links, "type": st["site"].get("substation_type"),
            "weight": len(st["busbars"]) + len(st["bays"])}


def load_yards():
    """変電所の uid → 構内。2 つの地域に同じ変電所があるときと、2 つの敷地に分けて描かれているときは、よく描かれたほう。"""
    out = {}
    for r in REGIONS:
        subs, lines = load_region(r)
        ways = {w["key"]: w for w in prepare_ways(lines)}
        rings = rings_of(r, subs["features"])
        for st in ensure_structures(r)["structures"]:
            y = yard_of(st, ways, rings.get(st["site"]["site_id"]))
            old = out.get(st["site"]["uid"])
            if old is None or y["weight"] > old["weight"]:
                out[st["site"]["uid"]] = y
    return out


def short(name, n=22):
    return name if len(name) <= n else name[:n - 1] + "…"


def record(site, yard, units, top_of):
    """1 つの変電所の行。``units`` は公表の台数 [(上位, 下位, 台数)]、``top_of`` は uid → 最高電圧。"""
    yard = yard or {"sections": {}, "switches": {}, "bus_of_way": {}, "marks": [], "ring": None, "links": [], "type": None}
    kvs = sorted((kv for kv in site.levels if kv > 0), reverse=True)
    if units:
        kvs = sorted(set(kvs) | {float(l) for _, l, _ in units if l not in {int(kv + 1e-9) for kv in kvs}}, reverse=True)
    cls = {int(kv + 1e-9): round(kv) for kv in kvs}
    if units:
        trafos = [[cls.get(h, h), cls.get(l, l), n] for h, l, n in units]
    else:                                               # 公表の一覧に無い変電所: 組は構造 DB、台数は不明
        trafos = [[h, l, 0] for h, l in yard["links"] if h in cls.values() and l in cls.values()]
    wired = {kv for t in trafos for kv in t[:2]}
    levels = []
    for kv in kvs + ([0.0] if site.levels.get(0.0) else []):
        rows = []
        for x in site.levels.get(kv, ()):
            far = max((top_of.get(u, 0.0) for u in x.far), default=None)
            way = 2 if far is None else 0 if far > kv + 1e-6 or kv == site.top_kv else 1
            bus = next((yard["bus_of_way"][kv, w] for w in x.edge.get("ways") or () if (kv, w) in yard["bus_of_way"]), -1)
            rows.append([short(x.name), x.circuits, way, int(bool(x.edge.get("est_km"))), bus, x.conductors or 0, int(x.cable)])
        levels.append({"k": round(kv), "sw": yard["switches"].get(kv, []), "b": yard["sections"].get(kv, 0),
                       "thru": int(round(kv) not in wired), "g": sorted(rows, key=lambda g: (g[0], -g[1]))})
    rec = {"i": site.uid, "n": site.name, "r": site.region, "la": site.lat, "lo": site.lon,
           "kv": [round(kv) for kv in kvs], "vl": levels, "tr": trafos, "tp": int(bool(units))}
    if yard["type"] or site.kind:
        rec["ty"] = yard["type"] or site.kind
    if yard["marks"]:
        rec["tm"] = [list(m) for m in yard["marks"]]
    if yard["ring"]:
        rec["pg"] = yard["ring"]
    return rec


def main(built_path=BUILT, out_path=OUT) -> int:
    with open(built_path, encoding="utf-8") as f:
        sites = sites_of(json.load(f))
    yards, banks = load_yards(), load_banks()
    top_of = {uid: s.top_kv for uid, s in sites.items()}
    rows = [record(s, yards.get(uid), banks_of(s, banks), top_of) for uid, s in sites.items()]
    out = {"note": "SubSLD のデータ。線・回線数・導体数は正典、変圧器の台数は各社の公表一覧、母線・開閉器・敷地は OSM の構造 DB。"
                   "向き 0=流入 1=流出 2=不明(推定)。生成: scripts/export_subsld_pages.py",
           "n_sites": len(rows), "sites": rows}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"-> {out_path}  {len(rows):,} か所  {os.path.getsize(out_path) / 1e6:.1f} MB  "
          f"(公表の変圧器 {sum(r['tp'] for r in rows):,} か所・敷地の輪郭 {sum('pg' in r for r in rows):,}・"
          f"構内の印 {sum('tm' in r for r in rows):,})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
