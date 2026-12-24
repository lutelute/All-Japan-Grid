"""1 本の way が途中で別の線に変わるときの、区間ごとの電圧(介入#74)。

OSM の way には電圧のタグが 1 つしか付かない。電圧タグの無い way の中には、途中まで 154 kV の線、そこから先は
77 kV の線というように、実際には 2 本の線をつないで描いたものがある。way 全体に 1 つの電圧を入れることは
できないので、手直し(enrichments)の ``voltage_sections`` に、分かった区間だけを書く::

    [{"from": [lon, lat], "to": [lon, lat], "voltage": "77000", "name": "神戸三田線"}, ...]

``from``・``to`` は way の頂点の座標。頂点の番号ではなく座標で持つのは、OSM の更新で頂点が増減しても、
向きが逆になっても、同じ所を指せるようにするため。どの区間にも入らない所は、元のまま(電圧の無い線)残す。
区間の回線数が公表の表で分かるときは ``circuits``(併架は電圧の並びの順に ``2;1``)も書く(介入#85)。
``"voltage": "cut"`` の区間は線にしない(級の違う 2 本の線を 1 本に描いたときの継ぎ目。残すと、変圧器なしで
154 kV と 77 kV がつながる)。
"""
from __future__ import annotations

import json
import math
import os

KEY = "voltage_sections"
MATCH_KM = 0.1      # これより離れた頂点しか無い区間は、way の形が変わったとみて使わない


def enabled() -> bool:
    return os.environ.get("AGJ_VOLTAGE_SECTIONS") != "off"


def parse(value) -> list[dict]:
    """プロパティの値(JSON の文字列か list)→ 区間の list。読めなければ空。"""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, list):
        return []
    return [s for s in value if isinstance(s, dict) and s.get("from") and s.get("to") and s.get("voltage")]


def _nearest(coords, point):
    k = math.cos(math.radians(point[1]))
    d, i = min((math.hypot((c[0] - point[0]) * k, c[1] - point[1]) * 111.0, i)
               for i, c in enumerate(coords))
    return i if d <= MATCH_KM else None


def split_feature(feat: dict) -> list[dict]:
    """``voltage_sections`` を持つ線を、区間ごとの地物に分ける。持たない線はそのまま返す。"""
    props = feat.get("properties") or {}
    geom = feat.get("geometry") or {}
    sections = parse(props.get(KEY))
    if not sections or geom.get("type") != "LineString":
        return [feat]
    coords = geom["coordinates"]
    spans = []
    for s in sections:
        a, b = _nearest(coords, s["from"]), _nearest(coords, s["to"])
        if a is None or b is None or a == b:
            continue
        spans.append((min(a, b), max(a, b), s))
    spans.sort(key=lambda x: (x[0], x[1]))
    base = {k: v for k, v in props.items() if k != KEY}
    out, at = [], 0

    def add(a, b, extra):
        if b > a:
            out.append({**feat, "properties": {**base, **extra},
                        "geometry": {"type": "LineString", "coordinates": coords[a:b + 1]}})

    for a, b, s in spans:
        a = max(a, at)
        if b <= a:
            continue
        add(at, a, {})
        if s["voltage"] == "cut":
            at = b
            continue
        extra = {"voltage": str(s["voltage"])}
        if s.get("circuits"):
            extra["circuits"] = str(s["circuits"])
        if s.get("name") and s["name"] != props.get("name"):
            extra["name"], extra["_name_source"] = s["name"], "utility_disclosure"
        add(a, b, extra)
        at = b
    add(at, len(coords) - 1, {})
    return out if spans else [feat]     # 全体が cut の way は、1 本も残らない


def split_sections(features: list[dict]) -> list[dict]:
    """線の地物の一覧に、区間の分割を当てる。分けるものが無ければ同じ一覧を返す。"""
    if not enabled() or not any((f.get("properties") or {}).get(KEY) for f in features):
        return features
    out: list[dict] = []
    for f in features:
        out.extend(split_feature(f))
    return out
