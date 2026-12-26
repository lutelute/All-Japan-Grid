"""発電所の層の作り直し(scripts/refresh_plant_layer.py)と、出典の出力を同名の別の発電所に当てない決まり(2026-12-23)。"""
import copy
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import apply_capacity_sources as acs  # noqa: E402
import refresh_plant_layer as rpl  # noqa: E402

KM = 1 / 110.95                    # 1 km あたりの緯度
AICHI, SAITAMA = (35.0, 137.1), (35.95, 139.4)
SOLAR = {"power": "plant", "plant:source": "solar"}


def _osm(plants, generators=None, places=None):
    def pack(d):
        return {k: {"tags": dict(t), "at": list(at)} for k, (at, t) in (d or {}).items()}
    return {"meta": {"source": "test.osm.pbf", "osm_timestamp": "2026-12-21T21:22:51Z", "copyright": "OSM"},
            "plants": pack(plants), "generators": pack(generators), "places": places or {}}


def _feat(at, **props):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [at[1], at[0]]}, "properties": props}


def _files(**by_region):
    return {r: {"type": "FeatureCollection", "features": by_region.get(r, [])} for r in rpl.REGIONS}


def _apply(osm, files, fixes=(), records=()):
    return rpl.apply(osm, files, list(fixes), "mark", records=list(records))


def _props(files, region, i=0):
    return files[region]["features"][i]["properties"]


def _fix(plant, **values):
    return {"plant": plant, "source": "audit_fix", "source_url": "https://example.org/a", "quote": "出力 7,000 kW", **values}


def _record(key, name, value, **extra):
    return {"plant_key": key, "name": name, "field": "capacity_mw", "value": value, "unit": "MW", "source_type": "official",
            "source_url": "https://example.org/b", "source_title": "会社のページ", "quote": f"{value} MW",
            "retrieved_at": "2026-12-23", "confidence": "high", "collected_by": "test", **extra}


# ── P03 の写しを外し、OSM の値を取り直す ──────────────────────────────────
def test_copied_values_are_replaced_by_osm_values():
    """最寄りの火力の 600 MW と会社名が写っていた太陽光。OSM の 2 MW に戻り、写しの印も消える。"""
    f = _feat(AICHI, osm_id=1, osm_type="way", name="甲太陽光発電所", fuel_type="solar", operator="中部電力",
              capacity_mw=600.0, _enriched_by="p03", _p03_distance_km=1.4)
    files = _files(chubu=[f])
    _apply(_osm({"w1": (AICHI, {**SOLAR, "name": "甲太陽光発電所", "plant:output:electricity": "2 MW"})}), files)
    p = _props(files, "chubu")
    assert (p["capacity_mw"], p["operator"], p["fuel_type"]) == (2.0, "", "solar")
    assert "_p03_distance_km" not in p and p.get("_enriched_by") != "p03"


def test_copied_values_are_dropped_from_a_plant_missing_in_osm():
    f = _feat(AICHI, osm_id=9, osm_type="way", name="写しの名前", fuel_type="solar", operator="中部電力",
              capacity_mw=600.0, _enriched_by="p03", _p03_distance_km=1.4)
    files = _files(chubu=[f])
    _apply(_osm({}), files)
    p = _props(files, "chubu")
    assert (p["name"], p["operator"], p["capacity_mw"]) == ("", "", None)
    assert p["_osm_removed"] == "2026-12-21"            # 消さずに印を付けて残す(並び順と番号を守る)


def test_sentinel_capacity_becomes_unknown():
    files = _files(chubu=[_feat(AICHI, osm_id=1, osm_type="way", name="甲", fuel_type="hydro", capacity_mw=-1.0)])
    _apply(_osm({"w1": (AICHI, {"power": "plant", "plant:source": "hydro", "name": "甲"})}), files)
    assert _props(files, "chubu")["capacity_mw"] is None


