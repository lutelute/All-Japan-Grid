"""潮流の網(pandapower)から、CIM の入れ物の構造と、変わらない番号の鍵を決める。

:mod:`src.cim.level2` が書き出す前に 1 回だけ使う。決めるのは次の 4 つ。

1. **母線の鍵**。元の設備の番号(列 ``uid``)と電圧と供給区域。分岐点は座標から付いた番号(``canon_id``)。
   行番号・通し番号は使わない。
2. **変電所**(Substation)。同じ設備の番号を持つ母線と、変圧器で結ばれた母線を 1 つにまとめる。鉄塔の分岐点は変電所に
   しない。
3. **線路**(Line)。同じ名前・同じ電圧で、つながっている区間を 1 つにまとめる。名前の無い線は区間ごと。
   ``A線;B線`` のように線名が 2 つ以上ある区間は、回線を線名に割り当てる(:func:`circuit_names`)。
4. **回線と台**。``parallel`` が n の行を n 個に分けるときの通し番号。

鍵の重なりの決まり: 同じ鍵の行が 2 つ以上あるときは、行の中身(両端の鍵・長さ・インピーダンス・容量・名前)の順に
並べて番号を続ける。どの決まりも行の順番を見ないので、行を並べ替えても結果は同じになる。
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Hashable, Iterable, List, Optional, Set, Tuple

LonLat = Tuple[float, float]

# 名前とみなさない線の名前。会社名と電圧だけのもの・組み立てが付けた通し番号・種類だけのもの
UNNAMED_LINE = re.compile(
    r"""^(?: | - | nan | none | namebind | leadin | manual_connection | line[_\s]*\d*
      | 送電線 | 電源線 | 需要家線 | 引込線? | 他社(?:地中)?支線
      | .*送電線_\d+ | [a-z]+_line_\d+ | .*\s\d+(?:\.\d+)?\s*kV線 | .*\sintra-substation\s.*
    )$""", re.X | re.I)
# 上のうち、線の名前として見せても意味の無いもの(組み立ての内部の印)
_INTERNAL_NAME = re.compile(
    r"^(?:-|nan|none|namebind|leadin|manual_connection|line[_\s]*\d*|[a-z]+_line_\d+|.*\sintra-substation\s.*)$", re.I)
# 組み立てが行番号・通し番号から付けた名前(作り直すと変わる)
AUTO_NAME = re.compile(r"^(?:(?:[a-z]+_)?(?:load|load_obs|slack|gen|sgen|ext|ext_grid|shunt|bus|line)_?\d+|nan|none)?$",
                       re.I)
# 線名の区切り(同じ鉄塔に 2 つ以上の線路が載る区間)と、末尾に添えたローマ字の読み
_NAME_SEPARATOR = re.compile(r"\s*[;；]\s*|\s+/\s+")
_ROMAJI = re.compile(r"\s*[(（][\x20-\x27\x2a-\x7e]+[)）]$")
_JUNCTION_NAME = re.compile(r"^\S+ junction (\S+)$")
_KV_SUFFIX = re.compile(r"\s*\d+(?:\.\d+)?\s*kV$", re.I)


def text(value: object) -> str:
    """列の値を文字列にする(None・NaN は空)。"""
    if value is None or value != value:     # NaN は自分自身と等しくない
        return ""
    return str(value).strip()


def number(value: object, default: float = 0.0) -> float:
    """列の値を有限の数にする(None・NaN・無限大は既定値)。"""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def column(df, name: str, default: object = None) -> list:
    """表の列を Python のリストで返す。列が無ければ既定値を行の数だけ並べる。"""
    return df[name].tolist() if name in df.columns else [default] * len(df)


def table(net, name: str):
    """網の表。無いか空なら None。"""
    df = net[name] if name in net else None
    return df if df is not None and len(df) else None


def in_service(value: object) -> bool:
    """in_service の値(欠けていれば True)。"""
    return True if value is None or value != value else bool(value)


def parallel(value: object) -> int:
    """回線数・台数(欠けていれば 1、最小 1)。"""
    return max(int(number(value, 1.0) or 1), 1)


def point(value: object) -> Optional[LonLat]:
    """net.bus.geo(GeoJSON の文字列)から (経度, 緯度)。"""
    if not isinstance(value, str) or not value:
        return None
    try:
        c = json.loads(value)["coordinates"]
        return float(c[0]), float(c[1])
    except (ValueError, KeyError, TypeError, IndexError):
        return None


def route(value: object) -> Optional[List[LonLat]]:
    """net.line.geo(GeoJSON の LineString の文字列)から (経度, 緯度) の並び。"""
    if not isinstance(value, str) or not value:
        return None
    try:
        c = json.loads(value)["coordinates"]
        pts = [(float(p[0]), float(p[1])) for p in c]
    except (ValueError, KeyError, TypeError, IndexError):
        return None
    return pts if len(pts) >= 2 else None


def circuit_names(name: str, circuits: int) -> List[str]:
    """区間の名前を、線路の名前の並びにする。

    ``A線;B線`` のように線名が 2 つ以上ある区間は、同じ鉄塔に別の線路が載っている。線名の数で回線数が割り切れる
    ときだけ、書かれた順に同じ数ずつ割り当てる(2 回線に 2 つなら 1 回線ずつ)。割り切れないときは、どの回線が
    どの線路か決められないので、書かれたままの名前を 1 つの線路とみなす。
    """
    parts = list(dict.fromkeys(q for q in (_ROMAJI.sub("", p).strip() for p in _NAME_SEPARATOR.split(name)) if q))
    if len(parts) == 1 or (parts and circuits % len(parts) == 0):
        return parts
    return [name]


class Groups:
    """つながりのまとめ(union-find)。"""

    def __init__(self) -> None:
        self._parent: Dict[Hashable, Hashable] = {}

    def find(self, x: Hashable) -> Hashable:
        """``x`` の代表。初めて見る物は自分だけのまとまりになる。"""
        parent = self._parent
        root = parent.setdefault(x, x)
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    def join(self, a: Hashable, b: Hashable) -> None:
        """``a`` と ``b`` のまとまりを 1 つにする。"""
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self._parent[ra] = rb


def ranked(keys: Dict[int, str], order: Dict[int, tuple]) -> Dict[int, int]:
    """同じ鍵の行に、``order`` の小さい順で 1 からの順位を付ける。"""
    same: Dict[str, List[int]] = defaultdict(list)
    for i, k in keys.items():
        same[k].append(i)
    out = {}
    for rows in same.values():
        if len(rows) > 1:
            rows.sort(key=lambda i: order[i])
        for rank, i in enumerate(rows, 1):
            out[i] = rank
    return out


def with_rank(key: str, rank: int) -> str:
    """2 番目からの鍵に ``#2``・``#3`` を付ける。"""
    return key if rank == 1 else f"{key}#{rank}"


