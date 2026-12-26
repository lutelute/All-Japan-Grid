#!/usr/bin/env python3
"""基底の OSM の断面の日時を、版の記録とデータの目録に書く。

基底 ``data/<地域>_{lines,substations,plants}.geojson`` の先頭には、OSM のどの時点の断面から作ったか(``fetched_at``)が
ある(``scripts/osm_refresh_inplace.py`` が書く)。10 地域 × 3 層の値を集め、

  - docs/data/MODEL_VERSION.json の "osm_snapshot"
  - datapackage.json の "osm_snapshot"(Frictionless の独自の欄。要約だけ)

に書く。ほかの欄はそのまま。ネットワークは使わず、何度流しても同じ。OSM を取り直したら流す
(流し忘れは tests/test_repro_dag.py が見つける)。

2026-12-24 まで: 手元に残っている Overpass の生の応答(``data/osm_raw/*.json``)の ``osm3s`` の時刻を読んでいた。基底を
2026-12-21 の断面に更新したあとも、残っていた 6 月の応答から 2026-06-15 と書き続けていた。

Usage:
  python scripts/record_osm_snapshot.py            # 両方のファイルに書く
  python scripts/record_osm_snapshot.py --check    # 表示だけ(書かない)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.regions import REGIONS  # noqa: E402

LAYERS = ("lines", "substations", "plants")
MODEL_VERSION = os.path.join(ROOT, "docs", "data", "MODEL_VERSION.json")
DATAPACKAGE = os.path.join(ROOT, "datapackage.json")
NOTE = ("基底 data/<地域>_{lines,substations,plants}.geojson の先頭にある、OSM の断面の日時(fetched_at)の範囲。"
        "日時の無いファイルは n_files_without に数える。")
# 日時はファイルの先頭(features より前)にある。ファイルは数十 MB あるので、先頭だけを読む
_FETCHED_AT = re.compile(r'"fetched_at"\s*:\s*"([^"]+)"')


def scan(root: str = ROOT) -> dict:
    """基底のファイルの断面の日時を集める(書かない)。"""
    by_region, without = {}, []
    for region in REGIONS:
        for layer in LAYERS:
            rel = f"data/{region}_{layer}.geojson"
            try:
                with open(os.path.join(root, rel), encoding="utf-8", errors="ignore") as f:
                    found = _FETCHED_AT.search(f.read(8192).partition('"features"')[0])
            except OSError:
                found = None
            if found:
                by_region.setdefault(region, []).append(found[1])
            else:
                without.append(rel)
    stamps = [t for ts in by_region.values() for t in ts]
    return {"oldest": min(stamps, default=None), "newest": max(stamps, default=None),
            "n_files_with_timestamp": len(stamps), "n_files_without": len(without), "coverage_note": NOTE,
            "by_region": {r: {"oldest": min(ts), "newest": max(ts), "n": len(ts)} for r, ts in by_region.items()},
            "files_without_timestamp": without}


def summary(snap: dict) -> dict:
    """datapackage.json に書く分(地域ごとの内訳を除く)。"""
    return {k: snap[k] for k in ("oldest", "newest", "n_files_with_timestamp", "n_files_without", "coverage_note")}


def merge_write(path: str, key: str, value: dict) -> None:
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    d[key] = value
    with open(path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="表示だけ(書かない)")
    args = ap.parse_args(argv)
    snap = scan()
    print(f"OSM の断面: {snap['oldest']} 〜 {snap['newest']}({snap['n_files_with_timestamp']} ファイル・"
          f"日時なし {snap['n_files_without']})")
    if args.check:
        return 0
    merge_write(MODEL_VERSION, "osm_snapshot", snap)
    merge_write(DATAPACKAGE, "osm_snapshot", summary(snap))
    print(f"-> {os.path.relpath(MODEL_VERSION, ROOT)} / {os.path.relpath(DATAPACKAGE, ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