# ── 並び順・座標・繰り返し ─────────────────────────────────────────────────
def test_order_and_coordinates_are_kept_and_new_plants_go_last():
    """UC の発電機の id はファイルの中の番号なので、いまある地物は動かさない。新しい発電所は領土の地域の末尾に 1 回だけ足す。"""
    a, b = (35.0, 137.1), (35.1, 137.2)
    files = _files(chubu=[_feat(b, osm_id=2, osm_type="way", name="乙"), _feat(a, osm_id=1, osm_type="way", name="甲")])
    osm = _osm({"w1": ((a[0] + 0.0002, a[1]), {**SOLAR, "name": "甲"}), "w2": (b, {**SOLAR, "name": "乙"}),
                "w3": (SAITAMA, {**SOLAR, "name": "丙"})})
    rep = _apply(osm, files)
    assert [f["properties"]["name"] for f in files["chubu"]["features"]] == ["乙", "甲"]
    assert files["chubu"]["features"][1]["geometry"]["coordinates"] == [a[1], a[0]]      # OSM の中心が少し動いても座標は変えない
    assert [f["properties"]["name"] for f in files["tokyo"]["features"]] == ["丙"]
    assert _props(files, "tokyo")["_added_by"] == "mark" and rep["features"]["chubu"] == 2


def test_running_again_changes_nothing():
    files = _files(chubu=[_feat(AICHI, osm_id=1, osm_type="way", name="甲", operator="写し", _enriched_by="p03"),
                          _feat((35.3, 137.1), osm_id=8, osm_type="way", name="消えた所", fuel_type="solar")])
    osm = _osm({"w1": (AICHI, {**SOLAR, "name": "新しい甲"}), "w3": (SAITAMA, SOLAR)}, places={"w3": "川越市的場"})
    fixes = [_fix("w1", capacity_mw=7.0), _fix("agj:p:丁発電所", add=True, at=list(SAITAMA), name="丁発電所", fuel_type="hydro")]
    _apply(osm, files, fixes)
    once = copy.deepcopy(files)
    _apply(osm, files, fixes)
    assert files == once
    assert _props(files, "tokyo")["name"] == "川越市的場太陽光発電所"      # 名前の無いものは市町村・町の名前から


def test_old_osm_name_is_remembered():
    files = _files(chubu=[_feat(AICHI, osm_id=1, osm_type="way", name="旧い名前", fuel_type="hydro")])
    _apply(_osm({"w1": (AICHI, {"power": "plant", "plant:source": "hydro", "name": "新しい名前"})}), files)
    p = _props(files, "chubu")
    assert (p["name"], p["_prev_name"]) == ("新しい名前", "旧い名前")


# ── 番号と席 ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("fuel,km,given", [("solar", 0.03, True), ("solar", 0.09, False), ("wind", 0.03, False)])
def test_feature_without_a_number_takes_the_number_of_the_same_site(fuel, km, given):
    at = (33.0, 130.8)
    files = _files(kyushu=[_feat(at, name="甲", fuel_type=fuel)])
    _apply(_osm({"w5": ((at[0] + km * KM, at[1]), {**SOLAR, "name": "甲"})}), files)
    assert (_props(files, "kyushu").get("osm_id") == 5) is given


def test_vanished_plant_gives_its_seat_to_the_redrawn_one():
    files = _files(chubu=[_feat(AICHI, osm_id=1, osm_type="node", name="甲", fuel_type="hydro")])
    new = ((AICHI[0] + 0.1 * KM, AICHI[1]), {"power": "plant", "plant:source": "hydro", "name": "甲"})
    _apply(_osm({"w7": new}), files)
    p = _props(files, "chubu")
    assert (p["osm_type"], p["osm_id"], p["_osm_replaces"]) == ("way", 7, "n1")
    assert len(files["chubu"]["features"]) == 1 and "_osm_removed" not in p


# ── 台帳 ───────────────────────────────────────────────────────────────────
def test_ledger_value_wins_and_leaves_its_source():
    files = _files(chubu=[_feat(AICHI, osm_id=1, osm_type="way", name="甲", fuel_type="hydro")])
    rep = _apply(_osm({"w1": (AICHI, {"power": "plant", "plant:source": "hydro", "name": "甲", "plant:output:electricity": "7 kW"})}),
                 files, [_fix("w1", capacity_mw=7.0)])
    p = _props(files, "chubu")
    assert (p["capacity_mw"], p["_src:capacity_mw"], p["_srcurl:capacity_mw"]) == (7.0, "audit_fix", "https://example.org/a")
    row, = rpl.db_rows(files, rep)
    assert (row["feature_key"], row["field"], row["value"], row["source"]) == ("w1", "capacity_mw", 7.0, "audit_fix")
    assert "7,000 kW" in row["quote"]


