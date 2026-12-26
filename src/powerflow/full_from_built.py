#!/usr/bin/env python3
"""Full-scale national power flow from the canonical built DB (docs/data/built).

置き場所(2026-10-21): 網づくりの核(build_island_net ほか)を scripts/run_full_powerflow_from_db.py から
ここへ移した(docs/reports/project_structure_2026-10-21.md の E1。src から scripts への逆向きの import を
無くすため)。scripts/run_full_powerflow_from_db.py は入口として残り、import すると同じこのモジュールが返る。
実行は `ajgrid pf`、`python3 scripts/run_full_powerflow_from_db.py`、`python3 -m src.powerflow.full_from_built`。

Owner directive (2026-06-18, PLAN_NEXT "DB:" DB1-3): solve the power flow at
**full scale** — every node in ``all.json`` is a bus, every edge a branch — with
NO voltage-class reduction (reduction is deferred as DB5). The built physical
connectivity is treated as ground truth ("OSM で繋がっているものは極力繋がっている
ように計算"), so we solve **per connected component within each frequency island**.

Key modelling choices (stated, not fabricated):
  * Bus     = built node (lat/lon/kv/sub/region preserved; id is unique).
  * Branch  = built edge. R/X/C and ampacity come from src/converter/line_constants.py
              (介入#89): voltage class, conductors per phase (``wires``), underground
              share (``cable_km``) and the island frequency (50 Hz east / 60 Hz west),
              with medians of the published values (config/line_constants.yaml).
              ``par`` sets the number of parallel circuits. edge kv==0 inherits the max
              kv of its endpoints. Branch length = haversine over the stored polyline.
  * Transformer = a SITE that hosts >1 distinct voltage (co-located nodes of
              different kv). We connect the voltage levels with an ideal-ish
              pandapower 2-winding transformer instead of a zero-length line or
              a coord self-loop (the coarse-key trap the owner warned about).
              Rating = sum of the lower-side lines' thermal capacity (min 100 MVA).
  * Load    = allocated ONLY to substation buses (sub==1), per region, by the
              committed regional peak demand x load_factor, voltage-class
              weighted (config/regional_demand.yaml). Junction buses carry none
              (they are tap points on a line, not delivery points). This realises
              "負荷bus は変電所に接続".
  * Gen     = OSM plants (data/{region}_plants.geojson) attached to the nearest
              substation bus (<=20 km), capacity from OSM or class default.
  * Slack   = the largest-capacity generator bus in each solved component; a
              component with no generator gets an ext_grid at its highest-kv,
              highest-degree substation (so every component is solvable; flagged).

Each frequency island is assembled as ONE pandapower net (so the cross-region
AC ties inside an island transfer power), then solved per connected component:
AC (Newton, q-lims, with a DC-prune fallback ladder) first, DC as the honest
fallback when AC will not converge. Non-convergence is recorded, never faked.
Outputs go to a NEW dir (docs/data/powerflow_full) so the live powerflow tab
(docs/data/powerflow) is untouched. allow_nan=False on every dump.

Usage (heavy -> pws-160core):
  PYTHONPATH=. .venv/bin/python scripts/run_full_powerflow_from_db.py \
      --output-dir docs/data/powerflow_full
  ... --islands east            # subset
  ... --max-ac-buses 6000       # skip AC attempt for components bigger than this
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys
import time
import warnings
from collections import Counter, defaultdict

warnings.filterwarnings("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import networkx as nx
import pandapower as pp

from src.converter import line_constants  # 介入#89
from src.converter.line_parameters import get_line_parameters_safe
from src.model.site_transformers import (BANKS_PATH, UNLISTED_PAIRS_PATH, banks_enabled, load_banks,  # 介入#92
                                         load_unlisted_pairs, resolve_banks)
from src.powerflow.connectivity import pick_class
from src.powerflow.junction_cuts import (  # 介入#57・#87
    JUNCTION_CUTS_DEFAULT, apply_junction_cuts, crossing_points, load_cut_points, no_transformer)
from src.powerflow.load_estimator import load_demand_config
from src.powerflow.batch_solve import run_powerflow
from src.powerflow.plant_terminals import (  # 介入#83・#84
    SMALL_PLANT_MW, TERMINAL_OVER, TerminalPicker, once_per_plant, plant_site, split_idle)
from src.powerflow.plant_terminals import enabled as terminals_enabled
from src.powerflow.plant_terminals import home_enabled as plant_home_enabled
from src.powerflow.site_kind import NO_LOAD_KINDS  # 介入#82
from src.powerflow.site_kind import enabled as no_load_kinds_enabled
from src.powerflow.site_kind import merge_kind
from src.powerflow.snapped_topology import _line_name_list, _own_line_name
from src.powerflow import substation_demand  # 介入#93
from src.powerflow import island_demand  # 介入#88
from src.topology.region_dedup import live_synthetic_ties

# AGJ_BUILT_PATH: 適用候補モデル(scratch)での影響測定用。正典を書かずに before/after を取る。
BUILT = os.environ.get("AGJ_BUILT_PATH",
                       os.path.join(ROOT, "docs", "data", "built", "all.json"))
OUT_DEFAULT = os.path.join(ROOT, "docs", "data", "powerflow_full")

# Synchronous AC islands (region -> island, freq). Mirrors src.powerflow.national
# ISLANDS exactly (east 50 Hz, west 60 Hz, hokkaido 50 Hz alone, okinawa 60 Hz).
ISLAND_OF = {
    "hokkaido": ("hokkaido", 50),
    "tohoku": ("east", 50), "tokyo": ("east", 50),
    "chubu": ("west", 60), "hokuriku": ("west", 60), "kansai": ("west", 60),
    "chugoku": ("west", 60), "shikoku": ("west", 60), "kyushu": ("west", 60),
    "okinawa": ("okinawa", 60),
}
ISLAND_FREQ = {"hokkaido": 50, "east": 50, "west": 60, "okinawa": 60}

from src.utils.voltage import KV_CLASSES as _KV_CLASSES  # noqa: E402  介入#64: 級の表は 1 か所
VALID_KV = list(_KV_CLASSES)
# 介入#25: 出力の分からない発電所に入れる燃料別の既定容量。値と根拠は src/capacity_sources.py の 1 か所にある。
# 切り替えは `--default-cap 燃料=MW`(この辞書を書き換える)。
from src.capacity_sources import (  # noqa: E402
    DEFAULT_CAPACITY_FALLBACK_MW as _CAP_FALLBACK, DEFAULT_CAPACITY_MW as _DEFAULT_CAP)


def _haversine_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1))
         * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2)
    return R * 2 * math.asin(math.sqrt(a))


def _path_len_km(path):
    if not path or len(path) < 2:
        return 0.0
    return sum(_haversine_km(path[i][0], path[i][1], path[i + 1][0], path[i + 1][1])
               for i in range(len(path) - 1))


def _k5(la, lo):
    return (round(la, 5), round(lo, 5))


NOT_IN_SERVICE_PATH = os.path.join(ROOT, "data", "reference",
                                   "not_in_service_lines.json")


def nis_rule_matches(rule, name, kv) -> bool:
    """介入#23 の 1 行が枝(線名・電圧)に当たるか。

    name_equals は線名の完全一致(2026-10-21)。部分一致(name_contains)だと「青梅線（廃線）」が、
    同じ鉄塔で使われている「東京西線;青梅線（廃線）」(約 1,000 MW)まで止めてしまう。
    kv を省いた行はどの電圧にも当たる。
    """
    m = rule.get("match", {})
    name = str(name or "")
    hit = ((m.get("name_contains") and m["name_contains"] in name)
           or (m.get("name_equals") and name == m["name_equals"]))
    return bool(hit) and abs(float(m.get("kv", kv)) - float(kv)) < 0.5


def _load_not_in_service():
    """介入#23: 未供用線リスト(出典URL+quote必須)。無ければ空。"""
    try:
        with open(NOT_IN_SERVICE_PATH, encoding="utf-8") as f:
            return json.load(f).get("lines", [])
    except FileNotFoundError:
        return []


def _pair_key(e):
    """枝の両端の座標(向きに依らない)と電圧。同じ 2 点を結ぶ回線を数えるため。"""
    return (*sorted((_k5(*e["a"]), _k5(*e["b"]))), float(e.get("kv") or 0.0))


def _nearest_kv(kv):
    if kv and kv > 0:
        return min(VALID_KV, key=lambda k: abs(k - kv))
    return 0.0


# ──────────────────────────────────────────────────────────────────────────
#  Build one frequency island as a pandapower net straight from built nodes/edges
# ──────────────────────────────────────────────────────────────────────────
STRUCTURES_DIR = os.path.join(ROOT, "data", "structures")
_NAMEPLATES_CACHE = None


def _norm_site_name(s):
    """OSM表記ゆれ吸収(NFKC+空白除去)。transformer_provenance.normalize_site_key と同旨。"""
    import re as _re
    import unicodedata as _ud
    return _re.sub(r"\s+", "", _ud.normalize("NFKC", str(s)))


def _site_name_of_node(name):
    """built ノード名 '信貴変電所 500kV' から電圧サフィックスを外して正規化。"""
    import re as _re
    return _norm_site_name(_re.sub(r"\s*\d+(?:\.\d+)?\s*kV$", "", str(name)))


def load_nameplates(structures_dir=STRUCTURES_DIR):
    """構造DB(出典必須DB data/transformer_sources.jsonl から existing のみ伝播済み)の
    銘板 TransformerSpec を (region, 正規化サイト名) -> [spec...] で返す (Ybus v4)。

    正典の流れ: 出典DB --apply(existingのみ)--> 構造DB --本関数--> build_island_net。
    構造DBが無い環境では空 dict (従来のヒューリスティック容量にフォールバック)。
    """
    import glob as _glob
    out = {}
    for path in sorted(_glob.glob(os.path.join(structures_dir, "*.json"))):
        if os.path.basename(path) == "summary.json":
            continue
        try:
            with open(path) as f:
                d = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        region = d.get("region")
        for s in d.get("structures", []):
            plates = [t for t in s.get("transformers", [])
                      if t.get("source") == "nameplate" and t.get("sn_mva")]
            if not plates:
                continue

            def _kv(vl_id):
                try:
                    return float(str(vl_id).rsplit("@", 1)[1])
                except (IndexError, ValueError):
                    return None

            key = (region, _norm_site_name(s["site"]["name"]))
            out.setdefault(key, []).extend(
                {"hv_kv": _kv(t.get("hv_vl_id")), "lv_kv": _kv(t.get("lv_vl_id")),
                 "sn_mva": float(t["sn_mva"]),
                 **_plate_units(t)}
                for t in plates)
    return out


def _plate_units(spec):
    """銘板の行の台数。公表一覧から入れた台数(介入 #92)は、それを切ったときは使わない。"""
    if spec.get("units_source") == "published" and not banks_enabled():
        return {"n_parallel": 1, "units_known": False}
    return {"n_parallel": max(int(spec.get("n_parallel") or 1), 1), "units_known": bool(spec.get("units_known"))}


def _get_nameplates():
    global _NAMEPLATES_CACHE
    if _NAMEPLATES_CACHE is None:
        _NAMEPLATES_CACHE = load_nameplates()
        if not _NAMEPLATES_CACHE:       # 構造 DB は git の外。無いまま組むと容量が黙って変わるので、1 行出す
            print("  [注意] 構造 DB(data/structures/<地域>.json)に銘板が無いので、銘板のある変圧器の容量も"
                  "電圧の組の中央値にする(作り方: python scripts/build_structures_batch.py --all)")
    return _NAMEPLATES_CACHE


# 介入#31: 通電のまま残す合成タイ(実線形が未完で連結を代表している断面のみ)。
# 東北東京=相馬双葉幹線の南いわき地点に340m切れ端未縫合(tie_duplication_audit)だったが、
# 2026-11-09 に #58〜#60 が縫ったので既定では空(#58〜#60 のどれかを切ると戻る。region_dedup.live_synthetic_ties)。
KEEP_LIVE_TIES = live_synthetic_ties()

# 介入#32(2026-08-19): 南福光BTBのAC素通し切断。中部北陸間は南福光連系所の
# BTB(back-to-back DC・非同期)による連系で、交流の直通は実在しない。モデルは
# 中部側(越美幹線)と北陸側(加賀福光線・能越幹線)が同一バスに合流し、実績断面
# 575MW・UC断面1,210MWがAC素通しになっていた(運用容量の中央値300MWの2〜4倍)。
# バスを中部側/北陸側に分割し、指定線名の枝を中部側バスへ付け替える。
# 根拠=OCCTO連系設備定義(interconnections.yaml ic_005・正本jsonl)。
# 帳簿=build統計 n_btb_split。無効化=--no-btb-split。
BTB_SPLITS = [
    {"bus_name": "南福光連系所",
     "move_lines_containing": ["越美幹線"],
     "new_zone": "chubu",
     "source": "OCCTO 中部北陸間連系設備=南福光BTB(非同期・中央値300MW)"},
]


# ── 介入#45(2026-09-02): 線路容量の運用容量較正 ──────────────────────
# 理論容量 √3·V·max_i_ka は各社公表の運用容量の 1.5〜2.5 倍(階級×エリアで係数 0.27〜0.95、
# config/line_capacity_calibration.yaml・比だけ)。**既定 OFF**: 全国化の一致度判定
# (3 エリア以上が同階級で中央値 ±0.1)をどの階級も満たさず(500kV は 0.37〜0.95・
# 110kV は 0.27)、公表容量が無いエリアが 6/10 あるため、既定化は係数の出典が揃ってから。
# 明示 ON = `--cap-calib` または環境変数 AGJ_CAP_CALIB=1(uc_to_pf_built 等の他経路用)。
CAP_CALIB_DEFAULT = False
# 介入#23 未供用線(data/reference/not_in_service_lines.json)を潮流で止める既定。2026-10-21 に ON
# (台帳に廃止・運転開始前の線を一次資料つきで足し、4 島とも AC が解けることを確かめた。
# docs/reports/unbuilt_retired_lines_2026-10-21.md)。--no-deenergize-unbuilt で旧挙動
DEENERGIZE_UNBUILT_DEFAULT = True

# ── 介入#48(2026-10-07): 変電所内の変圧器を OSM で観測した電圧の組で結ぶ ──────────
# 従来は変電所(同一座標のバス群)の電圧階級を高い順に隣どうしで結ぶ「梯子」。OSM が巻線電圧つきの
# 実機を描く変電所では、観測した組をすべて張り、残りの階級だけ梯子でつなぐ(src/model/site_transformers.py)。
# 入力=data/stations/observed_transformer_pairs.json(node-breaker 観測層から。追跡)。
# 2026-10-08 既定 ON(オーナー「良い判断すればいい」を受けた判断)。根拠は 3 つ
# (docs/reports/station_node_breaker_adoption_2026-10-07.md §11): ①直結の組 21 変電所のうち 20 が各社の
# 空容量・予想潮流一覧に実在し否定は 0 ②結び直した変電所 15 km 以内の観測線 88 本で実績に近づいた 31・離れた 15
# (符号検定 p=0.026)③収束不変・過負荷の線 東 336→334・西 278→270。無効化 = `--no-observed-trafos` または
# 環境変数 AGJ_OBSERVED_TRAFOS=0(他経路用)。
OBSERVED_TRAFOS_DEFAULT = True
OBSERVED_MATCH_KM = 1.0     # 観測の敷地(構造 DB の代表点)とバスの距離の上限

# ── 介入#49(2026-10-08 オーナー「直す」): 各社の空容量・予想潮流一覧(一次資料)の変圧器の組がある変電所は、
# 観測(#48)より先にその組を張る。入力=data/reference/published_transformer_pairs.json(今のモデルと公表が
# 食い違う 97 変電所の電圧の組だけ。台数・容量は含まない)。根拠=全国の変圧器台帳との一致
# (reports/transformer_topology_2026-10-08.md)。無効化=--no-published-trafos / AGJ_PUBLISHED_TRAFOS=0。
PUBLISHED_TRAFOS_DEFAULT = True

# ── 介入#50(2026-10-08 オーナー「進めて」): 公表の組・観測の組で張った変電所内の変圧器(#48/#49)の容量を、
# 電圧の組ごとの公表容量の中央値で決める。従来は下位側の線路容量からの推定で、直結の組(500/154・275/77 等)は
# 実際より 1 桁小さく、新しい過負荷を作っていた。入力=config/transformer_capacity_by_pair.json(10 社の
# 空容量・予想潮流一覧から集計した、組ごとの中央値と件数だけ。変電所ごとの値は含まない)。銘板(出典付き)が
# あればそちらを優先。無効化=--no-pair-capacity / AGJ_PAIR_CAPACITY=0。
# 2026-12-24 追補: 「梯子」(その敷地にある電圧の級を隣どうしで結ぶ)で張った変圧器にも使う。それまでは下位側の線路容量
# からの推定(66・77 kV ならどこも 100 MVA)のままだった。公表の一覧と照らした割合(実際の 2 倍以内が 17.6% → 80.9%、1,327 組)は
# もともと直結に限らない全部の組で取ったもの。実在しない変圧器を除いた網(#57・#75・#78・#87)では、残った本物の変電所の
# 100 MVA が足りず、東 121 台・西 189 台・沖縄は 9 台すべてが過負荷になった。中央値の無い組(沖縄の 132/66 など)は、
# 下位の電圧が同じで上位の電圧がいちばん近い組の値で代える。台数の記録が無い銘板は 1 台ぶんの値とみる(trafo_rating)。
# 前の範囲に戻す=AGJ_PAIR_CAPACITY=direct。
#
# ── 介入#92(2026-12-24): 変圧器の台数。公表の一覧に台数のある変電所は、組ごとの「1 台の容量の中央値」× 公表の台数にする
# (入力=data/reference/transformer_bank_counts.jsonl。正典の点の uid で引く)。前は台数が分からず、どの変電所も「合計の中央値」
# の 1 台だった。公表の値と照らすと、2 倍以内に入る割合は 500/275 で 86 → 100%、154/66 で 76 → 95%、77/33 で 52 → 91%。
# 1 台止まったときに残る容量(N-1)と、CIM に書く変圧器の台数もこれで決まる。組(どの級とどの級か)も同じ表から取る
# (#49 の表は、前のモデルと食い違う 97 か所だけ)。無効化=AGJ_BANK_COUNTS=off。
PAIR_CAPACITY_DEFAULT = True
PAIR_CAPACITY_PATH = os.path.join(ROOT, "config", "transformer_capacity_by_pair.json")


def pair_capacity_of(table, hv_kv, lv_kv):
    """電圧の組の容量(MVA)と印。table={(上位, 下位): 中央値}。印は、その組の中央値が "@pairmed"、
    下位の電圧が同じで上位がいちばん近い組で代えた値が "@pairnear"。どちらも無ければ (None, "")。"""
    h, l = int(hv_kv + 1e-9), int(lv_kv + 1e-9)
    if (h, l) in table:
        return float(table[(h, l)]), "@pairmed"
    near = [(abs(math.log(h / hh)), -hh) for hh, ll in table if ll == l]
    if not near:
        return None, ""
    return float(table[(-min(near)[1], l)]), "@pairnear"