@dataclass
class Site:
    """変電所(CIM の Substation)。発電所の構内・開閉所・変換所も同じに扱う。"""

    key: str
    name: str
    zone: str
    buses: List[int]
    position: Optional[LonLat] = None
    uids: List[str] = field(default_factory=list)
    kinds: List[str] = field(default_factory=list)


@dataclass
class LineGroup:
    """線路(CIM の Line)。同じ名前・同じ電圧でつながっている区間のまとまり。"""

    key: str
    name: str
    kv: float
    zone: str
    rows: List[int]     # 区間(net.line の行)


@dataclass
class Units:
    """1 行を分けた機器(回線・台)の鍵と通し番号。"""

    key: str            # 同じ鍵の行をまとめた鍵(機器の番号は key と no から作る)
    first: int          # この行の 1 つ目の通し番号
    count: int          # この行の数
    total: int          # 同じ鍵の行を合わせた数


class NetStructure:
    """網の構造と鍵。作ったあとは読むだけ。"""

    def __init__(self, net, region: str, skip_lines: Iterable[int] = ()) -> None:
        """``net`` を読む(変えない)。

        Args:
            net: pandapower の網。
            region: 書き出す単位の名前(``east`` など)。元の番号が無い網では、鍵の一部になる。
            skip_lines: ACLineSegment にしない行(直流連系・連系線の印)。
        """
        self.net = net
        self.region = region
        self._skip = frozenset(skip_lines)
        self._read_buses()
        self._read_lines()
        self.bus_key: Dict[int, str] = self._bus_keys()
        self.junctions: Set[int] = self._find_junctions()
        self.sites: List[Site] = []
        self.site_of: Dict[int, int] = {}
        self._make_sites()
        self.line_groups: List[LineGroup] = []
        self.groups_of_line: Dict[int, List[int]] = {}      # 区間 -> 線名ごとの線路(circuit_names と同じ並び)
        self.group_of_junction: Dict[int, int] = {}
        self._make_line_groups()
        self.circuits: Dict[int, Units] = self._split_lines()
        self.banks: Dict[int, Units] = self._split_trafos()

    # -- 読み取り -----------------------------------------------------------
    def _read_buses(self) -> None:
        b = self.net.bus
        idx = self.buses = [int(i) for i in b.index]
        self.bus_name = dict(zip(idx, map(text, column(b, "name"))))
        self.bus_kv = dict(zip(idx, (number(v, 1.0) for v in column(b, "vn_kv"))))
        self.bus_type = dict(zip(idx, (text(v) or "b" for v in column(b, "type", "b"))))
        self.bus_zone = dict(zip(idx, (text(v) or self.region for v in column(b, "zone"))))
        self.bus_kind = dict(zip(idx, map(text, column(b, "kind"))))
        self.bus_uid = dict(zip(idx, map(text, column(b, "uid"))))
        self.bus_canon = dict(zip(idx, map(text, column(b, "canon_id"))))
        self.bus_position = dict(zip(idx, map(point, column(b, "geo"))))
        self.bus_on = dict(zip(idx, map(in_service, column(b, "in_service", True))))

    def _read_lines(self) -> None:
        ln = self.net.line
        self.lines: List[int] = []
        self.line_ends: Dict[int, Tuple[int, int]] = {}
        self.line_name: Dict[int, str] = {}
        self.line_canon: Dict[int, str] = {}
        self.line_parallel: Dict[int, int] = {}
        self.line_names: Dict[int, List[str]] = {}
        self._line_values: Dict[int, tuple] = {}
        cols = [column(ln, c) for c in ("length_km", "r_ohm_per_km", "x_ohm_per_km", "c_nf_per_km", "max_i_ka")]
        for i, f, t, nm, canon, par, *vals in zip(
                ln.index, column(ln, "from_bus"), column(ln, "to_bus"), column(ln, "name"), column(ln, "canon_id"),
                column(ln, "parallel", 1), *cols):
            i = int(i)
            if i in self._skip:
                continue
            self.lines.append(i)
            self.line_ends[i] = (int(f), int(t))
            self.line_name[i] = text(nm)
            self.line_canon[i] = text(canon)
            self.line_parallel[i] = parallel(par)
            self.line_names[i] = circuit_names(self.line_name[i], self.line_parallel[i])
            self._line_values[i] = tuple(number(v) for v in vals)
        self._lines_at: Dict[int, List[int]] = defaultdict(list)
        for i, (f, t) in self.line_ends.items():
            self._lines_at[f].append(i)
            self._lines_at[t].append(i)

    # -- 1. 母線の鍵 ---------------------------------------------------------
    def _bus_keys(self) -> Dict[int, str]:
        keys = {}
        for i in self.buses:
            kv = f"{self.bus_kv[i]:g}"
            if self.bus_uid[i]:
                keys[i] = f"{self.bus_uid[i]}|{self._uid_region(i)}|{kv}"
            elif self.bus_canon[i]:
                keys[i] = self.bus_canon[i]
            else:
                pos = self.bus_position[i]
                at = f"{pos[0]:.5f},{pos[1]:.5f}" if pos else ""
                keys[i] = f"{self.region}|{self.bus_name[i]}|{kv}|{at}"
        seen: Dict[str, int] = defaultdict(int)
        for k in keys.values():
            seen[k] += 1
        if len(seen) == len(keys):
            return keys
        # 同じ鍵の母線は、つながる線の番号・名前の順。それも同じなら見分ける材料が無いので索引の順
        order = {i: (sorted((self.line_canon[j], self.line_name[j]) for j in self._lines_at.get(i, ())), i)
                 for i in self.buses if seen[keys[i]] > 1}
        rank = ranked({i: keys[i] for i in order}, order)
        return {i: with_rank(k, rank.get(i, 1)) for i, k in keys.items()}

    def _uid_region(self, i: int) -> str:
        """設備の番号に添える供給区域。canon_id の先頭(``tokyo_sub_12`` の tokyo)、無ければ zone。"""
        head = self.bus_canon[i].split("_", 1)[0]
        return head or self.bus_zone[i]

    # -- 2. 変電所 -----------------------------------------------------------
    def _find_junctions(self) -> Set[int]:
        """変電所でない分岐点。

        種類が ``n`` で、設備の番号が無く、変圧器も 1 か所に付く機器(負荷・発電機・調相・外部系統)も無い母線。
        機器が付いた分岐点は、変電所に数える(機器は VoltageLevel に入れる)。線が 1 本も無い母線も、線路に
        入れようがないので変電所にする。

        線でつながったまとまりには、変電所が必ず 1 つ以上あるようにする(分岐点だけのまとまりは、鍵のいちばん小さい
        点を変電所にする)。線路の中の点を近くの変電所に割り当てて読むソフトがあり、1 つも無いと読めないため。
        """
        equipped: Set[int] = set()
        for name in ("load", "gen", "sgen", "shunt", "ext_grid"):
            df = table(self.net, name)
            if df is not None:
                equipped.update(int(b) for b in df["bus"])
        tr = table(self.net, "trafo")
        if tr is not None:
            equipped.update(int(b) for b in tr["hv_bus"])
            equipped.update(int(b) for b in tr["lv_bus"])
        found = {i for i in self.buses
                 if self.bus_type[i] == "n" and not self.bus_uid[i] and i not in equipped and self._lines_at.get(i)}
        pieces = Groups()
        for f, t in self.line_ends.values():
            pieces.join(f, t)
        served = {pieces.find(i) for i in self.buses if i not in found}
        lonely: Dict[Hashable, int] = {}
        for i in sorted(found, key=self.bus_key.__getitem__):
            if pieces.find(i) not in served:
                lonely.setdefault(pieces.find(i), i)
        return found - set(lonely.values())

    def _site_id(self, i: int) -> str:
        """同じ敷地かどうかを決める番号。"""
        if self.bus_uid[i]:
            return self.bus_uid[i]
        if self.bus_canon[i]:
            return self.bus_canon[i].split("@", 1)[0]
        return self.bus_key[i]

    def _make_sites(self) -> None:
        groups = Groups()
        stations = [i for i in self.buses if i not in self.junctions]
        for i in stations:
            groups.join(("bus", i), ("site", self._site_id(i)))
        tr = table(self.net, "trafo")
        if tr is not None:
            for hv, lv in zip(tr["hv_bus"], tr["lv_bus"]):
                groups.join(("bus", int(hv)), ("bus", int(lv)))
        members: Dict[Hashable, List[int]] = defaultdict(list)
        for i in stations:
            members[groups.find(("bus", i))].append(i)
        plant = self._largest_plant()
        for buses in members.values():
            buses.sort(key=lambda i: (-self.bus_kv[i], self.bus_key[i]))
            key = min(f"{self.bus_uid[i]}|{self._uid_region(i)}" if self.bus_uid[i] else self._site_id(i)
                      for i in buses)
            named = [i for i in buses if self.bus_type[i] != "n" or self.bus_uid[i]] or buses
            # 名前は、いちばん高い電圧の母線から取る。同じ電圧が 2 つあれば短いほう(「…(中部側)」の付かないほう)
            top = min(named, key=lambda i: (-self.bus_kv[i], len(self.bus_name[i]), self.bus_key[i]))
            name = _KV_SUFFIX.sub("", self.bus_name[top])
            if self.bus_type[top] == "n" and not self.bus_uid[top]:
                name = plant.get(top) or self.short_name(top)
            if not any(self.bus_uid[i] or self.bus_type[i] != "n" for i in buses):
                kinds = ["junction"]        # 実際は変電所ではなく、機器の付いた分岐点
            else:
                kinds = sorted({self.bus_kind[i] for i in buses if self.bus_kind[i]})
            self.sites.append(Site(
                key=key, name=name or key, zone=self.bus_zone[top], buses=buses,
                position=next((self.bus_position[i] for i in buses if self.bus_position[i]), None),
                uids=sorted({self.bus_uid[i] for i in buses if self.bus_uid[i]}),
                kinds=kinds))
        self.sites.sort(key=lambda s: s.key)
        for n, site in enumerate(self.sites):
            for i in site.buses:
                self.site_of[i] = n

    def _largest_plant(self) -> Dict[int, str]:
        """母線ごとの、いちばん大きい発電機の名前(分岐点に付いた発電所の構内の名前に使う)。"""
        best: Dict[int, Tuple[float, str]] = {}
        for name in ("gen", "sgen"):
            df = table(self.net, name)
            if df is None:
                continue
            for b, nm, mx, p in zip(df["bus"], column(df, "name"), column(df, "max_p_mw"), df["p_mw"]):
                nm = text(nm)
                if AUTO_NAME.match(nm):
                    continue
                size = (number(mx, number(p)), nm)
                if int(b) not in best or size > best[int(b)]:
                    best[int(b)] = size
        return {b: nm for b, (_mw, nm) in best.items()}

    def short_name(self, i: int) -> str:
        """母線の名前。``<地域> junction 緯度:経度:kV`` は 32 文字を超えるので ``分岐 緯度:経度 66kV`` にする。"""
        name = self.bus_name[i]
        m = _JUNCTION_NAME.match(name)
        if m:
            at = ":".join(m[1].split(":")[:2])
            return f"分岐 {at} {self.bus_kv[i]:g}kV"
        return name or f"{self.bus_kv[i]:g}kV"

    # -- 3. 線路 -------------------------------------------------------------
    def node(self, bus: int) -> Hashable:
        """線がつながる場所。変電所の中の母線は、電圧が違っても同じ場所とみなす。"""
        n = self.site_of.get(bus)
        return ("bus", bus) if n is None else ("site", n)

    def line_key(self, i: int) -> str:
        """区間の鍵。正典の枝の番号。無ければ、名前と両端の母線の鍵。"""
        if self.line_canon[i]:
            return self.line_canon[i]
        name = "" if AUTO_NAME.match(self.line_name[i]) else self.line_name[i]
        return "|".join([self.region, name, *sorted(self.bus_key[b] for b in self.line_ends[i])])

    def _make_line_groups(self) -> None:
        groups = Groups()
        tags: Dict[Tuple[int, int], Hashable] = {}
        for i in self.lines:
            f, t = self.line_ends[i]
            kv = self.bus_kv[f]
            for q, name in enumerate(self.line_names[i]):
                if UNNAMED_LINE.match(name):
                    tags[i, q] = (None, i, q)
                else:
                    tags[i, q] = (name, kv, self.node(f))
                    groups.join(tags[i, q], (name, kv, self.node(t)))
        members: Dict[Hashable, List[Tuple[int, int]]] = defaultdict(list)
        for iq, tag in tags.items():
            members[groups.find(tag)].append(iq)
        order = {i: (self.line_key(i), self._line_order(i)) for i in self.lines}
        # 名前のある線路の鍵は (島, 名前, 電圧)。同じ名前・同じ電圧でも離れていれば別の線路なので、区間の鍵の
        # いちばん小さいものを除いて、その線路のいちばん小さい区間の鍵を添える
        first: Dict[str, tuple] = {}
        heads: Dict[Hashable, Tuple[int, int]] = {}
        for root, parts in members.items():
            parts.sort(key=lambda iq: (order[iq[0]], iq[1]))
            heads[root] = parts[0]
            if root[0] is not None:
                key = f"{self.region}|{root[0]}|{root[1]:g}"
                first[key] = min(first.get(key, order[parts[0][0]]), order[parts[0][0]])
        found = []
        for root, parts in members.items():
            i, q = heads[root]
            kv, name = self.bus_kv[self.line_ends[i][0]], self.line_names[i][q]
            if root[0] is None:
                key = f"section|{self.line_key(i)}|{q + 1}"
                name = name if name and not _INTERNAL_NAME.match(name) else f"{kv:g}kV線"
            else:
                key = f"{self.region}|{name}|{kv:g}"
                if order[i] != first[key]:
                    key = f"{key}|{self.line_key(i)}"
            rows = list(dict.fromkeys(j for j, _q in parts))
            zones: Dict[str, int] = defaultdict(int)
            for j in rows:
                for b in self.line_ends[j]:
                    zones[self.bus_zone[b]] += 1
            found.append((LineGroup(key=key, name=name, kv=kv, zone=min(zones, key=lambda z: (-zones[z], z)),
                                    rows=rows), parts))
        # 番号の無い網で、名前の無い区間が同じ 2 つの母線の間に 2 つあるときは、行の中身の順に #2・#3 を付ける
        rank = ranked({n: g.key for n, (g, _p) in enumerate(found)},
                      {n: self._line_order(g.rows[0]) for n, (g, _p) in enumerate(found)})
        for n, (g, _parts) in enumerate(found):
            g.key = with_rank(g.key, rank[n])
        found.sort(key=lambda x: x[0].key)
        self.line_groups = [g for g, _parts in found]
        self.groups_of_line = {i: [0] * len(self.line_names[i]) for i in self.lines}
        for n, (_g, parts) in enumerate(found):
            for i, q in parts:
                self.groups_of_line[i][q] = n
        # 分岐点は、着いている回線がいちばん多い線路に入れる(同じなら鍵の小さいほう)
        for b in self.junctions:
            count: Dict[int, float] = defaultdict(float)
            for i in self._lines_at[b]:
                for n in self.groups_of_line[i]:
                    count[n] += self.line_parallel[i] / len(self.groups_of_line[i])
            self.group_of_junction[b] = min(count, key=lambda n: (-count[n], n))

    def split_circuits(self, i: int) -> List[Tuple[int, int, str]]:
        """区間 ``i`` の回線を ``[(通し番号, 線路, 線名の中の番号), …]`` で返す。

        線路は :attr:`line_groups` の番号。線名の中の番号は ``1L``・``2L`` で、その線名の回線が 1 つだけなら空。
        """
        unit, names, groups = self.circuits[i], self.line_names[i], self.groups_of_line[i]
        each = unit.count // len(names)
        out = []
        for j in range(unit.count):
            q = j // each
            alone = each == 1 and unit.total == unit.count
            out.append((unit.first + j, groups[q],
                        "" if alone else f"{(unit.first - 1) // len(names) + j % each + 1}L"))
        return out

    # -- 4. 回線と台 ---------------------------------------------------------
    def _line_order(self, i: int) -> tuple:
        """同じ鍵の線を並べる順(行の中身だけで決まる)。"""
        f, t = self.line_ends[i]
        return (self.bus_key[f], self.bus_key[t], *self._line_values[i], self.line_parallel[i], self.line_name[i])

    @staticmethod
    def _units(keys: Dict[int, str], order: Dict[int, tuple], count: Dict[int, int]) -> Dict[int, Units]:
        same: Dict[str, List[int]] = defaultdict(list)
        for i, k in keys.items():
            same[k].append(i)
        out = {}
        for k, rows in same.items():
            if len(rows) > 1:
                rows.sort(key=lambda i: order[i])
            total, first = sum(count[i] for i in rows), 1
            for i in rows:
                out[i] = Units(k, first, count[i], total)
                first += count[i]
        return out

    def _split_lines(self) -> Dict[int, Units]:
        keys = {i: self.line_key(i) for i in self.lines}
        order = {i: self._line_order(i) for i in self.lines}
        return self._units(keys, order, self.line_parallel)

    def _split_trafos(self) -> Dict[int, Units]:
        tr = table(self.net, "trafo")
        if tr is None:
            return {}
        keys, order, count = {}, {}, {}
        cols = [column(tr, c) for c in ("sn_mva", "vk_percent", "vkr_percent", "pfe_kw", "i0_percent")]
        for i, hv, lv, nm, par, *vals in zip(tr.index, tr["hv_bus"], tr["lv_bus"], column(tr, "name"),
                                             column(tr, "parallel", 1), *cols):
            i = int(i)
            keys[i] = f"{self.bus_key[int(hv)]}/{self.bus_key[int(lv)]}"
            count[i] = parallel(par)
            # 大きい台から番号を付ける
            order[i] = (-number(vals[0]), *(number(v) for v in vals[1:]), text(nm))
        return self._units(keys, order, count)

    # -- 電気的なつながり -----------------------------------------------------
    def energized_islands(self) -> List[Tuple[int, List[int]]]:
        """``[(基準の母線, まとまりの母線), …]``。基準(ext_grid)のあるまとまりだけを返す。"""
        groups = Groups()
        on = self.bus_on
        ln = self.net.line
        for i, f, t, ok in zip(ln.index, column(ln, "from_bus"), column(ln, "to_bus"), column(ln, "in_service", True)):
            if int(i) not in self._skip and in_service(ok) and on[int(f)] and on[int(t)]:
                groups.join(int(f), int(t))
        tr = table(self.net, "trafo")
        if tr is not None:
            for hv, lv, ok in zip(tr["hv_bus"], tr["lv_bus"], column(tr, "in_service", True)):
                if in_service(ok) and on[int(hv)] and on[int(lv)]:
                    groups.join(int(hv), int(lv))
        members: Dict[int, List[int]] = defaultdict(list)
        for i in self.buses:
            if on[i]:
                members[groups.find(i)].append(i)
        ext = table(self.net, "ext_grid")
        refs: Dict[int, str] = {}
        if ext is not None:
            for b, ok in zip(ext["bus"], column(ext, "in_service", True)):
                b = int(b)
                if in_service(ok) and on[b]:
                    root = groups.find(b)
                    if root not in refs or self.bus_key[b] < self.bus_key[refs[root]]:
                        refs[root] = b
        out = [(ref, sorted(members[root], key=self.bus_key.__getitem__)) for root, ref in refs.items()]
        return sorted(out, key=lambda x: self.bus_key[x[0]])
