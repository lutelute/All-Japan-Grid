"""変電所の中で、どの電圧階級どうしを変圧器で結ぶか。

構造 DB(``scripts/build_substation_structure.py``)も潮流モデル(``run_full_powerflow_from_db``)も、
変電所にある電圧階級を高い順に隣どうしで結ぶ「梯子」を仮定してきた。OSM に巻線電圧つきの実機が
描かれている変電所では、梯子が段を飛ばす実機(275/77 kV の直結など)を見落とす
(docs/reports/station_node_breaker_adoption_2026-10-07.md §5)。

:func:`link_levels` は次の順で組を決める(介入 #48)。

1. OSM で観測した組のうち、両端がその変電所の階級にあるものを全部張る(``osm``)。
2. それでもつながらない階級を、梯子の順に、別の成分どうしをつなぐときだけ張る(``ladder``)。

観測が無い変電所は従来の梯子とまったく同じ。観測は「描かれていない変圧器が無い」ことは示さないので、
観測で覆えない階級は梯子で残す(どの階級も孤立させない)。

観測した組は ``data/stations/observed_transformer_pairs.json``(``scripts/compare_station_layers.py`` が
node-breaker 観測層から書き出す。追跡しているので PBF が無くても再現できる)。

介入 #49(2026-10-08、オーナー「直す」): 各社の空容量・予想潮流一覧(一次資料)の組がある変電所では、
観測より先にその組を張る(``published``)。入力は ``data/reference/published_transformer_pairs.json``
(``scripts/score_transformer_topology.py --export`` が、今のモデルと公表が食い違う変電所だけを書き出す。
電圧の組だけで、台数・容量は含まない)。優先は 公表 > 観測 > 梯子。

介入 #92(2026-12-24): 同じ公表一覧の、変電所ごとの変圧器の台数(``data/reference/transformer_bank_counts.jsonl``)。
:func:`load_banks` で読み、:func:`resolve_banks` で 2 つの級の間の台数にする。組もここから取る(#49 の表より広い)。

#92 の追補(2026-12-26): 会社の一覧に載っている変電所では、一覧にある組だけを張り、梯子で足さない(``ladder=False``)。
線が通り抜けるだけの級(名南の 154 kV など)と、変圧器で結ばれた級とを見分けられるのは一覧だけで、梯子は実在しない
変圧器を 48 台作っていた(110/66 kV が 14、154/77 kV が 11 など)。会社の予想潮流の釣り合いも「無い」のほうに合う。
一覧の側に行が欠けていると分かる組と、その級の線のただ 1 つの元になっている組は
``data/reference/transformer_pairs_unlisted.jsonl`` に理由つきで置き、:func:`load_unlisted_pairs` で読む(``inferred``)。
"""

from __future__ import annotations

import json
import os
from collections import defaultdict

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OBSERVED_PATH = os.path.join(_ROOT, "data", "stations", "observed_transformer_pairs.json")
PUBLISHED_PATH = os.path.join(_ROOT, "data", "reference", "published_transformer_pairs.json")
# 公表一覧にあって構造 DB に無い電圧階級の組(構造 DB だけが読む。潮流モデルは読まない)
MISSING_LEVELS_PATH = os.path.join(_ROOT, "data", "reference", "published_missing_levels.json")


# 変電所ごとの変圧器の台数(介入 #92。scripts/score_transformer_topology.py --export-banks)
BANKS_PATH = os.path.join(_ROOT, "data", "reference", "transformer_bank_counts.jsonl")
# 一覧に載る変電所で、一覧に行が無くても張る組(介入 #92 の追補。1 行 = 1 つの組、理由と一覧の URL つき)
UNLISTED_PAIRS_PATH = os.path.join(_ROOT, "data", "reference", "transformer_pairs_unlisted.jsonl")


def kv_class(kv) -> int:
    """構造 DB と同じ kV の切り捨て整数(6.6 kV → 6)。観測と階級の照合に使う。"""
    return int(float(kv) + 1e-9)