@pytest.mark.parametrize("fixes,word", [
    ([{"plant": "w1", "source": "manual", "capacity_mw": 1.0}], "根拠"),
    ([{"plant": "w1", "source": "audit_fix", "quote": "…", "capacity_mw": 1.0}], "URL"),
    ([_fix("w1", capacity_mw=1.0), _fix("w1", capacity_mw=2.0)], "2 通り"),
    ([_fix("w404", capacity_mw=1.0)], "層にも OSM にも無い")])
def test_broken_ledger_stops_the_run(fixes, word):
    files = _files(chubu=[_feat(AICHI, osm_id=1, osm_type="way", name="甲", fuel_type="hydro")])
    with pytest.raises(SystemExit, match=word):
        _apply(_osm({"w1": (AICHI, {"power": "plant", "plant:source": "hydro", "name": "甲"})}), files, fixes)


def test_two_ledgers_must_agree_on_the_output():
    osm = _osm({"w1": (AICHI, {"power": "plant", "plant:source": "hydro", "name": "甲発電所"})})
    src = [_record(f"plant:甲発電所:{AICHI[0]},{AICHI[1]}", "甲発電所", 100.0)]
    files = _files(chubu=[_feat(AICHI, osm_id=1, osm_type="way", name="甲発電所", fuel_type="hydro")])
    _apply(osm, files, [_fix("w1", capacity_mw=100.4)], src)          # 1% までは丸めの違い
    with pytest.raises(SystemExit, match="出典の台帳で違う"):
        _apply(osm, files, [_fix("w1", capacity_mw=120.0)], src)


@pytest.mark.parametrize("text, fuels", [
    ("石炭 65万kW×2基", {"coal"}), ("LNGコンバインドサイクル", {"gas"}), ("ＬＮＧ・重原油", {"gas", "oil"}),
    ("鹿島石油化学コンビナートの共同火力", set()), ("最大出力 1,000 kW", set()), ("石油火力(重油・原油)", {"oil"})])
def test_fuel_words_in_a_quote(text, fuels):
    assert rpl.quoted_fuels(text) == fuels


def test_output_after_a_rebuild_needs_the_new_fuel():
    """石油火力を石炭に建て替えた所で、出力だけを台帳に入れると止まる。燃料の行を足せば通る。OSM の燃料が不明なら止めない。"""
    osm = _osm({"w1": (AICHI, {"power": "plant", "plant:source": "oil", "name": "甲火力発電所"})})
    new = dict(_fix("w1", capacity_mw=1070.0), quote="5号機 石炭 107万kW")
    src = [_record(f"plant:甲火力発電所:{AICHI[0]},{AICHI[1]}", "甲火力発電所", 1070.0, quote="107万kW", note="石炭")]
    files = lambda fuel: _files(chubu=[_feat(AICHI, osm_id=1, osm_type="way", name="甲火力発電所", fuel_type=fuel)])    # noqa: E731
    for fixes, records in (([new], []), ([], src)):
        with pytest.raises(SystemExit, match="層は oil、根拠は coal"):
            _apply(osm, files("oil"), fixes, records)
    done = files("oil")
    _apply(osm, done, [new, _fix("w1", fuel_type="coal")])
    assert (_props(done, "chubu")["fuel_type"], _props(done, "chubu")["capacity_mw"]) == ("coal", 1070.0)
    _apply(_osm({"w1": (AICHI, {"power": "plant", "name": "甲"})}), files("unknown"), [new])


