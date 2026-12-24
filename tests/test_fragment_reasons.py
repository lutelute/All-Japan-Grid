"""本系統につながっていない塊(断片)の全部に、つながない理由が付いていること。

網を作り直して新しい断片ができると「未確認」で出る。地図・航空写真・公表の表で確かめて、つなぐか、理由を
data/reference/fragment_reasons.jsonl に書く(scripts/explain_fragments.py --show 未確認 で並ぶ)。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import scripts.explain_fragments as ef

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def result():
    return ef.run()


def test_every_fragment_has_a_reason(result):
    items, _ = result
    left = [(x["island"], x["at"], [s["name"] for s in x["subs"]], x["ways"][:3]) for x in items
            if x["reason"] == ef.UNEXPLAINED]
    assert not left, f"理由の無い断片 {len(left)} 件: {left[:10]}"


def test_ledger_has_no_stale_or_doubled_rows(result):
    """台帳の行は、どれもいまの断片に当たる(同じ番号の 2 行目は load_ledger が止める)。"""
    _, unused = result
    assert not unused, f"もう断片ではない地物の行: {unused[:10]}"


def test_ledger_rows_say_how_they_were_checked():
    for key, row in ef.load_ledger().items():
        assert row.get("note") and row.get("checked_by") and row.get("checked_at"), key


def test_published_list_matches_the_canon(result):
    items, _ = result
    doc = json.loads(ef.OUT.read_text(encoding="utf-8"))
    assert doc["items"] == json.loads(json.dumps(items, ensure_ascii=False)), \
        "docs/data/fragments/reasons.json が正典より古い(scripts/explain_fragments.py --write)"
    assert sum(n for by in doc["counts"].values() for n in by.values()) == len(items)


def test_no_large_station_is_left_out(result):
    """100 kV 以上の電力会社の変電所が、受ける線の無いまま残っていないこと(あれば網の穴)。"""
    items, _ = result
    left = [(x["kv"], [s["name"] for s in x["subs"]], x["note"]) for x in items
            if x["reason"] == "unfed" and x["kv"] >= 100]
    assert not left, left
