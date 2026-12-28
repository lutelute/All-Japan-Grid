"""行き止まりの先の負荷が、つないでいる線の容量を超えていないかを数える。

網の本体と 1 つの区間だけでつながる母線の群れ(その 2 点の間の線を外すと切り離される所)について、群れの負荷から
群れの発電を引いた正味が、その区間の容量(2 点の間の全部の線・回線の合計)を超える所を並べる。実際の設備ならあり得ないので、別の線か回線が正典に
足りない目印になる。潮流は解かない(容量と負荷の足し算だけ)ので、解けない網でも測れる。

    PYTHONPATH=. python scripts/audit_dead_end_load.py                     # 4 つの同期系
    PYTHONPATH=. python scripts/audit_dead_end_load.py east --top 20
    PYTHONPATH=. python scripts/audit_dead_end_load.py west --canon 前の版の/all.json
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import warnings
from pathlib import Path

import networkx as nx

ROOT = Path(__file__).resolve().parents[1]
CANON = ROOT / "docs/data/built/all.json"


def dead_ends(net) -> list[dict]:
    """行き止まりの群れごとの、正味の負荷と、つないでいる線の容量。容量を超える分の大きい順。"""
    g = nx.Graph()

    def join(u, v, mva, circuits):
        if not g.has_edge(u, v):
            g.add_edge(u, v, mva=0.0, circuits=0)
        g[u][v]["mva"] += mva
        g[u][v]["circuits"] += circuits
    for r in net.line[net.line.in_service].itertuples():
        kv = net.bus.at[r.from_bus, "vn_kv"]
        join(int(r.from_bus), int(r.to_bus), math.sqrt(3) * kv * r.max_i_ka * r.df * r.parallel, int(r.parallel))
    for r in net.trafo[net.trafo.in_service].itertuples():
        join(int(r.hv_bus), int(r.lv_bus), r.sn_mva * r.parallel, 0)          # 回線 0 = 変圧器
    if not g:
        return []
    main = g.subgraph(max(nx.connected_components(g), key=len))
    net_mw = net.load.groupby("bus").p_mw.sum().to_dict()
    for table in (net.gen, net.sgen):
        for bus, p in table[table.in_service].groupby("bus").p_mw.sum().items():
            net_mw[bus] = net_mw.get(bus, 0.0) - p
    slack = [int(b) for b in net.ext_grid.bus if int(b) in main]
    root = slack[0] if slack else max(main, key=lambda b: (net.bus.at[b, "vn_kv"], main.degree(b)))
    up = dict(nx.bfs_predecessors(main, root))
    below = {b: [net_mw.get(b, 0.0), 1] for b in main}                        # 自分から先の [正味の負荷, 母線の数]
    for b in reversed([b for _, b in nx.bfs_edges(main, root)]):
        below[up[b]][0] += below[b][0]
        below[up[b]][1] += below[b][1]
    out = []
    for u, v in nx.bridges(main):
        tip, base = (u, v) if up.get(u) == v else (v, u)
        link = main[u][v]
        if link["circuits"]:
            mw, buses = below[tip]
            out.append({"mw": mw, "mva": link["mva"], "circuits": link["circuits"], "buses": buses,
                        "kv": float(net.bus.at[tip, "vn_kv"]), "bus": str(net.bus.at[tip, "name"]),
                        "from": str(net.bus.at[base, "name"])})
    return sorted(out, key=lambda r: r["mva"] - r["mw"])


def main() -> None:
    from scripts.export_matpower_canonical import build_canonical_net
    from scripts.run_full_powerflow_from_db import ISLAND_FREQ
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("islands", nargs="*", help="同期系(既定は 4 つとも)")
    ap.add_argument("--canon", type=Path, default=CANON)
    ap.add_argument("--top", type=int, default=10, help="並べる数")
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    logging.disable(logging.WARNING)
    canon = json.loads(args.canon.read_text(encoding="utf-8"))
    for island in args.islands or ISLAND_FREQ:
        rows = dead_ends(build_canonical_net(island, canon["nodes"], canon["edges"], ISLAND_FREQ[island]))
        over = [r for r in rows if r["mw"] > r["mva"]]
        most = f"・最大の超え {over[0]['mw'] - over[0]['mva']:.0f} MW" if over else ""
        print(f"[{island}] 行き止まり {len(rows)} か所のうち、線の容量を超える所 {len(over)}{most}")
        for r in over[:args.top]:
            print(f"    正味 {r['mw']:.0f} MW / 線 {r['mva']:.0f} MVA({r['circuits']} 回線)  "
                  f"{r['kv']:g} kV  {r['bus']} ← {r['from']}  (先に母線 {r['buses']})")


if __name__ == "__main__":
    main()
