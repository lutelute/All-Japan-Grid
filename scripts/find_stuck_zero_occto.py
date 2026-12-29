#!/usr/bin/env python3
"""公表の潮流実績の 0 の続きのうち、OCCTO の公表では流れているものを探し、一覧 config/obs_stuck_zero.yaml を書く。

    python scripts/find_stuck_zero_occto.py --occto <地内基幹送電線の潮流実績の CSV の置き場> [--write]

決まりは docs/reports/obs_stuck_zero_2026-12-30.md の B。OCCTO の CSV(対象年月日・対象エリア・送電線名・
潮流方向・30 分ごとの値)はこのリポジトリに無いので、置き場を渡して手で回す。一覧に書くのは区間の始まりと長さ、
OCCTO で流れていた時刻の割合だけで、潮流の値は書かない。毎時の処理は、この一覧を読むだけ(build_line_observations.py)。
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.build_line_observations import SRC, numeric, read_flow, scope_of  # noqa: E402
from scripts.flow_zero_spans import CONFIRMED, fiscal_year, stamp, zero_runs  # noqa: E402

AREA = {"北海道": "hokkaido", "東北": "tohoku", "東京": "tokyo", "中部": "chubu", "北陸": "hokuriku", "関西": "kansai",
        "中国": "chugoku", "四国": "shikoku", "九州": "kyushu", "沖縄": "okinawa"}
COVERED = 0.9        # 0 の続きのうち、OCCTO の値がある時刻の割合(仮)
FLOWING = 0.9        # そのうち、OCCTO の値が 0 でない時刻の割合(仮)
MEDIAN_MW = 10.0     # そのあいだの OCCTO の大きさの中央値(仮。表の刻み 1 MW の 10 倍)
SAME_LINE = 0.9      # 同じ線だと言える、続きの外での大きさの相関(仮)


def nfkc(s: object) -> str:
    return re.sub(r"[\s'’`]", "", unicodedata.normalize("NFKC", str(s or "")))


def place(s: object) -> str:
    """「北新得SS」「新信濃変電所」→ 北新得・新信濃(端の名前どうしの突き合わせ用)。"""
    return re.sub(r"(変電所|開閉所|変換所|連系所|発電所|[A-Z]+)$", "", re.sub(r"[（(][^）)]*[）)]", "", nfkc(s)))


def read_occto(folder: Path) -> dict[tuple[str, str], tuple[pd.Series, set[str]]]:
    """{(会社, 線の名前): (1 時間の平均, 両端の名前)}。正方向の書き方が 2 通りある線・日の重なる線は捨てる。"""
    d = pd.concat([pd.read_csv(f, dtype=str, encoding="cp932") for f in sorted(folder.rglob("chinai_flow_*.csv"))])
    clock = [c for c in d.columns if re.fullmatch(r"\d{1,2}:\d{2}", c)]
    lag = pd.to_timedelta([c + ":00" for c in clock]).to_numpy()
    out = {}
    for (area, name), q in d.groupby([d["対象エリア"].map(AREA), d["送電線名"].map(nfkc)]):
        if q["潮流方向(正方向)"].nunique() != 1 or q["対象年月日"].duplicated().any():
            continue
        t = (pd.to_datetime(q["対象年月日"]).to_numpy().astype("M8[ns]")[:, None] + lag[None]).ravel()
        v = pd.to_numeric(q[clock].stack(future_stack=True), errors="coerce").to_numpy()
        ends = {place(x) for x in re.split(r"[→⇒]", q["潮流方向(正方向)"].iloc[0])}
        out[(area, name)] = (pd.Series(v, index=t).resample("1h").mean(), ends)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--occto", type=Path, required=True)
    ap.add_argument("--write", action="store_true", help="一覧を書く(付けなければ数だけ)")
    a = ap.parse_args()
    occto = read_occto(a.occto)
    print(f"OCCTO の線 {len(occto)}")
    spans, tally = [], {"比べた続き": 0, "OCCTO の値が足りない": 0, "OCCTO でも流れていない": 0, "同じ線と言えない": 0, "流れている": 0}
    files = sorted(SRC.glob("*/flow_actual/**/jisseki_*_line_*.csv")) + sorted(SRC.glob("tokyo/flow_actual/*/*/*.csv"))
    for path in files:
        u = path.parts[len(SRC.parts)]
        try:
            meta, ts = read_flow(path)
        except Exception:  # noqa: BLE001  読めない表は build_line_observations.py が知らせる
            continue
        fy = fiscal_year(ts.iloc[:, 0])
        when = None
        for _, m in meta.iterrows():
            hit = occto.get((u, nfkc(m["name"])))
            if hit is None:
                continue
            v = numeric(ts, m.col)
            runs = zero_runs(v)
            if not runs:
                continue
            if when is None:
                when = pd.to_datetime([f"{k[:10]} 00:00" if k else None for k in map(stamp, ts.iloc[:, 0])]) + pd.to_timedelta(
                    [int(k[11:]) if k else 0 for k in map(stamp, ts.iloc[:, 0])], unit="h")
            o = hit[0].reindex(when).to_numpy()
            if np.isfinite(o).mean() < 0.5:
                continue                      # OCCTO の無い年度の表
            for s, e in runs:
                tally["比べた続き"] += 1
                w = o[s:e]
                w = np.abs(w[np.isfinite(w)])
                if len(w) < COVERED * (e - s):
                    tally["OCCTO の値が足りない"] += 1
                    continue
                share = float((w > 0).mean())
                if share < FLOWING or float(np.median(w)) < MEDIAN_MW:
                    tally["OCCTO でも流れていない"] += 1
                    continue
                rest = np.isfinite(v) & np.isfinite(o)
                for x, y in runs:
                    rest[x:y] = False
                corr = float(np.corrcoef(np.abs(v[rest]), np.abs(o[rest]))[0, 1]) if rest.sum() > 24 and np.ptp(v[rest]) > 0 else float("nan")
                ends = {place(m.flow_positive_from), place(m.flow_positive_to)} == hit[1]
                same = "ends" if ends else "corr" if corr >= SAME_LINE else None
                tally["流れている" if same else "同じ線と言えない"] += 1
                print(f"  {u} {fy} {scope_of(path.name)} {when[s]:%Y-%m-%d %H} から {e - s} 時刻: OCCTO で流れている {share:.3f}、"
                      f"続きの外の相関 {corr:.2f}、両端が同じ {ends}{'' if same else ' → 一覧に入れない'}")
                if same:
                    spans.append({"utility": u, "fiscal_year": fy, "scope": scope_of(path.name),
                                  "equipment_no": str(m.equipment_no), "start": f"{when[s]:%Y-%m-%d %H}", "hours": e - s,
                                  "occto_flowing": round(share, 3), "same_line_by": same})
    print(tally)
    if a.write:
        import yaml
        CONFIRMED.write_text(
            "# 会社の公表の潮流実績で 0 と書かれているが、OCCTO の公表では流れている区間(年の平均から除く)。\n"
            "# 作るのは scripts/find_stuck_zero_occto.py、読むのは scripts/build_line_observations.py。\n"
            "# 決まりは docs/reports/obs_stuck_zero_2026-12-30.md の B。潮流の値は書かない。\n"
            + yaml.safe_dump({"spans": spans}, allow_unicode=True, sort_keys=False), encoding="utf-8")
        print(f"-> {CONFIRMED.relative_to(ROOT)} {len(spans)} 区間")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
