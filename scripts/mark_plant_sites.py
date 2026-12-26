#!/usr/bin/env python3
"""線の端と変電所に、それが構内にある発電所の敷地の番号を付ける(介入#83・#84)。

正典の網では、電源線は発電所の構内で行き止まりになるか、2 本の線が会うだけの点になっていて、そこが発電所だとは
どこにも書かれていなかった。この道具は、OSM の発電所の敷地の形(power=plant)と線・変電所を重ねて、属性を作る。

- 線 ``plant_sites`` = ``[{"at": [lon, lat], "site": "w605382257"}, ...]``
    - 行き止まりの端: 敷地の中か、敷地から 0.15 km 以内(水力は 0.3 km。OSM の水力は建物だけを描いていることが多い。
      太陽光・風力は数が多く偶然当たるので 0.06 km)
    - ほかの線と会う端: 会う相手が構内の母線・引込だけなら、行き止まりと同じに扱う。構内の外へ出る線と会うなら、
      敷地の中(0.05 km 以内)で、名前か電圧が違う線と会うものだけ(同じ線の way の継ぎ目が、たまたま構内に
      あるだけのものは付けない)
    - それでも 1 つも付かない敷地では、構内の母線・引込どうしが会う点に付ける(地下の発電所など)
- 変電所 ``plant_sites`` = ``["w605382257", ...]``: 敷地の中(0.05 km 以内)にある変電所。太陽光・風力は見ない
- 発電所の層 ``plant_site`` = ``"w605382257"``: OSM の番号が無い(九州・沖縄)か、同じ敷地の 2 つ目の地物のとき、
  どの敷地か。番号が同じ → 点が敷地の中 → 0.7 km 以内で種類と名前が同じ、の順で決める。近いだけの別の発電所
  (玉原と藤原)は対応させない
- 台帳(data/reference/plant_layer_fixes.jsonl)で足した発電所は、OSM に敷地の形が無い。その位置を点の敷地とみて、
  線の端・変電所と結ぶ。台帳で「同じ敷地」と決めた対応(層の ``plant_site``)は変えず、印もそちらの番号で付ける
- 図や公表資料を見て手で決めた出口は ``config/plant_sites.yaml``(根拠つき)

読むのは src/powerflow/plant_terminals.py(ビルダーと attach_generators が使う)。

発電所の形の作り方(OSM の日本全体の PBF から)::

    osmium tags-filter japan-latest.osm.pbf nwr/power=plant -o plants.osm.pbf
    osmium export -f geojsonseq -u type_id plants.osm.pbf -o plants.geojsonseq

使い方::

    python scripts/mark_plant_sites.py --plants plants.geojsonseq --data-dir data --rows rows.jsonl   # DB に入れる行
    python scripts/mark_plant_sites.py --plants plants.geojsonseq --data-dir 作業用の写し --write      # GeoJSON に直接書く
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.powerflow.plant_terminals import (  # noqa: E402
    LINE_KEY, PLANT_KEY, SUBSTATION_KEY, plant_key, same_kind)
from src.powerflow.service_state import idle_plant  # noqa: E402

REGIONS = ["hokkaido", "tohoku", "tokyo", "chubu", "hokuriku",
           "kansai", "chugoku", "shikoku", "kyushu", "okinawa"]
MANUAL_PATH = os.path.join(ROOT, "config", "plant_sites.yaml")
SOURCE, SOURCE_MANUAL = "osm_plant_site", "manual"
INSIDE_KM = 0.05       # 敷地の中とみなす距離
END_KM = 0.15          # 行き止まりの線の端と敷地の距離の上限
END_KM_HYDRO = 0.30
END_KM_WIDE = 0.06     # 太陽光・風力
SAME_NAME_KM = 0.7     # 番号の違う地物を、名前と種類で同じ発電所とみなす距離
MIN_KV = 22.0
WIDE = ("solar", "wind")

_LON0 = math.cos(math.radians(36.0)) * 111.32
_LAT0 = 110.95
#: 名前の比較で落とす語(「○○火力発電所」と「○○発電所」を同じとみなす)
_NAME_TAIL = re.compile(r"(株式会社|\(株\)|発電所|発電設備|power ?(plant|station)|火力|水力|原子力|地熱|風力|太陽光"
                        r"|バイオマス|揚水|共同|[\s・,\.\-])", re.I)
#: 発電所の名前の頭に付く会社の名前(「電源開発(株)西吉野第一発電所」と「西吉野第一発電所」は同じ)
_OWNER_HEAD = re.compile(r"(電力|電源開発|jera|jpower|企業局|パワー|エナジー|製鉄|製鋼)$")


def _plane(geom):
    """度の座標を km の平面へ(日本の中の 1 km 以下の距離を測るため)。"""
    from shapely import transform

    return transform(geom, lambda c: c * [_LON0, _LAT0])


def name_core(name) -> str:
    return _NAME_TAIL.sub("", unicodedata.normalize("NFKC", str(name or ""))).lower()


def read_plants(path):
    """OSM の発電所。番号('w123' など)→ dict。輪郭が線と面の両方で出るものは面だけを使う。"""
    from shapely.geometry import shape

    out = {}
    with open(path, encoding="utf-8") as f:
        for row in f:
            row = row.lstrip("\x1e").strip()
            if not row:
                continue
            feat = json.loads(row)
            p = feat["properties"]
            if p.get("power") != "plant" or feat["geometry"]["type"] == "LineString":
                continue
            key = str(feat["id"])
            if key[0] == "a":            # osmium の面の番号: way は 2 倍、relation は 2 倍 + 1
                n = int(key[1:])
                key = f"{'r' if n % 2 else 'w'}{n // 2}"
            geom = shape(feat["geometry"])
            out[key] = {
                "site": key,
                "name": p.get("name") or p.get("name:ja") or "",
                "source": (p.get("plant:source") or p.get("generator:source") or "").split(";")[0],
                "geom": _plane(geom),
                "at": [round(geom.centroid.y, 5), round(geom.centroid.x, 5)],
            }
    return out


class Sites:
    """敷地の検索。"""

    def __init__(self, sites):
        from shapely.strtree import STRtree

        self.by_id = sites
        self.rows = list(sites.values())
        self.tree = STRtree([r["geom"] for r in self.rows])

    def near(self, geom, km):
        """km 以内の敷地 [(距離, 敷地)]。太陽光・風力は後ろ、あとは近い順。入れ子の中(どれも 0)は、名前のある敷地、
        小さい敷地の順(勿来発電所の中の勿来 IGCC は IGCC。名前の無い内側の面は、外の発電所の一部とみる)。"""
        out = [(self.rows[int(i)]["geom"].distance(geom), self.rows[int(i)])
               for i in self.tree.query(geom.buffer(km))]
        out = [(d, r) for d, r in out if d <= km]
        return sorted(out, key=lambda t: (t[1]["source"] in WIDE, t[0], not t[1]["name"], t[1]["geom"].area, t[1]["site"]))


def _reach(source):
    if source in WIDE:
        return END_KM_WIDE
    return END_KM_HYDRO if source.startswith("hydro") else END_KM


def _rc(c):
    return round(c[1], 4), round(c[0], 4)


def _line_kv(props):
    from src.utils.voltage import parse_voltage_kv

    return parse_voltage_kv(props.get("voltage")) or 0.0


def _label(props):
    """線の見分け(名前と電圧)。端の近くの変電所から機械で付けた名前は数えない。"""
    return ("" if "_name_source" in props else str(props.get("name") or "")), str(props.get("voltage") or "")


def vertex_lines(features, into=None):
    """頂点 → {そこを通る線の番号: (見分け, 座標)}。``into`` に足していけば、全地域の線をまとめて見られる。"""
    into = defaultdict(dict) if into is None else into
    for f in features:
        g, p = f.get("geometry") or {}, f.get("properties") or {}
        if g.get("type") == "LineString":
            uid, row = _line_id(f), (_label(p), g["coordinates"])
            for c in g["coordinates"]:
                into[_rc(c)][uid] = row
    return into


def _line_id(feat):
    p, c = feat.get("properties") or {}, feat["geometry"]["coordinates"]
    return _uid(p) or (tuple(c[0][:2]), tuple(c[-1][:2]), len(c), str(p.get("name") or ""))


def mark_lines(features, sites, at=None):
    """線 [地物] → {並びの番号: [{"at", "site"}]}。

    ``at`` は vertex_lines の戻り値。境の線は 2 つの地域のファイルに入っているので、全地域の線を渡して、どちらの
    写しにも同じ印が付くようにする(片方の地域にしか無い線と会う端がある)。
    """
    from shapely.geometry import Point

    at = vertex_lines(features) if at is None else at
    yard = {}

    def in_yard(site, coords):
        """線の全部の頂点が敷地から 0.15 km 以内(構内の母線・引込)か。"""
        key = (site["site"], id(coords))
        if key not in yard:
            yard[key] = all(site["geom"].distance(Point(q[0] * _LON0, q[1] * _LAT0)) <= END_KM for q in coords)
        return yard[key]

    out, spare = {}, defaultdict(list)
    for i, f in enumerate(features):
        g, p = f.get("geometry") or {}, f.get("properties") or {}
        if g.get("type") != "LineString" or len(g["coordinates"]) < 2:
            continue
        if 0 < _line_kv(p) < MIN_KV:
            continue
        coords, me = g["coordinates"], _line_id(f)
        rows = []
        for c in (coords[0], coords[-1]):
            pt = Point(c[0] * _LON0, c[1] * _LAT0)
            meets = at.get(_rc(c)) or {}
            others = {uid: row for uid, row in meets.items() if uid != me}
            for d, r in sites.near(pt, END_KM_HYDRO):
                if d > _reach(r["source"]):
                    continue
                if others:
                    if r["source"] in WIDE:
                        continue
                    outside = {lab for lab, cs in others.values() if not in_yard(r, cs)}
                    if in_yard(r, coords):          # 構内の母線・引込
                        if not outside and d <= INSIDE_KM:
                            spare[r["site"]].append((i, [round(c[0], 7), round(c[1], 7)]))
                        continue
                    # 構内の線とだけ会う端は行き止まりと同じ。外へ出る線と会う端は、別の線と敷地の中で会うものだけ
                    # (同じ線の way の継ぎ目は数えない)
                    if outside and (d > INSIDE_KM or outside == {_label(p)}):
                        continue
                rows.append({"at": [round(c[0], 7), round(c[1], 7)], "site": r["site"]})
                break
        if rows:
            out[i] = rows
    done = {r["site"] for rows in out.values() for r in rows}
    for site, ends in spare.items():
        if site not in done:
            for i, c in ends:
                row = {"at": c, "site": site}
                if row not in out.setdefault(i, []):
                    out[i].append(row)
    return out


def mark_substations(features, sites):
    """変電所 [地物] → {並びの番号: [敷地の番号]}。"""
    from shapely.geometry import shape

    out = {}
    for i, f in enumerate(features):
        p = f.get("properties") or {}
        if p.get("_osm_removed") or not f.get("geometry"):
            continue
        hit = [r["site"] for d, r in sites.near(_plane(shape(f["geometry"])), INSIDE_KM)
               if r["source"] not in WIDE]
        if hit:
            out[i] = hit
    return out


def same_sites(sites):
    """同じ発電所をもう一度描いた敷地。番号 → 残すほうの番号。

    種類が同じで、小さいほうの面の 6 割以上が重なり、名前も同じ(片方に名前が無いか、頭に会社の名前が付いただけの
    ものも同じとみる)もの。勿来発電所と勿来 IGCC のように、敷地の中の別の発電所は一緒にしない。片方が片方を含むだけで
    同じとみると、勿来発電所の 1,450 MW が消えた。残すのは名前のあるほう、面の大きいほう。
    """
    def same_name(a, b):
        a, b = sorted((name_core(a), name_core(b)), key=len)
        return not a or a == b or (b.endswith(a) and bool(_OWNER_HEAD.search(b[: -len(a)])))

    rows = [r for r in sites.rows if r["source"] not in WIDE and r["geom"].area > 0]
    keep = {}
    for r in rows:
        for _, q in sites.near(r["geom"], 0.0):
            if q["site"] <= r["site"] or q["source"] != r["source"] or q["geom"].area <= 0:
                continue
            small = min(r["geom"].area, q["geom"].area)
            if (same_name(r["name"], q["name"])
                    and r["geom"].intersection(q["geom"]).area >= 0.6 * small):
                a, b = sorted((r, q), key=lambda s: (not s["name"], -s["geom"].area, s["site"]))
                keep[b["site"]] = keep.get(a["site"], a["site"])
    return keep


def _from_ledger(props):
    """``plant_site`` が、この道具ではなく台帳(plant_layer_fixes.jsonl)で決めたものか。"""
    return bool(props.get(PLANT_KEY)) and props.get(f"_src:{PLANT_KEY}", SOURCE) != SOURCE


def point_sites(layers, known):
    """発電所の層にあって、OSM に敷地の形が無い発電所(台帳で足したもの)を、点の敷地にする。

    relation は形が OSM の書き出しに出ないだけで、中心が構内にあるとは限らないので使わない。
    """
    from shapely.geometry import Point

    out = {}
    for feats in layers:
        for f in feats:
            g, p = f.get("geometry") or {}, f.get("properties") or {}
            if g.get("type") != "Point" or idle_plant(p, copies=True):
                continue
            lon, lat = g["coordinates"][0], g["coordinates"][1]
            key = plant_key(p, lat, lon)
            if key in known or key[0] in "@r":
                continue
            out[key] = {"site": key, "name": p.get("name") or "", "source": str(p.get("fuel_type") or ""),
                        "geom": Point(lon * _LON0, lat * _LAT0), "at": [round(lat, 5), round(lon, 5)]}
    return out


def drop_reversed(twins, layers):
    """台帳が逆向きに決めている対応を除く。両方を使うと、2 つの地物が互いを指して、同じ発電所が 2 回数えられる。"""
    ledger = {_uid(f["properties"]): str(f["properties"][PLANT_KEY]) for feats in layers for f in feats
              if _from_ledger(f.get("properties") or {})}
    return {k: v for k, v in twins.items() if ledger.get(v) != k}


def site_alias(layers, twins):
    """敷地の番号 → 印に書く番号。同じ敷地の 2 つ目の地物(twins・台帳の ``plant_site``)の印を、残すほうに寄せる。"""
    to = dict(twins)
    for feats in layers:
        for f in feats:
            p = f.get("properties") or {}
            if _from_ledger(p):
                to[_uid(p)] = str(p[PLANT_KEY])
    out = {}
    for site in to:
        end, seen = site, set()
        while end in to and end not in seen:
            seen.add(end)
            end = to[end]
        out[site] = end
    return out


def renamed(rows, alias):
    """印の敷地の番号を alias で書き換え、重なったものを 1 つにする。"""
    out = []
    for r in rows:
        r = {**r, "site": alias.get(r["site"], r["site"])} if isinstance(r, dict) else alias.get(r, r)
        if r not in out:
            out.append(r)
    return out


def mark_plants(features, sites, twins):
    """発電所の層 [地物] → {並びの番号: (敷地の番号, 決めた理由)}。自分の番号のままでよいものは入れない。"""
    from shapely.geometry import Point

    out = {}
    for i, f in enumerate(features):
        g, p = f.get("geometry") or {}, f.get("properties") or {}
        if g.get("type") != "Point":
            continue
        if _from_ledger(p) or idle_plant(p):
            continue
        lon, lat = g["coordinates"][0], g["coordinates"][1]
        key = plant_key(p, lat, lon)
        source = str(p.get("fuel_type") or p.get("plant:source") or "").split(";")[0]
        if key in sites.by_id:
            if key in twins:
                out[i] = (twins[key], "same_site")
            continue
        pt = Point(lon * _LON0, lat * _LAT0)
        near = sites.near(pt, SAME_NAME_KM)
        inside = [r for d, r in near if d == 0 and r["geom"].area > 0]
        # 入れ子(発電所の中の太陽光など)は、同じ種類のものだけ、小さい敷地の順
        inside = sorted((r for r in inside if same_kind(r["source"], source)),
                        key=lambda r: (r["source"] != source, r["geom"].area, r["site"]))
        core = name_core(p.get("name"))
        same = [r for d, r in near if core and name_core(r["name"]) == core and same_kind(r["source"], source)]
        hit, how = (inside[0], "inside") if inside else (same[0], "name") if same else (None, None)
        if hit:
            out[i] = (twins.get(hit["site"], hit["site"]), how)
    return out


def load_manual(path=MANUAL_PATH):
    """手で決めた出口。[{"site", "line"|"substation", "at"?, "evidence"}]。"""
    import yaml

    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return (yaml.safe_load(f) or {}).get("sites") or []


def _uid(props):
    kind = {"way": "w", "relation": "r", "node": "n"}.get(str(props.get("osm_type") or ""))
    return props.get("agj_id") or (f"{kind}{props['osm_id']}" if kind and props.get("osm_id") else "")


def _place_uid(feat):
    """番号の無い補足の地物の番号(ビルダーの ``_feature_uid`` と同じ ``p:緯度,経度``)。"""
    c = (feat.get("geometry") or {}).get("coordinates") or [0.0, 0.0]
    while isinstance(c[0], (list, tuple)):
        c = c[0]
    return f"p:{c[1]:.5f},{c[0]:.5f}"


def apply_manual(marks, features, manual, layer):
    """手で決めた出口を足す。同じ点・同じ変電所に自動で付いた印とは入れ替える。戻り値は {並びの番号: 根拠}。"""
    why = {}
    by_uid = {_uid(f.get("properties") or {}) or _place_uid(f): i for i, f in enumerate(features)}
    by_hand = {}
    for m in manual:
        i = by_uid.get(str(m.get(layer) or "")) if m.get(layer) else None
        if i is None:
            continue
        cur = marks.setdefault(i, [])
        if i not in why:                     # 自動の印は、手で決めたものがあればどける
            by_hand[i] = []
        if layer == "line":
            lon, lat = m["at"][1], m["at"][0]
            coords = features[i]["geometry"]["coordinates"]
            c = min(coords, key=lambda q: math.hypot((q[0] - lon) * _LON0, (q[1] - lat) * _LAT0))
            row = {"at": [round(c[0], 7), round(c[1], 7)], "site": str(m["site"])}
            cur[:] = [r for r in cur if r in by_hand[i] or _rc(r["at"]) != _rc(row["at"])]
        else:
            row = str(m["site"])
            cur[:] = [r for r in cur if r in by_hand[i]]
        if row not in cur:
            cur.append(row)
        by_hand[i].append(row)
        why[i] = m.get("evidence") or ""
    return why


def _read(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def run(data_dir, sites, manual, write=False):
    """全地域に印を付ける。DB に入れる行(基底の地物の分)と、件数を返す。"""
    from src.db.geojson_sync import feature_key_for

    layers = [(_read(os.path.join(data_dir, f"{r}_plants.geojson")) or {}).get("features") or [] for r in REGIONS]
    twins = drop_reversed(same_sites(sites), layers)
    alias = site_alias(layers, twins)
    sites = Sites({**sites.by_id, **point_sites(layers, sites.by_id)})
    rows, count = [], Counter()
    at = None
    for region in REGIONS:
        for name in (f"{region}_lines.geojson", f"{region}_lines_supplement.geojson"):
            at = vertex_lines((_read(os.path.join(data_dir, name)) or {}).get("features") or [], at)
    for region in REGIONS:
        for layer, key, marker in (("lines", LINE_KEY, mark_lines),
                                   ("substations", SUBSTATION_KEY, mark_substations),
                                   ("plants", PLANT_KEY, None)):
            base = _read(os.path.join(data_dir, f"{region}_{layer}.geojson"))
            if base is None:
                continue
            sup_path = os.path.join(data_dir, f"{region}_{layer}_supplement.geojson")
            sup = _read(sup_path) if layer != "plants" else None
            feats = base["features"] + (sup["features"] if sup else [])
            if marker is None:
                got, why = {i: v for i, (v, how) in mark_plants(feats, sites, twins).items()}, {}
            else:
                got = mark_lines(feats, sites, at) if layer == "lines" else marker(feats, sites)
                got = {i: renamed(v, alias) for i, v in got.items()}
                why = apply_manual(got, feats, manual, "line" if layer == "lines" else "substation")
            for f in feats:
                p = f.get("properties") or {}
                if layer != "plants" or not _from_ledger(p):
                    p.pop(key, None)
            seen = Counter()
            for i, f in enumerate(base["features"]):
                k = feature_key_for(f)[0]
                seen[k] += 1
                k = k if seen[k] == 1 else f"{k}#{seen[k]}"       # 取り込み(ingest)と同じ番号の付け方
                if i not in got:
                    continue
                val = got[i] if isinstance(got[i], str) else json.dumps(got[i], ensure_ascii=False)
                rows.append({"layer": layer, "region": region, "feature_key": k, "field": key, "value": val,
                             "source": SOURCE_MANUAL if i in why else SOURCE, "quote": why.get(i) or None})
            for i, v in got.items():
                feats[i]["properties"][key] = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            count[layer] += len(got)
            if write:
                for path, doc in ((os.path.join(data_dir, f"{region}_{layer}.geojson"), base), (sup_path, sup)):
                    if doc is not None:
                        with open(path, "w", encoding="utf-8") as f:
                            json.dump(doc, f, ensure_ascii=False)
    return rows, count, twins


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--plants", required=True, help="OSM の発電所(osmium export -f geojsonseq -u type_id)")
    ap.add_argument("--data-dir", default=os.path.join(ROOT, "data"))
    ap.add_argument("--manual", default=MANUAL_PATH, help="手で決めた出口(YAML)")
    ap.add_argument("--rows", help="DB に入れる行(enrichments と同じ形の JSONL)の書き出し先")
    ap.add_argument("--write", action="store_true", help="--data-dir の GeoJSON に直接書く")
    a = ap.parse_args(argv)
    sites = Sites(read_plants(a.plants))
    rows, count, twins = run(a.data_dir, sites, load_manual(a.manual), write=a.write)
    if a.rows:
        with open(a.rows, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"発電所の印: 線 {count['lines']:,}・変電所 {count['substations']:,}・層の対応 {count['plants']:,}"
          f"(同じ敷地の 2 つ目 {len(twins)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
