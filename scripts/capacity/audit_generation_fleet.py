#!/usr/bin/env python3
"""潮流の網に入る発電所の容量のうち、どれだけが実際の値で、どれだけが既定値かを数える。

発電所は、潮流の網と同じ数え方をする: 動いているものだけ(介入#80)、1 か所 1 回だけ(介入#84)、出典つきの容量が
あればそれ(src/capacity_sources.sourced_capacity_index、docs/data/plants_all.geojson)、無ければ層の容量、
どちらも無ければ燃料ごとの既定値(介入#25、src/capacity_sources.DEFAULT_CAPACITY_MW)。

1. **分かっている容量** — 出典つきの値か、層の ``capacity_mw`` に正の値がある(出典つきの 0 も「発電していない」という値)
2. **既定値の容量** — どちらも無く、燃料ごとの既定値で埋めたもの
3. **実績との比べ** — エリア別の太陽光の実績の最大(``data/dataspace/fuelmix_by_area.csv``)との比
4. **足りない燃料** — 層の容量が、そのエリアで実際に出た電力の最大より小さい組。載っていない発電所がある

既定値が、出力の分かる同じ燃料の発電所の下4分位から離れていないかも見る(根拠は src/capacity_sources.py)。

使い方: PYTHONPATH=. python scripts/capacity/audit_generation_fleet.py [--date YYYY-MM-DD]
出力: docs/reports/generation_fleet_audit_<date>.{md,json}
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.export_generators_geojson import ISLANDS, load_plants  # noqa: E402
from src.capacity_sources import (  # noqa: E402
    DEFAULT_CAPACITY_FALLBACK_MW, DEFAULT_CAPACITY_MW, default_capacity_mw, geo_key, sourced_capacity_index)
from src.powerflow.plant_terminals import once_per_plant  # noqa: E402

REPORTS = ROOT / "docs" / "reports"
FUELMIX = ROOT / "data" / "dataspace" / "fuelmix_by_area.csv"
AREA_ALIAS = {"tokyo": "tepco"}      # 実績の側のエリアの名前
# 実績の側の燃料 → 層の燃料。太陽光は屋根の分が層に無いので別に扱う。「火力(その他)」は中身が分からないので比べない
ACTUAL_FUELS = {"nuclear": "nuclear", "coal": "coal", "lng": "gas", "oil": "oil", "hydro": "hydro",
                "geothermal": "geothermal", "biomass": "biomass", "wind": "wind"}


def fleet(data_dir, sourced):
    """潮流の網に入る発電所を [(地域, 燃料, 容量, "sourced"|"layer"|"default", 層の容量)] で返す。"""
    plants = load_plants(str(data_dir))
    out = []
    for island in ISLANDS:
        chosen, _ = once_per_plant([(r, f) for r, _, f in plants], island,
                                   has_source=lambda region, lon, lat: geo_key(region, lon, lat) in sourced)
        for region, feat in chosen:
            p = feat.get("properties") or {}
            lon, lat = feat["geometry"]["coordinates"][:2]
            fuel = p.get("fuel_type") or p.get("plant:source") or "unknown"
            if not isinstance(fuel, str) or fuel.startswith("http"):
                fuel = "unknown"
            try:
                raw = float(p.get("capacity_mw"))
            except (TypeError, ValueError):
                raw = None
            src = sourced.get(geo_key(region, lon, lat))
            if src is not None:
                out.append((region, fuel, float(src["capacity_mw_sourced"]), "sourced", raw))
            elif raw is not None and raw > 0:
                out.append((region, fuel, raw, "layer", raw))
            else:
                out.append((region, fuel, default_capacity_mw(fuel), "default", raw))
    return out


def actual_peaks():
    """{(エリア, 実績の側の燃料): 実績の最大 MW}。"""
    if not FUELMIX.exists():
        return {}
    with open(FUELMIX, encoding="utf-8") as f:
        return {(r["area"], r["fuel"]): float(r["max_mwh"]) for r in csv.DictReader(f)}


def short_fuels(rows, peaks):
    """層の容量が実績の最大より小さい (エリア, 燃料)。足りない量の大きい順。"""
    model = defaultdict(float)
    for region, fuel, mw, _how, _raw in rows:
        model[region, fuel] += mw
    out = []
    for region in sorted({r[0] for r in rows}):
        for theirs, ours in ACTUAL_FUELS.items():
            peak = peaks.get((AREA_ALIAS.get(region, region), theirs))
            if peak and model[region, ours] < peak:
                out.append({"region": region, "fuel": ours, "model_mw": round(model[region, ours], 1),
                            "actual_peak_mw": round(peak, 1)})
    return sorted(out, key=lambda r: r["model_mw"] - r["actual_peak_mw"])


def audit(rows, peaks, date):
    """数えた結果。JSON にそのまま書く。"""
    known, filled = defaultdict(float), defaultdict(float)
    n_known, n_filled, negative = Counter(), Counter(), Counter()
    solar_known, solar_all = defaultdict(float), defaultdict(float)
    values, by_fuel, fuel_filled, fuel_filled_mw = defaultdict(list), Counter(), Counter(), defaultdict(float)
    for region, fuel, mw, how, raw in rows:
        by_fuel[fuel] += 1
        negative[region] += raw is not None and raw < 0
        if how == "default":
            filled[region] += mw
            n_filled[region] += 1
            fuel_filled[fuel] += 1
            fuel_filled_mw[fuel] += mw
        else:
            known[region] += mw
            n_known[region] += 1
            if mw > 0:
                values[fuel].append(mw)
        if fuel == "solar":
            solar_all[region] += mw
            solar_known[region] += mw if how != "default" else 0.0
    regions = []
    for region in sorted(set(known) | set(filled)):
        total, peak = known[region] + filled[region], peaks.get((AREA_ALIAS.get(region, region), "solar"))
        regions.append({
            "region": region, "real_mw": round(known[region], 1), "synth_mw": round(filled[region], 1),
            "synth_share": round(filled[region] / total, 4) if total else None,
            "n_real": n_known[region], "n_synth": n_filled[region], "n_negative_sentinel": negative[region],
            "model_solar_mw": round(solar_all[region], 1), "model_solar_real_mw": round(solar_known[region], 1),
            "actual_solar_peak_mw": round(peak, 1) if peak else None,
            "model_over_actual_solar": round(solar_all[region] / peak, 4) if peak else None})
    total, total_filled = sum(known.values()) + sum(filled.values()), sum(filled.values())
    return {
        "date": date, "default_cap": DEFAULT_CAPACITY_MW, "cap_fallback": DEFAULT_CAPACITY_FALLBACK_MW,
        "total_real_mw": round(total - total_filled, 1), "total_synth_mw": round(total_filled, 1),
        "synth_share": round(total_filled / total, 4), "n_plants": len(rows),
        "n_sourced": sum(r[3] == "sourced" for r in rows), "n_negative_sentinel": sum(negative.values()),
        "regions": regions, "short_fuels": short_fuels(rows, peaks),
        "synth_by_fuel": {k: {"n_synth": fuel_filled[k], "n_total": n, "share": round(fuel_filled[k] / n, 4),
                              "synth_mw": round(fuel_filled_mw[k], 1)} for k, n in by_fuel.most_common()},
        "known_by_fuel": {k: {"n": len(v), "lower_quartile_mw": round(quartile(v), 2), "median_mw": round(st.median(v), 2)}
                          for k, v in sorted(values.items(), key=lambda t: -len(t[1]))}}


def quartile(values):
    return st.quantiles(values, n=4)[0] if len(values) > 1 else values[0]


def report(d):
    n_filled = sum(r["n_synth"] for r in d["regions"])
    L = [f"# 発電所の容量はどれだけ実際の値に基づいているか（{d['date']}）", "",
         "潮流の網に入る発電所（動いているもの・1 か所 1 回）を数えた。", "", "## まとめ", "",
         "| | 容量 | 割合 |", "|---|---:|---:|",
         f"| 分かっている容量（うち出典つき {d['n_sourced']:,} か所） | {d['total_real_mw']:,.0f} MW | "
         f"{1 - d['synth_share']:.1%} |",
         f"| 燃料ごとの既定値で埋めた容量（介入#25） | **{d['total_synth_mw']:,.0f} MW** | **{d['synth_share']:.1%}** |",
         f"| 合計 | {d['total_real_mw'] + d['total_synth_mw']:,.0f} MW | |", "",
         f"発電所 {d['n_plants']:,} か所のうち、既定値を使うのは {n_filled:,} か所。ほとんどが小さな太陽光で、"
         "数は多いが容量は小さい。",
         f"負の値が入った地物は {d['n_negative_sentinel']:,} 件。", "",
         "## 燃料別", "", "| 燃料 | 発電所 | 既定値を使う | その容量 | 既定値 | 分かっている発電所の下4分位 / 真ん中 |",
         "|---|---:|---:|---:|---:|---:|"]
    for fuel, r in d["synth_by_fuel"].items():
        k = d["known_by_fuel"].get(fuel)
        L.append(f"| {fuel} | {r['n_total']:,} | {r['n_synth']:,} | {r['synth_mw']:,.1f} MW | "
                 f"{d['default_cap'].get(fuel, d['cap_fallback']):g} MW | "
                 + (f"{k['lower_quartile_mw']:,.2f} / {k['median_mw']:,.2f} MW |" if k else "— |"))
    L += ["", "既定値は、決めたとき（2026-12-24）の層の下4分位を丸めた値。層を直すと下4分位も動くので、いまの下4分位の"
          "半分から 2 倍の間にあることを試験で見ている（`tests/test_generation_fleet.py`）。太陽光だけは、出力を調べて"
          "足したのが大きい所ばかりで、分からない小さな所を代表しないので、OSM のタグの真ん中（0.10 MW）のままにしている"
          "（`src/capacity_sources.py`）。", "",
          "## エリア別", "", "| エリア | 分かっている容量 | 既定値の容量 | 割合 | 太陽光（モデル） | 太陽光の実績の最大 | 比 |",
          "|---|---:|---:|---:|---:|---:|---:|"]
    for r in d["regions"]:
        peak, ratio = r["actual_solar_peak_mw"], r["model_over_actual_solar"]
        L.append(f"| {r['region']} | {r['real_mw']:,.0f} MW | {r['synth_mw']:,.0f} MW | {r['synth_share']:.1%} | "
                 f"{r['model_solar_mw']:,.0f} MW | " + (f"{peak:,.0f} MW | {ratio:.0%} |" if peak else "— | — |"))
    both = [r for r in d["regions"] if r["actual_solar_peak_mw"]]
    if both:
        ratio = sum(r["model_solar_mw"] for r in both) / sum(r["actual_solar_peak_mw"] for r in both)
        L += ["", f"太陽光は、モデルの容量が実績の最大の {ratio:.0%}。"
              + ("家庭や事業所の屋根の太陽光は、発電所の層に無い。夕方の最大需要の断面には効かないが、昼間の断面を解くときは"
                 "足りない分を別に配る必要がある。" if ratio < 1 else
                 "容量は設備の大きさで、実績の最大は同じ時刻に出た電力なので、1 を超えてもおかしくない。")]
    if d["short_fuels"]:
        L += ["", "## 実績に足りない燃料", "",
              "層の容量が、そのエリアで実際に出た電力の最大より小さい組。載っていない発電所か、燃料の違う発電所がある。"
              "層のエリアは発電所の場所、実績のエリアは送り先なので、よそのエリアへ送る発電所(新潟にある柏崎刈羽の"
              "原子力は東京へ送る)の分は見かけの差になる。", "",
              "| エリア | 燃料 | 層の容量 | 実績の最大 | 足りない量 |", "|---|---|---:|---:|---:|"]
        L += [f"| {r['region']} | {r['fuel']} | {r['model_mw']:,.0f} MW | {r['actual_peak_mw']:,.0f} MW | "
              f"{r['actual_peak_mw'] - r['model_mw']:,.0f} MW |" for r in d["short_fuels"]]
    return "\n".join(L + ["", "---", "生成: `scripts/capacity/audit_generation_fleet.py`", ""])


def main() -> int:
    ap = argparse.ArgumentParser(description="発電所の容量のうち、既定値で埋めた分を数える")
    ap.add_argument("--date", default=dt.date.today().isoformat())
    args = ap.parse_args()
    d = audit(fleet(ROOT / "data", sourced_capacity_index()), actual_peaks(), args.date)
    out = REPORTS / f"generation_fleet_audit_{args.date}"
    out.with_suffix(".json").write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    out.with_suffix(".md").write_text(report(d), encoding="utf-8")
    print(f"発電所 {d['n_plants']:,} か所 {d['total_real_mw'] + d['total_synth_mw']:,.0f} MW、"
          f"うち既定値 {d['total_synth_mw']:,.0f} MW({d['synth_share']:.1%})")
    print(f"→ {out.with_suffix('.md').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
