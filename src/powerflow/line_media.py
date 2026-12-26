"""線の区間ごとの素性: 地中か架空か、1 相の導体数とその根拠、道筋が測ったものか推定か。

``snapped_topology`` が線の地物を点と枝に組むあいだ、区間の素性を ``mix`` (内訳) として枝に持たせる。

    mix = {(地中か, 導体数, 導体数の根拠, 道筋が推定か): 延長 km}

次数 2 の点をたたむときは足し合わせ、最後に ``summary`` で枝の欄にする。

- ``cable_km``   地中・水底の延長
- ``wires``      架空の区間の導体数(いちばん長いもの。0 = 分からない)
- ``wires_src``  その根拠(``impedance`` 公表のインピーダンス / ``tag`` 地物の wires タグ / ``osm`` 同じ線のほかの区間のタグ /
                 ``capacity`` 公表の設備容量)
- ``est_km``     道筋が測ったものでない延長(道路に沿わせた・直線で結んだ・推測の引込)

道筋(介入#91)。公表の資料が書いているのは線の両端だけで、地中線の道筋はどこにも公表されていない。そこで道筋は道路・
地理院の送電線・航空写真の鉄塔に沿わせて推定し、地物の線形として持つ(``geometry_source`` = road / gsi / photo)。
推定の道筋の途中の頂点は、そこを通る別の線とはつながっていないので、網の点にはしない(``as_ends``)。OSM の地中線にも、
道筋を略して両端を直線で結んだ区間がある。その道筋は data/reference/cable_route_sections.jsonl に区間ごとに持つ。

``AGJ_LINE_ROUTES=straight`` で、どちらの道筋も使わず直線に戻す(長さも直線の長さになる)。
"""
from __future__ import annotations

import functools
import json
import math
import os
import re
import unicodedata

SECTIONS_FILE = os.path.join("reference", "cable_route_sections.jsonl")
CONDUCTORS_FILE = os.path.join("reference", "conductor_counts.jsonl")
CANDIDATES_FILE = os.path.join("reference", "connection_candidates.jsonl")

#: 道筋が測ったものでないことを示す geometry_source
ESTIMATED = ("road", "straight")

_WIRES = {"single": 1, "double": 2, "twin": 2, "triple": 3, "quad": 4, "fivefold": 5, "sixfold": 6, "eightfold": 8}

#: 送配電会社 → 地域。県境の線は隣の地域の取り出しにも入るので、導体数の表は会社の地域で引く
_COMPANY = {"北海道電力": "hokkaido", "東北電力": "tohoku", "東京電力": "tokyo", "中部電力": "chubu", "北陸電力": "hokuriku",
            "関西電力": "kansai", "中国電力": "chugoku", "四国電力": "shikoku", "九州電力": "kyushu", "沖縄電力": "okinawa"}


def _km(p, q) -> float:
    r1, r2 = math.radians(p[0]), math.radians(q[0])
    h = math.sin((r2 - r1) / 2) ** 2 + math.cos(r1) * math.cos(r2) * math.sin(math.radians(q[1] - p[1]) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


def path_km(path) -> float:
    return sum(_km(p, q) for p, q in zip(path, path[1:]))


def _k5(p):
    return round(p[0], 5), round(p[1], 5)


def routes_enabled() -> bool:
    return os.environ.get("AGJ_LINE_ROUTES") != "straight"


# ── 道筋 ─────────────────────────────────────────────────────────────────────

def as_ends(feat: dict) -> dict:
    """公表が両端だけの線を、両端の 2 点の線にする。沿わせた道筋は ``_route`` に移す。

    見分けるのは ``medium_basis``(両端だけが公表されている線に付けた、地中か架空かの根拠)。地理院の線や OSM の線形を
    そのままたどった補足の線(``ends_only`` だけのものも)は、途中の鉄塔に別の線が着くので、頂点を残す。
    """
    props, geom = feat.get("properties") or {}, feat.get("geometry") or {}
    co = geom.get("coordinates") or []
    if not props.get("medium_basis") or geom.get("type") != "LineString" or len(co) < 3:
        return feat
    return {**feat, "properties": {**props, "_route": co}, "geometry": {**geom, "coordinates": [co[0], co[-1]]}}


@functools.lru_cache(maxsize=8)
def cable_sections(path: str) -> dict:
    """OSM の地中線の、道筋を略して直線で描かれた区間の道筋。{way の番号: {(始点, 終点): [(lat, lon)…]}}(両方の向き)。"""
    out: dict = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                row = json.loads(line)
                p = [(la, lo) for lo, la in row["path"]]
                rows = out.setdefault(str(row["osm_id"]), {})
                rows[_k5(p[0]), _k5(p[-1])] = p
                rows[_k5(p[-1]), _k5(p[0])] = p[::-1]
    return out


def routes_of(props: dict, coords: list, sections: dict) -> dict:
    """線分の番号 j(coords[j-1] → coords[j])→ (道筋 [(lat, lon)…], 長さ km)。直線どおりの線分は入れない。"""
    if not routes_enabled():
        return {}
    if props.get("_route"):
        path = [(c[1], c[0]) for c in props["_route"]]
        return {1: (path, path_km(path))}
    rows = sections.get(str(props.get("osm_id"))) if props.get("osm_id") else None
    out = {}
    for j in range(1, len(coords)) if rows else ():
        path = rows.get((_k5(coords[j - 1]), _k5(coords[j])))
        if path:
            path = [tuple(coords[j - 1]), *path[1:-1], tuple(coords[j])]
            out[j] = (path, path_km(path))
    return out


# ── 導体数 ───────────────────────────────────────────────────────────────────

def base_name(name) -> str:
    """線名から、全角・空白・回線番号(1・2L、No.3、括弧書き)を除いた形。"""
    s = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(name or ""))).replace("ヶ", "ケ")
    return re.sub(r"(\d+[・,~\-/]?\d*L|\d+号線?|No\.?\d+.*|\(.*?\))$", "", s)


