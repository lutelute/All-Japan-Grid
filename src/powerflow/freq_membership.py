"""周波数の根拠が無い設備を、どの同期系のものとみなすか(介入#66・#67)。

各地域の OSM の抜き出しは四角い範囲なので、50/60 Hz の境では隣の会社の設備が両方の
ファイルに入る。``frequency`` のタグか一般送配電の会社名があれば外せるが、どちらも
無い設備は両方の網に残り、片方では必ず切れ端になる(全国の断片の約 3 割)。

決め方(上から順に、決まったところで止まる):

1. 自分の ``frequency`` のタグ。ただし一般送配電の設備で、OSM のタグだけが会社の周波数とも
   場所の周波数とも食い違うときはタグの誤りとみて会社の周波数を使う(#66)。根拠つきで直した値
   (``_src:frequency`` の印がある)は、そのまま使う
2. 一般送配電の会社名(``operator``)
3. 頂点を共有してつながる線の根拠。根拠の無い線が続くときはその先まで(#67)。電圧の級の違う線は、同じ鉄塔を通って
   いてもつながっていないので数えない(JR 東海の 77 kV の岩渕-沼津線は、東電の 154 kV の富士川線と鉄塔を 1 基共用していて、
   50 Hz と 60 Hz の両方の網に入っていた)
4. 建っている場所の周波数。静岡は富士川、長野・新潟は境界の資料
   (``data/reference/freq_boundary_mixed.geojson``)の外だけ。飛び地の中は決めない

決まらないものは、これまでどおりその地域の設備として残す。

周波数が同じでも、つながっていない同期系がある(50 Hz は北海道と東日本、60 Hz は沖縄と西日本)。北海道の
外接矩形には下北半島が、東北の外接矩形には渡島半島が入るので、相手側の設備の写しが必ず切れ端になる。領土の
地域のファイルに同じ設備があるので、``region`` を渡すと、全体が別の同期系の領土にある設備を外す。
無効化: 環境変数 ``AGJ_FREQ_MEMBERSHIP=legacy``(タグと会社名だけを見る、前の決め方)。
"""
from __future__ import annotations

import math
import os
from collections import defaultdict
from functools import lru_cache
from typing import Dict, List, Optional, Sequence, Tuple

from src.utils.voltage import KV_CLASSES, voltage_values_kv

LatLon = Tuple[float, float]

SYNC_ISLAND = {"hokkaido": "hokkaido", "tohoku": "east", "tokyo": "east", "chubu": "west",
               "hokuriku": "west", "kansai": "west", "chugoku": "west", "shikoku": "west",
               "kyushu": "west", "okinawa": "okinawa"}

# 一般送配電の会社名(の一部)→ 周波数。地域の抜き出しは重なっているので、たとえば中部(60 Hz)の抜き出しには
# 伊豆半島の東京電力(50 Hz)の設備が 1,000 件以上入る。反対の周波数の会社の設備はこの同期系には入らない。
# 同じ周波数の隣の会社の設備は残す(連系線の近くは隣の会社の設備のことが多い)。鉄道・J-POWER・発電事業者は
# ここに無いので、どこでも残る
_TSO_FREQ = {
    "北海道電力": 50, "東北電力": 50, "東京電力": 50,
    "中部電力": 60, "北陸電力": 60, "関西電力": 60,
    "中国電力": 60, "四国電力": 60, "九州電力": 60, "沖縄電力": 60,
}


def enabled(region: Optional[str] = None) -> bool:
    """10 地域のどれでもない名前(試験の合成データなど)は、場所の周波数で外さない。"""
    if region is not None and region not in SYNC_ISLAND:
        return False
    return os.environ.get("AGJ_FREQ_MEMBERSHIP") != "legacy"


def operator_freq(operator) -> Optional[int]:
    """その会社の周波数。一般送配電の会社名でなければ None。"""
    if not operator:
        return None
    for frag, hz in _TSO_FREQ.items():
        if frag in str(operator):
            return hz
    return None


@lru_cache(maxsize=200_000)
def freq_of_place(lat: float, lon: float) -> Optional[int]:
    """場所の周波数。飛び地のある市町村の中のように決められない所は None。"""
    from src.powerflow import region_attribution as ra

    pref = ra.prefecture_of(lat, lon)
    if pref in ra.UNIFORM_FREQ_PREFS:
        return ra.UNIFORM_FREQ_PREFS[pref]
    if pref == "静岡県":
        return ra.AREA_FREQ[ra.shizuoka_side(lat, lon)]
    if pref in ("長野県", "新潟県"):
        return None if ra.in_protected_zone(pref, lat, lon) else ra.AREA_FREQ[ra.PREF_AREA[pref]]
    return None


def _tag_tokens(props) -> List[float]:
    out = []
    for t in str(props.get("frequency") or "").replace("/", ";").split(";"):
        try:
            out.append(float(t.strip()))
        except ValueError:
            pass
    return out


