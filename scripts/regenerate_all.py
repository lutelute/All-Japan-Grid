#!/usr/bin/env python3
"""全出力を単一モデルから一括再生成 + MODEL_VERSION 刻印(全面改修 Phase 4)。

各出力(Pages編集ビュー / 全国潮流 / MATPOWER / CIM / Pages OSM地図)が**別パイプライン・
別タイミング**で生成され鮮度がずれていた(調査: OSM地図4/23 vs built6/16 = 7週間差)。本スクリプトは
それらを**1コマンドで順に再生成**し、`docs/data/MODEL_VERSION.json` に git HEAD と各段の生成時刻を
刻んで**skewを可視化**する。重い段は --skip-* で選べる。

順序(下流依存): build_structures → build_editor_data(正典 all.json) → 変電所の属性 → 潮流 → N-1
→ MATPOWER・CIM → 静的ページ。正典を後から書き換える段は無い(2026-12-24 に無くした)。

不変条件: 物理接続=真・計算は検証器・捏造禁止・基底extract不変・committedスコアカード不可触。
本スクリプトは派生物だけを再生成し、基底 data/*.geojson(=DB export)・supplement・cuts は変えない。

Usage:
  PYTHONPATH=. python scripts/regenerate_all.py                 # 全段(重い)
  PYTHONPATH=. python scripts/regenerate_all.py --light         # editor+static のみ(pandapower不要)
  PYTHONPATH=. python scripts/regenerate_all.py --skip-powerflow --skip-matpower --skip-cim
  PYTHONPATH=. python scripts/regenerate_all.py --stamp-only    # MODEL_VERSION のみ更新
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_VERSION_PATH = os.path.join(ROOT, "docs", "data", "MODEL_VERSION.json")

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
    # 変電所の属性(事業者・電圧の出どころなど。地図のカードと CSV)。次の段が結合するので、その前に置く。
    # 2026-12-24 まで手順の外にあり、OSM を更新しても 2026-06 の 6,962 件のままだった
    ("export_substations", [sys.executable, "scripts/export_substations_geojson.py"], False),
    ("export_map_tiers", [sys.executable, "scripts/export_map_tiers_from_built.py"], False),          # ① 系統図tier+属性
    # 基底の OSM の公開ファイル(線・変電所・発電所)。基底だけを読むので、いつ走らせてもよい
    ("build_static_site", [sys.executable, "scripts/build_static_site.py"], False),
    # 出典つきの発電所の容量を、上の段が作り直した plants_*.geojson に付ける(必ずその後。2026-06-26)
    ("apply_capacity_sources", [sys.executable, "scripts/apply_capacity_sources.py"], False),
    # 発電機の公開ファイル(10 MW 以上)。発電所の層と、上の段の出典つきの容量から作る(2026-12-24)
    ("export_generators", [sys.executable, "scripts/export_generators_geojson.py"], False),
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--light", action="store_true",
                    help="pandapower不要の段のみ(editor+static)")
    ap.add_argument("--stamp-only", action="store_true", help="MODEL_VERSION のみ更新")
    ap.add_argument("--allow-missing-inputs", action="store_true",
                    help="追跡している入力(data/・config/)が欠けていても作り直す(結果は正典と一致しない)")
    for name, _argv, _heavy in STEPS:
        ap.add_argument(f"--skip-{name.replace('_', '-')}", action="store_true")
    args = ap.parse_args()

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
        for name, argv, heavy in STEPS:
            if getattr(args, f"skip_{name}", False) or (args.light and heavy):
                results[name] = {"status": "skipped"}
                print(f"  {name:<24s} skipped")
                continue
            print(f"  {name:<24s} running…")
            t0 = time.time()
            rc = subprocess.call(argv, cwd=ROOT, env={**os.environ, "PYTHONPATH": ROOT})
            dt = round(time.time() - t0, 1)
            results[name] = {"status": "ok" if rc == 0 else f"rc={rc}", "elapsed_s": dt}
            print(f"  {name:<24s} {results[name]['status']} ({dt}s)")
            if rc != 0:
                print(f"  ! {name} 失敗(rc={rc})— 後続を続行(部分再生成)")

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
    prev = {}
    if os.path.exists(MODEL_VERSION_PATH):
        try:
            with open(MODEL_VERSION_PATH, encoding="utf-8") as f:
                prev = json.load(f)
        except (OSError, json.JSONDecodeError):
            prev = {}
    stamp = {**prev, **stamp}
    with open(MODEL_VERSION_PATH, "w", encoding="utf-8") as f:
        json.dump(stamp, f, ensure_ascii=False, indent=2)
    print(f"\nMODEL_VERSION: {head}{' (dirty)' if dirty else ''} → {MODEL_VERSION_PATH}")
    print(f"  steps: {[(k, v['status']) for k, v in results.items()]}")


if __name__ == "__main__":
    main()
