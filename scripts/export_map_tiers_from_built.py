#!/usr/bin/env python3
"""系統図/エリアタブの地図タイルを **DB更新済み建造モデル** から再生成する (idempotent)。

    PYTHONPATH=. python scripts/export_map_tiers_from_built.py

背景 (なぜ作るか)
-----------------
`docs/js/grid_map.js` が描く線/変電所レイヤは
`docs/data/lines_{tier}.geojson` / `docs/data/subs_{tier}.geojson` を fetch する。
これらは 2026-04-23 の古いOSM生抽出由来で、正典(DB更新済み建造モデル)を反映して
いなかった (例: 東京の変電所が 1726 件 ← 建造モデルは 4215 ノード/2232 変電所)。
Ybus が最近傍近似でDB非反映だったのと同型の欠陥。本スクリプトは唯一の正典である
`docs/data/built/all.json`(2026-06-17, ノードに region 付き)から tier geojson を
機械的に再生成し、stale を解消する。

入力 (読み取り専用)
-------------------
docs/data/built/all.json  : {nodes:[{id,lat,lon,kv,main,deg,sub,name,region}],
                             edges:[{a:[lat,lon],b:[lat,lon],kv,par,path:[[lat,lon]...]}]}
                             sub=1 が変電所 / sub=0 が接続点(junction)。
                             ※ built の座標は [lat, lon] 順。GeoJSON は [lon, lat] 順。
docs/data/regions.json    : 既存の region メタ(list)。frequency_hz を保持する。
docs/data/substations.geojson : 変電所の **キュレーション属性**(operator/category_ja/
                             voltage_source 等)の供給元(旧基底OSM由来の C層相当)。built は
                             幾何+表示名4フィールドのみなので、ここから属性を結合して焼き込む。

出力 (上書き・2026-10-21 から docs/data/map/ に。docs/data/ 直下の同名ファイルは
build_static_site.py が基底 OSM から書くもので、そのまま残す)
-------------
docs/data/map/subs_275kv.geojson   docs/data/map/lines_275kv.geojson
docs/data/map/subs_154kv.geojson   docs/data/map/lines_154kv.geojson
docs/data/map/subs_all.geojson     docs/data/map/lines_all.geojson
docs/data/map/regions.json     (substations/lines 件数 + bbox を built から再計算、
                                frequency_hz/name_* は docs/data/regions.json の値を保持)
docs/data/flow_map/subs_light.geojson  潮流マップ(docs/flow_map.html)の変電所の層。名前・電圧・つながりだけ
                                (2026-12-24 から。それまで 2026-08-18 に一度作ったきりで、正典が変わっても古いままだった)

フィールド契約 (grid_map.js を精読して確定)
-------------------------------------------
- tier ファイル命名: subs_{suffix}.geojson / lines_{suffix}.geojson、suffix∈{275kv,154kv,all}。
  grid_map.js voltageTier(minKv): 500↑→275kv(clientFilter500) / 275↑→275kv / 154↑→154kv /
  それ未満→all(clientFilter 110/66/0)。すなわち suffix ファイルは「閾値以上を全部含む」帯。
    275kv = kv>=275 を全部 / 154kv = kv>=154 を全部 / all = 全件(kv<154 と null/不明 も含む)。
- feature プロパティ (lines/subs 共通、これだけ読まれる):
    _region      : 英語 region (filterByRegion / REGION_COLORS のキー)
    _region_ja   : 日本語 region (ポップアップ/ツールチップ/リスト表示)
    _display_name: 表示名 (subs=node.name / lines=建造edgeに名前が無いので "")
    _voltage_kv  : 電圧(数値 or null)。filterByVoltage / voltageColor / voltageKvToBracket。
  geometry: subs=Point(変電所のみ) / lines=LineString。座標は [lon, lat]。
- lines の、正典の枝の欄(2026-12-25。値のあるときだけ):
    _par 回線数・_ps その根拠(published/manual/tag/cables/adjacent)・_ks 電圧を隣の線から当てた印(adjacent)
    _wc 1 相の導体数・_ws その根拠(impedance/tag/osm/capacity)・_km 長さ・_ug 地中と海底の長さ・_est 道筋が推定の長さ(km)
  OSM のタグ(_cir・_cab・_wir・_op…)は、枝の `ways`(OSM の線の番号)で引く。_cir は OSM に書かれた値だけ
  (公表の値で置き換えた線は `_osm:circuits`。公表の値で埋めた線には出さない)。
- subs の、正典から数えた欄(2026-12-25。src/model/canon_sites.py):
    _lv 級ごとの線の数・回線数・1 相の導体数・地中の線の数(label_levels)・_tr 公表の変圧器の台数(label_banks)・_kind 正典の種類
- subs の追加属性(属性結合・grid_map.js buildSubPopup が読む): name/operator/operator_en/
  region_ja/voltage_kv/voltage_source/voltage_label/frequency_hz/rating/category_ja/
  substation_type/gas_insulated/ref/addr_city/website。値があるキーのみ焼く。
  `_attr_source`∈{uid,coord,name}=属性の突合方法(出所明示)。2026-12-24 から、正典の点の `uid`
  (OSM の id)で結ぶのを先にした(それまでの名前と座標では「○○変電所 275kV」のような電圧の付いた
  名前が当たらず、5 割ほどだった)。OSM に無く公表資料から足した変電所は、補足のファイル
  (data/*_substations_supplement.geojson)の事業者と出どころを焼く(`_supp`・`_pos`・`_src_url`、
  `_attr_source`="supplement")。どれにも無いノードは _attr_source 無し(捏造で埋めない)。
- 異常/欠損電圧: grid_map.js は kv<=0 や kv>1100 を「不明」とし高電圧ビューから除外する。
  建造モデルの不明電圧は kv==0.0。本スクリプトは捏造防止のため _voltage_kv=null とし、
  偽の 500kV を作らない。null/不明は 'all' タイルにのみ載る(帯閾値を満たさないため)。

base extract(data/ 直下のOSM生抽出)・okinawa補完(data/okinawa_*)・
generators.geojson は触らない。
"""
import glob
import json
import math
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.model.canon_sites import banks_of, label_banks, label_levels, sites_of  # noqa: E402
from src.model.site_transformers import load_banks  # noqa: E402
from src.powerflow.line_media import path_km  # noqa: E402
from src.topology import line_geometry as LG  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILT_ALL = os.path.join(ROOT, "docs", "data", "built", "all.json")
DATA_DIR = os.path.join(ROOT, "docs", "data")
REGIONS_JSON = os.path.join(DATA_DIR, "regions.json")      # 読む(frequency_hz・名前の正)
# 書き出し先。docs/data/lines_*・subs_* は build_static_site.py が基底 OSM から同じ名前で書き、
# deploy でも regenerate_all でもこのスクリプトの後に走るので、正典の地図が一度も表示されて
# いなかった(2026-10-21 に確認: 地図の線 40,087 本 = 基底 OSM、正典は枝 19,944)。別の場所に書く
OUT_DIR = os.path.join(DATA_DIR, "map")
SUBS_LIGHT = os.path.join(DATA_DIR, "flow_map", "subs_light.geojson")   # 潮流マップの変電所の層

