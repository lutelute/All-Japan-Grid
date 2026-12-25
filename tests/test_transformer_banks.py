"""変電所の変圧器の台数(介入#92): 公表の台数の引き方、容量の決め方、表と正典の結び付き。"""
import collections
import json
import os

from src.model.site_transformers import BANKS_PATH, load_banks, resolve_banks
from src.powerflow.full_from_built import trafo_rating

ROOT = os.path.join(os.path.dirname(__file__), "..")


def test_banks_are_matched_to_the_classes_of_the_site():
    """両端の級がその変電所にある組だけを使う。上位の書かれていない行は、下位のすぐ上の級から降ろしているとみる。"""
    banks = [(275, 154, 3), (154, 66, 2), (None, 66, 1), (66, 6, 3)]
    assert resolve_banks(banks, [275.0, 154.0, 66.0]) == {(275, 154): 3, (154, 66): 3}
    assert resolve_banks(banks, [275.0, 66.0]) == {(275, 66): 1}
    assert resolve_banks(banks, [66.0]) == {}


def test_capacity_is_one_unit_times_the_published_number():
    """1 台の容量の中央値 × 公表の台数。銘板があれば銘板を 1 台ぶんとする。台数が無ければ、合計の中央値の 1 台(#50)。"""
    total, unit = {(275, 154): 900}, {(275, 154): 300}
    assert trafo_rating(275.0, 154.0, [], total, 100.0, units=4, unit_table=unit) == (300.0, 4, "@units")
    assert trafo_rating(275.0, 154.0, [], total, 100.0, units=0, unit_table=unit) == (900.0, 1, "@pairmed")
    plate = {"hv_kv": 275.0, "lv_kv": 154.0, "sn_mva": 450.0, "n_parallel": 1, "units_known": False}
    assert trafo_rating(275.0, 154.0, [plate], total, 100.0, units=3, unit_table=unit) == (450.0, 3, "@nameplate")
    assert trafo_rating(275.0, 154.0, [], total, 100.0, whole=False, units=4, unit_table=unit) == (100.0, 1, "")


def test_table_holds_numbers_and_sources_but_no_capacity():
    """変電所ごとの容量は、転載できない会社があるので書かない。書くのは電圧の組と台数、出典だけ。"""
    with open(BANKS_PATH, encoding="utf-8") as fh:
        rows = [json.loads(x) for x in fh]
    assert len(rows) > 5000 and len({r["uid"] for r in rows}) == len(rows)
    for r in rows:
        assert set(r) <= {"uid", "name", "utility", "banks", "source_url", "note"}, r
        assert r["source_url"].startswith("https://"), r["uid"]
        for hv, lv, n in r["banks"]:
            assert (hv is None or hv > lv) and 1 <= n <= 20 and isinstance(n, int), r


def test_table_points_at_substations_of_the_canon():
    with open(os.path.join(ROOT, "docs", "data", "built", "all.json"), encoding="utf-8") as fh:
        nodes = json.load(fh)["nodes"]
    names = collections.defaultdict(set)
    kinds = collections.defaultdict(set)
    for n in nodes:
        if n.get("uid"):
            names[n["uid"]].add(n["name"])
            kinds[n["uid"]].add(n.get("kind"))
    banks = load_banks()
    assert len(set(banks) - set(names)) <= 0.01 * len(banks)
    # 同じ名前の、鉄道や工場の受電設備には、電力会社の一覧を当てない
    assert not [u for u in banks if kinds.get(u, set()) & {"traction", "industrial"}]
    # 275/66 kV の変電所の例: 台数が、変電所の属性(sub_props)にも出る
    site = next(n for n in nodes if n["name"].startswith("上尾変電所") and n["kv"] == 275.0)
    assert dict(((h, l), k) for h, l, k in banks[site["uid"]][1])[275, 66] >= 2
