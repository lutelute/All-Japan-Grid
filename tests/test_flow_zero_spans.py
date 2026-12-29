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
            held.append({"row": i, "values": v, "table": ("x", 2025, "local01"), "line": tuple(line),
                         "runs": [r for r in runs if Z.flowed_before(v, r[0])], "occto": [r for r in runs if (i, r) in occto]})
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


def test_zeros_after_the_common_end_are_kept():
    """そろって戻ったあとも 0 の列は、戻った時刻までだけを除く(その先は、止まっていたのかもしれない)。"""
    cols = [(_flow(i, 500, 900), f"線{i}", f"甲{i}", f"乙{i}") for i in range(10)]
    cols += [(_flow(60, 500, 1400), "長く 0 の線", "丙", "丁"), (_flow(61, 500, 800), "先に戻る線", "戊", "己")]
    rows, held = _held(cols)
    exclude_stuck_zeros(rows, held)
    assert [r["n_zero_excluded"] for r in rows] == [400] * 11 + [300]
    assert rows[10]["flow_mean_mw"] == round(float(np.delete(cols[10][0], np.s_[500:900]).mean()), 1)


def test_nine_lines_or_one_place_are_not_enough():
    rows, held = _held([(_flow(i, 500, 900), f"線{i}", f"甲{i}", f"乙{i}") for i in range(9)])
    exclude_stuck_zeros(rows, held)
    assert not any(r["n_zero_excluded"] for r in rows)
    # 1 つの変電所につながる線がまとめて 0 → その変電所が止まったのかもしれない
    rows, held = _held([(_flow(i, 500, 900), f"線{i}", "同じ変電所", f"乙{i}") for i in range(12)])
    exclude_stuck_zeros(rows, held)
    assert not any(r["n_zero_excluded"] for r in rows)


def test_starts_hidden_by_blanks_or_idle_lines_do_not_count():
    """そろって入る空欄で切れた 0 と、ふだんから 0 の線は、始まりがそろって見えても数えない(1 回目に数えたときの取り違え)。"""
    # 別々の時刻に止まった線が、同じ空欄で切れる
    rows, held = _held([(_flow(i, 700 + 10 * i, 1500, hole=(850, 860)), f"線{i}", f"甲{i}", f"乙{i}") for i in range(12)])
    exclude_stuck_zeros(rows, held)
    assert not any(r["n_zero_excluded"] for r in rows)
    # 前の 1 週のほとんどが 0 で、1 時間だけ値が入った線
    idle = [_flow(i, 100, 1500) for i in range(12)]
    for v in idle:
        v[899] = 30.0
    rows, held = _held([(v, f"線{i}", f"甲{i}", f"乙{i}") for i, v in enumerate(idle)])
    assert all(r[0] != 900 for h in held for r in h["runs"])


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


def test_occto_needs_agreeing_values_and_flow_above_the_meter_floor():
    from scripts.find_stuck_zero_occto import FLOWING, SAME_LINE, judge
    v = _flow(0, 500, 900)
    corr, [(a, b, share)] = judge(v, _flow(0) * 1.02)                 # 0 でない時刻に合い、0 のあいだ流れている
    assert (a, b) == (500, 900) and corr > SAME_LINE and share == 1.0
    other = 20.0 + 5 * np.sin(np.arange(N) / 31 + 2)
    assert judge(v, other)[0] < SAME_LINE                             # 流れているが、値の合わない線
    idle = _flow(0)
    idle[500:900] = 8.0                                               # 切り離した線の計器が止まった値
    assert judge(v, idle)[1][0][2] < FLOWING
    assert judge(np.zeros(N), _flow(0))[0] is None                    # 1 年まるごと 0 の列は、相関が計算できない(除かない)
    few = np.zeros(N)
    few[:50] = 20.0
    assert judge(few, _flow(0))[0] is None                            # 比べる時刻が足りない列も同じ


def test_confirmed_list_has_no_flow_values():
    d = yaml.safe_load(Z.CONFIRMED.read_text(encoding="utf-8"))
    assert d["spans"] and len(Z.load_confirmed()) == len(d["spans"])
    base = {"utility", "fiscal_year", "scope", "equipment_no", "start", "hours", "occto_flowing", "corr"}
    for r in d["spans"]:
        assert set(r) == base and r["hours"] >= Z.MIN_HOURS and r["occto_flowing"] >= 0.9
        assert r["corr"] >= 0.9                                       # 相関が計算できない線は除かない
    # OCCTO では半分より多くの時刻で流れているが、決まりには当たらない続き(注だけ)。除く一覧と重ならない
    for r in d["unsure"]:
        assert set(r) == base and r["occto_flowing"] > 0.5
        assert r["corr"] is None or r["corr"] < 0.9 or r["occto_flowing"] < 0.9
    assert not set(Z.load_confirmed()) & set(Z.load_confirmed(part="unsure"))


def test_public_files_carry_the_year_and_the_dropped_hours():
    d = json.loads((FM / "obs_local.json").read_text(encoding="utf-8"))
    assert "年度)" not in d["note"], "年度を決め打ちで書かない(線ごとの fy から出す)"
    assert all(2015 < v["fy"] < 2100 for v in d["lines"].values())
    assert sum(sum(y.values()) for y in d["fy"].values()) == len(d["lines"])
    where = {(v["util"], v["src"], v["col"]) for v in d["lines"].values()}
    assert len(where) == len(d["lines"]), "どの表のどの列の値かが、線ごとに 1 つに決まる"
    cut = [v for v in d["lines"].values() if "zero_h" in v]
    assert cut and all(v["zero_h"] >= Z.MIN_HOURS and int(v["n"]) + v["zero_h"] <= 8784 for v in cut)
    kept = [v for v in d["lines"].values() if "zero_kept_h" in v]        # 0 が続くが、誤りと決められずに残した線
    assert kept and not any("zero_h" in v for v in kept) and all(int(v["n"]) >= v["zero_kept_h"] for v in kept)
    assert not any(isinstance(x, list) for v in d["lines"].values() for x in v.values())
    c = json.loads((FM / "obs_compare.json").read_text(encoding="utf-8"))
    assert all(r["fy"] for r in c["lines"]) and any("zero_h" in r for r in c["lines"])


def test_pages_do_not_hard_code_the_year():
    for p in ("site_plan.html", "js/site_plan.js", "js/overlay_layers.js", "flow_map.html"):
        assert "2024 年度" not in (ROOT / "docs" / p).read_text(encoding="utf-8"), p
    for p in ("js/site_plan.js", "js/overlay_layers.js", "flow_map.html"):
        text = (ROOT / "docs" / p).read_text(encoding="utf-8")
        assert "zero_h" in text and "zero_kept_h" in text, p