def trafo_rating(hv_kv, lv_kv, plates, table, default_mva, whole=True, units=0, unit_table=None):
    """変電所の 1 つの組の変圧器の (1 台の容量 MVA, 台数, 印)。

    順に 銘板 → 公表の台数 ``units`` × 組ごとの 1 台の中央値("@units"、介入#92)→ 組ごとの合計の中央値 1 台 → default_mva。
    台数の記録が無い銘板(units_known が偽で 1 台)は、1 台ぶんの値。出典の「主要変電所の整備計画」の台数は取り替える
    台数で、変電所の全台数ではない。公表の台数があればそれを掛け、無ければ、変電所全体の容量としては小さすぎるので、
    中央値と比べて大きいほうを採る。whole=False は 2026-12-24 より前の扱い(銘板をそのまま変電所全体の容量とし、中央値は使わない)。"""
    med, mark = pair_capacity_of(table, hv_kv, lv_kv) if table and whole else (None, "")
    unit = pair_capacity_of(unit_table, hv_kv, lv_kv)[0] if unit_table and units and whole else None
    for p in plates:
        if p["hv_kv"] is None or abs(p["hv_kv"] - hv_kv) > 0.5:
            continue
        if p["lv_kv"] is None or abs(p["lv_kv"] - lv_kv) > 0.5:
            continue
        if p.get("units_known") or p["n_parallel"] > 1:
            return p["sn_mva"], p["n_parallel"], "@nameplate"
        if unit:
            return p["sn_mva"], int(units), "@nameplate"
        if not med or p["sn_mva"] >= med:
            return p["sn_mva"], p["n_parallel"], "@nameplate"
        break
    if unit:
        return unit, int(units), "@units"
    return (med, 1, mark) if med else (default_mva, 1, "")


def build_island_net(island, nodes, edges, freq, geom_out, nameplates="auto",
                     territory=True, dedup_nodes=True, site_trafos=False,
                     deenergize_unbuilt=DEENERGIZE_UNBUILT_DEFAULT, synthetic_ties_live=False,
                     btb_split=True, freq_fix=None, implicit_stepdown=None,
                     cap_calib=None, observed_trafos=None, published_trafos=None, pair_capacity=None,
                     junction_cuts=None):
    """Return (net, bus_of_nodeidx, stats). One bus per node, one line per edge,
    transformers between co-located voltage levels. No reduction.

    nameplates: "auto"(既定)=構造DBの銘板(existing出典のみ)を該当サイトの trafo
    sn_mva/parallel に適用(v4)。None=従来ヒューリスティック容量のみ(回帰比較用)。
    territory: True(既定)=ノードregionを領土(座標→県→エリア)で再属性してから
    バス化する(A案 2026-07-07採用)。bbox重なり由来のzone誤属性(幻tie・実tie不可視化・
    需要/UC注入の誤帰属)を修正する。物理接続は不変。False=旧挙動(回帰比較用)。
    dedup_nodes: True(既定・2026-07-10 介入#21既定化)=同一座標(6桁≈0.1m)+同一電圧の
    重複ノードを1バスに畳む(bbox重なりで同一OSMオブジェクトが別regionに二重抽出
    された分=B案 2026-07-09)。座標はOSM幾何由来ゆえ完全一致は同一物理点=除去で
    あって接続の追加ではない(docs/reports/west_fragmentation_rootcause_2026-07-09.md)。
    False=従来挙動(回帰比較用・CLIは --no-dedup-nodes)。既定化判断=
    docs/reports/default_on_decision_2026-07-10.md
    site_trafos: True=介入#22 サイト内変圧器リンク。同名変電所(電圧サフィックス・
    _N複製サフィックス除去後の正規化名一致+空間クラスタ0.6km以内)の異電圧階級バスを
    2巻線変圧器で連結する。従来は同一座標(_k5≈1m)のみで、同一サイトでも数十m離れた
    電圧階級ヤードが未連結だった(west T-gap 57%・東京城南チェーン低電圧の主因)。
    既定OFF(正典比較性)。
    observed_trafos: 介入#48。True=OSM で観測した変圧器の電圧の組で変電所内を結ぶ(残りは梯子)。
    None=環境変数 AGJ_OBSERVED_TRAFOS(1/0) → 無ければ OBSERVED_TRAFOS_DEFAULT。
    deenergize_unbuilt: True=介入#23 未供用線の正直化。建設済みだが供用前の送電線
    (data/reference/not_in_service_lines.json・出典必須)を in_service=False で建てる。
    初例=大間幹線(大間原発 運転開始未定・J-POWER一次)。無負荷EHV線のフェランチ
    過電圧アーティファクトを除く。既定OFF。"""
    if nameplates == "auto":
        nameplates = _get_nameplates()
    # 介入#45: None=環境変数 AGJ_CAP_CALIB(1/0) → 無ければモジュール既定
    if cap_calib is None:
        _env = os.environ.get("AGJ_CAP_CALIB", "")
        cap_calib = (_env == "1") if _env in ("0", "1") else CAP_CALIB_DEFAULT
    cap_ledger = {} if cap_calib else None
    if observed_trafos is None:
        _env = os.environ.get("AGJ_OBSERVED_TRAFOS", "")
        observed_trafos = (_env == "1") if _env in ("0", "1") else OBSERVED_TRAFOS_DEFAULT
    if published_trafos is None:
        _env = os.environ.get("AGJ_PUBLISHED_TRAFOS", "")
        published_trafos = (_env == "1") if _env in ("0", "1") else PUBLISHED_TRAFOS_DEFAULT
    pair_scope_all = os.environ.get("AGJ_PAIR_CAPACITY", "") != "direct"
    if pair_capacity is None:
        _env = os.environ.get("AGJ_PAIR_CAPACITY", "")
        pair_capacity = (_env == "1") if _env in ("0", "1") else PAIR_CAPACITY_DEFAULT
    _pair_cap, _unit_cap = {}, {}
    if pair_capacity and os.path.exists(PAIR_CAPACITY_PATH):
        with open(PAIR_CAPACITY_PATH, encoding="utf-8") as _f:
            _pairs = {tuple(int(x) for x in k.split("/")): v for k, v in json.load(_f)["pairs"].items()}
        _pair_cap = {k: v["median_mva"] for k, v in _pairs.items()}
        _unit_cap = {k: v["unit_median_mva"] for k, v in _pairs.items() if v.get("unit_median_mva")}
    _banks = load_banks() if _pair_cap and pair_scope_all and banks_enabled() else {}      # 介入#92
    _unlisted = load_unlisted_pairs() if _banks else {}

    def _units_at(idxs, levels):
        """同じ変電所のバス群 → 公表の台数 {(上位, 下位): 台数}(級は kV の切り捨て整数)。"""
        return resolve_banks([b for u in sorted({nodes[j].get("uid") for j in idxs} & _banks.keys())
                              for b in _banks[u][1]], levels)

    n_pair_cap = n_units = 0
    # 帳簿は介入を切っていても作る(結び直す候補の変電所と、その変圧器の潮流を前後で比べるため)
    obs_ledger = []
    import re as _re48

    from src.model.site_transformers import PUBLISHED_PATH as _PUB_PATH
    from src.model.site_transformers import by_region_name as _obs_by_name
    from src.model.site_transformers import link_levels as _link_levels

    def _obs_norm(name):
        return _re48.sub(r"_\d+$", "", _site_name_of_node(name or ""))

    _obs_index = _obs_by_name(_obs_norm) or None
    _pub_index = _obs_by_name(_obs_norm, _PUB_PATH) or None

    def _observed_for(idxs, index=None):
        """同じ変電所のバス群 → 観測(または公表)の組(名前と地域が一致し、OBSERVED_MATCH_KM 以内)。"""
        index = _obs_index if index is None else index
        for j in idxs:
            key = (nodes[j].get("region"), _obs_norm(nodes[j].get("name")))
            for la, lo, pairs in index.get(key, ()):
                if _haversine_km(nodes[j]["lat"], nodes[j]["lon"], la, lo) <= OBSERVED_MATCH_KM:
                    return pairs, nodes[j].get("name")
        return (), None

    if cap_calib:
        from src.powerflow.line_capacity import capacity_factor as _cap_factor
    rstats = None
    if territory:
        from src.powerflow.region_attribution import reattribute_node_regions
        # freq_fix=介入#38: 県の周波数で決める跨ぎ是正。None(既定)なら使わない(2026-12-23 退役。所属は #66・#67)
        rstats = reattribute_node_regions(nodes, freq_fix=freq_fix)  # in-place・冪等
        if rstats.get("freq_fixed"):
            print(f"  介入#38 跨ぎ是正(一意周波数県): {rstats['freq_fixed']}")
    net = pp.create_empty_network(name=f"full_{island}", f_hz=freq)

    # candidate buses = nodes whose region maps to this island
    isl_nodes = [(i, n) for i, n in enumerate(nodes)
                 if ISLAND_OF.get(n.get("region"), (None, None))[0] == island]
    # coord -> node indices in this island (for edge endpoint resolution + trafos)
    coord_nodes = defaultdict(list)
    node_kv = {}
    for i, n in isl_nodes:
        coord_nodes[_k5(n["lat"], n["lon"])].append(i)
        node_kv[i] = round(float(n.get("kv") or 0.0), 1)
    sub_coords = {c for c, idxs in coord_nodes.items() if any(nodes[j].get("sub") for j in idxs)}
    # 電圧の違う母線があっても、変圧器は無いと分かっている敷地(介入#87)
    bare_yards = {c for c in sub_coords if all(no_transformer(nodes[j]) for j in coord_nodes[c] if nodes[j].get("sub"))}

    def pick(cands, ekv):
        """枝が着く点。正典の枝は座標と電圧で点を指すので、同じ座標の点から電圧で選ぶ。"""
        want = pick_class(ekv, {node_kv[j] for j in cands})
        return next(j for j in cands if node_kv[j] == want)

    # 変電所の電圧の分からない母線は、同じ変電所の一番高い電圧の母線と同じバスにする。正典を作るときの約束
    # (一番高い電圧の母線につなぐ)と同じで、変圧器は作らない
    top_of = {}
    for c in sub_coords:
        top = max(coord_nodes[c], key=node_kv.get)
        if node_kv[top] > 0:
            top_of.update({j: top for j in coord_nodes[c] if node_kv[j] <= 0})
    unknown_kv = _unknown_node_kv(coord_nodes, {**node_kv, **{i: node_kv[t] for i, t in top_of.items()}},
                                  edges, pick)
    bus_of = {}
    bus_kind = {}           # 変電所のバス -> 種類(需要の無い敷地 #82・需要家 #93)。同じバスの点の全部がそうのときだけ
    dedup_key = {}          # (lat6,lon6,kv1) -> bus (B案: 重複ノードを畳む)
    n_dedup_merged = 0
    for i, n in isl_nodes:
        if i in top_of:
            continue
        # 電圧の分からない点は着いている相手の電圧。相手も分からなければ一番低い送電の階級(解けるように)
        vn = node_kv[i] if node_kv[i] > 0 else unknown_kv.get(i, 66.0)
        if dedup_nodes:
            # 電圧の分からない点は、同じ座標の本物の 66 kV の点とは別のバスにする(介入#86)
            key = (round(float(n["lat"]), 6), round(float(n["lon"]), 6), node_kv[i])
            if key in dedup_key:
                bus_of[i] = dedup_key[key]   # 同一物理点の二重抽出 -> 既存バスへ
                if n.get("sub"):
                    bus_kind[bus_of[i]] = merge_kind(bus_kind.get(bus_of[i], ""), n.get("kind") or "")
                n_dedup_merged += 1
                continue
        b = pp.create_bus(net, vn_kv=vn, name=str(n.get("name") or n["id"]),
                          type="b" if n.get("sub") == 1 else "n",
                          geodata=(n["lon"], n["lat"]))
        net.bus.at[b, "zone"] = n.get("region")
        if n.get("sub") and n.get("kind"):
            bus_kind[b] = n["kind"]
        bus_of[i] = b
        if dedup_nodes:
            dedup_key[key] = b
    bus_of.update({i: bus_of[top] for i, top in top_of.items()})
    net.bus["kind"] = [bus_kind.get(b, "") for b in net.bus.index]
    # 介入#93: 変電所の母線ごとの、配電用変圧器の容量(MVA)と特別高圧の需要家の契約電力の目安(MW)。需要を配る重み
    if _banks and substation_demand.enabled():
        feeder, customer = defaultdict(float), defaultdict(float)
        for c in sub_coords:
            at = {}                                     # 級 -> 母線
            for j in coord_nodes[c]:
                if nodes[j].get("sub"):
                    at.setdefault(float(net.bus.at[bus_of[j], "vn_kv"]), bus_of[j])
            uids = sorted({nodes[j].get("uid") for j in coord_nodes[c]} & _banks.keys())
            kinds = {bus_kind.get(b, "") for b in at.values()}
            for bank in [_banks[u] for u in uids] or [None]:
                for kv, (f, k) in substation_demand.site_capacity(bank, at, "" if "" in kinds else min(kinds)).items():
                    feeder[at[kv]] += f
                    customer[at[kv]] += k
        net.bus["feeder_mva"] = [round(feeder.get(b, 0.0), 3) for b in net.bus.index]
        net.bus["customer_mw"] = [round(customer.get(b, 0.0), 3) for b in net.bus.index]
    # 正典の点の id(issue #188)。1 つのバスにまとまった点が 2 つ以上あるときは、代表のほかを帳簿に残す
    merged = defaultdict(list)
    for i, n in isl_nodes:
        merged[bus_of[i]].append(n["id"])
    net.bus["canon_id"] = [merged[b][0] for b in net.bus.index]
    bus_canon_ids = {int(b): ids for b, ids in merged.items() if len(ids) > 1}

    # ---- lines from edges (skip a leg if its two endpoints differ in kv at the
    #      SAME coordinate — that is a transformer, handled below) ----
    n_line = 0
    n_edge_skipped = 0
    n_edge_dup = 0
    n_deenergized = 0
    n_tie_nis = 0
    nis_rules = _load_not_in_service() if deenergize_unbuilt else []
    seen_edges = {}         # (min bus, max bus, kv, path署名) -> [(line idx, 線名の集合)](B案 エッジ側)
    line_ends = {}          # 線 -> (from 側の座標, to 側の座標, 枝の kV, 名前)。介入#57 が使う
    line_canon = {}         # 線 -> 正典の枝の id(issue #188)
    line_media = {}         # 線 -> (1 相の導体数〔0 = 不明〕, その根拠, 地中の延長 km)。介入#89・#90
    line_theo = {}          # 線 -> 理論定格 kA(接続規則の判定に使う。下の #45・#89 の注)
    pair_circuits = Counter()   # (両端, kV) -> 同じ 2 点を結ぶ回線の数。1 回線だけの線は許容電流が低い(介入#89)
    for e in edges:
        pair_circuits[_pair_key(e)] += max(int(e.get("par") or 1), 1) * (not (e.get("tie") or e.get("dc_tie")))
    for e in sorted(edges, key=lambda e: not e.get("kv")):      # 電圧の分からない枝は、級の分かる線の写しかを見るので後
        ka, kb = _k5(*e["a"]), _k5(*e["b"])
        ca, cb = coord_nodes.get(ka), coord_nodes.get(kb)
        if not ca or not cb:
            continue  # edge not in this island
        ekv = float(e.get("kv") or 0.0)
        ja, jb = pick(ca, ekv), pick(cb, ekv)
        fa, ta = bus_of[ja], bus_of[jb]
        if fa == ta:
            n_edge_skipped += 1
            continue
        kv = ekv or max(float(net.bus.at[fa, "vn_kv"]), float(net.bus.at[ta, "vn_kv"]))
        if dedup_nodes:
            # エッジ側の二重抽出除去(B案): 同一バス対+同一電圧階級+同一経路の線は
            # 同一OSM wayがbbox重なりで二重抽出されたもの(実測99.6%が経路完全一致)。
            # 本物の並列回線は built では par>1 の単一エッジなのでここに掛からない。
            # 経路が異なる別ルートは別署名になり残す(下北線・鉄道等の稀少例)。
            ppath = e.get("path") or [e["a"], e["b"]]
            psig = tuple((round(p[0], 5), round(p[1], 5)) for p in ppath)
            esig = (min(fa, ta), max(fa, ta), _nearest_kv(kv) or round(kv, 0),
                    min(psig, tuple(reversed(psig))))
            # 同じ鉄塔に載る別の線(介入#94)は両端も道筋も同じになるので、線名で見分ける。電圧の分からない枝
            # (並びの最後に来る)は、どの線の写しとも言えるので名前を数えない
            names = {_own_line_name(n) for n in _line_name_list(e.get("name"))} if ekv else set()
            kept = next((k for k, own in seen_edges.get(esig, ()) if not own or not names or own & names), None)
            if kept is not None:
                # 二重抽出: 既存線を残し、回線数(par)は大きい方を採用(過少計上防止)
                net.line.at[kept, "parallel"] = max(
                    int(net.line.at[kept, "parallel"]),
                    max(int(e.get("par") or 1), 1))
                n_edge_dup += 1
                continue
        # A reviewed identity alias may change a bus coordinate while retaining
        # the original endpoint-based length estimate (no observed line path).
        # This reference is an estimate, not a newly observed wire geometry.
        length_reference = e.get("identity_length_reference") or [e["a"], e["b"]]
        length = _path_len_km(e.get("path") or length_reference)
        if length <= 0:
            length = max(_haversine_km(*length_reference[0], *length_reference[1]), 0.05)
        # 介入#89: 級・導体数・地中の割合・周波数・会社から。AGJ_LINE_CONSTANTS=legacy と AGJ_CALIBRATED_LINES=1(#46)は前の表
        params = line_constants.edge_params(e, kv, freq, length, nodes[ja].get("region"), pair_circuits[_pair_key(e)])
        if params is None:
            n_edge_skipped += 1
            continue
        x = params["x_ohm_per_km"] or 0.001
        # 介入#31(2026-08-17 オーナー承認): 合成連系タイ(tie)とDC連系枝(dc_tie/dc)は
        # in_service=False で建てる。実連系線の実線形が既にあり二重計上(タイは直線・
        # kv=0が500継承で低Z並列路)、DCは交流ループを形成してはならない。
        # 例外=KEEP_LIVE_TIES(既定は空): 東北東京間連系線は相馬双葉幹線の南いわき地点の340mの
        # 切れ端の代わりに通電のまま残していた。#58〜#60 が縫ったので 2026-11-09 に外した(台帳に記録)。
        synthetic = bool(e.get("tie") or e.get("dc_tie") or e.get("dc"))
        keep_live = str(e.get("name") or "") in KEEP_LIVE_TIES
        # 介入#45: 運用容量較正(係数は (エリア, 階級) → 全国 → 全体 の順に引き帳簿へ)
        ika = params["max_i_ka"]
        if cap_calib:       # 係数は前の表の定格に対する比なので、前の表の定格に掛ける
            ika = line_constants.legacy_params(kv, freq)["max_i_ka"] * _cap_factor(kv, nodes[ja].get("region"), cap_ledger)
        li = pp.create_line_from_parameters(
            net, from_bus=fa, to_bus=ta, length_km=length,
            r_ohm_per_km=params["r_ohm_per_km"], x_ohm_per_km=x,
            c_nf_per_km=params["c_nf_per_km"], max_i_ka=ika,
            name=str(e.get("name") or f"line_{n_line}"),
            parallel=max(int(e.get("par") or 1), 1),
            in_service=(not synthetic) or keep_live or synthetic_ties_live)
        # 理論定格(級ごとに 1 組の前の表)を残す。接続規則(#24 cap/capkv: bus_incident_mva・class_branch_mva、#83 の
        # TERMINAL_OVER)は**理論定格**で判定する — 較正(#45)や、公表の設備容量の中央値(#89)で量ると繋ぎ先が変わる。
        # 較正: west AC→dc_fallback(2026-09-02 実測)。#89: 発電所の出口の地中線は級の中央値より太く(東京湾岸の 275 kV は
        # 1.3〜2 倍)、東扇島・堺港(各 2,000 MW)が自分の 275 kV の線では運べないとみなされ、隣の 154 kV へ移った(2026-12-24)。
        # しきい値(2 倍)も前の表で決めたもの。較正と #89 は「制約側の数字(loading%)」とインピーダンスだけに効かせる
        line_theo[int(li)] = float((line_constants.legacy_params(kv, freq) or params)["max_i_ka"])
        if synthetic and not (keep_live or synthetic_ties_live):
            n_tie_nis += 1
        if dedup_nodes:
            seen_edges.setdefault(esig, []).append((li, names))
        line_ends[int(li)] = (ka, kb, ekv, str(e.get("name") or ""))
        line_canon[int(li)] = str(e.get("id") or "")
        line_media[int(li)] = (int(e.get("wires") or 0), str(e.get("wires_src") or ""), float(e.get("cable_km") or 0.0))
        if nis_rules:
            enm = str(e.get("name") or "")
            for rule in nis_rules:
                if nis_rule_matches(rule, enm, kv):
                    net.line.at[li, "in_service"] = False
                    n_deenergized += 1
                    break
        n_line += 1
        # geometry for export (key by endpoint bus coords, both directions)
        a5 = (_k5(nodes[ja]["lat"], nodes[ja]["lon"]))
        b5 = (_k5(nodes[jb]["lat"], nodes[jb]["lon"]))
        path = e.get("path") or [e["a"], e["b"]]
        coords = [[p[1], p[0]] for p in path]
        geom_out[(a5, b5)] = coords
        geom_out[(b5, a5)] = list(reversed(coords))
        if e.get("id"):
            geom_out[e["id"]] = (a5, coords)      # 同じ 2 点を結ぶ別の道の線は、両端では引き分けられない
    if any(ika != net.line.max_i_ka.at[li] for li, ika in line_theo.items()):
        net.line["max_i_ka_theo"] = net.line.index.map(line_theo)

    # ---- 介入#57(2026-11-07。2026-12-23 に変電所でない点の全部へ): 線が交差するか同じ鉄塔に載るだけの所では、
    #      線の端を自分の電圧のバスへ付け替え、下の「同じ座標の変圧器」を張らない(線とバスの電圧がそろうので
    #      #43a も足さない)。ロジック= src/powerflow/junction_cuts.py ----
    if junction_cuts is None:
        junction_cuts = JUNCTION_CUTS_DEFAULT
    jc_ledger, jc_applied = [], set()
    if junction_cuts:
        # 台帳の点ごとの指定(電圧の分からない線をどの級に着けるか)は、台帳だけを当てるときに使う。いまの正典では
        # その級を線のデータ(公表の表・鉄塔での線の向き)と介入#86 で決めてある
        _cps = load_cut_points() if junction_cuts == "ledger" else crossing_points(
            {c: {node_kv[j] for j in idxs} for c, idxs in coord_nodes.items()}, sub_coords - bare_yards, line_ends)
        _cb = {c: [bus_of[j] for j in idxs if node_kv[j] > 0 or not any(node_kv[k] > 0 for k in idxs)]
               for c, idxs in coord_nodes.items() if c in _cps}
        jc_ledger, jc_applied = apply_junction_cuts(net, _cps, _cb, line_ends)
        if jc_ledger:
            n_mv = sum(len(r["moved"]) for r in jc_ledger)
            n_bare = sum((r["lat"], r["lon"]) in bare_yards for r in jc_ledger)
            print(f"  介入#57 junction-cuts: 変電所でない点 {len(jc_ledger) - n_bare} か所"
                  f"{'(台帳の点だけ)' if junction_cuts == 'ledger' else ''}で変圧器を張らない(線の端の付け替え {n_mv})"
                  + (f" / 介入#87 変圧器の無い敷地 {n_bare} か所" if n_bare else ""))

    # ---- transformers between co-located voltage levels (a real substation
    #      that steps voltage). For each site, chain adjacent distinct-kv buses
    #      (high->low) with a 2-winding transformer sized to the lower side. ----
    n_trafo = 0
    n_trafo_nameplate = 0
    for coord, idxs in coord_nodes.items():
        if len(idxs) < 2:
            continue
        if coord in jc_applied or coord in bare_yards:
            continue        # 介入#57: 変電所でない点、#87: 変圧器が無いと分かっている敷地
        # distinct voltage levels at this site -> representative bus each。変電所の点と、上を通り過ぎるだけの線の
        # 分岐点が同じ座標に重なることがある(安八の 154 kV)。変電所の級は、変電所の点だけで数える
        by_kv = {}
        for j in [j for j in idxs if nodes[j].get("sub")] or idxs:
            vn = float(net.bus.at[bus_of[j], "vn_kv"])
            by_kv.setdefault(round(vn, 1), bus_of[j])
        kvs = sorted(by_kv.keys(), reverse=True)
        # site nameplates (structure DB, existing provenance only): built nodes and
        # the structure DB share the same OSM name source, so a normalized
        # (region, site-name) lookup addresses the same physical substation (v4)
        plates = []
        if nameplates:
            seen_site = set()
            for j in idxs:
                nm = nodes[j].get("name")
                if not nm:
                    continue
                key = (nodes[j].get("region"), _site_name_of_node(nm))
                if key not in seen_site:
                    seen_site.add(key)
                    plates.extend(nameplates.get(key, ()))
        # 会社の一覧に載る変電所は、一覧の組(と、一覧に行が欠けていると分かる組)だけ。梯子で足さない(介入#92 の追補)
        uids = {nodes[j].get("uid") for j in idxs}
        listed = published_trafos and not _banks.keys().isdisjoint(uids)
        unlisted = [p for u in uids & _unlisted.keys() for p in _unlisted[u]] if listed else []
        links = [(h, l, "ladder") for h, l in zip(kvs, kvs[1:])]
        site_rec = None
        units = _units_at(idxs, kvs)
        pub, pub_name = _observed_for(idxs, _pub_index) if _pub_index else ((), None)
        if units:       # #49 の表に古い級(下川の 100 kV)が残っていても、台数の一覧(#92)の組で張る
            pub, pub_name = [*pub, *units], pub_name or nodes[idxs[0]].get("name")
        obs, obs_name = _observed_for(idxs) if _obs_index else ((), None)
        # 優先: 公表(#49) > 観測(#48) > 梯子。切っている介入は「候補」として帳簿にだけ残す
        if pub and published_trafos:
            chosen = ("published", pub, pub_name, True)
        elif obs:
            chosen = ("osm", obs, obs_name, bool(observed_trafos))
        elif pub:
            chosen = ("published", pub, pub_name, False)
        elif listed:
            chosen = ("published", (), nodes[idxs[0]].get("name"), True)
        else:
            chosen = None
        if chosen:
            by, pairs_, nm_, on = chosen
            new = _link_levels(kvs, groups=[(pairs_, by), (unlisted, "inferred")], ladder=not listed)
            if {(h, l) for h, l, _ in new} != {(h, l) for h, l, _ in links}:
                site_rec = {"site": nm_, "kv": kvs, "by": by, "applied": on,
                            "ladder": [[h, l] for h, l, _ in links],
                            "linked": [[h, l, src] for h, l, src in new], "trafo_idx": []}
                obs_ledger.append(site_rec)
            if on:
                links = new
        for hv_kv, lv_kv, link_src in links:
            hb, lb = by_kv[hv_kv], by_kv[lv_kv]
            if hv_kv <= lv_kv:
                continue
            # rating: nameplate (provenance-backed, exact voltage-pair match) wins;
            # else cover the lower side's typical line capacity, >=100 MVA
            sn = max(100.0, math.sqrt(3) * lv_kv
                     * (get_line_parameters_safe(_nearest_kv(lv_kv) or lv_kv, freq) or
                        {"max_i_ka": 1.0})["max_i_ka"])
            # 介入#50: 銘板が無ければ、組ごとの公表容量の中央値(2026-12-24 から梯子で張った変圧器にも)
            sn, par, tag = trafo_rating(hv_kv, lv_kv, plates, _pair_cap, sn, whole=pair_scope_all,
                                        units=units.get((int(hv_kv + 1e-9), int(lv_kv + 1e-9)), 0), unit_table=_unit_cap)
            if not tag and link_src in ("osm", "published"):      # AGJ_PAIR_CAPACITY=direct(前の範囲)
                med, mark = pair_capacity_of(_pair_cap, hv_kv, lv_kv)
                if mark == "@pairmed":
                    sn, tag = med, mark
            n_pair_cap += tag.startswith("@pair")
            n_units += tag == "@units"
            try:
                ti = pp.create_transformer_from_parameters(
                    net, hv_bus=hb, lv_bus=lb, sn_mva=sn,
                    vn_hv_kv=hv_kv, vn_lv_kv=lv_kv,
                    vkr_percent=0.5, vk_percent=12.0,   # typical large power trafo
                    pfe_kw=0.0, i0_percent=0.0, parallel=par,
                    name=f"trafo_{hv_kv:.0f}/{lv_kv:.0f}kV{tag}"
                         + {"osm": "@osm", "published": "@pub"}.get(link_src, ""))
                if site_rec is not None:
                    site_rec["trafo_idx"].append(int(ti))
                n_trafo += 1
                n_trafo_nameplate += tag == "@nameplate"
            except (ValueError, TypeError):
                pass

    # ---- 介入#22: サイト内変圧器リンク(opt-in) — 同名変電所の異電圧階級を連結。
    #      従来の _k5(≈1m)同一座標条件では、同一サイトでも電圧階級ヤードが数十m
    #      離れていると変圧器が張られない(west T-gap 57%・東京城南チェーンの主因)。
    #      同名(電圧/_N複製サフィックス除去)+0.6km空間クラスタ=同一物理変電所とみなす。
    #      接続の「追加」だが根拠は実在変電所の定義そのもの(複数電圧階級を持つ
    #      変電所は変圧器で階級間を結んでいる)。sub=1ノードのみ・既存連結はスキップ。 ----
    n_site_trafo = 0
    if site_trafos:
        import re as _re22
        by_site = defaultdict(list)
        for i, n in isl_nodes:
            if n.get("sub") != 1:
                continue
            nm = n.get("name") or ""
            if not nm:
                continue
            base = _re22.sub(r"_\d+$", "", _site_name_of_node(nm))
            if base:
                by_site[base].append(i)
        linked = {frozenset((int(r["hv_bus"]), int(r["lv_bus"])))
                  for _, r in net.trafo.iterrows()}
        R_KM = 0.6
        for base, idxs in sorted(by_site.items()):
            if len(idxs) < 2:
                continue
            # 空間クラスタ(単リンク・R_KM): 同名でも離れたサイトは別物として扱う
            clusters = []
            for j in idxs:
                placed = False
                for cl in clusters:
                    if any(_haversine_km(nodes[j]["lat"], nodes[j]["lon"],
                                         nodes[k]["lat"], nodes[k]["lon"]) <= R_KM
                           for k in cl):
                        cl.append(j)
                        placed = True
                        break
                if not placed:
                    clusters.append([j])
            for cl in clusters:
                by_kv2 = {}
                for j in cl:
                    vn = round(float(net.bus.at[bus_of[j], "vn_kv"]), 1)
                    cur = by_kv2.get(vn)
                    if cur is None or (nodes[j].get("deg") or 0) > \
                            (nodes[cur].get("deg") or 0):
                        by_kv2[vn] = j
                kvs2 = sorted(by_kv2.keys(), reverse=True)
                if len(kvs2) < 2:
                    continue
                plates = []
                if nameplates:
                    seen_site = set()
                    for j in cl:
                        key = (nodes[j].get("region"),
                               _site_name_of_node(nodes[j].get("name") or ""))
                        if key not in seen_site:
                            seen_site.add(key)
                            plates.extend(nameplates.get(key, ()))
                units = _units_at(cl, kvs2)
                for hv_kv, lv_kv in zip(kvs2, kvs2[1:]):
                    hb, lb = bus_of[by_kv2[hv_kv]], bus_of[by_kv2[lv_kv]]
                    if hb == lb or frozenset((hb, lb)) in linked:
                        continue
                    sn = max(100.0, math.sqrt(3) * lv_kv
                             * (get_line_parameters_safe(
                                 _nearest_kv(lv_kv) or lv_kv, freq) or
                                {"max_i_ka": 1.0})["max_i_ka"])
                    sn, par, tag = trafo_rating(hv_kv, lv_kv, plates, _pair_cap, sn, whole=pair_scope_all,
                                                units=units.get((int(hv_kv + 1e-9), int(lv_kv + 1e-9)), 0), unit_table=_unit_cap)
                    n_pair_cap += tag.startswith("@pair")
                    n_units += tag == "@units"
                    try:
                        pp.create_transformer_from_parameters(
                            net, hv_bus=hb, lv_bus=lb, sn_mva=sn,
                            vn_hv_kv=hv_kv, vn_lv_kv=lv_kv,
                            vkr_percent=0.5, vk_percent=12.0,
                            pfe_kw=0.0, i0_percent=0.0, parallel=par,
                            name=f"site_trafo_{hv_kv:.0f}/{lv_kv:.0f}kV{tag}")
                        linked.add(frozenset((hb, lb)))
                        n_site_trafo += 1
                        n_trafo += 1
                        n_trafo_nameplate += tag == "@nameplate"
                    except (ValueError, TypeError):
                        pass

    # ---- 介入#43a(2026-09-02): 異階級直結線の暗黙降圧。線 kv_L の端点座標に kv_L ノードが
    #      無く別階級バスへ繋がった箇所(新淀線 66kV→新宿 275kV 等)に、同サイトの kv_L バスと
    #      kv_H/kv_L 変圧器を挿入する(存在は電気的必然・容量は銘板 or 推定を明記)。
    #      kv_class 列(元エッジの kv)は常に付ける。ロジック= src/powerflow/stepdown_gap.py ----
    from src.powerflow.stepdown_gap import builder_hook as _stepdown_hook
    if implicit_stepdown is None:
        implicit_stepdown = IMPLICIT_STEPDOWN_DEFAULT
    sd = _stepdown_hook(net, bus_of, nodes, edges, coord_nodes, nameplates, freq,
                        implicit_stepdown)
    n_stepdown = len(sd["implicit_stepdown"])
    n_trafo += n_stepdown
    n_trafo_nameplate += sum(1 for r in sd["implicit_stepdown"] if r["capacity"] == "nameplate")

    # ---- 介入#32: BTB連系所のAC素通し切断(既定ON) — BTB_SPLITS参照。
    #      同名バスを設備の両側に分割し、指定線名の枝のみ新バスへ付け替える。
    #      変圧器・負荷・発電機は元バス(北陸側)に残る。 ----
    n_btb_split = 0
    if btb_split:
        for spec in BTB_SPLITS:
            hits = net.bus.index[net.bus.name.astype(str) == spec["bus_name"]]
            for b in hits:
                mask = ((net.line.from_bus == b) | (net.line.to_bus == b)) & \
                    net.line.name.astype(str).str.contains(
                        "|".join(spec["move_lines_containing"]), regex=True)
                if not mask.any():
                    continue
                try:
                    gd = net.bus_geodata.loc[b]
                    geodata = (float(gd["x"]), float(gd["y"]))
                except (AttributeError, KeyError):
                    geodata = None
                # type="n"(junction)が重要: allocate_loads は type!="n" のバスへ
                # 需要を配るため、"b"で作ると(chubu,富山県)の県別需要がこの
                # 1バスに集中する(診断で1,556MW集中を実測)。BTB端子は無負荷。
                nb = pp.create_bus(
                    net, vn_kv=float(net.bus.at[b, "vn_kv"]),
                    name=f"{spec['bus_name']}(中部側)", type="n",
                    geodata=geodata)
                net.bus.at[nb, "zone"] = spec.get("new_zone")
                for li in net.line.index[mask]:
                    if int(net.line.at[li, "from_bus"]) == int(b):
                        net.line.at[li, "from_bus"] = nb
                    if int(net.line.at[li, "to_bus"]) == int(b):
                        net.line.at[li, "to_bus"] = nb
                    n_btb_split += 1

    # 正典の id を写す(issue #188)。介入で足したバス(#32・#43a)は正典に無いので空。変圧器は両側のバスの id で表す
    net.bus["canon_id"] = net.bus["canon_id"].fillna("")
    net.line["canon_id"] = [line_canon.get(int(li), "") for li in net.line.index]
    for k, col in enumerate(("n_conductors", "conductors_src", "cable_km")):
        net.line[col] = [line_media.get(int(li), (0, "", 0.0))[k] for li in net.line.index]
    net.trafo["canon_id"] = [f"{net.bus.at[h, 'canon_id']}/{net.bus.at[lo, 'canon_id']}"
                             for h, lo in zip(net.trafo.hv_bus, net.trafo.lv_bus)]
    if n_units:
        k = net.trafo["name"].str.contains("@units")
        print(f"  介入#92 bank-counts: 公表の台数で組んだ変圧器 {n_units} 組・{int(net.trafo.parallel[k].sum())} 台")
    if n_pair_cap:
        print(f"  介入#50 pair-capacity: 組ごとの公表容量の中央値で容量を決めた変圧器 {n_pair_cap} 組")
    if observed_trafos or published_trafos:
        n_osm = int(net.trafo["name"].str.contains("@osm").sum())
        n_pub = int(net.trafo["name"].str.contains("@pub").sum())
        n_rel = Counter(r["by"] for r in obs_ledger if r["applied"])
        print(f"  介入#48/#49 site-trafo-links: 結び直した変電所 公表 {n_rel.get('published', 0)}・"
              f"観測 {n_rel.get('osm', 0)} / 公表由来の変圧器 {n_pub} 台・観測由来 {n_osm} 台")
    return net, bus_of, {"n_bus": len(net.bus), "n_line": n_line,
                         "bus_canon_ids": bus_canon_ids,
                         "n_trafo": n_trafo, "n_trafo_nameplate": n_trafo_nameplate,
                         "observed_trafos": obs_ledger, "n_pair_capacity": n_pair_cap, "n_bank_counts": n_units,
                         "n_edge_skipped": n_edge_skipped,
                         "n_dedup_merged": n_dedup_merged,
                         "n_edge_dup_removed": n_edge_dup,
                         "n_site_trafo": n_site_trafo,
                         "n_deenergized": n_deenergized,
                         "n_tie_nis": n_tie_nis,
                         "cap_calib": bool(cap_calib), "cap_calib_ledger": cap_ledger,
                         "n_btb_split": n_btb_split,
                         "n_implicit_stepdown": n_stepdown,
                         "implicit_stepdown_ledger": sd["implicit_stepdown"],
                         "unknown_kv_reclass_ledger": sd.get("reclass", []),
                         "n_junction_cuts": len(jc_ledger),
                         "junction_cuts_ledger": jc_ledger,
                         "region_reattribution": rstats}


