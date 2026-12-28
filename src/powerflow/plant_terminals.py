"""発電所の出口(介入#83)と、発電所の所属(介入#84)。

**出口(#83)**: 正典の網では、電源線は発電所の構内で行き止まりになるか、2 本の線が会うだけの点になっていて、
そこが発電所だとはどこにも書かれていなかった。発電機の繋ぎ先は「最寄りの変電所」のような規則(介入#24)で選ぶ
ので、松浦(500 kV)や泊(275 kV)の発電機が、自分の線の先ではなく近くの 66 kV の変電所に載ることがあった。
そこで、線と変電所の地物に、その点が構内にある発電所の敷地の番号を持たせる::

    線      plant_sites = [{"at": [lon, lat], "site": "w605382257"}, ...]   (頂点が構内に着く)
    変電所  plant_sites = ["w605382257", ...]                              (構内の開閉所)

ビルダー(src/powerflow/snapped_topology.py)は、その点を次数 2 でも縮約せず、節点の ``plants`` として正典まで運ぶ。
発電機は、自分の敷地の番号を持つ節点に繋ぐ(選び方は TerminalPicker.pick)。印を付ける道具は
scripts/mark_plant_sites.py(OSM の発電所の敷地の形と線・変電所の重なり)、手で決めたものは config/plant_sites.yaml。
敷地の番号は OSM の番号('w605382257')。OSM に無く、台帳(data/reference/plant_layer_fixes.jsonl)で足した発電所は
``agj_id``('agj:p:木曽発電所')。

**所属(#84)**: 発電所の層は地域ごとに四角く切り出してあるので、境の発電所は隣の地域のファイルにも入り、東の島と
西の島の両方に繋がれていた。出口のある島 → 自分の周波数タグ・会社名 → 建っている場所の周波数、の順で
1 つの島に決め、その島に 1 回だけ繋ぐ。同じ敷地の 2 つ目の地物(層の属性 ``plant_site`` が同じもの)も 1 回にする。

無効化: 環境変数 ``AJG_PLANT_TERMINALS=0``(#83)、``AJG_PLANT_HOME=0``(#84)。
"""
from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from typing import Callable, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

LINE_KEY = SUBSTATION_KEY = "plant_sites"
PLANT_KEY = "plant_site"          # 発電所の層: OSM の番号が違う(番号が無い)とき、どの敷地か
MATCH_KM = 0.1                    # 印の座標と線の頂点を同じものとみなす距離
#: 発電所の出力が、出口に集まる枝の合計容量のこの倍を超えたら、出口の見立てか出力を疑って規則(#24)へ戻す。
#: 正しい出口は最大 1.6 倍(線の容量は電圧ごとの代表値)、取り違え・出力の誤りは 2.2 倍以上だった
TERMINAL_OVER = 2.0
#: 出力がこの値(MW)以下の発電所は、運べる出口のうち電圧の低いほうへ繋ぐ
SMALL_PLANT_MW = 50.0

#: 燃料の種類のまとまり。同じ発電所を、石炭と書く地物と混焼(mixed)と書く地物があるので、火力はひとまとめに比べる
KIND = {"coal": "thermal", "gas": "thermal", "oil": "thermal", "mixed": "thermal", "diesel": "thermal",
        "lng": "thermal", "biomass": "bio", "waste": "bio", "pumped_hydro": "hydro"}
_TYPE = {"way": "w", "relation": "r", "node": "n"}
_ISLANDS_OF_HZ = {50: ("east", "hokkaido"), 60: ("west", "okinawa")}


def enabled() -> bool:
    return os.environ.get("AJG_PLANT_TERMINALS") != "0"


def home_enabled() -> bool:
    return os.environ.get("AJG_PLANT_HOME") != "0"


def _json_list(value) -> list:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


def site_list(props: dict) -> Tuple[str, ...]:
    """変電所の ``plant_sites`` → 敷地の番号の並び。"""
    return tuple(str(s) for s in _json_list(props.get(SUBSTATION_KEY)) if s)


