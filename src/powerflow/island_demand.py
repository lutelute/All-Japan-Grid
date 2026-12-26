"""介入#88: 橋や海底ケーブルで本土とつながる島の需要を、国勢調査の人口の割合で決める。

需要は、県ごとの合計を変電所の母線へ電圧の重みで等分している(``full_from_built.allocate_loads``)。変電所の数は人口に
比例しないので、離島には人口の割合の 1.5〜3.1 倍の需要が付いていた。五島列島では 172 MW になり、松島からの 66 kV の
海底ケーブル 52 km では送れない。2026-12-24 の時点で、西の交流の潮流が厳しい許容誤差で解けない原因はこの 1 か所だった。

島の区域と人口は ``config/island_demand.yaml``。島の需要 = 県の需要 × (島の人口 / 県の人口)で、県と区域の合計は変えない。
島の中は、これまでどおり電圧の重みで分ける。無効化は環境変数 ``AJG_ISLAND_DEMAND=0``。

人口を数え直す(メッシュは git の外。``scripts/fetch_estat_mesh.py`` が取ってくる)::

    PYTHONPATH=. python -m src.powerflow.island_demand
"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Callable, Dict, Iterable, List, Optional, Tuple

CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "config", "island_demand.yaml")


def enabled() -> bool:
    """離島の需要を人口の割合で決めるか(既定 ON)。"""
    return os.environ.get("AJG_ISLAND_DEMAND") != "0"


@lru_cache(maxsize=4)
def load_islands(path: str = CONFIG) -> Tuple[dict, ...]:
    """表を読む。``share`` = 島の人口 / 県の人口、``area`` = shapely の多角形(経度, 緯度)。"""
    import yaml
    from shapely.geometry import Polygon

    with open(path, encoding="utf-8") as f:
        rows = yaml.safe_load(f)["islands"]
    return tuple({**r, "share": r["population"] / r["pref_population"],
                  "area": Polygon([(lon, lat) for lat, lon in r["area"]])} for r in rows)


def island_of(pref: str, lat: float, lon: float) -> Optional[str]:
    """県名と座標 → 島の名前。表に無ければ None。"""
    from shapely.geometry import Point

    for r in load_islands():
        if r["pref"] == pref and r["area"].covers(Point(lon, lat)):
            return r["name"]
    return None


def split_pref(pref: str, gwh: float, pref_gwh: float, buses: Iterable[int],
               at: Callable[[int], Tuple[float, float]]) -> List[Tuple[Optional[str], float, List[int]]]:
    """1 つの供給区域の中の県の需要を、島ごとの分と残りに分ける。

    ``gwh`` は、この区域に割り当てた県の需要(県が 2 つの区域にまたがるときは県の一部)、``pref_gwh`` は県全体の需要、
    ``at`` は母線 → (経度, 緯度)。返り値は (島の名前 か None, 需要, 母線) の並びで、None は島でない残り。
    島の分は 県全体 × 人口の割合。区域の中の県の母線がすべて島にあるとき(中国電力が送る愛媛県の島など)は、残りは無い。
    """
    share = {r["name"]: r["share"] for r in load_islands() if r["pref"] == pref}
    on: Dict[str, List[int]] = {}
    rest: List[int] = []
    for b in buses:
        lon, lat = at(b) if share else (None, None)
        name = None if lon is None else island_of(pref, lat, lon)
        (rest if name is None else on.setdefault(name, [])).append(b)
    parts = [(name, pref_gwh * share[name], bs) for name, bs in on.items()]
    left = gwh - sum(p[1] for p in parts)
    if rest and left <= 0:             # 島の分だけで県の割り当てを超える(想定外)→ 規則を使わない
        return [(None, gwh, list(buses))]
    return parts + ([(None, left, rest)] if rest else [])


def recount(mesh_dir: Optional[str] = None) -> List[dict]:
    """国勢調査の 1 km メッシュから、島と県の人口を数え直す(メッシュの中心が入るもの)。"""
    from shapely.geometry import Point

    from src.powerflow.load_estimator import MESH_POP_DIR, _load_mesh_population
    from src.powerflow.region_attribution import _pref_index, prefecture_of

    cells = _load_mesh_population(mesh_dir or MESH_POP_DIR)
    if not cells:
        raise FileNotFoundError("国勢調査のメッシュが無い(scripts/fetch_estat_mesh.py)")
    islands = load_islands()
    _, geoms, names = _pref_index()
    near = {n: g.buffer(0.05).bounds for g, n in zip(geoms, names) if n in {r["pref"] for r in islands}}
    pref_pop = {n: 0.0 for n in near}
    isl_pop = {r["name"]: 0.0 for r in islands}
    for lat, lon, pop in cells:
        if not any(x0 <= lon <= x1 and y0 <= lat <= y1 for x0, y0, x1, y1 in near.values()):
            continue
        pref = prefecture_of(lat, lon)
        if pref not in pref_pop:
            continue
        pref_pop[pref] += pop
        for r in islands:
            if r["pref"] == pref and r["area"].covers(Point(lon, lat)):
                isl_pop[r["name"]] += pop
    return [{"name": r["name"], "pref": r["pref"], "population": int(isl_pop[r["name"]]),
             "pref_population": int(pref_pop[r["pref"]]), "table": (r["population"], r["pref_population"])}
            for r in islands]


if __name__ == "__main__":
    for row in recount():
        now = (row["population"], row["pref_population"])
        print(f"{'一致' if now == row['table'] else '違う'} {row['name']}({row['pref']}) 数え直し {now} 表 {row['table']}")