def _unknown_node_kv(coord_nodes, node_kv, edges, pick):
    """電圧の分からない点に仮に置く電圧 {点: kV}(介入#86)。

    電圧の分からない線でつながる点をひとまとまりにし、まとまりが着いている相手の一番高い電圧を置く。線の両端の
    バスの電圧がそろうので、間に実在しない変圧器を作らずに解ける。相手の電圧も分からないまとまりは入れない。
    """
    root, best = {}, {}

    def find(i):
        while root.setdefault(i, i) != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    for e in edges:
        ca, cb = coord_nodes.get(_k5(*e["a"])), coord_nodes.get(_k5(*e["b"]))
        if not ca or not cb:
            continue
        ekv = float(e.get("kv") or 0.0)
        ends = [pick(ca, ekv), pick(cb, ekv)]
        blank = [i for i in ends if node_kv[i] <= 0]
        if not blank:
            continue
        seen = max(ekv, *(node_kv[i] for i in ends))
        if ekv <= 0 and len(blank) == 2:
            a, b = find(blank[0]), find(blank[1])
            root[b] = a
            best[a] = max(best.get(a, 0.0), best.pop(b, 0.0) if a != b else 0.0)
        for i in blank:
            best[find(i)] = max(best.get(find(i), 0.0), seen)
    return {i: best[find(i)] for i in list(root) if best.get(find(i), 0.0) > 0}


