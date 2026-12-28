"""介入#93: 県の需要を、電圧別の需要の統計と公表の変圧器の台数で、変電所へ配る。

もとは県の需要を変電所の数で割り、電圧の重みだけを掛けていた。1 台の変電所にも 4 台の変電所にも同じ需要が付くので、
人の少ない地域の 66 kV の長い線に需要が載り過ぎ、都市の変電所では足りなかった。

県の需要は、電力調査統計に高圧・低圧の分と特別高圧の分がある(``data/reference/pref_demand_fy2024.json``)。

* **高圧・低圧の分** — 配電用変圧器(二次 6.6 kV)を通る。変電所ごとの公表の台数から引いた容量(会社・電圧の組・台数ごとの中央値)に
  比例させる。この容量は、県ごとの高圧・低圧の需要と相関 0.98(47 都道府県、対数)で、平均の稼働率はどの県も 23〜44 % に入る。
* **特別高圧の分** — 工場・鉄道などの需要家が、自分の変電所で受ける。公表の一覧に無い敷地へ契約電力の目安(供給電圧の級ごと)、
  22・33 kV の需要家へ降ろす公表の変圧器(その先の線が正典に無いもの)へ容量に比例させる。目安を超える分は、地図に無い需要家の
  分とみて、高圧・低圧の分と同じに配る。

県・区域の合計は変えない。公表の配電用変圧器が 1 台も無い区画と、県の分からない母線は、もとの配り方のまま。
無効化は環境変数 ``AJG_SUBSTATION_DEMAND=0``。
"""
from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from typing import Dict, Iterable, Mapping, Optional, Tuple

from src.model.site_transformers import kv_class
from src.powerflow.pref_demand import load_pref_demand
from src.powerflow.site_kind import CUSTOMER_KINDS, NO_LOAD_KINDS

UNITS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "config", "transformer_capacity_by_pair.json")
#: 特別高圧の需要家 1 か所の契約電力の目安 (級の上限 kV, MW)。供給約款の標準電圧の区分は、20・30 kV が 2,000〜10,000 kW、
#: 60・70 kV が 10,000〜50,000 kW、その上が 50,000 kW 以上。範囲の幾何平均と、いちばん上は下限
CONTRACT_MW = ((40, 4.5), (100, 22.0), (math.inf, 50.0))
#: 電力会社の変電所とも需要家とも分からない敷地は、この級から上なら需要を配らない(送電用の変電所とみる)
TRANSMISSION_KV = 187


def enabled() -> bool:
    """変圧器の台数と電圧別の統計で配るか(既定 ON)。"""
    return os.environ.get("AJG_SUBSTATION_DEMAND") != "0"


@lru_cache(maxsize=2)
def _capacity(path: str = UNITS_PATH) -> Tuple[dict, dict]:
    """公表の容量の中央値: ({(会社, 上位, 下位, 台数): 1 変電所の MVA}, {(上位, 下位): 1 台の MVA})。会社 "national" は全国。"""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    pair = lambda k: tuple(int(x) for x in k.split("/"))  # noqa: E731
    return ({(u, *pair(k), int(n)): v for u, t in d["median_mva_by_count"].items() for k, r in t.items() for n, v in r.items()},
            {pair(k): v["unit_median_mva"] for k, v in d["pairs"].items() if v.get("unit_median_mva")})


def bank_mva(utility: str, hv: float, lv: int, n: int) -> float:
    """変圧器 ``n`` 台の変電所の容量。会社・組・台数ごとの中央値で、その台数の行が無ければ、同じ会社のいちばん近い台数の値 × 台数の比
    → 全国の同じ台数 → 1 台の中央値(上位の級がいちばん近い組) × 台数。"""
    by_count, unit = _capacity()
    h, m = kv_class(hv), min(n, 4)
    own = [(abs(k - m), -k) for k in range(1, 5) if (utility, h, lv, k) in by_count]
    if own:
        k = -min(own)[1]
        return by_count[utility, h, lv, k] * m / k
    if ("national", h, lv, m) in by_count:
        return by_count["national", h, lv, m]
    near = [(abs(math.log(h / a)), -a) for a, b in unit if b == lv]
    return n * unit[-min(near)[1], lv] if near else 0.0


def site_capacity(bank: Optional[Tuple[str, list]], levels: Iterable[float], kind: str = "") -> Dict[float, Tuple[float, float]]:
    """1 つの変電所の、母線の級ごとの (配電用変圧器の MVA, 特別高圧の需要家の MW)。

    ``bank`` は ``site_transformers.load_banks`` の 1 行(公表の一覧に無ければ None)、``kind`` は正典の点の種類。
    変圧器は上位の級の母線の需要になる。22・33 kV の母線が正典にあれば、その先の需要はその母線と先の変電所で数える。
    """
    levels = sorted(set(levels))
    if not levels or kind in NO_LOAD_KINDS:
        return {}
    if bank is None:
        top = levels[-1]
        if top >= TRANSMISSION_KV and kind not in CUSTOMER_KINDS:
            return {}
        return {levels[0]: (0.0, next(mw for kv, mw in CONTRACT_MW if (top or 66.0) < kv))}
    have = {kv_class(v): v for v in levels}
    out: Dict[float, Tuple[float, float]] = {}
    for hv, lv, n in bank[1]:
        if lv in have or not (lv < 10 or 20 <= lv < 40):      # 送電用の変圧器と、発電機の 11・13 kV の変圧器は数えない
            continue
        if hv is not None and hv < 20:                         # 発電所の中の 11/6 kV など
            continue
        at = have.get(hv) if hv in have else min((v for v in levels if v > lv), default=levels[-1])
        mva = bank_mva(bank[0], hv or at, 6 if lv < 10 else lv, n)
        a, b = out.get(at, (0.0, 0.0))
        out[at] = (a + mva, b) if lv < 10 else (a, b + mva)
    return out


def special_share(pref: str) -> float:
    """県の需要のうち、特別高圧の割合。"""
    r = load_pref_demand()["prefectures"].get(pref) or {}
    return r["tokubetsu_koatsu_gwh"] / r["total_gwh"] if r.get("total_gwh") else 0.0


def split(pref: str, mw: float, buses: Iterable[int], feeder: Mapping[int, float],
          customer: Mapping[int, float]) -> Optional[Dict[int, Tuple[float, float]]]:
    """県(または島)の需要 ``mw`` を母線へ分ける。{母線: (高圧・低圧の MW, 特別高圧の MW)}。配電用変圧器が無ければ None。"""
    buses = list(buses)
    f = {b: feeder.get(b, 0.0) for b in buses}
    c = {b: customer.get(b, 0.0) for b in buses}
    total_f, total_c = sum(f.values()), sum(c.values())
    if total_f <= 0:
        return None
    special = min(mw * special_share(pref), total_c)
    return {b: ((mw - special) * f[b] / total_f, special * c[b] / total_c if total_c else 0.0)
            for b in buses if f[b] or c[b]}
