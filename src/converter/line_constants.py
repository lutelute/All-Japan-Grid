"""送電線の定数(介入#89): 級・導体数・地中か架空か・周波数から、1 回線ぶんの R・X・C と許容電流を作る。

2026-12-24 までの計算は、級ごとに 1 組の値(config/line_types.yaml)を、地中線にも架空の値のまま、50 Hz と 60 Hz で同じ
X のまま使っていた。各社が公表しているインピーダンス(様式5)と比べると、地中線は X が 1/3・静電容量が 20 倍で、
60 Hz の X は 50 Hz の 1.2 倍になる。ここでは次のように作る。

- 架空の X・C: 導体の並びから式で出す(等価線間距離・素導体の間隔と半径は config/line_constants.yaml)::

      L = 0.05/n + 0.4605 log10(D/re)  [mH/km]     C = 0.02413 / log10(D/re)  [µF/km]     re = (r s^(n-1))^(1/n)

  公表の X・B の中央値と、級・導体数・周波数のどの組でも 1 割以内で合う(``scripts/build_line_constants.py``)
- 許容電流: 公表の設備容量の、会社・級・導体数・回線数(1 か 2 以上)ごとの中央値(10 線に満たない組は全国の中央値)
- 架空の R: 公表の抵抗の中央値。公表の少ない級(77 kV 以下と、一部の会社の 110・154 kV)は、線ごとの太さ(設備容量から)の抵抗を
  公表の予想潮流の 2 乗で重み付けした平均。どちらも級の代表値で、送電損失が合うように決めてある
- 地中: 級ごとの代表値(公表の特性インピーダンス 25〜76 Ω と合うもの)
- 架空と地中がまじる線: 長さで足し合わせる。許容電流は、地中が ``cable_limits_from`` 以上あれば小さいほう

導体数が分からない線は、級の普通の数(``default``)で計算する。正典の枝には、分からないことをそのまま(欄なしで)残す。
"""
from __future__ import annotations

import functools
import math
import os
from pathlib import Path

import yaml

CONFIG = Path(__file__).resolve().parents[2] / "config" / "line_constants.yaml"