# 座標精度: 既存タイル / slim_geojson.py に合わせ 4 桁 (≈11m、可視化に十分)。
COORD_PRECISION = 4

# 日本に実在する最高電圧は 500kV。これを超える値は OSM 多値タグの連結パースミス。
# grid_map.js KV_MAX_REAL と一致させ、捏造防止のため不明(null)化する。
KV_MAX_REAL = 1100.0

# 属性結合の供給元(C層相当=旧 substations.geojson)と、grid_map.js buildSubPopup が読むキー集合。
SUBS_ENRICH = os.path.join(DATA_DIR, "substations.geojson")
POPUP_FIELDS = [
    "name", "operator", "operator_en", "region_ja", "voltage_kv", "voltage_source",
    "voltage_label", "frequency_hz", "rating", "category_ja", "substation_type",
    "gas_insulated", "ref", "addr_city", "website",
]
# OSM に無く、公表資料から足した変電所(補足)。事業者と出どころを焼く(2026-12-24)
SUBS_SUPPLEMENT = os.path.join(ROOT, "data", "*_substations_supplement.geojson")
SUPPLEMENT_FIELDS = ["_supp", "_pos", "_src_url"]
# 名前一致で属性を結合する際、座標がこの距離(km)を超えたら別物として捨てる(誤接続防止)。
ATTR_NAME_MAX_KM = 2.0

