"""CIM/CGMES Level 2 を正典(docs/data/built)から書き出し、cim2pp で読み戻して解ける(2026-10-21).

それまで CIM は地域別のスナップ済みの網(旧系譜)からしか書けなかった
(docs/reports/project_structure_2026-10-21.md の D4)。--topology canonical は配布ケースと同じ
正典の網を 4 島ごとに組む。CI では沖縄だけを往復させる。

2026-12-24: 1 回線・1 台ずつの機器で書く形に変えたので、行の数ではなく、回線数・台数の合計と読み戻した数を比べる。
zip・元の網との差・正典の番号への戻りも確かめる。
"""
import html
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("pandapower")

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ("EQ", "TP", "SSH", "SV", "GL")


@pytest.fixture(scope="module")
def okinawa(tmp_path_factory):
    """沖縄を 1 回だけ書いて読み戻す。返り値は (書き先, 画面の出力, 索引の行)。"""
    out = tmp_path_factory.mktemp("cim")
    r = subprocess.run([sys.executable, "scripts/export_cim_level2.py", "--topology", "canonical",
                        "--regions", "okinawa", "--out-dir", str(out), "--verify"],
                       cwd=ROOT, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT)},
                       timeout=600)
    assert r.returncode == 0, r.stderr[-2000:]
    idx = json.loads((out / "cim_level2_index.json").read_text(encoding="utf-8"))
    return out, r.stdout, idx["regions"][0]


def test_canonical_okinawa_round_trips(okinawa):
    _out, stdout, row = okinawa
    assert "okinawa    OK" in stdout, stdout[-1500:]
    nodes = json.loads((ROOT / "docs" / "data" / "built" / "all.json").read_text(encoding="utf-8"))["nodes"]
    assert row["region"] == "okinawa" and row["buses"] == sum(n["region"] == "okinawa" for n in nodes) > 100
    assert row["lineage"].startswith("canonical")


def test_round_trip_is_the_same_network(okinawa):
    """zip のまま読み戻した網が、元の網と同じ数・同じ解になる。"""
    _out, _stdout, row = okinawa
    detail = row["verify_detail"]
    assert detail["files"] == ["okinawa_L2.zip", "AllJapan_BD.zip"]
    assert detail["dangling"] == detail["duplicated"] == 0 and detail["references"] > 5000
    assert abs(detail["difference"]["vm_pu"]) < 1e-6
    assert abs(detail["difference"]["va_degree"]) < 1e-4
    assert abs(detail["difference"]["loss_mw"]) < 1e-3
    back = detail["read_back"]
    # 線は回線の数だけ、変圧器は台数だけ増える。ほかは 1 対 1
    assert back["line"] == row["circuits"] > row["lines"] - sum(row["skipped_line_rows"].values())
    assert back["trafo"] == row["transformer_units"] >= row["trafos"]
    assert back["gen"] + back["sgen"] == row["machines"] == row["gens"]
    assert {t: back[t] for t in ("bus", "load", "shunt", "ext_grid", "ward")} == {
        "bus": row["buses"], "load": row["loads"], "shunt": row["shunts"], "ext_grid": row["ext_grids"],
        "ward": row["equivalent_injections"]}
    assert row["warnings"] == []


def test_structure_of_the_canon(okinawa):
    """変電所は 1 つではなく、分岐点は変電所にならない。どの点も変電所か線路のどちらかに入る。"""
    _out, _stdout, row = okinawa
    assert row["substations"] > 50 and row["junctions"] > 20 and row["line_containers"] > 50
    assert row["substations"] + row["junctions"] <= row["buses"]
    assert row["own_base_voltages"] == []       # 正典の電圧は、全部が境界のファイルにある


def test_files_lead_back_to_the_canon(okinawa):
    """TopologicalNode と ACLineSegment の説明にある番号(canon=…)は、正典の点と枝の番号。"""
    out, _stdout, _row = okinawa
    built = json.loads((ROOT / "docs" / "data" / "built" / "all.json").read_text(encoding="utf-8"))
    nodes, edges = {n["id"] for n in built["nodes"]}, {e["id"] for e in built["edges"]}
    canon = re.compile(r"<cim:IdentifiedObject.description>canon=([^;<]+)")

    def ids(profile, cls):
        text = (out / f"okinawa_L2_{profile}.xml").read_text(encoding="utf-8")
        blocks = re.findall(rf"<cim:{cls} .*?</cim:{cls}>", text, re.S)
        found = [canon.search(b) for b in blocks]
        assert blocks and all(found), cls
        return {html.unescape(m[1]) for m in found}

    assert ids("TP", "TopologicalNode") <= nodes
    assert ids("EQ", "ACLineSegment") <= edges


def test_zip_is_the_same_as_the_xml(okinawa):
    out, _stdout, row = okinawa
    with zipfile.ZipFile(out / "okinawa_L2.zip") as zf:
        assert zf.namelist() == [f"okinawa_L2_{p}.xml" for p in PROFILES]
        for name in zf.namelist():
            assert zf.read(name) == (out / name).read_bytes(), name
    assert row["zip"]["bytes"] == (out / "okinawa_L2.zip").stat().st_size


def test_tracked_canonical_sample_is_present():
    """リポジトリに置く見本(沖縄)は正典の網から書いたもの。"""
    d = ROOT / "dist" / "cim_canonical"
    for p in PROFILES:
        assert (d / f"okinawa_L2_{p}.xml").is_file(), p
    idx = json.loads((d / "cim_level2_index.json").read_text(encoding="utf-8"))
    assert all(r.get("lineage", "").startswith("canonical") for r in idx["regions"])