def line_marks(props: dict, coords: Sequence[Tuple[float, float]],
               prec: int = 4) -> Dict[Tuple[float, float], FrozenSet[str]]:
    """線の ``plant_sites`` → {丸めた頂点(緯度, 経度): 敷地の番号の集合}。``coords`` は (緯度, 経度) の並び。

    座標で持つのは、OSM の更新で頂点が増減したり向きが変わったりしても、同じ所を指せるようにするため。
    """
    out: Dict[Tuple[float, float], Set[str]] = {}
    for m in _json_list(props.get(LINE_KEY)):
        if not isinstance(m, dict) or not m.get("at") or not m.get("site") or not coords:
            continue
        lon, lat = float(m["at"][0]), float(m["at"][1])
        d, i = min((_km((lat, lon), c), i) for i, c in enumerate(coords))
        if d <= MATCH_KM:
            out.setdefault((round(coords[i][0], prec), round(coords[i][1], prec)), set()).add(str(m["site"]))
    return {k: frozenset(v) for k, v in out.items()}


def _km(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot((a[0] - b[0]) * 110.95,
                      (a[1] - b[1]) * 111.32 * math.cos(math.radians(a[0])))


def same_kind(a, b) -> bool:
    """燃料の種類が同じか。片方でも分からなければ、同じとみる。"""
    a, b = str(a or "unknown"), str(b or "unknown")
    return "unknown" in (a, b) or KIND.get(a, a) == KIND.get(b, b)


def plant_key(props: dict, lat: float, lon: float) -> str:
    """発電所の層の地物の番号。OSM の地物は 'w123'、台帳で足した発電所は 'agj:p:木曽発電所'、どちらも無ければ
    座標('@33.9083,130.8602')。"""
    if props.get("agj_id"):
        return str(props["agj_id"])
    kind, num = _TYPE.get(str(props.get("osm_type") or "")), props.get("osm_id")
    return f"{kind}{num}" if kind and num not in (None, "") else f"@{lat:.4f},{lon:.4f}"


def plant_site(props: dict, lat: float, lon: float) -> str:
    """その発電所の敷地の番号。同じ敷地の別の地物・番号の無い写しは、層の ``plant_site`` に書いてある。"""
    return str(props.get(PLANT_KEY) or plant_key(props, lat, lon))


class TerminalPicker:
    """正典の節点の ``plants`` と、組んだ網のバスを突き合わせる。"""

    def __init__(self, nodes: Sequence[dict], bus_of: Dict[int, int],
                 bus_kv: Callable[[int], float],
                 capacity: Optional[Dict[int, float]] = None,
                 island_of: Optional[Callable[[dict], Optional[str]]] = None,
                 connected: Optional[Set[int]] = None):
        """``capacity``: バスに集まる枝の合計容量(MVA)。``connected``: 本系統のバス(None なら区別しない)。"""
        self._nodes, self._bus_of, self._kv = nodes, bus_of, bus_kv
        self._cap, self._connected = capacity or {}, connected
        self._at: Dict[str, List[int]] = defaultdict(list)
        self._island: Dict[str, Set[str]] = defaultdict(set)
        for i, n in enumerate(nodes):
            for site in n.get("plants") or ():
                self._at[site].append(i)
                isl = island_of(n) if island_of else None
                if isl and n.get("main", 1):
                    self._island[site].add(isl)

    def islands(self, site: str) -> Set[str]:
        """本系統につながった出口のある島。"""
        return self._island.get(site, set())

    def pick(self, site: str, mw: Optional[float] = None) -> Optional[Tuple[int, dict]]:
        """その敷地の出口。(バス, 節点) か、本系統につながった出口がこの網に無ければ None。

        まず、線の容量で ``mw`` を運べる出口に絞る(どれも運べなければ全部を見る。呼ぶ側が TERMINAL_OVER で確かめる)。

        - SMALL_PLANT_MW を超える発電所(と ``mw`` なし): いちばん電圧の高い出口。低いほうの線は、所内の電源を
          受ける線のことが多い(浜岡の 77 kV、志賀の 66 kV など)
        - それ以下: いちばん電圧の低い出口。隣の大きな変電所の線の端も印に入るので、30 MW の清掃工場が 500 kV に
          着くのを防ぐ

        同じ電圧なら変電所、枝の合計容量の大きいほう、の順。
        """
        found = []
        for i in self._at.get(site, ()):
            bus = self._bus_of.get(i)
            if bus is not None and (self._connected is None or bus in self._connected):
                found.append((bus, self._nodes[i]))
        if not found:
            return None
        cap = self._cap.get
        small = mw is not None and mw <= SMALL_PLANT_MW
        if mw is not None:
            able = [t for t in found if cap(t[0], 0.0) * (1.0 if small else TERMINAL_OVER) >= mw]
            if small and not able:
                return min(found, key=lambda t: (-cap(t[0], 0.0), t[1]["lat"], t[1]["lon"]))
            found = able or found
        sign = 1.0 if small else -1.0
        return min(found, key=lambda t: (sign * self._kv(t[0]), 0 if t[1].get("sub") else 1,
                                         -cap(t[0], 0.0), t[1]["lat"], t[1]["lon"]))

    def at_voltage(self, site: str, kv: float) -> Optional[Tuple[int, dict]]:
        """その敷地の出口のうち、電圧が ``kv`` のもの。(バス, 節点) か、無ければ None。

        公表の接続で電圧が分かっている発電所(介入#55)に使う。出力と線の容量は比べない: 電圧は公表の値で、
        線の容量は電圧ごとの代表値なので、公表のほうを信じる。変電所、枝の合計容量の大きいほう、の順。
        """
        found = [(self._bus_of[i], self._nodes[i]) for i in self._at.get(site, ()) if i in self._bus_of]
        found = [t for t in found if abs(self._kv(t[0]) - kv) < 0.5
                 and (self._connected is None or t[0] in self._connected)]
        return min(found, key=lambda t: (0 if t[1].get("sub") else 1, -self._cap.get(t[0], 0.0),
                                         t[1]["lat"], t[1]["lon"])) if found else None

    def marked(self, site: str) -> bool:
        """この網に、その敷地の出口の印があるか(本系統につながっていないものも数える)。"""
        return any(i in self._bus_of for i in self._at.get(site, ()))


def home_island(copies: Sequence[dict], lat: float, lon: float,
                terminal_islands: Iterable[str] = ()) -> Optional[str]:
    """発電所がつながる同期島(介入#84)。決められなければ None。``copies`` は同じ発電所の地物の属性の並び。

    1. 出口(本系統につながった点)が 1 つの島だけにある → その島
    2. 自分の周波数タグか、一般送配電の会社名(freq_membership.own_evidence)
    3. 建っている場所の周波数。飛び地のある市町村の中は、供給区域の島
    """
    from src.powerflow import freq_membership as fm

    found = set(terminal_islands)
    if len(found) == 1:
        return next(iter(found))
    place = fm._island_of_place(lat, lon)
    ev = {hz for props in copies for hz in (fm.own_evidence(props, (lat, lon)) or ())
          if hz in _ISLANDS_OF_HZ}
    hz = next(iter(ev)) if len(ev) == 1 else fm.freq_of_place(lat, lon)
    if hz is None:
        out = place
    else:
        out = place if place in _ISLANDS_OF_HZ[hz] else _ISLANDS_OF_HZ[hz][0]
    if found and out not in found:
        return sorted(found)[0]          # 両方の島に出口があるのに、根拠はどちらとも合わない(起きない想定)
    return out


def split_idle(rows: Sequence[tuple]) -> Tuple[list, list]:
    """発電所の層 [(…, 地物)] を、動いているものと、動いていないもの [(理由, …, 地物)] に分ける(介入#80)。

    本体が休止・廃止の敷地は、同じ敷地の 2 つ目の地物(属性 ``plant_site``)も動いていないとみる(理由 idle_site)。
    本体だけを外すと、長期停止中の大崎(259 MW)が、同じ構内の別の地物で動いていることになっていた。
    OSM から消えた地物(osm_removed)は、別の番号で描き直されていることが多いので、敷地が休止した根拠にはしない。
    """
    from src.powerflow.service_state import idle_plant

    running, idle, stopped = [], [], set()
    for row in rows:
        props, g = row[-1].get("properties") or {}, row[-1].get("geometry") or {}
        why = idle_plant(props)
        if why is None:
            running.append(row)
            continue
        idle.append((why, *row))
        if why != "osm_removed" and g.get("type") == "Point":
            stopped.add(plant_key(props, g["coordinates"][1], g["coordinates"][0]))
    second = [r for r in running if (r[-1].get("properties") or {}).get(PLANT_KEY) in stopped]
    if second:
        ids = {id(r) for r in second}
        running = [r for r in running if id(r) not in ids]
    return running, idle + [("idle_site", *r) for r in second]


def once_per_plant(feats: Sequence[Tuple[str, dict]], island: str,
                   terminal_islands: Callable[[str], Iterable[str]] = lambda site: (),
                   has_source: Callable[[str, float, float], bool] = lambda region, lon, lat: False,
                   owner_of: Optional[Callable[[float, float], str]] = None):
    """全地域の発電所の層 [(地域, 地物)] から、``island`` につながる発電所を 1 か所 1 回だけ選ぶ(介入#84)。

    同じ発電所: OSM の番号が同じ写しと、層の ``plant_site`` が同じ地物。残すのは、容量の分かる地物のうち、敷地の本体
    (``plant_site`` の無いもの。2 つ目の地物の容量は、発電所の一部のことがある)→ 出典つきの容量がある写し →
    領土の地域のファイルの写し、の順。Returns: (選んだ [(地域, 地物)], 帳簿)
    """
    if owner_of is None:
        from src.powerflow.region_attribution import area_of_coord as owner_of
    groups: Dict[str, List[Tuple[int, str, dict]]] = {}
    for k, (region, feat) in enumerate(feats):
        g = feat.get("geometry") or {}
        if g.get("type") != "Point":
            continue
        lon, lat = g["coordinates"][0], g["coordinates"][1]
        groups.setdefault(plant_site(feat.get("properties") or {}, lat, lon), []).append((k, region, feat))

    def rank(item):
        k, region, feat = item
        lon, lat = feat["geometry"]["coordinates"][:2]
        props = feat.get("properties") or {}
        try:
            known = float(props.get("capacity_mw")) > 0
        except (TypeError, ValueError):
            known = False
        sourced = has_source(region, lon, lat)
        return (not (known or sourced), bool(props.get(PLANT_KEY)), not sourced, not known, owner_of(lat, lon) != region, k)

    keep, n_copies, came, left = [], 0, 0, 0
    here = {r for r, i in _sync_islands().items() if i == island}
    for site, items in groups.items():
        k, region, feat = min(items, key=rank)
        lon, lat = feat["geometry"]["coordinates"][:2]
        home = home_island([f.get("properties") or {} for _, _, f in items], lat, lon, terminal_islands(site))
        files = {r for _, r, _ in items}
        if home is not None and home != island:
            left += bool(files & here)           # この島のファイルにあるが、つながる先は別の島
            continue
        if home is None and region not in here:
            continue
        came += not (files & here)               # 隣の島のファイルにしか無いが、つながる先はこの島
        n_copies += len(items) - 1
        keep.append((k, region, feat))
    keep.sort(key=lambda t: t[0])
    return [(r, f) for _, r, f in keep], {"plants": len(keep), "copies_dropped": n_copies,
                                          "to_other_island": left, "from_other_island": came}


def _sync_islands() -> Dict[str, str]:
    from src.powerflow.freq_membership import SYNC_ISLAND
    return SYNC_ISLAND
