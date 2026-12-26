"""日別断面の時刻の再利用(scripts/export_day_flows.py)の試験。

2026-11-10 に見つかった事故の再発防止: 当日に継ぎ足した時刻を、燃料別の実績があとから出ても
再利用していたので、公開中の断面は実績が当たらない時刻が混ざっていた。
"""
from __future__ import annotations

import copy
import datetime as dt

import pytest

from scripts import export_day_flows as edf
from src.powerflow import day_state


def _fm(hours_by_zone: dict) -> dict:
    return {"zones": {z: {"fuels": {"demand": [1.0 if h in hs else None for h in range(24)]}}
                      for z, hs in hours_by_zone.items()}}


def test_signature_changes_when_fuel_actuals_arrive_later():
    dem = {"tokyo": {0: 1.0, 1: 1.0}, "tohoku": {0: 1.0, 1: 1.0}}
    early = edf.hour_inputs(dem, _fm({"tokyo": {0}}), None, [0, 1])
    late = edf.hour_inputs(dem, _fm({"tokyo": {0, 1}}), None, [0, 1])
    assert early["0"] == late["0"]            # 0 時は入力が同じ
    assert early["1"] != late["1"]            # 1 時は、あとから燃料別の実績が出た


def test_reusable_hours_only_when_signature_matches():
    dem = {"tokyo": {0: 1.0, 1: 1.0, 2: 1.0}}
    early = edf.hour_inputs(dem, _fm({"tokyo": {0}}), None, [0, 1])
    late = edf.hour_inputs(dem, _fm({"tokyo": {0, 1}}), None, [0, 1, 2])
    prev = {"available_hours": [0, 1], "hour_inputs": early}
    assert edf.reusable_hours(prev, late) == {0}


def test_old_sections_without_signatures_are_not_reused():
    sigs = edf.hour_inputs({"tokyo": {0: 1.0}}, None, None, [0])
    assert edf.reusable_hours({"available_hours": [0]}, sigs) == set()
    assert edf.reusable_hours(None, sigs) == set()


def test_signature_records_zone_closure_source():
    dem = {"tokyo": {0: 1.0}}
    full = {k: [100.0] * 24 for k in ("hokuhon", "soma", "fc", "kansai_chugoku", "anan_kihoku", "honshi", "kanmon",
                                      "fence_chubu", "fence_hokuriku", "fence_kansai")}
    plain = edf.hour_inputs(dem, None, None, [0])
    actual = edf.hour_inputs(dem, None, {"kind": "実績", "hourly": full}, [0])
    planned = edf.hour_inputs(dem, None, {"kind": "計画", "hourly": full}, [0])
    assert len({plain["0"], actual["0"], planned["0"]}) == 3


def test_carry_hourly_keeps_only_reused_hours():
    store = {"tokyo": {"0": {"clipped_mw": 1.0}, "1": {"clipped_mw": 2.0}}, "kansai": {"0": {"clipped_mw": 3.0}}}
    got = edf._carry_hourly(store, lambda z, h: z == "tokyo" and h == 1)
    assert got == {"tokyo": {"1": {"clipped_mw": 2.0}}}
    assert edf._carry_hourly(None, lambda z, h: True) == {}


def test_demand_from_store_takes_that_day_and_the_latest_copy(tmp_path):
    """控えから需要を読むとき、前の日のファイルを返した区域を捨て、同じ時刻は新しい写しの値を採る。"""
    import datetime as dt
    import json

    from scripts.export_day_flows import day_demand_from_store

    day = dt.date(2026, 12, 18)
    assert day_demand_from_store(day, tmp_path) == {}
    (tmp_path / "denkiyoho_20261218.json").write_text(json.dumps({
        "10:25": {"tokyo": {"date": "2026/12/18", "hourly_mw": {"8": 30000, "9": 31500}},
                  "chubu": {"date": "2026/12/17", "hourly_mw": {"8": 15000}},
                  "kansai": {"error": "timeout"}},
        "09:25": {"tokyo": {"date": "2026/12/18", "hourly_mw": {"8": 29000, "9": 0}}},
    }), encoding="utf-8")
    assert day_demand_from_store(day, tmp_path) == {"tokyo": {8: 30000.0, 9: 31500.0}}


# ── 前の網・前の置き方で計算した断面を、最新とみなさない(2026-12-26) ─────────────────────
def test_signature_carries_the_way_generation_is_placed(monkeypatch):
    """発電の置き方の版と、公表の発電所の対応表が変われば、時刻の署名も変わる。対応表はユニット別の実績のある時刻だけ。"""
    from src.powerflow import unit_actuals as ua
    dem, plants = {"tokyo": {0: 1.0, 1: 1.0}}, {("tokyo", "甲"): {"mw": [100.0] + [None] * 23, "units": {}}}
    base = edf.hour_inputs(dem, None, None, [0, 1], plants)
    assert f"手法:{day_state.METHOD}" in base["0"] and f"表:{ua.table_tag()}" in base["0"]
    monkeypatch.setattr(ua, "table_tag", lambda *a, **k: "00000000")
    assert edf.hour_inputs(dem, None, None, [0, 1], plants)["0"] != base["0"]
    plain = edf.hour_inputs(dem, None, None, [0, 1])["0"]
    monkeypatch.setattr(edf, "FUEL_ACTUALS_METHOD", "a0")
    assert "表:" not in plain and edf.hour_inputs(dem, None, None, [0, 1])["0"] != plain


