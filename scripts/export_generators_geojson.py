#!/usr/bin/env python3
"""発電機の公開ファイル docs/data/generators.geojson を、発電所の層(data/{region}_plants.geojson)から作る。

地図の発電所の詳細と CSV、単線結線図の「発電所のある母線」が読む。動いている 10 MW 以上の発電所を 1 か所 1 回ずつ入れ、
燃料ごとの標準の値(data/reference/generator_defaults.yaml: 最低出力・出力変化の速さ・起動の時間と費用・燃料費・排出係数
など)を付ける。標準の値は、その発電所の実際の値ではない。

- 番号は「{地域}_g{層の中の順番}」。潮流の網の発電機(net.gen["src_feature"])と同じ番号
- 容量は、出典つきの値(docs/data/plants_all.geojson。scripts/apply_capacity_sources.py が付ける)があればそれ、
  無ければ層の値。出典つきの値は発電所全体の値で、ここでも 1 地物が発電所 1 か所
- 休止・廃止・建設中の発電所、同じ敷地の 2 つ目の地物、蓄電池は入れない

2026-12-24 まで、このファイルは国土数値情報 P03(発電施設、2013 年)の写しだった。読み取りの部品(src/parser)が無くて
作り直せず、新しい発電所の層と食い違っていた。P03 の利用条件は非商用なので、ODbL で配るこのデータには入れない。

使い方: PYTHONPATH=. python scripts/export_generators_geojson.py [--min-mw 10] [--output PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.capacity_sources import geo_key, sourced_capacity_index  # noqa: E402
from src.powerflow.plant_terminals import once_per_plant, plant_key  # noqa: E402
from src.powerflow.service_state import idle_plant  # noqa: E402
from src.regions import REGION_FREQUENCY_HZ  # noqa: E402

DEFAULTS_PATH = os.path.join(ROOT, "data", "reference", "generator_defaults.yaml")
PUMPED_PATH = os.path.join(ROOT, "data", "reference", "pumped_storage.yaml")
OUTPUT_PATH = os.path.join(ROOT, "docs", "data", "generators.geojson")
ISLANDS = ("hokkaido", "east", "west", "okinawa")

# 層の燃料の名前 → 標準の値の表の名前。廃棄物の行は表に無いので、同じ蒸気タービンのバイオマスの値を使う
FUEL = {"gas": "lng", "waste": "biomass"}
FUEL_LABEL = {"waste": ("廃棄物", "Waste")}
CATEGORY_COLORS = {"thermal": "#e94560", "nuclear": "#ff6b00", "renewable": "#2ecc71", "storage": "#3498db"}


def load_plants(data_dir: str) -> list:
    """全地域の発電所の層から、動いている発電所を [(地域, 層の中の順番, 地物)] で返す。"""
    out = []
    for region in REGION_FREQUENCY_HZ:
        path = os.path.join(data_dir, f"{region}_plants.geojson")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            for i, feat in enumerate(json.load(f).get("features", [])):
                if (feat.get("geometry") or {}).get("type") == "Point" and not idle_plant(feat.get("properties") or {}):
                    out.append((region, i, feat))
    return out


def is_pumped(name: str, mw: float, table) -> bool:
    """揚水か。揚水の一覧の名前を含み、出力が一覧の 0.3〜3 倍(UC の読み込み側と同じ見方)。"""
    return any(e["name"] in name and 0.3 <= mw / float(e["capacity_mw"]) <= 3.0 for e in table)


def to_feature(region: str, index: int, feat: dict, defaults: dict, pumped, sourced: dict):
    """発電所 1 か所を、標準の値を付けた地物にする。容量の分からないものと蓄電池は None。"""
    p = feat.get("properties") or {}
    lon, lat = feat["geometry"]["coordinates"][:2]
    src = sourced.get(geo_key(region, lon, lat)) or {}
    try:
        mw = float(src.get("capacity_mw_sourced", p.get("capacity_mw")))
    except (TypeError, ValueError):
        return None
    raw = str(p.get("fuel_type") or p.get("plant:source") or "unknown")
    name = str(p.get("_display_name") or p.get("name") or "")
    fuel = FUEL.get(raw, raw)
    if fuel == "hydro" and mw > 0 and is_pumped(name, mw, pumped):
        fuel = "pumped_hydro"
    if fuel == "battery" or mw <= 0:
        return None
    d = defaults.get(fuel) or defaults["unknown"]
    ja, en = FUEL_LABEL.get(raw, (d.get("name_ja", ""), d.get("name_en", "")))
    props = {
        "id": f"{region}_g{index}", "plant": plant_key(p, lat, lon), "name": name, "operator": p.get("operator") or "",
        "region": p.get("grid_area") or region, "fuel_type": raw if raw == "waste" else fuel,
        "fuel_type_ja": ja, "fuel_type_en": en,
        "category": d.get("category", "unknown"), "dispatchable": d.get("dispatchable", True),
        "capacity_mw": round(mw, 2), "p_min_mw": round(mw * d.get("p_min_fraction", 0.30), 2),
        "ramp_up_mw_per_h": round(mw * d.get("ramp_up_fraction", 0.05), 2),
        "ramp_down_mw_per_h": round(mw * d.get("ramp_down_fraction", 0.05), 2),
        "min_up_time_h": d.get("min_up_time_h", 1), "min_down_time_h": d.get("min_down_time_h", 1),
        "startup_time_h": d.get("startup_time_h", 0), "shutdown_time_h": d.get("shutdown_time_h", 0),
        "startup_cost_jpy": round(mw * d.get("startup_cost_per_mw", 10), 0),
        "shutdown_cost_jpy": round(mw * d.get("shutdown_cost_per_mw", 3), 0),
        "fuel_cost_per_mwh_jpy": d.get("fuel_cost_per_mwh", 0), "heat_rate_kj_per_kwh": d.get("heat_rate_kj_per_kwh", 0),
        "co2_intensity_kg_per_mwh": d.get("co2_intensity_kg_per_mwh", 0),
        "planned_outage_rate": d.get("planned_outage_rate", 0), "forced_outage_rate": d.get("forced_outage_rate", 0),
        "capacity_factor": d.get("capacity_factor", 0),
        "typical_lifetime_years": d.get("typical_lifetime_years", 0),
        "typical_construction_years": d.get("typical_construction_years", 0),
        "_color": CATEGORY_COLORS.get(d.get("category"), "#999999"), "_icon": fuel, **src,
    }
    return {"type": "Feature", "properties": props,
            "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]}}


def build(data_dir: str, min_mw: float = 10.0, sourced: dict | None = None) -> list:
    """公開する地物の並び。発電所は、潮流の網と同じ規則(介入#84)で 1 か所 1 回だけ選ぶ。"""
    with open(DEFAULTS_PATH, encoding="utf-8") as f:
        defaults = yaml.safe_load(f)["fuel_types"]
    with open(PUMPED_PATH, encoding="utf-8") as f:
        pumped = yaml.safe_load(f)["plants"]
    sourced = sourced_capacity_index() if sourced is None else sourced
    plants = load_plants(data_dir)
    index = {id(feat): i for _, i, feat in plants}
    out = []
    for island in ISLANDS:
        chosen, _ = once_per_plant([(r, f) for r, _, f in plants], island,
                                   has_source=lambda region, lon, lat: geo_key(region, lon, lat) in sourced)
        for region, feat in chosen:
            made = to_feature(region, index[id(feat)], feat, defaults, pumped, sourced)
            if made and made["properties"]["capacity_mw"] >= min_mw:
                out.append(made)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="発電所の層から発電機の公開ファイルを作る")
    ap.add_argument("--min-mw", type=float, default=10.0, help="この出力(MW)以上の発電所を入れる")
    ap.add_argument("--output", default=OUTPUT_PATH)
    args = ap.parse_args()
    feats = build(os.path.join(ROOT, "data"), args.min_mw)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, ensure_ascii=False, separators=(",", ":"))
    fuels = Counter(f["properties"]["fuel_type"] for f in feats)
    print(f"発電機の公開ファイル: {len(feats):,} か所 {sum(f['properties']['capacity_mw'] for f in feats):,.0f} MW"
          f"({args.min_mw:g} MW 以上、出典つきの容量 {sum('capacity_mw_sourced' in f['properties'] for f in feats)} か所)")
    print(f"  燃料: {dict(fuels.most_common())}")
    print(f"  → {os.path.relpath(args.output, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
