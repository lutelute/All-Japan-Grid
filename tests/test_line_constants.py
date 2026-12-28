"""送電線の定数(介入#89): 導体の並びの式・地中線・周波数・公表の中央値の引き方。"""
import math

import pytest

from src.converter import line_constants as lc

CFG = lc.load()
BUNDLES = [(500, 4), (500, 6), (275, 2), (275, 4), (220, 2), (187, 1), (154, 1), (110, 1), (77, 1), (66, 1), (33, 1)]


@pytest.mark.parametrize("kv,n", BUNDLES)
def test_overhead_formula_is_physical(kv, n):
    """L と C は同じ導体の並びから出すので、波の伝わる速さは光速に近く、少し遅い。導体を増やすと特性インピーダンスは下がる。"""
    ind, cap = lc.inductance_capacitance(kv, n)
    speed = 1 / math.sqrt(ind * 1e-3 * cap * 1e-6)                 # km/s
    assert 2.75e5 < speed < 3.0e5
    assert lc.surge_impedance(kv, n + 1) < lc.surge_impedance(kv, n)


@pytest.mark.parametrize("make", [lambda f: lc.overhead(154, f, 1), lambda f: lc.cable(154, f)])
def test_reactance_follows_the_frequency(make):
    """60 Hz の X は 50 Hz の 1.2 倍。R・C・許容電流は周波数に依らない。"""
    a, b = make(50), make(60)
    assert b["x_ohm_per_km"] == pytest.approx(1.2 * a["x_ohm_per_km"])
    assert [a[k] for k in ("r_ohm_per_km", "c_nf_per_km", "max_i_ka")] == [b[k] for k in ("r_ohm_per_km", "c_nf_per_km", "max_i_ka")]


@pytest.mark.parametrize("kv", [275, 154, 77, 66])
def test_cable_is_not_an_overhead_line(kv):
    """地中線は、架空線より X がずっと小さく、静電容量が 1 桁大きい。"""
    over, under = lc.overhead(kv, 50), lc.cable(kv, 50)
    assert under["x_ohm_per_km"] < 0.5 * over["x_ohm_per_km"]
    assert under["c_nf_per_km"] > 15 * over["c_nf_per_km"]


def test_mixed_line_adds_up_by_length_and_the_cable_limits_the_current():
    over, under = lc.line_constants(154, 60, 10, 0, 1), lc.line_constants(154, 60, 10, 10, 1)
    mixed = lc.line_constants(154, 60, 10, 4, 1)
    for k in ("r_ohm_per_km", "x_ohm_per_km", "c_nf_per_km"):
        assert mixed[k] == pytest.approx(0.4 * under[k] + 0.6 * over[k])
    assert (over["cable_share"], mixed["cable_share"], under["cable_share"]) == (0.0, 0.4, 1.0)
    assert mixed["max_i_ka"] == min(over["max_i_ka"], under["max_i_ka"])
    # 終わりの数百 m だけが地中の線は、架空線の許容電流のまま
    assert lc.line_constants(154, 60, 10, 0.5, 1)["max_i_ka"] == over["max_i_ka"]


def test_surge_impedance_tells_the_number_of_conductors():
    """公表の %X・%B から出る特性インピーダンスだけで導体数を言い当てる。境目は決めない。"""
    for kv, rows in CFG["surge"]["conductors"].items():
        for n in rows:
            assert lc.conductors_from_surge(kv, lc.surge_impedance(kv, n)) == n, (kv, n)
    assert lc.conductors_from_surge(275, 42.0) == 0                 # 地中線
    assert lc.conductors_from_surge(500, 230.0) is None             # 導体の間隔の違う 1000 kV 設計の線と重なる


