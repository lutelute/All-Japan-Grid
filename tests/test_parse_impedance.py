"""公表のインピーダンスの PDF(様式5)を読む所の試験。行の形だけを写し、名前と値はすべて架空。"""
import shutil
import types

import pytest

from scripts import parse_impedance as pi

HEAD = "  送電線No.      電圧(kV)     送電線名       区間       R(%)     X(%)    Y/2(%)     備   考\n"


def read(monkeypatch, *rows, utility="tokyo"):
    monkeypatch.setattr(pi.subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout=HEAD + "\n".join(rows) + "\n"))
    return pi.parse_pdf(pi.ROOT / "data" / "x.pdf", utility)[0]


def values(row):
    return [row[k] for k in ("equipment_no", "voltage_kv", "name", "from_node", "to_node", "R_pct", "X_pct", "B_half_pct", "note")]


WIDE = " 基幹500kV 1     500     甲乙線1L         甲開閉所      乙変電所    0.111    2.222    3.333    1L、2Lを併用運用"
WANT = ["基幹500kV 1", 500.0, "甲乙線1L", "甲開閉所", "乙変電所", 0.111, 2.222, 3.333, "1L、2Lを併用運用"]


def test_columns_separated_by_wide_spaces(monkeypatch):
    row, = read(monkeypatch, WIDE)
    assert values(row) == WANT
    assert (row["utility"], row["scope"], row["base_mva"], row["layer"], row["anonymized"]) == ("tokyo", "kikan", 1000, "observed", False)


@pytest.mark.parametrize("line, want", [
    # 値の桁が多く、備考との間が空白 1 つ(東京)
    (WIDE.replace("3.333    1L", "33.3333 1L"), WANT[:7] + [33.3333, "1L、2Lを併用運用"]),
    (WIDE.replace("3.333    1L、2Lを併用運用", "0.033333 〃"), WANT[:7] + [0.033333, "〃"]),
    # R と X の間が空白 1 つ(関西。備考は無い)
    ("  1   154   甲乙線1L     甲変電所     乙変電所（丙変電所）    1.111 22.222    3.333",
     ["1", 154.0, "甲乙線1L", "甲変電所", "乙変電所（丙変電所）", 1.111, 22.222, 3.333, ""]),
    # 長い名前と値の間が空白 1 つ
    (WIDE.replace("乙変電所    0.111", "(分岐)甲乙丙丁線（乙） 0.111"), WANT[:4] + ["(分岐)甲乙丙丁線（乙）"] + WANT[5:]),
    # 番号が 2 つ並ぶ
    (WIDE.replace("500kV 1 ", "500kV 7,8 ").replace("3.333    1L", "33.3333 1L"), ["基幹500kV 7,8"] + WANT[1:7] + [33.3333, WANT[8]]),
    # 分岐までの短い区間は R と Y/2 が整数の 0
    (WIDE.replace("0.111    2.222    3.333", "0    0.002    0"), WANT[:5] + [0.0, 0.002, 0.0, WANT[8]]),
])
def test_columns_separated_by_one_space(monkeypatch, line, want):
    assert [values(r) for r in read(monkeypatch, line)] == [want]


def test_transformer_rows_are_not_lines(monkeypatch, capsys):
    rows = [" 基幹275kV 2    500    275   甲変電所 1B    11.111   1B～4Bを併用運用", " 基幹275kV 2    500    275   甲変電所 2B    11.111"]
    assert read(monkeypatch, *rows) == []
    assert capsys.readouterr().err == ""


def test_unreadable_rows_are_counted_without_showing_them(monkeypatch, capsys):
    """線名と両端の間まで空白 1 つになった行は列を決められない。黙って落とさず、行数だけを知らせる(資料は転載禁止)。"""
    rows = [WIDE, " 基幹500kV 2     500 甲丙線1L 甲開閉所 丙変電所    0.111    2.222    3.333"]
    assert len(read(monkeypatch, *rows)) == 1
    err = capsys.readouterr().err
    assert "1 行" in err and "甲丙線" not in err


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="pdftotext が無い")
@pytest.mark.parametrize("path", sorted(pi.SRC.glob("*/impedance/*.pdf")), ids=lambda p: p.name)
def test_no_row_is_dropped_from_the_published_pdf(path, capsys):
    """原本(git の外)がある環境だけ: 数が 3 つ並ぶ行がすべて読める。"""
    assert pi.parse_pdf(path, path.parts[len(pi.SRC.parts)])[0]
    assert capsys.readouterr().err == ""
