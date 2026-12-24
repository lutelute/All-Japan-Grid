"""潮流マップの基準を作り直したとき、過去の日別断面を線の鍵で並べ直す(scripts/rekey_day_flows.py)。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("rekey_day_flows", ROOT / "scripts" / "rekey_day_flows.py")
rk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rk)


def test_values_follow_keys_and_new_lines_are_blank():
    old = ["a", "b", "c"]
    new = ["c", "x", "a"]                 # b は消え、x は新しい
    day = {"p": [[1] * 24, [2] * 24, [None] * 24], "ld": [[10] * 24, [20] * 24, [None] * 24],
           "base_sig": "old", "coverage": 0.67, "ac_hours": [0]}
    out = rk.remap(day, old, new, "new", "2026-11-17")
    assert out["p"] == [[None] * 24, None, [1] * 24]
    assert out["ld"][2] == [10] * 24 and out["ld"][1] is None
    assert out["base_sig"] == "new"
    assert out["rekey"]["from_sig"] == "old" and out["rekey"]["n_mapped"] == 2
    assert out["coverage"] == round(1 / 3, 4)      # 値の入った行は a だけ
    assert day["base_sig"] == "old"                 # 元は変えない


def test_mapped_share_counts_the_old_lines_that_survive():
    assert rk.mapped_share(["a", "b", "c", "d"], ["d", "x", "a"]) == 0.5
    assert rk.mapped_share([], ["a"]) == 0.0


def test_it_refuses_to_write_when_most_lines_are_gone(monkeypatch, capsys, tmp_path):
    """網を組み直して鍵が残らないときは、当時の値を捨てないよう、書かずに止まる。"""
    import json
    (tmp_path / "days").mkdir()
    old = {"meta.json": {i: {"sig": "old"} for i in rk.ISLANDS}}
    new_meta = {i: {"sig": "new"} for i in rk.ISLANDS}
    (tmp_path / "meta.json").write_text(json.dumps(new_meta))
    feats = lambda ks: {"features": [{"properties": {"k": k}} for k in ks]}   # noqa: E731
    for i in rk.ISLANDS:
        old[f"flows_{i}.geojson"] = feats(["a", "b", "c", "d"])
        (tmp_path / f"flows_{i}.geojson").write_text(json.dumps(feats(["a", "x", "y"])))
    day = {"islands": {i: {"p": [[1]] * 4, "ld": [[1]] * 4, "base_sig": "old"} for i in rk.ISLANDS}}
    p = tmp_path / "days" / "20260101.json"
    p.write_text(json.dumps(day))
    monkeypatch.setattr(rk, "FM", tmp_path)
    monkeypatch.setattr(rk, "_git_json", lambda ref, rel: old[rel.rsplit("/", 1)[1]])
    monkeypatch.setattr("sys.argv", ["rekey_day_flows.py", "--old-ref", "x", "--write"])
    assert rk.main() == 1
    assert json.loads(p.read_text()) == day                # 元のまま
    assert "計算し直す" in capsys.readouterr().err
    monkeypatch.setattr("sys.argv", ["rekey_day_flows.py", "--old-ref", "x", "--write", "--min-mapped", "0.2"])
    assert rk.main() == 0
    assert json.loads(p.read_text())["islands"]["east"]["base_sig"] == "new"
