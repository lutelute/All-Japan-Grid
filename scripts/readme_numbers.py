"""README・DATA_CATALOG・docs/DATASET に埋め込む数字を、データから作る(cog から呼ぶ)。

    python -m cogapp -I . -r README.md DATA_CATALOG.md docs/DATASET.md        # 数字を書き直す
    python -m cogapp -I . --check README.md DATA_CATALOG.md docs/DATASET.md   # 数字が古くなっていないか(CI)

手で書いた数字はモデルを作り直すたびに古くなる(例: 送電線 40,077 本 → 実際は 40,087 本)。
ここではダッシュボード(scripts/build_dashboard_data.py)と同じ関数と、公開している GeoJSON の
件数から数字を作る。リアルタイムの鮮度のように時間で変わる値は入れない(CI が毎時落ちるため)。
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

from scripts.build_dashboard_data import collect_model, count_interventions, read_versions

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "data"


def _count(path: Path) -> int:
    return len(json.loads(path.read_text(encoding="utf-8"))["features"])


def _features(name: str) -> int:
    return _count(DATA / name)


def supplement_counts() -> dict:
    """OSM に無く、公表資料や地理院の線から足した地物(data/*_supplement.geojson)の数。"""
    return {layer: sum(_count(p) for p in sorted((ROOT / "data").glob(f"*_{layer}_supplement.geojson")))
            for layer in ("substations", "lines")}


def numbers() -> dict:
    m = collect_model()
    v = read_versions()
    return {
        "lines": _features("lines_all.geojson"),
        # 系統図マップが描く層(正典 built から書く docs/data/map/。2026-10-21 から)
        "map_lines": _features("map/lines_all.geojson"),
        "map_subs": _features("map/subs_all.geojson"),
        "substations": _features("substations.geojson"),
        "subsld_sites": json.loads((DATA / "subsld_pages.json").read_text(encoding="utf-8"))["n_sites"],
        "plants": _features("plants_all.geojson"),
        "nodes": m.get("n_nodes", 0),
        "edges": m.get("n_edges", 0),
        "regions": m.get("n_regions", 10),
        "interventions": count_interventions(),
        "release": v["release"],
        "dataset": v["dataset"],
    }


def scale() -> str:
    n, s = numbers(), supplement_counts()
    return (
        f"**規模** — OSM から抽出: 送電線 {n['lines']:,} 本・変電所 {n['substations']:,} か所・"
        f"発電所 {n['plants']:,} か所({n['regions']} 地域)。OSM に無い線 {s['lines']:,} 本・変電所 {s['substations']:,} か所を、"
        f"電力会社の公表などから出どころの印つきで足した。潮流計算に使う正典モデル(`docs/data/built/`)は "
        f"{n['nodes']:,} ノード・{n['edges']:,} 枝。モデルに加えた仮定は介入台帳に {n['interventions']} 件。"
        f"リリース v{n['release']}・配布データセット v{n['dataset']}。\n"
        f"/ **Scale** — extracted from OSM: {n['lines']:,} lines, {n['substations']:,} substations, "
        f"{n['plants']:,} plants across {n['regions']} regions. {s['lines']:,} lines and {s['substations']:,} substations "
        f"that OSM lacks were added, mostly from the operators' disclosures, each tagged with its source. "
        f"The canonical model used for power flow has "
        f"{n['nodes']:,} nodes and {n['edges']:,} branches; {n['interventions']} modelling assumptions are listed in "
        f"the intervention registry. Release v{n['release']}, dataset v{n['dataset']}.\n"
    )


def catalog_regions() -> str:
    """DATA_CATALOG と docs/DATASET の、地域別の地物の数(基底と補足)。"""
    rows = ["| 地域 / Region | 周波数 | 変電所 substations | 送電線 lines | 発電所 plants | 足した変電所 | 足した線 |",
            "|---|---:|---:|---:|---:|---:|---:|"]
    total = [0] * 5
    for r in json.loads((DATA / "regions.json").read_text(encoding="utf-8")):
        files = [f"{r['id']}_{x}.geojson" for x in ("substations", "lines", "plants",
                                                    "substations_supplement", "lines_supplement")]
        n = [_count(ROOT / "data" / f) if (ROOT / "data" / f).exists() else 0 for f in files]
        total = [a + b for a, b in zip(total, n)]
        rows.append(f"| {r['name_ja']} / {r['id']} | {r['frequency_hz']} Hz | " + " | ".join(f"{x:,}" for x in n) + " |")
    rows.append("| **合計 / Total** | — | " + " | ".join(f"**{x:,}**" for x in total) + " |")
    return "\n".join(rows) + "\n"


#: DATA_CATALOG の 2.1 の表: (ファイル, 役割)。件数はファイルから数える
CATALOG_LAYERS = [
    ("map/subs_all.geojson", "**正典**の変電所(電圧ごとに 1 点)。地図が描く。事業者・電圧の出どころ・足した変電所の印つき"),
    ("map/subs_275kv.geojson", "同、275 kV 以上"),
    ("map/subs_154kv.geojson", "同、154 kV 以上"),
    ("map/lines_all.geojson", "**正典**の枝。地図が描く。OSM の回線数・導体数のタグと、形の質の印つき"),
    ("map/lines_275kv.geojson", "同、275 kV 以上"),
    ("map/lines_154kv.geojson", "同、154 kV 以上"),
    ("subs_all.geojson", "基底 OSM の変電所を全地域まとめたもの(`_region`/`_display_name`/`_voltage_kv`)"),
    ("subs_275kv.geojson", "同、275 kV 以上"),
    ("subs_154kv.geojson", "同、154 kV 以上"),
    ("substations.geojson", "基底の変電所の属性(`operator`・`voltage_kv`・`voltage_source`・`frequency_hz` ほか)。地図のカードと CSV のもと"),
    ("lines_all.geojson", "基底 OSM の送電線を全地域まとめたもの"),
    ("lines_275kv.geojson", "同、275 kV 以上"),
    ("lines_154kv.geojson", "同、154 kV 以上"),
    ("plants_all.geojson", "基底の発電所を全地域まとめたもの(出典つきの容量 `capacity_mw_sourced` を含む)"),
    ("plants_utility.geojson", "同、電力会社の発電所"),
    ("plants_ipp.geojson", "同、電力会社でない発電所(太陽光は 10 MW 以上だけ)"),
    ("generators.geojson", "10 MW 以上の発電機と、燃料ごとの標準の値(起動停止・ランプ・費用など)"),
]


def catalog_layers() -> str:
    rows = ["| ファイル(`docs/data/`) | 地物の数 | 役割 |", "|---|---:|---|"]
    rows += [f"| `{f}` | {_features(f):,} | {what} |" for f, what in CATALOG_LAYERS]
    return "\n".join(rows) + "\n"


def catalog_model() -> str:
    n = numbers()
    frag = json.loads((DATA / "fragments" / "reasons.json").read_text(encoding="utf-8"))
    return (f"**正典モデル** `docs/data/built/all.json`: {n['nodes']:,} 点・{n['edges']:,} 枝。"
            f"本系統につながらない塊 {len(frag['items']):,}(1 件ずつの理由は `docs/data/fragments/reasons.json`)。"
            f"潮流の結果は `docs/data/powerflow_full/`、N-1 は `docs/data/n1_canon/`。\n")


def badges() -> str:
    n = numbers()
    return (
        f"[![release](https://img.shields.io/badge/release-v{n['release']}-2f6fde)](CHANGELOG.md) "
        f"[![dataset](https://img.shields.io/badge/dataset-v{n['dataset']}-1f9d6b)]"
        f"(https://lutelute.github.io/All-Japan-Grid/download.html) "
        f"[![interventions](https://img.shields.io/badge/{quote('介入台帳')}-{n['interventions']}_{quote('件')}-b5561d)]"
        f"(docs/MODEL_INTERVENTIONS.md) "
        "[![data: ODbL](https://img.shields.io/badge/data-ODbL-555)](https://opendatacommons.org/licenses/odbl/) "
        "[![code: MIT](https://img.shields.io/badge/code-MIT-555)](LICENSE)\n"
    )


def subsld_paragraph() -> str:
    return (
        f"{numbers()['subsld_sites']:,} か所の変電所それぞれに、航空写真の上の構内図(OSM の実線形と端子)と、その場で描く\n"
        "単線結線図(母線・回線数・流向・変圧器)を並べます。推定した母線や流向は推定と明記します。\n"
        "制御所ビューでは開閉器をクリックして開け閉めでき、母線の明暗で充電状態がわかります。\n"
    )
