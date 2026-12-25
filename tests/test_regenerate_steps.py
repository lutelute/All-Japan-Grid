"""作り直しの手順(scripts/regenerate_all.py)の、段の依存と並列の流し方。段の中身(重い計算)は呼ばない。"""
import json
import os
import sys

import pytest

from scripts import regenerate_all as ra
from scripts.regenerate_all import STEPS, Task, dependencies, run_tasks, stale_reads, step_tasks
from src.cim import core as cim_core

NAMES = [name for name, _argv, _heavy in STEPS]


def sh(line: str) -> tuple:
    return (("/bin/sh", "-c", line),)


def run(tasks, jobs, tmp_path, **kw):
    return run_tasks(tasks, jobs, root=str(tmp_path), log_dir=str(tmp_path / "logs"), **kw)


# ── 依存の宣言 ─────────────────────────────────────────────────────────────
def test_every_step_declares_what_it_reads_and_writes():
    assert set(ra.STEP_IO) == set(NAMES) and len(NAMES) == len(set(NAMES))


def test_dependencies_have_no_cycle_and_cover_the_known_order():
    deps = dependencies(step_tasks())
    at = {n: i for i, n in enumerate(NAMES)}
    assert all(at[d] < at[n] for n in NAMES for d in deps[n])       # いつも前の段を待つ = 輪が無い
    net = {"build_editor_data", "substation_properties", "build_structures", "apply_capacity_sources"}
    for step in ("run_full_powerflow", "n1_screening", "export_matpower_canonical", "export_cim_canonical"):
        assert net <= deps[step], step
    assert {"build_static_site", "substation_properties", "export_substations"} <= deps["export_map_tiers"]
    assert "run_full_powerflow" in deps["gen_sld"] and "n1_screening" in deps["export_n1_pages"]
    assert deps["build_editor_data"] == set()                       # いちばん長い段は、はじめから流す
    assert "explain_fragments" in deps["substation_properties"]     # 読み終わる前に、正典に書き足さない


def test_no_step_reads_what_only_a_later_step_writes():
    """後ろの段しか書かないファイルを読む段は、1 回前の作り直しの結果を読む。1 回で正しい結果にならない"""
    tasks = step_tasks()
    assert stale_reads(tasks) == []
    # 2026-12-24 までの順(地図の段が、基底の公開ファイルより前)なら見つかる
    moved = [t for t in tasks if t.name != "export_map_tiers"]
    moved.insert(0, next(t for t in tasks if t.name == "export_map_tiers"))
    assert ("export_map_tiers", "docs/data/regions.json", "build_static_site") in stale_reads(moved)


def test_patterns_overlap_only_when_they_can_name_the_same_file():
    assert ra._overlaps("a/b.json", "a/b.json") and not ra._overlaps("a/b.json", "a/c.json")
    assert ra._overlaps("a/*", "a/b/c.json") and ra._overlaps("a/n1_*.json", "a/*") and not ra._overlaps("a/*", "b/*")
    assert ra.expand(("x/{r}.json",))[0] == "x/hokkaido.json" and ra.expand(("d/",)) == ["d/*"]


# ── 流し方 ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("jobs", [1, 4])
def test_every_step_runs_once_after_the_steps_it_waits_for(tmp_path, jobs):
    """本物の段の名前と依存で、中身だけを「始めと終わりを書く」に替えて流す"""
    log = tmp_path / "order.txt"
    tasks = [Task(t.name, sh(f"echo start {t.name} >> {log}; echo end {t.name} >> {log}"), t.reads, t.writes) for t in step_tasks()]
    res = run(tasks, jobs, tmp_path)
    lines = log.read_text().split("\n")[:-1]
    assert sorted(lines) == sorted(f"{x} {n}" for n in NAMES for x in ("start", "end"))
    for n, ds in dependencies(tasks).items():
        assert all(lines.index(f"end {d}") < lines.index(f"start {n}") for d in ds), n
    assert {r["status"] for r in res.values()} == {"ok"} and set(res) == set(NAMES)


def test_nothing_new_starts_after_a_failure(tmp_path):
    out = tmp_path / "out.txt"
    tasks = [Task("slow", sh(f"sleep 0.4; echo slow >> {out}"), seconds=9),         # 失敗したとき、走っている
             Task("bad", sh(f"echo partial; exit 3; echo never >> {out}"), writes=("x",), seconds=5),
             Task("after_bad", sh(f"echo after_bad >> {out}"), reads=("x",)),
             Task("other", sh(f"echo other >> {out}"))]
    res = run(tasks, 2, tmp_path)
    assert res["bad"]["status"] == "rc=3" and res["slow"]["status"] == "ok"         # 走っていた段は終わるのを待つ
    assert out.read_text() == "slow\n" and set(res) == {"slow", "bad"}


def test_keep_going_skips_only_the_steps_that_wait_for_the_failure(tmp_path):
    tasks = [Task("bad", sh("exit 1"), writes=("x",)), Task("after_bad", sh("true"), reads=("x",)), Task("other", sh("true"))]
    res = run(tasks, 1, tmp_path, keep_going=True)
    assert set(res) == {"bad", "other"} and res["other"]["status"] == "ok"


def test_commands_of_a_step_stop_at_the_first_failure(tmp_path):
    out = tmp_path / "out.txt"
    res = run([Task("a", (*sh("exit 2"), *sh(f"echo ran >> {out}")))], 1, tmp_path)
    assert res["a"]["status"] == "rc=2" and not out.exists()


