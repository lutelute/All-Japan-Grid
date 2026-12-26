"""派生物の作り直し(scripts/regenerate_derived.py)の、段の表と、古いかどうかの決め方。段の中身(重い計算)は呼ばない。"""
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import regenerate_derived as rd
from scripts.regenerate_all import _share, dependencies, expand, stale_reads, step_tasks
from src.powerflow import day_state

NAMES = [t.name for t in rd.DERIVED]


# ── 段の表 ───────────────────────────────────────────────────────────────
def test_table_has_no_cycle_and_no_stale_read():
    deps, at = dependencies(rd.DERIVED), {n: i for i, n in enumerate(NAMES)}
    assert len(at) == len(NAMES)
    assert all(at[d] < at[n] for n in NAMES for d in deps[n])
    assert stale_reads(rd.DERIVED) == []
    # 日別断面 → 桁を落とす → 公表の実績と比べる、の順(--days で、断面の計算は基準のあと)
    assert "day_flows" in deps["flow_map_slim"] and {"flow_map_slim", "day_flows"} <= deps["obs_compare"]
    with_days = dependencies([rd.DERIVED[NAMES.index("flow_map_base")], *rd.day_tasks(["20260101", "20260102"]),
                              rd.DERIVED[NAMES.index("day_flows")]])
    assert with_days["day_20260101"] == {"flow_map_base"} and {"day_20260101", "day_20260102"} <= with_days["day_flows"]


def test_commands_name_scripts_that_exist():
    paths = [a for t in rd.DERIVED for argv in t.commands for a in argv if a.endswith(".py") and a.startswith(("scripts/", "tests/"))]
    assert len(paths) >= 20 and [p for p in paths if not (rd.ROOT / p).exists()] == []


def test_derived_files_are_not_written_by_regenerate_all():
    """同じファイルを両方が書くと、regenerate_all.py を流すたびに派生物が消える"""
    for t in rd.DERIVED:
        for step in step_tasks():
            assert not _share(expand(t.writes), expand(step.writes)), (t.name, step.name)


def test_every_stage_has_a_fingerprint():
    """段を足したら、1 度流して控えを作る。日別断面は、断面に書いてある網の署名で見る"""
    stages = rd.load_record()
    assert set(stages) == set(NAMES) - {"day_flows"}
    assert all("docs/data/built/all.json" in s["inputs"] for n, s in stages.items() if n in ("ybus_matrices", "sensitivity", "keitouzu"))
    names = {n for s in stages.values() for n in (*s["inputs"], *s.get("local", {}))}
    assert not [n for n in names if n.startswith(("/", "~", ".."))] and not names & set(rd.RUNNERS)


# ── 指紋 ─────────────────────────────────────────────────────────────────
MAKE = """import json, pathlib
from scripts.helper import scale
n = json.loads(pathlib.Path("canon.json").read_text())["n"]
pathlib.Path("out.json").write_text(str(n // 10 * scale()))
"""
COUNT = 'import pathlib\npathlib.Path("{0}").write_text(pathlib.Path("{1}").read_text())\nprint("ran {0}")\n'


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """正典 canon.json から out.json、そこから next.json を作る小さなリポジトリ。secret.json は手元だけの表も読む"""
    files = {"canon.json": '{"n": 10}', "scripts/helper.py": "def scale():\n    return 2\n", "scripts/make.py": MAKE,
             "scripts/next.py": COUNT.format("next.json", "out.json"), ".gitignore": "data/external/\nlogs/\n",
             "scripts/secret.py": COUNT.format("secret.json", "canon.json") + 'open("data/external/secret.csv").read()\n',
             "data/external/secret.csv": "1", "docs/data/unread.json": "{}"}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.setattr(rd, "ROOT", tmp_path)
    monkeypatch.setattr(rd, "DERIVED", [
        rd.Derived("make", (rd.py("scripts/make.py"),), writes=("out.json",)),
        rd.Derived("next", (rd.py("scripts/next.py"),), reads=("out.json",), writes=("next.json",)),
        rd.Derived("secret", (rd.py("scripts/secret.py"),), writes=("secret.json",), needs=("data/external/secret.csv",))])
    return tmp_path