# ──────────────────────────────────────────────────────────────────────────
#  Generators from OSM plants (nearest substation bus)
# ──────────────────────────────────────────────────────────────────────────
ATTACH_MODES = ("nearest", "site", "cap", "kvfit", "capkv")


# 出典付き容量を潮流へ届ける（2026-08-10）。既定 ON・無効化は `--no-sourced-capacity`。
USE_SOURCED_CAPACITY = True
_SOURCED_CAP_CACHE = None


def sourced_capacity_index():
    """D層 `docs/data/plants_all.geojson` の `capacity_mw_sourced` を座標キーで引ける形に。

    潮流が読むのは R層 `data/<region>_plants.geojson`（OSM 生抽出）で、出典付き容量は
    D層にしか無い。2026-08-09 の監査（`capacity_provenance_reach_2026-08-09.md`）が
    「CIM が読む plants geojson で `capacity_mw_sourced` を持つのは 0 件」と指摘した穴。
    **R層は書き換えない**（層の分離を守る）— 読む側がD層を引く。

    キーは `apply_capacity_sources.py` と同じ規約（region + 4桁丸め座標）。
    実測で 350/350 が一致し重複キーは 0（kyushu 191・okinawa 10 を含む 227,093MW）。
    """
    global _SOURCED_CAP_CACHE
    if _SOURCED_CAP_CACHE is not None:
        return _SOURCED_CAP_CACHE
    from src.capacity_sources import sourced_capacity_index as _idx
    _SOURCED_CAP_CACHE = {k: float(v["capacity_mw_sourced"])
                          for k, v in _idx().items()
                          if "capacity_mw_sourced" in v}
    return _SOURCED_CAP_CACHE


def _operator_region():
    """operator → 管内 の表。**単一出典は `src/uc/scenario.OPERATOR_REGION`**。

    ここで写しを作ると `_DEFAULT_CAP` が 4 箇所に散った二の舞になるので import する。
    """
    from src.uc.scenario import OPERATOR_REGION
    return OPERATOR_REGION

# ── 介入#24 の**モデル既定**（2026-08-09 オーナー承認で既定ON化・第1段）─────────
# `docs/reports/repair_adoption_decision_2026-08-09.md`。4島すべてで最大負荷率が
# 悪化しない（hokkaido 90.2→86.0% / east 1,668→1,595% / west 1,894→708% /
# okinawa 165.0%据置）。無効化は `--gen-attach nearest`。
#
# **関数 `attach_generators` の引数既定は "nearest" のまま**にしてある。
# what-if 群（whatif_solar_default / whatif_stepdown / overload_vs_topology /
# repair_search の base）は「現行＝最寄り」を**比較のベースライン**として
# 引数なしで呼んでいるので、関数側を動かすと公表済み診断の base が黙って cap に化ける。
# モデルを組む側だけがこの定数を明示的に渡す。
GEN_ATTACH_DEFAULT = "cap"

# ── 介入#41(2026-09-02): 接続規則の島別既定 ─────────────────────────
# cap は「バスに集まる枝の合計容量」だけで選び電圧階級を見ないため、京極400MWが
# 札幌66kVに載り北海道DCが318%化した(hokkaido_cap_attach_regression_2026-09-01.md)。
# capkv(合計容量∧必要電圧階級)は hokkaido 318→86% / west 1103→694% と正すが、
# east は降圧点(66↔275kV変圧器)の欠損を cap が偶然覆い隠しているため逆に悪化する
# (725→1031%)。よって既定を島別に分ける — ISLAND_MODE(西のみAC)と同じ島別設計。
# east は降圧点の出典つき補完が済むまで cap 据え置き(既知の欠陥として登録)。
# 2026-10-29 再検討: east を capkv にする案は、09-02 の悪化(725→1031%)が今の正典で再現しない
# (`docs/reports/attach_split_2026-10-29.md`)が、公表で接続電圧が分かる東の大型機 4 機で照らすと
# cap 0・capkv 1 で、規則として正しいと言える根拠が無い(もっともらしい止まり)。既定は確実なものだけにする
# 方針で east は cap のまま。公表で電圧の分かる機は #55 の台帳で直す。capkv は `--gen-attach capkv` で選ぶ。
# 無効化: --gen-attach cap で全島旧既定に戻る。
ISLAND_ATTACH_DEFAULT = {"hokkaido": "capkv", "west": "capkv",
                         "east": "cap", "okinawa": "cap"}

# ── 介入#43(2026-09-02): 降圧点欠損の是正 — 台帳 docs/MODEL_INTERVENTIONS.md #43a/#43b。
# #43a 暗黙降圧(異階級直結線)= **既定ON**。66kV 線が 275kV 母線に直結することは電気的に
# あり得ないので、同サイトに kv_L 母線と降圧変圧器が**存在することは必然**(#37 と同じ論法・
# オーナー承認 2026-08-30「仮が事実でないかもしれないなら、それを明記しておけば正典として良い」)。
# 存在のみ主張し、容量は銘板があれば銘板・無ければ推定と全件明記する。
# ゲート(2026-09-02): east 静的AC vm_min 0.819→0.857・実在線過負荷 353→342・
# N-1 新規過負荷を生む開放 222→166。hokkaido/okinawa は該当 0 で不変。無効化=--no-implicit-stepdown。
# #43b 低圧網の帳簿付き縮約(R km・0=無効)= **既定OFF**(移設先=最近傍上位バスは経路の推定)。
# 環境変数 AJG_IMPLICIT_STEPDOWN=1/0・AJG_LV_AGGREGATE_KM=<R> で上書き可(sensitivity/N-1 等、
# フラグを持たない経路で A/B 比較するため)。build_island_net(implicit_stepdown=None) は既定を引く。
IMPLICIT_STEPDOWN_DEFAULT = (os.environ.get("AJG_IMPLICIT_STEPDOWN", "1") == "1")
LV_AGGREGATE_DEFAULT_KM = float(os.environ.get("AJG_LV_AGGREGATE_KM", "0") or 0.0)


def attach_default_for(island: str) -> str:
    return ISLAND_ATTACH_DEFAULT.get(island, GEN_ATTACH_DEFAULT)

# ── 介入#26 の**モデル既定**（2026-08-10 オーナー承認で既定ON）─────────────
# 発電機の計上エリアを OSM の operator タグで決める。座標 zone のままだと嶺南原発群
# （大飯4,494MW/高浜3,392MW）と舞鶴火力1,800MW が hokuriku 計上になり出力が1/3になる
# （`docs/reports/zone_attribution_dispatch_2026-08-10.md`）。無効化は `--no-gen-zone-by-operator`。
# **関数 `balance_by_zone` の引数既定は False のまま** — what-if 群は引数なしで呼び、
# 旧挙動を比較のベースラインにしている（#24 と同じ理由）。モデルを組む側だけが渡す。
GEN_ZONE_BY_OPERATOR = True

# ── 介入#54 の**モデル既定**（2026-10-26・issue #99）──────────────────────
# 出力の目標を「同じ成分・同じエリアの負荷」にし予備率を乗せない(`balance_by_zone(connected=True)`)、
# 解いたあと最大の成分のスラックに残った損失を発電機へ配る(`solve_island(spread=True)`)。
# 旧挙動では西の主成分のスラック(中部の 1 バス)が 6.2 GW を吸い、三重東近江線の向きが OCCTO と逆だった
# (`docs/reports/west_slack_surplus_2026-10-26.md`)。無効化は `--no-connected-dispatch`。
# #24・#26 と同じく、関数の引数既定は旧挙動のまま(what-if 群の比較の基準を黙って変えない)。
CONNECTED_DISPATCH = True

# ── 介入#55(2026-10-28): 公表の接続で繋ぎ先の電圧が分かる大型機の台帳 ─────────────
# `config/plant_connections.yaml`。#24・#41 の規則は外部の接続電圧表を持ち込まずに推定していたが、各社の
# 空容量一覧に発電所の名前のついた線・構内の変電所が載っている機は、その電圧(と網で引ければ相手)へ繋ぐ。
# 台帳の 21 機のうち、島の規則のままで公表の電圧に載っていたのは 13 機(西 8/16・北海道 5/5。
# capkv が 1 GW 級を 500 kV へ回していた)。`docs/reports/plant_connections_2026-10-28.md`。無効化は `--no-plant-connections`。
# 2026-10-29 追補: 構内の点 `at`(網では変電所でない分岐点)と碧南を足して 22 機
# (`docs/reports/nagoya_port_sites_2026-10-29.md`)。
# #24・#26・#54 と同じく、関数の引数既定は台帳なし(what-if 群の比較の基準を黙って変えない)。
PLANT_CONNECTIONS = True
PLANT_CONNECTIONS_PATH = os.path.join(ROOT, "config", "plant_connections.yaml")


def load_plant_connections(path=PLANT_CONNECTIONS_PATH):
    """台帳 → {発電所名: {"kv": 電圧, "to": [公表の相手のバス名], "at": (緯度, 経度) か None}}。"""
    import yaml
    with open(path, encoding="utf-8") as f:
        rows = (yaml.safe_load(f) or {}).get("plants", [])
    return {str(r["name"]): {"kv": float(r["kv"]), "to": [str(t) for t in (r.get("to") or [])],
                             "at": tuple(float(v) for v in r["at"]) if r.get("at") else None}
            for r in rows}


def model_plant_ledger():
    """モデルを組む経路が `attach_generators(plant_ledger=)` に渡すもの(既定 ON なら台帳)。"""
    return load_plant_connections() if PLANT_CONNECTIONS else None


def model_attach_kwargs(island: str) -> dict:
    """モデルの既定の発電機の付け方(介入#24・#41 の島別の規則、#55 の台帳、#83 の出口、#84 の所属)。

    `attach_generators(**…)` に渡す。

    関数の引数の既定は旧挙動のまま(what-if の基準を黙って変えない)なので、モデルを組む経路はこれを渡す。
    2026-11-12 まで、潮流マップの基準・NOW 断面・日別断面は `attach_mode="cap"` を書き込み台帳を渡していなかった
    (姉崎火力が公表の 275 kV・房総でなく中袖 500 kV に付いていた。`docs/reports/sync_scoreboard_2026-11-10.md` §11)。
    """
    return {"attach_mode": attach_default_for(island), "plant_ledger": model_plant_ledger(),
            "plant_terminals": terminals_enabled(), "plant_home": plant_home_enabled()}


def model_recipe_tag() -> str:
    """モデルの組み方の印(付け方の既定・台帳の中身・#54)。断面を使い回してよいかの判定に使う。"""
    import hashlib
    h = hashlib.sha1()
    h.update(json.dumps(ISLAND_ATTACH_DEFAULT, sort_keys=True).encode())
    h.update(f"{GEN_ATTACH_DEFAULT}|{PLANT_CONNECTIONS}|{CONNECTED_DISPATCH}|{GEN_ZONE_BY_OPERATOR}".encode())
    if PLANT_CONNECTIONS and os.path.exists(PLANT_CONNECTIONS_PATH):
        with open(PLANT_CONNECTIONS_PATH, "rb") as f:
            h.update(f.read())
    h.update(f"{terminals_enabled()}|{plant_home_enabled()}|{TERMINAL_OVER}|{SMALL_PLANT_MW}".encode())  # 介入#83・#84
    h.update(f"{JUNCTION_CUTS_DEFAULT}|{no_transformer({'no_transformer': 1})}".encode())                 # 介入#57・#87
    h.update(f"{no_load_kinds_enabled()}".encode())                                                       # 介入#82
    h.update(f"{island_demand.enabled()}".encode())                                                       # 介入#88
    with open(island_demand.CONFIG, "rb") as f:
        h.update(f.read())
    h.update(f"{line_constants.enabled()}".encode())                                                      # 介入#89
    h.update(line_constants.CONFIG.read_bytes())
    h.update(f"{PAIR_CAPACITY_DEFAULT}|{os.environ.get('AGJ_PAIR_CAPACITY', '')}".encode())               # 介入#50
    h.update(f"{banks_enabled()}|{substation_demand.enabled()}".encode())                                 # 介入#92・#93
    for path in (PAIR_CAPACITY_PATH, BANKS_PATH, UNLISTED_PAIRS_PATH):
        if os.path.exists(path):
            with open(path, "rb") as f:
                h.update(f.read())
    return h.hexdigest()[:10]


# ── 介入#56(2026-10-29): 154 kV 網の分割運用の推定 ─────────────────────────
# `src/powerflow/subtransmission_split.py`。154 kV 級の各母線を電気的に最も近い降圧点(275 kV 以上→154 kV 級の
# 変圧器の二次側)へ割り当て、違う降圧点の受け持ちどうしをつなぐ線を常時開放とみなす。開閉器の実データではなく推定。
# 全部つないだままだと 154 kV 級の短絡電流が東で 63 kA 超 214 母線・最大 139 kA(`docs/reports/attach_split_2026-10-29.md`)。
# **既定 OFF**: 潮流・N-1・短絡電流を広く変えるので、既定にするかはオーナー判断。
# 有効化: `--split-154`(全規模の潮流)/ 環境変数 AJG_SPLIT_154=1(感度・N-1 などフラグの無い経路の A/B 用)。
SPLIT_154_DEFAULT = (os.environ.get("AJG_SPLIT_154", "0") == "1")


def model_split_154(net, enabled=None):
    """モデルを組む経路が発電機を繋いだあとに呼ぶ。有効なら網を分けて帳簿を返す、無効なら None。"""
    if enabled is None:
        enabled = SPLIT_154_DEFAULT
    if not enabled:
        return None
    from src.powerflow.subtransmission_split import describe, split_subtransmission
    led = split_subtransmission(net)
    print("  " + describe(led))
    return led


def bus_incident_mva(net):
    """各バスに集まる枝の合計容量(MVA)。そのバスが受けられる出力の上限を決める。"""
    cap = defaultdict(float)
    for _li, r in net.line.iterrows():
        if not r["in_service"]:
            continue
        kv = float(net.bus.at[int(r["from_bus"]), "vn_kv"])
        # 介入#45 較正 ON でも、介入#89 の定数でも、接続規則は理論定格(max_i_ka_theo)で判定する
        ika = r.get("max_i_ka_theo")
        ika = float(r["max_i_ka"]) if ika is None or ika != ika else float(ika)
        mva = ika * kv * math.sqrt(3.0) * max(1, int(r.get("parallel") or 1))
        cap[int(r["from_bus"])] += mva
        cap[int(r["to_bus"])] += mva
    for _ti, r in net.trafo.iterrows():
        if not r["in_service"]:
            continue
        s = float(r["sn_mva"]) * max(1, int(r.get("parallel") or 1))
        cap[int(r["hv_bus"])] += s
        cap[int(r["lv_bus"])] += s
    return cap