def test_default_jobs_is_capped_by_cores(monkeypatch):
    monkeypatch.delattr(ra.os, "sched_getaffinity", raising=False)
    for cores, want in ((1, 1), (2, 2), (4, 4), (64, 4), (None, 1)):
        monkeypatch.setattr(ra.os, "cpu_count", lambda: cores)
        assert ra.default_jobs() == want


# ── 命令の終わり方 ─────────────────────────────────────────────────────────
@pytest.fixture
def small(tmp_path, monkeypatch):
    """2 段だけの作り直し(b は a の出力を読む)。返り値は、段を替えて main() を流す関数"""
    stamp = tmp_path / "MODEL_VERSION.json"
    stamp.write_text('{"model_version": "old", "osm_snapshot": 1}')
    py = "import pathlib, sys; [pathlib.Path(p).write_text('x') for p in sys.argv[1:]]"

    def main(a_argv, *args):
        monkeypatch.setattr(ra, "ROOT", str(tmp_path))
        monkeypatch.setattr(ra, "MODEL_VERSION_PATH", str(stamp))
        monkeypatch.setattr(ra, "LOG_DIR", str(tmp_path / "logs"))
        monkeypatch.setattr(ra, "missing_tracked_inputs", lambda: [])
        monkeypatch.setattr(ra, "STEPS", [("a", a_argv, False), ("b", [sys.executable, "-c", py, "b.txt"], False)])
        monkeypatch.setattr(ra, "STEP_IO", {"a": ((), ("a.txt",)), "b": (("a.txt",), ("b.txt",))})
        monkeypatch.setattr(sys, "argv", ["regenerate_all.py", *args])
        ra.main()
    main.write, main.stamp, main.dir = lambda *files: [sys.executable, "-c", py, *files], stamp, tmp_path
    return main


def test_failure_exits_nonzero_and_leaves_the_stamp(small):
    with pytest.raises(SystemExit) as e:
        small([sys.executable, "-c", "raise SystemExit(1)"], "--jobs", "2")
    assert e.value.code == 1 and '"old"' in small.stamp.read_text() and not (small.dir / "b.txt").exists()


def test_success_updates_only_its_own_fields_of_the_stamp(small):
    small(small.write("a.txt"), "--jobs", "2")
    text = small.stamp.read_text()
    assert '"osm_snapshot": 1' in text and '"old"' not in text and (small.dir / "b.txt").exists()


def test_stamp_only_keeps_when_and_how_long_the_last_run_took(small):
    """出力を作り直さないので、作り直した日時と段ごとの秒数は残す(秒数は、次に段を並べるときに使う)"""
    before = {"model_version": "old", "git_dirty": True, "generated_at": "2026-01-02T03:04:05+00:00",
              "steps": {"a": {"status": "ok", "elapsed_s": 12.5}}}
    small.stamp.write_text(json.dumps(before))
    small([sys.executable, "-c", "raise SystemExit(1)"], "--stamp-only")            # 段を流せば失敗する
    after = json.loads(small.stamp.read_text())
    assert after["model_version"] != "old" and after["git_dirty"] is False
    assert (after["generated_at"], after["steps"]) == (before["generated_at"], before["steps"])


def test_steps_see_the_version_of_this_run_before_it_is_recorded(small, monkeypatch):
    """版の記録は全段が成功してから書く。CIM の見出しは、その前でも今回の日時と版になる"""
    monkeypatch.delenv("AJG_MODEL_STAMP", raising=False)
    show = "import os, pathlib; pathlib.Path('a.txt').write_text(os.environ['AJG_MODEL_STAMP'])"
    small([sys.executable, "-c", show])
    seen, stamp = json.loads((small.dir / "a.txt").read_text()), json.loads(small.stamp.read_text())
    assert seen == {k: stamp[k] for k in ("model_version", "generated_at")}
    assert "AJG_MODEL_STAMP" not in os.environ                      # 渡すのは段にだけ
    monkeypatch.setenv("AJG_MODEL_STAMP", '{"model_version": "abc1234", "generated_at": "2026-01-02T03:04:05+00:00"}')
    info = cim_core.load_model_info()
    assert (info.created, info.version, cim_core.model_version_tag()) == ("2026-01-02T03:04:05Z", 2026010203, "abc1234")


def test_check_io_finds_undeclared_files(small, capsys):
    small(small.write("a.txt"), "--check-io")                       # 申告どおりなら通る
    with pytest.raises(SystemExit) as e:
        small(small.write("a.txt", "c.txt"), "--check-io")
    assert e.value.code == 1 and "a: 申告に無いファイルを書いた c.txt" in capsys.readouterr().err


def test_check_io_finds_undeclared_reads_of_another_steps_output(tmp_path):
    read = "import pathlib; pathlib.Path('a.txt').read_text(); pathlib.Path('base.txt').read_text()"
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "base.txt").write_text("x")                         # どの段も書かない入力は、申告しなくてよい
    tasks = [Task("a", sh("true"), writes=("a.txt",)), Task("b", ((sys.executable, "-c", read),))]
    run(tasks, 1, tmp_path, trace_dir=str(tmp_path / "trace"))
    assert ra.undeclared_io(tasks, str(tmp_path / "trace"), str(tmp_path)) == ["b: 申告に無いファイルを読んだ a.txt"]
