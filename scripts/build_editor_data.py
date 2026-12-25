#!/usr/bin/env python3
"""Pre-render the built (snapped) model view to static JSON for the Pages editor.

GitHub Pages is static — the FastAPI editor's `/api/built/{region}` cannot run
there. This script runs `built_view` locally (full env: networkx/shapely) and
writes compact JSON the static editor (docs/editor.html) loads directly:

  docs/data/built/{region}.json  — per-region (region-local connectivity), WITH
                                    OSM line geometry (edge `path`) so the editor
                                    shows "OSM line visible but model islanded".
  docs/data/built/all.json       — national (global connectivity incl. 越境stitch),
                                    copies of the overlapping regional extracts merged.
                                    Fields: docs/data/built/README.md
  docs/data/built/index.json     — manifest (regions + stats + generated date).

Design (matches docs/CONNECTION_EDITOR_DESIGN.md): the model view is *viewing*
only here. Editing on Pages is a client-side draft (localStorage) exported as
JSONL / proposed as a GitHub issue; actual adopt/verify stays on the local
server (:8088) where the builder runs. 物理接続=真・計算は検証器・捏造禁止.

Usage:
  PYTHONPATH=. python scripts/build_editor_data.py                 # all regions + national
  PYTHONPATH=. python scripts/build_editor_data.py okinawa shikoku # subset (national skipped)
  PYTHONPATH=. python scripts/build_editor_data.py --date 2026-06-16

Dependencies: full builder env (networkx etc.). NOT run in the pyyaml-only
Pages CI — generate locally and commit docs/data/built/*.json.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)

import networkx as nx  # noqa: E402

from src.server.built_view import REGIONS_ALL, built_view  # noqa: E402

OUT_DIR = os.path.join(PROJECT_ROOT, "docs", "data", "built")

#: 枝の線の素性(src/powerflow/line_media.py): 級を隣の線から当てた印、回線数の根拠、架空の導体数とその根拠、地中の延長 km、
#: 道筋が推定の延長 km。無い欄は書かない
LINE_FACTS = ("kv_src", "par_src", "wires", "wires_src", "cable_km", "est_km")


def _compact_nodes(nodes: list) -> list:
    """Trim a built_view node list to the fields the static editor needs."""
    out = []
    for n in nodes:
        rec = {
            "id": n["id"],
            "lat": n["lat"], "lon": n["lon"],
            "kv": round(float(n.get("kv") or 0), 1),
            "main": 1 if n.get("main") else 0,
            "deg": int(n.get("deg") or 0),
            "sub": 1 if n.get("sub") else 0,
            "name": n.get("name") or "",
        }
        if n.get("uid"):
            rec["uid"] = n["uid"]
        for k in ("plants", "no_transformer", "kind"):
            if n.get(k):
                rec[k] = n[k]
        # 出典透過(Phase 1-B): built_view のノード出典 {field:{src,url}} を
        # 正典 docs/data/built まで運ぶ(無い節点では省略=バイト増ゼロ)。
        if n.get("src"):
            rec["src"] = n["src"]
        out.append(rec)
    return out


def _compact_edges(edges: list, with_path: bool) -> list:
    """Trim built_view edges. with_path keeps OSM geometry; else A-B endpoints."""
    out = []
    for e in edges:
        a, b = e.get("a"), e.get("b")
        if not a or not b:
            continue
        rec = {
            "a": a, "b": b,
            "main": 1 if e.get("main") else 0,
            "kv": round(float(e.get("kv") or 0), 1),
            "par": int(e.get("par") or 1),
        }
        # OSM線名を保持(系統図の線一覧/ポップアップ・SLD等で実名表示に使う)。
        # 空名は省略してバイト節約。built_view が ln.name を付与済(L128)。
        nm = e.get("name")
        if nm:
            rec["name"] = nm
        if e.get("ways"):
            rec["ways"] = e["ways"]
        rec.update({k: e[k] for k in LINE_FACTS if e.get(k)})
        if with_path:
            path = e.get("path") or []
            # Drop a degenerate path that is just the two endpoints (the editor
            # draws A-B itself in that case) — saves bytes on straight edges.
            if len(path) > 2:
                rec["path"] = path
        out.append(rec)
    return out


def write_json(path: str, data) -> int:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    txt = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    with open(path, "w", encoding="utf-8") as f:
        f.write(txt)
    return os.path.getsize(path)


def fmt(nbytes: int) -> str:
    if nbytes < 1024:
        return f"{nbytes} B"
    if nbytes < 1024 * 1024:
        return f"{nbytes / 1024:.1f} KB"
    return f"{nbytes / (1024 * 1024):.1f} MB"


def k5(la, lo):
    return (round(la, 5), round(lo, 5))


def recount_degrees(nodes: list, edges_of: dict, links: list) -> None:
    """点の deg(隣の点の数)を、写しをまとめたあとの枝で数え直す。

    地域ごとの正典の deg は、その地域の取り出しの中で数えた値。まとめるときに枝を落とし区切りを足すと合わなくなる。
    数え方は地域ごとの正典(built_view)と同じで、両端が同じ点の枝だけは 2 と数える。links は連系線
    (相手の端が別の島にあってもよい)。
    """
    from src.powerflow.connectivity import pick_class
    from src.topology.region_dedup import ISLANDS
    classes = defaultdict(set)                    # (島, 点) → そこにある点の電圧
    for n in nodes:
        classes[ISLANDS[n["region"]], k5(n["lat"], n["lon"])].add(round(float(n["kv"]), 1))
    near = defaultdict(set)
    for isls, edges in [({ISLANDS[r]}, es) for r, es in edges_of.items()] + [(set(ISLANDS.values()), links)]:
        for e in edges:
            if e.get("a") and e.get("b"):
                a, b = ([(i, k, pick_class(e["kv"], classes[i, k])) for i in isls if (i, k) in classes]
                        for k in (k5(*e["a"]), k5(*e["b"])))
                for p in a:
                    near[p].update(b)
                for p in b:
                    near[p].update(a)
    for n in nodes:
        p = (ISLANDS[n["region"]], k5(n["lat"], n["lon"]), round(float(n["kv"]), 1))
        n["deg"] = len(near[p]) + (p in near[p])


def build_national(collected: dict) -> dict:
    """Merge per-region built views into one national view with GLOBAL main.

    Replicates src.server.built_view.built_view_all so we reuse the per-region
    builds (no second build pass): same coord-keyed graph + ~100m 越境stitch.
    """
    nodes, edges = [], []
    for region, v in collected.items():
        for n in v["nodes"]:
            m = dict(n)
            m["region"] = region
            nodes.append(m)
        edges.extend(v["edges"])

    # Phase3: 連結性は単一権威(src.powerflow.connectivity)で計算 = built_view_all / national.py と統一。
    # 周波数島(東50/西60を別)・同電圧階級stitch(~110m)・OCCTO ACタイ。pandapower非依存。
    from src.powerflow.connectivity import compute_connectivity
    from src.powerflow.dc_ties import dc_tie_edges
    dc = dc_tie_edges(nodes)      # 紀伊水道の直流連系線。交流の同期系ごとに組んだ網には入っていない
    edges.extend(dc)
    conn = compute_connectivity(nodes, edges)
    main = conn["main_keys"]
    # 東西の境では同じ座標に両方の島の点があり、線の交差では同じ座標に電圧の違う点があるので、島と電圧で見る
    on_main = conn["on_main"]
    for n in nodes:
        n["main"] = 1 if on_main(n["region"], k5(n["lat"], n["lon"]), n["kv"]) else 0
    for region, v in collected.items():
        for e in v["edges"]:
            if e.get("a") and e.get("b"):
                e["main"] = 1 if all(on_main(region, e[z], e["kv"]) for z in "ab") else 0
    for e in dc:
        e["main"] = 1 if all(tuple(e[z]) in main for z in "ab") else 0
    # ACタイを表示枝に追加(島内 region 対の物理連系)
    ties = [{"a": list(ka), "b": list(kb), "par": 1, "kv": 0,
             "main": 1 if (ka in main and kb in main) else 0,
             "path": [list(ka), list(kb)], "tie": 1, "name": tname}
            for ka, kb, tname in conn["tie_edges"]]
    edges.extend(ties)
    recount_degrees(nodes, {region: v["edges"] for region, v in collected.items()}, dc + ties)
    from src.powerflow.canon_ids import edge_ids
    for e, eid in zip(edges, edge_ids(nodes, edges)):
        e["id"] = eid             # 作り直しても変わらない枝の番号。潮流の網の線に写す(issue #188)
    meta = conn["meta"]
    island = sum(1 for n in nodes if not n["main"])
    return {
        "region": "all",
        "stats": {
            "n_nodes": len(nodes), "n_edges": len(edges),
            "main_size": len(main), "n_components": sum(meta["components"].values()),
            "n_island_nodes": island, "n_stitch": meta["n_stitch"],
            "n_tie": meta["n_tie"], "islands": meta["components"],
        },
        "nodes": [{"id": n["id"], "lat": n["lat"], "lon": n["lon"],
                   "kv": n["kv"], "main": n["main"], "deg": n["deg"],
                   "sub": n["sub"], "name": n["name"], "region": n["region"]}
                  | ({"uid": n["uid"]} if n.get("uid") else {})
                  | {k: n[k] for k in ("plants", "no_transformer", "kind") if n.get(k)}
                  | ({"src": n["src"]} if n.get("src") else {})
                  for n in nodes],
        # National: OSM幾何(path)込み — :8088の built_view_all と同一表現に統一。
        # path省略の直線(弦)描画だと長距離枝が斜めに交差して「無茶苦茶接続」に見えるため。
        "edges": [({"id": e["id"], "a": e["a"], "b": e["b"], "main": e["main"], "kv": e["kv"],
                    "par": e["par"]} | ({"path": e["path"]} if e.get("path") else {})
                   | ({"tie": 1} if e.get("tie") else {})
                   | ({"disclosure": e["disclosure"], "dc_tie": True} if e.get("dc_tie") else {})
                   | ({"name": e["name"]} if e.get("name") else {})
                   | {k: e[k] for k in LINE_FACTS if e.get(k)}
                   | ({"ways": e["ways"]} if e.get("ways") else {}))
                  for e in edges],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("regions", nargs="*", help="subset of regions (default: all + national)")
    ap.add_argument("--date", default=None, help="generated date stamp (YYYY-MM-DD)")
    ap.add_argument("--join-untagged-tips", action="store_true",
                    help="join untagged dead-end tower tips (ledger 132)")
    ap.add_argument("--region-dedup", action=argparse.BooleanOptionalAction, default=None,
                    help="介入#58(案) 地域をまたぐ写し(頂点まで同じ形の枝が 2 つ以上の地域から出る)を全国でまとめる前に 1 つにする。"
                         "既定=region_dedup.REGION_DEDUP_DEFAULT(環境変数 AJG_REGION_DEDUP=1/0)")
    ap.add_argument("--region-dedup-ends", action=argparse.BooleanOptionalAction, default=None,
                    help="介入#59(案) 形が同じで端を結ぶ点だけが違う地域の写しの端の点を、#58 の前に 1 つに寄せる。"
                         "既定=region_dedup.END_ALIGN_DEFAULT(環境変数 AJG_REGION_DEDUP_ENDS=1/0)")
    ap.add_argument("--region-dedup-splits", action=argparse.BooleanOptionalAction, default=None,
                    help="介入#60(案) 区切りの違う地域の写しの区切りを #59 の前にそろえ、#58 のあとに要らなくなった区切りを戻す。"
                         "既定=region_dedup.SPLIT_ALIGN_DEFAULT(環境変数 AJG_REGION_DEDUP_SPLITS=1/0)")
    args = ap.parse_args()

    regions = args.regions or REGIONS_ALL
    do_national = not args.regions  # national only on a full run

    os.makedirs(OUT_DIR, exist_ok=True)
    print(f"Output: {OUT_DIR}")

    collected = {}
    failed = []
    manifest_regions = []
    for r in regions:
        try:
            v = built_view(r, join_untagged_tips=args.join_untagged_tips)
        except Exception as ex:  # noqa: BLE001 — one region must not stop the rest
            print(f"  {r:<10s} ERROR: {ex}")
            failed.append(r)
            continue
        if not v:
            print(f"  {r:<10s} (no data)")
            continue
        cnodes = _compact_nodes(v["nodes"])
        cedges = _compact_edges(v["edges"], with_path=True)
        stats = {
            "n_nodes": v["n_nodes"], "n_edges": v["n_edges"],
            "main_size": v["main_size"], "n_components": v["n_components"],
            "n_island_nodes": v["n_island_nodes"],
        }
        doc = {"region": r, "generated": args.date, "stats": stats,
               "nodes": cnodes, "edges": cedges}
        size = write_json(os.path.join(OUT_DIR, f"{r}.json"), doc)
        island_subs = sum(1 for n in cnodes if not n["main"] and n["sub"])
        print(f"  {r:<10s} {fmt(size):>9s}  nodes={stats['n_nodes']:>6d} "
              f"edges={stats['n_edges']:>6d} island_subs={island_subs:>4d}")
        # Keep for the national merge (path込み = :8088と同一表現に統一)。
        collected[r] = {"nodes": cnodes, "edges": _compact_edges(v["edges"], with_path=True)}
        manifest_regions.append({"id": r, "stats": stats})

    if failed:
        # 地域が 1 つでも欠けたまま全国の正典を書くと、残りの地域だけの網で後の段が進んでしまう
        sys.exit(f"組めなかった地域: {', '.join(failed)}。全国の正典は書き換えていない")
    if do_national and collected:
        # 介入#58(案): 地域をまたぐ写しを 1 つにまとめる(src/topology/region_dedup.py)。地域ごとの正典(<地域>.json)は変えない
        from src.topology.region_dedup import REGION_DEDUP_DEFAULT, merge_region_copies
        if args.region_dedup if args.region_dedup is not None else REGION_DEDUP_DEFAULT:
            collected, led = merge_region_copies(collected, splits=args.region_dedup_splits,
                                                 ends=args.region_dedup_ends, log=print)
            lp = os.path.join(PROJECT_ROOT, "docs", "data", "fragments", "region_dedup_ledger.json")
            os.makedirs(os.path.dirname(lp), exist_ok=True)
            with open(lp, "w", encoding="utf-8") as fh:
                json.dump(led, fh, ensure_ascii=False, indent=1)
        nat = build_national(collected)
        nat["generated"] = args.date
        size = write_json(os.path.join(OUT_DIR, "all.json"), nat)
        print(f"  {'all':<10s} {fmt(size):>9s}  nodes={nat['stats']['n_nodes']:>6d} "
              f"edges={nat['stats']['n_edges']:>6d} stitch={nat['stats']['n_stitch']} "
              f"islands={nat['stats']['n_island_nodes']}")
        manifest_regions.append({"id": "all", "stats": nat["stats"]})

    manifest = {"generated": args.date, "regions": manifest_regions}
    write_json(os.path.join(OUT_DIR, "index.json"), manifest)
    print("Done.")


if __name__ == "__main__":
    main()
