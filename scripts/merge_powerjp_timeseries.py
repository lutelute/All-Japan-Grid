#!/usr/bin/env python3
"""24時刻UC潮流(flows_ts_*.json)を flow_map の flows_*.geojson へ結合する.

uc_to_pf_built --dump-line-flows の出力を、export_flow_map_data の geojson へ
p24/ld24 として埋め込む。線の鍵(keys / properties.k = 両端座標・電圧・向き)で結合する。
並び順には頼らない。

4 島のどれか 1 つでも、出力が無い・鍵が無い(2026-10-03 より前の形)・基準の線に値の無い線がある・
島によって UC の答えが違う、のどれかなら、**1 ファイルも書かずに止まる**(rc 1)。網を作り直したあとに
古い出力を結合すると、線が黙って空になるか、別の網の値が混ざるため(2026-11-17〜12-30 は全線が空だった)。
交流で解けず直流の値になった時刻があるときも止まる。わけを確かめたうえで入れるなら --allow-dc を付ける
(uc_to_pf_built.py の converged は、直流に落ちた時刻も「収束」と数えるので、ここで見る)。

使った UC の答え(シナリオ・解いた日・指紋)と直流の時刻は meta.json の各島の uc に残す。基準を作り直すと
meta.json ごと書き直されて消えるので、残っていれば p24 はいまの基準に結合した値。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TS = ROOT / "docs/data/powerjp"
FM = ROOT / "docs/data/flow_map"
ISLANDS = ("hokkaido", "east", "west", "okinawa")
HOURS = list(range(24))


def _r(xs):
    return [round(x, 1) for x in xs]


def join(feats: list[dict], ts: dict) -> list[str]:
    """feats に p24・ld24 を入れる。結合できないわけの一覧を返す(空なら全線に 24 時刻の値が入った)。"""
    if not ts.get("keys"):
        return ["UC の出力に線の鍵が無い(古い形。uc_to_pf_built.py を回し直す)"]
    if ts.get("hours") != HOURS:
        return [f"UC の出力が 24 時刻そろっていない({len(ts.get('hours') or [])} 時刻)"]
    by_key = {k: (p, ld) for k, ins, p, ld in
              zip(ts["keys"], ts["in_service"], ts["p_mw"], ts["loading"]) if ins and k}
    n_none = n_gap = 0
    for f in feats:
        hit = by_key.get(f["properties"].get("k"))
        if hit is None:
            n_none += 1
        elif any(x is None for xs in hit for x in xs):
            n_gap += 1
        else:
            f["properties"]["p24"], f["properties"]["ld24"] = _r(hit[0]), _r(hit[1])
    why = []
    if n_none:
        why.append(f"UC の出力に無い線 {n_none}/{len(feats)}(基準と UC で網の版が違う)")
    if n_gap:
        why.append(f"値の無い時刻がある線 {n_gap}/{len(feats)}(収束しなかった時刻がある)")
    return why


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--allow-dc", action="store_true", help="直流の値になった時刻があっても結合する(meta.json に残る)")
    a = ap.parse_args(argv)
    out, why, answers = {}, [], {}
    meta = json.loads((FM / "meta.json").read_text(encoding="utf-8"))
    for isl in ISLANDS:
        tsf, gjf = TS / f"flows_ts_{isl}.json", FM / f"flows_{isl}.geojson"
        if not tsf.exists() or not gjf.exists():
            why.append(f"{isl}: {(tsf if not tsf.exists() else gjf).name} が無い")
            continue
        ts, gj = json.loads(tsf.read_text(encoding="utf-8")), json.loads(gjf.read_text(encoding="utf-8"))
        why += [f"{isl}: {w}" for w in join(gj["features"], ts)]
        solver = ts.get("solver") or {}
        dc = [h for h in HOURS if solver.get(str(h)) != "ac"]
        if dc and not a.allow_dc:
            why.append(f"{isl}: 交流で解けていない時刻 {dc}(わけを確かめて入れるなら --allow-dc)")
        answers[isl] = ts.get("uc")
        meta.setdefault(isl, {})["uc"] = {**(ts.get("uc") or {}), "dc_hours": dc}
        out[gjf] = (gj, len(gj["features"]))
    if len({json.dumps(u, sort_keys=True) for u in answers.values()}) > 1:
        why.append("島によって UC の答えが違う(同じ --uc-solution で回し直す)")
    if why:
        print("! 結合しない(何も書いていない)\n  " + "\n  ".join(why), file=sys.stderr)
        return 1
    for gjf, (gj, n) in out.items():
        gjf.write_text(json.dumps(gj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"{gjf.name}: 鍵で結合 {n} 線 × 24 時刻")
    (FM / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