# region 英 → 日 (grid_map.js REGION_NAMES_JA と一致)
REGION_JA = {
    "hokkaido": "北海道", "tohoku": "東北", "tokyo": "東京",
    "chubu": "中部", "hokuriku": "北陸", "kansai": "関西",
    "chugoku": "中国", "shikoku": "四国", "kyushu": "九州",
    "okinawa": "沖縄",
}

# tier suffix と、その帯に含める下限 kv。grid_map.js voltageTier の選択先と一致。
# suffix ファイルは「下限以上を全部含む」累積帯。'all' は閾値 0 = 全件(null/不明含む)。
TIER_SUFFIXES = ["275kv", "154kv", "all"]
TIER_MIN_KV = {"275kv": 275.0, "154kv": 154.0, "all": 0.0}


def clean_kv(kv):
    """建造モデルの kv を grid_map.js の電圧契約に合わせて正規化。

    不明/欠損/異常(<=0 または >1100)は捏造防止のため None を返す(偽 500kV を作らない)。
    正常値は float で返す。
    """
    if kv is None:
        return None
    try:
        v = float(kv)
    except (TypeError, ValueError):
        return None
    if not (v > 0) or v > KV_MAX_REAL:
        return None
    return v


def r(x):
    return round(float(x), COORD_PRECISION)


def kv_in_tier(kv, suffix):
    """この feature(電圧 kv, None 可)が suffix タイルに載るか。

    grid_map.js: suffix ファイルは下限以上を累積で含む。
    null/不明(kv None)は閾値を満たせないので 'all'(下限0)にのみ載る。
    """
    floor = TIER_MIN_KV[suffix]
    if kv is None:
        return floor <= 0.0          # all のみ
    return kv >= floor


def _haversine_km(lat1, lon1, lat2, lon2):
    """2点間の距離(km)。名前一致属性の座標妥当性チェック用(誤接続防止)。"""
    rlat1, rlat2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


def load_attr_sources():
    """substations.geojson から属性を読み、座標index(4桁)・名前index・id の index を作る。

    返り値 (by_coord, by_name, by_uid):
      by_coord: {(lat4,lon4): props}             厳密座標一致用
      by_name : {name: [(props, lat, lon), ...]} 名前一致用(同名は座標で最寄りを選ぶ)
      by_uid  : {uid: props}                     正典の点の uid(OSM の id か、補足の agj_id)
    ファイルが無ければ (None, None, None)=属性結合なし(従来どおり幾何のみで安全に縮退)。
    """
    if not os.path.exists(SUBS_ENRICH):
        print(f"  (no attr source {SUBS_ENRICH}; emitting geometry-only subs)")
        return None, None, None
    with open(SUBS_ENRICH, encoding="utf-8") as f:
        feats = json.load(f).get("features", [])
    by_coord, by_name, by_uid = {}, {}, {}
    for ft in feats:
        g = ft.get("geometry") or {}
        c = g.get("coordinates")
        if not c or len(c) < 2 or c[0] is None or c[1] is None:
            continue
        lon, lat = float(c[0]), float(c[1])        # GeoJSON は [lon,lat]
        props = ft.get("properties") or {}
        by_coord.setdefault((round(lat, COORD_PRECISION), round(lon, COORD_PRECISION)), props)
        nm = (props.get("name") or "").strip()
        if nm:
            by_name.setdefault(nm, []).append((props, lat, lon))
        if props.get("osm"):
            by_uid.setdefault(props["osm"], props)
    n_osm = len(by_uid)
    by_uid.update(load_supplement_attrs())
    print(f"  attr source: {len(feats)} features ({n_osm} ids, {len(by_coord)} coord keys, "
          f"{len(by_name)} unique names) + supplement {len(by_uid) - n_osm}")
    return by_coord, by_name, by_uid


def load_supplement_attrs(pattern=SUBS_SUPPLEMENT):
    """OSM に無く、公表資料から足した変電所の {agj_id: 属性}。事業者と、どこから採ったかだけを持つ。"""
    out = {}
    for path in sorted(glob.glob(pattern)):
        with open(path, encoding="utf-8") as f:
            for ft in json.load(f).get("features", []):
                p = ft.get("properties") or {}
                if p.get("agj_id"):
                    out[p["agj_id"]] = {
                        "operator": p.get("operator"), "_supp": 1,
                        "_pos": p.get("position_source"), "_src_url": p.get("source_url")}
    return out