@functools.lru_cache(maxsize=4)
def load(path: str | None = None) -> dict:
    with open(path or CONFIG, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _nearest(table: dict, kv: float) -> int:
    return min(table, key=lambda k: (abs(k - kv), -k))


def bundle_radius(n: int, spacing_m: float, radius_m: float) -> float:
    """n 導体を正多角形に並べたときの等価半径(m)。"""
    if n <= 1:
        return radius_m
    return (n * radius_m * (spacing_m / (2 * math.sin(math.pi / n))) ** (n - 1)) ** (1.0 / n)


def inductance_capacitance(kv: float, n: int, cfg: dict | None = None) -> tuple[float, float]:
    """架空線 1 回線の (L [mH/km], C [µF/km])。"""
    g = (cfg or load())["overhead"]["geometry"]
    g = g[_nearest(g, kv)]
    lg = math.log10(g["gmd_m"] / bundle_radius(n, g["spacing_m"], g["radius_mm"] / 1000))
    return 0.05 / n + 0.4605 * lg, 0.02413 / lg


def surge_impedance(kv: float, n: int, cfg: dict | None = None) -> float:
    """架空線の特性インピーダンス √(L/C) (Ω)。線の長さにも周波数にも依らないので、公表の %X・%B から導体数を言い当てられる。"""
    ind, cap = inductance_capacitance(kv, n, cfg)
    return math.sqrt(ind * 1e-3 / (cap * 1e-6))


def conductors_from_surge(kv: float, ohm: float, cfg: dict | None = None) -> int | None:
    """公表の特性インピーダンス → 1 相の導体数。0 = 地中線、None = 境目で決められない。"""
    cfg = cfg or load()
    if ohm < cfg["surge"]["cable_below"]:
        return 0
    rows = cfg["surge"]["conductors"]
    for n, (lo, hi) in rows[_nearest(rows, kv)].items():
        if lo <= ohm <= hi:
            return int(n)
    return None


def _published(cfg: dict, kv: float, kind, region: str | None) -> list[dict]:
    """公表の代表値の行を、使う順に(会社の行 → 全国の行)。"""
    area = ((cfg.get("areas") or {}).get(region or "") or {}).get(kv) or {}
    return [row for row in (area.get(kind), (cfg["medians"].get(kv) or {}).get(kind)) if row]


def _ampacity(rows: list[dict], circuits: int = 0) -> float | None:
    """1 回線の許容電流(kA)。``circuits`` が 1 なら、1 回線の線の値(あれば)。"""
    row = next((r for r in rows if "max_i_ka" in r), {})
    return row.get("one_circuit_ka", row.get("max_i_ka")) if circuits == 1 else row.get("max_i_ka")


def overhead(kv: float, f_hz: float, wires: int = 0, region: str | None = None, circuits: int = 0, cfg: dict | None = None) -> dict:
    """架空線 1 回線・1 km の定数。``wires`` が 0(不明)なら級の普通の導体数、``circuits`` は同じ 2 点を結ぶ回線の数(0 = 不明)。

    代表値の表に無い導体数は、いちばん近い数の行から、R は反比例・許容電流は比例で出す。
    """
    cfg = cfg or load()
    normal = cfg["overhead"]["default"]
    n = int(wires) or int(normal[_nearest(normal, kv)])
    table = {k: [m for m in row if m != "cable"] for k, row in cfg["medians"].items()}
    k = _nearest({c: q for c, q in table.items() if q}, kv)
    base = min(table[k], key=lambda q: (abs(q - n), q))
    rows = _published(cfg, k, base, region)
    ohm = next(r["r_ohm_per_km"] for r in rows if "r_ohm_per_km" in r)
    ind, cap = inductance_capacitance(kv, n, cfg)
    return {"r_ohm_per_km": ohm * base / n, "x_ohm_per_km": 2 * math.pi * f_hz * ind * 1e-3,
            "c_nf_per_km": cap * 1e3, "max_i_ka": _ampacity(rows, circuits) * n / base, "wires": n}


def cable(kv: float, f_hz: float, region: str | None = None, cfg: dict | None = None) -> dict:
    """地中線 1 回線・1 km の定数。表の X は 50 Hz の値で、60 Hz では 1.2 倍。C は周波数に依らない。"""
    cfg = cfg or load()
    k = _nearest(cfg["cable"], kv)
    row = cfg["cable"][k]
    return {"r_ohm_per_km": row["r_ohm_per_km"], "x_ohm_per_km": row["x_ohm_per_km_50hz"] * f_hz / 50.0,
            "c_nf_per_km": float(row["c_nf_per_km"]), "max_i_ka": _ampacity(_published(cfg, k, "cable", region)) or row["max_i_ka"], "wires": 1}


def line_constants(kv: float, f_hz: float, km: float = 1.0, cable_km: float = 0.0, wires: int = 0,
                   region: str | None = None, circuits: int = 0, cfg: dict | None = None) -> dict:
    """1 本の線(架空と地中がまじってよい)の、1 km あたりの定数と 1 回線の許容電流。

    ``km`` は線の長さ、``cable_km`` はそのうち地中の長さ。R・X・C は長さで重みを付けて足し合わせる。
    """
    cfg = cfg or load()
    share = min(max(cable_km / km, 0.0), 1.0) if km > 0 else (1.0 if cable_km > 0 else 0.0)
    over = overhead(kv, f_hz, wires, region, circuits, cfg)
    if share <= 0:
        return {**over, "cable_share": 0.0}
    under = cable(kv, f_hz, region, cfg)
    if share >= 1:
        return {**under, "cable_share": 1.0}
    out = {k: under[k] * share + over[k] * (1 - share) for k in ("r_ohm_per_km", "x_ohm_per_km", "c_nf_per_km")}
    limit = share >= cfg["cable_limits_from"]
    return {**out, "max_i_ka": min(over["max_i_ka"], under["max_i_ka"]) if limit else over["max_i_ka"],
            "wires": over["wires"], "cable_share": share}


# ── 正典の枝 ─────────────────────────────────────────────────────────────────

def enabled() -> bool:
    """この作り方を使うか。``AGJ_LINE_CONSTANTS=legacy`` と、前の表を較正した値を使う ``AGJ_CALIBRATED_LINES=1``(#46)で切る。"""
    return os.environ.get("AGJ_LINE_CONSTANTS") != "legacy" and os.environ.get("AGJ_CALIBRATED_LINES", "") != "1"


def legacy_params(kv: float, f_hz: float) -> dict | None:
    """2026-12-24 までの値: 級ごとに 1 組(config/line_types.yaml)。"""
    from src.converter.line_parameters import get_line_parameters_safe
    from src.utils.voltage import KV_CLASSES
    near = min(KV_CLASSES, key=lambda k: abs(k - kv)) if kv > 0 else kv
    return get_line_parameters_safe(near, f_hz, calibrated=os.environ.get("AGJ_CALIBRATED_LINES", "") == "1")


def edge_params(edge: dict, kv: float, f_hz: float, km: float, region: str | None = None, circuits: int = 0) -> dict | None:
    """正典の枝 1 本の、1 km あたりの定数と 1 回線の許容電流。``cable_km`` と ``wires`` が無い枝は、架空・導体数不明。

    ``circuits`` は同じ 2 点を同じ級で結ぶ回線の数(枝をまたいで足したもの)。
    """
    if not enabled():
        return legacy_params(kv, f_hz)
    return line_constants(kv, f_hz, km, float(edge.get("cable_km") or 0.0), int(edge.get("wires") or 0), region, circuits)
