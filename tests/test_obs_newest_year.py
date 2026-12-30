"""線ごとの年統計で、新しい年度の表を読めて、同じ名前では新しい年度を採ること。"""
import json
from pathlib import Path

import pytest

from scripts.build_line_observations import numeric, read_flow
from scripts.export_obs_compare import compare
from scripts.export_obs_local import collect, newest_year

ROOT = Path(__file__).resolve().parents[1]
TABLE = ("送電線No.,1\n送電線名,試験線\n電圧[kV],66\n潮流正方向,甲→乙\n"
         "日時,潮流実績[MW]\n2025/4/1 0:00,10\n2025/4/1 1:00,-20\n")


@pytest.mark.parametrize("enc", ["cp932", "utf-8-sig"])
def test_read_flow_both_encodings(tmp_path, enc):
    """東北の 2025 年度の表は UTF-8(BOM つき)、ほかは CP932。どちらでも同じ中身に読む。"""
    p = tmp_path / "jisseki_local01_line_2025_02.csv"
    p.write_bytes(TABLE.encode(enc))
    meta, ts = read_flow(p)
    assert [str(x).strip() for x in meta["name"]] == ["試験線"]
    assert [v for v in numeric(ts, meta["col"].iloc[0]) if v == v] == [10.0, -20.0]


def row(name="甲線", fy="2024", p95="30", n="8760", util="tohoku", **k):
    return {"utility": util, "name": name, "fiscal_year": fy, "flow_p95_abs_mw": p95, "n_obs": n,
            "flow_mean_mw": "5", "flow_max_abs_mw": "50", "is_latest": "True", **k}


def test_newest_year_wins_over_larger_old_value():
    got = newest_year([row(fy="2018", p95="900"), row(fy="2022", p95="300"), row(fy="2022", p95="200")])
    assert [(r["fiscal_year"], r["flow_p95_abs_mw"]) for r in got] == [("2022", "300"), ("2022", "200")]


def test_short_new_year_does_not_replace_a_full_old_year():
    got = newest_year([row(fy="2024"), row(fy="2025", n="3202")])
    assert [r["fiscal_year"] for r in got] == ["2024"]
    # 年度の半分に届く列がどこにも無い線は、その中の新しい年度を採る
    got = newest_year([row(fy="2024", n="100"), row(fy="2025", n="200")])
    assert [r["fiscal_year"] for r in got] == ["2025"]


def test_zero_only_new_year_keeps_the_year_with_flow():
    """流れていた回線の列が新しい年度に無く、同じ名前の別の回線(ずっと 0)だけがあるときは、前の年度の値を残す。"""
    got = newest_year([row(fy="2024", p95="160"), row(fy="2025", p95="0.0")])
    assert [r["fiscal_year"] for r in got] == ["2024"]
    # どの年度も 0 なら、新しい年度の 0 を採る
    got = newest_year([row(fy="2024", p95="0"), row(fy="2025", p95="0")])
    assert [r["fiscal_year"] for r in got] == ["2025"]


def test_rows_of_the_chosen_year_are_all_kept():
    """同じ年度の中の 0 の回線・時刻の少ない列は残す(回線ごとの照合に使う)。"""
    rows = [row(p95="40"), row(p95="0"), row(n="3000")]
    assert newest_year(rows) == rows


def test_other_utilities_and_names_are_kept_apart():
    rows = [row(fy="2024"), row(fy="2025", util="kansai"), row(name="乙線", fy="2023")]
    assert newest_year(rows) == rows


def test_collect_takes_largest_p95_within_newest_year():
    out = collect([row(fy="2024", p95="900"), row(fy="2025", p95="30"), row(fy="2025", p95="40")])
    assert [v["p95"] for v in out.values()] == [40.0]


def test_leading_mark_is_dropped_unless_another_company_has_the_name():
    out = collect([row(name="'甲線"), row(name="'乙線", p95="90"), row(name="乙線", p95="3", util="tokyo")])
    assert {k: v["util"] for k, v in out.items()} == {"甲線": "tohoku", "'乙線": "tohoku", "乙線": "tokyo"}


def test_public_names_have_no_leading_mark_except_shared_ones():
    lines = json.loads((ROOT / "docs/data/flow_map/obs_local.json").read_text(encoding="utf-8"))["lines"]
    assert all(k[1:] in lines for k in lines if k.startswith("'"))


def test_model_side_is_carried_over_by_line_keys():
    """観測の側の表の名前が替わっても、線の鍵と按分が同じならモデルの側の値は前のまま。"""
    m = {"n": 8760, "util": "tohoku", "name": "甲線", "kv": 66, "src": "新", "from": "甲", "to": "乙", "island": "east", "conf": "A",
         "segs": [[("k1", 1, 1)]], "n_circ_obs": None, "obs": {"mean": 5.0, "p95": 30.0, "max": 50.0, "n": 8760}}
    act = {"mean": 4.0, "p95": 20.0, "max": 40.0, "n": 24}
    old = {"util": "tohoku", "name": "甲線", "src": "旧", "keys": [["k1", 1]], "uc": None, "act": act}
    got = compare([m], [json.loads(json.dumps(old))])
    assert got[0]["src"] == "新" and got[0]["act"] == act
