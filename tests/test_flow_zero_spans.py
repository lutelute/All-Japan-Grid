"""流れているのに 0 と書かれた区間だけを、年の統計から除くこと(docs/reports/obs_stuck_zero_2026-12-30.md)。

原本(各社の公表の表)はリポジトリに無いので、作った列で確かめる。公開しているファイルの側も確かめる。
"""
import json
from pathlib import Path

import numpy as np
import yaml

from scripts import flow_zero_spans as Z
from scripts.build_line_observations import exclude_stuck_zeros, summarize_flow

ROOT = Path(__file__).resolve().parents[1]
FM = ROOT / "docs" / "data" / "flow_map"
N = 2000


def _held(columns, occto=()):
    """columns = [(値, 名前, 端, 端)] → build_line_observations と同じ形の rows・held。"""
    rows, held = [], []
    for i, (v, *line) in enumerate(columns):
        rows.append({**summarize_flow(v), "n_zero_excluded": 0, "operational_mw": 100.0})
        runs = Z.zero_runs(v)
        if runs:
            held.append({"row": i, "values": v, "table": ("x", 2025, "2025-04-01 00"), "line": tuple(line),
                         "runs": [r for r in runs if Z.between_flows(v, r)], "occto": [r for r in runs if (i, r) in occto]})
    return rows, held


def _flow(i, a=None, b=None, hole=None):
    v = 20.0 + 5 * np.sin(np.arange(N) / 9 + i)
    if a is not None:
        v[a:b] = 0
    if hole:
        v[slice(*hole)] = np.nan
    return v


def test_simultaneous_zeros_are_dropped_and_others_kept():
    cols = [(_flow(i, 500, 900), f"線{i}", f"甲{i}", f"乙{i}") for i in range(10)]
    cols.append((_flow(50, 501, 900), "始まりが 1 時間違う線", "丙", "丁"))      # 止まっていた線かもしれない → 残す
    cols.append((_flow(51), "0 の無い線", "戊", "己"))
    rows, held = _held(cols)
    before = [dict(r) for r in rows]
    exclude_stuck_zeros(rows, held)
    for i in range(10):
        want = np.delete(cols[i][0], np.s_[500:900])
        assert rows[i]["n_zero_excluded"] == 400 and rows[i]["n_obs"] == N - 400
        assert rows[i]["flow_mean_mw"] == round(float(want.mean()), 1) > before[i]["flow_mean_mw"]
        assert rows[i]["flow_max_abs_mw"] == before[i]["flow_max_abs_mw"]
        assert rows[i]["load_factor_p95"] == round(rows[i]["flow_p95_abs_mw"] / 100.0, 3)
    assert rows[10:] == before[10:]


def test_nine_lines_or_one_place_are_not_enough():
    rows, held = _held([(_flow(i, 500, 900), f"線{i}", f"甲{i}", f"乙{i}") for i in range(9)])
    exclude_stuck_zeros(rows, held)
    assert not any(r["n_zero_excluded"] for r in rows)
    # 1 つの変電所につながる線がまとめて 0 → その変電所が止まったのかもしれない
    rows, held = _held([(_flow(i, 500, 900), f"線{i}", "同じ変電所", f"乙{i}") for i in range(12)])
    exclude_stuck_zeros(rows, held)
    assert not any(r["n_zero_excluded"] for r in rows)


def test_blanks_do_not_make_zeros_look_simultaneous():
    """ふだんから 0 の線が、そろって入る空欄で切れても、一斉の 0 と数えない(数えたあとで見つけた取り違え)。"""
    rows, held = _held([(_flow(i, 300, 1500, hole=(900, 920)), f"線{i}", f"甲{i}", f"乙{i}") for i in range(12)])
    exclude_stuck_zeros(rows, held)
    assert not any(r["n_zero_excluded"] for r in rows)


def test_confirmed_span_is_dropped_even_at_the_year_edge_and_a_dead_column_has_no_value():
    dead = np.zeros(N)
    rows, held = _held([(_flow(0, 0, 300), "線", "甲", "乙"), (dead, "1 年まるごと 0", "丙", "丁")],
                       occto={(0, (0, 300)), (1, (0, N))})
    exclude_stuck_zeros(rows, held)
    assert rows[0]["n_zero_excluded"] == 300 and rows[0]["n_obs"] == N - 300
    assert rows[1]["n_obs"] == 0 and "flow_mean_mw" not in rows[1] and rows[1]["n_zero_excluded"] == N


def test_fiscal_year_comes_from_the_stamps():
    assert Z.stamp("2025年04月01日 00時") == "2025-04-01 00" and Z.stamp("2025/4/1 1:00") == "2025-04-01 01"
    # 見出しの作成日や、翌年度に 1 行だけかかる最後の時刻に引かれない
    assert Z.fiscal_year(["2026/6/11 作成", "2025/4/1 1:00", "2025/12/1 1:00", "2026/3/31 23:00", "2026/4/1 0:00"]) == 2025


def test_confirmed_list_has_no_flow_values():
    d = yaml.safe_load(Z.CONFIRMED.read_text(encoding="utf-8"))
    assert d["spans"] and len(Z.load_confirmed()) == len(d["spans"])
    for r in d["spans"]:
        assert set(r) == {"utility", "fiscal_year", "scope", "equipment_no", "start", "hours", "occto_flowing", "same_line_by"}
        assert r["hours"] >= Z.MIN_HOURS and r["occto_flowing"] >= 0.9 and r["same_line_by"] in ("ends", "corr")


def test_public_files_carry_the_year_and_the_dropped_hours():
    d = json.loads((FM / "obs_local.json").read_text(encoding="utf-8"))
    assert "年度)" not in d["note"], "年度を決め打ちで書かない(線ごとの fy から出す)"
    assert all(2015 < v["fy"] < 2100 for v in d["lines"].values())
    assert sum(sum(y.values()) for y in d["fy"].values()) == len(d["lines"])
    cut = [v for v in d["lines"].values() if "zero_h" in v]
    assert cut and all(v["zero_h"] >= Z.MIN_HOURS and int(v["n"]) + v["zero_h"] <= 8784 for v in cut)
    assert not any(isinstance(x, list) for v in d["lines"].values() for x in v.values())
    c = json.loads((FM / "obs_compare.json").read_text(encoding="utf-8"))
    assert all(r["fy"] for r in c["lines"]) and any("zero_h" in r for r in c["lines"])


def test_pages_do_not_hard_code_the_year():
    for p in ("site_plan.html", "js/site_plan.js", "js/overlay_layers.js", "flow_map.html"):
        assert "2024 年度" not in (ROOT / "docs" / p).read_text(encoding="utf-8"), p
    for p in ("js/site_plan.js", "js/overlay_layers.js", "flow_map.html"):
        assert "zero_h" in (ROOT / "docs" / p).read_text(encoding="utf-8"), p