def class_branch_mva(net):
    """電圧階級ごとの「1回線あたり容量の中央値」を**モデル自身の導体定数から**測る。

    外部の接続電圧表を持ち込まずに「この出力はこの階級では運べない」と言うための基準。
    並列回線は1回線あたりに戻して数える。
    """
    per = defaultdict(list)
    for _li, r in net.line.iterrows():
        if not r["in_service"]:
            continue
        kv = round(float(net.bus.at[int(r["from_bus"]), "vn_kv"]), 1)
        ika = r.get("max_i_ka_theo")               # 介入#45: 梯子も理論定格で測る
        ika = float(r["max_i_ka"]) if ika is None or ika != ika else float(ika)
        per[kv].append(ika * kv * math.sqrt(3.0))
    out = {}
    for kv, v in per.items():
        v.sort()
        out[kv] = v[len(v) // 2]
    return out


def required_kv(p_mw, ladder):
    """その出力を1回線で運べる最下位の電圧階級。無ければ最上位。"""
    for kv, mva in ladder:
        if mva >= p_mw:
            return kv
    return ladder[-1][0] if ladder else 0.0


def attach_generators(net, bus_of, nodes, island, territory=True,
                      attach_mode="nearest", site_km=1.5, kvfit_km=25.0,
                      stats=False, use_sourced=USE_SOURCED_CAPACITY, plant_ledger=None,
                      plant_terminals=False, plant_home=False):
    """Attach OSM plants to an in-island substation bus (<=20 km).

    territory: True(既定)=同一 osm_id が複数地域ファイルに存在する場合
    (bbox重なりのスピルオーバー)、1回だけ採用し、領土地域(座標→県→エリア)の
    コピーを優先する。旧挙動は同一発電所を二重付与していた(zone汚染レポート⑤:
    下関火力がkyushu既定容量+chugoku 575MWの二重など、west同名重複750件超)。

    attach_mode: **介入#24**（`docs/MODEL_INTERVENTIONS.md`）。繋ぎ先の選び方。
      nearest 現行既定。最寄りの変電所バス。66kV変電所が桁違いに多いので最寄りは
              ほぼ66kVになり、east は発電容量の53.2%(99GW)が66kVバスに載る
              （姉崎火力3,600MW・川崎火力3,420MWまで66kV接続）。
      site    半径 site_km 以内に複数階級があれば最高電圧へ。
      cap     バスに集まる枝の合計容量がその発電所の出力以上になる最寄りのバスへ。
      kvfit   出力を1回線で運べる最下位の階級を必要階級とし、kvfit_km 以内で
              必要階級以上の最寄りバスへ。
      capkv   cap ∧ kvfit。合計容量と必要階級の両方を満たす最寄りバスへ
              (2026-09-01。cap 単独の「電圧を見ない」欠陥を塞ぐ)。
    いずれも**判定基準はモデル自身のデータだけ**から作る（外部の接続電圧表を
    持ち込むと捏造になる）。評価は `docs/reports/repair_search_2026-08-09.md`。

    stats=True で件数だけでなく繋ぎ替え内訳を dict で返す（既定は従来どおり n_gen）。

    plant_ledger: **介入#55**。`load_plant_connections()` の dict。名前が載っている機は、規則の選んだ
    バスの代わりに、電圧が公表の値のバスを、構内の点(`at`)→ 自分の敷地の出口(#83 の印)→ 25 km 以内の公表の
    相手(`to`)→ 25 km 以内の最寄り の順に選ぶ。相手へ直に繋ぐのは、網に自分の構内の点が無いときの代わりなので、
    出口があればそちらが先。該当するバスが無ければ規則のまま(未解決として数える)。None(既定)は台帳なし。

    plant_terminals: **介入#83**。正典の節点の `plants`(その点が構内にある発電所の番号)を読み、自分の線の先か
    構内の変電所が分かっている機は、規則の選んだバスの代わりにそこへ繋ぐ(#55 の台帳が優先)。出力が、その点に
    集まる枝の合計容量の TERMINAL_OVER 倍を超えるとき(帳簿の over)と、その点が本系統につながっていないとき
    (帳簿の isolated)は規則のまま。

    plant_home: **介入#84**。発電所を 1 つの同期島に 1 回だけ繋ぐ(src/powerflow/plant_terminals.once_per_plant)。
    全地域の層を読み、境の発電所が東西の両方に入るのと、同じ敷地の 2 つ目の地物を防ぐ。

    どちらも関数の引数の既定は旧挙動(False)。モデルを組む経路は `model_attach_kwargs(island)` を渡す。
    """
    import glob
    if attach_mode not in ATTACH_MODES:
        raise ValueError(f"attach_mode は {ATTACH_MODES} のいずれか: {attach_mode!r}")
    # substation bus coords for nearest search
    sub_bus = [(i, bus_of[i], nodes[i]["lat"], nodes[i]["lon"])
               for i in bus_of if nodes[i].get("sub") == 1]
    if not sub_bus:
        return 0
    regions = [r for r, (isl, _f) in ISLAND_OF.items() if isl == island or plant_home]
    feats = []          # (region, feat) 収集
    # どのファイルの何番目の地物か（UC の発電機 id `{地域}_g{番号}` と同じ番号）。
    # 網の発電機と UC の発電機を 1 対 1 で結ぶため net.gen["src_feature"] に残す。
    src_of = {}
    for region in regions:
        path = os.path.join(ROOT, "data", f"{region}_plants.geojson")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for idx, feat in enumerate(data.get("features", [])):
            feats.append((region, feat))
            src_of[id(feat)] = f"{region}_g{idx}"
    feats, idle = split_idle(feats)      # 介入#80: 廃止・休止・建設中の発電所と、OSM から消えた地物
    if idle:
        n_removed = sum(1 for why, _, _ in idle if why == "osm_removed")
        print(f"  介入#80 service-state: 発電所の層のうち {len(idle):,} 件は発電機にしない"
              f"(廃止・休止・建設中 {len(idle) - n_removed:,}・OSM から消えた {n_removed:,})")
    incident = (bus_incident_mva(net) if attach_mode in ("cap", "capkv") or plant_terminals
                else {})
    picker = (TerminalPicker(nodes, bus_of, lambda b: float(net.bus.at[b, "vn_kv"]), incident,
                             lambda n: ISLAND_OF.get(n.get("region"), (None,))[0],
                             {b for b, k in bus_component_index(net).items() if k == 0})
              if plant_terminals or plant_home else None)
    sourced = sourced_capacity_index() if use_sourced else {}
    home_ledger = None
    if plant_home:                       # 介入#84
        feats, home_ledger = once_per_plant(
            feats, island, picker.islands,
            lambda region, lon, lat: f"{region}:{lon:.4f},{lat:.4f}" in sourced)
        print(f"  介入#84 plant-home: {home_ledger['plants']:,}か所(写し {home_ledger['copies_dropped']:,}件を除く・"
              f"別の島へ {home_ledger['to_other_island']:,}・隣のファイルから {home_ledger['from_other_island']:,})")
    elif territory:
        from src.powerflow.region_attribution import area_of_coord
        chosen, extra = {}, []
        for region, feat in feats:
            g = feat.get("geometry") or {}
            oid = (feat.get("properties") or {}).get("osm_id")
            if oid is None or g.get("type") != "Point":
                extra.append((region, feat))
                continue
            cur = chosen.get(oid)
            if cur is None:
                chosen[oid] = (region, feat)
            else:  # 重複コピー: 領土地域のファイル由来を優先(自エリアの整備が最良)
                lon, lat = g["coordinates"][0], g["coordinates"][1]
                home = area_of_coord(lat, lon)
                if region == home and cur[0] != home:
                    chosen[oid] = (region, feat)
        n_dup = len(feats) - len(chosen) - len(extra)
        if n_dup:
            print(f"  plants dedup: 重複コピー{n_dup}件を1回採用に統合"
                  f"(領土地域優先)")
        feats = list(chosen.values()) + extra

    ladder = (sorted(class_branch_mva(net).items())
              if attach_mode in ("kvfit", "capkv") else [])
    # kvfit だけは大型機の引込線に相当する分だけ探索半径を伸ばす（比較の基準は 20km のまま）
    max_km = max(20.0, kvfit_km) if attach_mode in ("kvfit", "capkv") else 20.0

    n_gen = 0
    n_moved = 0
    moved_mw = 0.0
    kv_hist = defaultdict(float)
    zone_src: dict[int, str] = {}
    src_feature: dict[int, str] = {}
    plant_id: dict[int, str] = {}        # 発電所の固有番号(敷地の番号)。公表のユニット別の実績と結ぶ(介入#63)
    n_sourced = 0
    sourced_mw = 0.0
    ledger_hit, ledger_changed, ledger_unresolved = [], [], []
    term_mw, term_changed, term_over, term_isolated = {}, [], [], []
    for k, (region, feat) in enumerate(feats):
        g = feat.get("geometry") or {}
        if g.get("type") != "Point":
            continue
        lon, lat = g["coordinates"][0], g["coordinates"][1]
        props = feat.get("properties", {})
        try:
            cap = float(props.get("capacity_mw"))
        except (TypeError, ValueError):
            cap = None
        fuel = props.get("fuel_type") or props.get("plant:source") or "unknown"
        if not isinstance(fuel, str) or fuel.startswith("http"):
            fuel = "unknown"
        # 出典付き容量があればそれを正とする（0 も「発電していない」という出典値として
        # 尊重する — 大間原発の 0MW 等。既定値へフォールバックさせない）
        srcd = sourced.get(f"{region}:{lon:.4f},{lat:.4f}") if sourced else None
        if srcd is not None:
            cap = srcd
            n_sourced += 1
            sourced_mw += cap
        elif cap is None or cap <= 0:
            cap = _DEFAULT_CAP.get(fuel, _CAP_FALLBACK)

        cands = sorted(((_haversine_km(lat, lon, s[2], s[3]), s) for s in sub_bus),
                       key=lambda t: t[0])
        near = [(d, s) for d, s in cands if d <= max_km]
        # 現行の繋ぎ先＝20km 以内の最寄り。ここに繋がらない発電所はどのモードでも入れない
        base_near = [(d, s) for d, s in near if d <= 20.0]
        site = plant_site(props, lat, lon) if plant_terminals else None
        term = picker.pick(site, cap) if plant_terminals else None
        if plant_terminals and term is None and picker.marked(site):
            term_isolated.append({"name": str(props.get("name") or ""), "mw": round(cap, 1), "site": site})
        if term is not None and cap > TERMINAL_OVER * incident.get(term[0], 0.0):
            # 介入#83 の歯止め: その点の線では運べない出力。出口の見立てか出力の値を疑い、規則のままにする
            term_over.append({"name": str(props.get("name") or ""), "mw": round(cap, 1),
                              "mva": round(incident.get(term[0], 0.0), 1),
                              "terminal": f"{net.bus.at[term[0], 'name']} "
                                          f"{float(net.bus.at[term[0], 'vn_kv']):.0f}kV"})
            term = None
        if not base_near and term is None:
            continue
        base_pick = base_near[0][1][1] if base_near else term[0]
        pick = base_pick
        if not base_near:
            pass                     # 20 km 以内に変電所が無い。自分の線の先(介入#83)だけが頼り
        elif attach_mode == "site":
            same_site = [(d, s) for d, s in near if d <= site_km]
            if same_site:            # 同一サイト内で最高電圧、同点なら近い方
                pick = max(same_site,
                           key=lambda t: (float(net.bus.at[t[1][1], "vn_kv"]), -t[0]))[1][1]
        elif attach_mode == "cap":
            ok = next((s for d, s in near if incident.get(s[1], 0.0) >= cap), None)
            pick = ok[1] if ok is not None else \
                max(near, key=lambda t: incident.get(t[1][1], 0.0))[1][1]
        elif attach_mode == "kvfit":
            need = required_kv(cap, ladder)
            ok = next((s for d, s in near
                       if float(net.bus.at[s[1], "vn_kv"]) >= need - 0.5), None)
            pick = ok[1] if ok is not None else \
                max(near, key=lambda t: (float(net.bus.at[t[1][1], "vn_kv"]), -t[0]))[1][1]
        elif attach_mode == "capkv":
            # cap ∧ kvfit。cap 単独は電圧階級を見ないので、枝が多ければ 66kV でも
            # 選ばれてしまう（京極 400MW が札幌の 66kV に載り、68.6MVA の同一敷地
            # タイに 218MW を流して 318% を作った）。kvfit 単独は逆に合計容量を
            # 見ないので east で悪化する。両方を満たす最寄りバスを採る。
            need = required_kv(cap, ladder)
            ok = next((s for d, s in near
                       if incident.get(s[1], 0.0) >= cap
                       and float(net.bus.at[s[1], "vn_kv"]) >= need - 0.5), None)
            # 両立するバスが無いときは階級を優先し、同級なら受けられる容量の大きい方
            pick = ok[1] if ok is not None else \
                max(near, key=lambda t: (float(net.bus.at[t[1][1], "vn_kv"]),
                                         incident.get(t[1][1], 0.0), -t[0]))[1][1]
        if term is not None:
            # 介入#83: 自分の線の先(敷地で終わっている線の端か、敷地の中の変電所)
            nm = str(props.get("name") or "")
            term_mw[term[0]] = term_mw.get(term[0], 0.0) + cap
            if term[0] != pick:
                term_changed.append({
                    "name": nm, "mw": round(cap, 1),
                    "rule": f"{net.bus.at[pick, 'name']} {float(net.bus.at[pick, 'vn_kv']):.0f}kV",
                    "terminal": f"{net.bus.at[term[0], 'name']} "
                                f"{float(net.bus.at[term[0], 'vn_kv']):.0f}kV",
                    "by": "sub" if term[1].get("sub") else "line"})
            pick = term[0]
        led = plant_ledger.get(str(props.get("name") or "")) if plant_ledger else None
        if led is not None:
            # 介入#55: 公表の接続の電圧(と相手)。構内の点 → 自分の敷地の出口 → 電圧が合うバスの、相手 → 最寄り
            fit = [(d, s) for d, s in cands if d <= 25.0
                   and abs(float(net.bus.at[s[1], "vn_kv"]) - led["kv"]) < 0.5]
            to = [(d, s) for d, s in fit if str(net.bus.at[s[1], "name"]) in led["to"]]
            # 構内の点(地図・空中写真で見た、構内の変電所から線が出る鉄塔)。分岐点は変電所の
            # バスではないので cands に入らない。全バスから 0.5 km 以内・同じ電圧を探す
            at = []
            if led.get("at"):
                at = sorted((_haversine_km(lat, lon, nodes[i]["lat"], nodes[i]["lon"]),
                             (i, bus_of[i], nodes[i]["lat"], nodes[i]["lon"]))
                            for i in bus_of
                            if _haversine_km(led["at"][0], led["at"][1],
                                             nodes[i]["lat"], nodes[i]["lon"]) <= 0.5
                            and abs(float(net.bus.at[bus_of[i], "vn_kv"]) - led["kv"]) < 0.5)
            # 自分の敷地の出口(介入#83 の印)のうち、公表の電圧のもの。相手の変電所へ直に繋ぐと、間の電源線に
            # 流れない(川越 4,802 MW が 10.6 km 先の西名古屋に載っていた)
            own = []
            tv = picker.at_voltage(site, led["kv"]) if plant_terminals else None
            if tv is not None:
                own = [(_haversine_km(lat, lon, tv[1]["lat"], tv[1]["lon"]),
                        (None, tv[0], tv[1]["lat"], tv[1]["lon"]))]
            hit = at or own or to or fit
            nm = str(props.get("name"))
            if hit:
                d_led, s_led = hit[0]
                ledger_hit.append(nm)
                if s_led[1] != pick:
                    ledger_changed.append({
                        "name": nm, "mw": round(cap, 1),
                        "rule": f"{net.bus.at[pick, 'name']} {float(net.bus.at[pick, 'vn_kv']):.0f}kV",
                        "ledger": f"{net.bus.at[s_led[1], 'name']} {led['kv']:.0f}kV",
                        "km": round(d_led, 1),
                        "by": "at" if at else "own" if own else "to" if to else "kv"})
                pick = s_led[1]
            else:
                ledger_unresolved.append(nm)
        if pick != base_pick:
            n_moved += 1
            moved_mw += cap
        kv_hist[round(float(net.bus.at[pick, "vn_kv"]), 1)] += cap
        try:
            gi = pp.create_gen(net, bus=int(pick), p_mw=cap, vm_pu=1.0,
                               name=str(props.get("name") or f"{region}_gen_{k}"),
                               type=fuel, max_p_mw=cap, min_p_mw=0.0,
                               max_q_mvar=0.5 * cap, min_q_mvar=-0.3 * cap)
            n_gen += 1
            src_feature[gi] = src_of.get(id(feat))
            plant_id[gi] = plant_site(props, lat, lon)
            # 介入#26 の材料: operator タグから管内を引いて持たせる（使うかは別判断）。
            # 嶺南原発群(大飯/高浜)は立地=福井(hokuriku)だが関西電力の電源。
            # 表は src/uc/scenario.OPERATOR_REGION（既存の単一出典）。
            # 層の `grid_area`(公表の実績のエリアか、会社の承継を根拠に台帳で決めたもの)があれば、そちらを先に見る。
            # 広野火力は福島県にある JERA の発電所で、社名からも立地からも東京エリアと分からない
            op = props.get("operator")
            if props.get("grid_area") in ISLAND_OF:
                zone_src[gi] = props["grid_area"]
            elif isinstance(op, str) and op:
                for k_op, reg in _operator_region().items():
                    if k_op in op:
                        zone_src[gi] = reg
                        break
        except (ValueError, TypeError):
            pass
    if plant_ledger:
        print(f"  介入#55 plant-connections: 公表の電圧へ {len(ledger_hit)} 機"
              f"(規則から動いた {len(ledger_changed)} 機・未解決 {len(ledger_unresolved)})")
    if plant_terminals:
        print(f"  介入#83 plant-terminals: 自分の線の先・構内の変電所へ {len(term_mw)} か所"
              f" {sum(term_mw.values()):,.0f} MW(規則から動いた {len(term_changed)} 機"
              f" {sum(r['mw'] for r in term_changed):,.0f} MW・線の容量に合わず規則へ戻した {len(term_over)} 機・"
              f"出口が本系統につながっていない {len(term_isolated)} 機)")
    if zone_src:
        net.gen["zone_src"] = net.gen.index.map(lambda i: zone_src.get(int(i)))
    if src_feature:
        net.gen["src_feature"] = net.gen.index.map(lambda i: src_feature.get(int(i)))
        net.gen["plant_id"] = net.gen.index.map(lambda i: plant_id.get(int(i)))
    if not stats:
        return n_gen
    tot = sum(kv_hist.values()) or 1.0
    return {"n_gen": n_gen, "n_moved": n_moved, "moved_mw": round(moved_mw, 1),
            "attach_mode": attach_mode,
            "n_sourced_cap": n_sourced, "sourced_cap_mw": round(sourced_mw, 1),
            "ladder_note": (" / ".join(f"{kv:.0f}kV {mva:,.0f}MVA" for kv, mva in ladder)
                            if ladder else None),
            "kv_share": {str(k): round(v / tot, 4) for k, v in sorted(kv_hist.items())},
            "share_at_or_below_110kv": round(
                sum(v for k, v in kv_hist.items() if k <= 110.0) / tot, 4),
            "plant_ledger": ({"applied": len(ledger_hit), "changed": ledger_changed,
                              "unresolved": ledger_unresolved} if plant_ledger else None),
            "plant_terminals": ({"buses": len(term_mw), "mw": round(sum(term_mw.values()), 1),
                                 "changed": len(term_changed),
                                 "changed_mw": round(sum(r["mw"] for r in term_changed), 1),
                                 "over": sorted(term_over, key=lambda r: -r["mw"]),
                                 "isolated": sorted(term_isolated, key=lambda r: -r["mw"]),
                                 "largest": sorted(term_changed, key=lambda r: -r["mw"])[:60]}
                                if plant_terminals else None),
            "plant_home": home_ledger,
            "idle_plants": {why: sum(1 for w, _, _ in idle if w == why) for why, _, _ in idle}}


# ──────────────────────────────────────────────────────────────────────────
#  Load allocation: substation buses only, per region, voltage-class weighted
# ──────────────────────────────────────────────────────────────────────────
def allocate_loads(net, cfg, pref_gwh=None, point_demand=None,
                   pop_tilt=False, dist_share=None):
    """zone別ピーク需要をバスへ空間配分する。

    pref_gwh: None(既定)=従来のzone一様×電圧階級重み(正典比較性維持)。
      {(zone, pref): 年間需要GWh}(src.powerflow.pref_demand.pref_zone_gwh)を
      渡すと、zone内をまず県別実需要シェアで配り、県内を電圧重みで配る
      (需要空間配分の細分化 2026-07-09 —
       docs/reports/a_plan_east_ac_regression_2026-07-08.md の中期対応(a))。
      zone合計は従来どおり regional_peak_demand_mw がアンカー。
      帳簿は net._pref_demand_ledger に残す。

    point_demand: **介入#30(L_DBハイブリッド 2026-08-17)**。{bus: 観測平均MW}
      (src.powerflow.point_demand.match_buses の出力)。観測地点はその実測値で
      ピン留めし、zone残余(target−Σpinned)を非ピンバスへ従来重みで配る。
      zone合計アンカーは不変。None=従来(③無効化)。帳簿=net._point_demand_ledger。

    pop_tilt: **介入#40(2026-08-30)**。True=県内(またはzone内)の電圧重み按分に
      e-Stat 1km国勢調査メッシュ人口のVoronoi集計(load_estimator.
      population_factors, bounded tilt 0.5+0.5·pop/mean)を乗じる。動機=
      県別×電圧階級の一様按分が過疎地に過大配分する(江田島市4バスに137.9MW
      vs 実勢≈30MW — reports/west_ac_wave7_2026-08-30.md §2)。bounded tilt
      なのは生Voronoiシェアが需要を過集中させた実測(台帳43)による。
      住民人口は代理変数(工業・業務需要は乖離) — 帳簿に開示。
      False=従来(回帰比較用)。帳簿=net._pop_tilt_ledger。

    介入#93(2026-12-24): 県の分かる区画は、母線の列 feeder_mva・customer_mw(build_island_net が公表の台数から作る)と
      電圧別の需要の統計で配る(src/powerflow/substation_demand.py)。列が無い網、県を渡さない呼び方、#65・#40 を使うときは
      電圧の重みのまま。帳簿=net._substation_demand_ledger。無効化=AJG_SUBSTATION_DEMAND=0。

    dist_share: **介入#65(2026-11-17・既定 OFF)**。{"radius_km": R} を渡すと、県内(またはzone内)の
      配り方を ajg-dist の配電の需要(下から積んだ起点ごとの需要)の割合にする(src/powerflow/dist_load.py)。
      起点の需要を半径 R km の中の 77 kV 以下の需要の点へ電圧の重み × ガウスでならす。県・zone の合計は不変。
      観測の地点需要(#30)の母線の近くの起点は使わない。dist の起点が 1 つも届かない県は従来の電圧の重み。
      帳簿=net._dist_share_ledger。None=従来。
    """
    peak = cfg["regional_peak_demand_mw"]
    lf = cfg.get("load_factor", 0.85)
    pf = cfg.get("power_factor", 0.95)
    vw = cfg.get("voltage_weights", {})
    tower = float(cfg.get("tower_weight", 1.0))         # 介入#64: 柱の上などの小さな変電塔
    tan_phi = math.tan(math.acos(pf))
    total = 0.0
    is_sub = net.bus["type"] != "n"

    pinned = dict(point_demand or {})
    if no_load_kinds_enabled() and "kind" in net.bus:
        # 介入#82: 開閉所・変換所・ケーブルの立ち上がり・発電所の構内には、需要を配らない。県・zone の合計は変えず、
        # 残りの変電所へ配る。観測の地点需要(#30)で留めたバスは、観測のとおりにする
        kind = net.bus["kind"].fillna("")
        skip = is_sub & kind.isin(NO_LOAD_KINDS) & ~net.bus.index.isin(list(pinned))
        is_sub &= ~skip
        net._no_load_ledger = {"n_bus": int(skip.sum()),
                               "by_kind": {k: int(v) for k, v in kind[skip].value_counts().items()}}
        if skip.any():
            print(f"  介入#82 需要を配らない敷地のバス {int(skip.sum())}: {net._no_load_ledger['by_kind']}")
    pinned_by_zone: dict = {}
    if pinned:
        for b, p in pinned.items():
            z = net.bus.at[b, "zone"]
            pinned_by_zone[z] = pinned_by_zone.get(z, 0.0) + p
            pp.create_load(net, bus=b, p_mw=p, q_mvar=p * tan_phi,
                           name=f"load_obs_{b}")
            total += p
        net._point_demand_ledger = {
            "n_pinned": len(pinned),
            "pinned_mw": round(sum(pinned.values()), 1),
            "by_zone": {z: round(v, 1) for z, v in pinned_by_zone.items()},
        }

    pop_f = None
    if pop_tilt:
        from src.powerflow.load_estimator import population_factors
        pop_f = population_factors(net) or None
        net._pop_tilt_ledger = {
            "enabled": bool(pop_f),
            "n_bus_tilted": len(pop_f) if pop_f else 0,
            "note": "bounded tilt 0.5+0.5·pop/mean(1kmメッシュVoronoi)。"
                    "住民人口は代理変数(工業・業務は乖離)。欠測バスは中立1.0"}
        if pop_f:
            print(f"  介入#40 人口傾斜: {len(pop_f)}バス"
                  f"(1kmメッシュVoronoi・bounded tilt)")

    def _vweight(b):
        vn = float(net.bus.at[b, "vn_kv"])
        key = int(round(vn))
        w = vw.get(key) or vw.get(min(
            [k for k in vw if isinstance(k, (int, float)) and k > 0] or [0],
            key=lambda k: abs(k - vn)), 0.5)
        return w * tower if "変電塔" in str(net.bus.at[b, "name"]) else w

    dist_w = None
    if dist_share:
        from src.powerflow.dist_load import bus_weights, load_points
        pts_t, dmeta = load_points()
        dist_w, dled = bus_weights(net, [dict(p) for p in pts_t],
                                   radius_km=float(dist_share.get("radius_km", 20.0)),
                                   pinned=set(pinned), vweight=_vweight, lonlat=_bus_lonlat)
        net._dist_share_ledger = {**dmeta, **dled, "fallback_groups": [],
                                  "note": "dist の需要は割合だけ使う(県・zone の合計は AJG)。"
                                          "起点の需要は推定(世帯 × 1 戸 1.2 kW・大きい建物 30 W/m² は dist の仮の値)"}
        print(f"  介入#65 dist の需要の配り方: 起点 {dled['n_points_used']}/{dled['n_points']}"
              f"・母線 {dled['n_bus_weighted']}・半径 {dled['radius_km']} km"
              f"(観測の近くで使わない {dled['n_points_near_pinned']})")

    by_capacity = (substation_demand.enabled() and "feeder_mva" in net.bus and dist_w is None and not pop_f)
    feeder = net.bus["feeder_mva"].to_dict() if by_capacity else {}
    customer = net.bus["customer_mw"].to_dict() if by_capacity else {}
    tower_of = lambda b: tower if "変電塔" in str(net.bus.at[b, "name"]) else 1.0  # noqa: E731
    if by_capacity:
        net._substation_demand_ledger = {"n_feeder_bus": 0, "n_customer_bus": 0, "feeder_mw": 0.0, "customer_mw": 0.0,
                                         "by_voltage_weight": []}

    def _spread(idxs, target, pref=None):
        nonlocal total
        if by_capacity:
            led = net._substation_demand_ledger
            got = pref and substation_demand.split(pref, target, idxs, {b: feeder[b] * tower_of(b) for b in idxs}, customer)
            if got:
                for b, (f, c) in got.items():
                    pp.create_load(net, bus=b, p_mw=f + c, q_mvar=(f + c) * tan_phi, name=f"load_{b}")
                    total += f + c
                    led["n_feeder_bus"] += f > 0
                    led["n_customer_bus"] += c > 0
                    led["feeder_mw"] += f
                    led["customer_mw"] += c
                return
            led["by_voltage_weight"].append({"pref": pref, "n_bus": len(idxs), "mw": round(target, 1)})
        if dist_w is not None and sum(dist_w.get(b, 0.0) for b in idxs) > 0:
            weights = [dist_w.get(b, 0.0) for b in idxs]
        else:
            if dist_w is not None:
                net._dist_share_ledger["fallback_groups"].append(
                    {"n_bus": len(idxs), "target_mw": round(target, 1)})
            weights = [_vweight(b) * (pop_f.get(b, 1.0) if pop_f else 1.0)
                       for b in idxs]
        tw = sum(weights) or len(idxs)
        for b, w in zip(idxs, weights):
            p = target * (w / tw)
            pp.create_load(net, bus=b, p_mw=p, q_mvar=p * tan_phi,
                           name=f"load_{b}")
            total += p

    pref_of_bus = None
    ledger = None
    if pref_gwh is not None:
        from src.powerflow.pref_demand import load_pref_demand
        from src.powerflow.region_attribution import prefecture_of
        _pref_cache = {}

        def pref_of_bus(b):
            lon, lat = _bus_lonlat(net, b)
            if lon is None:
                return None
            key = (round(lat, 4), round(lon, 4))
            if key not in _pref_cache:
                _pref_cache[key] = prefecture_of(lat, lon)
            return _pref_cache[key]

        _national = {p: rec["total_gwh"]
                     for p, rec in load_pref_demand()["prefectures"].items()}
        ledger = {"mode": "pref_demand_fy2024", "zones": {}}
    islands: list = []        # 介入#88 の帳簿

    for zone, grp in net.bus.groupby("zone"):
        target = peak.get(zone, 0) * lf
        if target <= 0:
            continue
        # 介入#30: 観測ピン留め分をzone目標から控除(アンカー不変)。
        # 観測合計が目標を超えたら残余0(超過は帳簿で開示・ピン値は削らない)
        if pinned_by_zone.get(zone):
            target = max(target - pinned_by_zone[zone], 0.0)
            if target == 0.0:
                continue
        idxs = [b for b in grp.index if is_sub.get(b, False) and b not in pinned]
        if not idxs:
            idxs = [b for b in grp.index if b not in pinned] or list(grp.index)
        if pref_gwh is None:
            _spread(idxs, target)
            continue
        # --- 県別実需要シェアで zone 内を配る ---
        by_pref = {}
        for b in idxs:
            by_pref.setdefault(pref_of_bus(b), []).append(b)
        gwh_of = {}
        for pref in by_pref:
            if pref is None:
                gwh_of[pref] = 0.0  # 座標欠損(想定外) — 後段でzone平均を充当
            else:
                # (zone,pref) 実需要。表に無いペア(旧zoneラベル等)は県全体値で代用(開示)
                gwh_of[pref] = pref_gwh.get((zone, pref),
                                            _national.get(pref, 0.0))
        pos = [v for v in gwh_of.values() if v > 0]
        fill = (sum(pos) / len(pos)) if pos else 1.0
        gwh_of = {p: (v if v > 0 else fill) for p, v in gwh_of.items()}
        even = {p: target * v / sum(gwh_of.values()) for p, v in gwh_of.items()}   # 島を分けないときの県の MW
        parts = {p: [(None, gwh_of[p], bs)] for p, bs in by_pref.items()}
        if island_demand.enabled() and dist_w is None:
            # 介入#88: 橋・海底ケーブルでつながる島の分は、県の需要 × 人口の割合(#65 のときは dist の配り方のまま)
            parts = {p: (island_demand.split_pref(p, gwh_of[p], _national.get(p, 0.0), bs,
                                                  lambda b: _bus_lonlat(net, b)) if p else parts[p])
                     for p, bs in by_pref.items()}
            gwh_of = {p: sum(g for _n, g, _b in ps) for p, ps in parts.items()}
        tg = sum(gwh_of.values())
        zl = {}
        for pref, ps in parts.items():
            for name, gwh, buses in ps:
                t_part = target * (gwh / tg)
                _spread(buses, t_part, pref)
                if name is not None:
                    w = sum(map(_vweight, buses)) / (sum(map(_vweight, by_pref[pref])) or 1.0)
                    islands.append({"name": name, "pref": pref, "zone": zone, "n_bus": len(buses),
                                    "target_mw": round(t_part, 1), "even_mw": round(even[pref] * w, 1)})
            zl[str(pref)] = {"n_bus": len(by_pref[pref]),
                             "gwh": round(gwh_of[pref], 1),
                             "target_mw": round(target * (gwh_of[pref] / tg), 1)}
        ledger["zones"][zone] = zl
    if ledger is not None:
        net._pref_demand_ledger = ledger
    if by_capacity and pref_gwh is not None:
        led = net._substation_demand_ledger
        led.update(feeder_mw=round(led["feeder_mw"], 1), customer_mw=round(led["customer_mw"], 1))
        print(f"  介入#93 需要の配り方: 配電用変圧器の容量で {led['n_feeder_bus']} 母線 {led['feeder_mw']:,.0f} MW・"
              f"特別高圧の需要家 {led['n_customer_bus']} 母線 {led['customer_mw']:,.0f} MW"
              + (f"・電圧の重みのまま {len(led['by_voltage_weight'])} 区画 "
                 f"{sum(r['mw'] for r in led['by_voltage_weight']):,.0f} MW" if led["by_voltage_weight"] else ""))
    if islands:
        net._island_demand_ledger = islands
        print(f"  介入#88 離島の需要を人口の割合に: {len(islands)} 島 {sum(r['even_mw'] for r in islands):,.0f} → "
              f"{sum(r['target_mw'] for r in islands):,.0f} MW")
    return total


# ──────────────────────────────────────────────────────────────────────────
#  Per-component slack + balance, then solve
# ──────────────────────────────────────────────────────────────────────────
def add_per_component_slacks(net):
    """Every connected component (over in-service lines+trafos) needs a slack.
    Prefer the bus carrying the largest generator; else the highest-kv,
    highest-degree substation. Returns (n_components, n_slack, n_synth_slack)."""
    g = nx.Graph()
    # 非通電バス(介入#43b の縮約で in_service=False にした低圧成分)は成分に数えない
    # (数えると 1 バス 1 合成スラックが立ち、件数だけ膨らむ。解には影響しない)
    g.add_nodes_from(net.bus.index[net.bus["in_service"]])
    for _, r in net.line.iterrows():
        if r["in_service"]:
            g.add_edge(int(r["from_bus"]), int(r["to_bus"]))
    for _, r in net.trafo.iterrows():
        if r["in_service"]:
            g.add_edge(int(r["hv_bus"]), int(r["lv_bus"]))
    gen_bus = set(net.gen["bus"].tolist())
    gen_cap = net.gen.groupby("bus")["max_p_mw"].sum().to_dict()
    deg = dict(g.degree())
    n_slack = n_synth = 0
    comps = list(nx.connected_components(g))
    for comp in comps:
        gens_here = [b for b in comp if b in gen_bus]
        if gens_here:
            slack = max(gens_here, key=lambda b: gen_cap.get(b, 0))
        else:
            # synthetic slack: a real substation, highest kv then highest degree
            subs = [b for b in comp if net.bus.at[b, "type"] != "n"] or list(comp)
            slack = max(subs, key=lambda b: (float(net.bus.at[b, "vn_kv"]),
                                             deg.get(b, 0)))
            n_synth += 1
        pp.create_ext_grid(net, bus=int(slack), vm_pu=1.0,
                           name=f"slack_{slack}")
        n_slack += 1
    return len(comps), n_slack, n_synth


def bus_component_index(net):
    """通電している線・変圧器でつながる成分の番号(0 = バスの数が最大の成分)をバスごとに返す。"""
    g = nx.Graph()
    g.add_nodes_from(net.bus.index[net.bus["in_service"]])
    for fb, tb, on in zip(net.line.from_bus, net.line.to_bus, net.line.in_service):
        if on:
            g.add_edge(int(fb), int(tb))
    for hb, lb, on in zip(net.trafo.hv_bus, net.trafo.lv_bus, net.trafo.in_service):
        if on:
            g.add_edge(int(hb), int(lb))
    comps = sorted(nx.connected_components(g), key=lambda c: (-len(c), min(c)))
    return {int(b): i for i, c in enumerate(comps) for b in c}


def balance_by_zone(net, cfg, use_zone_src=False, connected=False):
    """Scale each zone's generation toward its load so the slacks don't carry
    the whole region (keeps the AC solution physical). ext_grid absorbs residual.

    use_zone_src: **介入#26**。発電機の計上エリアを、バスの座標 zone ではなく
    `attach_generators` が operator タグから引いた `zone_src` 列で決める。
    嶺南原発群(大飯4,494MW/高浜3,392MW)は立地=福井県(hokuriku)だが関西電力の電源で、
    座標 zone のままだと hokuriku の容量として数えられ scale=0.20 で**出力が1/3**になる
    (`docs/reports/zone_attribution_dispatch_2026-08-10.md`)。
    `capacity_bridge` が UC 経路向けに同じ上書きを既に行っており(その docstring に
    嶺南の事情が明記されている)、こちらは銘板経路をそれに揃えるもの。
    **需要側の bus.zone は動かさない**（capacity_bridge の設計意図どおり）。

    connected: **介入#54**(2026-10-26・issue #99)。出力の目標を「その発電機と同じ連結成分にある、
    同じエリアの(通電している)負荷」にし、予備率を出力に乗せない。False(旧挙動)は目標を
    「エリアの負荷全体 × (1 + reserve_margin)」にしていたので、予備率 5% 分と、主成分から届かない
    孤立片の負荷(孤立片ごとの合成スラックが別に賄う)が二重に出力へ乗り、西では主成分の 1 個の
    スラック(中部)が 6.2 GW を吸っていた(`docs/reports/west_slack_surplus_2026-10-26.md`)。
    予備率は OCCTO の公表(エリア需要・供給力・予備力)と同じく供給力(Pmax)の余裕であって出力ではない。
    残る損失は `spread_slack` が発電機へ配る。
    """
    comp = bus_component_index(net) if connected else None

    def key(bus, z):
        return (comp.get(bus, -1), z) if connected else z

    load_by_zone = defaultdict(float)
    for _, r in net.load.iterrows():
        if connected and not r["in_service"]:
            continue
        b = int(r["bus"])
        load_by_zone[key(b, net.bus.at[b, "zone"])] += float(r["p_mw"])
    has_src = use_zone_src and "zone_src" in net.gen.columns
    gens_by_zone = defaultdict(list)
    for gi, r in net.gen.iterrows():
        z = net.bus.at[int(r["bus"]), "zone"]
        if has_src:
            src = r.get("zone_src")
            if isinstance(src, str) and src:
                z = src
        gens_by_zone[key(int(r["bus"]), z)].append(gi)
    reserve = 1.0 if connected else 1.0 + cfg.get("reserve_margin", 0.05)
    for z, gis in gens_by_zone.items():
        cap = sum(float(net.gen.at[gi, "max_p_mw"]) for gi in gis)
        if cap <= 0:
            continue
        target = load_by_zone.get(z, 0.0) * reserve
        scale = min(target / cap, 1.0)
        for gi in gis:
            net.gen.at[gi, "p_mw"] = float(net.gen.at[gi, "max_p_mw"]) * scale


def spread_slack(net, solved, resolve, iters=4, tol_mw=5.0):
    """**介入#54②**(2026-10-26・issue #99): 最大の連結成分のスラックに残った有効電力
    (`balance_by_zone(connected=True)` のあとは、ほぼ損失)を、同じ成分の発電機へ出力比で配り直して
    解き直す(上限 Pmax)。参加係数を出力比にした分散スラックと同じ形。スラックのバスは位相の基準として
    1 個のまま(スラックを複数置くと、スラックどうしの間に架空の潮流が生じる)。

    net は solved を解く前のネット(solved はその写しを解いたもの)。resolve(net) は
    (解いたネット, 収束したか) を返す。途中で解けなくなったら、配る前の solved を返す。
    返り値は (解いたネット, 帳簿)。
    """
    comp = bus_component_index(net)
    main = [i for i in net.ext_grid.index if comp.get(int(net.ext_grid.at[i, "bus"])) == 0]
    if not main:
        return solved, {"applied": False, "reason": "最大の成分にスラックが無い"}
    e = main[0]
    gis = [g for g in net.gen.index
           if net.gen.at[g, "in_service"] and comp.get(int(net.gen.at[g, "bus"])) == 0]
    p0 = float(solved.res_ext_grid.at[e, "p_mw"])
    work, cur = copy.deepcopy(net), solved
    for it in range(iters):
        p = float(cur.res_ext_grid.at[e, "p_mw"])
        tot = float(work.gen.loc[gis, "p_mw"].sum())
        if abs(p) < tol_mw or tot <= 0:
            break
        work.gen.loc[gis, "p_mw"] = (work.gen.loc[gis, "p_mw"] * (1.0 + p / tot)).clip(
            upper=work.gen.loc[gis, "max_p_mw"])
        nxt, ok = resolve(work)
        if not ok:
            return solved, {"applied": False, "reason": f"配り直しの {it + 1} 回目で解けない",
                            "slack_before_mw": round(p0, 1)}
        cur = nxt
    p1 = float(cur.res_ext_grid.at[e, "p_mw"])
    return cur, {"applied": True, "slack": str(net.ext_grid.at[e, "name"]), "n_gen": len(gis),
                 "slack_before_mw": round(p0, 1), "slack_after_mw": round(p1, 1),
                 "spread_mw": round(p0 - p1, 1)}


def _spread(net_solved, mode, res):
    """`spread_slack` を run_powerflow で回し、配り終えた解の統計(損失・vm・負荷率)で res を上書きする。"""
    last = {}

    def resolve(nt):
        r = run_powerflow(nt, mode)
        last.clear()
        last.update(r)
        return nt, bool(r.get("converged"))
    out, sp = spread_slack(net_solved, net_solved, resolve)
    if sp.get("applied") and last:
        res.update({k: v for k, v in last.items() if k != "mode"})
    res["spread"] = sp
    return out


def solve_island(net, max_ac_buses, spread=False):
    """DC always; AC with a prune ladder unless the island exceeds max_ac_buses.

    給電率ガード(ハマり⑩ 2026-07-07): pruneが網の大半を切断した残片の収束を
    「AC成功」と報告する見せかけAC解(east+territoryで served 10.8% を実測)を
    却下する。served < 95% のAC解は採用せず次の段へ。served_frac を ac に記録。

    spread: 介入#54②。解けたあと、最大の成分のスラックに残った分を発電機へ配って解き直す
    (`spread_slack`)。帳簿は dc["spread"] / ac["spread"]。"""
    net.bus["vm_pu"] = 1.0
    pre_load = float(net.load.loc[net.load.in_service, "p_mw"].sum())
    net_dc = copy.deepcopy(net)
    dc = run_powerflow(net_dc, "dc")
    if spread and dc.get("converged"):
        net_dc = _spread(net_dc, "dc", dc)
    ac = {"mode": "ac", "converged": False}
    net_ac = None
    if len(net.bus) <= max_ac_buses:
        for thr in (None, 45.0, 30.0, 20.0):
            net_ac = copy.deepcopy(net)
            if thr is not None:
                from src.powerflow.transforms import prune_dc_infeasible
                try:
                    prune_dc_infeasible(net_ac, angle_threshold=thr)
                except Exception:
                    pass
            ac = run_powerflow(net_ac, "ac")
            if ac["converged"]:
                served = (float(net_ac.res_load.p_mw.sum())
                          if len(net_ac.res_load) else 0.0)
                frac = served / pre_load if pre_load > 0 else 1.0
                ac["served_load_mw"] = round(served, 1)
                ac["served_frac"] = round(frac, 4)
                if frac >= 0.95:
                    break
                ac = {"mode": "ac", "converged": False,
                      "rejected": f"fake_ac served_frac={frac:.3f} thr={thr}"}
        if spread and ac.get("converged"):
            net_ac = _spread(net_ac, "ac", ac)
    else:
        ac["error"] = f"island too large for AC ({len(net.bus)} > {max_ac_buses}); DC only"
    return net_dc, dc, net_ac, ac


# ──────────────────────────────────────────────────────────────────────────
#  Export per-region GeoJSON slices + summary
# ──────────────────────────────────────────────────────────────────────────
def _r(x: float, nd: int) -> float:
    """丸めて -0.0 を 0.0 にそろえる。ほぼ 0 の潮流(±1e-14)は OS で符号が変わり、丸めると
    -0.0 と 0.0 に分かれて出力のバイトが変わっていた(2026-10-26、Linux と macOS の比較)。"""
    return round(x, nd) + 0.0


def _sig(obj, digits: int = 10):
    """要約の浮動小数点を有効数字 10 桁に(OS の差 1e-11 程度を消す。2026-10-26)。"""
    if isinstance(obj, float):
        return float(f"{obj:.{digits}g}") + 0.0 if math.isfinite(obj) else obj
    if isinstance(obj, dict):
        return {k: _sig(v, digits) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sig(v, digits) for v in obj]
    return obj


def _bus_lonlat(net, b):
    """(lon, lat) from pandapower 3.x GeoJSON 'geo' column; (None, None) if absent."""
    g = net.bus.at[b, "geo"] if "geo" in net.bus.columns else None
    if not g:
        return None, None
    try:
        coords = json.loads(g)["coordinates"]
        return float(coords[0]), float(coords[1])
    except (ValueError, KeyError, IndexError, TypeError):
        return None, None


def _canon_id(table, i):
    """正典の点・枝の id。正典に無いもの(介入で足したバスなど)は空。"""
    return str(table.at[i, "canon_id"]) if "canon_id" in table.columns else ""


def line_path(net, li, geom, start, end):
    """線の道筋 [[経度, 緯度], ...] を from 側から。``geom`` は build_island_net の geom_out、start・end は (経度, 緯度)。

    同じ 2 点を別の道で結ぶ線(安曇幹線の 1 号と 2 号など)があるので、枝の id で引く。両端で引くのは id の無い網のとき。
    """
    a = _k5(start[1], start[0])
    if (hit := geom.get(_canon_id(net.line, li))) is not None:
        return hit[1] if hit[0] == a else hit[1][::-1]
    return geom.get((a, _k5(end[1], end[0]))) or [list(start), list(end)]


def export_region(net, region, geom, mode, out_dir):
    buses = []
    region_bus = set()
    for b in net.bus.index:
        if not net.bus.at[b, "in_service"] or net.bus.at[b, "zone"] != region:
            continue
        x, y = _bus_lonlat(net, b)
        if x is None or (x == 0 and y == 0):
            continue
        region_bus.add(b)
        vm = float(net.res_bus.at[b, "vm_pu"]) if b in net.res_bus.index else float("nan")
        va = float(net.res_bus.at[b, "va_degree"]) if b in net.res_bus.index else float("nan")
        if not (math.isfinite(vm) and math.isfinite(va)):
            continue
        buses.append({"type": "Feature",
                      "geometry": {"type": "Point", "coordinates": [x, y]},
                      "properties": {"id": _canon_id(net.bus, b), "name": str(net.bus.at[b, "name"]),
                                     "vn_kv": round(float(net.bus.at[b, "vn_kv"]), 1),
                                     "vm_pu": _r(vm, 4), "va_deg": _r(va, 2)}})
    lines = []
    for li in net.line.index:
        if not net.line.at[li, "in_service"]:
            continue
        fb, tb = int(net.line.at[li, "from_bus"]), int(net.line.at[li, "to_bus"])
        zf, zt = net.bus.at[fb, "zone"], net.bus.at[tb, "zone"]
        if region not in (zf, zt):
            continue
        fx, fy = _bus_lonlat(net, fb); tx, ty = _bus_lonlat(net, tb)
        if fx is None or tx is None:
            continue
        load = float(net.res_line.at[li, "loading_percent"]) if li in net.res_line.index and "loading_percent" in net.res_line.columns else 0.0
        p = float(net.res_line.at[li, "p_from_mw"]) if li in net.res_line.index and "p_from_mw" in net.res_line.columns else 0.0
        load = load if math.isfinite(load) else 0.0
        p = p if math.isfinite(p) else 0.0
        coords = line_path(net, li, geom, (fx, fy), (tx, ty))
        coords = [[fx, fy]] + list(coords)[1:-1] + [[tx, ty]] if len(coords) > 2 else [[fx, fy], [tx, ty]]
        lines.append({"type": "Feature",
                      "geometry": {"type": "LineString", "coordinates": coords},
                      "properties": {"id": _canon_id(net.line, li), "name": str(net.line.at[li, "name"]),
                                     # 線の電圧(母線の vn_kv)。同じ敷地に電圧の違う母線が重なるので、
                                     # 端の座標から電圧を引くと取り違える(2026-11-15、介入#64 で 22・33 kV の
                                     # 母線が増えて表に出た。全国の概観・単線結線図はこれを先に読む)
                                     "kv": round(float(net.bus.at[fb, "vn_kv"]), 1),
                                     "loading_pct": _r(min(load, 200), 1),
                                     "p_mw": _r(p, 1),
                                     "tie": zf != zt}})
    # transformers as short links (so stepped sites don't look 'floating')
    for ti in net.trafo.index:
        if not net.trafo.at[ti, "in_service"]:
            continue
        hb, lb = int(net.trafo.at[ti, "hv_bus"]), int(net.trafo.at[ti, "lv_bus"])
        if region not in (net.bus.at[hb, "zone"], net.bus.at[lb, "zone"]):
            continue
        hx, hy = _bus_lonlat(net, hb); lx, ly = _bus_lonlat(net, lb)
        if hx is None or lx is None or (abs(hx - lx) < 1e-6 and abs(hy - ly) < 1e-6):
            continue
        ld = float(net.res_trafo.at[ti, "loading_percent"]) if ti in net.res_trafo.index and "loading_percent" in net.res_trafo.columns else 0.0
        ld = ld if math.isfinite(ld) else 0.0
        lines.append({"type": "Feature",
                      "geometry": {"type": "LineString", "coordinates": [[hx, hy], [lx, ly]]},
                      "properties": {"id": _canon_id(net.trafo, ti), "name": str(net.trafo.at[ti, "name"]),
                                     "loading_pct": _r(min(ld, 200), 1),
                                     "p_mw": 0.0, "tie": False, "trafo": True}})
    tag = mode
    json.dump({"type": "FeatureCollection", "features": buses},
              open(f"{out_dir}/{region}_{tag}_buses.geojson", "w"),
              separators=(",", ":"), allow_nan=False)
    json.dump({"type": "FeatureCollection", "features": lines},
              open(f"{out_dir}/{region}_{tag}_lines.geojson", "w"),
              separators=(",", ":"), allow_nan=False)
    # 前に別の解き方(交流・直流)で書いたファイルを残さない。西が直流でしか解けなかった頃の 12 本が、
    # 交流で解けるようになったあとも、古い網のまま残っていた(2026-08-28〜12-24)
    for other in {"ac", "dc"} - {tag}:
        for what in ("buses", "lines"):
            stale = f"{out_dir}/{region}_{other}_{what}.geojson"
            if os.path.exists(stale):
                os.remove(stale)
    return len(buses), len(lines)


def region_vm(net, region):
    idx = [b for b in net.bus.index if net.bus.at[b, "in_service"]
           and net.bus.at[b, "zone"] == region and b in net.res_bus.index]
    vm = [float(net.res_bus.at[b, "vm_pu"]) for b in idx
          if math.isfinite(float(net.res_bus.at[b, "vm_pu"]))]
    if not vm:
        return {}
    return {"vm_min": round(min(vm), 4), "vm_max": round(max(vm), 4), "n": len(vm)}


def dump_flows(net, mode):
    """解いた網の線と変圧器の潮流(検証用)。線は鍵(src/powerflow/line_keys)で引ける。

    lines: 鍵 → [from 側の有効電力 MW, 負荷率 %, from の緯度, 経度, to の緯度, 経度, kV]
    trafos: [名前, 高圧側の有効電力 MW, 負荷率 %, 高圧側の緯度, 経度]
    """
    from src.powerflow.line_keys import line_keys

    def ll(b):
        try:
            lon, lat = json.loads(net.bus.at[int(b), "geo"])["coordinates"][:2]
            return round(float(lat), 5), round(float(lon), 5)
        except Exception:  # noqa: BLE001
            return None, None

    keys = line_keys(net)
    lines = {}
    for li, k in keys.items():
        if not k or li not in net.res_line.index:
            continue
        p, ld = net.res_line.at[li, "p_from_mw"], net.res_line.at[li, "loading_percent"]
        if p != p:      # NaN(非通電)
            continue
        fb, tb = int(net.line.at[li, "from_bus"]), int(net.line.at[li, "to_bus"])
        lines[k] = [round(float(p), 2), round(float(ld), 1), *ll(fb), *ll(tb),
                    float(net.bus.at[fb, "vn_kv"])]
    trafos = []
    for ti in net.trafo.index:
        if ti not in net.res_trafo.index:
            continue
        p, ld = net.res_trafo.at[ti, "p_hv_mw"], net.res_trafo.at[ti, "loading_percent"]
        if p != p:
            continue
        trafos.append([str(net.trafo.at[ti, "name"]), round(float(p), 2), round(float(ld), 1),
                       *ll(net.trafo.at[ti, "hv_bus"])])
    return {"mode": mode, "lines": lines, "trafos": trafos}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--islands", nargs="*", default=None)
    ap.add_argument("--output-dir", default=OUT_DEFAULT)
    ap.add_argument("--max-ac-buses", type=int, default=7000,
                    help="skip AC attempt for islands larger than this (DC only). "
                         "既定7000: east(6205バス)は全規模ACが収束する実績"
                         "(2026-07-04, v4銘板入り・vm 0.83-1.02pu)。west(10193)は"
                         "AC『収束』が fragmentation による見せかけと確定済みのため"
                         "(docs/WEST_AC_ANALYSIS.md)意図的に閾値の外=誠実にDC")
    ap.add_argument("--gen-attach", choices=ATTACH_MODES, default=None,
                    help="発電機の繋ぎ先の選び方(**介入#24**)。**既定 cap**"
                         "(2026-08-09 既定ON化)=バスに集まる枝の合計容量がその発電所の"
                         "出力以上になる最寄りのバスへ。旧既定 nearest は最寄りの変電所"
                         "バスで、66kV変電所が桁違いに多いため east は発電容量の"
                         "53.2%%(99GW)が66kVバスに載り姉崎火力3,600MWまで66kV接続だった。"
                         "kvfit=出力を1回線で運べる階級以上の最寄り、site=同一サイトの"
                         "最高電圧。判定基準はモデル自身の導体定数だけから作る。"
                         "評価=docs/reports/repair_search_2026-08-09.md・判断="
                         "repair_adoption_decision_2026-08-09.md。"
                         "**無効化=--gen-attach nearest**")
    ap.add_argument("--sourced-capacity", action=argparse.BooleanOptionalAction,
                    default=USE_SOURCED_CAPACITY,
                    help="出典付き容量(D層 docs/data/plants_all.geojson の "
                         "`capacity_mw_sourced`)を OSM 生値・既定値より優先する(**既定ON**)。"
                         "2026-08-09 の監査で「出典DBの値が潮流/CIM に届いていない」"
                         "穴が見つかったのを塞ぐもの。R層は書き換えず読む側がD層を引く。"
                         "実測 350/350 一致・west 247件110GW / east 62件87GW。"
                         "出典値 0(大間原発=運転開始未定 等)は 0 のまま尊重する。"
                         "無効化=--no-sourced-capacity")
    ap.add_argument("--gen-zone-by-operator", action=argparse.BooleanOptionalAction,
                    default=GEN_ZONE_BY_OPERATOR,
                    help="発電機の計上エリアを operator タグで決める(**介入#26**・"
                         "**既定ON**/2026-08-10)。"
                         "既定はバスの座標zoneなので、嶺南原発群(大飯4,494MW/高浜3,392MW)は"
                         "立地=福井(hokuriku)として数えられ scale=0.20 で**出力が1/3**になる。"
                         "表は src/uc/scenario.OPERATOR_REGION(既存の単一出典)。"
                         "需要側の bus.zone は動かさない。"
                         "評価=docs/reports/zone_attribution_dispatch_2026-08-10.md。"
                         "**無効化=--no-gen-zone-by-operator**")
    ap.add_argument("--connected-dispatch", action=argparse.BooleanOptionalAction,
                    default=CONNECTED_DISPATCH,
                    help="**介入#54**(2026-10-26・issue #99・既定ON): 出力の目標を同じ成分・同じ"
                         "エリアの負荷にし予備率を乗せない+解いたあと最大の成分のスラックに残った"
                         "損失を発電機へ出力比で配る。旧挙動は西の主成分のスラックが 6.2 GW を吸っていた。"
                         "評価=docs/reports/west_slack_surplus_2026-10-26.md。"
                         "**無効化=--no-connected-dispatch**")
    ap.add_argument("--split-154", action=argparse.BooleanOptionalAction,
                    default=SPLIT_154_DEFAULT,
                    help="**介入#56**(2026-10-29・既定OFF): 154 kV 級の網を降圧点(275 kV 以上→154 kV 級の"
                         "変圧器)ごとに分け、境の線を常時開放とみなす(開閉器の実データではなく推定)。"
                         "評価=docs/reports/attach_split_2026-10-29.md。環境変数 AJG_SPLIT_154=1 でも有効")
    ap.add_argument("--plant-connections", action=argparse.BooleanOptionalAction,
                    default=PLANT_CONNECTIONS,
                    help="**介入#55**(2026-10-28・既定ON): 公表の接続で電圧が分かる大型機"
                         "(config/plant_connections.yaml)は、その電圧のバス(公表の相手→最寄り)へ繋ぐ。"
                         "評価=docs/reports/plant_connections_2026-10-28.md。"
                         "**無効化=--no-plant-connections**")
    ap.add_argument("--plant-terminals", action=argparse.BooleanOptionalAction,
                    default=terminals_enabled(),
                    help="**介入#83**(2026-12-23・既定ON): 線が発電所の構内に着いている機と、構内に変電所が"
                         "ある機(正典の節点の plants)は、その点へ繋ぐ。"
                         "**無効化=--no-plant-terminals**(環境変数 AJG_PLANT_TERMINALS=0)")
    ap.add_argument("--plant-home", action=argparse.BooleanOptionalAction,
                    default=plant_home_enabled(),
                    help="**介入#84**(2026-12-23・既定ON): 発電所を 1 つの同期島に 1 回だけ繋ぐ(東西の境の写しと、"
                         "同じ敷地の 2 つ目の地物を除く)。**無効化=--no-plant-home**(環境変数 AJG_PLANT_HOME=0)")
    ap.add_argument("--default-cap", nargs="*", metavar="FUEL=MW", default=None,
                    help="燃料別の既定容量を上書き(**介入#25**)。`capacity_mw` が無い"
                         "発電所はこの値で埋まる=**出典のない合成容量**。既定は "
                         "solar=10.0 だが OSM 実容量の中央値は 0.10MW で 100倍の水増し"
                         "(太陽光180GW=実績ピークの318%%)。`balance_by_zone` は容量比例で"
                         "配分するので、この既定値が**そのままゾーン内の空間配分**になる。"
                         "例: --default-cap solar=0.10。評価="
                         "docs/reports/repair_search_2026-08-09.md。無効化=本引数を省略")
    ap.add_argument("--pref-demand", action=argparse.BooleanOptionalAction,
                    default=True,
                    help="需要空間配分の細分化: zone内を県別実需要シェア"
                         "(電力調査統計FY2024・出典付き)で配ってから電圧重み。"
                         "既定ON(2026-07-10 介入#19既定化)。--no-pref-demand="
                         "従来のzone一様(回帰比較用)。"
                         "A案(territory=True)とセットで需要地理が閉じる "
                         "(docs/reports/a_plan_east_ac_regression_2026-07-08.md)")
    ap.add_argument("--reactive-comp", nargs="?", type=float, const=-1.0,
                    default=-1.0, metavar="FACTOR",
                    help="負荷バスに容量性シャント(コンデンサバンク)を付与し無効"
                         "電力を局所供給(実配電用変電所のコンデンサをモデル化)。"
                         "FACTOR=局所供給率(省略時=config)。"
                         "既定ON(2026-07-10 介入#20既定化)。east full ACの"
                         "非収束(電圧崩壊)を解消 "
                         "(docs/reports/east_network_reactive_2026-07-09.md)")
    ap.add_argument("--pop-tilt",
                    action=argparse.BooleanOptionalAction, default=False,
                    help="介入#40 県内按分の人口メッシュ傾斜・既定OFF"
                         "(2026-08-30)。e-Stat 1km国勢調査メッシュのVoronoi"
                         "集計で電圧重みを傾斜(bounded tilt)。"
                         "--no-pop-tilt=従来一様(回帰比較用)")
    ap.add_argument("--dist-load-share",
                    action=argparse.BooleanOptionalAction,
                    default=os.environ.get("AJG_DIST_LOAD_SHARE", "0") == "1",
                    help="介入#65 県内の需要の配り方を ajg-dist の配電の需要の割合にする・既定OFF"
                         "(2026-11-17)。置き場は AJG_DIST_ROOT・AJG_DIST_STORE。"
                         "環境変数 AJG_DIST_LOAD_SHARE=1 でも入る")
    ap.add_argument("--dist-radius-km", type=float, default=20.0,
                    help="介入#65 起点の需要をならす半径(km、既定 20)")
    ap.add_argument("--freq-fix-reattr",
                    action=argparse.BooleanOptionalAction, default=None,
                    help="介入#38 県の周波数で決める跨ぎ再属性。周波数が県内で一意な県"
                         "(関東+山梨=50Hz、愛知以西+北陸=60Hz)にある点を県の側の島へ移す。"
                         "2026-12-23 に退役し、既定では使わない(所属は介入#66・#67 で地物ごとに"
                         "決まる)。--freq-fix-reattr で使う(回帰比較用)")
    ap.add_argument("--provisional-infeed",
                    action=argparse.BooleanOptionalAction, default=True,
                    help="介入#37 都心給電の必然接続(仮)。上位変圧器を持たない"
                         "負荷クラスタ(≥100MW)へ最近傍≥275kVから(仮)変圧器を"
                         "張る。名前に(仮)・実経路未確認を明記・全件台帳。"
                         "既定ON(オーナー承認 2026-08-30「仮が事実でないかも"
                         "しれないなら、それを明記しておけば正典として良い」)。"
                         "--no-provisional-infeed=従来(回帰比較用)")
    ap.add_argument("--no-reactive-comp", action="store_const", const=None,
                    dest="reactive_comp",
                    help="無効電力補償を無効化(従来挙動・回帰比較用)")
    ap.add_argument("--dedup-nodes", action=argparse.BooleanOptionalAction,
                    default=True,
                    help="bbox重なりの二重抽出を除去(B案): 重複ノード(同一座標+kv)を"
                         "1バスへ+重複エッジ(同一バス対+同一経路)を1本へ(parはmax保存)。"
                         "除去であって接続追加でない。既定ON(2026-07-10 介入#21既定化)。"
                         "--no-dedup-nodes=従来挙動(回帰比較用)。west断片化2531→544成分・"
                         "線の二重計上を是正 "
                         "(docs/reports/west_fragmentation_rootcause_2026-07-09.md)")
    ap.add_argument("--point-demand", action=argparse.BooleanOptionalAction,
                    default=True,
                    help="介入#30 L_DB地点需要ピン留め: 観測地点(変圧器バンク潮流実績の"
                         "需要ビュー・src/powerflow/point_demand)の年平均MWをバスに"
                         "ピン留めし、zone残余を従来配分(アンカー不変)。"
                         "**既定ON(2026-08-17 オーナー承認)**。マッチャー第2ラウンドで"
                         "カバレッジMW比68%%(30バス)・再A/Bで害なし+沖縄微改善"
                         "(point_demand_ab_round2_2026-08-17.json)。"
                         "無効化=--no-point-demand")
    ap.add_argument("--synthetic-ties-live", action=argparse.BooleanOptionalAction,
                    default=False,
                    help="介入#31(2026-08-17 オーナー承認・既定=非通電): 合成連系タイ"
                         "(OCCTO直線タイ7本)とDC連系枝(阿南紀北)を in_service=False で"
                         "建てる。実連系線の実線形と二重計上(kv=0が500kV継承の低Z並列路)"
                         "だったため。A/B=tie_duplication_ab_2026-08-17.json(観測整合は"
                         "不変・潮流は実線へ転流)。東北東京のみ切れ端未縫合のため通電維持"
                         "(KEEP_LIVE_TIES)。本引数=Trueで従来挙動(回帰比較用)")
    ap.add_argument("--btb-split", action=argparse.BooleanOptionalAction,
                    default=True,
                    help="介入#32(2026-08-19・既定ON): 南福光BTBのAC素通し切断。"
                         "中部北陸間はBTB(非同期)連系で交流直通は実在しないが、"
                         "モデルは南福光連系所バスで越美幹線(中部)と加賀福光線・"
                         "能越幹線(北陸)が合流しAC素通し(実績断面575MW・UC断面"
                         "1,210MW vs 運用容量中央値300MW)だった。バスを両側に分割"
                         "する。無効化=--no-btb-split(回帰比較用)")
    ap.add_argument("--cap-calib", action=argparse.BooleanOptionalAction, default=None,
                    help="介入#45 線路容量の運用容量較正: config/line_capacity_calibration.yaml"
                         "(各社公表の運用容量÷理論容量の比・エリア×階級・生値なし)を線路の "
                         "max_i_ka に乗じる。既定=CAP_CALIB_DEFAULT(False・2026-09-02 全国化で"
                         "一致度判定を満たさず)。環境変数 AGJ_CAP_CALIB=1/0 でも指定可")
    ap.add_argument("--dump-flows", action="store_true",
                    help="線(鍵つき)と変圧器ごとの潮流を <output-dir>/flows.json に書く。介入の前後を"
                         "観測と比べる検証用(scripts/validate_intervention_flows.py)")
    ap.add_argument("--pair-capacity", action=argparse.BooleanOptionalAction, default=None,
                    help="介入#50 銘板の無い変圧器の容量を、電圧の組ごとの公表容量の中央値で決める"
                         "(config/transformer_capacity_by_pair.json)。既定=PAIR_CAPACITY_DEFAULT(True)。"
                         "環境変数 AGJ_PAIR_CAPACITY=1/0 でも指定可。direct は 2026-12-24 より前の範囲"
                         "(公表・観測の組で張った変圧器だけ)")
    ap.add_argument("--published-trafos", action=argparse.BooleanOptionalAction, default=None,
                    help="介入#49 各社の空容量・予想潮流一覧の変圧器の組を観測より先に張る。入力="
                         "data/reference/published_transformer_pairs.json。既定=PUBLISHED_TRAFOS_DEFAULT(True)。"
                         "環境変数 AGJ_PUBLISHED_TRAFOS=1/0 でも指定可")
    ap.add_argument("--observed-trafos", action=argparse.BooleanOptionalAction, default=None,
                    help="介入#48 変電所内の変圧器を OSM で観測した電圧の組で結ぶ(残りの階級は梯子)。"
                         "入力=data/stations/observed_transformer_pairs.json。既定=OBSERVED_TRAFOS_DEFAULT"
                         "(True・2026-10-08)。無効化=--no-observed-trafos。環境変数 AGJ_OBSERVED_TRAFOS=1/0 でも指定可")
    ap.add_argument("--site-trafos", action=argparse.BooleanOptionalAction,
                    default=False,
                    help="介入#22 サイト内変圧器リンク: 同名変電所(正規化名一致+"
                         "0.6km以内)の異電圧階級を変圧器で連結。従来は同一座標(≈1m)"
                         "のみで同一サイトの階級ヤードが未連結だった(東京城南チェーン"
                         "低電圧・west T-gapの主因)。既定OFF(正典比較性)")
    ap.add_argument("--deenergize-unbuilt", action=argparse.BooleanOptionalAction,
                    default=DEENERGIZE_UNBUILT_DEFAULT,
                    help="介入#23 供用していない線の正直化: 建設中・計画・廃止の線"
                         "(data/reference/not_in_service_lines.json・出典必須)を"
                         "in_service=Falseで建てる。初例=大間幹線(運転開始未定)。"
                         "2026-10-21 から既定ON(--no-deenergize-unbuilt で旧挙動)")
    ap.add_argument("--junction-cuts", action=argparse.BooleanOptionalAction, default=None,
                    help="介入#57 変電所でない点(線の交差・併架の鉄塔)に変圧器を張らない。既定=JUNCTION_CUTS_DEFAULT"
                         "(全部の点)。環境変数 AJG_JUNCTION_CUTS=1/ledger/0 でも指定可(ledger=写真で確かめた台帳 "
                         "data/reference/junction_misconnects.json の点だけ)")
    ap.add_argument("--implicit-stepdown", action=argparse.BooleanOptionalAction,
                    default=IMPLICIT_STEPDOWN_DEFAULT,
                    help="介入#43a 異階級直結線の暗黙降圧(2026-09-02): 線 kv の端点に同階級"
                         "ノードが無く別階級バスへ直結している箇所へ kv_L バス+変圧器を挿入"
                         "(存在は電気的必然・容量は銘板 or @推定)。無効化=--no-implicit-stepdown")
    ap.add_argument("--lv-aggregate", type=float, default=LV_AGGREGATE_DEFAULT_KM,
                    metavar="R_KM",
                    help="介入#43b 降圧点無し66/77kV網の帳簿付き縮約(2026-09-02): 変圧器も"
                         "(仮)給電も電源も無い低圧成分の負荷を最近傍(≤R km)の≥110kVバスへ移し"
                         "成分を非通電化。0=無効")
    args = ap.parse_args()
    os.makedirs(args.output_dir, exist_ok=True)
    for spec in (args.default_cap or []):
        fuel, _, val = spec.partition("=")
        if not _ or not fuel:
            raise SystemExit(f"--default-cap は FUEL=MW 形式: {spec!r}")
        old = _DEFAULT_CAP.get(fuel, _CAP_FALLBACK)
        _DEFAULT_CAP[fuel] = float(val)
        # 介入#25 の帳簿: 既定値を動かしたら必ず出す（合成容量の量が変わる）
        print(f"  介入#25 default-cap: {fuel} {old} → {float(val)} MW")

    with open(BUILT, encoding="utf-8") as f:
        db = json.load(f)
    nodes, edges = db["nodes"], db["edges"]
    cfg = load_demand_config()
    pref_gwh = None
    if args.pref_demand:
        from src.powerflow.pref_demand import pref_zone_gwh
        pref_gwh, pw_ledger = pref_zone_gwh(nodes,
                                            freq_fix=args.freq_fix_reattr)
        print(f"県別需要重み: {pw_ledger['title']} "
              f"({pw_ledger['n_pref_weighted']}県, split={list(pw_ledger['split_prefs'])})")

    targets = args.islands or ["hokkaido", "east", "west", "okinawa"]
    summary = {"_meta": {"source": "docs/data/built/all.json",
                         "n_nodes": len(nodes), "n_edges": len(edges),
                         "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
                         "scale": "full (no voltage-class reduction)"},
               "islands": {}, "regions": {}}

    flow_dump = {}
    for island in targets:
        t0 = time.time()
        freq = ISLAND_FREQ[island]
        geom = {}
        net, bus_of, bstats = build_island_net(
            island, nodes, edges, freq, geom, dedup_nodes=args.dedup_nodes,
            site_trafos=args.site_trafos,
            deenergize_unbuilt=args.deenergize_unbuilt,
            synthetic_ties_live=args.synthetic_ties_live,
            btb_split=args.btb_split, freq_fix=args.freq_fix_reattr,
            implicit_stepdown=args.implicit_stepdown, cap_calib=args.cap_calib,
            observed_trafos=args.observed_trafos, published_trafos=args.published_trafos,
            pair_capacity=args.pair_capacity, junction_cuts=args.junction_cuts)
        if bstats.get("cap_calib"):
            from src.powerflow.line_capacity import describe as _cap_describe
            print("  " + _cap_describe(bstats.get("cap_calib_ledger") or {}))
        if bstats.get("n_implicit_stepdown"):
            print(f"  介入#43a implicit-stepdown: {bstats['n_implicit_stepdown']}サイトに"
                  f"暗黙降圧変圧器(銘板"
                  f"{sum(1 for r in bstats['implicit_stepdown_ledger'] if r['capacity']=='nameplate')}"
                  f"/推定{sum(1 for r in bstats['implicit_stepdown_ledger'] if r['capacity']!='nameplate')})")
        if bstats.get("n_tie_nis"):
            # 介入#31 の帳簿: 何本の合成タイ/DC枝を非通電化したかを必ず出す
            print(f"  介入#31 synthetic-ties: {bstats['n_tie_nis']}本を非通電で建てた"
                  f"(通電維持={sorted(KEEP_LIVE_TIES)})")
        if bstats.get("n_btb_split"):
            # 介入#32 の帳簿: BTB切断で付け替えた枝数を必ず出す
            print(f"  介入#32 btb-split: 南福光BTBを分割"
                  f"(中部側へ{bstats['n_btb_split']}本付け替え)")
        if args.site_trafos or args.deenergize_unbuilt:
            print(f"  介入#22/#23: site_trafo={bstats['n_site_trafo']} "
                  f"deenergized={bstats['n_deenergized']}")
        gstats = attach_generators(net, bus_of, nodes, island,
                                   attach_mode=(args.gen_attach or
                                                attach_default_for(island)),
                                   stats=True,
                                   use_sourced=args.sourced_capacity,
                                   plant_ledger=(load_plant_connections()
                                                 if args.plant_connections else None),
                                   plant_terminals=args.plant_terminals,
                                   plant_home=args.plant_home)
        n_gen = gstats["n_gen"]
        split_ledger = model_split_154(net, enabled=args.split_154)   # 介入#56(既定 OFF)
        if gstats.get("n_sourced_cap"):
            print(f"  出典付き容量: {gstats['n_sourced_cap']:,}件 / "
                  f"{gstats['sourced_cap_mw']:,.0f}MW を出典値で置換")
        if args.gen_attach != "nearest":
            # 介入#24 の帳簿: 何機・何MW を最寄り以外へ繋いだかを必ず出す（既定でも出す）
            print(f"  介入#24 gen-attach={args.gen_attach}: 繋ぎ替え "
                  f"{gstats['n_moved']:,}機/{gstats['moved_mw']:,.0f}MW "
                  f"110kV以下に載る容量 {gstats['share_at_or_below_110kv']:.1%}")
        pinned = None
        if args.point_demand:
            from src.powerflow.point_demand import load_point_demand, match_buses
            pinned, pd_ledger = match_buses(net, load_point_demand())
            # 介入#30 の帳簿: 何地点・何MWをピン留めしたかを必ず出す
            print(f"  介入#30 point-demand: ピン留め {pd_ledger['n_pinned_buses']}バス"
                  f"/{pd_ledger['pinned_mw']}MW (未突合{pd_ledger['n_unmatched']}地点)")
        total_load = allocate_loads(net, cfg, pref_gwh=pref_gwh,
                                    point_demand=pinned,
                                    pop_tilt=args.pop_tilt,
                                    dist_share=({"radius_km": args.dist_radius_km}
                                                if args.dist_load_share else None))
        if args.reactive_comp is not None:
            from src.powerflow.compensation import add_reactive_compensation
            rfac = (cfg.get("reactive_compensation_factor", 0.6)
                    if args.reactive_comp == -1.0 else args.reactive_comp)
            n_shunt = add_reactive_compensation(net, factor=rfac)
            print(f"  reactive-comp: factor={rfac} shunt={n_shunt}")
        infeed_ledger = []          # 介入#37 台帳(JSONへ保存)
        if args.provisional_infeed:
            from src.powerflow.compensation import add_provisional_infeed
            infeed_ledger = add_provisional_infeed(net)
            if infeed_ledger:
                print(f"  介入#37 (仮)都心給電: {len(infeed_ledger)}件 "
                      f"計{sum(l['load_mw'] for l in infeed_ledger):,.0f}MW"
                      f"の孤立負荷クラスタへ(仮)変圧器(実経路未確認・全件台帳)")
        lv_agg_ledger = None          # 介入#43b 台帳(JSONへ保存)
        if args.lv_aggregate and args.lv_aggregate > 0:
            from src.powerflow.stepdown_gap import aggregate_lv_islands
            lv_agg_ledger = aggregate_lv_islands(net, r_max_km=args.lv_aggregate)
            print(f"  介入#43b lv-aggregate(R≤{args.lv_aggregate}km): "
                  f"{lv_agg_ledger['n_aggregated']}成分/{lv_agg_ledger['aggregated_mw']:,.0f}MW を"
                  f"上位バスへ集約・未給電網 {lv_agg_ledger['n_unserved']}成分/"
                  f"{lv_agg_ledger['unserved_mw']:,.0f}MW(帳簿)")
        n_comp, n_slack, n_synth = add_per_component_slacks(net)
        balance_by_zone(net, cfg, use_zone_src=args.gen_zone_by_operator,
                        connected=args.connected_dispatch)
        if args.gen_zone_by_operator and "zone_src" in net.gen.columns:
            n_ov = int((net.gen["zone_src"].notna()
                        & (net.gen["zone_src"] != net.gen["bus"].map(net.bus["zone"]))).sum())
            mw_ov = float(net.gen.loc[
                net.gen["zone_src"].notna()
                & (net.gen["zone_src"] != net.gen["bus"].map(net.bus["zone"])),
                "max_p_mw"].sum())
            print(f"  介入#26 gen-zone-by-operator: 計上エリアを変えた "
                  f"{n_ov:,}機 / {mw_ov:,.0f}MW")
        net_dc, dc, net_ac, ac = solve_island(net, args.max_ac_buses,
                                              spread=args.connected_dispatch)
        for tag, r in (("dc", dc), ("ac", ac)):
            sp = r.get("spread")
            if sp:
                print(f"  介入#54 spread-slack({tag}): {sp.get('slack')} "
                      f"{sp.get('slack_before_mw')}→{sp.get('slack_after_mw')} MW"
                      + ("" if sp.get("applied") else f" 適用せず({sp.get('reason')})"))
        net_used = net_ac if ac.get("converged") else net_dc
        mode = "ac" if ac.get("converged") else "dc"
        if args.dump_flows:
            flow_dump[island] = dump_flows(net_used, mode)

        regions = sorted({r for r, (isl, _f) in ISLAND_OF.items() if isl == island})
        for region in regions:
            nb, nl = export_region(net_used, region, geom, mode, args.output_dir)
            vm = region_vm(net_used, region)
            summary["regions"][region] = {
                "island": island, "solved_mode": mode,
                "ac_converged": bool(ac.get("converged")),
                "dc_converged": bool(dc.get("converged")),
                "vm_min": vm.get("vm_min"), "vm_max": vm.get("vm_max"),
                "n_buses": vm.get("n"), "n_buses_exported": nb, "n_lines_exported": nl,
            }
        # 介入#48 の帳簿: 結び直す(した)変電所の変圧器の潮流(介入 OFF でも候補として記録)
        res_t = getattr(net_used, "res_trafo", None)
        for r in bstats.get("observed_trafos") or []:
            r["result"] = [{"name": str(net_used.trafo.at[t, "name"]),
                            "p_hv_mw": round(float(res_t.at[t, "p_hv_mw"]), 1),
                            "loading_pct": round(float(res_t.at[t, "loading_percent"]), 1)}
                           for t in r.pop("trafo_idx", [])
                           if res_t is not None and t in res_t.index
                           and res_t.at[t, "p_hv_mw"] == res_t.at[t, "p_hv_mw"]]
        summary["islands"][island] = {
            "frequency_hz": freq, **bstats, "n_gen": n_gen,
            "plant_connections": gstats.get("plant_ledger"),   # 介入#55 台帳
            "plant_terminals": gstats.get("plant_terminals"),  # 介入#83 の帳簿
            "plant_home": gstats.get("plant_home"),            # 介入#84 の帳簿
            "no_load_sites": getattr(net, "_no_load_ledger", None),   # 介入#82 の帳簿
            "island_demand": getattr(net, "_island_demand_ledger", None),   # 介入#88 の帳簿
            "substation_demand": getattr(net, "_substation_demand_ledger", None),   # 介入#93 の帳簿(None=無効)
            "split_154": split_ledger,             # 介入#56 台帳(None=無効)
            "provisional_infeed": infeed_ledger,   # 介入#37 全件台帳((仮)明記)
            "implicit_stepdown": bstats.get("implicit_stepdown_ledger", []),  # 介入#43a
            "lv_aggregate": lv_agg_ledger,         # 介入#43b 台帳(None=無効)
            # 介入#65 台帳(切り替えを入れたときだけ書く。切っているときは要約が前と同じ)
            **({"dist_load_share": getattr(net, "_dist_share_ledger", None)}
               if args.dist_load_share else {}),
            "total_load_mw": round(total_load, 1),
            "n_components": n_comp, "n_slack": n_slack, "n_synthetic_slack": n_synth,
            "ac_converged": bool(ac.get("converged")),
            "ac_solver": ac.get("solver"), "ac_error": ac.get("error"),
            "ac_tolerance_mva": ac.get("tolerance_mva"),   # どの許容誤差で解けたか(緩い段の「収束」を見分ける)
            "ac_q_lims_enforced": ac.get("q_lims_enforced"),   # 発電機の無効電力の上限を守った解か
            "dc_converged": bool(dc.get("converged")),
            "ac_vm_min": ac.get("vm_pu_min"), "ac_vm_max": ac.get("vm_pu_max"),
            "ac_max_loading_pct": ac.get("max_loading_pct"),
            # 過負荷の本数・台数(2026-12-24)。線だけを見ていて、変圧器の過負荷に気づくのが遅れた
            "ac_n_line_overloaded": ac.get("n_line_overloaded"),
            "ac_n_trafo_overloaded": ac.get("n_trafo_overloaded"),
            "ac_max_trafo_loading_pct": ac.get("max_trafo_loading_pct"),
            "dc_max_loading_pct": dc.get("max_loading_pct"),
            "ac_total_loss_mw": ac.get("total_loss_mw"),
            "slack_spread": {"dc": dc.get("spread"), "ac": ac.get("spread")},   # 介入#54②
            "solve_seconds": round(time.time() - t0, 1),
        }
        print(f"[{island:9s}] f={freq} buses={bstats['n_bus']} lines={bstats['n_line']} "
              f"trafo={bstats['n_trafo']} gen={n_gen} comps={n_comp} "
              f"AC={'OK' if ac.get('converged') else 'FAIL'} DC={'OK' if dc.get('converged') else 'FAIL'} "
              f"vm=[{ac.get('vm_pu_min')},{ac.get('vm_pu_max')}] "
              f"maxload={ac.get('max_loading_pct')} over(line/trafo)={ac.get('n_line_overloaded')}/"
              f"{ac.get('n_trafo_overloaded')} {time.time()-t0:.0f}s", flush=True)

    with open(f"{args.output_dir}/summary.json", "w", encoding="utf-8") as f:
        json.dump(_sig(summary), f, indent=2, ensure_ascii=False)
    if args.dump_flows:
        with open(f"{args.output_dir}/flows.json", "w", encoding="utf-8") as f:
            json.dump(flow_dump, f, ensure_ascii=False, separators=(",", ":"))
    print(f"done -> {args.output_dir}")


if __name__ == "__main__":
    main()
