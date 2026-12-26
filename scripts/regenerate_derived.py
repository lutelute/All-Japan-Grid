#!/usr/bin/env python3
"""regenerate_all.py のあとに、正典から作るほかの出力(派生物)を、古くなった物だけ作り直す。

地図のタイル・数値の Ybus・感度・潮流マップの基準・点検の記録など、regenerate_all.py の段に入っていない物を DERIVED に
並べてある。依存の順に並列で流す(流し方は regenerate_all.py と同じ)。1 段が失敗したら、その段を待つ段は流さず、
関係の無い段は最後まで流して、終了コード 1 で終わる。

  PYTHONPATH=. python scripts/regenerate_derived.py            # 古い物を作り直す
  PYTHONPATH=. python scripts/regenerate_derived.py --list     # 一覧と、それぞれが古いかどうか
  PYTHONPATH=. python scripts/regenerate_derived.py --check    # 古い物だけを出し、あれば終了コード 1(何も流さない)
  PYTHONPATH=. python scripts/regenerate_derived.py --only ybus_matrices sensitivity   # 選んだ物を、古くなくても流す
  PYTHONPATH=. python scripts/regenerate_derived.py --days     # 日別断面(直近 30 日)も計算し直す(1 日 6〜8 分)

古いかどうかの決め方:
- 段を流すたびに、その段が実際に読んだファイルを記録し、sha256 を docs/data/derived_fingerprints.json に控える。
  いまのファイルと違えば「古い」。入力の一覧は人が書かないので、スクリプトの読むファイルが増えても漏れない
- コードは、その段が実際に読み込んだモジュールだけを、コメントと空行を除いて比べる。段を流す側(このファイルと
  regenerate_all.py)は数えない。このファイルの中に処理がある段は、その関数だけを比べる
- git の外の入力(公表の表・鉄塔つきの OSM の抽出)は、手元にあるときだけ比べる。無い環境ではその段を流せないので、
  「手元だけ」と理由を付けて飛ばす。追跡している入力は比べるので、流せない環境(CI)の --check でも作り直し忘れが分かる
- 日別断面は、計算に使った網の署名(base_sig・model_sig)が、いまの基準(docs/data/flow_map/meta.json)と同じか、発電の置き方の版と
  公表の発電所の対応表が、いまと同じかを見る。
  --days は仮の置き場(logs/regenerate/days/)で計算し、全部の日ができてから入れ替える。途中で失敗しても、もう一度流せば
  済んだ日は計算し直さない。使えた公表の実績が、いまの断面より少ない日があれば入れ替えない
- ライブラリや道具(pandapower・tippecanoe など)の版が変わったことは見ない。流し直すときは --all を付ける
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import inspect
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tokenize
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.regenerate_all import (  # noqa: E402
    ISLANDS, Task, default_jobs, expand, matches, print_times, run_tasks, traced_io, undeclared_io)
from src.powerflow.day_state import is_current  # noqa: E402

RECORD = "docs/data/derived_fingerprints.json"
THIS = "scripts/regenerate_derived.py"
RUNNERS = (THIS, "scripts/regenerate_all.py")       # 段を流す側。段の表を直すたびに古くならないよう、入力に数えない
MODEL_VERSION = "docs/data/MODEL_VERSION.json"
FLOW = "docs/data/flow_map/"
DAYS, DAYS_TMP = FLOW + "days/", "logs/regenerate/days/"
DAYS_PLAN, DAYS_RECORD = DAYS_TMP + "plan.json", DAYS_TMP + "inputs.json"      # 入れ替える日と、計算し終えた日の入力の指紋
KEEP_DAYS = 30                          # 日別断面のうち、公開ページに載る日数

# 毎時の処理(scripts/realtime_cycle.sh)が書き換えるファイル。入力に数えると 1 時間ごとに「古い」になるので数えない
HOURLY = ("docs/data/realtime/", DAYS, FLOW + "*_now_*", FLOW + "now_meta.json", FLOW + "occto_today.json", FLOW + "pulse*")

# 置き場を環境変数で変えられる、git の外の入力(既定の置き場。None は既定なし)
LOCAL_DIRS = {"AJG_OSM_RAW_TOWERS": None, "AJG_OCCTO_DIR": "data/external/occto", "AJG_HKS_DIR": "data/external/occto/hks"}


@dataclass(frozen=True)
class Derived(Task):
    """派生物の 1 段。reads には、ほかの段が書くファイル・自分で書き足すファイル・フォルダの一覧(*)だけを書く"""
    what: str = ""              # 作る物
    needs: tuple = ()           # 無いと流せない、git の外の入力(LOCAL_DIRS の名前か、リポジトリの中のパス)
    tools: tuple = ()           # 要る道具


def py(line: str) -> tuple:
    return (sys.executable, *line.split())


# 4 つの島の網を組む段が使う、git の外の入力の代わり。変電所の構造 DB は追跡している集計で、地点需要の表は
# MODEL_VERSION.json に残る sha で比べる(どちらも CI には無い)
STRUCTURES, STRUCTURES_SUM = "data/structures/hokkaido.json", "data/structures/summary.json"
POINT_DEMAND = "data/external/system_disclosure/normalized/point_demand.csv"
OBSERVATIONS = "data/external/system_disclosure/normalized/line_observations.csv"
FLOW_BASE = (FLOW + "flows_{i}.geojson", FLOW + "gens_{i}.geojson", FLOW + "meta.json")
OCCTO_LINES = FLOW + "occto_lines.json"
KEITOUZU = "docs/reports/keitouzu_"
PYTEST = "-m pytest -q -p no:cacheprovider"

# seconds は 2026-12-24 に 4 本ずつ流したときの秒数(長くかかる段から先に始めるために使う)
DERIVED = [
    Derived("map_tiles", (py("scripts/build_map_gl_tiles.py"),), tools=("tippecanoe",), seconds=4,
            writes=tuple(f"docs/data/map/{x}" for x in ("grid.pmtiles", "grid_gl.json", "names_en.json")), what="地図のタイル"),
    Derived("occto_bridges", (py("scripts/regenerate_derived.py --run-occto-bridges"),), seconds=1,
            reads=(OCCTO_LINES,), writes=(OCCTO_LINES,), what="潮流マップで、OCCTO の線路の一覧の切れ目をつなぐモデルの線"),
    Derived("desk_demos", (py("scripts/build_desk_demos.py"),), reads=(OCCTO_LINES,), seconds=5,
            writes=("docs/demos/canon_recipe.html", "docs/demos/grid_assembly.html"), what="desk のデモのページ"),
    Derived("flow_map_base", (py("scripts/export_flow_map_data.py"),), reads=(MODEL_VERSION, STRUCTURES_SUM), seconds=221,
            writes=(*FLOW_BASE, FLOW + "uc_utilization.json"), needs=(STRUCTURES, POINT_DEMAND, OBSERVATIONS),
            what="潮流マップの基準(4 島の潮流と、網の署名)"),
    Derived("day_flows", (py("scripts/regenerate_derived.py --run-install-days"),), reads=(DAYS_TMP, *FLOW_BASE), writes=(DAYS,),
            needs=(STRUCTURES, POINT_DEMAND, "AJG_OCCTO_DIR", "AJG_HKS_DIR"), what=f"日別断面(直近 {KEEP_DAYS} 日。--days のときだけ流す)"),
    Derived("flow_map_slim", (py("scripts/slim_flow_map.py"),), reads=(FLOW_BASE[0], DAYS), writes=(FLOW + "flows_*", DAYS),
            seconds=37, what="潮流マップと日別断面の桁を落とす"),
    Derived("obs_compare", (py("scripts/export_obs_compare.py"),), reads=(*FLOW_BASE, DAYS, STRUCTURES_SUM), seconds=84,
            writes=(FLOW + "obs_compare.json",), needs=(STRUCTURES, OBSERVATIONS), what="潮流マップの、公表の潮流実績との比べ"),
    Derived("obs_local", (py("scripts/export_obs_local.py"),), writes=(FLOW + "obs_local.json",), needs=(OBSERVATIONS,), seconds=1,
            what="公表の潮流実績の年統計(潮流マップと系統計画のページが、線名で引く)"),
    Derived("uc_gate", (py("scripts/uc_to_pf_built.py --islands hokkaido okinawa --out logs/regenerate/verify_matrix.json"),
                        py("scripts/ci/verify_matrix.py --report logs/regenerate/verify_matrix.json")),
            reads=(STRUCTURES_SUM,), needs=(STRUCTURES,), seconds=45, what="検査: 北海道・沖縄の断面が、決めた電圧と潮流の範囲で解ける"),
    *(Derived(f"island_test_{i}", (("env", "AJGRID_SLOW_TESTS=1", *py(f"{PYTEST} tests/test_canonical_islands.py -k {i}")),),
              reads=(STRUCTURES_SUM,), needs=(STRUCTURES,), seconds=sec, what=f"検査: {ja}の潮流が、試験に控えた値と合う")
      for i, ja, sec in (("hokkaido", "北海道", 15), ("east", "東日本", 84), ("west", "西日本", 115), ("okinawa", "沖縄", 11))),
    Derived("attach_tests", (py(f"{PYTEST} tests/test_gen_attach_modes.py"),), reads=(STRUCTURES_SUM,), needs=(STRUCTURES,),
            seconds=129, what="検査: 発電機のつなぎ方ごとの潮流が、控えた値と合う"),
    Derived("route_audit", (py("scripts/audit_route_connectivity.py"),), needs=("AJG_OSM_RAW_TOWERS",), seconds=8,
            writes=("docs/data/route_audit/audit.json", "docs/reports/route_connectivity_audit_*"), what="つながりの点検の層"),
    Derived("osm_routes", (py("scripts/export_osm_routes.py"),), writes=("docs/data/osm_routes/",), needs=("AJG_OSM_RAW_TOWERS",),
            seconds=12, what="OSM の路線と鉄塔の数"),
    Derived("disclosed_connections", (py("scripts/check_disclosed_connections.py"),), seconds=5,
            needs=("data/external/complete_net/disclosed_connections.jsonl",), what="点検: 公表の接続のとおりにつながっている組の数"),
    Derived("junction_trafos", (py("scripts/audit_junction_trafos.py"),), needs=(STRUCTURES,), seconds=78,
            reads=("docs/data/route_audit/mixed_kv_review.json", STRUCTURES_SUM),
            writes=("docs/data/route_audit/junction_trafos.json", "docs/data/route_audit/mixed_kv_review.json"),
            what="変電所でない所で電圧の級が会う点の点検"),
    Derived("keitouzu", (py("scripts/keitouzu/adjudicate_xwalk.py --date {date}"),
                         py("scripts/keitouzu/crosscheck_keitouzu.py --date {date}"),
                         py("scripts/keitouzu/export_divergent_geojson.py --report " + KEITOUZU + "crosscheck_{date}.json"),
                         py("scripts/keitouzu/gen_adjudication_queue.py --date {date}")),
            writes=(*(f"{KEITOUZU}{x}_*" for x in ("xwalk_adjudication", "crosscheck", "adjudication_queue")),
                    "docs/data/keitouzu_divergent.geojson"),
            needs=("data/external/keitouzu",), seconds=2, what="open-keitouzu との突合(報告と、地図の層)"),
    Derived("fragment_worklist", (py("scripts/build_fragment_worklist.py"),), writes=("docs/data/fragments/worklist.json",),
            what="離れた塊の一覧"),
    Derived("ybus_matrices", (py("scripts/gen_ybus_numeric.py"), py("scripts/regenerate_derived.py --run-ybus-gate")),
            reads=(STRUCTURES_SUM,), writes=("dist/ybus/",), needs=(STRUCTURES,), seconds=77,
            what="数値の Ybus と、その関門(条件数)の合否"),
    Derived("sensitivity", (py("scripts/sensitivity/build_sensitivity.py"),), reads=(MODEL_VERSION, STRUCTURES_SUM),
            writes=("dist/sensitivity/",), needs=(STRUCTURES, POINT_DEMAND), seconds=277, what="線路の感度(PTDF・LODF など)"),
    Derived("ybus_figures", (py("scripts/gen_ybus_from_db.py"),), seconds=4,
            writes=("docs/assets/analysis/ybus/", "docs/assets/analysis/ybus_*.png"), what="Ybus の図"),
    Derived("ybus_gif", (py("scripts/regenerate_derived.py --run-ybus-gif"),), tools=("ffmpeg", "gifsicle"), seconds=3,
            writes=("docs/assets/gif/ybus_build.gif", "docs/assets/gif/_build_frames/"), what="Ybus が組み上がる動く絵"),
    Derived("doc_numbers", (py("-m cogapp -I . -r README.md DATA_CATALOG.md docs/DATASET.md"),), seconds=5,
            writes=("README.md", "DATA_CATALOG.md", "docs/DATASET.md"), what="README と目録の数"),
    Derived("reports_index", (py("scripts/build_reports_index.py"),), reads=("docs/reports/*.md",),
            writes=("docs/reports/INDEX.md",), what="報告の索引"),
]


# ── 指紋 ─────────────────────────────────────────────────────────────────
def locate(label: str) -> Path | None:
    """入力の名前から場所を返す。先頭が LOCAL_DIRS の名前なら、その環境変数の指すフォルダの中。決まらなければ None"""
    first, _, rest = label.partition("/")
    if first in LOCAL_DIRS:
        base = os.environ.get(first) or LOCAL_DIRS[first]
        return ROOT / base / rest if base else None
    return ROOT / label


def _code_only(data: bytes) -> bytes:
    """Python のコードから、コメントと、文字列の外の空行を除く(説明だけの直しで、作り直しにならないように)"""
    text = data.decode("utf-8")
    lines: list[str | None] = text.split("\n")
    for t in tokenize.generate_tokens(io.StringIO(text).readline):
        row, col = t.start[0] - 1, t.start[1]
        if t.type == tokenize.COMMENT:
            lines[row] = lines[row][:col].rstrip() or None
        elif t.type == tokenize.NL and not (lines[row] or "").strip():
            lines[row] = None
    return "\n".join(x for x in lines if x is not None).encode("utf-8")


@lru_cache(maxsize=None)
def _digest(label: str, _stat) -> str:
    data = locate(label).read_bytes()
    if label == MODEL_VERSION:          # 時刻・所要秒数・git の版は、流すたびに変わるので除く
        d = json.loads(data)
        data = json.dumps({k: d.get(k) for k in ("osm_snapshot", "external_inputs")}, sort_keys=True).encode()
    elif label.endswith(".py"):
        data = _code_only(data)
    return hashlib.sha256(data).hexdigest()[:16]


def digest(label: str) -> str:
    """入力の指紋。sha256 の先頭 16 桁。無ければ空文字。

    * を含む名前は、当たるファイルの名前と中身をまとめて数える。「THIS#名前」は、--run-<名前> の関数だけを数える
    """
    if "#" in label:
        run = RUNS.get(label.partition("#")[2])
        return hashlib.sha256(_code_only(inspect.getsource(run).encode())).hexdigest()[:16] if run else ""
    if "*" in label:
        found = sorted(f for f in repo_files() if matches(f, (label,)))
        return hashlib.sha256("\n".join(f"{f} {digest(f)}" for f in found).encode()).hexdigest()[:16]
    path = locate(label)
    if not path or not path.is_file():
        return ""
    st = path.stat()
    return _digest(label, (st.st_mtime_ns, st.st_size))


def repo_files() -> set[str]:
    """コミットに入るファイル(追跡している物と、.gitignore に当たらない新しい物)"""
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("git のリポジトリの中で動かす(入力の指紋を、追跡しているファイルから取るため)") from None
    return set(filter(None, out.split("\0")))


def command_text(task) -> list[str]:
    return [" ".join("python" if a == sys.executable else a for a in argv) for argv in task.commands]


def fingerprint(task, trace_dir: str) -> dict:
    """段を流したあとの控え。段が読んだファイル(自分の出力は除く)と、reads に書いてあるファイルの指紋"""
    reads, _ = traced_io(trace_dir, task.name, str(ROOT))
    names = set(expand(task.reads)) | {r for r in reads & repo_files() if not matches(r, task.reads + task.writes + RUNNERS)}
    names |= {f"{THIS}#{name}" for name in RUNS if any(f"--run-{name}" in argv for argv in task.commands)}
    out = {"command": command_text(task),
           "inputs": {n: digest(n) for n in sorted(names) if not matches(n.replace("*", "x"), HOURLY)}}
    local = []
    for need in task.needs:
        path = locate(need)
        if path.is_dir():               # フォルダは、その中の読んだファイルだけを控える
            local += [f"{need}/{r}" for r in traced_io(trace_dir, task.name, str(path))[0]]
        elif need != STRUCTURES:        # 構造 DB は regenerate_all.py が作り直すので、控えない
            local.append(need)
    if local:
        out["local"] = {n: digest(n) for n in sorted(local)}
    return out


def load_record(name: str = RECORD) -> dict:
    path = ROOT / name
    return json.loads(path.read_text(encoding="utf-8"))["stages"] if path.exists() else {}


def save_record(stages: dict, name: str = RECORD) -> None:
    about = "scripts/regenerate_derived.py が書く。派生物を作ったときの入力の指紋(sha256 の先頭 16 桁)。手で直さない"
    path = ROOT / name
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"_about": about, "stages": dict(sorted(stages.items()))}, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)


def today() -> dt.date:
    """日本の今日(CI の時計は UTC なので、日本時間に直す)"""
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()


def recent_days(n: int = KEEP_DAYS) -> list[str]:
    """計算し直す日(古い順)。今日と昨日は毎時の処理が計算し直すので入れない"""
    yesterday = f"{today() - dt.timedelta(days=1):%Y%m%d}"
    dates = json.loads((ROOT / DAYS / "manifest.json").read_text(encoding="utf-8"))["dates"]
    return [d for d in sorted(dates) if d < yesterday][-n:]


def old_days(dates, folder: str = DAYS) -> list[str]:
    """前の網か、前の発電の置き方で計算した時刻が残っている日(ファイルが無い日も入れる)"""
    meta = json.loads((ROOT / FLOW / "meta.json").read_text(encoding="utf-8"))
    paths = {d: ROOT / folder / f"{d}.json" for d in dates}
    return [d for d, p in paths.items() if not (p.exists() and is_current(json.loads(p.read_text(encoding="utf-8")), meta, ISLANDS))]


def lost_actuals(day: str) -> list[str]:
    """仮の置き場の断面で、いまの断面より減った公表の実績(例: 「22 時の需要 okinawa」)。

    公表を取りにいって失敗しても、その区域を既定の需要にして計算は通るので、入れ替える前にここで見つける
    """
    used = []
    for folder in (DAYS_TMP, DAYS):
        path, got = ROOT / folder / f"{day}.json", set()
        hours = json.loads(path.read_text(encoding="utf-8")).get("hour_inputs") or {} if path.exists() else {}
        for hour, sig in hours.items():             # 例: 組:d82c|需要:chubu,tokyo|燃料:tokyo|収支:実績|機:264
            for kind, _, value in (x.partition(":") for x in sig.split("|")):
                if kind in ("需要", "燃料", "収支"):
                    got |= {f"{hour} 時の{kind} {v}" for v in value.split(",") if v not in ("", "計画")}
                else:                               # 組み方の印と発電所の数は、網を変えると変わるので、有るかどうかだけを見る
                    got.add(f"{hour} 時の{kind}")
        used.append(got)
    return sorted(used[1] - used[0])


def why_old(task, stages: dict) -> list[str]:
    """古い理由(変わった入力の名前など)。空なら最新"""
    if task.name == "day_flows":
        dates = recent_days()
        old = old_days(dates)
        return [f"{len(old)} 日ぶんが前の網の計算({old[0]}〜{old[-1]})。--days {len(dates) - dates.index(old[0])} で計算し直す"] if old else []
    rec = stages.get(task.name)
    if rec is None:
        return ["入力の控えが無い(まだ流していない)"]
    out = ["段の命令"] if rec["command"] != command_text(task) else []
    out += [n for n, sha in rec["inputs"].items() if digest(n) != sha]
    out += [n for n, sha in rec.get("local", {}).items() if digest(n) not in ("", sha)]
    out += [f"{w} が無い" for w in expand(task.writes) if "*" not in w and not (ROOT / w).exists()]
    return out


def why_not_here(task) -> str:
    """この環境では流せない理由。流せるなら空文字"""
    lost = [n for n in task.needs if not (locate(n) and locate(n).exists())]
    local, tools = [n for n in lost if n != STRUCTURES], [t for t in task.tools if not shutil.which(t)]
    why = [f"手元だけ: {'、'.join(local)} が無い"] if local else []
    why += [f"{STRUCTURES} が無い。regenerate_all.py が作る"] if STRUCTURES in lost else []
    why += [f"道具が無い: {'、'.join(tools)}"] if tools else []
    return " / ".join(why)


# ── 段の中の処理(単独の命令が無いもの) ───────────────────────────────────────
def run_occto_bridges() -> None:
    from scripts.export_occto_today import bridges
    path = ROOT / OCCTO_LINES
    data = json.loads(path.read_text(encoding="utf-8"))
    data["bridges"] = bridges(data["lines"], data["ics"])
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"つなぎ {len(data['bridges'])} 本 → {OCCTO_LINES}")


def run_ybus_gate() -> None:
    meta = json.loads((ROOT / "dist/ybus/meta.json").read_text(encoding="utf-8"))
    bad = [i for i, m in meta["islands"].items() if not m["gate"]["pass"]]
    if bad:
        raise SystemExit(f"Ybus の関門(src/powerflow/ybus_gate.py)に落ちた島: {', '.join(bad)}")


def run_ybus_gif() -> None:
    frames, tmp = ROOT / "docs/assets/gif/_build_frames", "tmp.gif"
    try:
        subprocess.run([*py("scripts/gen_ybus_from_db.py --build")], cwd=ROOT, check=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "2.5", "-i", "frame_%03d.png", "-vf",
                        "scale=760:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse=dither=none", tmp],
                       cwd=frames, check=True)
        subprocess.run(["gifsicle", "-O3", tmp, "-o", str(frames.parent / "ybus_build.gif")], cwd=frames, check=True)
    finally:
        shutil.rmtree(frames, ignore_errors=True)


def run_install_days() -> None:
    """仮の置き場の日別断面を docs/data/flow_map/days/ へ入れる。計算できていない日か、使えた公表の実績がいまの断面より
    少ない日が 1 日でもあれば、何も入れない"""
    plan = json.loads((ROOT / DAYS_PLAN).read_text(encoding="utf-8"))
    dates = sorted(plan["dates"])
    bad = old_days(dates, DAYS_TMP)
    if bad:
        raise SystemExit(f"計算できていない日があるので、どの日も入れない: {', '.join(bad)}")
    lost = {d: x for d in dates if (x := lost_actuals(d))}
    if lost and not plan["allow_missing_inputs"]:
        raise SystemExit("\n".join([
            "公表の実績が、いまの断面より少ない日があるので、どの日も入れない。もう一度流すと、この日だけを計算し直す。"
            "少ないまま入れるなら --allow-missing-inputs を付ける:",
            *(f"  {d}: {'、'.join(x[:3])}{f' ほか {len(x) - 3} 件' if len(x) > 3 else ''}" for d, x in lost.items())]))
    for d in dates:
        shutil.move(str(ROOT / DAYS_TMP / f"{d}.json"), str(ROOT / DAYS / f"{d}.json"))
    path = ROOT / DAYS / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["dates"] = sorted({*manifest["dates"], *dates})
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    print(f"{len(dates)} 日ぶんを {DAYS} へ入れた({dates[0]}〜{dates[-1]})")


def day_tasks(dates) -> list[Derived]:
    """日別断面を 1 日 1 段で、仮の置き場へ計算する段"""
    needs = (*next(t.needs for t in DERIVED if t.name == "day_flows"), "data/realtime")
    return [Derived(f"day_{d}", (py(f"scripts/export_day_flows.py --date {d} --from-store --out-dir {DAYS_TMP}"),),
                    reads=FLOW_BASE, writes=(f"{DAYS_TMP}{d}.json",), needs=needs, seconds=480, what=f"{d} の断面")
            for d in dates]


def day_of(task) -> str:
    """day_tasks の段なら、その日付。ほかの段は空文字"""
    return task.name[4:] if task.name[4:].isdigit() else ""


# ── 命令 ─────────────────────────────────────────────────────────────────
def show(tasks, stages: dict, only_old: bool) -> int:
    """段の一覧と状態を出す(only_old なら古い段だけ)。返り値は古い段の数"""
    n_old = 0
    for t in tasks:
        why, here = why_old(t, stages), why_not_here(t)
        n_old += bool(why)
        if only_old and not why:
            continue
        print(f"  {'古い' if why else '最新'}  {t.name:<22s} {t.what}{f'(約 {t.seconds:.0f} 秒)' if t.seconds >= 10 else ''}")
        if why:
            print(f"        違う物: {'、'.join(why[:4])}{f' ほか {len(why) - 4} 件' if len(why) > 4 else ''}")
        if here:
            print(f"        この環境では流せない({here})")
    print(f"\n  {len(tasks)} 段のうち、古い物 {n_old} 段")
    return n_old


def regenerate(tasks, jobs: int, forced: set[str], stages: dict, allow_missing: bool = False) -> int:
    """古い段(と forced の段)を流し、流せた段の指紋を控える。返り値は終了コード"""
    started, problems, day_stages = {}, [], load_record(DAYS_RECORD)
    by_name = {t.name: t for t in tasks}
    runs = [replace(t, commands=tuple(tuple(a.replace("{date}", f"{today()}") for a in argv) for argv in t.commands)) for t in tasks]

    def before(run):
        t = by_name[run.name]
        if day := day_of(t):
            if not why_old(t, day_stages) and (allow_missing or not lost_actuals(day)):
                return "前の回に計算した物を使う"
            (ROOT / DAYS_TMP / f"{day}.json").unlink(missing_ok=True)       # 残っていると、時刻ごとに再利用される
        elif t.name not in forced and not why_old(t, stages):
            return "最新"
        started[t.name] = time.time()
        here = why_not_here(t)
        return f"飛ばした({here})" if here else None

    def after(run, result):
        t = by_name[run.name]
        if result["status"] != "ok" or t.name == "day_flows":
            return
        rec, (reads, writes) = fingerprint(t, tmp), traced_io(tmp, t.name, str(ROOT))
        moved = [n for n in {**rec["inputs"], **rec.get("local", {})}
                 if n not in writes and locate(n).is_file() and locate(n).stat().st_mtime > started[t.name]]
        places = [locate(n).resolve() for n in t.needs]
        hidden = sorted(r for r in reads if r.startswith("data/external/")
                        and not any((ROOT / r).resolve().is_relative_to(p) for p in places))
        found = [f"流している間に入力が変わった {n}(もう一度流す)" for n in moved]
        found += [f"git の外の入力が needs に無い {n}" for n in hidden]
        if not any(r.endswith(".py") for r in reads):
            found.append("読んだファイルの記録が取れていない")
        problems.extend(f"{t.name}: {x}" for x in found)
        if not found:
            book, name = (day_stages, DAYS_RECORD) if day_of(t) else (stages, RECORD)
            book[t.name] = rec
            save_record(book, name)

    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        results = run_tasks(runs, jobs, root=str(ROOT), log_dir=str(ROOT / "logs/regenerate"), keep_going=True,
                            before=before, after=after, trace_dir=tmp)
        problems += undeclared_io(runs, tmp, str(ROOT))
    print_times(runs, results, jobs, time.time() - t0)
    failed = [n for n, r in results.items() if r["status"].startswith("rc=")]
    if failed:
        print(f"\n失敗: {', '.join(failed)}(出力は上と、並列のときは logs/regenerate/<段>.log)", file=sys.stderr)
    if problems:
        print("\n段の表(DERIVED)か入力を直す:\n" + "\n".join(f"  {p}" for p in problems), file=sys.stderr)
    left = [t.name for t in DERIVED if why_old(t, stages)]
    if left:
        print(f"\n  まだ古い物: {', '.join(left)}(--list で理由が分かる)")
    elif not failed and not problems:
        print("\n  派生物は全部、いまの正典から作った物になっている")
    return 1 if failed or problems else 0


def main(argv=None) -> int:
    names = [t.name for t in DERIVED]
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--list", action="store_true", help="段の一覧と、古いかどうか")
    ap.add_argument("--check", action="store_true", help="古い物だけを一覧に出し、あれば終了コード 1(何も流さない)")
    ap.add_argument("--only", nargs="+", choices=names, metavar="段", help="この段だけを流す(古くなくても流す)")
    ap.add_argument("--skip", nargs="+", choices=names, metavar="段", default=[], help="この段を除く")
    ap.add_argument("--all", action="store_true", help="古くない物も全部流す(日別断面は --days を付けたときだけ)")
    ap.add_argument("--days", nargs="?", type=int, const=KEEP_DAYS, default=0, metavar="N",
                    help=f"日別断面の直近 N 日(既定 {KEEP_DAYS})も計算し直す。仮の置き場で全部できてから入れる")
    ap.add_argument("--allow-missing-inputs", action="store_true",
                    help="--days で、使えた公表の実績がいまの断面より少ない日があっても入れ替える")
    ap.add_argument("--jobs", type=int, default=default_jobs(), metavar="N", help="同時に流す段の数(既定 %(default)s)")
    for name in RUNS:
        ap.add_argument(f"--run-{name}", action="store_true", help=argparse.SUPPRESS)      # 段の中から呼ぶ
    args = ap.parse_args(argv)
    if args.jobs < 1 or args.days < 0:
        ap.error("--jobs は 1 以上、--days は 0 以上")
    if "day_flows" in (args.only or ()) and not args.days:
        ap.error("day_flows(日別断面)は --days を付けたときだけ流す")
    for name, run in RUNS.items():
        if getattr(args, f"run_{name.replace('-', '_')}"):
            run()
            return 0

    tasks = [t for t in DERIVED if t.name in (args.only or names) and t.name not in args.skip]
    stages = load_record()
    if args.list or args.check:
        return 1 if show(tasks, stages, only_old=args.check) and args.check else 0

    forced = {t.name for t in tasks} if args.only or args.all else set()
    if args.days:
        # 日別断面を入れ替えたら、桁を落とす段と、公表の実績と比べる段も必ず流す
        chain = {"day_flows", "flow_map_slim", "obs_compare"}
        forced |= chain
        tasks = [t for t in DERIVED if t in tasks or t.name in chain]
        dates = recent_days(args.days)
        days = day_tasks(dates)
        lost = why_not_here(days[0]) or ", ".join(
            f"data/realtime/{f}_{d}.json" for d in dates for f in ("denkiyoho", "fuelmix")
            if not (ROOT / f"data/realtime/{f}_{d}.json").exists())
        if lost:
            raise SystemExit(f"日別断面を計算できない。何も流していない({lost})")
        (ROOT / DAYS_TMP).mkdir(parents=True, exist_ok=True)
        (ROOT / DAYS_PLAN).write_text(json.dumps({"dates": dates, "allow_missing_inputs": args.allow_missing_inputs}), encoding="utf-8")
        at = next(k for k, t in enumerate(tasks) if t.name == "day_flows")
        tasks[at:at] = days
    else:
        tasks = [t for t in tasks if t.name != "day_flows"]
    return regenerate(tasks, args.jobs, forced, stages, args.allow_missing_inputs)


RUNS = {"occto-bridges": run_occto_bridges, "ybus-gate": run_ybus_gate, "ybus-gif": run_ybus_gif, "install-days": run_install_days}

if __name__ == "__main__":
    sys.exit(main())
