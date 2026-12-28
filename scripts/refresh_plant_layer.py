#!/usr/bin/env python3
"""発電所の層(data/{region}_plants.geojson)を、新しい OSM と出典つきの台帳から作り直す。並び順は変えない(2026-12-23)。

なぜ作り直すか: 2026-06 に、名前・会社・容量・燃料の空いた発電所へ、2 km 以内でいちばん近い国土数値情報(P03)の
発電所の値を、種類を見ずに写していた(scripts/enrich_plants_p03.py)。太陽光に近くの火力の 600 MW が入る、といった
誤りが 376 か所あり、写しは OSM のタグと混ざっていて後から見分けられない。P03 の利用条件も「非商用」で、この
リポジトリのデータ(ODbL)には合わない。そこで、

  - OSM にある値(名前・会社・燃料・出力・電圧)は、最新の OSM のタグから取り直す(P03 の写しは全部外れる)
  - OSM に無い値と OSM の誤りは、出典つきの台帳で決める
      data/reference/plant_layer_fixes.jsonl        名前・燃料・会社・出力・運転していないもの・足す発電所
      data/generator_capacity_sources.jsonl         出典つきの出力(前からある台帳。0 は「運転していない」)
  - 住所から作った名前(_name_source のあるもの)は残し、名前の無いものは OSM の市町村・町の名前から作る
  - OSM で消えた発電所は、150 m 以内に同じ種類の新しい地物があれば席を譲り、無ければ印(_osm_removed)を付けて残す
  - OSM の新しい発電所と、台帳の足す発電所は、1 か所 1 回だけ、領土の地域のファイルの末尾に足す

地物の並び順を守るのは、UC の発電機の id が {地域}_g{ファイルの中の番号} だから。座標も変えない(出典つきの出力の
索引が、座標 4 桁で引いている)。繰り返し流しても同じ結果になる。

使い方:
  python3 scripts/refresh_plant_layer.py extract <japan-*.osm.pbf> <作業フォルダ>
  python3 scripts/refresh_plant_layer.py apply <作業フォルダ> [--data-dir data] [--out-dir data] [--rows DBに入れる行.jsonl]
                                                 [--report 報告.json]
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import os
import pickle
import re
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from src.powerflow.plant_terminals import same_kind  # noqa: E402

REGIONS = ["hokkaido", "tohoku", "tokyo", "chubu", "hokuriku",
           "kansai", "chugoku", "shikoku", "kyushu", "okinawa"]
FIXES = os.path.join(ROOT, "data", "reference", "plant_layer_fixes.jsonl")
#: 番号の無い地物(九州・沖縄。別の抽出から作った)を OSM の敷地と同じものとみなす距離。座標は外接矩形の中心で、
#: 2,581 件のうち 2,577 件が 50 m 以内で合う
SAME_KM = 0.05
#: OSM で消えた発電所が、同じ種類の新しい地物に席を譲る距離
REPLACE_KM = 0.15
#: 名前を決めた台帳の出どころ。DB の書き出しは、住所から作った名前にも出どころの印(_src:name)を付けるので、値で見分ける
NAME_FIXED = ("audit_fix", "manual", "osm_generator")
#: 根拠の文に出てくる燃料の語 → 層の燃料。「石油化学」のような会社の名前は燃料とみない
QUOTED = (("coal", r"石炭"), ("gas", r"天然ガス|都市ガス|LNG|副生ガス|高炉ガス|転炉ガス|コークス炉ガス"),
          ("oil", r"重油|原油|軽油|残渣油|石油(?!化学|精製|製品|資源|株|会社|コンビナート)"), ("biomass", r"バイオマス|木質"),
          ("nuclear", r"原子力"), ("hydro", r"水力|揚水"), ("geothermal", r"地熱"), ("solar", r"太陽光"), ("wind", r"風力"),
          ("waste", r"廃棄物|ごみ"))
#: 台帳から層に入れる項目
FIELDS = ("name", "fuel_type", "operator", "capacity_mw", "service_state", "plant_site", "grid_area")
#: OSM の寿命のタグ(運転していないかどうかは src/powerflow/service_state.py が見る)と、運転の始まり・終わり
LIFE_TAGS = ("disused", "abandoned", "construction", "proposed", "start_date", "end_date")

# OSM の plant:source → 燃料。揚水も水力として扱う(UC が揚水の一覧で揚水に変える)
FUELS = {"coal": "coal", "gas": "gas", "natural_gas": "gas", "lng": "gas", "oil": "oil", "diesel": "oil",
         "nuclear": "nuclear", "hydro": "hydro", "water": "hydro", "wind": "wind", "solar": "solar",
         "photovoltaic": "solar", "biomass": "biomass", "biogas": "biomass", "biofuel": "biomass", "waste": "waste",
         "geothermal": "geothermal", "tidal": "tidal", "wave": "tidal", "battery": "battery"}
METHODS = {"photovoltaic": "solar", "wind_turbine": "wind", "fission": "nuclear", "run-of-the-river": "hydro",
           "water-storage": "hydro", "water-pumped-storage": "hydro", "anaerobic_digestion": "biomass"}
#: 燃料のタグが無いとき、名前の語で決める
NAME_FUELS = [(r"太陽光|ソーラー|メガソーラ|solar|サンシャイン|太陽の|PV", "solar"), (r"風力|ウイン|ウィン|wind", "wind"),
              (r"地熱|geothermal", "geothermal"), (r"水力|揚水|地下水", "hydro"), (r"バイオ|biomass|木質", "biomass"),
              (r"クリーンセンター|清掃|焼却|環境センター|ごみ|ゴミ|廃棄物|エコセンター|環境工場", "waste"),
              (r"原子力|原発(?!電)|nuclear", "nuclear"), (r"石炭", "coal")]
#: 同じ種類とみなす組(火力の燃料は、混焼や転換で書き方が揺れる)
LABEL = {"solar": "太陽光発電所", "wind": "風力発電所", "hydro": "水力発電所"}
#: 会社や団体の名前とみる語。太陽光の運用者には個人の名前が書いてあることがあり、公開のデータに写さない
ORG = re.compile(r"株|会社|有限|合同|合資|組合|法人|電力|電気|企業|公社|公団|機構|協会|協同|市$|町$|村$|県$|区$|都$|道$|府$"
                 r"|役所|役場|大学|学校|学園|高校|センター|エナジー|エネルギ|ソーラー|ファーム|発電|工業|建設|産業|開発|不動産"
                 r"|興業|商事|商会|商店|製作|工務店|電工|設備|水道|局|庁|省|寺|神社|農協|農園|牧場|漁協|病院|福祉|ガス|石油"
                 r"|製紙|製鉄|セメント|化学|自動車|鉄道|ホールディング|グループ|サービス|パワー|テック|システム|テクノ|ハウス"
                 r"|ホーム|リース|ジャパン|日本|誘電|[A-Za-z]{2,}", re.I)
#: 発電事業者の区分(公開ページの色分け)で、電力会社とみるもの
UTILITY = re.compile(r"(北海道|東北|東京|中部|北陸|関西|中国|四国|九州|沖縄)電力|電源開発|J-?POWER|JERA|日本原子力発電|HEPCO|TEPCO", re.I)


# ---------------------------------------------------------------- 取り出し
def extract(pbf: str, out_dir: str) -> dict:
    """OSM の抽出から、発電所のタグと中心、台帳が指す発電機、名前の無い発電所の市町村・町の名前を読む。"""
    from osm_refresh_inplace import OSM_COPYRIGHT, osm_stamp, read_opl, relation_points

    os.makedirs(out_dir, exist_ok=True)
    filt, opl = os.path.join(out_dir, "plants.osm.pbf"), os.path.join(out_dir, "plants.opl")
    fuels = "hydro,coal,gas,oil,diesel,biomass,biogas,biofuel,waste,nuclear,geothermal"
    subprocess.run(["osmium", "tags-filter", pbf, "nwr/power=plant", f"nwr/generator:source={fuels}",
                    "-o", filt, "--overwrite"], check=True)
    subprocess.run(["osmium", "cat", filt, "-f", "opl", "-o", opl, "--overwrite"], check=True)
    nodes, ways, rels = read_opl(opl)
    out = {"meta": {"source": os.path.basename(pbf), "osm_timestamp": osm_stamp(pbf), "copyright": OSM_COPYRIGHT},
           "plants": {}, "generators": {}}

    def put(key, tags, pts):
        lay = {"plant": "plants", "generator": "generators"}.get(tags.get("power"))
        if lay and pts:
            la, lo = [p[0] for p in pts], [p[1] for p in pts]
            out[lay][key] = {"tags": tags, "at": [round((min(la) + max(la)) / 2, 6), round((min(lo) + max(lo)) / 2, 6)]}

    for i, (la, lo, t) in sorted(nodes.items()):
        put(f"n{i}", t, [(la, lo)])
    for i, (t, ns) in sorted(ways.items()):
        put(f"w{i}", t, [nodes[n][:2] for n in ns if n in nodes])
    for i, (t, mem) in sorted(rels.items()):
        put(f"r{i}", t, relation_points(nodes, ways, rels, mem))
    out["places"] = place_names(pbf, out_dir, {k: v["at"] for k, v in out["plants"].items() if not name_of(v["tags"])})
    with open(os.path.join(out_dir, "osm_plants.pkl"), "wb") as fh:
        pickle.dump(out, fh)
    print(f"{out['meta']['source']} ({out['meta']['osm_timestamp']}): 発電所 {len(out['plants']):,}・"
          f"発電機 {len(out['generators']):,}・住所を引いた発電所 {len(out['places']):,}")
    return out


def place_names(pbf: str, out_dir: str, points: dict) -> dict:
    """{鍵: (緯度, 経度)} → {鍵: 「いわき市四倉町」}。OSM の行政区域(admin_level 7 市町村・8 区・9〜10 町)から。"""
    from shapely import STRtree
    from shapely.geometry import Point, shape

    filt, seq = os.path.join(out_dir, "admin.osm.pbf"), os.path.join(out_dir, "admin.geojsonseq")
    if not os.path.exists(seq):
        subprocess.run(["osmium", "tags-filter", pbf, "r/boundary=administrative", "-o", filt, "--overwrite"], check=True)
        subprocess.run(["osmium", "export", "-f", "geojsonseq", "--geometry-types=polygon", filt, "-o", seq,
                        "--overwrite"], check=True)
    geoms, info = [], []
    with open(seq, encoding="utf-8") as fh:
        for row in fh:
            f = json.loads(row.lstrip("\x1e"))
            p, lv = f["properties"], str(f["properties"].get("admin_level"))
            if p.get("boundary") == "administrative" and lv in ("7", "8", "9", "10") and p.get("name"):
                geoms.append(shape(f["geometry"]))
                info.append((int(lv), p["name"]))
    tree, out = STRtree(geoms), {}
    for k, (la, lo) in points.items():
        at = Point(lo, la)
        hit = {}
        for i in tree.query(at, predicate="intersects"):
            lv, name = info[int(i)]
            hit[lv] = name
        if 7 in hit:
            town = hit.get(10) or hit.get(9) or ""
            out[k] = hit[7] + ("" if hit.get(8) in (None, hit[7]) else hit[8]) + ("" if town in hit.values() and town in
                                                                                  (hit[7], hit.get(8)) else town)
    return out


# ---------------------------------------------------------------- OSM のタグの読み方
def name_of(tags: dict) -> str:
    return (tags.get("name") or tags.get("name:ja") or tags.get("name:en") or "").strip()


def fuel_of(tags: dict) -> str:
    """燃料。plant:source → generator:source → 発電の方式 → 名前の語。どれも無ければ unknown。"""
    for key in ("plant:source", "generator:source"):
        for x in re.split(r"[;,/]", str(tags.get(key) or "")):
            if x.strip().lower() in FUELS:
                return FUELS[x.strip().lower()]
    for key in ("plant:method", "generator:method"):
        if tags.get(key) in METHODS:
            return METHODS[tags[key]]
    name = name_of(tags)
    return next((f for rx, f in NAME_FUELS if re.search(rx, name, re.I)), "unknown")


def capacity_of(value):
    """「112 MW」→ 112.0。単位の書いていないもの・読めないものは None(W・kW・MW のどれか分からない)。"""
    m = re.match(r"\s*([\d.,]+)\s*(kW|MW|GW|W)p?\b", unicodedata.normalize("NFKC", str(value or "")), re.I)
    if not m:
        return None
    t = m.group(1)
    t = t.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", t) else t.replace(",", ".")
    try:
        mw = float(t) * {"kw": 1e-3, "mw": 1.0, "gw": 1e3, "w": 1e-6}[m.group(2).lower()]
    except ValueError:
        return None
    return round(mw, 6) if mw > 0 else None


def osm_values(tags: dict) -> dict:
    """OSM のタグ → 層の項目(前からの項目の並び)。"""
    fuel, op = fuel_of(tags), (tags.get("operator") or "").strip()
    if fuel == "solar" and not ORG.search(op):
        op = ""
    return {"name": name_of(tags), "name:ja": tags.get("name:ja", ""), "name:en": tags.get("name:en", ""),
            "operator": op, "fuel_type": fuel,
            "plant:source": tags.get("plant:source") or tags.get("generator:source") or "",
            "capacity_mw": capacity_of(tags.get("plant:output:electricity") or tags.get("generator:output:electricity")),
            "voltage": tags.get("voltage", ""), **{k: tags[k] for k in LIFE_TAGS if tags.get(k)}}


# ---------------------------------------------------------------- 当てはめ
def _km(a, b) -> float:
    return math.hypot((a[0] - b[0]) * 110.95, (a[1] - b[1]) * 111.32 * math.cos(math.radians(a[0])))


def key_of(props: dict):
    kind = {"way": "w", "relation": "r", "node": "n"}.get(str(props.get("osm_type") or ""))
    if kind and props.get("osm_id") not in (None, ""):
        return f"{kind}{props['osm_id']}"
    return props.get("agj_id")


def set_key(props: dict, key: str):
    if key[0] in "nwr" and key[1:].isdigit():
        props["osm_id"] = int(key[1:])
        props["osm_type"] = {"n": "node", "w": "way", "r": "relation"}[key[0]]
    else:
        props["agj_id"] = key


class Near:
    """中心の近い発電所の検索。"""

    def __init__(self, plants: dict):
        self.cell, self.plants = defaultdict(list), plants
        for k, v in plants.items():
            self.cell[round(v["at"][0], 2), round(v["at"][1], 2)].append(k)

    def find(self, at, km):
        a, b = round(at[0], 2), round(at[1], 2)
        ks = [k for i in (-0.01, 0, 0.01) for j in (-0.01, 0, 0.01)
              for k in self.cell.get((round(a + i, 2), round(b + j, 2)), ())]
        return sorted((_km(at, self.plants[k]["at"]), k) for k in ks if _km(at, self.plants[k]["at"]) <= km)


def old_name(props: dict):
    """いまの名前の出どころ。(出どころ, 名前)。P03 の写しかもしれない名前は使わない。"""
    name = props.get("name") or ""
    if not name or props.get("_src:name") in NAME_FIXED:
        return None, ""
    by = props.get("_enriched_by")
    if props.get("_name_source"):
        return ("nominatim" if by in ("p03", None) or not isinstance(by, str) else by), name
    if by == "p03":
        return "p03", name
    return ("jrp_lite" if by == "jrp_lite" else "osm"), name


def rebuilt(feat: dict, tags: dict, place: str) -> dict:
    """1 つの地物の属性を、OSM のタグから作り直す。残すのは番号・地域・住所から作った名前・前の名前・来歴の印。"""
    p = feat["properties"]
    new = osm_values(tags)
    by, before = old_name(p)
    keep = {k: p[k] for k in ("osm_id", "osm_type", "agj_id", "_region", "_region_ja", "_added_by", "_osm_replaces",
                              "_osm_removed", "_prev_name", "plant_site") if k in p}
    if by == "nominatim" or by == "osm_admin" or (by == "jrp_lite" and not new["name"]):
        if not new["name"]:                               # 住所から作った名前(九州・沖縄は前の抽出の名前)を使い続ける
            new["name"] = before
            keep["_name_source"], keep["_enriched_by"] = "geocoded", by
        elif new["name"] != before:
            keep["_prev_name"] = before
    elif by == "osm" and before != new["name"]:
        keep["_prev_name"] = before
    if not new["name"] and place:
        new["name"] = place + LABEL.get(new["fuel_type"], "発電所")
        keep["_name_source"], keep["_enriched_by"] = "geocoded", "osm_admin"
    return {**new, **keep}


def finish(props: dict, region: str, key: str):
    """表示用の項目を、ほかの項目に合わせる。"""
    from fetch_plants import FUEL_COLORS

    props["_region"] = region
    props["_display_name"] = props.get("name") or f"plant_{str(key).lstrip('nwr')}"
    props["_fuel_color"] = FUEL_COLORS.get(props.get("fuel_type"), FUEL_COLORS["unknown"])
    props["_category"] = "utility" if UTILITY.search(str(props.get("operator") or "")) else "ipp"


def read_fixes(path: str) -> list:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(row) for row in fh if row.strip()]


def check_fixes(fixes: list):
    """台帳の約束: 出典か根拠があること、同じ発電所の同じ項目が 2 通りの値を持たないこと。"""
    seen = {}
    for r in fixes:
        if not r.get("quote"):
            raise SystemExit(f"根拠(quote)の無い行: {r['plant']}")
        if r["source"] == "audit_fix" and not r.get("source_url"):
            raise SystemExit(f"出典の URL の無い行: {r['plant']}")
        for k in FIELDS:
            if k in r and seen.setdefault((r["plant"], k), r[k]) != r[k]:
                raise SystemExit(f"値が 2 通りある: {r['plant']} {k} = {seen[r['plant'], k]} / {r[k]}")


def quoted_fuels(*texts) -> set:
    """根拠の文に書いてある燃料。1 つも書いていなければ空。"""
    text = unicodedata.normalize("NFKC", " ".join(str(t or "") for t in texts))
    return {fuel for fuel, words in QUOTED if re.search(words, text)}


def put_fix(props: dict, field: str, value, row: dict):
    if field == "name" and props.get("name") and props["name"] != value and not props.get("_name_source"):
        props.setdefault("_prev_name", props["name"])
    if field == "name":
        for k in ("_name_source", "_enriched_by"):
            props.pop(k, None)
    props[field] = value
    props[f"_src:{field}"] = row["source"]
    if row.get("source_url"):
        props[f"_srcurl:{field}"] = row["source_url"]


def home_region(props: dict, at) -> str:
    """足す発電所を入れる地域: 領土(供給区域)。会社の周波数が違うときは、会社の地域(長野の東電の水力など)。"""
    from src.powerflow.freq_membership import own_evidence
    from src.powerflow.region_attribution import AREA_FREQ, area_of_coord
    from src.uc.scenario import OPERATOR_REGION

    here = area_of_coord(*at)
    ev = own_evidence(props, at)
    if ev and float(AREA_FREQ[here]) not in {float(x) for x in ev}:
        op = str(props.get("operator") or "")
        return next((r for word, r in OPERATOR_REGION.items() if word in op), here)
    return here


def sourced_capacity(files: dict, records=None) -> dict:
    """出典つきの出力の台帳(generator_capacity_sources.jsonl)を、公開ページと同じ当て方で当てる。{(地域, 番号): 台帳の行}。

    台帳の行は 1 つの地域のファイルの座標を指す。同じ地物がほかの地域のファイルにも入っているときは、そちらにも
    同じ値を入れる(どの写しを使っても同じ発電所になるように)。
    """
    import apply_capacity_sources as acs

    records = acs.load_records() if records is None else records
    feats, at = [], []
    for r in REGIONS:
        for i, f in enumerate(files[r]["features"]):
            p = f["properties"]
            if not p.get("_osm_removed") and not p.get("plant_site"):
                feats.append({"type": "Feature", "geometry": f["geometry"],
                              "properties": {k: p.get(k) for k in ("name", "_display_name", "_region", "fuel_type",
                                                                   "capacity_mw")}})
                at.append((r, i))
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "plants_all.geojson")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"type": "FeatureCollection", "features": feats}, fh, ensure_ascii=False)
        with contextlib.redirect_stdout(io.StringIO()):
            acs.main(tmp, [{**r, "note": f"{r.get('note') or ''}\n{n}"} for n, r in enumerate(records)])  # 当たった行の番号
        with open(path, encoding="utf-8") as fh:
            got = json.load(fh)["features"]
    out = {k: records[int(f["properties"]["capacity_source_note"].rsplit("\n", 1)[1])]
           for k, f in zip(at, got) if "capacity_mw_sourced" in f["properties"]}
    key = {k: key_of(files[k[0]]["features"][k[1]]["properties"]) for k in at}
    by_key = {key[k]: v for k, v in out.items() if key[k]}
    return {**{k: by_key[key[k]] for k in at if key[k] in by_key}, **out}


def apply(osm: dict, files: dict, fixes: list, mark: str, records=None) -> dict:
    """10 地域の FeatureCollection をその場で書き換える。戻り値は報告(件数・大きな変更・DB に入れる行)。"""
    check_fixes(fixes)
    plants, near = osm["plants"], Near(osm["plants"])
    date = (osm["meta"].get("osm_timestamp") or "")[:10]
    skip = {r["plant"] for r in fixes if r.get("skip")}
    given = {r["plant"] for r in fixes if r.get("add")}  # 台帳で足した発電所(OSM では発電所として描かれていない)
    by_site, count, big = defaultdict(list), Counter(), []
    for r in fixes:
        by_site[r["plant"]].append(r)
    before = {}

    # 1. いまある地物。番号を付け、消えたものは席を譲る
    have = {key_of(f["properties"]) for r in REGIONS for f in files[r]["features"]}
    for region in REGIONS:
        for i, f in enumerate(files[region]["features"]):
            p = f["properties"]
            before[region, i] = (p.get("name"), p.get("fuel_type"), p.get("capacity_mw"), p.get("operator"))
            lon, lat = f["geometry"]["coordinates"][:2]
            key, fuel = key_of(p), p.get("fuel_type")
            if key is None:
                hit = [k for d, k in near.find((lat, lon), SAME_KM) if same_kind(fuel_of(plants[k]["tags"]), fuel)]
                if hit:
                    key = hit[0]
                    set_key(p, key)
                    count["番号を付けた(九州・沖縄)"] += 1
            elif key not in plants and key[0] in "nwr" and not p.get("agj_id") and key not in osm["generators"] \
                    and key not in given:
                hit = [k for d, k in near.find((lat, lon), REPLACE_KM)
                       if k not in have and k not in skip and same_kind(fuel_of(plants[k]["tags"]), fuel)]
                if hit:
                    p["_osm_replaces"] = key
                    key = hit[0]
                    set_key(p, key)
                    count["OSM で消えた → 同じ場所の新しい地物"] += 1
                else:
                    p.setdefault("_osm_removed", date)
                    count["OSM で消えた(印を付けて残す)"] += 1
            tags = (plants.get(key) or osm["generators"].get(key) or {}).get("tags")
            if tags is None:                              # OSM に無いもの: P03 の写しだけを外す
                if p.get("_enriched_by") == "p03" or "_p03_distance_km" in p:
                    if not p.get("_name_source"):
                        p["name"] = ""
                    p["operator"], p["capacity_mw"] = "", None
                    for k in ("_enriched_by", "_p03_distance_km"):
                        p.pop(k, None)
                if (p.get("capacity_mw") or 0) <= 0:
                    p["capacity_mw"] = None
            else:
                f["properties"] = rebuilt(f, tags, osm["places"].get(key, ""))
            for k in [k for k in f["properties"] if k.startswith(("_src:", "_srcurl:")) and not k.endswith("plant_site")]:
                f["properties"].pop(k)
            for k in ("service_state", "grid_area"):
                f["properties"].pop(k, None)

    # 2. 新しい発電所と、台帳の足す発電所
    have = {key_of(f["properties"]) for r in REGIONS for f in files[r]["features"]}
    adds = [(k, v["tags"], v["at"]) for k, v in plants.items() if k not in have and k not in skip]
    adds += [(r["plant"], (osm["generators"].get(r["plant"]) or plants.get(r["plant"]) or {}).get("tags") or {}, r["at"])
             for r in fixes if r.get("add") and r["plant"] not in have and r["plant"] not in plants]
    done = set()
    for key, tags, at in adds:
        if key in done:
            continue
        done.add(key)
        f = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(at[1], 6), round(at[0], 6)]},
             "properties": {}}
        set_key(f["properties"], key)
        f["properties"] = rebuilt(f, tags, osm["places"].get(key, ""))
        f["properties"]["_added_by"] = mark
        for row in by_site.get(key, ()):                  # 地域は会社名も見て決める
            if row.get("operator"):
                f["properties"]["operator"] = row["operator"]
        region = home_region(f["properties"], (at[0], at[1]))
        files[region]["features"].append(f)
        count[f"足した({'台帳' if key not in plants else 'OSM'})"] += 1

    # 3. 台帳の値
    rows, used = [], set()
    for region in REGIONS:
        for i, f in enumerate(files[region]["features"]):
            p, key = f["properties"], key_of(f["properties"])
            for row in by_site.get(key, ()):
                used.add(key)
                for field in FIELDS:
                    if field in row:
                        put_fix(p, field, row[field], row)
                        rows.append((region, i, field, row[field], row))
            finish(p, region, key or f"{region}{i}")
    lost = sorted(set(by_site) - used - skip)
    if lost:
        raise SystemExit(f"台帳の発電所が層にも OSM にも無い: {lost[:20]}")

    # 4. 出典つきの出力の台帳。直しの台帳と食い違ったら止める
    clash, said = [], [(region, i, row) for region, i, field, _value, row in rows if field == "capacity_mw"]
    for (region, i), src in sourced_capacity(files, records).items():
        said.append((region, i, src))
        p, mw = files[region]["features"][i]["properties"], float(src["value"])
        if "_src:capacity_mw" in p and abs(float(p["capacity_mw"]) - mw) > max(0.01 * mw, 0.05):
            clash.append((region, p["name"], p["capacity_mw"], mw))
            continue
        row = {"source": "audit_fix", "source_url": src["source_url"], "retrieved_at": None,
               "quote": f"data/generator_capacity_sources.jsonl の「{p['name']}」の行"}
        for field, value in (("capacity_mw", mw),) + ((("service_state", "out_of_service"),) if mw == 0 else ()):
            if f"_src:{field}" not in p:
                put_fix(p, field, value, row)
                rows.append((region, i, field, value, row))
                count[f"出典つきの出力の台帳: {field}"] += 1
    if clash:
        raise SystemExit("出力が、直しの台帳と出典の台帳で違う: " + "; ".join(map(str, clash)))

    # 5. 出力の根拠に書いてある燃料が、層の燃料と違えば止める。建て替えのあとの出力だけを入れて、燃料が前のまま残ると、
    #    燃料別の実績の配り先が違ってくる(広野・鹿島・武豊の 3,530 MW が、石油のまま残っていた)
    wrong = {}
    for region, i, row in said:
        p = files[region]["features"][i]["properties"]
        fuels = quoted_fuels(row["quote"]) or quoted_fuels(row.get("note"))
        if fuels and "_src:fuel_type" not in p and p.get("fuel_type") not in fuels | {"unknown"}:
            wrong[key_of(p) or f"{region}{i}"] = f"{p.get('name')}: 層は {p.get('fuel_type')}、根拠は {'・'.join(sorted(fuels))}"
    if wrong:
        raise SystemExit("出力の根拠と燃料が違う。台帳に fuel_type の行を足す:\n  "
                         + "\n  ".join(f"{k} {v}" for k, v in sorted(wrong.items())))

    for region in REGIONS:
        for i, f in enumerate(files[region]["features"]):
            p = f["properties"]
            was = before.get((region, i))
            now = (p.get("name"), p.get("fuel_type"), p.get("capacity_mw"), p.get("operator"))
            if was:
                for k, a, b in zip(("名前", "燃料", "出力", "会社"), was, now):
                    count[f"変わった: {k}"] += (a or None) != (b or None) and not (k == "出力" and a == -1.0 and b is None)
            old_mw = max(was[2] or 0, 0) if was else 0
            if abs((p.get("capacity_mw") or 0) - old_mw) >= 30 or (max(p.get("capacity_mw") or 0, old_mw) >= 30 and was
                                                                  and (was[0], was[1]) != now[:2]):
                big.append([region, i, key_of(p), list(was) if was else None, list(now), p.get("service_state")])
    return {"meta": osm["meta"], "mark": mark, "counts": dict(count),
            "features": {r: len(files[r]["features"]) for r in REGIONS}, "big_changes": big, "rows": rows}


def db_rows(files: dict, rep: dict) -> list:
    """DB(enrichments)に入れる行。GeoJSON の _src: の印だけでは根拠の文が残らないので、別に渡す。"""
    from src.db.geojson_sync import feature_key_for

    keys = {}
    for region in REGIONS:
        seen = Counter()
        for i, f in enumerate(files[region]["features"]):
            k = feature_key_for(f)[0]
            seen[k] += 1
            keys[region, i] = k if seen[k] == 1 else f"{k}#{seen[k]}"
    return [{"layer": "plants", "region": region, "feature_key": keys[region, i], "field": field, "value": value,
             "source": row["source"], "source_url": row.get("source_url"),
             "quote": " / ".join(str(row[k]) for k in ("source_title", "quote", "note") if row.get(k)),
             "retrieved_at": row.get("retrieved_at")} for region, i, field, value, row in rep["rows"]]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("extract")
    a.add_argument("pbf")
    a.add_argument("work")
    b = sub.add_parser("apply")
    b.add_argument("work")
    b.add_argument("--data-dir", default=os.path.join(ROOT, "data"))
    b.add_argument("--out-dir")
    b.add_argument("--fixes", default=FIXES)
    b.add_argument("--rows", help="DB に入れる行(JSONL)")
    b.add_argument("--report")
    args = ap.parse_args(argv)
    if args.cmd == "extract":
        extract(args.pbf, args.work)
        return 0
    with open(os.path.join(args.work, "osm_plants.pkl"), "rb") as fh:
        osm = pickle.load(fh)
    files = {}
    for r in REGIONS:
        with open(os.path.join(args.data_dir, f"{r}_plants.geojson"), encoding="utf-8") as fh:
            files[r] = json.load(fh)
    date = (osm["meta"].get("osm_timestamp") or "")[:10]
    rep = apply(osm, files, read_fixes(args.fixes), f"refresh_plant_layer:{date}")
    out = args.out_dir or args.data_dir
    os.makedirs(out, exist_ok=True)
    for r in REGIONS:
        fc = files[r]
        fc["fetched_at"] = osm["meta"]["osm_timestamp"]
        log = [x for x in fc.get("refreshes", []) if x.get("mark") != rep["mark"]]
        fc["refreshes"] = log + [{"date": date, "source": osm["meta"]["source"], "osm_timestamp": osm["meta"]["osm_timestamp"],
                                  "script": "scripts/refresh_plant_layer.py", "mark": rep["mark"]}]
        with open(os.path.join(out, f"{r}_plants.geojson"), "w", encoding="utf-8") as fh:
            json.dump(fc, fh, ensure_ascii=False, separators=(",", ":"))
    rows = db_rows(files, rep)
    if args.rows:
        with open(args.rows, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"発電所の層: {sum(rep['features'].values()):,} 件、DB に入れる行 {len(rows):,}、大きな変更 {len(rep['big_changes'])}")
    for k, v in rep["counts"].items():
        print(f"  {k}: {v:,}")
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in rep.items() if k != "rows"}, fh, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