def match_attr(node, by_coord, by_name, by_uid=None):
    """built ノードに属性を突合する。戻り値 (props|None, source|None)。

    優先順: (0) 正典の点の uid='uid'(OSM の id)か 'supplement'(公表資料から足した変電所)、
    (1) 4桁座標厳密一致='coord'、(2) 名前完全一致='name'
    (ただし座標が ATTR_NAME_MAX_KM を超える同名は別物として捨てる=誤接続防止)。
    どれも当たらなければ (None, None)=供給元に存在しない(捏造で埋めない)。
    """
    hit = (by_uid or {}).get(node.get("uid"))
    if hit is not None:
        return hit, "supplement" if hit.get("_supp") else "uid"
    lat, lon = float(node["lat"]), float(node["lon"])
    hit = by_coord.get((round(lat, COORD_PRECISION), round(lon, COORD_PRECISION)))
    if hit is not None:
        return hit, "coord"
    nm = (node.get("name") or "").strip()
    if nm and nm in by_name:
        best, best_d = None, 1e9
        for props, plat, plon in by_name[nm]:
            d = _haversine_km(lat, lon, plat, plon)
            if d < best_d:
                best_d, best = d, props
        if best is not None and best_d <= ATTR_NAME_MAX_KM:
            return best, "name"
    return None, None


def build_sub_features(nodes, by_coord=None, by_name=None, by_uid=None, sites=None, banks=None):
    """sub==1 のノードを Point feature 化(座標 [lon,lat]、4桁丸め)。

    建造モデルでは同一物理変電所が電圧別に複数ノードへ分かれる(例 "X 154kV"/"X 66kV"、
    同一 lat/lon)。これは旧 geojson が電圧別 Point を持っていたのと同じ粒度なので
    そのまま 1 ノード=1 feature とする(=捏造でない・潰さない)。

    by_coord/by_name/by_uid が与えられれば、substations.geojson の属性を結合して焼き込む
    (POPUP_FIELDS のうち値があるキーのみ + _attr_source)。供給元に無いノードは幾何のみ。
    sites(sites_of の戻り値)と banks(load_banks の戻り値)が与えられれば、正典から数えた線と、公表の変圧器の台数も焼く。
    """
    inside = {}
    for uid, s in (sites or {}).items():
        inside[uid] = {k: v for k, v in (("_lv", label_levels(s)), ("_tr", label_banks(banks_of(s, banks or {}))),
                                         ("_kind", s.kind)) if v}
    feats = []
    joined = Counter()
    for n in nodes:
        if n.get("sub") != 1:
            continue
        lat, lon = n.get("lat"), n.get("lon")
        if lat is None or lon is None:
            continue
        region = n.get("region") or ""
        props = {
            "_region": region,
            "_region_ja": REGION_JA.get(region, ""),
            "_display_name": n.get("name") or "",
            "_voltage_kv": clean_kv(n.get("kv")),
            "_main": bool(n.get("main")),
            **inside.get(str(n.get("uid") or n.get("id")), {}),
        }
        if by_coord is not None:
            attrs, src = match_attr(n, by_coord, by_name, by_uid)
            joined[src or "none"] += 1
            if attrs:
                for k in POPUP_FIELDS + SUPPLEMENT_FIELDS:
                    v = attrs.get(k)
                    if v is not None and v != "":
                        props[k] = v
                props["_attr_source"] = src
        feats.append({
            "type": "Feature",
            "properties": props,
            "geometry": {
                "type": "Point",
                "coordinates": [r(lon), r(lat)],
            },
        })
    if by_coord is not None:
        tot = sum(joined.values())
        print("  attr join: " + " ".join(f"{k}={joined[k]}" for k in ("uid", "supplement", "coord", "name", "none"))
              + f" -> covered {100 * (tot - joined['none']) // max(tot, 1)}% of {tot} subs")
    return feats


def build_subs_light(nodes):
    """潮流マップの変電所の層。1 点 = 1 feature で、名前 n・電圧 kv(不明は 0)・本系統につながるか m だけを持つ。"""
    return [{"type": "Feature",
             "geometry": {"type": "Point", "coordinates": [round(float(n["lon"]), 5), round(float(n["lat"]), 5)]},
             "properties": {"n": n.get("name") or "", "kv": int(round(clean_kv(n.get("kv")) or 0)),
                            "m": 1 if n.get("main") else 0}}
            for n in nodes
            if n.get("sub") == 1 and n.get("lat") is not None and n.get("lon") is not None]


