"""公表の表に電圧の欄が無い年度の線に、前の年度の表の同じ線の電圧を使う(作り物の表)"""
import csv
import json
import math
from pathlib import Path

from scripts import export_obs_compare as E

COLS = ["utility", "name", "from_node", "to_node", "fiscal_year", "voltage_kv", "is_latest", "flow_mean_mw", "flow_p95_abs_mw", "flow_max_abs_mw",
        "n_obs", "source_flow"]


def row(fy, kv="", name="甲線（乙～3T）", a="乙変電所", b="3T（甲線）", util="kansai", latest=None):
    return {"utility": util, "name": name, "from_node": a, "to_node": b, "fiscal_year": fy, "voltage_kv": kv, "is_latest": latest or str(fy == "2025"),
            "flow_mean_mw": "10", "flow_p95_abs_mw": "30", "flow_max_abs_mw": "40", "n_obs": "8760", "source_flow": f"x/line_{fy}_06.csv"}


def load(tmp_path, monkeypatch, *rows):
    f = tmp_path / "line_observations.csv"
    with f.open("w", encoding="utf-8", newline="") as h:
        w = csv.DictWriter(h, COLS)
        w.writeheader()
        w.writerows(rows)
    monkeypatch.setattr(E, "OBS", f)
    return [(o["kv"], o.get("kv_fy")) for o in E.load_obs()]


def test_same_line_takes_the_published_voltage(tmp_path, monkeypatch):
    # 全角の数字・「~」と「～」の違いと、向きの入れ替わりは、同じ線とみなす
    old = [row("2018", "275.0", name="甲線（乙～３T）", b="３T（甲線）"), row("2022", "275.0")]
    assert load(tmp_path, monkeypatch, *old, row("2025", name="甲線(乙~3T)", a="3T(甲線)", b="乙変電所")) == [(275.0, 2022)]


def test_nothing_is_guessed(tmp_path, monkeypatch):
    for old in (row("2022", "275.0", name="甲線（丙～3T）"),                    # 同じ線の別の区間
                row("2022", "275.0", b="丁変電所"),                             # 名前は同じで、両端が違う
                row("2022", "275.0", util="chubu"),                             # 別の会社
                row("2022")):                                                   # 前の年度にも電圧が無い
        assert [math.isnan(kv) for kv, fy in load(tmp_path, monkeypatch, old, row("2025"))] == [True]
    two = (row("2021", "154.0"), row("2022", "275.0"))                          # 年度によって電圧が違う
    assert math.isnan(load(tmp_path, monkeypatch, *two, row("2025"))[0][0])


def test_a_voltage_in_the_new_table_is_kept(tmp_path, monkeypatch):
    assert load(tmp_path, monkeypatch, row("2022", "154.0"), row("2025", "275.0")) == [(275.0, None)]


def test_public_file_keeps_lines_apart():
    """区間まで入った線名と両端が同じ観測の線は 1 つだけ。関西は 1 つの年度にそろっている"""
    lines = json.loads((Path(__file__).resolve().parents[1] / "docs/data/flow_map/obs_compare.json").read_text(encoding="utf-8"))["lines"]
    k = [r for r in lines if r["util"] == "kansai"]
    ids = [E.same_line({"utility": r["util"], "name": r["name"], "from_node": r["from"], "to_node": r["to"]}) for r in k]
    assert len(ids) == len(set(ids)) and len({r["fy"] for r in k}) == 1
    assert all(r["kv_fy"] < r["fy"] for r in k if "kv_fy" in r)
