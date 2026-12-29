#!/usr/bin/env python3
"""線クリック用の観測実績オーバーレイ(年統計=集計値)を生成する.

出力: docs/data/flow_map/obs_local.json — 公開(2026-08-18オーナー判断)。
収録は年統計3値(平均/p95/最大)のみ=集計値。生の時系列(30分値×8760)は
従来どおり非公開。出典=各一般送配電事業者の系統情報公表(潮流実績)。

線ごとの欄: fy = 値を数えた表の年度(会社と線で違う)、n = 数えた時刻の数、
src・col = 値を採った元の表のファイル名と列(0 から)。平均・p95・最大は、どれもこの 1 列の値。
鍵は線の名前から空白・中黒・括弧を除いたもの(元の表の名前のままではない)で、同じ鍵の列が
いくつもあるとき(回線ごと・表ごと・年度ごと)は p95 のいちばん大きい列を採る。
zero_kept_h = 0 が続き、OCCTO の公表では流れている時刻が多いが、誤りと決められず、除かずに残した時刻の数(その線だけ)、
zero_h = 流れているのに 0 と書かれていたので除いた時刻の数(除いた線だけ。
docs/reports/obs_stuck_zero_2026-12-30.md)。全体の欄 fy = {会社: {年度: 線の数}}。
"""
import csv, json, os, re, unicodedata
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
SRC = Path(os.environ.get("AGJ_SYSTEM_DISCLOSURE") or ROOT / "data/external/system_disclosure")
OBS = SRC / "normalized/line_observations.csv"
NOTE = ("観測実績の年統計(集計値)。出典=各一般送配電事業者 系統情報公表(潮流実績)。年度は会社と線で違い、線ごとの fy に入れた。"
        "src と col は値を採った元の表のファイル名と列(0 から)。zero_h は、流れているのに 0 と書かれていたので平均から除いた時刻の数。zero_kept_h は、値が 0 のままで、別の公表(OCCTO)では流れている時刻が多い区間の時刻の数(除いていない)。生の時系列は収録しない")


def norm(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    return re.sub(r"[\s・()（）]", "", s)


def collect(rows) -> dict:
    out = {}
    for r in rows:
        if r.get("is_latest", "True") == "False":   # 古い年の公表は使わない(build_line_observations)
            continue
        k = norm(r.get("name"))
        if not k:
            continue
        try:
            mean = float(r.get("flow_mean_mw") or "nan")
            p95 = float(r.get("flow_p95_abs_mw") or "nan")
            mx = float(r.get("flow_max_abs_mw") or "nan")
        except ValueError:
            continue
        if p95 != p95:
            continue
        rec = out.get(k)
        if rec is None or p95 > rec["p95"]:
            out[k] = {"util": r.get("utility"), "kv": r.get("voltage_kv"),
                      "mean": None if mean != mean else round(mean, 1),
                      "p95": round(p95, 1),
                      "max": None if mx != mx else round(mx, 1),
                      "n": r.get("n_obs")}
            if r.get("fiscal_year"):
                out[k]["fy"] = int(float(r["fiscal_year"]))
            if r.get("source_flow") and r.get("col"):
                out[k].update(src=os.path.basename(r["source_flow"]), col=int(float(r["col"])))
            if int(float(r.get("n_zero_excluded") or 0)):
                out[k]["zero_h"] = int(float(r["n_zero_excluded"]))
            if int(float(r.get("n_zero_unsure") or 0)):
                out[k]["zero_kept_h"] = int(float(r["n_zero_unsure"]))
    return out


def years(lines: dict) -> dict:
    """{会社: {年度: 線の数}}。画面の「何年度の値か」はここから出す(決め打ちにしない)。"""
    c = Counter((v["util"], v["fy"]) for v in lines.values() if v.get("fy"))
    out: dict = {}
    for (u, fy), n in sorted(c.items()):
        out.setdefault(u, {})[str(fy)] = n
    return out


def main() -> None:
    with OBS.open(encoding="utf-8") as f:
        out = collect(csv.DictReader(f))
    dst = ROOT / "docs/data/flow_map/obs_local.json"
    dst.write_text(json.dumps({"note": NOTE, "fy": years(out), "lines": out}, ensure_ascii=False))
    print(f"obs_local: {len(out)}線(0 の区間を除いた線 {sum('zero_h' in v for v in out.values())}) -> {dst.name}")


if __name__ == "__main__":
    main()