def _edge_region(edge, nodes_by_coord):
    """edge には region が無いので、端点(a)に最も近い実ノードの region を引く。

    a/b/path は [lat,lon]。座標を 4桁丸めキーで突き合わせる(ノードと同じ座標格子)。
    引けない場合は path[0] でも試し、最後は "" を返す(捏造しない)。
    """
    for pt in (edge.get("a"), (edge.get("path") or [None])[0], edge.get("b")):
        if not pt:
            continue
        key = (round(float(pt[0]), COORD_PRECISION), round(float(pt[1]), COORD_PRECISION))
        reg = nodes_by_coord.get(key)
        if reg:
            return reg
    return ""


# ── 線の OSM のタグ(回線数・導体数・素導体数・事業者など)を正典の枝に移す(2026-11-07) ──
# 正典の枝は OSM のタグを持たないので、地図のカードに回線数・導体数が出なかった。枝の `ways`(もとになった OSM の線の
# 番号)で基底 OSM の線(data/{region}_lines.geojson)を引き、電圧の合う線のタグを移す。2026-12-25 まで座標の一致で
# 結んでいたが、同じ鉄塔を通る別の線のタグが混じることがあった。
OSM_LINE_TAGS = {           # OSM のタグ → 地図の線のプロパティ
    "circuits": "_cir",     # 回線数
    "cables": "_cab",       # 導体数(電線の本数。3 相なら 回線数×3)
    "wires": "_wir",        # 素導体数(1 相あたり。single/double/triple/quad)
    "operator": "_op",      # 事業者
    "location": "_loc",     # underground など
    "line": "_ltype",       # busbar など
    "frequency": "_freq",   # 周波数(0 は直流。回線数を導体数から推定するときに使う)
    "material": "_mat",     # 導体の種類(送電線に付いていることはほとんど無い)
    "conductor": "_mat",
    "cable": "_mat",
}
LINE_SOURCES = os.path.join(ROOT, "data")


def _kvset(v):
    return {round(float(x) / 1000.0, 1) for x in re.findall(r"\d+(?:\.\d+)?", str(v or "")) if float(x) >= 1000}


def _osm_value(pr, key):
    """OSM に書かれた値。公表の値で置き換えたもの(``_src:<key>``)は、元の値(``_osm:<key>``)か、無ければ None。"""
    return pr.get(f"_osm:{key}") if pr.get(f"_src:{key}") else pr.get(key)


def load_osm_line_tags(data_dir=None):
    """基底 OSM の線のタグ {番号("w123"): (電圧の集合, タグ)}。"""
    out = {}
    for reg in REGION_JA:
        p = os.path.join(data_dir or LINE_SOURCES, f"{reg}_lines.geojson")
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
        for ft in d.get("features", []):
            pr = ft.get("properties") or {}
            oid = pr.get("osm_id") if pr.get("osm_type", "way") == "way" else None
            if not oid or f"w{oid}" in out:
                continue                      # 手で足した線(supplement)は OSM のタグを持たない
            tags = {}
            for k, short in OSM_LINE_TAGS.items():
                v = _osm_value(pr, k)
                if v not in (None, "") and short not in tags:
                    tags[short] = str(v)
            out[f"w{oid}"] = (_kvset(pr.get("voltage")), tags)
    return out


def osm_tags_for_edge(e, osm_tags):
    """枝のもとになった OSM の線(``ways``)のうち、電圧の合うものから、タグを集める。

    1 本の枝が OSM の線いくつかにまたがるので、違う値は「/」でつなぐ
    (例: 回線数 "2/1" は区間によって 2 回線と 1 回線)。
    """
    ekv = clean_kv(e.get("kv"))
    cand = []
    for w in e.get("ways") or ():
        if w not in osm_tags:
            continue                          # 公表資料から足した線(番号が agj:…)
        kvs, tags = osm_tags[w]
        if ekv is None or not kvs or any(abs(x - ekv) < 0.6 for x in kvs):
            cand.append((int(w[1:]), tags))
    if not cand:
        return {}
    out = {"_osm": [oid for oid, _ in cand[:6]]}
    for short in sorted(set(OSM_LINE_TAGS.values())):
        vals = []
        for _, tags in cand:
            v = tags.get(short)
            if v and v not in vals:
                vals.append(v)
        if vals:
            out[short] = "/".join(vals[:3])
    return out