def link_levels(levels, observed=(), label="osm", groups=None, ladder=True) -> list:
    """変電所の階級 ``levels`` を結ぶ組 ``[(hv, lv, source)]``(source = ``label`` | ``ladder``)。

    Args:
        levels: 変電所の電圧階級(kV。順不同・重複可)。返す hv/lv はこの値そのもの。
        observed: 先に張る組 ``(hv_kv, lv_kv)``(kV。切り捨て整数で ``levels`` と照合する)。
        label: 先に張った組の source(OSM の観測 ``osm``、公表一覧 ``published``)。
        groups: ``[(組, source), ...]`` を優先の高い順に渡すと、``observed``/``label`` の代わりに使う。
        ladder: 偽なら、渡した組だけを張る(会社の一覧に載っている変電所。つながらない級は通り抜けの線のもの)。
    """
    lv_sorted = sorted({float(v) for v in levels if v and float(v) > 0}, reverse=True)
    by_class = {}
    for v in lv_sorted:
        by_class.setdefault(kv_class(v), v)
    parent = {v: v for v in lv_sorted}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    out, seen = [], set()
    for pairs, src in (groups if groups is not None else [(observed, label)]):
        for hv, lv in sorted({(kv_class(h), kv_class(l)) for h, l in pairs}, reverse=True):
            a, b = by_class.get(hv), by_class.get(lv)
            if a is None or b is None or a <= b or (a, b) in seen:
                continue
            seen.add((a, b))
            out.append((a, b, src))
            parent[find(a)] = find(b)
    for a, b in zip(lv_sorted, lv_sorted[1:]) if ladder else ():
        if find(a) != find(b):
            out.append((a, b, "ladder"))
            parent[find(a)] = find(b)
    return out


def load_observed(path: str = OBSERVED_PATH) -> list:
    """観測した組の一覧(公表の組・構造 DB に無い階級の組も同じ形で読む)。

    3 つの入力(OBSERVED_PATH・PUBLISHED_PATH・MISSING_LEVELS_PATH)はどれも git が追跡している。
    無いのは取得の不備なので止める(issue #97)。以前は黙って空を返し、変圧器 131 台の容量と
    境界の潮流が変わった網を、気づかないまま組んでいた。
    """
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"{os.path.relpath(path, _ROOT)} が無い。git が追跡しているファイルなので、"
            "取得が欠けている(sparse checkout など)。`git checkout -- <path>` で戻すこと")
    with open(path, encoding="utf-8") as f:
        return json.load(f)["sites"]


def by_structure_site(path: str = OBSERVED_PATH) -> dict:
    """構造 DB の site_id → 観測した組 ``[(hv, lv), ...]``。"""
    out = {}
    for s in load_observed(path):
        pairs = [tuple(p[:2]) for p in s["pairs"]]
        for sid in s["structure_sites"]:
            out[sid] = pairs
    return out


def by_region_name(norm, path: str = OBSERVED_PATH) -> dict:
    """(region, 正規化した変電所名) → ``[(lat, lon, pairs), ...]``(潮流モデル側の照合用)。

    ``norm`` は名前の正規化関数(潮流側の ``_site_name_of_node`` と同じものを渡す)。
    """
    out = defaultdict(list)
    for s in load_observed(path):
        pairs = [tuple(p[:2]) for p in s["pairs"]]
        for region in s["regions"]:
            out[(region, norm(s["name"]))].append((s["lat"], s["lon"], pairs))
    return dict(out)


def load_banks(path: str = BANKS_PATH) -> dict:
    """正典の点の ``uid`` → ``(会社, [(上位の級 | None, 下位の級, 台数), ...])``。級は kV の切り捨て整数。

    東京電力PG の一覧は、配電用変電所と 22 kV の変電所に上位の電圧を書いていない(上位が None)。"""
    with open(path, encoding="utf-8") as f:
        return {r["uid"]: (r["utility"], [tuple(b) for b in r["banks"]]) for r in map(json.loads, f)}


def load_unlisted_pairs(path: str = UNLISTED_PAIRS_PATH) -> dict:
    """正典の点の ``uid`` → ``[(上位の級, 下位の級), ...]``。一覧に載る変電所で、一覧に行の無い組(介入 #92 の追補)。"""
    out = defaultdict(list)
    with open(path, encoding="utf-8") as f:
        for r in map(json.loads, f):
            out[r["uid"]].append(tuple(r["pair"]))
    return dict(out)


def banks_enabled() -> bool:
    """無効化: ``AGJ_BANK_COUNTS=off``(変圧器を全部 1 台とみなし、容量を組ごとの合計の中央値にする前の扱い)。"""
    return os.environ.get("AGJ_BANK_COUNTS", "") != "off"


def resolve_banks(banks, levels) -> dict:
    """公表の台数を、その変電所にある級の組 ``{(上位, 下位): 台数}`` にする。両端の級がそろう組だけ。

    上位の書かれていない行は、下位より高い級のうちいちばん低いものから降ろしているとみる。"""
    have = sorted({kv_class(v) for v in levels if v})
    out = {}
    for hv, lv, n in banks:
        if hv is None:
            hv = next((v for v in have if v > lv), None)
        if hv in have and lv in have and hv > lv:
            out[hv, lv] = out.get((hv, lv), 0) + n
    return out