def test_day_is_current_only_on_the_same_net_with_the_same_method():
    meta = {"east": {"sig": "s1", "model_sig": "m1"}, "west": {"sig": "s2", "model_sig": "m2"}}
    now = day_state.marks()
    day = {"islands": {"east": {"base_sig": "s1", "model_sig": "m1"}, "west": {"base_sig": "s2", "model_sig": "m2"}},
           "hour_inputs": {"0": f"組:x|手法:{now['手法']}|需要:tokyo|機:3|表:{now['表']}", "1": f"組:x|手法:{now['手法']}|需要:tokyo"}}
    ok = lambda d: day_state.is_current(d, meta, ("east", "west"))                  # noqa: E731
    assert ok(day)
    for path, value in ((("islands", "west", "model_sig"), "m9"), (("islands", "west", "base_sig"), "s9"),
                        (("islands", "west", "model_sig"), None),                   # 印の無い古い断面
                        (("hour_inputs", "1"), "組:x|手法:a4|需要:tokyo"), (("hour_inputs", "0"), f"組:x|手法:{now['手法']}|機:3|表:0")):
        old = copy.deepcopy(day)
        at = old
        for k in path[:-1]:
            at = at[k]
        at[path[-1]] = value
        assert not ok(old), path
    assert not day_state.same_net(None, meta["east"]) and not day_state.same_net({}, {})


def test_model_signature_sees_plants_and_line_constants_but_not_demand():
    """線の鍵(両端と電圧)が同じでも、発電所のつなぎ先や線の定数を直せば、前の断面は使えない。需要は毎時変わるので見ない。"""
    pp = pytest.importorskip("pandapower")
    from src.powerflow.line_keys import keys_signature, line_keys, model_signature

    def net(gen_bus=1, r=0.02, load=10.0, parallel=1):
        n = pp.create_empty_network()
        for i in range(2):
            pp.create_bus(n, vn_kv=66.0, geodata=(139.0 + 0.1 * i, 35.0))
        pp.create_line_from_parameters(n, 0, 1, length_km=5.0, r_ohm_per_km=r, x_ohm_per_km=0.3, c_nf_per_km=10.0, max_i_ka=0.5,
                                       parallel=parallel)
        g = pp.create_gen(n, gen_bus, p_mw=load / 2, max_p_mw=50.0, name="甲発電所", type="hydro")
        n.gen.loc[g, "plant_id"] = "w1"
        pp.create_load(n, 0, p_mw=load)
        return n
    base = model_signature(net())
    assert model_signature(net()) == base == model_signature(net(load=99.0)) == model_signature(net(r=0.0200001))
    assert len({base, model_signature(net(gen_bus=0)), model_signature(net(r=0.03)), model_signature(net(parallel=2))}) == 4
    assert keys_signature(line_keys(net())) == keys_signature(line_keys(net(gen_bus=0, r=0.03)))


@pytest.mark.parametrize("day, files, want", [
    (dt.date(2026, 12, 25), {2026: "2026/12/25"}, 26500.0),
    (dt.date(2027, 1, 1), {2026: "2026/12/31", 2027: "2027/01/01"}, 26500.0),       # 年で分かれているとき
    (dt.date(2027, 1, 1), {2026: "2027/01/01"}, 26500.0),                           # 年度で分かれているとき
    (dt.date(2027, 1, 1), {2026: "2026/12/31"}, None)])
def test_shikoku_demand_is_read_across_the_turn_of_the_year(monkeypatch, day, files, want):
    """四国の年ごとの CSV は、名前に 2026 を書き込んでいたので、年が変わると読めなくなるところだった。"""
    pages = {f"https://www.yonden.co.jp/nw/denkiyoho/csv/juyo_shikoku_{y}.csv": f"DATE,TIME,実績\n{d},9:00,2650\n" for y, d in files.items()}
    monkeypatch.setattr(edf, "_get", lambda url: pages.get(url))
    monkeypatch.setattr(edf.time, "sleep", lambda s: None)
    got = edf.day_demand(day).get("shikoku")
    assert (got or {}).get(9) == want


def test_no_sun_is_judged_from_the_published_solar_output():
    fm = {"zones": {"tokyo": {"fuels": {"solar": [0.0] * 6 + [5.0] + [9000.0] * 10 + [0.0] * 7}}, "kyushu": {"fuels": {"solar": [0.0] * 24}}}}
    assert [h for h in range(24) if not edf.no_sun(fm, h)] == list(range(7, 17))
    assert not edf.no_sun(None, 0) and not edf.no_sun({"zones": {"tokyo": {"fuels": {}}}}, 0)      # 実績が無ければ決めない