# 正典の枝の欄 → 地図の線のプロパティ(値のあるときだけ)
LINE_FACTS = {"kv_src": "_ks", "par_src": "_ps", "wires": "_wc", "wires_src": "_ws", "cable_km": "_ug", "est_km": "_est"}
# 線名の無い枝に、網を組むときに付いた目印。名前としては出さない(変電所の構内のつなぎ・引込など)
NOT_A_NAME = re.compile(r"^(?:[a-z]+_line_\d+|leadin|namebind|.* intra-substation .* stub)$")


# 線の座標は丸めない(小数 6 桁 ≈ 0.1 m)。4 桁(≈11 m)に丸めていたので、線が鉄塔からずれていた(2026-11-07)
LINE_PRECISION = 6


def build_line_features(edges, nodes_by_coord, osm_tags=None, net=None):
    """edge を LineString feature 化。

    geometry は path(実ルート、[lat,lon])を [lon,lat] へ反転して採用。
    path が無い edge(stitch/tie 等、約 1/4)は端点 [a,b] の 2 点線にフォールバック。
    _display_name は built edge の name(OSM線名。build_editor_data が付与)を採用。
    名前が無い edge は ""(JS側で "Unnamed" 表示)。捏造はしない。

    もとの線(``ways``)のある枝は、正典の道筋のまま描く。2026-12-25 まで全部の枝を OSM の線をたどる形に描き直していて、
    公表資料から足した線が、並んで走る別の線へ引き寄せられていた(100 m を超えて動いた線が 1,200 本ほど)。
    描き直すのは、道筋を持たない枝(連系線・地域のつなぎ目・引込)だけ。
    """
    feats = []
    for e in edges:
        path = e.get("path")
        if not path or len(path) < 2:
            a, b = e.get("a"), e.get("b")
            if not a or not b:
                continue
            path = [a, b]
        geom_props = {}
        if net is not None and not e.get("ways"):
            # 枝の形を OSM の実際の経路(鉄塔をたどる形)に描き直す(src/topology/line_geometry.py)。
            # 見つからない区間は直線のまま残し、_unr(その区間の始点の番号)で地図に破線で出す
            has_path = bool(e.get("path")) and len(e.get("path")) >= 2
            out, straight, _st = LG.refine([(float(a_), float(b_)) for a_, b_ in path], clean_kv(e.get("kv")), net, has_path)
            if len(out) >= 2:
                path = out
            if straight:
                geom_props["_unr"] = straight
                geom_props["_geom"] = "straight" if len(path) == 2 else "partial"
            elif not has_path:
                geom_props["_geom"] = "found"      # 形の無い枝に、OSM の線をたどる経路を探して当てた
        coords = [[round(float(lon), LINE_PRECISION), round(float(lat), LINE_PRECISION)] for (lat, lon) in path]
        if len(coords) < 2:
            continue
        region = _edge_region(e, nodes_by_coord)
        feats.append({
            "type": "Feature",
            "properties": {
                "_region": region,
                "_region_ja": REGION_JA.get(region, ""),
                "_display_name": "" if NOT_A_NAME.match(e.get("name") or "") else e.get("name") or "",
                "_voltage_kv": clean_kv(e.get("kv")),
                "_main": bool(e.get("main")),
                "_par": e.get("par") or 1,
                **{short: round(e[k], 2) if isinstance(e[k], float) else e[k] for k, short in LINE_FACTS.items() if e.get(k)},
                "_km": round(path_km([(float(p[0]), float(p[1])) for p in path]), 2),
                **(osm_tags_for_edge(e, osm_tags) if osm_tags else {}),
                **geom_props,
            },
            "geometry": {
                "type": "LineString",
                "coordinates": coords,
            },
        })
    return feats


def write_geojson(path, features):
    fc = {"type": "FeatureCollection", "features": features}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(fc, f, ensure_ascii=False, separators=(",", ":"))


