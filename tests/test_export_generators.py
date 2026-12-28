"""発電機の公開ファイル(scripts/export_generators_geojson.py)が、発電所の層から 1 か所 1 回ずつ作られること。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import scripts.export_generators_geojson as eg
from src.powerflow.plant_terminals import plant_key

ROOT = Path(__file__).resolve().parents[1]
TOKYO, NAGOYA = (139.70, 35.69), (136.90, 35.18)


def _plant(at, num, mw=100.0, fuel="gas", name="甲発電所", **props):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": list(at)},
            "properties": {"osm_type": "way", "osm_id": num, "name": name, "fuel_type": fuel, "capacity_mw": mw, **props}}


def _build(tmp_path, sourced=None, min_mw=10.0, **layers):
    for region, feats in layers.items():
        (tmp_path / f"{region}_plants.geojson").write_text(json.dumps({"features": feats}), encoding="utf-8")
    return [f["properties"] for f in eg.build(str(tmp_path), min_mw, sourced or {})]


def test_one_feature_per_running_plant(tmp_path):
    got = _build(tmp_path, tokyo=[
        _plant(TOKYO, 1), _plant(TOKYO, 2, name="小さな発電所", mw=5.0), _plant(TOKYO, 3, service_state="out_of_service"),
        _plant(TOKYO, 4, plant_site="w1"), _plant(TOKYO, 5, fuel="battery"), _plant(TOKYO, 6, mw=None), _plant(TOKYO, 7)],
        chubu=[_plant(TOKYO, 1)])                                       # 隣の地域のファイルにある写し
    assert [(p["id"], p["plant"]) for p in got] == [("tokyo_g0", "w1"), ("tokyo_g6", "w7")]


def test_sourced_capacity_wins_and_is_the_whole_plant(tmp_path):
    key = eg.geo_key("chubu", *NAGOYA)
    p, = _build(tmp_path, {key: {"capacity_mw_sourced": 1708.0, "capacity_source_url": "https://example.org/"}},
                chubu=[_plant(NAGOYA, 1, mw=854.0)])
    assert p["capacity_mw"] == p["capacity_mw_sourced"] == 1708.0 and p["capacity_source_url"]
    assert _build(tmp_path, {key: {"capacity_mw_sourced": 0.0}}, chubu=[_plant(NAGOYA, 1, mw=854.0)]) == []


@pytest.mark.parametrize("fuel,name,mw,want", [
    ("gas", "甲火力発電所", 500.0, "lng"), ("hydro", "甲発電所", 100.0, "hydro"),
    ("hydro", "奥多々良木発電所", 1932.0, "pumped_hydro"), ("hydro", "奥多々良木発電所", 12.0, "hydro"),
    ("waste", "甲清掃工場", 20.0, "waste"), ("unknown", "甲発電所", 20.0, "unknown")])
def test_fuel_names_follow_the_reference_table(tmp_path, fuel, name, mw, want):
    p, = _build(tmp_path, kansai=[_plant((134.86, 35.23), 1, mw=mw, fuel=fuel, name=name)])
    assert p["fuel_type"] == want and p["fuel_type_ja"] and p["p_min_mw"] <= p["capacity_mw"] == mw


def test_published_file_points_back_at_the_layer():
    """番号「{地域}_g{順番}」は層の順番で、潮流の網の発電機(net.gen["src_feature"])と同じ。"""
    feats = json.loads((ROOT / "docs" / "data" / "generators.geojson").read_text(encoding="utf-8"))["features"]
    assert 700 <= len(feats) and len({f["properties"]["id"] for f in feats}) == len(feats)
    layers = {}
    for f in feats:
        p = f["properties"]
        region, _, idx = p["id"].rpartition("_g")
        if region not in layers:
            layers[region] = json.loads((ROOT / "data" / f"{region}_plants.geojson").read_text(encoding="utf-8"))["features"]
        src = layers[region][int(idx)]
        lon, lat = src["geometry"]["coordinates"][:2]
        assert plant_key(src["properties"], lat, lon) == p["plant"], p["id"]
        assert p["capacity_mw"] >= 10.0