def _tag_counts(raw) -> list:
    out = []
    for part in str(raw or "").split(";"):
        part = part.strip().lower()
        if part:
            out.append(min(int(part), 8) if part.isdigit() else _WIRES.get(part, 0))
    return out


def tagged_wires(props: dict, classes: list) -> dict:
    """OSM の wires タグ → {級: 導体数}。``classes`` はタグの順の級の列。

    数が級と同じだけ並んでいれば対にする。1 つだけのとき、2 導体以上なら上の級のもの、単導体なら全部の級のもの。
    """
    ws = _tag_counts(props.get("wires"))
    if not ws or not classes:
        return {}
    out: dict = {}
    if len(ws) == len(classes):
        for c, w in zip(classes, ws):
            out[c] = max(out.get(c, 0), w)
    elif len(set(classes)) == 1 or max(ws) > 1:
        out[max(classes)] = max(ws)
    else:
        out = {c: 1 for c in classes}
    return {c: w for c, w in out.items() if w}


def wires_in_order(props: dict, classes: list) -> list:
    """線の並び(``classes`` はその級)ごとの導体数。タグが同じ数だけ並んでいなければ、級ごとの数。0 は分からない。"""
    ws = _tag_counts(props.get("wires"))
    if len(ws) == len(classes):
        return ws
    known = tagged_wires(props, classes)
    return [known.get(c, 0) for c in classes]


@functools.lru_cache(maxsize=8)
def conductor_table(path: str) -> dict:
    """data/reference/conductor_counts.jsonl → {(地域, 線名, 級): (導体数, 根拠)}。"""
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                out[r["region"], r["line"], float(r["kv"])] = (int(r["wires"]), r["basis"])
    return out


def wires_of(props: dict, classes: list, names: list, region: str, table: dict) -> dict:
    """{級: (導体数, 根拠)}。公表のインピーダンス → この地物のタグ → 同じ線のタグ → 公表の設備容量 の順(介入#90)。"""
    tags = tagged_wires(props, classes)
    company = str(props.get("operator") or "")
    region = next((r for c, r in _COMPANY.items() if company.startswith(c)), region)
    out = {}
    for i, c in enumerate(classes):
        if c in out:
            continue
        mine = [names[i]] if len(names) == len(classes) else names
        known = next((table[k] for n in mine if (k := (region, base_name(n), float(c))) in table), None)
        if known and (known[1] == "impedance" or c not in tags):
            out[c] = known
        elif c in tags:
            out[c] = (tags[c], "tag")
    return out


# ── 内訳 ─────────────────────────────────────────────────────────────────────

def merge_parallel(keep: dict, other: dict) -> dict:
    """同じ道筋の 2 本を 1 本の枝に足し合わせるとき。線形を残すほうの内訳。導体数が無ければ、もう一方の数を借りる。"""
    if any(n for (cab, n, _s, _e) in keep if not cab):
        return keep
    n, src = _dominant(other)
    if not n:
        return keep
    out: dict = {}
    for (cab, _n, _s, est), km in keep.items():
        k = (cab, 0, None, est) if cab else (False, n, src, est)
        out[k] = out.get(k, 0.0) + km
    return out


def add_up(a: dict, b: dict) -> dict:
    """次数 2 の点で 2 本をつないだ枝の内訳。"""
    out = dict(a)
    for k, km in b.items():
        out[k] = out.get(k, 0.0) + km
    return out


def _dominant(mix: dict) -> tuple:
    """架空の区間でいちばん長い導体数と、その根拠。"""
    by_n: dict = {}
    for (cab, n, src, _est), km in mix.items():
        if not cab and n:
            by_n.setdefault(n, {})
            by_n[n][src] = by_n[n].get(src, 0.0) + km
    if not by_n:
        return 0, None
    n = max(by_n, key=lambda q: (sum(by_n[q].values()), q))
    return n, max(sorted(by_n[n], key=str), key=lambda s: by_n[n][s])


def summary(mix: dict) -> dict:
    """枝の欄 {cable_km, wires, wires_src, est_km}。"""
    n, src = _dominant(mix)
    return {"cable_km": sum(km for (cab, *_), km in mix.items() if cab), "wires": n, "wires_src": src or "",
            "est_km": sum(km for (*_, est), km in mix.items() if est)}


# ── 候補 ─────────────────────────────────────────────────────────────────────

def candidate_lines(path: str, region: str) -> list:
    """網に入れていないつなぎの候補(data/reference/connection_candidates.jsonl)を、線の地物にして返す。

    既定では使わない。``AGJ_CANDIDATES=on`` のときだけ網に入れる(どれも接続の公表も地図の線も無い推測で、当たるのは
    ``hit_rate`` の割合)。
    """
    if os.environ.get("AGJ_CANDIDATES") != "on" or not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        rows = [r for r in map(json.loads, fh) if r["region"] == region]
    return [{"type": "Feature", "geometry": {"type": "LineString", "coordinates": r["path"]},
             "properties": {"agj_id": r["id"], "power": "line", "voltage": r["voltage"], "name": r["name"],
                            "circuits": r.get("circuits"), "supplement_source": "assumed", "basis": r["kind"],
                            "geometry_source": "straight"}} for r in rows]