def recompute_regions(sub_feats, line_feats):
    """regions.json を built 由来の件数 + bbox で更新。frequency_hz/name_* は保持。"""
    with open(REGIONS_JSON, encoding="utf-8") as f:
        regions = json.load(f)

    # built 由来の per-region 件数 (subs = sub feature 数、lines = line feature 数)
    sub_count, line_count = {}, {}
    # bbox は built ノード/線の全 feature 座標から
    bbox = {}  # region -> [lat_min, lat_max, lon_min, lon_max]

    def acc(region, lat, lon):
        if region not in bbox:
            bbox[region] = [lat, lat, lon, lon]
        else:
            b = bbox[region]
            b[0] = min(b[0], lat); b[1] = max(b[1], lat)
            b[2] = min(b[2], lon); b[3] = max(b[3], lon)

    for fe in sub_feats:
        reg = fe["properties"]["_region"]
        sub_count[reg] = sub_count.get(reg, 0) + 1
        lon, lat = fe["geometry"]["coordinates"]
        if reg:
            acc(reg, lat, lon)
    for fe in line_feats:
        reg = fe["properties"]["_region"]
        line_count[reg] = line_count.get(reg, 0) + 1
        if reg:
            for lon, lat in fe["geometry"]["coordinates"]:
                acc(reg, lat, lon)

    for rentry in regions:
        rid = rentry["id"]
        rentry["substations"] = sub_count.get(rid, 0)
        rentry["lines"] = line_count.get(rid, 0)
        # bbox は built 実データがある region だけ更新(無ければ既存値を残す=捏造しない)。
        # frequency_hz / name_en / name_ja / plants は一切触らない。
        if rid in bbox:
            b = bbox[rid]
            rentry["bounding_box"] = {
                "lat_min": round(b[0], 3), "lat_max": round(b[1], 3),
                "lon_min": round(b[2], 3), "lon_max": round(b[3], 3),
            }

    with open(os.path.join(OUT_DIR, "regions.json"), "w", encoding="utf-8") as f:
        json.dump(regions, f, ensure_ascii=False, indent=2)
    return regions


