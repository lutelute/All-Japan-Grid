#!/usr/bin/env python3
"""公表の接続が、正典の網で同じ電圧のまま、公表の回線数ぶんつながっているかを確かめる。

一般送配電の各社は、送電線ごとに 線名・電圧・両端 を公表している(空容量・予想潮流・潮流実績の一覧)。その両端の
変電所の組を網で探し、同じ電圧の線だけをたどって着けるかを見る。正典や補足のファイルを直したあとに流すと、
つながっていたものが切れていないかが分かる。

照合の表 ``data/external/complete_net/disclosed_connections.jsonl`` は、公表の表の名前を変電所の位置に結び付けた
もので、手元だけに置く(転載できない資料と、照合用の地図の位置を含むので git に入れない)。1 行が 1 組::

    {"company": "chubu", "kv": 275.0, "lines": ["西部西尾張"], "km": 17.6,
     "a": {"name": "西尾張", "at": [35.13782, 136.69719]}, "b": {...}, "same_yard": false, "circuits": 2}

端に ``uids`` があれば、位置が少し離れていてもその番号の変電所をその端とみる(同じ名前で電圧ごとに敷地の違う変電所)。

- 推定の引込(介入#79)は、つながりの裏付けに数えない
- 電圧の分からない線は通ってよい。道のりは、直線の 2.5 倍 + 12 km まで(遠回りでつながっているものを数えない)
- ``circuits`` は、両端が直接つながる線として公表されている回線数。両端を結ぶ道(何本あってもよい)の回線数の合計が
  これに足りない組も数える。つながってはいても、途中の短い区間だけ 1 回線になっている所が見つかる

使い方: python scripts/check_disclosed_connections.py [--canon docs/data/built/all.json] [--list]
"""
from __future__ import annotations

import argparse
import collections
import heapq
import json
import math
import re
import sys
from pathlib import Path

import networkx as nx

ROOT = Path(__file__).resolve().parent.parent
TABLE = ROOT / "data" / "external" / "complete_net" / "disclosed_connections.jsonl"
CANON = ROOT / "docs" / "data" / "built" / "all.json"
SITE_KM, NAME_KM, LINE_KM = 0.35, 1.0, 0.15     # 公表の位置から: 変電所の点・同じ名前の変電所の点・線の端の点


def km(p, q) -> float:
    return math.hypot((p[0] - q[0]) * 111.195, (p[1] - q[1]) * 111.195 * math.cos(math.radians((p[0] + q[0]) / 2)))


def load_table(path=TABLE) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _key(p):
    return round(p[0], 5), round(p[1], 5)


def _base(name) -> str:
    """'西尾張変電所 275kV' → '西尾張'"""
    s = re.sub(r"\s*(\([A-Za-z][^)]*\)|\d+(\.\d+)?kV)$", "", str(name or ""))
    return re.sub(r"(変電所|変換所|開閉所|発電所|配電塔)(_\d+)?$", "", s)


