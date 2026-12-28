"""紀伊水道の直流連系線(阿南紀北直流幹線)を正典に足す(介入#28 のうち残した分)。

正典は交流の同期系ごとに組むので、周波数の無い直流の線は入らない。両端の変換所と、途中で海底ケーブルから
架空線に変わる由良開閉所は交流の側の点としてあるので、その間の 2 区間をここで足す。線形は OSM の way
「阿南紀北直流幹線」の写し(data/reference/anan_kihoku_route.json)。

潮流計算の網では止めた枝として扱う(直流は交流の輪を作らない。介入#31)。
無効化: 環境変数 AGJ_DC_TIES=off
"""
from __future__ import annotations

import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROUTE = os.path.join(ROOT, "data", "reference", "anan_kihoku_route.json")
SOURCE = "独立二次(Wikipedia/J-POWER): ja.wikipedia.org/wiki/紀伊水道直流連系設備"

# (線名, 片端の地物の番号, もう片端の地物の番号, 線形の名前)
SECTIONS = (
    ("阿南紀北直流幹線(DC連系)", "w217885658", "w109850439", "overhead"),                # 由良開閉所 — 紀北変換所
    ("阿南紀北直流幹線(海底ケーブル区間)", "w722673849", "w217885658", "submarine"),    # 阿南変換所 — 由良開閉所
)


def dc_tie_edges(nodes) -> list[dict]:
    """直流の 2 区間の枝。端の変電所が網に無ければ(地域を限って組んだときなど)、その区間は作らない。"""
    if os.environ.get("AGJ_DC_TIES") == "off":
        return []
    at = {}
    for n in nodes:
        if n.get("uid"):
            at.setdefault(n["uid"], [round(n["lat"], 5), round(n["lon"], 5)])
    with open(ROUTE, encoding="utf-8") as fh:
        routes = json.load(fh)
    out = []
    for name, ua, ub, key in SECTIONS:
        a, b = at.get(ua), at.get(ub)
        if a is None or b is None:
            continue
        mid = [list(p) for p in routes[key]]
        if _gap(mid[-1], a) < _gap(mid[0], a):
            mid.reverse()
        out.append({"a": a, "b": b, "kv": 0, "par": 1, "name": name, "path": [a, *mid, b],
                    "disclosure": SOURCE, "dc_tie": True})
    return out


def _gap(p, q):
    return abs(p[0] - q[0]) + abs(p[1] - q[1])
