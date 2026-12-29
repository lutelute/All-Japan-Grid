#!/usr/bin/env python3
"""公表の潮流実績で、流れているのに 0 と書かれた区間を見つける(年の平均から除くため)。

決まりと数えた結果は docs/reports/obs_stuck_zero_2026-12-30.md。除くのは裏の取れた区間だけで、
裏の取れない 0(ほんとうに止まっていた線など)は、0 MW として平均に残す。

  A. 一斉の 0: 同じ会社・同じ年度の表で、始まりと終わりの時刻が両方とも同じ 0 の続きが、
     別々の線に MIN_LINES 本以上ある(1 か所の変電所に集まっている組は除く)。表だけから判定する
  B. OCCTO の公表では流れている: 確かめた区間の一覧 config/obs_stuck_zero.yaml に載っているもの
     (一覧を作るのは scripts/find_stuck_zero_occto.py)

build_line_observations.py が読む。ここは表を読み書きしない。
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CONFIRMED = ROOT / "config" / "obs_stuck_zero.yaml"

MIN_HOURS = 24       # これより短い 0 の続きは見ない(仮)
MIN_LINES = 10       # 一斉の 0 と数える、別々の線の数(仮)
MAX_ONE_PLACE = 0.5  # 組の中で、いちばん多く出る端の変電所の名前が占めてよい割合(仮)

STAMP_RX = re.compile(r"(\d{4})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})\s*日?\s*[T ]?\s*(\d{1,2})?")


def stamp(s: object) -> str | None:
    """`2025年04月01日 00時`・`2025/4/1 1:00` → `2025-04-01 00`・`2025-04-01 01`(日時でなければ None)。"""
    m = STAMP_RX.search(str(s))
    if not m:
        return None
    y, mo, d, h = (int(x or 0) for x in m.groups())
    return f"{y:04d}-{mo:02d}-{d:02d} {h:02d}"


def fiscal_year(stamps) -> int | None:
    """表の中の日時から年度を出す(4 月始まり)。先頭や末尾の 1 行に引かれないよう、いちばん多い年度を採る。"""
    fy = Counter()
    for s in stamps:
        k = stamp(s)
        if k:
            y, m = int(k[:4]), int(k[5:7])
            fy[y - 1 if m <= 3 else y] += 1
    return fy.most_common(1)[0][0] if fy else None


def zero_runs(v: np.ndarray, min_hours: int = MIN_HOURS) -> list[tuple[int, int]]:
    """値がちょうど 0 の時刻が途切れず続くところ [始まり, 終わり)。空欄(NaN)があれば、そこで切れる。"""
    z = np.r_[0, (np.asarray(v, float) == 0).astype(np.int8), 0]
    k = np.flatnonzero(np.diff(z))
    return [(int(a), int(b)) for a, b in zip(k[::2], k[1::2]) if b - a >= min_hours]


def between_flows(v: np.ndarray, run: tuple[int, int]) -> bool:
    """0 の続きの直前と直後に、0 でない値があるか。

    表の端や空欄で切れた続きは、そこで流れが止まった・戻ったとは言えない(ふだんから 0 の線が、
    多くの列にそろって入る空欄で切れると、始まりと終わりの時刻がそろって見える)。
    """
    a, b = run
    return a > 0 and b < len(v) and bool(np.isfinite(v[a - 1]) and np.isfinite(v[b]))


def simultaneous(cols: list[dict], min_lines: int = MIN_LINES, min_hours: int = MIN_HOURS,
                 max_one_place: float = MAX_ONE_PLACE) -> dict[tuple, list[int]]:
    """一斉の 0(決まりの A)。cols の 1 つは 1 列で、鍵は

        table: (会社, 年度, 最初の時刻)   line: (名前, 端, 端)   runs: zero_runs のうち between_flows のもの

    答えは {(table, 始まり, 終わり): その組の cols の番号}。
    """
    groups: dict[tuple, list[int]] = defaultdict(list)
    for i, c in enumerate(cols):
        for a, b in c["runs"]:
            if b - a >= min_hours:
                groups[(c["table"], a, b)].append(i)
    out = {}
    for key, idx in groups.items():
        lines = {cols[i]["line"] for i in idx}
        if len(lines) < min_lines:
            continue
        ends = Counter(e for _, *es in lines for e in {x for x in es if x})
        if ends and ends.most_common(1)[0][1] > max_one_place * len(lines):
            continue                                          # 1 つの変電所が止まったのかもしれない
        out[key] = idx
    return out


def load_confirmed(path: Path = CONFIRMED) -> dict[tuple, dict]:
    """OCCTO で流れていると確かめた区間の一覧 {(会社, 年度, 系統区分, 送電線 No., 始まり, 時刻の数): 行}。"""
    import yaml
    if not path.exists():
        return {}
    d = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {(r["utility"], int(r["fiscal_year"]), str(r["scope"]), str(r["equipment_no"]), str(r["start"]),
             int(r["hours"])): r for r in d.get("spans") or []}