def old() -> dict:
    stages = rd.load_record()
    return {t.name: why for t in rd.DERIVED if (why := rd.why_old(t, stages))}


def test_check_fails_until_the_changed_input_is_rebuilt(repo, capsys):
    assert rd.main(["--check"]) == 1                                # 控えが無い
    assert rd.main([]) == 0 and rd.main(["--check"]) == 0
    capsys.readouterr()
    assert rd.main([]) == 0 and "ran" not in capsys.readouterr().out    # 古い物が無ければ何も流さない
    (repo / "docs/data/unread.json").write_text("[]")               # どの段も読まないファイル
    assert rd.main(["--check"]) == 0
    (repo / "canon.json").write_text('{"n": 11}')
    assert rd.main(["--check"]) == 1 and old() == {"make": ["canon.json"], "secret": ["canon.json"]}
    assert rd.main([]) == 0 and old() == {}
    assert "ran next.json" not in capsys.readouterr().out           # make の出力が同じ(11 // 10 = 1)なら、次の段は流さない
    (repo / "canon.json").write_text('{"n": 20}')
    assert rd.main([]) == 0 and "ran next.json" in capsys.readouterr().out and (repo / "next.json").read_text() == "4"


def test_code_counts_but_comments_and_blank_lines_do_not(repo):
    rd.main([])
    (repo / "scripts/helper.py").write_text("# 説明\n\ndef scale():   # 倍率\n    # 2 倍\n    return 2\n")
    assert old() == {}
    (repo / "scripts/helper.py").write_text("def scale():\n    return 3\n")
    assert old() == {"make": ["scripts/helper.py"]}                 # 読み込んだモジュールも入力
    text = b'x = """a\n\n# not a comment\n"""\n'
    assert rd._code_only(text) == text.rstrip(b"\n") + b"\n"        # 文字列の中の空行と # は残す


def test_stage_run_inside_the_script_is_old_only_when_its_function_changes(repo, monkeypatch):
    """処理が regenerate_derived.py の中にある段は、段の表を直しても古くならず、その関数を直すと古くなる"""
    def gate():
        return "a"

    def changed():
        return "b"
    task, stages = rd.Derived("gate", (rd.py(f"{rd.THIS} --run-ybus-gate"),)), {}
    monkeypatch.setitem(rd.RUNS, "ybus-gate", gate)
    stages["gate"] = rd.fingerprint(task, str(repo))
    assert list(stages["gate"]["inputs"]) == [f"{rd.THIS}#ybus-gate"] and rd.why_old(task, stages) == []
    monkeypatch.setitem(rd.RUNS, "ybus-gate", changed)
    assert rd.why_old(task, stages) == [f"{rd.THIS}#ybus-gate"]


def test_stage_without_its_local_input_is_skipped_with_a_reason(repo, capsys):
    rd.main([])
    assert set(rd.load_record()["secret"]["local"]) == {"data/external/secret.csv"}
    (repo / "data/external/secret.csv").write_text("2")
    assert old() == {"secret": ["data/external/secret.csv"]}        # 手元にあれば比べる
    (repo / "data/external/secret.csv").unlink()
    assert rd.main(["--check"]) == 0                                # 無い環境(CI)では、追跡している入力だけを比べる
    (repo / "canon.json").write_text('{"n": 30}')
    assert rd.main([]) == 0 and "飛ばした(手元だけ: data/external/secret.csv が無い)" in capsys.readouterr().out
    assert old() == {"secret": ["canon.json"]} and rd.main(["--check"]) == 1
    both = rd.Derived("x", (), needs=("data/external/secret.csv", rd.STRUCTURES), tools=("no-such-tool",))
    assert rd.why_not_here(both) == (f"手元だけ: data/external/secret.csv が無い / {rd.STRUCTURES} が無い。regenerate_all.py が作る"
                                     " / 道具が無い: no-such-tool")


def test_failure_stops_the_stages_that_wait_and_is_not_recorded(repo):
    rd.main([])
    before = rd.load_record()
    (repo / "canon.json").write_text('{"n": "bad"}')                # make は失敗し、secret は通る
    assert rd.main(["--jobs", "2"]) == 1
    after = rd.load_record()
    assert after["make"] == before["make"] and after["next"] == before["next"] and after["secret"] != before["secret"]
    assert (repo / "next.json").read_text() == "2" and list(old()) == ["make"]