def count_old(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return len(json.load(f).get("features", []))
    except Exception:
        return None


def main():
    if not os.path.exists(BUILT_ALL):
        print(f"ERROR: built model not found: {BUILT_ALL}", file=sys.stderr)
        return 1

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(BUILT_ALL, encoding="utf-8") as f:
        built = json.load(f)
    nodes = built.get("nodes", [])
    edges = built.get("edges", [])
    print(f"built/all.json: {len(nodes)} nodes, {len(edges)} edges "
          f"(model generated {built.get('generated')})")

    # 座標(4桁) -> region。edge の region 推定に使う(node と同じ格子)。
    nodes_by_coord = {}
    for n in nodes:
        lat, lon = n.get("lat"), n.get("lon")
        if lat is None or lon is None:
            continue
        nodes_by_coord[(round(float(lat), COORD_PRECISION),
                        round(float(lon), COORD_PRECISION))] = n.get("region") or ""

    print("\n=== attribute join from substations.geojson (C層属性を D層へ焼き込み) ===")
    by_coord, by_name, by_uid = load_attr_sources()
    all_subs = build_sub_features(nodes, by_coord, by_name, by_uid, sites_of(built), load_banks())
    n_lv, n_tr = (sum(1 for f in all_subs if f["properties"].get(k)) for k in ("_lv", "_tr"))
    print(f"変電所の中: 線の着く点 {n_lv}・公表の変圧器の台数のある点 {n_tr}(全 {len(all_subs)} 点)")
    osm_tags = load_osm_line_tags()
    net = LG.load_net(LINE_SOURCES, list(REGION_JA))
    print(f"OSM の線の網: 点 {len(net.pos):,}・端どうしの橋 {getattr(net, 'n_bridges', 0):,}")
    all_lines = build_line_features(edges, nodes_by_coord, osm_tags, net)
    n_unr = sum(1 for f in all_lines if f["properties"].get("_unr"))
    n_found = sum(1 for f in all_lines if f["properties"].get("_geom") == "found")
    print(f"線の形: 経路を探して当てた形の無い枝 {n_found}・直線の区間が残った線 {n_unr}")
    n_osm = sum(1 for f in all_lines if f["properties"].get("_osm"))
    n_cir = sum(1 for f in all_lines if f["properties"].get("_cir"))
    n_cab = sum(1 for f in all_lines if f["properties"].get("_cab"))
    print(f"OSM の線のタグ: {len(osm_tags)} 本から、地図の線 {len(all_lines)} 本のうち {n_osm} 本に対応 "
          f"(回線数あり {n_cir}・導体数あり {n_cab})")
    print(f"derived: {len(all_subs)} substation Points, {len(all_lines)} line LineStrings")

    # null/不明電圧の件数(捏造せず all タイルにのみ載るもの)
    null_sub = sum(1 for f in all_subs if f["properties"]["_voltage_kv"] is None)
    null_line = sum(1 for f in all_lines if f["properties"]["_voltage_kv"] is None)
    print(f"  unknown/null kv (kept as null, 'all' tile only): "
          f"{null_sub} subs, {null_line} lines")

    # tier ごとに分配して書き出し + old/new 比較
    print("\n=== tier file regeneration (old -> new feature counts) ===")
    print(f"{'file':<26}{'old':>8}{'new':>8}")
    summary = []
    for suffix in TIER_SUFFIXES:
        subs_t = [f for f in all_subs if kv_in_tier(f["properties"]["_voltage_kv"], suffix)]
        lines_t = [f for f in all_lines if kv_in_tier(f["properties"]["_voltage_kv"], suffix)]

        subs_path = os.path.join(OUT_DIR, f"subs_{suffix}.geojson")
        lines_path = os.path.join(OUT_DIR, f"lines_{suffix}.geojson")
        old_subs = count_old(subs_path)
        old_lines = count_old(lines_path)

        write_geojson(subs_path, subs_t)
        write_geojson(lines_path, lines_t)

        for name, old, new in [
            (f"subs_{suffix}.geojson", old_subs, len(subs_t)),
            (f"lines_{suffix}.geojson", old_lines, len(lines_t)),
        ]:
            print(f"{name:<26}{('-' if old is None else old):>8}{new:>8}")
            summary.append((name, old, new))

    # regions.json (件数 + bbox 更新、frequency_hz 保持)
    light = build_subs_light(nodes)
    old_light = count_old(SUBS_LIGHT)
    os.makedirs(os.path.dirname(SUBS_LIGHT), exist_ok=True)
    write_geojson(SUBS_LIGHT, light)
    print(f"flow_map/subs_light.geojson: {'-' if old_light is None else old_light} -> {len(light)}")

    print("\n=== regions.json (built件数 + bbox 更新、frequency_hz は保持) ===")
    regions = recompute_regions(all_subs, all_lines)
    print(f"{'region':<10}{'subs':>7}{'lines':>8}{'freqHz':>8}")
    for re_ in regions:
        print(f"{re_['id']:<10}{re_['substations']:>7}{re_['lines']:>8}{re_['frequency_hz']:>8}")

    # JSON 妥当性検証(再読込) + サンプル feature
    print("\n=== validation: json.load round-trip + sample features ===")
    ok = True
    for suffix in TIER_SUFFIXES:
        for kind in ("subs", "lines"):
            p = os.path.join(OUT_DIR, f"{kind}_{suffix}.geojson")
            try:
                with open(p, encoding="utf-8") as f:
                    d = json.load(f)
                assert d["type"] == "FeatureCollection"
                _ = d["features"]
            except Exception as exc:  # noqa: BLE001
                ok = False
                print(f"  INVALID {p}: {exc}")
    p = os.path.join(OUT_DIR, "regions.json")
    try:
        with open(p, encoding="utf-8") as f:
            json.load(f)
    except Exception as exc:  # noqa: BLE001
        ok = False
        print(f"  INVALID {p}: {exc}")
    print(f"  all JSON valid: {ok}")

    # サンプル feature(座標順 [lon,lat] の確認込み)
    def sample(path, n=1):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d["features"][:n]

    print("\n  sample subs_275kv.geojson feature:")
    for fe in sample(os.path.join(OUT_DIR, "subs_275kv.geojson")):
        print("   ", json.dumps(fe, ensure_ascii=False))
    print("  sample lines_275kv.geojson feature (coords truncated):")
    for fe in sample(os.path.join(OUT_DIR, "lines_275kv.geojson")):
        c = fe["geometry"]["coordinates"]
        fe2 = {**fe, "geometry": {"type": "LineString",
                                  "coordinates": c[:3] + (["..."] if len(c) > 3 else [])}}
        print("   ", json.dumps(fe2, ensure_ascii=False))
        # 座標順チェック: 日本は lon≈123..146 / lat≈24..46。先頭座標で [lon,lat] を確認。
        lon, lat = c[0][0], c[0][1]
        order_ok = (120 <= lon <= 150) and (20 <= lat <= 50)
        print(f"    coord-order check first=[{lon},{lat}] -> [lon,lat] plausible: {order_ok}")

    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
