#!/usr/bin/env python3
"""使っている線か確かめられないのに、網の 2 点を並べて結んでいる線を並べる(介入#86)。

OSM には、電圧も名前も書かれていない線がある。正典は、つながる先の線の級を当てて網に入れる(枝の ``kv_src: adjacent``)。
それが網の行き止まりの続きや、ほかに供給の無い変電所への線なら、使っている線とみてよい。いまの網の 2 点を並べて結ぶだけの
線は、使っている手がかりが無い。会社の公表の線の一覧は、使っている 60 kV 以上の線を全部載せていて、一覧の線に沿うものには
公表の電圧を入れてあるからである。つなぐと、ありもしない並列の回線ができる(500 kV の西部幹線の途中 29 km が、2 回線では
なく 4 回線になっていた)。

ここでは、級を当てた枝を、変電所の外でつながる塊にまとめ、次のどれにも当たらない塊を並べる。

- 着く所が 1 つ(枝)
- 級の分かっている線の行き止まりの端から続いている(途中から電圧が書かれていないだけ)
- 同じ級の線がほかに来ていない変電所に入る
- 級の分かっている線だけでは、着く所どうしがつながっていない

並んだ線は、公表の一覧か写真で確かめて、使っている線なら電圧を、分からなければ ``service_state: unverified`` を DB に入れる
(src/powerflow/service_state.py)。全部に入っていれば 0 本になる。

使い方: python scripts/check_unverified_lines.py [--canon docs/data/built/all.json] [--all]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from src.powerflow.line_media import path_km  # noqa: E402

CANON = os.path.join(ROOT, "docs", "data", "built", "all.json")
#: 会社の公表の線の一覧が、使っている線を全部載せている級。これより下は一覧に無い線もある
LISTED_KV = 60.0


class _Sets:
    """つながりの組(union-find)"""

    def __init__(self):
        self.up: dict = {}

    def find(self, x):
        root = x
        while self.up.setdefault(root, root) != root:
            root = self.up[root]
        while self.up[x] != root:
            self.up[x], x = root, self.up[x]
        return root

    def join(self, a, b):
        self.up[self.find(a)] = self.find(b)


def adjacent_blocks(built: dict, min_kv: float = LISTED_KV) -> list:
    """級を隣の線から当てた枝の塊。[{"kind", "kv", "km", "edges", "ways", "at"}]。

    kind は ``parallel``(網の 2 点を並べて結ぶだけ)・``branch``(着く所が 1 つ以下)・``extends``(行き止まりの線の続き)・
    ``feeds``(ほかに供給の無い変電所に入る)・``only``(唯一の道)。
    """
    key = lambda q: (round(q[0], 5), round(q[1], 5))        # noqa: E731
    yards = {key((n["lat"], n["lon"])) for n in built["nodes"] if n["sub"]}

    def node(q, kv):
        """変電所は級をまたいで 1 つ、変電所の外は級ごとに 1 つ"""
        return key(q) if key(q) in yards else (*key(q), kv)

    known, blocks = _Sets(), _Sets()
    arms: collections.Counter = collections.Counter()       # 変電所の外の点に来ている、級の分かっている線の数
    fed = set()                                             # (変電所, 級): 級の分かっている線が着いている
    guess, joints = [], []                                  # 級を当てた線と、線の端を寄せた短いつなぎ(もとの線が無い枝)
    for i, e in enumerate(built["edges"]):
        a, b = node(e["a"], e["kv"]), node(e["b"], e["kv"])
        if a == b or not e["kv"] or e.get("dc_tie"):
            continue
        if e.get("kv_src") == "adjacent":
            guess.append((i, a, b))
            continue
        known.join(a, b)
        if not e.get("ways") and not e.get("tie"):
            joints.append((i, a, b))
            continue
        for q in (a, b):
            if len(q) == 2:
                fed.add((q, e["kv"]))
            else:
                arms[q] += 1
    # 級を当てた線の先だけを寄せたつなぎは、その線の一部とみる
    tips = {q for _, a, b in guess for q in (a, b) if len(q) == 3 and not arms[q]}
    guess = [x for x in guess + [x for x in joints if tips & {x[1], x[2]}] if built["edges"][x[0]]["kv"] >= min_kv]
    for i, a, b in guess:
        for q in (a, b):
            if len(q) == 3:
                blocks.join(("edge", i), q)
    groups = collections.defaultdict(list)
    for i, a, b in guess:
        groups[blocks.find(("edge", i))].append((i, a, b))
    out = []
    for members in groups.values():
        kv = built["edges"][members[0][0]]["kv"]
        at = {q for _, a, b in members for q in (a, b) if len(q) == 2 or arms[q]}
        kind = ("feeds" if any(len(q) == 2 and (q, kv) not in fed for q in at) else
                "branch" if len(at) < 2 else
                "extends" if any(len(q) == 3 and arms[q] == 1 for q in at) else
                "only" if len({known.find(q) for q in at}) > 1 else "parallel")
        edges = [built["edges"][i] for i, _, _ in members]
        out.append({"kind": kind, "kv": kv, "edges": sorted(e["id"] for e in edges),
                    "km": round(sum(path_km(e.get("path") or [e["a"], e["b"]]) for e in edges), 2),
                    "ways": sorted({w for e in edges for w in e.get("ways") or ()}), "at": sorted(at, key=str)})
    return sorted(out, key=lambda r: (r["kind"], -r["kv"], -r["km"], r["edges"]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--canon", default=CANON)
    ap.add_argument("--all", action="store_true", help="ほかの種類の塊も並べる")
    args = ap.parse_args()
    with open(args.canon, encoding="utf-8") as f:
        rows = adjacent_blocks(json.load(f))
    total = collections.defaultdict(lambda: [0, 0.0])
    for r in rows:
        total[r["kind"], r["kv"]][0] += 1
        total[r["kind"], r["kv"]][1] += r["km"]
        if args.all or r["kind"] == "parallel":
            print(f"{r['kind']} {r['kv']:g} kV {r['km']:.2f} km {' '.join(r['ways']) or '-'} "
                  + " ".join(f"({q[0]},{q[1]})" for q in r["at"]))
    for (kind, kv), (n, km) in sorted(total.items(), key=lambda x: (x[0][0], -x[0][1])):
        print(f"# {kind} {kv:g} kV: {n} 組 {km:.1f} km")
    n = sum(r["kind"] == "parallel" for r in rows)
    print(f"網の 2 点を並べて結ぶだけの、確かめられない線: {n} 組")
    return 1 if n else 0


if __name__ == "__main__":
    raise SystemExit(main())
