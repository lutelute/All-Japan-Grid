#!/usr/bin/env python3
"""基底の OSM(送電線・変電所)を新しい断面に更新する。地物の並び順は変えない(2026-12-22)。

なぜ並び順を守るか: 変電所の id は地域のファイルの中の番号({region}_sub_{i})なので、並べ替えや途中の削除をすると、
番号を引いている台帳(data/reference/ と config/ の対応表)と下流のリポジトリが別の変電所を指してしまう。
2026-08-16 の更新(fetch_osm_refresh.py・migrate_osm_refresh.py)は全件を取り直して番号が振り直しになった。
ここでは、

  - いまもある地物 → その場でタグと形を新しい版にする(手直し(C 層)の値は残す)
  - OSM で消えた変電所 → 同じ場所(150 m 以内)に新しい地物があれば席を譲る。無ければ印(_osm_removed)を付けて残し、
    組み立て(snapped_topology)が飛ばす
  - 発電所に付け替えられた変電所(power=plant)→ 線の着く所として残し、印(_osm_retagged)を付ける
  - OSM で消えた線 → ファイルから外す(線の番号を引いている台帳は無い)
  - 新しい地物 → 末尾に足す

名前は OSM の実名が第一。住所や端点から作った名前(_name_source のあるもの)は、OSM に実名ができたら実名に替え、
前の名前を _prev_name に残す(台帳が前の名前で引いているときの読み替え用)。

東京の外接矩形(config/regions.yaml。東経 138.4 度・北緯 34.8 度まで)の外にある 50 Hz の設備(長野・山梨の西・
伊豆の南)は、中部・北陸のファイルにしか無く、そこでは周波数で外れるので、東西どちらの網にも入っていなかった。
frequency=50 か、運用者が東京電力か、領土(座標 → 県 → エリア)が東京のものを、東京のファイルの末尾に足す。
ほかの地域でも、領土の地域のファイルに無い設備(三重の南・志摩・西播磨・敦賀・那須・離島)を、その地域のファイルの
末尾に足す(印 …:territory。ほかの地域のファイルの写しはそのままで、全国をまとめるときに介入#58 が 1 つにする)。
領土も矩形も違うのに会社の設備だと分かっているもの(長野の東電の黒部幹線など)は、config/osm_owner_regions.yaml の
一覧で、会社の地域のファイルの末尾に足す(印 …:owner)。

tokyo_{lines,substations}_supplement.geojson(2026-06 に Overpass で足した OSM の way。名前も周波数も無い写し)は、
番号の並びを変えずに基底の続きとして畳み込み、タグを新しい版にする。

使い方:
  python3 scripts/osm_refresh_inplace.py extract <japan-*.osm.pbf> <作業フォルダ>
  python3 scripts/osm_refresh_inplace.py apply <作業フォルダ> [--data-dir data] [--out-dir data] [--report 報告.json]
取り消し: 基底は git で追っているので、更新の前の版の data/{region}_{lines,substations}.geojson に戻す。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import pickle
import subprocess
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

REGIONS = ["hokkaido", "tohoku", "tokyo", "chubu", "hokuriku",
           "kansai", "chugoku", "shikoku", "kyushu", "okinawa"]
LAYERS = ("lines", "substations")
MARK_KEY = "_added_by"
#: 消えた変電所の席を譲る距離(km)。地物の付け替え(node → way、描き直し)は最大 105 m だった
REPLACE_KM = 0.15
#: 東京の外接矩形の外で、50 Hz の設備を探す範囲(南・北・西・東)。佐久間から伊豆の南まで
BORDER = (34.55, 37.05, 137.5, 139.3)
#: 名前を手直しした印。OSM に実名ができたら外す
NAME_MARKS = ("_enriched_by", "_name_source", "_name_carried", "_src:name", "_srcurl:name",
              "_promoted_name", "_geocode_source")


# ---------------------------------------------------------------- 取り出し
def read_opl(path: str) -> tuple[dict, dict, dict]:
    """osmium の OPL → (点 {id: (緯度, 経度, タグ)}, 線 {id: (タグ, [点の id])}, 関係 {id: (タグ, [(種類, id, 役割)])})。"""
    from osm_pbf_to_power_json import parse_tags, unesc

    nodes, ways, rels = {}, {}, {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            f = {p[0]: p[1:] for p in line.rstrip("\n").split(" ") if p}
            kind, oid = line[0], int(line[1:line.index(" ")])
            tags = parse_tags(f.get("T", ""))
            if kind == "n" and f.get("x") and f.get("y"):
                nodes[oid] = (float(f["y"]), float(f["x"]), tags)
            elif kind == "w":
                ways[oid] = (tags, [int(x[1:]) for x in f.get("N", "").split(",") if x])
            elif kind == "r":
                mem = []
                for m in f.get("M", "").split(","):
                    if m:
                        ref, _, role = m.partition("@")
                        mem.append((ref[0], int(ref[1:]), unesc(role)))
                rels[oid] = (tags, mem)
    return nodes, ways, rels


def osm_stamp(pbf: str):
    """OSM の抽出の断面の時刻。"""
    return subprocess.run(["osmium", "fileinfo", "-g", "header.option.osmosis_replication_timestamp", pbf],
                          capture_output=True, text=True).stdout.strip() or None


OSM_COPYRIGHT = ("The data included in this document is from www.openstreetmap.org. "
                 "The data is made available under ODbL.")


def relation_points(nodes: dict, ways: dict, rels: dict, mem: list, depth: int = 0) -> list:
    """関係の部材の点 [(緯度, 経度)](入れ子は 2 段まで)。"""
    pts = []
    for t, ref, _role in mem:
        if t == "n" and ref in nodes:
            pts.append(nodes[ref][:2])
        elif t == "w" and ref in ways:
            pts += [nodes[n][:2] for n in ways[ref][1] if n in nodes]
        elif t == "r" and ref in rels and depth < 2:
            pts += relation_points(nodes, ways, rels, rels[ref][1], depth + 1)
    return pts


def extract(pbf: str, out_dir: str) -> dict:
    """OSM の抽出から、線・変電所(と、付け替えを見分けるための発電所)を読む。"""
    os.makedirs(out_dir, exist_ok=True)
    filt, opl = os.path.join(out_dir, "power_lsp.osm.pbf"), os.path.join(out_dir, "power_lsp.opl")
    subprocess.run(["osmium", "tags-filter", pbf, "w/power=line,cable", "nwr/power=substation", "nwr/power=plant",
                    "-o", filt, "--overwrite"], check=True)
    subprocess.run(["osmium", "cat", filt, "-f", "opl", "-o", opl, "--overwrite"], check=True)
    out = {"meta": {"source": os.path.basename(pbf), "osm_timestamp": osm_stamp(pbf), "copyright": OSM_COPYRIGHT},
           **features_from_osm(*read_opl(opl))}
    with open(os.path.join(out_dir, "osm_refresh.pkl"), "wb") as fh:
        pickle.dump(out, fh)
    print(f"{out['meta']['source']} ({out['meta']['osm_timestamp']}): "
          + " ".join(f"{k} {len(out[k]):,}" for k in ("lines", "substations", "plants")))
    return out


def features_from_osm(nodes: dict, ways: dict, rels: dict) -> dict:
    """OSM の生の要素 → {層: {(osm_type, osm_id): 地物}}。形の作り方は fetch_osm_refresh.to_features と同じ。"""
    from fetch_osm_refresh import to_features

    def as_ll(pts):
        return [{"lat": a, "lon": o} for a, o in pts]

    def way_pts(ns):
        return as_ll(nodes[n][:2] for n in ns if n in nodes)

    def rel_pts(mem):
        return as_ll(relation_points(nodes, ways, rels, mem))

    def bounds(pts):
        return {"minlat": min(p["lat"] for p in pts), "maxlat": max(p["lat"] for p in pts),
                "minlon": min(p["lon"] for p in pts), "maxlon": max(p["lon"] for p in pts)}

    el = {"lines": [], "substations": [], "plants": []}
    layer_of = {"line": "lines", "cable": "lines", "substation": "substations", "plant": "plants"}
    for i, (la, lo, t) in sorted(nodes.items()):
        lay = layer_of.get(t.get("power"))
        if lay and lay != "lines":
            el[lay].append({"type": "node", "id": i, "lat": la, "lon": lo, "tags": t})
    for i, (t, ns) in sorted(ways.items()):
        lay, pts = layer_of.get(t.get("power")), way_pts(ns)
        if lay and len(pts) >= 2:
            el[lay].append({"type": "way", "id": i, "tags": t, "geometry": pts, "bounds": bounds(pts)})
    for i, (t, mem) in sorted(rels.items()):
        lay = layer_of.get(t.get("power"))
        if lay and lay != "lines":
            pts = rel_pts(mem)
            if pts:
                el[lay].append({"type": "relation", "id": i, "tags": t, "bounds": bounds(pts)})
    return {"lines": to_features(el["lines"], "lines"), "substations": to_features(el["substations"], "substations"),
            "plants": to_features(el["plants"], "substations")}


# ---------------------------------------------------------------- 当てはめ
def key_of(feat: dict):
    p = feat.get("properties") or {}
    i = p.get("osm_id") if p.get("osm_id") is not None else p.get("osm_way_id")
    return (p.get("osm_type") or "way", int(i)) if i is not None else None


def points_of(feat: dict) -> list:
    """(緯度, 経度) の列。"""
    g = feat.get("geometry") or {}
    t, c = g.get("type"), g.get("coordinates")
    if t == "Point":
        return [(c[1], c[0])]
    if t == "LineString":
        return [(p[1], p[0]) for p in c]
    if t == "Polygon":
        return [(p[1], p[0]) for p in c[0]]
    return []


def centre_of(feat: dict):
    pts = points_of(feat)
    if (feat.get("geometry") or {}).get("type") == "LineString":
        return pts[len(pts) // 2]
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)) if pts else None


def _km(a, b) -> float:
    return math.hypot((a[0] - b[0]) * 110.95, (a[1] - b[1]) * 111.32 * math.cos(math.radians(a[0])))


def refreshed(old: dict, new: dict) -> tuple[dict, dict]:
    """1 つの地物を新しい版にする。返すのは (地物, 変わった項目)。手直し(C 層)の値は残す。"""
    from src.db.geojson_sync import decompose_properties

    po, pn = old.get("properties") or {}, new["properties"]
    raw, _ = decompose_properties(po)
    curated = {k: v for k, v in po.items() if k not in raw}
    changed = {}
    if "name" in curated and pn.get("name"):
        # 作った名前 → OSM の実名。前の名前は台帳の読み替え用に残す
        if curated["name"] and curated["name"] != pn["name"]:
            curated["_prev_name"] = curated["name"]
            changed["name"] = [curated["name"], pn["name"]]
        for k in ("name", *NAME_MARKS):
            curated.pop(k, None)
    elif raw.get("name") and raw.get("name") != pn.get("name"):
        changed["name"] = [raw.get("name"), pn.get("name")]
        if raw["name"]:
            curated["_prev_name"] = raw["name"]
    for k in ("voltage", "circuits", "cables", "frequency", "location"):
        if (raw.get(k) or None) != (pn.get(k) or None):
            changed[k] = [raw.get(k), pn.get(k)]
    if points_of(old) != points_of(new):
        changed["geometry"] = [len(points_of(old)), len(points_of(new))]
    return {"type": "Feature", "properties": {**pn, **curated}, "geometry": new["geometry"]}, changed


def _tokens(freq) -> set:
    out = set()
    for t in str(freq or "").replace("/", ";").split(";"):
        try:
            out.add(float(t))
        except ValueError:
            pass
    return out


def border_region(feat: dict):
    """東京の外接矩形の外にある 50 Hz の設備なら "tokyo" か "tohoku"、違えば None。"""
    from src.powerflow.region_attribution import area_of_coord

    p, pts = feat["properties"], points_of(feat)
    s, n, w, e = BORDER
    if not any(s <= a <= n and w <= b <= e for a, b in pts):
        return None
    fr = _tokens(p.get("frequency"))
    if fr and 50.0 not in fr:
        return None                                   # 60 Hz か直流
    areas = {area_of_coord(*q) for q in (pts[0], pts[len(pts) // 2], pts[-1])}
    op = str(p.get("operator") or "")
    if 50.0 in fr or "東京電力" in op:
        return "tohoku" if areas == {"tohoku"} and "東京電力" not in op else "tokyo"
    # 周波数も運用者も書いていないもの: 領土が東京だけのとき(伊豆の南・山梨の西)
    if not op and areas == {"tokyo"}:
        return "tokyo"
    return None


def home_regions(feat: dict) -> set:
    """地物の両端と中ほどの領土の地域(供給区域。周波数の合うものだけ)。

    外接矩形は四角なので、三重の南(北緯 34.6 度より南は関西のファイルだけ)・志摩の東・西播磨・敦賀・那須・離島の
    設備が、領土の地域のファイルに無かった。領土の地域の補足や変電所が、別のファイルにある線につながらない原因になる。
    """
    from src.powerflow.freq_membership import operator_freq
    from src.powerflow.region_attribution import AREA_FREQ, area_of_coord

    p, pts = feat["properties"], points_of(feat)
    if not pts:
        return set()
    fr = _tokens(p.get("frequency"))
    if fr == {0.0}:
        return set()                                  # 直流
    hz = operator_freq(p.get("operator"))
    if not fr and hz:
        fr = {float(hz)}
    out = set()
    for q in {pts[0], pts[len(pts) // 2], pts[-1]}:
        a = area_of_coord(*q)
        if a and (not fr or float(AREA_FREQ[a]) in fr):
            out.add(a)
    return out


def apply(osm: dict, data_dir: str, out_dir: str, mark: str) -> dict:
    import yaml

    boxes = {r: v["bounding_box"] for r, v in
             yaml.safe_load(open(os.path.join(ROOT, "config", "regions.yaml"), encoding="utf-8"))["regions"].items()}
    owners = yaml.safe_load(open(os.path.join(ROOT, "config", "osm_owner_regions.yaml"), encoding="utf-8"))
    meta = osm["meta"]
    date = (meta.get("osm_timestamp") or "")[:10]
    rep = {"source": meta["source"], "osm_timestamp": meta["osm_timestamp"], "mark": mark, "layers": {}}

    def load(path):
        return json.load(open(path, encoding="utf-8")) if os.path.exists(path) else None

    os.makedirs(out_dir, exist_ok=True)
    for layer in LAYERS:
        new = osm[layer]
        files = {r: load(os.path.join(data_dir, f"{r}_{layer}.geojson")) for r in REGIONS}
        folded = 0
        sup = load(os.path.join(data_dir, f"tokyo_{layer}_supplement.geojson"))
        if sup:                                       # 基底の続きとして畳み込む(番号は変わらない)
            for f in sup["features"]:
                p = f["properties"]
                p["osm_type"], p["osm_id"] = "way", p.pop("osm_way_id")
                # Overpass の node を way として書いていた(id が 2^31 より大きいもの)
                if ("way", p["osm_id"]) not in new and ("node", p["osm_id"]) in new:
                    p["osm_type"] = "node"
                p[MARK_KEY] = "overpass:" + str(p.pop("supplement_source", ""))
                p.pop("supplement_fetched", None)
                files["tokyo"]["features"].append(f)
                folded += 1
        border = {}
        home = {}
        for k, f in new.items():
            r = border_region(f)
            if r:
                border.setdefault(r, []).append(k)
            for r in home_regions(f):
                home.setdefault(r, []).append(k)
        L = rep["layers"][layer] = {"folded_supplement": folded, "regions": {}}
        stats = {}
        for r in REGIONS:
            fc, b = files[r], boxes[r]
            c, log = Counter(), {k: [] for k in ("replaced", "removed", "retagged", "renamed", "voltage", "border",
                                              "territory", "owner")}
            have = {key_of(f) for f in fc["features"]}
            box = [k for k, f in new.items() if k not in have
                   and any(b["lat_min"] <= a <= b["lat_max"] and b["lon_min"] <= o <= b["lon_max"]
                           for a, o in points_of(f))]
            fresh = {k: centre_of(new[k]) for k in new if k not in have} if layer == "substations" else {}
            out, taken, seen = [], set(), set()
            for f in fc["features"]:
                k, p = key_of(f), f["properties"]
                if k in seen and layer == "lines":     # 補足と基底の重なり
                    c["二重を外す"] += 1
                    continue
                seen.add(k)
                if k is None:
                    out.append(f)
                    c["osm_id なし"] += 1
                    continue
                if k in new:
                    g, ch = refreshed(f, new[k])
                    c["更新" if ch else "同じ"] += 1
                    for x in ch:
                        c[f"変わった:{x}"] += 1
                    if "name" in ch:
                        log["renamed"].append([k[1], *ch["name"]])
                    if "voltage" in ch:
                        log["voltage"].append([k[1], *ch["voltage"]])
                    out.append(g)
                    continue
                if layer == "lines":
                    c["OSM で消えた線を外す"] += 1
                    log["removed"].append([k[1], p.get("name"), p.get("voltage"),
                                           round(sum(_km(a, z) for a, z in zip(points_of(f), points_of(f)[1:])), 2)])
                    continue
                here = centre_of(f)
                near = min(((_km(here, q), kk) for kk, q in fresh.items() if kk not in taken), default=(9, None))
                if near[0] <= REPLACE_KM:
                    kk = near[1]
                    taken.add(kk)
                    g, _ = refreshed(f, new[kk])
                    g["properties"]["_osm_replaces"] = f"{k[0][0]}{k[1]}"
                    out.append(g)
                    c["同じ場所の新しい地物に替える"] += 1
                    log["replaced"].append([k[1], kk[1], p.get("name"), new[kk]["properties"].get("name"),
                                            round(near[0] * 1000)])
                elif k in osm["plants"]:
                    pl = osm["plants"][k]["properties"]
                    if pl.get("name") and p.get("_name_source"):
                        p["_prev_name"] = p.get("name")
                        p["name"] = pl["name"]
                        for x in NAME_MARKS:
                            p.pop(x, None)
                    p["_osm_retagged"] = "plant"
                    out.append(f)
                    c["発電所に付け替え(残す)"] += 1
                    log["retagged"].append([k[1], p.get("_prev_name") or p.get("name"), p.get("name")])
                else:
                    p["_osm_removed"] = date
                    out.append(f)
                    c["OSM で消えた変電所に印"] += 1
                    log["removed"].append([k[1], p.get("name"), p.get("voltage")])
            for k in sorted(set(box) - taken):
                g = json.loads(json.dumps(new[k], ensure_ascii=False))
                g["properties"][MARK_KEY] = mark
                out.append(g)
                c["新しい地物"] += 1
            for k in sorted(set(border.get(r, [])) - set(box) - taken - have):
                g = json.loads(json.dumps(new[k], ensure_ascii=False))
                g["properties"][MARK_KEY] = mark + ":border50"
                out.append(g)
                c["矩形の外の 50 Hz"] += 1
                log["border"].append([k[1], g["properties"].get("name"), g["properties"].get("voltage")])
            fc["features"] = out
            fc["fetched_at"] = meta["osm_timestamp"]
            fc.setdefault("refreshes", []).append(
                {"date": date, "source": meta["source"], "osm_timestamp": meta["osm_timestamp"],
                 "script": "scripts/osm_refresh_inplace.py", "mark": mark})
            stats[r] = (c, log)
        # 領土の地域のファイルに無い設備。ほかの地域のファイルに手直しの入った写しがあれば、その中身を写す
        copy_of = {}
        for r in REGIONS:
            for f in files[r]["features"]:
                p = f["properties"]
                if key_of(f) is not None and not p.get("_osm_removed"):
                    copy_of.setdefault(key_of(f), f)
        for r in REGIONS:
            fc, (c, log) = files[r], stats[r]
            done = {key_of(f) for f in fc["features"]}
            for k in sorted(set(home.get(r, [])) - done):
                g = json.loads(json.dumps(copy_of.get(k) or new[k], ensure_ascii=False))
                g["properties"][MARK_KEY] = mark + ":territory"
                fc["features"].append(g)
                c["矩形の外の領土の設備"] += 1
                log["territory"].append([k[1], g["properties"].get("name"), g["properties"].get("voltage")])
                done.add(k)
            for i in (owners.get(r) or {}).get(layer) or {}:
                k = ("way", i)
                if k in done or k not in new:
                    continue
                g = json.loads(json.dumps(copy_of.get(k) or new[k], ensure_ascii=False))
                g["properties"][MARK_KEY] = mark + ":owner"
                fc["features"].append(g)
                c["会社の地域に足す"] += 1
                log["owner"].append([i, g["properties"].get("name"), g["properties"].get("voltage")])
            L["regions"][r] = {"n": len(fc["features"]), "counts": dict(c), **{k: v for k, v in log.items() if v}}
            print(f"{r:9}/{layer:11} {len(fc['features']):6,}  {dict(c)}")
            with open(os.path.join(out_dir, f"{r}_{layer}.geojson"), "w", encoding="utf-8") as fh:
                json.dump(fc, fh, ensure_ascii=False)
        gone = os.path.join(out_dir, f"tokyo_{layer}_supplement.geojson")
        if sup and os.path.exists(gone):
            os.remove(gone)                           # 中身は基底の続きに入った
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("extract")
    a.add_argument("pbf")
    a.add_argument("work")
    b = sub.add_parser("apply")
    b.add_argument("work")
    b.add_argument("--data-dir", default=os.path.join(ROOT, "data"))
    b.add_argument("--out-dir")
    b.add_argument("--report")
    args = ap.parse_args()
    if args.cmd == "extract":
        extract(args.pbf, args.work)
        return 0
    osm = pickle.load(open(os.path.join(args.work, "osm_refresh.pkl"), "rb"))
    mark = "osm_refresh_inplace:" + (osm["meta"].get("osm_timestamp") or "")[:10]
    rep = apply(osm, args.data_dir, args.out_dir or args.data_dir, mark)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
