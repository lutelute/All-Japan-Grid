#!/usr/bin/env python3
"""公表の潮流実績で、流れているのに 0 と書かれた区間を見つける(年の平均から除くため)。

決まりと数えた結果は docs/reports/obs_stuck_zero_2026-12-30.md。除くのは裏の取れた区間だけで、
裏の取れない 0(ほんとうに止まっていた線など)は、0 MW として平均に残す。

  A. 一斉の 0: 同じ表(会社・年度・系統区分)で、同じ時刻に始まる 0 の続きが MIN_LINES 本以上ある。
     続きの前の 1 週は流れていた列だけを数え、組でいちばん多い終わりの時刻までを除く。表だけから判定する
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

MIN_HOURS = 168      # これより短い 0 の続きは見ない(1 週。仮)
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


def flowed_before(v: np.ndarray, start: int, hours: int = MIN_HOURS) -> bool:
    """0 の続きが始まる前に流れていたか: 前の hours 時刻の半分より多くが 0 でなく、直前の時刻が空欄でない。

    直前が空欄の続きは、いつ止まったのかが分からない。多くの列にそろって入る空欄で切れると、別々の時刻に
    止まった線や、ふだんから 0 の線の始まりが、そろって見える。
    """
    w = np.nan_to_num(np.asarray(v[max(start - hours, 0):start], float))
    return len(w) > 0 and bool(np.isfinite(v[start - 1])) and float(np.mean(w != 0)) > 0.5


def simultaneous(cols: list[dict], min_lines: int = MIN_LINES, max_one_place: float = MAX_ONE_PLACE) -> dict[tuple, dict]:
    """一斉の 0(決まりの A)。cols の 1 つは 1 列で、鍵は

        table: (会社, 年度, 系統区分)   line: (名前, 端, 端)   runs: zero_runs のうち flowed_before のもの

    答えは {(table, 始まり): {cols の番号: (始まり, 除く終わり)}}。除く終わりは、組でいちばん多い終わりの時刻まで
    (それより先まで 0 の列は、そろって戻ったあとの分を残す)。
    """
    groups: dict[tuple, dict[int, int]] = defaultdict(dict)
    for i, c in enumerate(cols):
        for a, b in c["runs"]:
            groups[(c["table"], a)][i] = b
    out = {}
    for (table, a), ends in groups.items():
        lines = {cols[i]["line"] for i in ends}
        if len(lines) < min_lines:
            continue
        place = Counter(e for _, *es in lines for e in {x for x in es if x})
        if place and place.most_common(1)[0][1] > max_one_place * len(lines):
            continue                                          # 1 つの変電所が止まったのかもしれない
        common = Counter(ends.values()).most_common(1)[0][0]
        out[(table, a)] = {i: (a, min(b, common)) for i, b in ends.items()}
    return out


def load_confirmed(path: Path = CONFIRMED, part: str = "spans") -> dict[tuple, dict]:
    """OCCTO で流れていると確かめた区間の一覧 {(会社, 年度, 系統区分, 送電線 No., 始まり, 時刻の数): 行}。

    part="unsure" は、確かめきれなかった区間(除かずに、0 が続くことだけを画面に出す)。
    """
    import yaml
    if not path.exists():
        return {}
    d = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {(r["utility"], int(r["fiscal_year"]), str(r["scope"]), str(r["equipment_no"]), str(r["start"]),
             int(r["hours"])): r for r in d.get(part) or []}
