#!/usr/bin/env python3
"""変電所プロパティ層 — 電圧階級ごとの線・回線数・導体数・変圧器の台数を、正典から数える(オーナー指示 2026-08-26)。

オーナー方針(2026-07-02)「線は変電所に入り、変電所で電圧階級・タップ・回線・導体を接続する」の数を、変電所ごとに
まとめたもの。中身は 3 つで、出どころを分けて持つ。

  1. 線(``levels``)…… 正典(docs/data/built/all.json)の枝を、変電所の級ごとに数える(src/model/canon_sites.py)。
     線の本数・回線数・1 相の導体数(根拠のある線だけ)・地中の区間のある線の数
  2. 変圧器(``banks``)…… 各社の公表一覧の台数(data/reference/transformer_bank_counts.jsonl・介入 #92)と出典 URL。
     一覧に無い変電所には書かない
  3. 構内(``yard``)…… OSM に描かれた母線・ベイ・変圧器の数(構造 DB data/structures)。描かれていない変電所には書かない。
     開閉器は、ベイから位置を推した仮のもの(inferred-bay)しか無いので、ここには書かない

2026-12-24 まで: 構造 DB の端子(構内の線の端まで全部)に OSM の circuits・wires のタグを当てて数えていた。引込の切れ端や
併架の線も 1 本と数え、公表の回線数(介入 #44・#85)も入らないので、正典の回線数と同じだったのは 25% だった。

出力: docs/data/substation_properties.json(全国)。--attach で正典の点に、その級の数を ``sub_props`` として付ける。
構造 DB が無い地域は build_structures_batch を自動で走らせて作る。

usage:
  PYTHONPATH=. python3 scripts/build_substation_properties.py            # 集計のみ
  PYTHONPATH=. python3 scripts/build_substation_properties.py --attach   # 正典の点にも付ける
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.model.canon_sites import banks_of, level_props, sites_of   # noqa: E402
from src.model.site_transformers import BANKS_PATH, load_banks      # noqa: E402
from src.regions import REGIONS                                     # noqa: E402

BUILT = ROOT / "docs/data/built/all.json"
OUT = ROOT / "docs/data/substation_properties.json"
_WIRES = {"single": 1, "double": 2, "triple": 3, "quad": 4}


def _parse_wires(props):
    """OSM wires タグ → 1相あたり導体数(1..8)。無タグ/解釈不能は None."""
    raw = str(props.get("wires") or "").strip().lower()
    if not raw:
        return None
    if raw in _WIRES:
        return _WIRES[raw]
    try:
        n = int(raw.split(";")[0])
        return n if 1 <= n <= 8 else None
    except ValueError:
        return None


def ensure_structures(region):
    p = ROOT / "data/structures" / f"{region}.json"
    if not p.exists():
        print(f"  structures/{region}.json が無い → build_structures_batch を実行")
        subprocess.run([sys.executable, "scripts/build_structures_batch.py",
                        "--region", region], cwd=ROOT, check=True)
    return json.loads(p.read_text(encoding="utf-8"))


def yards(regions=REGIONS, load=ensure_structures) -> dict:
    """変電所の uid → OSM に描かれた母線・ベイ・変圧器の数。

    地域の境の変電所は 2 つの地域の抜き出しに同じものが入るので、多いほうを採る。1 つの変電所が 2 つの敷地に
    分けて描かれているもの(``part_of``)は足す。"""
    seen: dict = defaultdict(dict)                       # uid → {地物の鍵: 数}
    for region in regions:
        for s in load(region)["structures"]:
            row = Counter(busbars=sum(1 for b in s["busbars"] if b.get("osm_way_keys")), bays=len(s["bays"]),
                          transformers=sum(t["source"] == "osm-observed" for t in s["transformers"]))
            if s["site"].get("uid") and any(row.values()):
                key = tuple(s["site"]["osm_keys"])
                seen[s["site"]["uid"]][key] = row | seen[s["site"]["uid"]].get(key, Counter())
    return {uid: {k: v for k, v in sum(parts.values(), Counter()).items() if v} for uid, parts in seen.items()}


def bank_sources(path=BANKS_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return {r["uid"]: r["source_url"] for r in map(json.loads, f)}


def build(built: dict, banks: dict, sources: dict, yard: dict) -> tuple:
    """(書き出す中身, {uid: {級: sub_props}})。"""
    rows, props = [], {}
    for uid, s in sites_of(built).items():
        levels = {kv: level_props(ends) for kv, ends in s.levels.items()}
        units = banks_of(s, banks)
        rec = {"uid": uid, "name": s.name, "region": s.region, "lat": s.lat, "lon": s.lon}
        if s.kind:
            rec["kind"] = s.kind
        rec["levels"] = [{"kv": kv, **levels[kv], "names": sorted({x.name for x in s.levels[kv] if x.name})}
                         for kv in sorted(levels, reverse=True)]
        if units:
            rec["banks"], rec["banks_source"] = [list(u) for u in units], sources.get(uid)
        if yard.get(uid):
            rec["yard"] = yard[uid]
        rows.append(rec)
        props[uid] = {}
        for kv, p in levels.items():
            mine = [[h, l, n] for h, l, n in units if int(kv + 1e-9) in (h, l)]
            props[uid][kv] = {**p, **({"banks": mine} if mine else {})}
    ends = Counter()
    for r in rows:
        for p in r["levels"]:
            ends["lines"] += p["lines"]
            ends["circuits"] += p["circuits"]
            ends["conductors"] += sum(p["conductors"].values())
            ends["cable"] += p["cable"]
    coverage = {"sites": len(rows), "sites_with_lines": sum(any(p["lines"] for p in r["levels"]) for r in rows),
                "sites_with_banks": sum("banks" in r for r in rows), "banks": sum(b[2] for r in rows for b in r.get("banks", ())),
                "sites_with_yard": sum("yard" in r for r in rows),
                "line_ends": ends["lines"], "circuit_ends": ends["circuits"],
                "line_ends_with_conductors": ends["conductors"], "line_ends_with_cable": ends["cable"]}
    note = ("変電所ごとの数。levels=正典の枝を電圧の級ごとに数えた線・回線・1 相の導体数(根拠のある線だけ、{本数: 線の数})・"
            "地中の区間のある線の数。banks=各社の公表一覧の変圧器の台数 [上位 kV, 下位 kV, 台数](一覧に無い変電所には無い)。"
            "yard=OSM に描かれた母線・ベイ・変圧器の数(描かれていない変電所には無い)。生成: scripts/build_substation_properties.py")
    return {"note": note, "coverage": coverage, "sites": rows}, props


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--attach", action="store_true", help="正典(all.json)の変電所の点に sub_props を付ける")
    ap.add_argument("--built", type=Path, default=BUILT)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()

    built = json.loads(args.built.read_text(encoding="utf-8"))
    out, props = build(built, load_banks(), bank_sources(), yards())
    args.out.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    c = out["coverage"]
    print(f"変電所 {c['sites']:,} か所: 線の端 {c['line_ends']:,}・回線 {c['circuit_ends']:,}・導体数の分かる端 "
          f"{c['line_ends_with_conductors']:,}・変圧器の台数の公表 {c['sites_with_banks']:,} か所 {c['banks']:,} 台・"
          f"構内が OSM に描かれている {c['sites_with_yard']:,} か所")
    print(f"-> {args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")
    if args.attach:
        n = 0
        for node in built["nodes"]:
            p = props.get(str(node.get("uid") or node["id"]), {}).get(float(node["kv"] or 0)) if node.get("sub") else None
            node.pop("sub_props", None)
            if p:
                node["sub_props"] = p
                n += 1
        args.built.write_text(json.dumps(built, ensure_ascii=False), encoding="utf-8")
        print(f"正典の点に sub_props を付けた: {n:,} 点")
    return 0


if __name__ == "__main__":
    sys.exit(main())
