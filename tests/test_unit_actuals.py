"""発電機の出力をユニット別の発電実績で置く直し(介入 #63)と、公表の名前の対応表の試験。"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter
from pathlib import Path

import pytest

from src.powerflow import unit_actuals as ua

ROOT = Path(__file__).resolve().parent.parent


def _pub(*units):
    """公表の 1 発電所の、その日の値。units = (燃料の組, MW) か (号機, 燃料の組, MW)。"""
    rows = {u[0] if len(u) == 3 else f"{i + 1}号機": (u[-2], [float(u[-1])] * 24) for i, u in enumerate(units)}
    return {"mw": [sum(v[0] for _f, v in rows.values())] * 24, "units": rows}


def test_norm_name_strips_owner_tail_and_unit_number():
    assert ua.norm_name("苫東厚真発電所") == ua.norm_name("苫東厚真火力発電所") == "苫東厚真"
    assert ua.norm_name("電源開発橘湾火力発電所") == "橘湾"
    assert ua.norm_name("東北電力原町火力発電所１号機") == "原町"
    assert ua.norm_name("玄海原子力発電所") == "玄海"
    assert ua.norm_name("発電所") == "発電所"          # 語尾だけの名前は空にしない
    # 号機・系列・軸の印と、区域の括弧書き
    assert ua.norm_name("姉崎火力発電所新２号機") == ua.norm_name("姉崎火力発電所")
    assert ua.norm_name("袖ケ浦火力発電所３号機") == ua.norm_name("袖ヶ浦火力発電所")
    assert ua.norm_name("電源開発田子倉発電所(東北)") == "田子倉"
    assert ua.norm_name("大崎発電所第１号１軸") == "大崎"
    assert ua.norm_name("牧港GT2号") == "牧港"
    assert ua.norm_name("新小野田発電所第１号機") == "新小野田"      # 名前の頭の「新」は落とさない


def _csv(tmp_path, rows):
    hdr = ["発電所コード", "エリア", "発電所名", "ユニット名", "発電方式・燃種", "対象日"]
    slots = []
    for h in range(24):
        slots += [f"{h:02d}:30[kWh]", f"{h + 1:02d}:00[kWh]"]
    hdr += slots + ["日量[kWh]"]
    lines = [",".join(hdr)]
    for area, plant, unit, fuel, day, kwh in rows:
        lines.append(",".join(["1", area, plant, unit, fuel, day] + [str(kwh)] * 48 + [str(kwh * 48)]))
    p = tmp_path / "hks_20261109_20261109.csv"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return p


def test_load_day_sums_units_and_converts_kwh_to_mw(tmp_path):
    p = _csv(tmp_path, [("東北", "原町火力発電所", "１号機", "火力（石炭）", "2026/11/09", 250000),
                        ("東北", "原町火力発電所", "２号機", "火力（石炭）", "2026/11/09", 150000),
                        ("東北", "原町火力発電所", "１号機", "火力（石炭）", "2026/11/08", 999999)])
    got = ua.load_day([p], dt.date(2026, 11, 9))
    rec = got[("tohoku", "原町火力発電所")]
    assert {u: f for u, (f, _mw) in rec["units"].items()} == {"１号機": "coal", "２号機": "coal"}
    assert rec["mw"][0] == pytest.approx(800.0)        # 30 分で 25 万 kWh = 500 MW、15 万 kWh = 300 MW
    assert rec["units"]["２号機"][1][23] == pytest.approx(300.0)
    assert len(rec["mw"]) == 24


def test_fuel_belongs_to_the_unit(tmp_path):
    """1 つの発電所名に、燃料の違う号機が並ぶことがある(富山新港: 石炭・ガス・石油)。公表が空欄なら None。"""
    p = _csv(tmp_path, [("北陸", "新港火力発電所", "1号機", "火力（石炭）", "2026/11/09", 100000),
                        ("北陸", "新港火力発電所", "ＬＮＧ1号機", "火力（ガス）", "2026/11/09", 200000),
                        ("北陸", "製鉄所の発電所", "単独", "", "2026/11/09", 5000)])
    got = ua.load_day([p], dt.date(2026, 11, 9))
    assert {u: f for u, (f, _mw) in got["hokuriku", "新港火力発電所"]["units"].items()} == {"1号機": "coal", "ＬＮＧ1号機": "gas"}
    assert got["hokuriku", "製鉄所の発電所"]["units"]["単独"][0] is None


def _net():
    pp = pytest.importorskip("pandapower")
    net = pp.create_empty_network()
    b = [pp.create_bus(net, vn_kv=275.0, name=f"b{i}", zone="tohoku") for i in range(2)]
    pp.create_line_from_parameters(net, b[0], b[1], length_km=10, r_ohm_per_km=0.01, x_ohm_per_km=0.3,
                                   c_nf_per_km=10, max_i_ka=2)
    pp.create_load(net, b[1], p_mw=1000.0)
    g = {"原町": pp.create_gen(net, b[0], p_mw=400.0, max_p_mw=2000.0, type="coal", name="原町火力発電所"),
         "東新潟": pp.create_gen(net, b[0], p_mw=400.0, max_p_mw=4000.0, type="gas", name="東新潟火力発電所"),
         "小さい": pp.create_gen(net, b[1], p_mw=200.0, max_p_mw=500.0, type="hydro", name="どこかの水力発電所")}
    net.gen["zone_src"] = ""
    pp.create_ext_grid(net, b[1])
    return net, g


def test_match_by_name_and_refuses_ambiguous_containment():
    net, g = _net()
    plants = {("tohoku", "東北電力原町火力発電所１号機"): _pub(("coal", 900)),
              ("tohoku", "新潟火力発電所"): _pub(("gas", 100)),
              ("tohoku", "東新潟発電所"): _pub(("gas", 3000)),
              ("kansai", "原町火力発電所"): _pub(("coal", 1))}
    pins, led = ua.match_plants(net, plants, "east")
    assert pins[("tohoku", "東北電力原町火力発電所１号機")] == [g["原町"]]
    assert pins[("tohoku", "東新潟発電所")] == [g["東新潟"]]
    # 「新潟」は「東新潟」に含まれるが、東新潟は別の発電所の名前そのものなので結ばない
    assert ("tohoku", "新潟火力発電所") not in pins
    assert ("kansai", "原町火力発電所") not in pins            # 区域の島が違う
    how = {m["hks"]: (m["how"], m["why"]) for m in led}
    assert how == {"東北電力原町火力発電所１号機": ("full", None), "東新潟発電所": ("exact", None),
                   "新潟火力発電所": (None, "名前の合う発電所が無い")}


def test_table_wins_over_names():
    """対応表は番号で結ぶ。名前が別の発電所と同じでも、書いてある番号の発電所に付く。"""
    net, g = _net()
    net.gen["plant_id"] = ["w1", "w2", "w3"]
    plants = {("tohoku", "原町火力発電所"): _pub(("coal", 50)), ("tohoku", "東新潟火力発電所"): _pub(("other", 70)),
              ("tohoku", "釧路火力発電所"): _pub(("coal", 10))}
    table = [{"zone": "tohoku", "plant": "w3", "model": "どこかの水力発電所", "hks": ["原町火力発電所"]},
             {"zone": "tohoku", "plant": [], "hks": ["東新潟火力発電所"], "note": "層に無い"},
             {"zone": "tohoku", "plant": "w9", "model": "休止中の発電所", "hks": "釧路火力発電所"}]
    pins, led = ua.match_plants(net, plants, "east", table)
    assert pins == {("tohoku", "原町火力発電所"): [g["小さい"]]}
    assert {m["hks"]: (m["how"], m["model"], m["why"]) for m in led} == {
        "原町火力発電所": ("table", ["どこかの水力発電所"], None),
        "東新潟火力発電所": (None, None, "対応表で、層に無いと確かめた"),       # 同じ名前の発電所があっても、名前では結ばない
        "釧路火力発電所": (None, None, "対応表の発電所が、この網に無い")}


def test_table_falls_back_to_the_name_when_the_number_changed():
    """OSM の番号が変わっても、同じ名前・同じ区域の発電機があれば結ぶ。"""
    net, g = _net()
    net.gen["plant_id"] = ["w1", "w2", "w3"]
    row = {"zone": "tohoku", "plant": "w999", "model": "原町火力発電所", "hks": ["古い名前の発電所"]}
    pins, led = ua.match_plants(net, {("tohoku", "古い名前の発電所"): _pub(("coal", 50))}, "east", [row])
    assert pins == {("tohoku", "古い名前の発電所"): [g["原町"]]} and led[0]["how"] == "table"


def test_units_of_one_published_plant_can_be_two_sites():
    net, g = _net()
    net.gen["plant_id"] = ["w1", "w2", "w3"]
    plants = {("tohoku", "神戸発電所"): _pub(("１号機", "coal", 500), ("3号機", "coal", 600), ("9号機", "coal", 1))}
    row = {"zone": "tohoku", "units": {"１号機": "w1", "3号機": "w2"}, "model": "原町火力発電所", "hks": ["神戸発電所"]}
    pins, _led = ua.match_plants(net, plants, "east", [row])
    assert pins == {("tohoku", "神戸発電所", "１号機"): [g["原町"]], ("tohoku", "神戸発電所", "3号機"): [g["東新潟"]]}
    at = ua.pinned_at(net, pins, plants, 0)
    assert at == {g["原町"]: (500.0, {"coal": 500.0}), g["東新潟"]: (600.0, {"coal": 600.0})}


def test_plant_that_feeds_the_other_island():
    """公表のエリアと違う同期島につながる発電所(JERA の上越火力)は、つながる側の島だけで結ぶ。"""
    net, g = _net()
    net.gen["plant_id"] = ["w1", "w2", "w3"]
    plants = {("tohoku", "上越火力発電所"): _pub(("gas", 1000))}
    row = {"zone": "tohoku", "plant": "w2", "model": "東新潟火力発電所", "hks": ["上越火力発電所"], "island": "west"}
    assert ua.match_plants(net, plants, "east", [row]) == ({}, [])
    assert ua.match_plants(net, plants, "west", [row])[0] == {("tohoku", "上越火力発電所"): [g["東新潟"]]}


def test_apply_pins_and_rebalance_rest_of_zone():
    net, g = _net()
    plants = {("tohoku", "原町火力発電所"): _pub(("coal", 1500), ("coal", 1000))}
    pins, _ = ua.match_plants(net, plants, "east")
    pinned = ua.pinned_at(net, pins, plants, 3)
    assert pinned == {g["原町"]: (2500.0, {"coal": 2500.0})}
    rec = ua.apply_pins(net, pinned)
    assert net.gen.at[g["原町"], "p_mw"] == 2500.0
    assert rec["raised_cap_mw"] == pytest.approx(500.0)          # 容量 2,000 を超えた分は容量を引き上げて載せる
    rb = ua.rebalance_unpinned(net, "tohoku", pinned)
    # 観測の合計が需要(1,000)を超える区域では、残りの発電機は 0。区域は 1,500 を送る
    assert rb["rest_mw"] == 0.0
    assert net.gen.at[g["東新潟"], "p_mw"] == 0.0 and net.gen.at[g["小さい"], "p_mw"] == 0.0


def test_fuel_of_a_pin_follows_the_unit():
    """燃料の組は号機のもの。「その他」はガスの組、空欄はモデルの種別、バイオマスの発電所の「その他」はバイオマス。"""
    net, g = _net()
    net.gen["plant_id"] = ["w1", "w2", "w3"]
    net.gen.loc[g["小さい"], "type"] = "biomass"
    plants = {("tohoku", "新港"): _pub(("1号機", "coal", 100), ("LNG1号機", "gas", 200), ("2号機", None, 30), ("ガス", "other", 7)),
              ("tohoku", "木の発電所"): _pub(("other", 50))}
    table = [{"zone": "tohoku", "plant": "w1", "hks": ["新港"]}, {"zone": "tohoku", "plant": "w3", "hks": ["木の発電所"]}]
    pins, _ = ua.match_plants(net, plants, "east", table)
    at = ua.pinned_at(net, pins, plants, 0)
    assert at[g["原町"]] == (337.0, {"coal": 130.0, "gas": 207.0})
    assert at[g["小さい"]] == (50.0, {"biomass": 50.0})


def test_rebalance_covers_what_the_zone_sends_out_and_keeps_solar_off_at_night():
    """東京へ送る東北では、残りの発電機が「需要 + 送る量 − 観測」を受け持つ(前は送る量を見ず、残りが 0 になっていた)。"""
    net, g = _net()
    pinned = {g["原町"]: (1500.0, {"coal": 1500.0})}
    ua.apply_pins(net, pinned)
    assert ua.rebalance_unpinned(net, "tohoku", pinned)["rest_mw"] == 0.0
    rec = ua.rebalance_unpinned(net, "tohoku", pinned, export_mw=1400.0)
    assert (rec["export_mw"], rec["rest_mw"]) == (1400.0, 900.0)
    assert net.gen.at[g["東新潟"], "p_mw"] == pytest.approx(900.0 * 4000 / 4500)
    assert net.gen["p_mw"].sum() == pytest.approx(2400.0)
    net.gen.loc[g["小さい"], "type"] = "solar"                   # 夜の太陽光は 0 のまま、残りが全部を受け持つ
    ua.rebalance_unpinned(net, "tohoku", pinned, export_mw=1400.0, off=("solar",))
    assert net.gen.at[g["小さい"], "p_mw"] == 0.0 and net.gen.at[g["東新潟"], "p_mw"] == pytest.approx(900.0)


def test_rebalance_shares_remaining_load_by_capacity():
    net, g = _net()
    pinned = {g["原町"]: (100.0, {"coal": 100.0})}
    ua.apply_pins(net, pinned)
    ua.rebalance_unpinned(net, "tohoku", pinned)
    assert net.gen.at[g["東新潟"], "p_mw"] == pytest.approx(900.0 * 4000 / 4500)
    assert net.gen.at[g["小さい"], "p_mw"] == pytest.approx(900.0 * 500 / 4500)


def test_fuel_actuals_leave_room_for_pinned_units():
    """燃料別の実績から、ユニット別の実績で置く発電機の分を引いた残りを、ほかの発電機へ配る。"""
    from scripts import export_day_flows as edf
    net, g = _net()
    pp = pytest.importorskip("pandapower")
    g["石炭2"] = pp.create_gen(net, 0, p_mw=0.0, max_p_mw=1000.0, type="coal", name="別の石炭")
    fm = {"tohoku": {"fuels": {"demand": [1000.0] * 24, "coal": [1500.0] * 24, "lng": [300.0] * 24}}}
    pinned = {g["原町"]: (1200.0, {"coal": 1200.0})}
    led = edf.apply_fuel_actuals(net, fm, 5, island="east", pinned=pinned)
    ua.apply_pins(net, pinned)
    assert net.gen.at[g["原町"], "p_mw"] == 1200.0
    assert net.gen.at[g["石炭2"], "p_mw"] == pytest.approx(300.0)      # 石炭の実績 1,500 − 観測 1,200
    assert net.gen.at[g["東新潟"], "p_mw"] == pytest.approx(300.0)
    assert led["tohoku"]["unit_pinned_mw"] == pytest.approx(1200.0)
    assert led["tohoku"]["unit_over_fuel_mw"] == 0.0


def test_fuel_actuals_subtract_each_unit_from_its_own_fuel():
    """石炭とガスの号機がある発電所の分は、石炭の実績とガスの実績から、号機ごとに引く。"""
    from scripts import export_day_flows as edf
    net, g = _net()
    pp = pytest.importorskip("pandapower")
    g["石炭2"] = pp.create_gen(net, 0, p_mw=0.0, max_p_mw=1000.0, type="coal", name="別の石炭")
    fm = {"tohoku": {"fuels": {"demand": [1000.0] * 24, "coal": [900.0] * 24, "lng": [800.0] * 24}}}
    pinned = {g["原町"]: (1000.0, {"coal": 700.0, "gas": 300.0})}
    led = edf.apply_fuel_actuals(net, fm, 5, island="east", pinned=pinned)
    assert net.gen.at[g["石炭2"], "p_mw"] == pytest.approx(200.0)      # 900 − 700
    assert net.gen.at[g["東新潟"], "p_mw"] == pytest.approx(500.0)     # 800 − 300
    assert led["tohoku"]["unit_pinned_mw"] == pytest.approx(1000.0)


def test_fuel_actuals_unchanged_without_pins():
    from scripts import export_day_flows as edf
    net, g = _net()
    fm = {"tohoku": {"fuels": {"demand": [1000.0] * 24, "coal": [1500.0] * 24, "lng": [300.0] * 24}}}
    led = edf.apply_fuel_actuals(net, fm, 5, island="east")
    assert net.gen.at[g["原町"], "p_mw"] == pytest.approx(1500.0)
    assert "unit_pinned_mw" not in led["tohoku"]


def test_zone_closure_skips_pinned_units_when_others_run():
    from src.powerflow import zone_closure as zc
    net, g = _net()                       # 発電 1,000・需要 1,000 → 域外へ 0
    led = zc.close_zone_balance(net, {"tohoku": 300.0}, island="east", exclude={g["原町"]})
    assert net.gen.at[g["原町"], "p_mw"] == 400.0                    # 観測で決まっている発電機は動かさない
    assert led["tohoku"]["moved_mw"] == pytest.approx(300.0)
    assert net.gen.at[g["東新潟"], "p_mw"] + net.gen.at[g["小さい"], "p_mw"] == pytest.approx(900.0)


def test_contains_needs_long_name_compatible_fuel_and_plausible_capacity():
    pp = pytest.importorskip("pandapower")
    net, g = _net()
    g["所内"] = pp.create_gen(net, 0, p_mw=1.0, max_p_mw=5.0, type="hydro", name="奥美濃所内水力発電所")
    g["太陽光"] = pp.create_gen(net, 0, p_mw=1.0, max_p_mw=2.0, type="solar", name="山川入船町指宿市発電所")
    g["酒田"] = pp.create_gen(net, 0, p_mw=1.0, max_p_mw=700.0, type="coal", name="酒田臨海火力発電所")
    plants = {("tohoku", "奥美濃発電所"): _pub(("hydro", 1200)),     # 容量 5 の所内水力には結ばない
              ("tohoku", "船町発電所"): _pub(("gas", 10)),            # 2 字の「含む」は使わない
              ("tohoku", "入船町発電所"): _pub(("gas", 1)),           # 燃料が食い違う
              ("tohoku", "酒田臨海"): _pub(("coal", 600))}
    pins, led = ua.match_plants(net, plants, "east")
    assert set(pins) == {("tohoku", "酒田臨海")}
    assert pins[("tohoku", "酒田臨海")] == [g["酒田"]]


def test_hks_dir_follows_env(tmp_path, monkeypatch):
    """毎時の処理は本体のチェックアウトの置き場を AJG_HKS_DIR で渡す(作業ツリーの data/external には無い)。"""
    monkeypatch.delenv("AJG_HKS_DIR", raising=False)
    assert ua.hks_dir(tmp_path) == tmp_path / "data" / "external" / "occto" / "hks"
    d = tmp_path / "store" / "hks"
    d.mkdir(parents=True)
    (d / "hks_20261101_20261103.csv").write_text("x", encoding="utf-8")
    monkeypatch.setenv("AJG_HKS_DIR", str(d))
    assert [p.name for p in ua.find_files(tmp_path)] == ["hks_20261101_20261103.csv"]


def test_two_published_plants_do_not_overfill_one_generator():
    """同じ名前にそろう 2 つの公表の発電所が、1 つの発電機に重なって載らない(容量の 1.25 倍まで)。"""
    net, g = _net()
    plants = {("tohoku", "原町火力発電所"): _pub(("coal", 1900)), ("tohoku", "原町発電所"): _pub(("coal", 1500))}
    pins, led = ua.match_plants(net, plants, "east")
    assert pins == {("tohoku", "原町火力発電所"): [g["原町"]]}


# ── 対応表(config/hks_plant_aliases.yaml)

REGIONS = ("hokkaido", "tohoku", "tokyo", "chubu", "hokuriku", "kansai", "chugoku", "shikoku", "kyushu", "okinawa")
FUEL = {"原子力": "nuclear", "石炭": "coal", "ガス": "gas", "石油": "oil", "水力": "hydro", "その他": "other"}
#: 公表の燃種と層の燃料が違ってよいもの(どちらも出典があり、混焼・転換で書き方が分かれる)
MIXED = {"苫小牧発電所", "響灘火力発電所", "防府バイオマス発電所", "トクヤマ東発電所第3号発電所"}


@pytest.fixture(scope="module")
def layer():
    """発電所の番号 → その番号の地物の (地域, 属性)。"""
    from src.powerflow import plant_terminals as pt
    out: dict = {}
    for region in REGIONS:
        for f in json.loads((ROOT / "data" / f"{region}_plants.geojson").read_text(encoding="utf-8"))["features"]:
            lon, lat = f["geometry"]["coordinates"][:2]
            out.setdefault(pt.plant_site(f["properties"], lat, lon), []).append((region, f["properties"]))
    return out


@pytest.fixture(scope="module")
def table():
    return ua.load_table()


def test_every_row_of_the_table_points_at_a_plant_of_the_layer(table, layer):
    assert len(table) >= 190
    for row in table:
        assert set(row) <= {"zone", "plant", "units", "model", "fuel", "hks", "island", "sure", "note"}, row
        assert row["zone"] in REGIONS and row["hks"] and row.get("sure") in (None, "もっともらしい"), row
        ids = ua._ids(row)
        if not ids:                                      # 層に無い
            assert row["plant"] == [] and "層に無い" in row["note"] and not row.get("model"), row
            continue
        for i in ids:
            assert i in layer, row
        assert row["model"] in {p.get("name") for i in ids for _r, p in layer[i]}, row


def test_fuels_of_the_table_agree_with_the_layer(table, layer):
    """公表の燃種のどれかが、層の燃料と同じ。違ったままだと、燃料別の実績の残りの計算で、別の燃料から引いてしまう。"""
    odd = set()
    for row in table:
        if not row.get("fuel") or row["fuel"] == ["その他"]:
            continue
        for i in ua._ids(row):
            fuels = {p.get("fuel_type") for _r, p in layer[i]}
            if not fuels & {FUEL[x] for x in row["fuel"]}:
                odd |= set(ua.published_names(row))
    assert odd == MIXED, odd ^ MIXED


def test_no_published_name_is_written_twice(table):
    """同じ名前が 2 つの行に無い(全角・半角と空白だけが違う書き方は、同じ行に並べてよい)。"""
    n = Counter((row["zone"], name) for row in table for name in {ua.plain(x) for x in ua.published_names(row)})
    assert len(n) >= 280 and max(n.values()) == 1, [k for k, v in n.items() if v > 1]


def test_row_whose_area_differs_from_the_model_says_so(table, layer):
    """層の grid_area(計上エリア)か、つながる島が、公表のエリアと違う行には、わけを書く。"""
    n = 0
    for row in table:
        area = {p.get("grid_area") for i in ua._ids(row) for _r, p in layer[i]} - {None, row["zone"]}
        if area or row.get("island"):
            n += 1
            assert row.get("note"), row
    assert n >= 7                                        # 電源開発の水力 6 か所と、JERA の上越火力


def test_table_carries_no_published_values():
    """公表の実績は再配布しない資料なので、表には名前だけを書く。"""
    text = "\n".join(x for x in ua.TABLE_PATH.read_text(encoding="utf-8").splitlines() if not x.startswith("#"))
    assert not re.search(r"\d\s*(MW|kW|万\s*kW)", text)


@pytest.mark.parametrize("zone, hks, plant", [
    ("tokyo", "鹿島火力発電所７号系列１軸", "w300345952"),              # JERA
    ("tokyo", "鹿島火力発電所", "w754317488"),                         # 同じ名前でも、号機の付かないほうは製鉄所の中の鹿島パワー
    ("tokyo", "鹿島共同発電所", "w912485878"),
    ("tokyo", "姉崎火力発電所新１号機", "w1170405848"),
    ("tokyo", "姉崎火力発電所５号機", None),                            # 建て替え前の号機。新姉崎に載せない
    ("tokyo", "川崎火力発電所１号系列１軸", "w605327354"),              # JR 東日本の川崎火力ではない
    ("tohoku", "上越火力発電所", "w618344823"), ("tohoku", "東北電力上越火力発電所１号機", "agj:p:東北電力 上越火力発電所"),
    ("tohoku", "勿来発電所", "r12893891"),                             # 隣の勿来 IGCC ではない
    ("chugoku", "大崎発電所第１号１軸", "w605420890"), ("kyushu", "松浦発電所", "w216798219"),
    ("kyushu", "電源開発松浦火力発電所", "w216798224"), ("kansai", "大河内発電所", "n1210028216")])
def test_plants_that_share_a_name(table, zone, hks, plant):
    row = [r for r in table if r["zone"] == zone and ua.plain(hks) in map(ua.plain, ua.published_names(r))]
    assert len(row) == 1 and ua._ids(row[0]) == ([plant] if plant else [])


def test_other_readers_get_the_name_of_the_generator(table):
    """番号を持たない読み手(ajg-lfc)に渡す形 {(区域, 公表の名前): 発電機の名前}。"""
    names = ua.load_aliases(ua.TABLE_PATH)
    assert names["tokyo", "東海第二発電所"] == "東海第二発電所" and names["tohoku", "勿来発電所"] == "勿来発電所"
    assert ("tokyo", "鹿島発電所") not in names              # 層に無い
    assert len(names) == sum(len(ua.published_names(r)) for r in table if r.get("model"))


def test_mark_of_the_table_ignores_the_notes(tmp_path):
    """説明を書き直しても、日別断面は計算し直しにならない。結ぶ相手が変われば印も変わる。"""
    a = tmp_path / "a.yaml"
    a.write_text('aliases:\n  - {zone: tokyo, plant: "w1", model: "甲", hks: ["あ"], note: "x"}\n', encoding="utf-8")
    one = ua.table_tag(a)
    a.write_text('aliases:\n  - {zone: tokyo, plant: "w1", model: "乙", hks: ["あ"], note: "y"}\n', encoding="utf-8")
    assert ua.table_tag(a) == one
    a.write_text('aliases:\n  - {zone: tokyo, plant: "w2", model: "乙", hks: ["あ"], note: "y"}\n', encoding="utf-8")
    assert ua.table_tag(a) != one