def test_published_row_of_the_company_comes_first():
    """会社の中央値(10 線以上ある所)→ 全国の中央値。1 回線だけの線は、その行があれば使う。"""
    national, tokyo = CFG["medians"][66][1], CFG["areas"]["tokyo"][66][1]
    assert lc.overhead(66, 50, 1)["max_i_ka"] == national["max_i_ka"]
    assert lc.overhead(66, 50, 1, "tokyo")["max_i_ka"] == tokyo["max_i_ka"]
    assert lc.overhead(66, 50, 1, "tokyo", circuits=1)["max_i_ka"] == tokyo["one_circuit_ka"]
    assert lc.overhead(66, 50, 1, "tokyo", circuits=2)["max_i_ka"] == tokyo["max_i_ka"]


def test_unknown_conductors_use_the_normal_number_of_the_class():
    assert [lc.overhead(kv, 50)["wires"] for kv in (500, 275, 220, 187, 154, 77)] == [4, 2, 2, 1, 1, 1]
    # 表に無い導体数は、いちばん近い数の行から: R は反比例、許容電流は比例
    two, three = lc.overhead(275, 50, 2), lc.overhead(275, 50, 3)
    assert three["r_ohm_per_km"] == pytest.approx(two["r_ohm_per_km"] * 2 / 3)
    assert three["max_i_ka"] == pytest.approx(two["max_i_ka"] * 3 / 2)


def test_switches_return_to_the_old_table(monkeypatch):
    """前の表は、地中線も架空の値で、50 Hz と 60 Hz の X が同じ。"""
    edge = {"cable_km": 5.0, "wires": 1}
    new = [lc.edge_params(edge, 154.0, f, 5.0)["x_ohm_per_km"] for f in (50, 60)]
    assert new[0] != new[1]
    for env in ({"AGJ_LINE_CONSTANTS": "legacy"}, {"AGJ_CALIBRATED_LINES": "1"}):
        with monkeypatch.context() as m:
            for k, v in env.items():
                m.setenv(k, v)
            assert not lc.enabled()
            old = [lc.edge_params(edge, 154.0, f, 5.0) for f in (50, 60)]
            assert old[0]["x_ohm_per_km"] == old[1]["x_ohm_per_km"] and "cable_share" not in old[0]


def test_config_holds_no_value_of_a_single_line():
    """公表の設備容量は転載できない会社があるので、10 線以上の中央値(会社の行)か、本数を書いた全国の代表値だけを置く。"""
    for kv, rows in CFG["medians"].items():
        for kind, row in rows.items():
            assert set(row) <= {"max_i_ka", "one_circuit_ka", "i_n", "r_ohm_per_km", "r_n"}, (kv, kind)
            assert "i_n" in row
            assert not any(0 < row.get(k, 0) < 10 for k in ("i_n", "r_n")), (kv, kind)    # 数本の中央値は、線ごとの公表値を写すのと変わらない
    for area, table in CFG["areas"].items():
        for kv, rows in table.items():
            for kind, row in rows.items():
                assert set(row) <= {"max_i_ka", "one_circuit_ka", "r_ohm_per_km"}, (area, kv, kind)


def test_the_conductor_table_is_rebuilt_without_the_published_originals():
    """公表の原本が無い環境(clone)でも、線の地物からいまと同じ表になる。OSM のタグを変えたときの作り直し忘れも見つかる。"""
    from scripts import build_line_constants as B
    tags, media = B.features()
    assert B.table_text(B.without_originals(tags, media), media) == B.TABLE.read_text(encoding="utf-8")


def test_a_median_needs_ten_lines_of_each_kind():
    """1 回線と 2 回線以上を分けて書くのは、どちらも 10 線以上あるときだけ(少ない中央値は、線ごとの公表値の写しになる)。"""
    from scripts.build_line_constants import limits
    assert limits([(600, 1)] * 10 + [(900, 2)] * 10) == {"max_i_ka": 0.9, "one_circuit_ka": 0.6}
    assert limits([(600, 1)] * 9 + [(900, 2)] * 12) == {"max_i_ka": 0.9}
