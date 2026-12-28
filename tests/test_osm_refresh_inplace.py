"""scripts/osm_refresh_inplace.py: 基底の OSM を新しい断面にするとき、変電所の並び順と手直しの値を守る。

変電所の id は地域のファイルの中の番号なので、途中を消したり並べ替えたりすると、番号を引いている台帳が別の変電所を指す。
"""
import json

import pytest

from scripts import osm_refresh_inplace as R

OSAKA = (34.70, 135.50)


def sub(i, dlat=0.0, **tags):
    return {"type": "Feature", "properties": {"power": "substation", **tags, "osm_type": "way", "osm_id": i},
            "geometry": {"type": "Point", "coordinates": [OSAKA[1], OSAKA[0] + dlat]}}


def line(i, dlat=0.0, **tags):
    a = OSAKA[0] + dlat
    return {"type": "Feature", "properties": {"power": "line", **tags, "osm_type": "way", "osm_id": i},
            "geometry": {"type": "LineString", "coordinates": [[OSAKA[1], a], [OSAKA[1] + 0.05, a]]}}


@pytest.fixture
def refresh(tmp_path):
    """関西のファイルだけに中身を置いて更新し、(変電所の並び, 線の並び, 報告) を返す"""
    def run(subs, lines, new_subs, new_lines, plants=()):
        for r in R.REGIONS:
            for layer, feats in (("substations", subs), ("lines", lines)):
                with open(tmp_path / f"{r}_{layer}.geojson", "w", encoding="utf-8") as f:
                    json.dump({"type": "FeatureCollection", "features": feats if r == "kansai" else []}, f, ensure_ascii=False)
        osm = {"meta": {"source": "japan.osm.pbf", "osm_timestamp": "2026-12-21T21:22:51Z"},
               **{k: {R.key_of(f): f for f in v} for k, v in (("substations", new_subs), ("lines", new_lines), ("plants", plants))}}
        rep = R.apply(osm, str(tmp_path), str(tmp_path / "out"), "mark")
        read = lambda layer: json.loads((tmp_path / "out" / f"kansai_{layer}.geojson").read_text(encoding="utf-8"))["features"]   # noqa: E731
        return read("substations"), read("lines"), rep
    return run


def test_a_substation_never_changes_its_place_in_the_file(refresh):
    old = [sub(1, name="甲", voltage="77000"), sub(2, 0.01, name="乙"), sub(3, 0.02, name="丙"), sub(4, 0.03, name="丁")]
    new = [sub(9, 0.05, name="新"), sub(4, 0.03, name="丁"), sub(20, 0.0105, name="乙"), sub(1, name="甲", voltage="154000;77000")]
    subs, _, rep = refresh(old, [], new, [], plants=[])
    assert [f["properties"]["name"] for f in subs] == ["甲", "乙", "丙", "丁", "新"]
    assert subs[0]["properties"]["voltage"] == "154000;77000"                      # いまもある: その場で新しい版に
    assert subs[1]["properties"]["osm_id"] == 20 and subs[1]["properties"]["_osm_replaces"] == "w2"    # 描き直し(約 55 m)
    assert subs[2]["properties"]["_osm_removed"] == "2026-12-21"                   # 消えた: 席は残し、組み立てが飛ばす
    assert subs[4]["properties"]["_added_by"] == "mark"                            # 新しい地物は末尾
    assert rep["layers"]["substations"]["regions"]["kansai"]["n"] == 5


def test_a_substation_retagged_as_a_plant_stays(refresh):
    subs, _, _ = refresh([sub(1, name="甲発電所")], [], [], [], plants=[sub(1, name="甲発電所")])
    assert subs[0]["properties"]["_osm_retagged"] == "plant" and "_osm_removed" not in subs[0]["properties"]


def test_lines_gone_from_osm_are_dropped_and_new_ones_are_added(refresh):
    _, lines, rep = refresh([], [line(1, name="甲線"), line(2, 0.1, name="乙線")], [], [line(3, 0.2, name="丙線"), line(1, name="甲線", circuits="2")])
    assert [(f["properties"]["osm_id"], f["properties"].get("circuits")) for f in lines] == [(1, "2"), (3, None)]
    assert rep["layers"]["lines"]["regions"]["kansai"]["removed"][0][:2] == [2, "乙線"]


def test_curated_values_survive_and_a_made_up_name_gives_way_to_the_real_one():
    made = sub(1, name="大阪市北区 変電所", _name_source="geocode", _display_name="表示名")
    got, changed = R.refreshed(made, sub(1, voltage="77000"))
    assert got["properties"]["name"] == "大阪市北区 変電所" and got["properties"]["_display_name"] == "表示名"   # OSM に名前が無ければ残す
    got, changed = R.refreshed(made, sub(1, name="梅田変電所"))
    p = got["properties"]
    assert (p["name"], p["_prev_name"], p["_display_name"]) == ("梅田変電所", "大阪市北区 変電所", "表示名") and "_name_source" not in p
    assert changed["name"] == ["大阪市北区 変電所", "梅田変電所"]


def test_50hz_equipment_outside_the_box_of_tokyo_belongs_to_tokyo():
    def at(lat, lon, **tags):
        f = line(1, **tags)
        f["geometry"]["coordinates"] = [[lon, lat], [lon + 0.02, lat]]
        return f
    assert R.border_region(at(36.75, 137.80, frequency="50")) == "tokyo"            # 長野の西の 50 Hz
    assert R.border_region(at(36.75, 137.80, operator="東京電力パワーグリッド")) == "tokyo"
    assert R.border_region(at(36.75, 137.80, frequency="60")) is None
    assert R.border_region(at(*OSAKA, frequency="50")) is None                      # 探す範囲の外
