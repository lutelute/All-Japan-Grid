"""変電所の変圧器の台数(介入#92): 公表の台数の引き方、容量の決め方、表と正典の結び付き。"""
import collections
import json
import os

import pytest

from src.model.site_transformers import (BANKS_PATH, UNLISTED_PAIRS_PATH, link_levels, load_banks, load_unlisted_pairs,
                                         resolve_banks)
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


# ── 会社の一覧に載る変電所では、一覧にある組だけを張る(#92 の追補、2026-12-26) ───────────────
def test_ladder_can_be_left_out():
    listed = [([(275, 77)], "published"), ([(154, 77)], "inferred")]
    assert link_levels([275, 154, 77], groups=listed[:1], ladder=False) == [(275.0, 77.0, "published")]
    assert link_levels([275, 154, 77], groups=listed, ladder=False) == [(275.0, 77.0, "published"), (154.0, 77.0, "inferred")]
    assert link_levels([275, 154, 77], groups=listed[:1]) == [(275.0, 77.0, "published"), (275.0, 154.0, "ladder")]


def _site(monkeypatch, banks=None, unlisted=None, through=()):
    """132・66・22 kV の母線がある変電所を 1 つ組み、張られた変圧器の組と台数を返す。through は、変電所の点でない級。"""
    F = pytest.importorskip("src.powerflow.full_from_built")
    monkeypatch.setattr(F, "load_banks", lambda: {"wX": ("okinawa", banks)} if banks else {})
    monkeypatch.setattr(F, "load_unlisted_pairs", lambda: {"wX": unlisted} if unlisted else {})
    nodes, edges = [], []
    for i, kv in enumerate((132.0, 66.0, 22.0)):
        far = (26.33 + 0.02 * (i + 1), 127.80)
        for at, name, sub in (((26.33, 127.80), "x", kv not in through), (far, f"far{i}", True)):
            nodes.append({"id": f"{name}@{kv}", "uid": "wX" if name == "x" else name, "lat": at[0], "lon": at[1], "kv": kv, "main": True,
                          "deg": 1, "sub": int(sub), "name": name, "region": "okinawa"})
        edges.append({"a": [26.33, 127.80], "b": list(far), "kv": kv, "par": 1, "main": True, "name": f"線{i}",
                      "path": [[26.33, 127.80], list(far)]})
    net, _, _ = F.build_island_net("okinawa", nodes, edges, 60.0, {}, nameplates=None)
    vn = net.bus["vn_kv"]
    return {(round(vn[t.hv_bus]), round(vn[t.lv_bus])): int(t.parallel) for _, t in net.trafo.iterrows()}


def test_substation_on_the_list_gets_only_the_listed_pairs(monkeypatch):
    """線が通り抜けるだけの級(ここでは 66 kV)を、変圧器でつながない。一覧に無い変電所は、これまでどおり梯子。"""
    assert _site(monkeypatch) == {(132, 66): 1, (66, 22): 1}
    assert _site(monkeypatch, [(132, 22, 2)]) == {(132, 22): 2}
    assert _site(monkeypatch, [(66, 6, 3)]) == {}                                  # 一覧にあるのは配電用の変圧器だけ
    assert _site(monkeypatch, [(132, 22, 2)], [(132, 66)]) == {(132, 22): 2, (132, 66): 1}
    monkeypatch.setenv("AGJ_BANK_COUNTS", "off")
    assert _site(monkeypatch, [(132, 22, 2)]) == {(132, 66): 1, (66, 22): 1}


def test_line_passing_over_a_substation_is_not_one_of_its_levels(monkeypatch):
    """変電所の点と同じ座標に、通り過ぎるだけの線の分岐点が重なっていても、その級の変圧器を作らない。"""
    assert _site(monkeypatch, through=(22.0,)) == {(132, 66): 1}


def test_pairs_without_a_row_are_few_and_explained():
    """一覧に行が無いのに張る組は、理由と出典のあるものだけ。変電所も、両側の級も、正典にある。"""
    with open(UNLISTED_PAIRS_PATH, encoding="utf-8") as fh:
        rows = [json.loads(x) for x in fh]
    with open(os.path.join(ROOT, "docs", "data", "built", "all.json"), encoding="utf-8") as fh:
        nodes = json.load(fh)["nodes"]
    levels = collections.defaultdict(set)
    for n in nodes:
        levels[n.get("uid")].add(int(n["kv"] or 0))
    banks = load_banks()
    assert 10 <= len(rows) <= 30 and len({(r["uid"], *r["pair"]) for r in rows}) == len(rows)
    for r in rows:
        assert set(r) == {"uid", "name", "utility", "pair", "basis", "note", "source_url"}, r["name"]
        assert r["basis"] in ("count_blank", "row_missing", "only_source") and r["note"] and r["source_url"].startswith("https://")
        assert r["uid"] in banks and set(r["pair"]) <= levels[r["uid"]], r["name"]
        assert tuple(r["pair"]) not in resolve_banks(banks[r["uid"]][1], sorted(levels[r["uid"]] - {0}, reverse=True)), r["name"]
    assert load_unlisted_pairs()["w573818554"] == [(187, 110)]                     # 高知変電所
