"""変電所への需要の配り方(介入#93): 配電用変圧器の容量・需要家の契約電力の目安・県の合計の保存。"""
import pytest

from src.powerflow import substation_demand as sd


def test_capacity_of_a_distribution_substation_sits_on_the_receiving_bus():
    """二次 6 kV の変圧器は、上位の級の母線の需要になる。送電用の変圧器は数えない。"""
    cap = sd.site_capacity(("tokyo", [(275, 154, 3), (154, 66, 2), (66, 6, 3)]), [275.0, 154.0, 66.0])
    assert set(cap) == {66.0} and cap[66.0][0] > 0 and cap[66.0][1] == 0
    more = sd.site_capacity(("tokyo", [(66, 6, 4)]), [66.0])[66.0][0]
    assert more > sd.site_capacity(("tokyo", [(66, 6, 1)]), [66.0])[66.0][0] > 0


def test_customers_and_sites_without_demand():
    """公表の一覧に無い敷地は、契約電力の目安で受ける需要家。発電所の構内・開閉所などには配らない。"""
    assert sd.site_capacity(None, [66.0], "industrial") == {66.0: (0.0, 22.0)}
    assert sd.site_capacity(None, [22.0], "") == {22.0: (0.0, 4.5)}
    assert sd.site_capacity(None, [154.0], "traction") == {154.0: (0.0, 50.0)}
    assert sd.site_capacity(None, [275.0], "") == {}                  # 種類の分からない 187 kV 以上は、送電用の変電所とみる
    for kind in ("plant", "switching", "transition", "converter", "generation", "compensation"):
        assert sd.site_capacity(("tokyo", [(66, 6, 3)]), [66.0], kind) == {}


@pytest.mark.parametrize("pref", ["東京都", "三重県", "高知県"])
def test_total_of_the_prefecture_is_kept(pref):
    """県の合計は変えない。特別高圧の分は需要家へ、目安を超える分は高圧・低圧と同じに配る。"""
    feeder, customer = {1: 100.0, 2: 300.0}, {2: 22.0, 3: 50.0}
    got = sd.split(pref, 1000.0, [1, 2, 3, 4], feeder, customer)
    assert set(got) == {1, 2, 3}
    assert sum(a + b for a, b in got.values()) == pytest.approx(1000.0)
    assert got[2][0] == pytest.approx(3 * got[1][0])
    assert sum(b for _, b in got.values()) == pytest.approx(min(72.0, 1000.0 * sd.special_share(pref)))
    small = sd.split(pref, 10.0, [1, 2, 3, 4], feeder, customer)      # 需要が目安より小さい県では、統計の割合どおり
    assert sum(b for _, b in small.values()) == pytest.approx(10.0 * sd.special_share(pref))


def test_area_without_distribution_transformers_keeps_the_old_rule():
    assert sd.split("東京都", 100.0, [1, 2], {}, {1: 22.0}) is None


def test_switch(monkeypatch):
    assert sd.enabled()
    monkeypatch.setenv("AJG_SUBSTATION_DEMAND", "0")
    assert not sd.enabled()