def test_input_changed_while_running_is_not_recorded(repo, capsys):
    (repo / "scripts/next.py").write_text(COUNT.format("next.json", "out.json") + "open('canon.json').read()\n"
                                          "import os, time; os.utime('canon.json', (time.time() + 5,) * 2)\n")
    assert rd.main(["--only", "make", "next"]) == 1 and "next" not in rd.load_record()
    assert "next: 流している間に入力が変わった canon.json" in capsys.readouterr().err


def test_local_input_missing_from_the_table_is_reported(repo, monkeypatch, capsys):
    monkeypatch.setattr(rd, "DERIVED", [rd.Derived("secret", (rd.py("scripts/secret.py"),), writes=("secret.json",))])
    assert rd.main([]) == 1 and "needs に無い data/external/secret.csv" in capsys.readouterr().err
    assert rd.load_record() == {}


def test_only_runs_even_when_fresh_and_a_changed_command_is_old(repo, monkeypatch, capsys):
    rd.main([])
    capsys.readouterr()
    assert rd.main(["--only", "next"]) == 0
    out = capsys.readouterr().out
    assert "ran next.json" in out and "ran secret.json" not in out
    monkeypatch.setattr(rd, "DERIVED", [rd.Derived("make", (rd.py("scripts/make.py --new"),), writes=("out.json",))])
    assert old() == {"make": ["段の命令"]}


# ── 日別断面 ─────────────────────────────────────────────────────────────
@pytest.fixture
def days(tmp_path, monkeypatch):
    monkeypatch.setattr(rd, "ROOT", tmp_path)
    for d in (rd.DAYS, rd.DAYS_TMP):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / rd.FLOW / "meta.json").write_text(json.dumps({i: {"sig": "new", "model_sig": "m"} for i in rd.ISLANDS}))
    dates = [f"{rd.today() - dt.timedelta(days=k):%Y%m%d}" for k in range(5, -1, -1)]
    (tmp_path / rd.DAYS / "manifest.json").write_text(json.dumps({"dates": dates}))

    def write(folder, day, sig, model="m", hour=f"手法:{day_state.METHOD}"):
        (tmp_path / folder / f"{day}.json").write_text(json.dumps(
            {"islands": {i: {"base_sig": sig, "model_sig": model} for i in rd.ISLANDS}, "hour_inputs": {"0": hour}}))
    for d in dates:
        write(rd.DAYS, d, "old")
    return tmp_path, dates, write


def test_today_is_the_date_in_japan(monkeypatch):
    """CI の時計は UTC。日本の朝 9 時まで前の日になり、直近 30 日が 1 日ずれて、計算し直していない日まで見てしまう"""
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2026, 1, 1, 20, tzinfo=dt.timezone.utc).astimezone(tz)
    monkeypatch.setattr(rd.dt, "datetime", Clock)
    assert f"{rd.today()}" == "2026-01-02"


def test_days_are_installed_only_when_all_are_computed(days):
    root, dates, write = days
    target = rd.recent_days()
    assert target == dates[:-2]                                     # 今日と昨日は毎時の処理が計算する
    assert rd.old_days(target) == target
    assert "4 日ぶんが前の網の計算" in rd.why_old(rd.Derived("day_flows", ()), {})[0]
    for d in target[:2]:
        write(rd.DAYS, d, "new")
    assert rd.why_old(rd.Derived("day_flows", ()), {}) == [f"2 日ぶんが前の網の計算({target[2]}〜{target[3]})。--days 2 で計算し直す"]
    (root / rd.DAYS_PLAN).write_text(json.dumps({"dates": target, "allow_missing_inputs": False}))
    for d in target[:-1]:
        write(rd.DAYS_TMP, d, "new")
    with pytest.raises(SystemExit) as e:                            # 1 日欠けている
        rd.run_install_days()
    assert target[-1] in str(e.value) and rd.old_days(target) == target[2:]
    write(rd.DAYS_TMP, target[-1], "new")
    rd.run_install_days()
    assert rd.old_days(target) == [] and rd.why_old(rd.Derived("day_flows", ()), {}) == []
    assert json.loads((root / rd.DAYS / "manifest.json").read_text())["dates"] == dates