class Net:
    def __init__(self, canon: dict):
        self.adj = collections.defaultdict(list)
        self.par = collections.Counter()            # (2 点, 級) → 回線数
        self.cells = {"sub": collections.defaultdict(set), "line": collections.defaultdict(set)}
        self.name, self.uid = {}, collections.defaultdict(set)
        for e in canon["edges"]:
            if e.get("tie") or "推定の引込" in (e.get("name") or ""):
                continue
            a, b, kv = _key(e["a"]), _key(e["b"]), round(e.get("kv") or 0, 1)
            path = e.get("path") or [e["a"], e["b"]]
            length = sum(km(p, q) for p, q in zip(path, path[1:]))
            self.adj[a].append((b, kv, length))
            self.adj[b].append((a, kv, length))
            if a != b:
                self.par[frozenset((a, b)), kv] += int(e.get("par") or 1)
        for p in self.adj:
            self.cells["line"][self._cell(p)].add(p)
        for n in canon["nodes"]:
            if n.get("sub"):
                p = _key((n["lat"], n["lon"]))
                self.cells["sub"][self._cell(p)].add(p)
                self.name.setdefault(p, set()).add(_base(n.get("name")))
                self.uid[n.get("uid")].add(p)

    @staticmethod
    def _cell(p):
        return int(p[0] * 50), int(p[1] * 50)       # 約 2 km のます

    def near(self, kind, at, reach):
        i, j = self._cell(at)
        return {p for a in (i - 1, i, i + 1) for b in (j - 1, j, j + 1)
                for p in self.cells[kind].get((a, b), ()) if km(p, at) <= reach}

    def points(self, end) -> set:
        """公表の端の場所にある、網の点。"""
        out = self.near("sub", end["at"], SITE_KM)
        out |= {p for p in self.near("sub", end["at"], NAME_KM) if end["name"] in self.name[p]}
        out |= {p for u in end.get("uids", ()) for p in self.uid.get(u, ())}
        return out or self.near("line", end["at"], LINE_KM)

    def has(self, p, kv) -> bool:
        return any(k == kv for _, k, _ in self.adj.get(p, ()))

    def reach(self, src, dst, kv, limit) -> bool:
        heap, seen = [(0.0, p) for p in src], set()
        while heap:
            d, p = heapq.heappop(heap)
            if p in dst:
                return True
            if p in seen:
                continue
            seen.add(p)
            for q, k, length in self.adj.get(p, ()):
                if q not in seen and k in (kv, 0) and d + length <= limit:
                    heapq.heappush(heap, (d + length, q))
        return False

    def _within(self, src, kv, limit) -> dict:
        """src から limit km までに着ける点 → 道のり。"""
        heap, seen = [(0.0, p) for p in src], {}
        while heap:
            d, p = heapq.heappop(heap)
            if p in seen:
                continue
            seen[p] = d
            for q, k, length in self.adj.get(p, ()):
                if q not in seen and k in (kv, 0) and d + length <= limit:
                    heapq.heappush(heap, (d + length, q))
        return seen

    def circuits(self, row) -> int | None:
        """両端を結ぶ道の回線数の合計(最大流)。端の点が重なるなど、測れない組は None。"""
        a, b, kv = self.points(row["a"]), self.points(row["b"]), row["kv"]
        limit = 2.5 * row["km"] + 12
        if not a or not b or a & b:
            return None
        da, db = self._within(a, kv, limit), self._within(b, kv, limit)
        keep = {p for p, d in da.items() if d + db.get(p, math.inf) <= limit}
        if not keep & b:
            return None
        g = nx.Graph()
        for p in keep:
            for q in {q for q, k, _ in self.adj[p] if q in keep and q != p and k in (kv, 0)}:
                pair = frozenset((p, q))
                g.add_edge(p, q, capacity=self.par[pair, kv] + (self.par[pair, 0.0] if kv else 0))
        g.add_edges_from((("a", p) for p in a & keep), capacity=99)
        g.add_edges_from((("b", p) for p in b & keep), capacity=99)
        return int(nx.maximum_flow_value(g, "a", "b"))

    def joined(self, row) -> bool:
        a, b, kv = self.points(row["a"]), self.points(row["b"]), row["kv"]
        if not a or not b:
            return False
        if not a & b:
            return self.reach(a, b, kv, 2.5 * row["km"] + 12)
        if row.get("same_yard"):                    # 地図では 1 つの敷地
            return any(self.has(p, kv) for p in a | b)
        # 敷地が近くて点が重なる組は、それぞれに近いほうの点だけで見る
        pa, pb = row["a"]["at"], row["b"]["at"]
        side = {p: km(p, pa) - km(p, pb) for p in a | b}
        left = {p for p, s in side.items() if s <= -0.02 and self.has(p, kv)}
        right = {p for p, s in side.items() if s >= 0.02 and self.has(p, kv)}
        both = {p for p, s in side.items() if abs(s) < 0.02}
        if not left or not right:                   # 点が 1 つしか無い = 同じ敷地に描かれている
            return any(self.has(p, kv) for p in a | b)
        return self.reach(left | both, right | both, kv, 2.5 * row["km"] + 3)


def broken(canon: dict, table: list[dict]) -> list[dict]:
    """同じ電圧でつながっていない組。"""
    net = Net(canon)
    return [r for r in table if not net.joined(r)]


def thin(canon: dict, table: list[dict]) -> tuple[int, list[tuple[dict, int]]]:
    """(回線数を比べた組の数, 公表の回線数に足りない組とモデルの回線数)。"""
    net = Net(canon)
    have = [(r, net.circuits(r)) for r in table if r.get("circuits")]
    have = [(r, n) for r, n in have if n is not None]
    return len(have), [(r, n) for r, n in have if n < r["circuits"]]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--canon", default=str(CANON))
    ap.add_argument("--list", action="store_true", help="つながっていない組を並べる")
    args = ap.parse_args()
    if not TABLE.exists():
        print(f"照合の表が無い: {TABLE}(手元だけのファイル。git には入っていない)", file=sys.stderr)
        return 2
    table = load_table()
    canon = json.loads(Path(args.canon).read_text(encoding="utf-8"))
    bad = broken(canon, table)
    n, m = collections.Counter(r["company"] for r in table), collections.Counter(r["company"] for r in bad)
    for c in n:
        print(f"{c:9s} {n[c] - m[c]:6,} / {n[c]:6,}  {1 - m[c] / n[c]:7.1%}")
    print(f"{'全国':7s} {len(table) - len(bad):6,} / {len(table):6,}  {1 - len(bad) / len(table):7.1%}")
    known = sum(1 for r in table if r.get("circuits"))
    compared, short = thin(canon, table)
    print(f"公表の回線数ぶんの道がある組 {compared - len(short):,} / {known:,}(足りない {len(short)}・測れない {known - compared})")
    if args.list:
        def pair(r):
            return f"{r['company']} {r['kv']:g} kV {'・'.join(r['lines'])[:40]}: {r['a']['name']} — {r['b']['name']}"
        for r in bad:
            print(f"  つながっていない {pair(r)} ({r['km']} km)")
        for r, n in short:
            print(f"  回線数が足りない {pair(r)} 公表 {r['circuits']}・モデル {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
