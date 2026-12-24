"""変電所の属性の公開ファイル(docs/data/substations.geojson)の作り方と、中身の新しさ(2026-12-24)。

それまで全段の作り直しの外にあり、基底の変電所が 7,750 件になっても 2026-06 の 6,962 件のままだった。
"""
import json
from pathlib import Path

from scripts import export_substations_geojson as ex

ROOT = Path(__file__).resolve().parent.parent


def _sub(**props):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [139.0, 36.0]},
            "properties": {"power": "substation", **props}}


def _kv(feat, line_points=()):
    p = ex.enrich_feature(feat, "tokyo", list(line_points))["properties"]
    return p["voltage_kv"], p["voltage_source"]


def test_voltage_order_is_disclosure_osm_lines_type():
    near = [(139.001, 36.001, 154.0)]
    assert _kv(_sub(listed_voltage="66000", voltage="154000"), near) == (66, "utility_disclosure")
    assert _kv(_sub(voltage="275000;66000"), near) == (275, "osm")
    assert _kv(_sub(substation="distribution"), near) == (154, "inferred_from_lines")
    assert _kv(_sub(substation="distribution")) == (66, "inferred_from_type")
    assert _kv(_sub()) == (None, None)


def test_published_file_has_every_base_substation():
    """基底(data/*_substations.geojson)を更新したら、公開ファイルも作り直してある。"""
    n_base = sum(len(json.loads(p.read_text(encoding="utf-8"))["features"])
                 for p in sorted((ROOT / "data").glob("*_substations.geojson")))
    published = json.loads((ROOT / "docs/data/substations.geojson").read_text(encoding="utf-8"))
    assert len(published["features"]) == n_base


def test_map_layer_joins_attributes_by_canonical_id():
    """地図の変電所は、正典の点の uid(OSM の id・補足の agj_id)で属性を結ぶ。名前に電圧が付いていても当たる。"""
    from scripts import export_map_tiers_from_built as mt

    osm = {"name": "西野変電所", "operator": "A", "osm": "w1"}
    supp = {"operator": "B", "_supp": 1, "_pos": "gsi", "_src_url": "https://example.org/"}
    by_uid = {"w1": osm, "agj:s:tokyo:x": supp}
    node = {"lat": 43.0, "lon": 141.0, "sub": 1, "name": "西野変電所 275kV", "uid": "w1", "kv": 275.0}
    assert mt.match_attr(node, {}, {}, by_uid) == (osm, "uid")
    feats = mt.build_sub_features([node, {**node, "uid": "agj:s:tokyo:x"}, {**node, "uid": "w9"}], {}, {}, by_uid)
    a, b, c = (f["properties"] for f in feats)
    assert (a["operator"], a["_attr_source"]) == ("A", "uid") and "_supp" not in a
    assert (b["operator"], b["_attr_source"], b["_pos"]) == ("B", "supplement", "gsi")
    assert "_attr_source" not in c


def test_flow_map_substation_layer_follows_the_canon():
    """潮流マップの変電所の層は、正典の変電所の点と 1 対 1(2026-08-18 に一度作ったきりの写しに戻さない)。"""
    from scripts import export_map_tiers_from_built as mt

    nodes = json.loads((ROOT / "docs/data/built/all.json").read_text(encoding="utf-8"))["nodes"]
    published = json.loads((ROOT / "docs/data/flow_map/subs_light.geojson").read_text(encoding="utf-8"))
    assert published["features"] == mt.build_subs_light(nodes)
    odd = {"sub": 1, "lat": 35.0, "lon": 139.0, "kv": 0.0, "main": 0}
    assert mt.build_subs_light([odd, {**odd, "sub": 0}])[0]["properties"] == {"n": "", "kv": 0, "m": 0}