def test_day_is_old_when_the_plants_or_the_method_changed(days):
    """線の並びが同じでも、発電所のつなぎ先・発電の置き方・公表の発電所の対応表が変われば、計算し直す"""
    _root, _dates, write = days
    day, now = rd.recent_days()[-1], day_state.marks()
    good = f"組:a|手法:{now['手法']}|需要:tokyo|収支:実績|機:264|表:{now['表']}"
    write(rd.DAYS, day, "new", hour=good)
    assert rd.old_days([day]) == []
    write(rd.DAYS, day, "new", hour=good.rsplit("|", 1)[0])          # ユニット別の実績が無い時刻に「表」は付かない
    assert rd.old_days([day]) == []
    for change in ({"model": "前の発電所"}, {"model": None}, {"hour": good.replace(now["手法"], "a4")},
                   {"hour": good.replace(now["表"], "00000000")}, {"hour": "組:a|需要:tokyo"}):
        write(rd.DAYS, day, "new", **{"hour": good, **change})
        assert rd.old_days([day]) == [day], change


def test_day_that_lost_published_actuals_is_not_installed(days):
    """公表の取得に失敗しても計算は通る。使えた実績が前より減った断面で、公開中の断面を置き換えない"""
    root, dates, _write = days
    day = rd.recent_days()[-1]

    def put(folder, sig, **hours):
        doc = {"islands": {i: {"base_sig": sig, "model_sig": "m"} for i in rd.ISLANDS},
               "hour_inputs": {h[1:]: f"手法:{day_state.METHOD}|{x}" for h, x in hours.items()}}
        (root / folder / f"{day}.json").write_text(json.dumps(doc))
    put(rd.DAYS, "old", h22="組:a|需要:okinawa,tokyo|燃料:tokyo|収支:計画|機:264")
    put(rd.DAYS_TMP, "new", h22="組:b|需要:tokyo|燃料:tokyo|収支:実績|機:260", h23="組:b|需要:tokyo|燃料:")
    assert rd.lost_actuals(day) == ["22 時の需要 okinawa"]
    (root / rd.DAYS_PLAN).write_text(json.dumps({"dates": [day], "allow_missing_inputs": False}))
    with pytest.raises(SystemExit) as e:
        rd.run_install_days()
    assert f"{day}: 22 時の需要 okinawa" in str(e.value) and rd.old_days([day]) == [day]
    (root / rd.DAYS_PLAN).write_text(json.dumps({"dates": [day], "allow_missing_inputs": True}))
    rd.run_install_days()
    assert rd.old_days([day]) == []


DAY = """import argparse, json, pathlib
ap = argparse.ArgumentParser(); ap.add_argument("--date"); ap.add_argument("--from-store", action="store_true"); ap.add_argument("--out-dir")
a = ap.parse_args()
zones = json.loads(pathlib.Path("logs/published.json").read_text())[a.date]             # 公表の代わり。"" なら計算に失敗する
print("ran", a.date)
pathlib.Path(f"data/realtime/denkiyoho_{a.date}.json").read_text()
pathlib.Path("data/external/occto/hks/units.csv").read_text()
assert zones and not (pathlib.Path(a.out_dir) / f"{a.date}.json").exists()
meta = json.loads(pathlib.Path("docs/data/flow_map/meta.json").read_text())["east"]
islands = {i: {"base_sig": meta["sig"], "model_sig": meta["model_sig"]} for i in ("hokkaido", "east", "west", "okinawa")}
hours = {"0": "手法:%s|需要:" + zones}
(pathlib.Path(a.out_dir) / f"{a.date}.json").write_text(json.dumps({"islands": islands, "hour_inputs": hours}))
""" % day_state.METHOD