def own_evidence(props, at: Optional[LatLon] = None) -> Optional[set]:
    """その設備だけで分かる周波数の集合。直流は {0}、分からなければ None。"""
    ac = {int(t) for t in _tag_tokens(props) if t in (50.0, 60.0)}
    op = operator_freq(props.get("operator"))
    if ac:
        if (op and op not in ac and not props.get("_src:frequency")
                and at is not None and freq_of_place(*at) == op):
            return {op}                     # OSM のタグだけが会社とも場所とも食い違う(#66)
        return ac
    if any(t == 0 for t in _tag_tokens(props)):
        return {0}
    return {op} if op else None


def _vkey(p: LatLon) -> Tuple[float, float]:
    return (round(p[0], 5), round(p[1], 5))


def _classes(props) -> frozenset:
    """線の電圧の級。書いていない線と、区間ごとに級の違う線(``voltage_sections``)は空(どの線ともつながりうる)。"""
    if props.get("voltage_sections"):
        return frozenset()
    return frozenset(min(KV_CLASSES, key=lambda k: abs(k - v)) for v in voltage_values_kv(props.get("voltage")))


@lru_cache(maxsize=200_000)
def _island_of_place(lat: float, lon: float) -> Optional[str]:
    from src.powerflow.region_attribution import area_of_coord

    return SYNC_ISLAND.get(area_of_coord(lat, lon))


_SAME_HZ = {"hokkaido": "east", "east": "hokkaido", "okinawa": "west", "west": "okinawa"}


def in_other_island(points: Sequence[LatLon], region: Optional[str]) -> bool:
    """全体が、同じ周波数の別の同期系の領土にあるか(北海道の写しに入った下北半島の線など)。"""
    here = SYNC_ISLAND.get(region or "")
    return here is not None and bool(points) and all(
        _island_of_place(*p) == _SAME_HZ[here] for p in points)


def line_membership(features: Sequence[dict], coords_of, region_hz: int,
                    region: Optional[str] = None) -> List[bool]:
    """線ごとに、この地域の網に入れるか。``features`` と同じ並び。"""
    n = len(features)
    co = [coords_of(f) for f in features]
    ev: List[Optional[set]] = [None] * n
    for i, f in enumerate(features):
        c = co[i]
        ev[i] = own_evidence(f["properties"], c[len(c) // 2] if c else None)
    kv = [_classes(f["properties"]) for f in features]
    at: Dict[tuple, List[int]] = defaultdict(list)
    for i in range(n):
        for p in co[i]:
            at[_vkey(p)].append(i)
    keep = [True] * n
    done = [False] * n
    for i in range(n):
        if ev[i] is not None:
            keep[i] = region_hz in ev[i]
            continue
        if done[i] or not co[i]:
            continue
        group, stack, seen = [], [i], set()
        done[i] = True
        while stack:
            j = stack.pop()
            group.append(j)
            for p in co[j]:
                for k in at[_vkey(p)]:
                    if kv[j] and kv[k] and not kv[j] & kv[k]:
                        continue            # 級の違う線は、鉄塔が同じだけ
                    if ev[k] is not None:
                        if len(ev[k]) == 1 and 0 not in ev[k]:
                            seen |= ev[k]
                    elif not done[k]:
                        done[k] = True
                        stack.append(k)
        if len(seen) == 1:
            ok = region_hz in seen
            for j in group:
                keep[j] = ok
        else:                                # つながる根拠が無いか、両方ある → 場所
            for j in group:
                hz = {freq_of_place(*co[j][0]), freq_of_place(*co[j][-1]),
                      freq_of_place(*co[j][len(co[j]) // 2])}
                keep[j] = not (len(hz) == 1 and None not in hz and region_hz not in hz)
    for i, c in enumerate(co):
        if keep[i] and c and in_other_island((c[0], c[len(c) // 2], c[-1]), region):
            keep[i] = False
    return keep


class SubstationMembership:
    """変電所を、この地域の網に入れるか。根拠の無い変電所は、着いている線で決める。"""

    def __init__(self, line_features, coords_of, line_keep, region_hz: int,
                 region: Optional[str] = None):
        self.hz = region_hz
        self.region = region
        self._grid: Dict[Tuple[int, int], List[Tuple[LatLon, bool]]] = defaultdict(list)
        for f, k in zip(line_features, line_keep):
            for p in coords_of(f):
                self._grid[(int(p[0] / 0.005), int(p[1] / 0.005))].append((p, k))

    def _touching(self, pts: Sequence[LatLon], reach_km: float) -> set:
        out = set()
        for la, lo in pts:
            a, b = int(la / 0.005), int(lo / 0.005)
            for u in (-1, 0, 1):
                for v in (-1, 0, 1):
                    for (qa, qo), k in self._grid.get((a + u, b + v), ()):
                        d = math.hypot((qa - la) * 110.95,
                                       (qo - lo) * 111.32 * math.cos(math.radians(la)))
                        if d <= reach_km:
                            out.add(k)
        return out

    def keep(self, props, centroid: LatLon, outline: Sequence[LatLon] = ()) -> bool:
        if in_other_island((centroid,), self.region):
            return False
        ev = own_evidence(props, centroid)
        if ev is not None:
            return self.hz in ev
        place = freq_of_place(*centroid)
        if place == self.hz:
            return True
        near = self._touching(list(outline) or [centroid], 0.15)
        if near:
            return True in near
        return place is None
