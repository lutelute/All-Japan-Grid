"""正典(``docs/data/built/all.json``)の点と枝を、変電所ごとにまとめる。

正典の点は、1 つの変電所を電圧の級ごとに分けて持つ(同じ場所に 275 kV の点と 66 kV の点)。同じ変電所の点は
``uid`` が同じ。枝は両端の座標 ``a``・``b`` と級 ``kv`` で点に着く。ここから、変電所の級ごとに、着いている線
(線名・回線数・1 相の導体数・地中の長さ)と、その先の変電所を出す。

使うところ:
    - ``scripts/build_substation_properties.py``(点の ``sub_props`` と ``docs/data/substation_properties.json``)
    - ``scripts/export_subsld_pages.py``(変電所の中の図 ``docs/subsld.html``)
    - ``scripts/export_map_tiers_from_built.py``(地図のカード)

2026-12-24 まで、変電所の属性は OSM のタグだけを構内の線の端まで数えていて、正典の回線数と同じだったのは 4 か所に 1 つ
だった。数えるもとを正典に替えたので、正典の回線数と必ず一致する。

線の切れ端は数えない。OSM の線は変電所の構内を通り抜けて描かれることが多く、変電所で 2 つに分けると、片方が門型鉄構の
あたりで終わる短い枝になる(新京葉変電所の 500 kV で、4 線 8 回線が 5 線 12 回線に見えていた)。先が行き止まりで
``STUB_KM`` より短く、同じ線(OSM の番号か線名が同じ)の別の枝が同じ級に着いている端は ``Site.stubs`` に分けて持つ。
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

_KV_SUFFIX = re.compile(r"\s*\d+(?:\.\d+)?\s*kV$", re.I)
_NAME_SEP = re.compile(r"[;；/／、・,]")

# 変電所を通り抜けて描かれた線の、切れ端とみなす長さの上限。1 km までの行き止まりで、同じ線の別の枝が着いているもの
# 217 端のうち 160 端は 0.3 km に満たない(変電所の敷地の差し渡しと同じくらい)。
STUB_KM = 1.0


def base_name(name: Optional[str]) -> str:
    """点の名前から、末尾の電圧(" 275kV")を外した変電所の名前。"""
    return _KV_SUFFIX.sub("", str(name or "")).strip()


@dataclass
class LineEnd:
    """変電所の 1 つの級に着いている、正典の枝 1 本。"""

    edge: dict
    far: Set[str] = field(default_factory=set)      # その先(分岐点の向こうも含む)にある変電所の uid

    @property
    def name(self) -> str:
        return self.edge.get("name") or ""

    @property
    def circuits(self) -> int:
        return int(self.edge.get("par") or 1)

    @property
    def conductors(self) -> Optional[int]:
        """1 相の導体数。根拠(OSM のタグ・公表の容量・公表のインピーダンス)のある線だけ。"""
        return self.edge.get("wires")

    @property
    def cable(self) -> bool:
        return bool(self.edge.get("cable_km"))


@dataclass
class Site:
    uid: str
    name: str
    region: str
    lat: float
    lon: float
    kind: Optional[str] = None
    levels: Dict[float, List[LineEnd]] = field(default_factory=dict)
    stubs: Dict[float, List[LineEnd]] = field(default_factory=dict)     # 数えない切れ端

    @property
    def top_kv(self) -> float:
        return max(self.levels, default=0.0)


def _is_internal(edge: dict) -> bool:
    """敷地の中のつなぎ(両端が同じ点)と、合成の連系線。線路として数えない。"""
    return edge["a"] == edge["b"] or bool(edge.get("tie") or edge.get("dc_tie"))


def _length_km(edge: dict) -> float:
    path = edge.get("path") or [edge["a"], edge["b"]]
    return sum(math.hypot((p[0] - q[0]) * 110.95, (p[1] - q[1]) * 111.32 * math.cos(math.radians((p[0] + q[0]) / 2)))
               for p, q in zip(path, path[1:]))


def _line_keys(edge: dict) -> Set[str]:
    """同じ線かどうかを見る鍵(OSM の番号と線名)。"""
    return set(edge.get("ways") or ()) | {x.strip() for x in _NAME_SEP.split(edge.get("name") or "") if x.strip()}


def _drop_stubs(site: Site, degree: Counter) -> None:
    for kv, ends in site.levels.items():
        if len(ends) < 2:
            continue
        keep, stubs = [], []
        for x in ends:
            e = x.edge
            tip = e["b"] if (e["a"][0], e["a"][1]) == (site.lat, site.lon) else e["a"]
            tail = (not x.far and degree[tuple(tip), kv] == 1 and _length_km(e) < STUB_KM
                    and any(y is not x and y not in stubs and _line_keys(y.edge) & _line_keys(e) for y in ends))
            (stubs if tail else keep).append(x)
        if stubs:
            site.levels[kv], site.stubs[kv] = keep, stubs


def sites_of(built: dict) -> Dict[str, Site]:
    """正典の変電所 {uid: Site}。級は点のあるものだけ(線の着かない級も空のまま入れる)。"""
    sites: Dict[str, Site] = {}
    at: Dict[Tuple[float, float], Dict[float, List[str]]] = defaultdict(lambda: defaultdict(list))
    for n in built["nodes"]:
        if not n.get("sub"):
            continue
        uid = str(n.get("uid") or n["id"])
        s = sites.get(uid)
        if s is None:
            s = sites[uid] = Site(uid, base_name(n.get("name")), n.get("region") or "", n["lat"], n["lon"], n.get("kind"))
        s.levels.setdefault(float(n["kv"] or 0), [])
        s.kind = s.kind or n.get("kind")
        at[n["lat"], n["lon"]][float(n["kv"] or 0)].append(uid)

    edges = [e for e in built["edges"] if not _is_internal(e)]
    reach = _reach(edges, at)
    for e in edges:
        kv = float(e["kv"] or 0)
        for here, there in ((tuple(e["a"]), tuple(e["b"])), (tuple(e["b"]), tuple(e["a"]))):
            for uid in at.get(here, {}).get(kv, ())[:1]:      # 同じ点に 2 つの変電所があれば、先に書かれたほう
                sites[uid].levels[kv].append(LineEnd(e, reach(there, kv) - {uid}))
    degree = Counter((tuple(p), float(e["kv"] or 0)) for e in edges for p in (e["a"], e["b"]))
    for s in sites.values():
        _drop_stubs(s, degree)
    return sites


def _reach(edges: Iterable[dict], at) -> callable:
    """(座標, 級) → その点の変電所、または分岐点の向こうにある変電所の uid の集合。"""
    parent: Dict[tuple, tuple] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    touch = defaultdict(set)
    pending = []
    for e in edges:
        kv = float(e["kv"] or 0)
        ends = [(tuple(p), kv) for p in (e["a"], e["b"])]
        subs = [at.get(p, {}).get(kv) for p, _ in ends]
        if not subs[0] and not subs[1]:
            parent[find(ends[0])] = find(ends[1])
        else:
            pending.append((ends, subs))
    for ends, subs in pending:
        for i in (0, 1):
            if subs[i] and not subs[1 - i]:
                touch[ends[1 - i]].update(subs[i])
    groups = defaultdict(set)
    for node, uids in touch.items():
        groups[find(node)] |= uids

    def reach(point, kv) -> Set[str]:
        here = at.get(point, {}).get(kv)
        return set(here) if here else set(groups.get(find((point, kv)), ()))

    return reach


def level_props(ends: List[LineEnd]) -> dict:
    """1 つの級の数。``lines`` 線の本数・``circuits`` 回線数・``conductors`` 1 相の導体数(根拠のある線だけ)
    ``{本数: 線の数}``・``cable`` 地中の区間のある線の数。"""
    by_n: Dict[int, int] = defaultdict(int)
    for x in ends:
        if x.conductors:
            by_n[int(x.conductors)] += 1
    return {"lines": len(ends), "circuits": sum(x.circuits for x in ends),
            "conductors": {str(k): by_n[k] for k in sorted(by_n)},
            "cable": sum(x.cable for x in ends)}


def banks_of(site: Site, banks: dict) -> List[Tuple[int, int, int]]:
    """公表の変圧器の台数 ``[(上位, 下位, 台数)]``(高い順)。``banks`` は
    :func:`src.model.site_transformers.load_banks`。上位の級がその変電所に無い組は、同名の別の変電所の
    値かもしれないので出さない。下位は配電用(6 kV など)なら級が無くてもよい。"""
    from src.model.site_transformers import resolve_banks

    row = banks.get(site.uid)
    if not row:
        return []
    rows = row[1]
    units = resolve_banks(rows, [kv for kv in site.levels if kv > 0] + [lv for _, lv, _ in rows])
    have = {int(kv + 1e-9) for kv in site.levels} | {lv for _, lv in units}
    return sorted(((h, l, n) for (h, l), n in units.items() if h in have), reverse=True)


def label_levels(site: Site) -> str:
    """地図のカードに出す短い文字列。``級:線の数/回線数/導体数/地中の線の数`` を ``;`` でつなぐ(線の着く級だけ)。
    導体数は 1 相あたりで、違う値は ``-`` でつなぐ(例 ``275:4/8/2-4/0;66:6/11//2``)。"""
    out = []
    for kv in sorted(site.levels, reverse=True):
        p = level_props(site.levels[kv])
        if p["lines"]:
            out.append(f"{kv:g}:{p['lines']}/{p['circuits']}/{'-'.join(p['conductors'])}/{p['cable'] or ''}")
    return ";".join(out)


def label_banks(rows: List[Tuple[int, int, int]]) -> str:
    """地図のカードに出す変圧器の台数。``275/66x3;66/6x2``。"""
    return ";".join(f"{h}/{l}x{n}" for h, l, n in rows)
