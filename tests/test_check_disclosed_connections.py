"""scripts/check_disclosed_connections.py(公表の接続が、同じ電圧のまま、公表の回線数ぶんつながっているか)と、
前後の図を描く道具の試験。

照合の表は手元だけにあるので、ここでは小さな網と表を作って規則を確かめる。表がある環境では、全国の数も見る。
"""
from __future__ import annotations

import json

import pytest

from scripts import check_disclosed_connections as C


def node(name, lat, lon, kv, uid=None, sub=True):
    return {"name": name, "lat": lat, "lon": lon, "kv": kv, "uid": uid, "sub": sub}


def edge(a, b, kv, name="", **more):
    return {"a": list(a), "b": list(b), "kv": kv, "name": name, "main": True, **more}


A, M, B, D = (35.0, 137.0), (35.0, 137.05), (35.0, 137.1), (35.05, 137.1)
SUBS = [node("甲変電所 66kV", *A, 66), node("乙変電所", *B, 66), node("丙変電所", *D, 66)]


def row(a="甲", b="乙", kv=66.0, pa=A, pb=B, **more):
    return {"company": "x", "kv": kv, "lines": ["甲乙"], "km": round(C.km(pa, pb), 1),
            "a": {"name": a, "at": list(pa)}, "b": {"name": b, "at": list(pb)}, **more}


def ok(edges, r=None, subs=SUBS) -> bool:
    return not C.broken({"nodes": subs, "edges": edges}, [r or row()])


def test_follows_lines_of_the_same_voltage_only():
    assert ok([edge(A, M, 66), edge(M, B, 66)])
    assert not ok([edge(A, M, 66), edge(M, B, 154)]), "途中で電圧が変わる道は数えない"
    assert ok([edge(A, M, 66), edge(M, B, 0)]), "電圧の分からない線は通ってよい"
    assert not ok([edge(A, M, 66)])


def test_guessed_lead_ins_are_not_evidence():
    assert not ok([edge(A, B, 66, name="甲~乙 推定の引込")])
    assert not ok([edge(A, B, 66, tie=True)])


def test_long_detours_do_not_count():
    far = (35.6, 137.05)                # 公表の両端は 9 km。遠回りは 130 km
    assert not ok([edge(A, far, 66), edge(far, B, 66)])


def test_an_end_is_found_by_position_name_or_number():
    near = [node("甲変電所", A[0] + 0.007, A[1], 66), SUBS[1]]      # 0.8 km 離れていても、名前が同じ
    assert ok([edge((A[0] + 0.007, A[1]), B, 66)], subs=near)
    other = [node("別変電所", A[0] + 0.007, A[1], 66, uid="w1"), SUBS[1]]
    e = [edge((A[0] + 0.007, A[1]), B, 66)]
    assert not ok(e, subs=other)
    r = row()
    r["a"]["uids"] = ["w1"]
    assert ok(e, r, subs=other), "番号で指した変電所は、名前と位置が違ってもその端とみる"


def test_counts_the_circuits_between_the_two_ends():
    """両端を結ぶ道の回線数の合計を、公表の回線数と比べる。途中の短い 1 回線の区間も見つかる。"""
    def short(edges, **more):
        compared, bad = C.thin({"nodes": SUBS, "edges": edges}, [row(circuits=2, **more)])
        return [n for _, n in bad] if compared else None

    assert short([edge(A, M, 66, par=2), edge(M, B, 66, par=2)]) == []
    assert short([edge(A, M, 66, par=2), edge(M, B, 66, par=1)]) == [1]
    assert short([edge(A, M, 66), edge(M, B, 66), edge(A, B, 66)]) == [], "1 回線ずつの 2 本の道でもよい"
    assert short([edge(A, M, 66), edge(A, M, 66), edge(M, B, 66, par=2)]) == [], "同じ 2 点を結ぶ 2 本は足す"
    assert short([edge(A, M, 66, par=2), edge(M, B, 154, par=2)]) is None, "つながっていない組は、別に数える"


def test_no_table_is_reported_not_passed(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(C, "TABLE", tmp_path / "none.jsonl")
    monkeypatch.setattr("sys.argv", ["check_disclosed_connections.py"])
    assert C.main() == 2 and "照合の表が無い" in capsys.readouterr().err


@pytest.mark.skipif(not C.TABLE.exists(), reason="照合の表は手元だけのファイル")
def test_the_canon_keeps_the_public_connections():
    """2026-12-24 の正典で、つながらないのは 9,212 組のうち 13 組(どれも網の側の誤りではない)。公表の回線数ぶんの
    道が無いのは、回線数を比べられる 4,393 組のうち 4 組。"""
    canon, table = json.loads(C.CANON.read_text(encoding="utf-8")), C.load_table()
    bad = C.broken(canon, table)
    assert len(bad) <= 13, [(r["company"], r["kv"], r["a"]["name"], r["b"]["name"]) for r in bad]
    compared, short = C.thin(canon, table)
    assert compared >= 4390 and len(short) <= 4, [(r["lines"], r["circuits"], n) for r, n in short]


def test_figure_tool_reads_the_canon():
    """前後の図を描く道具が、いまの網のファイルを読めること(描く所までは流さない)。"""
    pytest.importorskip("matplotlib")
    from scripts import plot_network_completion as P
    canon = P.at(None, "docs/data/built/all.json")
    e = next(x for x in canon["edges"] if x.get("path"))
    assert P.line_of(e)[0] == (e["path"][0][1], e["path"][0][0])
    assert [P.width(k) for k in (500, 275, 154, 66)] == sorted((P.width(k) for k in (500, 275, 154, 66)), reverse=True)
