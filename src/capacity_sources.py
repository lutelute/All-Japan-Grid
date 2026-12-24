"""出典付き容量（D層）を「読む側」へ渡す索引 — 潮流と CIM の共通入口。

## なぜ src に置くか

出典付き容量は `scripts/apply_capacity_sources.py` が D層
`docs/data/plants_*.geojson` に書き込む。一方、潮流と CIM が読むのは R層
`data/<region>_plants.geojson`（OSM 生抽出）なので、2026-08-09 の監査時点で
**出典値がどちらにも届いていなかった**
（`docs/reports/capacity_provenance_reach_2026-08-09.md`
「CIM が読む plants geojson で `capacity_mw_sourced` を持つのは 0 件」）。

R層は書き換えない（層の分離を守る）ので、**読む側がここを引く**。

置き場所が `scripts/` ではなく `src/` なのは、`src/cim/exporter.py` から引くのに
`sys.path` を実行時にいじる必要をなくすため。実行時の sys.path 差し込みは
「便利のための自動探索が試験の隔離を破る」典型で、pytest のモジュール解決を
汚す。`src` は既にパッケージなので普通に import できる。

索引が 1 箇所にあることも要点 — `_DEFAULT_CAP` が 4 箇所に散って
「テストが守っているのは 2 箇所だけ」になった轍を踏まない。
2026-12-24 からは、出力の分からない発電所に入れる既定の容量(介入#25)もここの 1 か所だけに置く。
"""
from __future__ import annotations

import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D_LAYER_PLANTS = os.path.join(ROOT, "docs", "data", "plants_all.geojson")

SOURCED_FIELDS = ("capacity_mw_sourced", "capacity_source_url",
                  "capacity_source_type", "capacity_source_conf",
                  "capacity_source_note")

# 介入#25: 出力の分からない発電所に入れる、燃料ごとの既定の容量(MW)。出典のない仮の値。
# 潮流(full_from_built)・網づくり(snapped_topology)・監査(scripts/capacity/audit_generation_fleet)がここを読む。
#
# 値は、出力の分かる同じ燃料の発電所の、小さいほうから 4 分の 1 の所の値(下4分位)を丸めたもの(2026-12-24、
# data/*_plants.geojson)。出力が分からないまま残るのは、公表の一覧を当たっても出てこない小さな発電所なので、
# 真ん中や平均より小さい側を使う。それまでは水力 50・石炭 600・ガス 400・石油 300・そのほか 30 MW で、市町村の
# 小水力や清掃工場が大きな電源になり、白老の製紙工場に入った 600 MW が室蘭の 66 kV を 179% にしていた。
#   燃料: 出力の分かる数 / 下4分位 / 真ん中(MW)。 水力 1,049 / 2.8 / 8.6、石炭 71 / 112 / 312、ガス 74 / 150 / 625、
#   石油 48 / 12.8 / 27.5、地熱 16 / 14.5 / 27.5、風力 22 / 12 / 19.3、バイオマス 46 / 20.5 / 71、廃棄物 11 / 8.5 / 15
# 太陽光だけは OSM の出力のタグの真ん中(0.10 MW、2026-08-10)のまま。出力を調べて足したのは大きい所ばかりで、
# 分かっている発電所の分布が、分からない約 18,500 か所を代表しない。燃料の分からない発電所も、ほとんどが名前の無い
# 小さな太陽光なので、同じ値にする。原子力に出力の分からないものは無い(値は使われない)。
# 元の値に戻すとき: 潮流の引数 --default-cap 燃料=MW(例 hydro=50 coal=600 gas=400 oil=300 waste=30 unknown=30)
DEFAULT_CAPACITY_MW = {
    "nuclear": 1000.0, "coal": 110.0, "gas": 150.0, "oil": 13.0, "hydro": 3.0, "geothermal": 15.0,
    "wind": 12.0, "biomass": 20.0, "waste": 8.5, "solar": 0.10,
}
DEFAULT_CAPACITY_FALLBACK_MW = 0.10

_CACHE: dict | None = None


def default_capacity_mw(fuel) -> float:
    """出力の分からない発電所に入れる容量(MW)。"""
    return DEFAULT_CAPACITY_MW.get(fuel, DEFAULT_CAPACITY_FALLBACK_MW)


def geo_key(region, lon: float, lat: float) -> str:
    """座標キー。`scripts/apply_capacity_sources.geo_key` と同じ書式（4桁丸め）。"""
    return f"{region}:{lon:.4f},{lat:.4f}"


def sourced_capacity_index(path: str | None = None) -> dict:
    """{座標キー: {capacity_mw_sourced, capacity_source_url, ...}}。

    実測（2026-08-10）: D層に 350 件、R層と **350/350 一致・重複キー 0**。

    ⚠ 出典値 **0 は残す**（大間原発＝運転開始未定 等）。呼ぶ側で
    「0 だから既定値」と落としてはいけない — 0 も出典のある値である。

    path を明示した場合はキャッシュを使わない（テストが別ファイルを渡せるように）。
    """
    global _CACHE
    if path is None and _CACHE is not None:
        return _CACHE
    idx: dict = {}
    p = path or D_LAYER_PLANTS
    if os.path.exists(p):
        with open(p, encoding="utf-8") as fh:
            for ft in json.load(fh).get("features", []):
                pr = ft.get("properties") or {}
                g = ft.get("geometry") or {}
                if "capacity_mw_sourced" not in pr or g.get("type") != "Point":
                    continue
                idx[geo_key(pr.get("_region"), g["coordinates"][0],
                            g["coordinates"][1])] = {
                    f: pr[f] for f in SOURCED_FIELDS if f in pr}
    # **空はキャッシュしない。** 空を焼き付けると、一時的にファイルが見えない状況
    # （テストが `os.path.exists` を差し替えている最中など）で引かれた 0 件が
    # プロセス全体へ漏れる。2026-08-10 に実際にこれで 2 本落ちた。
    if path is None and idx:
        _CACHE = idx
    return idx


def reset_cache() -> None:
    """テスト用。プロセス内キャッシュを捨てる。"""
    global _CACHE
    _CACHE = None
