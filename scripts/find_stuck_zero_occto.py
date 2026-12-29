#!/usr/bin/env python3
"""公表の潮流実績の 0 の続きのうち、OCCTO の公表では流れているものを探し、一覧 config/obs_stuck_zero.yaml を書く。

    python scripts/find_stuck_zero_occto.py --occto <地内基幹送電線の潮流実績の CSV の置き場> [--write]

決まりは docs/reports/obs_stuck_zero_2026-12-30.md の「決まりの替え」の B。OCCTO の CSV(対象年月日・対象エリア・送電線名・
潮流方向・30 分ごとの値)はこのリポジトリに無いので、置き場を渡して手で回す。一覧に書くのは区間の始まりと長さ、
OCCTO で流れていた時刻の割合だけで、潮流の値は書かない。毎時の処理は、この一覧を読むだけ(build_line_observations.py)。
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.build_line_observations import SRC, numeric, read_flow, scope_of  # noqa: E402
from scripts.flow_zero_spans import CONFIRMED, MIN_HOURS, fiscal_year, stamp, zero_runs  # noqa: E402

AREA = {"北海道": "hokkaido", "東北": "tohoku", "東京": "tokyo", "中部": "chubu", "北陸": "hokuriku", "関西": "kansai",
        "中国": "chugoku", "四国": "shikoku", "九州": "kyushu", "沖縄": "okinawa"}
COVERED = 0.9        # 会社の表と OCCTO のそれぞれで、年度のこの割合以上の時刻に値がある線だけを比べる(仮)
FLOWING = 0.9        # 0 の続きのうち、OCCTO では流れている時刻の割合(仮)
FLOWING_MW = 12.0    # 流れているとみなす大きさ(仮。切り離した線の計器が 8 MW で止まったまま公表される例より大きく取る)
SAME_LINE = 0.9      # どちらも 0 でない時刻の相関がこれ以上なら、同じ線の値だとみなす(仮)
UNSURE = 0.5         # 値の合わない線でも、OCCTO でこの割合より多くの時刻に流れていれば、0 が続くことを注に出す(除かない。仮)


def nfkc(s: object) -> str:
    return re.sub(r"[\s'’`]", "", unicodedata.normalize("NFKC", str(s or "")))


def place(s: object) -> str:
    """「北新得SS」「新信濃変電所」→ 北新得・新信濃(端の名前どうしの突き合わせ用)。"""
    return re.sub(r"(変電所|開閉所|変換所|発電所|[A-Z]+)$", "", re.sub(r"[（(][^）)]*[）)]", "", nfkc(s)))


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


def read_tables(names: set[tuple[str, str]]) -> tuple[list[dict], Counter]:
    """会社の表のうち、OCCTO に同じ名前のある列。2 つ目は (会社, 年度, 名前) の列の数。"""
    cols, many = [], Counter()
    for path in sorted(SRC.glob("*/flow_actual/**/jisseki_*_line_*.csv")) + sorted(SRC.glob("tokyo/flow_actual/*/*/*.csv")):
        u = path.parts[len(SRC.parts)]
        try:
            meta, ts = read_flow(path)
        except Exception:  # noqa: BLE001  読めない表は build_line_observations.py が知らせる
            continue
        keys = [stamp(x) for x in ts.iloc[:, 0]]
        fy = fiscal_year(ts.iloc[:, 0])
        when = pd.to_datetime([k and f"{k[:10]} {k[11:]}:00" for k in keys], errors="coerce")
        for _, m in meta.iterrows():
            many[(u, fy, nfkc(m["name"]))] += 1
            if (u, nfkc(m["name"])) in names:
                cols.append({"utility": u, "fiscal_year": fy, "scope": scope_of(path.name), "equipment_no": str(m.equipment_no),
                             "name": nfkc(m["name"]), "ends": {place(m.flow_positive_from), place(m.flow_positive_to)},
                             "values": numeric(ts, m.col), "when": when})
    return cols, many


def judge(v: np.ndarray, o: np.ndarray) -> tuple[float | None, list[tuple[int, int, float]]]:
    """(どちらも 0 でない時刻の相関の大きさ, [(続きの始まり, 終わり, OCCTO で FLOWING_MW を超える時刻の割合)])。

    会社の表が 1 年まるごと 0 なら、比べる値が無いので相関は None(このときだけ、両端の名前で同じ線かを見る)。
    """
    both = np.isfinite(v) & np.isfinite(o) & (v != 0) & (o != 0)
    corr = abs(float(np.corrcoef(v[both], o[both])[0, 1])) if both.sum() >= MIN_HOURS and np.ptp(v[both]) and np.ptp(o[both]) else 0.0
    if not np.any(np.nan_to_num(v)):
        corr = None
    return corr, [(a, b, float(np.mean(np.abs(np.nan_to_num(o[a:b])) > FLOWING_MW))) for a, b in zero_runs(v)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--occto", type=Path, required=True)
    ap.add_argument("--write", action="store_true", help="一覧を書く(付けなければ数だけ)")
    a = ap.parse_args()
    occto = read_occto(a.occto)
    print(f"OCCTO の線 {len(occto)}")
    cols, many = read_tables(set(occto))
    spans, unsure, tally = [], [], Counter()
    for c in cols:
        flow, ends = occto[(c["utility"], c["name"])]
        v, o = c["values"], flow.reindex(c["when"]).to_numpy()
        if many[(c["utility"], c["fiscal_year"], c["name"])] > 1:
            tally["同じ名前の列が 2 つ以上"] += 1
            continue
        if np.isfinite(v).mean() < COVERED or np.isfinite(o).mean() < COVERED:
            tally["値のある時刻が足りない(OCCTO の無い年度を含む)"] += 1
            continue
        corr, runs = judge(v, o)
        tally["比べた列"] += 1
        same = c["ends"] == ends if corr is None else corr >= SAME_LINE
        tally["うち 2 つの値が合う列"] += corr is not None and same
        for s, e, share in runs:
            ok = share >= FLOWING and same
            tally["0 の続き"] += 1
            tally["除く"] += ok
            span = {"utility": c["utility"], "fiscal_year": c["fiscal_year"], "scope": c["scope"], "equipment_no": c["equipment_no"],
                    "start": f"{c['when'][s]:%Y-%m-%d %H}", "hours": int(e - s), "occto_flowing": round(share, 3),
                    **({"same_line_by": "ends"} if corr is None else {"corr": round(corr, 2)})}
            if ok:
                spans.append(span)
            elif share > UNSURE and not same:
                unsure.append(span)
            if share > UNSURE:
                print(f"  {c['utility']} {c['fiscal_year']} {c['scope']} No.{c['equipment_no']} {c['when'][s]:%Y-%m-%d %H} から {e - s} 時刻: "
                      f"OCCTO で {FLOWING_MW:g} MW を超える {share:.3f}、相関 {'出ない' if corr is None else f'{corr:.2f}'}、両端が同じ {c['ends'] == ends}{'' if ok else ' → 除かない'}")
    print(dict(tally))
    if a.write:
        import yaml
        CONFIRMED.write_text(
            "# 会社の公表の潮流実績で 0 と書かれているが、OCCTO の公表では流れている区間(年の平均から除く)。\n"
            "# 作るのは scripts/find_stuck_zero_occto.py、読むのは scripts/build_line_observations.py。\n"
            "# 決まりは docs/reports/obs_stuck_zero_2026-12-30.md の「決まりの替え」の B。潮流の値は書かない。\n"
            "# occto_flowing は OCCTO の値が 12 MW を超える時刻の割合、corr はどちらも 0 でない時刻の相関\n"
            "# (1 年まるごと 0 で相関が出ない列だけ、両端の名前が同じことで見る)。\n"
            "# unsure は、OCCTO では流れている時刻が多いが、2 つの公表の値が合わない線。平均から除かず、0 が続くことだけを画面に出す。\n"
            + yaml.safe_dump({"spans": spans, "unsure": unsure}, allow_unicode=True, sort_keys=False), encoding="utf-8")
        print(f"-> {CONFIRMED.relative_to(ROOT)} 除く {len(spans)} 区間・注だけ {len(unsure)} 区間")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