def test_sourced_output_reaches_every_copy_and_zero_means_closed():
    """同じ地物が 2 つの地域のファイルにあるときは同じ値。出典の 0 は「運転していない」。"""
    a, b = (35.35, 138.95), (35.0, 137.1)
    osm = _osm({"w1": (a, {"power": "plant", "plant:source": "gas", "name": "甲火力発電所"}),
                "w2": (b, {"power": "plant", "plant:source": "oil", "name": "乙火力発電所"})})
    files = _files(tokyo=[_feat(a, osm_id=1, osm_type="way", name="甲火力発電所", fuel_type="gas")],
                   chubu=[_feat(a, osm_id=1, osm_type="way", name="甲火力発電所", fuel_type="gas"),
                          _feat(b, osm_id=2, osm_type="way", name="乙火力発電所", fuel_type="oil")])
    _apply(osm, files, (), [_record(f"plant:甲火力発電所:{a[0]},{a[1]}", "甲火力発電所", 500.0),
                            _record(f"plant:乙火力発電所:{b[0]},{b[1]}", "乙火力発電所", 0.0)])
    assert _props(files, "tokyo")["capacity_mw"] == _props(files, "chubu")["capacity_mw"] == 500.0
    assert (_props(files, "chubu", 1)["capacity_mw"], _props(files, "chubu", 1)["service_state"]) == (0.0, "out_of_service")


def test_output_is_not_given_to_a_plant_of_the_same_name_far_away():
    """「大河内発電所」は兵庫(揚水 1,280 MW)と宮崎(12 MW)にある。"""
    hyogo, miyazaki = (35.12, 134.73), (32.3, 131.1)
    rec = _record(f"plant:大河内発電所:{hyogo[0]},{hyogo[1]}", "大河内発電所", 1280.0)
    assert acs.same_place(rec, _feat(hyogo)) and not acs.same_place(rec, _feat(miyazaki))
    assert acs.same_place({**rec, "plant_key": "plant:大河内発電所"}, _feat(miyazaki))      # 座標の無い行は判定しない
    tags = {"power": "plant", "plant:source": "hydro", "name": "大河内発電所"}
    files = _files(kansai=[_feat(hyogo, osm_id=1, osm_type="way", name="大河内発電所", fuel_type="hydro")],
                   kyushu=[_feat(miyazaki, osm_id=2, osm_type="way", name="大河内発電所", fuel_type="hydro")])
    _apply(_osm({"w1": (hyogo, tags), "w2": (miyazaki, tags)}), files, (), [rec])
    assert (_props(files, "kansai")["capacity_mw"], _props(files, "kyushu")["capacity_mw"]) == (1280.0, None)


# ── タグの読み方 ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("raw,mw", [("112 MW", 112.0), ("1,280 MW", 1280.0), ("990 kW", 0.99), ("1.2GW", 1200.0), ("250 kWp", 0.25),
                                    ("112", None), ("yes", None), ("", None), (None, None), ("0 MW", None)])
def test_output_needs_a_unit(raw, mw):
    assert rpl.capacity_of(raw) == mw


def test_fuel_is_read_from_source_then_method_then_name():
    assert rpl.fuel_of({"plant:source": "natural_gas;oil"}) == "gas"
    assert rpl.fuel_of({"plant:method": "water-pumped-storage"}) == "hydro"
    assert rpl.fuel_of({"name": "甲クリーンセンター"}) == "waste"
    assert rpl.fuel_of({"name": "甲"}) == "unknown"


def test_personal_name_is_not_published_as_the_operator_of_a_solar_plant():
    """小さな太陽光の運用者には個人の名前が書いてあることがある。会社や団体と分かるものだけを写す。"""
    assert rpl.osm_values({**SOLAR, "operator": "山田花子"})["operator"] == ""
    assert rpl.osm_values({**SOLAR, "operator": "甲エナジー株式会社"})["operator"] == "甲エナジー株式会社"
    assert rpl.osm_values({"power": "plant", "plant:source": "hydro", "operator": "黒部川電力"})["operator"] == "黒部川電力"


# ── 非商用の条件のデータ(P03)を配布する層に入れない ──────────────────────
def test_p03_is_not_part_of_the_enrichment_steps():
    from enrich_all import build_steps
    assert not any("p03" in s["script"] for s in build_steps())


def test_p03_needs_an_explicit_switch(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "AGJ_ALLOW_P03"}
    run = subprocess.run([sys.executable, "scripts/db/enrich.py", "--db", str(tmp_path / "t.db"), "--p03", "none.xml"],
                         cwd=ROOT, env={**env, "PYTHONPATH": ROOT}, capture_output=True, text=True)
    assert run.returncode != 0 and "非商用" in run.stderr
