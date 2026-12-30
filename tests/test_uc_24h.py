"""潮流マップの UC 24 時間値(p24・ld24)が、空のまま公開されないことを検査する。

2026-11-17 に基準(flows_<島>.geojson)を作り直したとき、UC の 24 時刻を結合し直す段が手順に無く、p24 が全線から
消えた。画面は p_mw(1 断面)を 24 時刻ぶん出し続け、obs_compare.json の UC の側は 12-07 から空だった。
どちらも誰も止めなかったので、空なら書かずに止まるようにした。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FM = ROOT / "docs" / "data" / "flow_map"
ISLANDS = ("hokkaido", "east", "west", "okinawa")


@pytest.mark.parametrize("island", ISLANDS)
def test_every_line_has_24_hours(island):
    fs = json.loads((FM / f"flows_{island}.geojson").read_text(encoding="utf-8"))["features"]
    for key in ("p24", "ld24"):
        bad = sum(1 for f in fs if len([x for x in f["properties"].get(key) or [] if x is not None]) != 24)
        assert bad == 0, f"{island}: {key} が 24 時刻そろっていない線 {bad}/{len(fs)} — REPRODUCIBILITY.md の手順 7"
    # 全線が同じ値の 24 個なら、時刻で変わる値が入っていない
    assert sum(1 for f in fs if len(set(f["properties"]["p24"])) > 1) > len(fs) / 2


def test_all_islands_use_the_same_uc_answer():
    meta = json.loads((FM / "meta.json").read_text(encoding="utf-8"))
    ucs = [meta[i].get("uc") for i in ISLANDS]
    assert all(ucs), "meta.json に UC の答えの記録が無い(基準だけ作り直した?)"
    assert len({u["sig"] for u in ucs}) == 1


def test_utilization_table_uses_the_same_uc_answer():
    """右下の稼働率の表も、線の 24 時間値と同じ答えから作ること(別のシナリオの答えのままだった)。"""
    d = json.loads((FM / "uc_utilization.json").read_text(encoding="utf-8"))
    uc = json.loads((FM / "meta.json").read_text(encoding="utf-8"))["west"]["uc"]
    assert (d["scenario"], d["uc"]["sig"]) == (uc["scenario"], uc["sig"]), "export_flow_map_data.py --uc-utilization で作り直す"
    ans = json.loads((ROOT / "data" / "uc" / f"uc_answer_{uc['scenario']}.json").read_text(encoding="utf-8"))["output_mw"]
    for h in range(24):
        assert sum(g["dispatch24_mw"][h] for g in d["groups"].values()) == pytest.approx(sum(v[h] for _, v in ans if v), abs=5)


def test_page_reads_dc_hours():
    """直流の値になっている時刻は meta.json から出す。画面に時刻やシナリオの名前を書き込まない。"""
    s = (ROOT / "docs" / "flow_map.html").read_text(encoding="utf-8")
    assert "dc_hours" in s and 'id="dcnote"' in s and "17〜19" not in s
    assert "UC稼働率(fy2023" not in s


def test_compare_has_uc_side():
    d = json.loads((FM / "obs_compare.json").read_text(encoding="utf-8"))
    assert d["scorecard"]["groups"]["all"]["uc"], "UC の側の成績が空"
    n = sum(1 for r in d["lines"] if not r.get("uc"))
    assert n == 0, f"UC の側の値が無い線 {n}/{len(d['lines'])}"


UC = {"scenario": "t", "sig": "a" * 12}


def _ts(keys, val=1.04, uc=UC, hours=24):
    return {"hours": list(range(hours)), "uc": uc, "keys": keys, "names": keys, "in_service": [True] * len(keys),
            "solver": {str(h): "ac" for h in range(hours)}, "p_mw": [[val] * hours for _ in keys], "loading": [[2.06] * hours for _ in keys]}


@pytest.fixture
def merge(tmp_path, monkeypatch):
    from scripts import merge_powerjp_timeseries as m
    ts, fm = tmp_path / "ts", tmp_path / "fm"
    ts.mkdir()
    fm.mkdir()
    monkeypatch.setattr(m, "TS", ts)
    monkeypatch.setattr(m, "FM", fm)
    for i in ISLANDS:
        (fm / f"flows_{i}.geojson").write_text(json.dumps(
            {"features": [{"properties": {"k": k, "name": k, "p_mw": 0}} for k in ("k1", "k2")]}))
        (ts / f"flows_ts_{i}.json").write_text(json.dumps(_ts(["k2", "k1", "k3"])))     # 並びも本数も違ってよい
    (fm / "meta.json").write_text(json.dumps({i: {"sig": "s"} for i in ISLANDS}))
    m.snap = lambda: {p.name: p.read_text() for p in sorted(fm.iterdir())}
    return m


def test_merge_joins_by_key(merge):
    assert merge.main([]) == 0
    f = json.loads((merge.FM / "flows_west.geojson").read_text())["features"]
    assert f[0]["properties"]["p24"] == [1.0] * 24 and f[1]["properties"]["ld24"] == [2.1] * 24
    assert json.loads((merge.FM / "meta.json").read_text())["west"] == {"sig": "s", "uc": {**UC, "dc_hours": []}}


@pytest.mark.parametrize("name, ts, why", [
    ("missing", None, "が無い"),
    ("other_grid", _ts(["k1", "k9"]), "UC の出力に無い線 1/2"),
    ("no_keys", {**_ts(["k1", "k2"]), "keys": None}, "鍵が無い"),
    ("one_hour", _ts(["k1", "k2"], hours=1), "24 時刻そろっていない"),
    ("not_converged", {**_ts(["k1", "k2"]), "p_mw": [[None] + [1.0] * 23, [1.0] * 24]}, "値の無い時刻がある線 1/2"),
    ("other_uc", _ts(["k1", "k2"], uc={"scenario": "t", "sig": "b" * 12}), "UC の答えが違う"),
])
def test_merge_writes_nothing_when_incomplete(merge, capsys, name, ts, why):
    """1 島でもそろわなければ、ほかの島も含めて何も書かない。"""
    p = merge.TS / "flows_ts_okinawa.json"
    p.unlink() if ts is None else p.write_text(json.dumps(ts))
    before = merge.snap()
    assert merge.main([]) == 1
    assert why in capsys.readouterr().err
    assert merge.snap() == before


def test_merge_stops_at_dc_hours(merge, capsys):
    """直流に落ちた時刻は、そのつもりで入れるときだけ通す。入れたら meta.json に時刻が残る。"""
    ts = _ts(["k1", "k2"])
    ts["solver"]["17"] = "dc_fallback"
    (merge.TS / "flows_ts_west.json").write_text(json.dumps(ts))
    before = merge.snap()
    assert merge.main([]) == 1 and merge.snap() == before
    assert "交流で解けていない時刻 [17]" in capsys.readouterr().err
    assert merge.main(["--allow-dc"]) == 0
    assert json.loads((merge.FM / "meta.json").read_text())["west"]["uc"]["dc_hours"] == [17]


def test_compare_refuses_empty_uc(tmp_path, monkeypatch):
    from scripts import export_obs_compare as c
    (tmp_path / "flows_west.geojson").write_text(json.dumps({"features": [
        {"properties": {"k": "a", "p24": [1] * 24}}, {"properties": {"k": "b"}}]}))
    (tmp_path / "meta.json").write_text("{}")
    monkeypatch.setattr(c, "FM", tmp_path)
    with pytest.raises(SystemExit, match="p24.*1/2"):
        c.model_series("west")


def test_uc_answer_is_reused(tmp_path, monkeypatch):
    """置いた答えを読めば、解き直さずに同じ指紋になること。発電機の並びが違う答えは受けないこと。"""
    from types import SimpleNamespace as NS

    from scripts import uc_to_pf_built as u
    from src.uc.models import GeneratorSchedule, InterconnectionFlow, UCResult
    calls = []

    def solve(_):
        calls.append(1)
        return UCResult(status="Optimal", schedules=[GeneratorSchedule(generator_id="g1", power_output_mw=[1.5, -2.0])],
                        interconnection_flows=[InterconnectionFlow("ic", [3.0, 4.0])], regional_spill_mw={"r": [0.0, 1.0]})
    monkeypatch.setattr(u, "solve_uc", solve)
    scn = NS(generators=[NS(id="g1"), NS(id="g2")], to_uc_parameters=lambda: None)
    p = tmp_path / "uc.json"
    a, ia = u.uc_answer(scn, "s", p)
    b, ib = u.uc_answer(scn, "s", p)
    assert len(calls) == 1 and ia == ib
    assert [s.power_output_mw for s in b.schedules] == [[1.5, -2.0]] and b.regional_spill_mw == {"r": [0.0, 1.0]}
    assert b.interconnection_flows[0].flow_mw == [3.0, 4.0]
    with pytest.raises(SystemExit):
        u.uc_answer(NS(generators=[NS(id="g2")]), "s", p)
