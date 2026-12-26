"""トラックA(信頼性)のゲート — 再現 DAG(Snakefile)・OSM 断面時刻・検証行列の形を固定する。

国際ベンチマーク(docs/reports/international_benchmark_2026-06-27.md)で自認した劣位
「raw OSM→成果物のワンコマンド DAG 無し」「OSM 断面時刻未記録」の解消を、
消えないようにテストで押さえる。重い計算はしない(テキスト検査と小さな走査だけ)。
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SNAKEFILE = ROOT / "Snakefile"
MODEL_VERSION = ROOT / "docs" / "data" / "MODEL_VERSION.json"
DATAPACKAGE = ROOT / "datapackage.json"
RECORD = ROOT / "scripts" / "record_osm_snapshot.py"
VERIFY = ROOT / "scripts" / "ci" / "verify_matrix.py"
WORKFLOW = ROOT / ".github" / "workflows" / "verify.yml"

# regenerate_all の STEPS のうち、正典を組んで輸出の前まで進む段(順序も固定する)。
# 2026-12-24 まで、組んだあとの all.json に接続・回線数・電圧を書き足す段が 12 並んでいた。作り直すたびに
# 消えるので順番どおりに当て直す必要があり、当て忘れの事故(2026-08-15・2026-10-21)が起きた。直しを基底の
# データへ移して無くした。ここに段を足すときは、基底のデータで表せないかを先に考える。
CHAIN = ["build_structures", "build_editor_data", "explain_fragments", "substation_properties", "built_ready"]
EXPORTS = ["subsld_pages", "map_tiers", "gen_sld", "full_powerflow",
           "national_overview", "matpower", "cim", "static_site",
           "capacity_sources", "generators", "pages_editor", "version_stamp", "all", "light"]


def _rules(text: str) -> dict[str, str]:
    """rule 名 → 本文(次の rule まで)。"""
    out, names = {}, [m for m in re.finditer(r"^rule (\w+):", text, re.M)]
    for i, m in enumerate(names):
        end = names[i + 1].start() if i + 1 < len(names) else len(text)
        out[m.group(1)] = text[m.end():end]
    return out


def test_snakefile_declares_every_rule():
    text = SNAKEFILE.read_text(encoding="utf-8")
    rules = _rules(text)
    for r in CHAIN + EXPORTS:
        assert r in rules, f"Snakefile に rule {r} が無い"


def test_intervention_chain_is_sentinel_linked_in_order():
    """介入チェーンは .stamps センチネルで**一列に**繋がっていること。"""
    rules = _rules(SNAKEFILE.read_text(encoding="utf-8"))
    for prev, cur in zip(CHAIN[:-1], CHAIN[1:]):
        body = rules[cur]
        m_in = re.search(r"input:\s*f?\"\{STAMP\}/(\S+?)\.done\"", body)
        assert m_in, f"rule {cur} の input がセンチネルでない"
        prev_out = re.search(r"output:\s*touch\(f?\"\{STAMP\}/(\S+?)\.done\"\)", rules[prev])
        assert prev_out, f"rule {prev} の output がセンチネルでない"
        assert m_in.group(1) == prev_out.group(1), \
            f"{prev} -> {cur} の依存が繋がっていない ({prev_out.group(1)} != {m_in.group(1)})"


def test_exports_depend_on_built_ready():
    rules = _rules(SNAKEFILE.read_text(encoding="utf-8"))
    for r in ("subsld_pages", "map_tiers", "gen_sld", "full_powerflow", "cim"):
        assert "built_ready.done" in rules[r], f"rule {r} が built_ready に依存していない"


def test_snakefile_parses_with_snakemake_if_available():
    exe = shutil.which("snakemake")
    if exe is None:
        pytest.skip("snakemake が PATH に無い(uv run --with snakemake で手動確認)")
    p = subprocess.run([exe, "-n", "--cores", "1", "-s", str(SNAKEFILE)],
                       cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-2000:]
    assert "rule all" in p.stdout or "Job stats" in p.stdout


def _record():
    spec = importlib.util.spec_from_file_location("record_osm_snapshot", RECORD)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_record_osm_snapshot_scan_shape():
    """基底の 30 ファイル(10 地域 × 線・変電所・発電所)の全部に、OSM の断面の日時がある。"""
    snap = _record().scan()
    assert snap["n_files_with_timestamp"] == 30 and snap["n_files_without"] == 0, snap["files_without_timestamp"]
    assert snap["oldest"] <= snap["newest"] and len(snap["by_region"]) == 10


def test_scan_reads_the_head_not_the_features(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/tokyo_lines.geojson").write_text('{"fetched_at": "2026-12-21T21:22:51Z", "features": []}')
    (tmp_path / "data/kansai_lines.geojson").write_text('{"features": [{"properties": {"fetched_at": "2099-01-01T00:00:00Z"}}]}')
    snap = _record().scan(str(tmp_path))
    assert (snap["newest"], snap["n_files_with_timestamp"], snap["n_files_without"]) == ("2026-12-21T21:22:51Z", 1, 29)


def test_osm_snapshot_is_stamped_in_model_version_and_datapackage():
    """記録が、いまの基底の日時と同じ。OSM を取り直したのに scripts/record_osm_snapshot.py を流し忘れると落ちる。"""
    m = _record()
    snap = m.scan()
    assert json.loads(MODEL_VERSION.read_text(encoding="utf-8"))["osm_snapshot"] == snap
    assert json.loads(DATAPACKAGE.read_text(encoding="utf-8"))["osm_snapshot"] == m.summary(snap)


def test_verify_matrix_gate_passes_on_committed_reports_and_fails_on_regression(tmp_path):
    """検証行列ゲートは committed の実測で PASS し、非収束や電圧崩壊で FAIL すること。"""
    spec = importlib.util.spec_from_file_location("verify_matrix", VERIFY)
    vm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vm)
    # 両島とも「上限を守る解」の記録で決めた下限(北海道は 2026-11-15 から、沖縄は 2026-12 から)
    hok = json.loads((ROOT / "docs/reports/uc_pf_built_hokkaido_sel_2026-12-26.json")
                     .read_text(encoding="utf-8"))
    oki = json.loads((ROOT / "docs/reports/uc_pf_built_okinawa_sel_2026-12-26.json")
                     .read_text(encoding="utf-8"))
    merged = {"meta": hok["meta"], "islands": {**hok["islands"], **oki["islands"]}}
    good = tmp_path / "good.json"
    good.write_text(json.dumps(merged), encoding="utf-8")
    assert vm.main(["--report", str(good)]) == 0

    bad = json.loads(json.dumps(merged))
    h = next(iter(bad["islands"]["hokkaido"]["hours"].values()))
    h["solver"] = "dc_fallback"
    badp = tmp_path / "bad.json"
    badp.write_text(json.dumps(bad), encoding="utf-8")
    assert vm.main(["--report", str(badp)]) == 1, "dc_fallback を見逃した"

    bad2 = json.loads(json.dumps(merged))
    next(iter(bad2["islands"]["okinawa"]["hours"].values()))["vm_min"] = 0.80
    bad2p = tmp_path / "bad2.json"
    bad2p.write_text(json.dumps(bad2), encoding="utf-8")
    assert vm.main(["--report", str(bad2p)]) == 1, "電圧崩壊を見逃した"

    # 上限を外した解に戻ったら、電圧が高く出ても落とす(09-02 の 0.8555 はこの種の解だった)
    for isl in ("hokkaido", "okinawa"):
        bad3 = json.loads(json.dumps(merged))
        h3 = next(iter(bad3["islands"][isl]["hours"].values()))
        h3["q_lims_enforced"], h3["vm_min"], h3["vm_min_66kv_up"] = False, 0.96, 0.96
        bad3p = tmp_path / f"bad3_{isl}.json"
        bad3p.write_text(json.dumps(bad3), encoding="utf-8")
        assert vm.main(["--report", str(bad3p)]) == 1, f"上限を外した解への逆戻りを見逃した({isl})"

    # 22・33 kV の鎖の下で、66 kV 以上の網が下がったら落とす
    bad4 = json.loads(json.dumps(merged))
    next(iter(bad4["islands"]["hokkaido"]["hours"].values()))["vm_min_66kv_up"] = 0.82
    bad4p = tmp_path / "bad4.json"
    bad4p.write_text(json.dumps(bad4), encoding="utf-8")
    assert vm.main(["--report", str(bad4p)]) == 1, "66 kV 以上の網の電圧低下を見逃した"

    assert vm.main(["--report", str(tmp_path / "missing.json")]) == 2


def test_verify_workflow_is_light_and_gated():
    """verify.yml は east/west フルを載せず、ゲートスクリプトを必ず通ること。"""
    yaml = pytest.importorskip("yaml")
    d = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = d["jobs"]["full-ac-light"]["steps"]
    runs = "\n".join(s.get("run", "") for s in steps)
    assert "scripts/uc_to_pf_built.py" in runs and "--islands hokkaido okinawa" in runs
    assert "scripts/ci/verify_matrix.py" in runs
    assert "--islands east" not in runs and "--islands west" not in runs, \
        "east/west フルは重いので verify.yml に載せない"
    assert d["jobs"]["full-ac-light"]["timeout-minutes"] <= 40


# ── 手順の抜けを防ぐ(2026-10-21) ───────────────────────────────────────────
# #47(apply_mixed_voltage_circuits)は 2026-09-22 に正典へ当てたのに STEPS に無く、regen すると
# 消える状態だった(docs/reports/regenerate_reproducibility_2026-10-21.md)。正典を書き換える
# scripts/apply_*.py は全部 STEPS に入れる。入れないものは理由をここに書く。
NOT_IN_STEPS = {
    # 旧系譜の data/{region}_lines_supplement.geojson に書く(正典 all.json ではない)。人の承認つきで手で回す
    "apply_connections.py",
}
# 正典を後から書き換えていた段(2026-12-24 に退役)。直しは基底のデータへ移した。昔の値で上書きしないよう、
# いまの正典への --write は止める(test_retired_steps_refuse_to_write_the_canon)
RETIRED = {
    "apply_tepco_connections.py", "apply_disclosure_v2.py", "route_disclosure_edges.py",
    "hunt_fragment_osm_bridges.py", "hunt_fragment_osm_chains.py", "hunt_fragment_third_wave.py",
    "apply_node_hygiene.py", "apply_mixed_voltage_circuits.py", "apply_circuit_sources.py",
    "apply_satellite_connections.py", "apply_voltage_corrections.py",
}


def _step_names_and_scripts():
    src = (ROOT / "scripts" / "regenerate_all.py").read_text(encoding="utf-8")
    block = src[src.index("STEPS = ["):src.index("\n]\n", src.index("STEPS = ["))]
    names = re.findall(r'^\s*\("(\w+)",', block, re.M)
    scripts = set(re.findall(r'"scripts/([\w/]+\.py)"', block))
    return names, scripts


def test_every_apply_script_is_in_steps():
    _, scripts = _step_names_and_scripts()
    for p in sorted((ROOT / "scripts").glob("apply_*.py")):
        if p.name in NOT_IN_STEPS | RETIRED:
            continue
        assert p.name in scripts, f"{p.name} が regenerate_all の STEPS に無い(regen で介入が消える)"


def test_sourced_capacity_is_applied_before_the_power_flow():
    """潮流・N-1・配布ケースは、出典つきの発電容量を docs/data/plants_all.geojson から引く。後ろの段で作ると、
    1 回前の作り直しの容量で解くことになる(2026-12-24 に順番を入れ替えた)。"""
    names, _ = _step_names_and_scripts()
    assert names.index("build_static_site") < names.index("apply_capacity_sources") < names.index("export_generators")
    rules = _rules(SNAKEFILE.read_text(encoding="utf-8"))
    for step, rule in (("export_generators", "generators"), ("run_full_powerflow", "full_powerflow"),
                       ("n1_screening", "n1_screening"), ("export_matpower_canonical", "matpower"),
                       ("export_cim_canonical", "cim_canonical")):
        assert names.index("apply_capacity_sources") < names.index(step), step
        assert "capacity_sources.done" in rules[rule], rule


def test_retired_steps_refuse_to_write_the_canon():
    _, scripts = _step_names_and_scripts()
    assert not RETIRED & scripts
    for name in sorted(RETIRED):
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / name), "--write"], cwd=ROOT,
                           env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True)
        assert r.returncode == 2 and "退役した段" in r.stderr, (name, r.stderr[-300:])


def test_steps_follow_the_chain_order():
    """STEPS の介入の段は CHAIN と同じ順(Snakefile と regenerate_all がずれない)。"""
    names, _ = _step_names_and_scripts()
    chain = [c for c in CHAIN if c != "built_ready"]   # built_ready は Snakefile だけの合流点
    missing = [c for c in chain if c not in names]
    assert not missing, f"STEPS に無い段: {missing}"
    pos = [names.index(c) for c in chain]
    assert pos == sorted(pos), chain
