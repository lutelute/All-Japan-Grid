#!/usr/bin/env python3
"""TEPCO公表で解決した孤立変電所の接続を、正典を壊さず検証・worklist化する。

**退役(2026-12-24)**: 正典を後から書き換える段は無くした。公表の接続は data/*_supplement.geojson(介入#69)にあり、ビルダーが読む。
このスクリプトは経緯を読むため・候補を探すために残す。いまの正典への ``--write`` は止める(介入#28 の「退役」)。

reconcile_isolated_tepco.py が出した★解決(孤立変電所→線→本系統変電所)を、
built/all.json に足したら「本系統外」が幾つ減るかを**ドライラン**で確かめる
(docs/data/built/ は書き換えない)。既存の reconnector.py は最寄りbus合成接続=
幾何ヒューリスティック(=無理に繋ぐ)なので使わず、**TEPCO公表という独立一次源の
接続**を明示的に足す。

出力:
  - stdout: 適用前後の本系統外ノード数(=何件が合流したか)
  - docs/reports/tepco_connection_worklist.json: 適用可能な接続(座標つき)。
    ビルドの手動接続入力や接続編集ツールが後で読める。介入台帳(帳簿)の実体。

介入台帳(docs/MODEL_INTERVENTIONS.md)に別途登録: ①根拠=TEPCO系統情報公表の線名
②帳簿=このworklist ③無効化=worklistを外せば元に戻る(正典は不変)。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.powerflow.connectivity import compute_connectivity  # noqa: E402

BUILT = ROOT / "docs" / "data" / "built" / "all.json"
BAK = ROOT / "docs" / "data" / "built" / "all.json.pre_worklist.bak"
RECON = ROOT / "docs" / "reports" / "isolated_tepco_reconcile.json"
VIZ = ROOT / "data" / "external" / "system_disclosure" / "viz"
OUT = ROOT / "docs" / "reports" / "tepco_connection_worklist.json"


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true",
                    help="正典 all.json に適用(バックアップを取る・可逆)")
    ap.add_argument("--revert", action="store_true",
                    help="バックアップから all.json を復元(③無効化)")
    args = ap.parse_args()
    if args.write:
        ap.error("退役した段(介入#28)なので、いまの正典には書かない。理由は冒頭の説明と docs/MODEL_INTERVENTIONS.md")

    if args.revert:
        if BAK.exists():
            BUILT.write_text(BAK.read_text(encoding="utf-8"), encoding="utf-8")
            print(f"復元: {BAK.name} → all.json（正典を適用前に戻した）")
        else:
            print("バックアップが無い（未適用）")
        return 0

    built = json.loads(BUILT.read_text(encoding="utf-8"))
    nodes = built["nodes"]
    edges = built["edges"]
    rec = json.loads(RECON.read_text(encoding="utf-8"))

    # 名前→座標(built の実ノード)。audit と同じ座標系。
    name_pt = {}
    for n in nodes:
        if n.get("name") and n.get("lat") is not None:
            name_pt.setdefault(n["name"], [n["lat"], n["lon"]])

    # ★解決の接続を (孤立座標, 本系統座標) の枝にする
    worklist = []
    for r in rec.get("resolved", []):
        iso = r["name"]
        if iso not in name_pt:
            continue
        for tgt in r.get("connects_to_main", [])[:1]:   # 代表1本(最優先)
            if tgt not in name_pt:
                continue
            worklist.append({
                "from_sub": iso, "to_sub": tgt,
                "from_pt": name_pt[iso], "to_pt": name_pt[tgt],
                "kv": r.get("kv"), "lines": r.get("lines", []),
                "evidence": "TEPCO系統情報公表(潮流実績CSV 変電所×線路名)",
                "source_type": "independent_primary",
            })

    # Wikipedia/J-POWER(独立二次)で解決した非東京の名指し接続を足す。
    # 繋ぎ先はモデルの実ノード名(変異名で実在)。同一島でなければ
    # compute_connectivity が枝を無視するので、ドライランで実合流可否が正直に出る。
    WIKI = [
        {"from_model": "由良開閉所", "to_model": "紀北変換所",
         "line": "阿南紀北直流幹線(DC連系)", "dc": True,
         "path_key": "overhead",
         "src": "ja.wikipedia.org/wiki/紀伊水道直流連系設備"},
        # 海底ケーブル区間(オーナー承認 2026-08-17): OSMにunderwater cableの実線形あり。
        # これで阿南—由良—紀北のDC実ルートが完成し由良開閉所のdead-endが解消。
        # DC枝は介入#31によりPF交流枝には入らない(in_service=False)
        {"from_model": "阿南周波数変換所", "to_model": "由良開閉所",
         "line": "阿南紀北直流幹線(海底ケーブル区間)", "dc": True,
         "path_key": "submarine",
         "src": "ja.wikipedia.org/wiki/紀伊水道直流連系設備 + OSM way(location=underwater)"},
        {"from_model": "上ノ国町変電所", "to_model": "江差変電所 66kV",
         "line": "上ノ国ウインドファーム連系", "dc": False,
         "src": "ja.wikipedia.org/wiki/上ノ国ウインドファーム"},
        {"from_model": "大間町変電所_3 500kV", "to_model": "上北変電所 500kV",
         "line": "大間幹線→むつ幹線", "dc": False,
         "src": "aec.go.jp J-POWER 大間幹線資料 / wikipedia 東通原子力発電所"},
    ]
    for w in WIKI:
        if w["from_model"] in name_pt and w["to_model"] in name_pt:
            worklist.append({
                "from_sub": w["from_model"], "to_sub": w["to_model"],
                "from_pt": name_pt[w["from_model"]], "to_pt": name_pt[w["to_model"]],
                "kv": None, "lines": [w["line"]],
                "evidence": f"独立二次(Wikipedia/J-POWER): {w['src']}",
                "source_type": "independent_secondary",
                "dc_tie": w["dc"],
                "path_key": w.get("path_key"),
            })

    # region誤タグの是正(接続の前提)。大間町は青森県下北半島=tohoku(east島)だが
    # hokkaidoタグ。calibrate_islands は operator無で検出できないが、地理と
    # 近隣(佐井/大畑/東通=tohoku是正済)とJ-POWER大間幹線→上北から tohoku が正。
    import copy
    REGION_FIX = [{"match": "大間町変電所", "from": "hokkaido", "to": "tohoku",
                   "evidence": "地理(下北半島=青森)・近隣佐井/大畑/東通がtohoku(calibrate_islands)・J-POWER大間幹線→上北"}]
    nodes_fixed = copy.deepcopy(nodes)
    n_relabel = 0
    for n in nodes_fixed:
        for rf in REGION_FIX:
            if n.get("name") and rf["match"] in n["name"] and n.get("region") == rf["from"]:
                n["region"] = rf["to"]; n_relabel += 1

    # 連結性: 適用前
    cc0 = compute_connectivity(nodes, edges)
    off0 = sum(1 for n in nodes if _k5(n["lat"], n["lon"]) not in cc0["main_keys"])

    # 適用後(region是正＋枝を足してドライラン再計算・正典は書かない)
    new_edges = edges + [{"a": w["from_pt"], "b": w["to_pt"]} for w in worklist]
    cc1 = compute_connectivity(nodes_fixed, new_edges)
    off1 = sum(1 for n in nodes_fixed if _k5(n["lat"], n["lon"]) not in cc1["main_keys"])

    # 対象の孤立変電所が実際に合流したか
    joined = []
    for w in worklist:
        k = _k5(w["from_pt"][0], w["from_pt"][1])
        if k not in cc0["main_keys"] and k in cc1["main_keys"]:
            joined.append(w["from_sub"])

    print(f"適用worklist {len(worklist)} 本(独立実証: TEPCO公表＋Wikipedia/J-POWER)")
    print(f"region是正 {n_relabel}ノード(大間町 hokkaido→tohoku・接続の前提)")
    print(f"本系統外ノード: 適用前 {off0} → 適用後 {off1}  （{off0-off1} 減）")
    print(f"合流した孤立変電所 {len(joined)}: " + "、".join(joined))
    print("\n--- worklist(孤立→本系統) ---")
    for w in worklist:
        kv = f"{w['kv']:>5.0f}kV" if w.get("kv") else "  —  "
        tag = " [DC]" if w.get("dc_tie") else ""
        src = "TEPCO" if w.get("source_type") == "independent_primary" else "Wiki"
        print(f"  {kv} {w['from_sub']:<18} → {w['to_sub']}  [{('・'.join(w['lines'][:1]))}]{tag} ({src})")

    OUT.write_text(json.dumps({
        "note": ("TEPCO公表(独立一次源)で解決した孤立変電所の接続worklist。"
                 "正典built/all.jsonは不変=これを外せば元に戻る(③無効化)。"
                 "座標は接続端点の位置情報のみ、生の潮流値は非収録。"),
        "evidence": "TEPCO PG 系統情報公表 潮流実績CSV(変電所×線路名)",
        "region_fix": REGION_FIX, "region_fix_nodes": n_relabel,
        "dryrun_off_main_before": off0, "dryrun_off_main_after": off1,
        "joined_subs": joined,
        "worklist": worklist,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n保存: {OUT.relative_to(ROOT)}")

    # ---- 正典への可逆適用 (--write) ----
    if args.write:
        if not BAK.exists():
            BAK.write_text(BUILT.read_text(encoding="utf-8"), encoding="utf-8")
            print(f"バックアップ作成: {BAK.name}")
        maink = cc1["main_keys"]
        for n in nodes_fixed:
            n["main"] = _k5(n["lat"], n["lon"]) in maink
        applied_edges = list(edges)
        # 冪等ガード: 既に同じ端点対の disclosure 枝があれば追加しない
        # （build が all.json を再構築した直後は空なので全件入り、二重実行では0件）
        existing = set()
        for e in edges:
            if e.get("disclosure") and e.get("a") and e.get("b"):
                existing.add(frozenset((_k5(*e["a"]), _k5(*e["b"]))))
        for w in worklist:
            ka, kb = tuple(w["from_pt"]), tuple(w["to_pt"])
            if frozenset((_k5(*w["from_pt"]), _k5(*w["to_pt"]))) in existing:
                continue
            # 実線形(OSM抽出・data/reference/anan_kihoku_route.json)があれば直線でなく
            # 実路pathを使う(EGGCの精神・オーナー承認 2026-08-17)。端点はモデルノード
            # 座標に接ぎ、向きはpath端との距離で自動判定
            epath = [list(w["from_pt"]), list(w["to_pt"])]
            if w.get("path_key"):
                try:
                    route = json.loads((ROOT / "data/reference/anan_kihoku_route.json")
                                       .read_text(encoding="utf-8"))[w["path_key"]]
                    d_fwd = abs(route[0][0]-w["from_pt"][0])+abs(route[0][1]-w["from_pt"][1])
                    d_rev = abs(route[-1][0]-w["from_pt"][0])+abs(route[-1][1]-w["from_pt"][1])
                    if d_rev < d_fwd:
                        route = list(reversed(route))
                    epath = [list(w["from_pt"])] + route + [list(w["to_pt"])]
                except Exception as ex:  # noqa: BLE001
                    print(f"! path_key {w['path_key']} 読込失敗: {ex} — 直線で継続")
            applied_edges.append({
                "path": epath,
                "a": list(w["from_pt"]), "b": list(w["to_pt"]),
                "main": (ka in maink and kb in maink), "par": 1,
                "kv": w.get("kv") or 0,
                "name": "・".join(w.get("lines", [])) or "公表接続",
                "disclosure": w["evidence"], "dc_tie": bool(w.get("dc_tie")),
            })
        built["nodes"] = nodes_fixed
        built["edges"] = applied_edges
        st = built.setdefault("stats", {})
        st["main_size"] = sum(1 for n in nodes_fixed if n["main"])
        st["n_island_nodes"] = sum(1 for n in nodes_fixed if not n["main"])
        st["n_components"] = sum(cc1["meta"]["components"].values())
        built["disclosure_worklist_applied"] = {
            "worklist": str(OUT.relative_to(ROOT)), "n_conn": len(worklist),
            "region_fix_nodes": n_relabel, "off_main": st["n_island_nodes"],
            "note": ("独立実証(TEPCO公表/Wikipedia/J-POWER)の接続13本+大間region是正を適用。"
                     "--revert で戻せる。DC連系(由良-紀北)は tie 属性で識別。"),
        }
        BUILT.write_text(json.dumps(built, ensure_ascii=False,
                                    separators=(",", ":")), encoding="utf-8")
        print(f"★正典適用: all.json 更新（本系統外→{st['n_island_nodes']}）。"
              f"--revert で戻せる。バックアップ={BAK.name}")
    else:
        print("（正典は不変。適用するなら --write / 戻すなら --revert）")
    return 0


def _k5(la, lo):
    return (round(la, 5), round(lo, 5))


if __name__ == "__main__":
    raise SystemExit(main())
