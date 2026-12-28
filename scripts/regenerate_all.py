#!/usr/bin/env python3
"""正典と、正典から作る出力をまとめて作り直し、MODEL_VERSION.json に記録する(全面改修 Phase 4)。

各出力(Pages編集ビュー / 全国潮流 / MATPOWER / CIM / Pages OSM地図)が**別パイプライン・
別タイミング**で生成され鮮度がずれていた(調査: OSM地図4/23 vs built6/16 = 7週間差)。本スクリプトは
それらを**1コマンドで再生成**し、`docs/data/MODEL_VERSION.json` に git HEAD と各段の秒数を
刻んで**skewを可視化**する。ここに無い派生物(地図のタイル・Ybus・感度など)は
scripts/regenerate_derived.py が作り直す。

段の順と並列(2026-12-24):
- 段は STEPS の順に依存する。build_structures → build_editor_data(正典 all.json) → 変電所の属性 → 静的ページ
  → 潮流 → N-1・MATPOWER・CIM。正典を後から組み替える段は無い(2026-12-24 に無くした)
- どの段がどのファイルを読み書きするかを STEP_IO に書いてある。同じファイルをどちらかが書く 2 つの段は STEPS の順に
  1 本ずつ流し、残りは並列に流す(--jobs。既定は 4 本まで、コア数が少なければコア数まで)。
  出力は 1 本ずつ流したときとバイト一致する(実行の記録の時刻・秒数・git の版を除く)
- 1 段でも失敗したら新しい段を始めない。走っている段が終わるのを待ち、MODEL_VERSION.json は書かずに終了コード 1 で終わる
- 段の出力は logs/regenerate/<段の名前>.log に書き、段が終わったときにまとめて表示する。最後に段ごとの秒数を出す

不変条件: 物理接続=真・計算は検証器・捏造禁止・基底extract不変・committedスコアカード不可触。
本スクリプトは派生物だけを再生成し、基底 data/*.geojson(=DB export)・supplement・cuts は変えない。

Usage:
  PYTHONPATH=. python scripts/regenerate_all.py                 # 全段(重い)
  PYTHONPATH=. python scripts/regenerate_all.py --light         # 重い段(潮流・N-1・MATPOWER・CIM)を飛ばす(pandapower不要)
  PYTHONPATH=. python scripts/regenerate_all.py --jobs 1        # 1 本ずつ(段の出力はそのまま画面に出る)
  PYTHONPATH=. python scripts/regenerate_all.py --skip-n1-screening   # 段を選んで飛ばす(--skip-<段の名前>)
  PYTHONPATH=. python scripts/regenerate_all.py --plan          # 段と、それぞれが待つ段を表示するだけ
  PYTHONPATH=. python scripts/regenerate_all.py --light --check-io   # 段の読み書きを記録し、STEP_IO と違えば終了コード 1
  PYTHONPATH=. python scripts/regenerate_all.py --stamp-only    # 出力をコミットしたあと、MODEL_VERSION の版だけをそのコミットに書き換える
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
from fnmatch import fnmatchcase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_VERSION_PATH = os.path.join(ROOT, "docs", "data", "MODEL_VERSION.json")
LOG_DIR = os.path.join(ROOT, "logs", "regenerate")

# (name, argv, heavy?) — heavy 段は pandapower 等が要る・遅い
STEPS = [
    # 変電所の構造 DB(data/structures・git の外)を、追跡している基底の OSM から作る(約 5 秒・決定的)。
    # 2026-10-24 まで手順に無く、本体の構造 DB は 08-28 に作ったままだった。10-07〜08 の直し(敷地の多角形で
    # 母線・ベイを帰属させる・#48〜#50)が、変電所の属性・SubSLD・潮流に入っていなかった。clone した人も同じものを作る
    ("build_structures", [sys.executable, "scripts/build_structures_batch.py", "--all"], False),
    ("build_editor_data", [sys.executable, "scripts/build_editor_data.py"], False),
    # 正典は build_editor_data だけで組む(2026-12-24)。それまでは、組んだあとの all.json に接続や回線数を書き足す段が
    # 12 あった(#28・#29 公表の接続、#34 断片の回収、#35 ノード衛生、#36 衛星判読、#44・#47 回線数、#51 電圧の訂正)。
    # 作り直すたびに消えるので順番どおりに当て直す必要があり、当て忘れや順番の違いで網が変わる事故が続いた。直しは
    # すべて基底のデータ(data/*_supplement.geojson と、DB の手直し data/db/enrichments.jsonl)へ移し、ビルダーが読む。
    # 退役した段のスクリプトは残してあるが、新しい正典には当てない(理由は介入台帳の各行の「退役」)。
    # 残った断片の 1 つずつに、つながらない理由を付ける(data/reference/fragment_reasons.jsonl を正典に照らす)
    ("explain_fragments", [sys.executable, "scripts/explain_fragments.py", "--write"], False),
    # 変電所プロパティ層(オーナー指示 2026-08-26「導体数・回線数を変電所の
    # プロパティに」): 構造DB terminal × OSM線タグ(circuits/wires/cables)を
    # 変電所ごとに集約し、built の sub ノードへ sub_props を付与。冪等
    ("substation_properties", [sys.executable,
                               "scripts/build_substation_properties.py",
                               "--attach"], False),
    # SubSLD Pages機能(docs/subsld.html)のデータ書き出し(オーナー指示 2026-08-27)。
    # 構造DB+方向推定→compact JSON(≈2.4MB)。ブラウザ側でSLDPaneをSVG描画
    ("subsld_pages", [sys.executable,
                      "scripts/export_subsld_pages.py"], False),
    ("subsld_ways", [sys.executable,
                     "scripts/export_subsld_ways.py"], False),
    # ループ(閉路)構造(オーナー指示 2026-08-28「ループとかも見れるの?」)。
    # circuit_rank=E-V+C と橋判定。開閉操作の意味(迂回できるか)を読むのに使う
    ("loops", [sys.executable, "scripts/export_loops.py"], False),
    # 変電所の属性(事業者・電圧の出どころなど。地図のカードと CSV)。export_map_tiers が結合するので、その前に置く。
    # 2026-12-24 まで手順の外にあり、OSM を更新しても 2026-06 の 6,962 件のままだった
    ("export_substations", [sys.executable, "scripts/export_substations_geojson.py"], False),
    # 基底の OSM の公開ファイル(線・変電所・発電所)。基底だけを読む。export_map_tiers が
    # docs/data/regions.json(地域の名前・周波数・発電所の数)を読むので、その前に置く。2026-12-24 まで後ろにあり、
    # 発電所の層を変えると、地図の regions.json は 1 回前の発電所の数になっていた
    ("build_static_site", [sys.executable, "scripts/build_static_site.py"], False),
    # 出典つきの発電所の容量を、上の段が作り直した plants_*.geojson に付ける(必ずその後。2026-06-26)
    ("apply_capacity_sources", [sys.executable, "scripts/apply_capacity_sources.py"], False),
    # 発電機の公開ファイル(10 MW 以上)。発電所の層と、上の段の出典つきの容量から作る(2026-12-24)
    ("export_generators", [sys.executable, "scripts/export_generators_geojson.py"], False),
    ("export_map_tiers", [sys.executable, "scripts/export_map_tiers_from_built.py"], False),          # ① 系統図tier+属性
    # ここから潮流。発電機の容量に上の 2 段の結果(plants_all.geojson の出典つきの値)を使うので、その後に置く。
    # 2026-12-24 まで後ろにあり、発電所の層を変えると、1 回目の作り直しは古い容量で解いていた
    ("run_full_powerflow", [sys.executable, "scripts/run_full_powerflow_from_db.py", "--max-ac-buses", "20000"], True),  # 全規模AC(②前提・サーバ)。既定6000ではwest10193/east6205がDC-only=summary再現不能のため明示(2026-06-27, west_ac_convergence #7)
    # ③ SLD。枝の負荷率に潮流の結果(powerflow_full)を使うので、潮流の後に置く(2026-10-24。それまで前にあり、
    # いつも 1 回前の潮流で書いていた。--light では潮流を飛ばし、コミットしてある潮流の結果から書く)
    ("gen_sld", [sys.executable, "scripts/gen_sld_from_built.py"], False),
    ("gen_national_overview", [sys.executable, "scripts/gen_national_overview_from_full.py"], False),  # ② 全国概観
    # N-1 全枝スクリーニング(正典の 4 島・上位 5 件は AC で解き直す・約 4 分)と、地図の Ybus / N-1 タブが
    # 読む要約(2026-10-21 から。それまでタブは旧系譜の地域別 N-1 を出していた)
    ("n1_screening", [sys.executable, "scripts/sensitivity/n1_screening.py",
                      "--islands", "hokkaido", "okinawa", "east", "west", "--ac-verify", "5"], True),
    ("export_n1_pages", [sys.executable, "scripts/export_n1_pages.py"], False),
    # 配布する MATPOWER ケース(dist/matpower_national)。2026-10-20 から正典系譜で書く
    ("export_matpower_canonical", [sys.executable, "scripts/export_matpower_canonical.py"], True),
    ("export_cim", [sys.executable, "scripts/export_cim.py"], True),
    # 正典の 4 島から CIM/CGMES Level 2(dist/cim_canonical・2026-10-21)。cim2pp で読み戻して解けるかも確かめる。
    # 上の export_cim は介入前の OSM から地理情報だけを書く Level 1(比較用)
    ("export_cim_canonical", [sys.executable, "scripts/export_cim_level2.py",
                              "--topology", "canonical", "--verify"], True),
    # 全面改修Phase5フル統合: Pagesエディタを単一の正(templates/editor.html)から再生成。
    # 静的shimでフル:8088エディタがPages上で動く(drift防止・最後にdocs/editor.htmlへ書く)。
    ("build_pages_editor",
     [sys.executable, "scripts/build_pages_editor.py", "--out", "docs/editor.html"], False),
]


def _git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT,
                                       text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:   # noqa: BLE001
        return ""


# git が追跡している入力の置き場。ここに無いファイルがあれば、作り直す前に止める
INPUT_ROOTS = ("data", "config")


def missing_tracked_inputs(root: str = ROOT, roots=INPUT_ROOTS):
    """追跡している入力のうち手元に無いもの(消えた・sparse checkout で外した)。git が無ければ None。

    読む側の多くは「無ければ空」で黙って進む(issue #97: 変圧器の組が無いと 131 台の容量が変わった)。
    1 本ずつ直すより、入口で 1 回確かめる(2026-10-26)。
    """
    try:
        out = subprocess.run(["git", "ls-files", "-z", "-v", "--", *roots], cwd=root,
                             capture_output=True, check=True).stdout.decode("utf-8")
    except (OSError, subprocess.CalledProcessError):
        return None
    missing = []
    for item in filter(None, out.split("\0")):
        tag, path = item[0], item[2:]
        if tag in "Ss" or not os.path.exists(os.path.join(root, path)):
            missing.append(path)
    return missing


# ── 段の読み書きと、並列に流す順 ─────────────────────────────────────────────
REGIONS = ("hokkaido", "tohoku", "tokyo", "chubu", "hokuriku", "kansai", "chugoku", "shikoku", "kyushu", "okinawa")
ISLANDS = ("hokkaido", "east", "west", "okinawa")

CANON = "docs/data/built/all.json"
STRUCTURES = "data/structures/"
PLANTS = tuple(f"docs/data/plants_{x}.geojson" for x in ("all", "utility", "ipp"))
NET = (CANON, STRUCTURES, "docs/data/plants_all.geojson")      # 4 つの島の網を組む段が読むもの
PF = "docs/data/powerflow_full/"

# 段ごとの (読むファイル, 書くファイル)。どの段がどの段を待つかは、ここと STEPS の順から dependencies() が決める。
# - 読むファイルは、ほかの段が書くものだけを挙げる(基底の OSM・台帳・設定は、作り直しの途中で変わらない)
# - {r} は 10 地域、{i} は 4 島、末尾の / はフォルダの中の全部、* は何でもよい
# - 段のスクリプトを直して読み書きが変わったら、ここも直す。--check-io が実際の読み書きと比べる
STEP_IO = {
    "build_structures": ((), (STRUCTURES,)),
    "build_editor_data": ((), (CANON, "docs/data/built/index.json", "docs/data/built/{r}.json",
                               "docs/data/fragments/region_dedup_ledger.json")),
    "explain_fragments": ((CANON,), ("docs/data/fragments/reasons.json",)),
    "substation_properties": ((CANON, STRUCTURES), (CANON, "docs/data/substation_properties.json")),   # 正典に書き足す
    "subsld_pages": ((CANON, STRUCTURES), ("docs/data/subsld_pages.json",)),
    "subsld_ways": ((), ("docs/data/subsld_ways/{r}.json",)),
    "loops": ((CANON,), ("docs/data/loops.json",)),
    "export_substations": ((), ("docs/data/substations.geojson",)),
    "build_static_site": ((), (*PLANTS, "docs/data/regions.json",
                               *(f"docs/data/{x}_{t}.geojson" for x in ("lines", "subs") for t in ("275kv", "154kv", "all")))),
    "apply_capacity_sources": (PLANTS, (*PLANTS, "docs/reports/capacity_source_fuel_veto.json")),      # 容量を書き足す
    "export_generators": (("docs/data/plants_all.geojson",), ("docs/data/generators.geojson",)),
    "export_map_tiers": ((CANON, "docs/data/regions.json", "docs/data/substations.geojson"),
                         ("docs/data/map/regions.json", "docs/data/flow_map/subs_light.geojson",
                          *(f"docs/data/map/{x}_{t}.geojson" for x in ("lines", "subs") for t in ("275kv", "154kv", "all")))),
    "run_full_powerflow": (NET, (PF + "summary.json", PF + "{r}_ac_buses.geojson", PF + "{r}_ac_lines.geojson",
                                 PF + "{r}_dc_buses.geojson", PF + "{r}_dc_lines.geojson")),
    "gen_sld": ((CANON, "docs/data/generators.geojson", PF + "{r}_ac_lines.geojson"), (PF + "sld_data.json",)),
    "gen_national_overview": ((CANON, PF + "{r}_ac_buses.geojson", PF + "{r}_ac_lines.geojson"),
                              (PF + "national_overview_*",)),
    "n1_screening": (NET, ("docs/reports/n1_screening_*", "docs/assets/sensitivity/n1_*")),
    "export_n1_pages": (("docs/reports/n1_screening_*",), ("docs/data/n1_canon/summary.json",)),
    "export_matpower_canonical": (NET, ("dist/matpower_national/",)),
    "export_cim": ((STRUCTURES, "docs/data/plants_all.geojson"), ("dist/cim/",)),
    "export_cim_canonical": (NET, ("dist/cim_canonical/",)),
    "build_pages_editor": ((), ("docs/editor.html", "docs/data/built/regions_bbox.json")),
}


@dataclass(frozen=True)
class Task:
    """1 つの段。commands を上から順に流し、どれかが失敗したら残りは流さない。reads・writes の書き方は STEP_IO と同じ"""
    name: str
    commands: tuple
    reads: tuple = ()
    writes: tuple = ()
    seconds: float = 1.0        # 前回の秒数(長くかかる段から先に始めるために使う。結果には効かない)


def expand(patterns) -> list[str]:
    """{r} を 10 地域、{i} を 4 島に展開し、末尾の / をフォルダの中の全部(*)に直す"""
    out = []
    for p in patterns:
        p = p + "*" if p.endswith("/") else p
        names = REGIONS if "{r}" in p else ISLANDS if "{i}" in p else ("",)
        out += [p.replace("{r}", n).replace("{i}", n) for n in names]
    return out


def _overlaps(a: str, b: str) -> bool:
    """2 つの書き方が同じファイルを指すことがあるか。決められないときは True(待つ段が増えるだけで、結果は変わらない)"""
    if "*" in a and "*" in b:
        a, b = a.split("*", 1)[0], b.split("*", 1)[0]
        return a.startswith(b) or b.startswith(a)
    return fnmatchcase(a, b) or fnmatchcase(b, a)


def _share(xs, ys) -> bool:
    return any(_overlaps(x, y) for x in xs for y in ys)


def dependencies(tasks) -> dict[str, set[str]]:
    """{段: 待つ段}。並びで前にある段と同じファイルに触り、どちらかがそれを書くなら、前の段を待つ。

    待つ相手はいつも並びの前にあるので、輪はできない。待たない段どうしは同じファイルを書かず、片方が書くファイルを
    もう片方が読むこともないので、どの順に流しても、1 本ずつ流したときと同じ中身を読む。
    """
    io = [(expand(t.reads), expand(t.writes)) for t in tasks]
    deps = {t.name: set() for t in tasks}
    for j, t in enumerate(tasks):
        reads, writes = io[j]
        for i in range(j):
            if _share(io[i][1], reads + writes) or _share(io[i][0], writes):
                deps[t.name].add(tasks[i].name)
    return deps


def stale_reads(tasks) -> list[tuple[str, str, str]]:
    """後ろの段しか書かないファイルを読んでいる段(1 回前の作り直しの結果を読むことになる)。[(読む段, ファイル, 書く段)]"""
    io = [(expand(t.reads), expand(t.writes)) for t in tasks]
    out = []
    for i, t in enumerate(tasks):
        for r in io[i][0]:
            if not any(_share([r], w) for _, w in io[:i]):
                out += [(t.name, r, later.name) for later, (_, w) in zip(tasks[i + 1:], io[i + 1:]) if _share([r], w)]
    return out


def default_jobs() -> int:
    """同時に流す本数の既定: 4 本まで。コアが少ない環境(CI は 2〜4 コア)ではコア数まで"""
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    return max(1, min(4, cores or 1))


def _child_env(root: str, jobs: int) -> dict:
    env = {**os.environ, "PYTHONPATH": root, "PYTHONUNBUFFERED": "1"}
    if jobs > 1:                # 段を並列に流すときは、行列計算の中の並列を 1 本にする(コアの取り合いで遅くなるため)
        for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
            env.setdefault(k, "1")
    return env


def _run_task(task, root, env, log_path, procs) -> tuple[int, float]:
    t0, rc = time.time(), 0
    with (open(log_path, "wb") if log_path else contextlib.nullcontext()) as log:
        for argv in task.commands:
            p = procs[task.name] = subprocess.Popen(argv, cwd=root, env=env, stdout=log,
                                                    stderr=subprocess.STDOUT if log else None)
            rc = p.wait()
            if rc:
                break
    return rc, round(time.time() - t0, 1)


def run_tasks(tasks, jobs, *, root, log_dir, keep_going=False, before=None, after=None,
              trace_dir=None, extra_env=None) -> dict[str, dict]:
    """依存の順に、同時に jobs 本まで流す。返り値は {段: {"status", "elapsed_s", "start_s"}}。

    - 失敗(終了コードが 0 でない)があれば新しい段を始めない。keep_going なら、失敗した段を待つ段だけを流さない。
      流さなかった段は返り値に入らない
    - before(task) が文字列を返した段は流さず、その文字列を status にする(済んだ扱いで、後ろの段は流す)
    - after(task, result) は、段が終わるたびに呼ぶ
    - trace_dir があれば、段ごとのフォルダに読み書きを記録する(traced_io で読む)
    - extra_env は、段にだけ渡す環境変数
    """
    deps, by_name = dependencies(tasks), {t.name: t for t in tasks}
    tail = {}                                   # その段から最後までの、いちばん長い道のりの秒数
    for t in reversed(tasks):
        tail[t.name] = t.seconds + max((tail[u.name] for u in tasks if t.name in deps[u.name]), default=0.0)
    waiting = [t.name for t in tasks]
    results, done, failed, running, procs, t0 = {}, set(), False, {}, {}, time.time()
    os.makedirs(log_dir, exist_ok=True)
    pool = ThreadPoolExecutor(max_workers=jobs)
    try:
        while True:
            ready = [] if failed and not keep_going else [n for n in waiting if deps[n] <= done]
            if jobs > 1:
                ready.sort(key=lambda n: -tail[n])
            if ready and len(running) < jobs:
                name = ready[0]
                waiting.remove(name)
                note = before(by_name[name]) if before else None
                if note:
                    results[name] = {"status": note}
                    done.add(name)
                    print(f"  {name:<26s} {note}", flush=True)
                    continue
                env = {**_child_env(root, jobs), **(extra_env or {})}
                if trace_dir:
                    env = _trace_env(env, trace_dir, name)
                log_path = os.path.join(log_dir, f"{name}.log") if jobs > 1 else None
                print(f"  {name:<26s} running…", flush=True)
                start = round(time.time() - t0, 1)
                running[pool.submit(_run_task, by_name[name], root, env, log_path, procs)] = (name, start, log_path)
                continue
            if not running:
                break
            for fut in wait(running, return_when=FIRST_COMPLETED).done:
                name, start, log_path = running.pop(fut)
                rc, dt = fut.result()
                results[name] = {"status": "ok" if rc == 0 else f"rc={rc}", "elapsed_s": dt, "start_s": start}
                if log_path:                    # 並列のときは、段の出力が混ざらないように、終わってからまとめて出す
                    with open(log_path, encoding="utf-8", errors="replace") as f:
                        print("".join(f"    {line}" for line in f), end="")
                print(f"  {name:<26s} {results[name]['status']} ({dt}s)", flush=True)
                if rc == 0:
                    done.add(name)
                else:
                    failed = True
                    if running and not keep_going:
                        print(f"  ! {name} が失敗した。新しい段は始めず、走っている {len(running)} 段が終わるのを待つ", flush=True)
                if after:
                    after(by_name[name], results[name])
    except BaseException:                       # Ctrl-C など。走っている段を止める
        for p in list(procs.values()):
            if p.poll() is None:
                p.terminate()
        raise
    finally:
        pool.shutdown()
    return results


def print_times(tasks, results, jobs, wall) -> None:
    """段ごとの秒数。開始は、作り直しを始めてからの秒"""
    print(f"\n  {'段':<25s}{'秒':>7s}{'開始':>7s}  状態")
    for t in tasks:
        r = results.get(t.name, {"status": "流していない"})
        sec, start = (f"{r[k]:.1f}" if k in r else "-" for k in ("elapsed_s", "start_s"))
        print(f"  {t.name:<26s}{sec:>8s}{start:>9s}  {r['status']}")
    total = sum(r.get("elapsed_s", 0) for r in results.values())
    print(f"  段の秒数の和 {total:.1f} 秒・かかった時間 {wall:.1f} 秒(同時に {jobs} 本まで)")


# ── 読み書きの記録(--check-io) ──────────────────────────────────────────────
# 段の Python が開いたファイルを、監査の仕組み(sys.addaudithook)で記録する。子の Python にも効く。
# Python を通らない読み書き(git・tippecanoe・ffmpeg など)と、「有るかどうか」だけを見たファイルは記録しない
_TRACE_HOOK = '''import os, sys
_dir = os.environ["AJG_IO_TRACE"]
_fd = os.open(os.path.join(_dir, f"{os.getpid()}.txt"), os.O_WRONLY | os.O_CREAT | os.O_APPEND)
_WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
def _hook(event, args):
    if event == "open":
        path, kind = args[0], "W" if (args[2] or 0) & _WRITE else "R"
    elif event == "sqlite3.connect":
        path, kind = args[0], "R"
    elif event == "os.rename" and args[3] == -1:        # -1 = フォルダの番号からの相対でない(場所が決まる)
        path, kind = args[1], "W"
    elif event == "os.remove" and args[1] == -1:
        path, kind = args[0], "W"
    else:
        return
    if isinstance(path, (str, bytes, os.PathLike)):
        os.write(_fd, f"{kind}\\t{os.path.abspath(os.fsdecode(path))}\\n".encode("utf-8", "surrogateescape"))
sys.addaudithook(_hook)
# もともとの sitecustomize があれば、続けて読み込む
_here = os.path.dirname(os.path.abspath(__file__))
sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != _here]
sys.modules.pop("sitecustomize", None)
try:
    import sitecustomize  # noqa: F401
except ImportError:
    pass
'''


def _trace_env(env: dict, trace_dir: str, name: str) -> dict:
    hook, out = os.path.join(trace_dir, "_hook"), os.path.join(trace_dir, name)
    os.makedirs(hook, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(hook, "sitecustomize.py"), "w", encoding="utf-8") as f:
        f.write(_TRACE_HOOK)
    return {**env, "AJG_IO_TRACE": out, "PYTHONPATH": hook + os.pathsep + env["PYTHONPATH"]}


def traced_io(trace_dir: str, name: str, root: str) -> tuple[set[str], set[str]]:
    """記録した (読んだファイル, 書いたファイル)。root の中だけを、root からの相対パスで返す。

    import のときに読む .pyc は、元の .py を読んだと数える。git の中・段の出力の記録(logs/)・キャッシュは数えない
    """
    reads, writes, base = set(), set(), os.path.realpath(root) + os.sep
    out = os.path.join(trace_dir, name)
    for fn in sorted(os.listdir(out)) if os.path.isdir(out) else []:
        with open(os.path.join(out, fn), encoding="utf-8", errors="surrogateescape") as f:
            for line in f:
                kind, _, path = line.rstrip("\n").partition("\t")
                if kind == "R":
                    path = re.sub(r"__pycache__/([^/.]+)\.[^/]*\.pyc$", r"\1.py", path)
                path = os.path.realpath(path)
                rel = path[len(base):] if path.startswith(base) else ""
                if rel and not rel.startswith((".git/", "logs/")) and "__pycache__" not in rel:
                    (writes if kind == "W" else reads).add(rel)
    return reads, writes


def matches(path: str, patterns) -> bool:
    return any(fnmatchcase(path, p) for p in expand(patterns))


def undeclared_io(tasks, trace_dir: str, root: str) -> list[str]:
    """申告(reads・writes)に無い読み書き。読むほうは、ほかの段が書くファイルだけを見る"""
    io = {t.name: traced_io(trace_dir, t.name, root) for t in tasks}
    out = []
    for t in tasks:
        reads, writes = io[t.name]
        out += [f"{t.name}: 申告に無いファイルを書いた {p}" for p in sorted(writes) if not matches(p, t.writes)]
        others = [u for u in tasks if u.name != t.name]
        out += [f"{t.name}: 申告に無いファイルを読んだ {p}" for p in sorted(reads)
                if not matches(p, t.reads + t.writes)
                and any(p in io[u.name][1] or matches(p, u.writes) for u in others)]
    return out


# ── 命令 ─────────────────────────────────────────────────────────────────
def _previous_stamp() -> dict:
    try:
        with open(MODEL_VERSION_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def step_tasks(steps=None) -> list[Task]:
    """STEPS の段を、読み書きの申告と前回の秒数を付けて Task にする"""
    last = _previous_stamp().get("steps") or {}
    return [Task(name, (tuple(argv),), *STEP_IO[name],
                 seconds=(last.get(name) or {}).get("elapsed_s") or (300.0 if heavy else 1.0))
            for name, argv, heavy in (STEPS if steps is None else steps)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--light", action="store_true",
                    help="重い段(潮流・N-1・MATPOWER・CIM)を飛ばす(pandapower 不要)")
    ap.add_argument("--jobs", type=int, default=default_jobs(), metavar="N",
                    help="同時に流す段の数(既定は 4 とコア数の小さいほう。この環境では %(default)s)")
    ap.add_argument("--plan", action="store_true", help="段と、それぞれが待つ段を表示するだけ")
    ap.add_argument("--check-io", action="store_true",
                    help="段が実際に読み書きしたファイルを記録し、STEP_IO に無いものがあれば終了コード 1")
    ap.add_argument("--stamp-only", action="store_true", help="MODEL_VERSION の版だけを書き換える(作り直した日時と段ごとの秒数は残す)")
    ap.add_argument("--allow-missing-inputs", action="store_true",
                    help="追跡している入力(data/・config/)が欠けていても作り直す(結果は正典と一致しない)")
    for name, _argv, _heavy in STEPS:
        ap.add_argument(f"--skip-{name.replace('_', '-')}", action="store_true")
    args = ap.parse_args()
    if args.jobs < 1:
        ap.error("--jobs は 1 以上")

    skipped = {name for name, _argv, heavy in STEPS if getattr(args, f"skip_{name}") or (args.light and heavy)}
    tasks = step_tasks([s for s in STEPS if s[0] not in skipped])
    if args.plan:
        deps, order = dependencies(tasks), [t.name for t in tasks]
        for name in order:
            print(f"  {name:<26s} ← {', '.join(n for n in order if n in deps[name]) or '(すぐ始める)'}")
        return

    if not args.stamp_only:
        missing = missing_tracked_inputs()
        if missing is None:
            print("  (git が無いので、追跡している入力が揃っているかは確かめられない)")
        elif missing and not args.allow_missing_inputs:
            print(f"追跡している入力が {len(missing)} 本無い(取得の不備。`git checkout -- <path>` で戻す):",
                  file=sys.stderr)
            for path in missing[:20]:
                print(f"  {path}", file=sys.stderr)
            raise SystemExit(2)

    head = _git("rev-parse", "--short", "HEAD")
    dirty = bool(_git("status", "--porcelain"))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    results = {}
    if not args.stamp_only:
        for name in (s[0] for s in STEPS if s[0] in skipped):
            print(f"  {name:<26s} skipped")
        # CIM の見出し(作った日時と版)は、MODEL_VERSION.json にまだ書いていない今回の値を使う(src/cim/core.py が読む)
        this_run = {"AJG_MODEL_STAMP": json.dumps({"model_version": head or "unknown", "generated_at": now})}
        t0 = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            ran = run_tasks(tasks, args.jobs, root=ROOT, log_dir=LOG_DIR, extra_env=this_run,
                            trace_dir=tmp if args.check_io else None)
            print_times(tasks, ran, args.jobs, time.time() - t0)
            undeclared = undeclared_io(tasks, tmp, ROOT) if args.check_io else []
        failed = [n for n, r in ran.items() if r["status"] != "ok"]
        if failed:
            print(f"\n失敗: {', '.join(failed)}(出力は上と、並列のときは logs/regenerate/<段>.log)。"
                  "先の段は流していない。MODEL_VERSION.json も書いていない", file=sys.stderr)
            raise SystemExit(1)
        if undeclared:
            print("\nSTEP_IO と違う読み書き(scripts/regenerate_all.py の STEP_IO を直す):", file=sys.stderr)
            print("\n".join(f"  {x}" for x in undeclared), file=sys.stderr)
            raise SystemExit(1)
        results = {name: {"status": "skipped"} if name in skipped
                   else {k: ran[name][k] for k in ("status", "elapsed_s")} for name, _argv, _heavy in STEPS}

    stamp = {
        "model_version": head or "unknown",
        "git_dirty": dirty,
        "generated_at": now,
        "steps": results,
        "note": "全出力を単一モデルから一括再生成した版(全面改修Phase4)。"
                "git_dirty=true は未コミット変更がある状態での再生成(=コミット推奨)。",
    }
    if any(heavy and results.get(name, {}).get("status") == "ok" for name, _argv, heavy in STEPS):
        # 潮流・N-1・MATPOWER・CIM は git の外の地点需要の表を読む。どの表から組んだかを残す
        # (2026-10-26)。--light では重い段を回さないので、前回の記録をそのまま残す
        sys.path.insert(0, ROOT)
        from src.powerflow.point_demand import fingerprint
        stamp["external_inputs"] = {"point_demand": fingerprint()}
    os.makedirs(os.path.dirname(MODEL_VERSION_PATH), exist_ok=True)
    # 自分の欄だけを更新する(2026-10-21)。上書きすると、別のスクリプトが刻んだ欄
    # (record_osm_snapshot.py の osm_snapshot など)が消えていた
    previous = _previous_stamp()
    if args.stamp_only:
        # 出力は作り直していない。作り直した日時と、段ごとの秒数(次に段を並べるときに使う)は前回のまま残す
        stamp = {k: v for k, v in stamp.items() if k in ("model_version", "git_dirty") or k not in previous}
    stamp = {**previous, **stamp}
    with open(MODEL_VERSION_PATH, "w", encoding="utf-8") as f:
        json.dump(stamp, f, ensure_ascii=False, indent=2)
    print(f"\nMODEL_VERSION: {head}{' (dirty)' if dirty else ''} → {MODEL_VERSION_PATH}")
    if not args.stamp_only:
        print(f"  steps: {[(k, v['status']) for k, v in results.items()]}")
    print("  地図のタイル・Ybus・感度など、ここに無い派生物は scripts/regenerate_derived.py で作り直す(--list で古い物が分かる)")


if __name__ == "__main__":
    main()