def test_days_option_resumes_and_installs_all_at_once(days, monkeypatch, capsys):
    """--days: 1 日でも失敗したら何も入れ替えない。もう一度流すと、済んだ日は計算し直さず、全部を入れて後ろの段まで流す"""
    root, dates, _write = days
    a, b, c = dates[1:4]                                            # 直近 3 日(今日と昨日を除く)
    here = Path(rd.__file__).parent
    (root / "scripts").mkdir()
    (root / "data/realtime").mkdir(parents=True)
    for f in ("regenerate_all.py", "regenerate_derived.py"):        # 入れ替える段が、別のプロセスで呼ぶ
        (root / "scripts" / f).write_text((here / f).read_text(encoding="utf-8"), encoding="utf-8")
    (root / "src/powerflow").mkdir(parents=True)                    # 断面が古いかの判定
    (root / "src/powerflow/day_state.py").write_text(Path(day_state.__file__).read_text(encoding="utf-8"), encoding="utf-8")
    (root / "scripts/export_day_flows.py").write_text(DAY)
    for f in ("slim", "compare"):
        (root / f"scripts/{f}.py").write_text(f"print('ran {f}')")
    (root / "data/external/occto/hks").mkdir(parents=True)          # AJG_HKS_DIR の既定の置き場
    (root / "data/external/occto/hks/units.csv").write_text("")
    for d in (a, b, c):
        for f in ("denkiyoho", "fuelmix"):
            (root / f"data/realtime/{f}_{d}.json").write_text("{}")
        (root / rd.DAYS / f"{d}.json").write_text(json.dumps({"islands": {}, "hour_inputs": {"0": "需要:tohoku,tokyo"}}))
    (root / ".gitignore").write_text("logs/\ndata/realtime/\ndata/external/\n")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.setattr(rd, "DERIVED", [
        rd.Derived("day_flows", (rd.py("scripts/regenerate_derived.py --run-install-days"),), reads=(rd.DAYS_TMP, *rd.FLOW_BASE), writes=(rd.DAYS,),
                   needs=("AJG_HKS_DIR",)),
        rd.Derived("flow_map_slim", (rd.py("scripts/slim.py"),), reads=(rd.DAYS,), writes=(rd.DAYS,)),
        rd.Derived("obs_compare", (rd.py("scripts/compare.py"),), reads=(rd.DAYS,))])

    monkeypatch.delenv("AJG_HKS_DIR", raising=False)

    def go(zones, *args):
        (root / "logs/published.json").write_text(json.dumps(zones))
        rc = rd.main(["--days", "3", "--jobs", "2", *args])
        out = capsys.readouterr().out
        return rc, sorted(x.split()[-1] for x in out.split("\n") if x.strip().startswith("ran ")), rd.old_days([a, b, c])
    full = {a: "tohoku,tokyo", b: "tohoku,tokyo", c: "tohoku,tokyo"}
    assert go({**full, b: ""}) == (1, [a, b, c], [a, b, c])         # b の計算が失敗
    assert go({**full, b: "tokyo"}) == (1, [b], [a, b, c])          # b の実績が前より少ない
    assert set(rd.load_record(rd.DAYS_RECORD)[f"day_{a}"]["local"]) >= {"AJG_HKS_DIR/units.csv", f"data/realtime/denkiyoho_{a}.json"}
    assert go(full) == (0, [b, "compare", "slim"], [])              # b だけを計算し直し、3 日とも入れて、後ろの段も流す
    assert go(full) == (0, [a, b, c, "compare", "slim"], [])        # 入れ替えたら、後ろの段は古くなくても流す


def test_day_sections_are_not_run_without_the_days_option(capsys):
    with pytest.raises(SystemExit) as e:                            # 何も流さずに成功で終わらない
        rd.main(["--only", "day_flows"])
    assert e.value.code == 2 and "--days を付けたときだけ" in capsys.readouterr().err


def test_check_needs_only_the_standard_library():
    """--check は、数値計算のライブラリを入れない CI のジョブでも動く"""
    code = ("import sys; sys.argv=['x', '--list']; from scripts import regenerate_derived as r; r.main(); "
            "print([m for m in ('numpy', 'pandas', 'pandapower', 'shapely', 'networkx') if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], cwd=rd.ROOT, capture_output=True, text=True, check=True).stdout
    assert out.strip().endswith("[]")
