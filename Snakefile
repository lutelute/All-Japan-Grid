# All-Japan-Grid 再現DAG(Snakemake) — 2026-09-02
#
# 目的: 国際ベンチマーク(docs/reports/international_benchmark_2026-06-27.md)で
# 自認した劣位「raw OSM→成果物のワンコマンドDAG無し」の解消。PyPSA-Eur が
# Snakemake+lock で持つ再現性の軸に、本リポジトリの既存パイプライン
# (scripts/regenerate_all.py の STEPS)をファイル依存として宣言し直したもの。
#
# 設計方針:
#   - 各ルールは既存スクリプトを shell で呼ぶだけ(ロジックの再実装はしない)。
#     正典の生成順序・冪等性の議論は regenerate_all.py のコメントが正。
#   - 正典 docs/data/built/all.json は build_editor_data が基底から一度に組む。
#     変電所の属性(substation_properties)だけは all.json に書き足すので、
#     .stamps/ 配下のセンチネルで順序を固定する(Snakemake の標準手法)。
#   - 重い段(run_full_powerflow / matpower / cim)は既定の `all` に含むが、
#     軽い再現は `snakemake light` で editor+static のみ。
#
# 使い方(uv 環境・依存追加なしで走る):
#   uv run --with snakemake snakemake -n            # dry-run(実行計画の確認)
#   uv run --with snakemake snakemake --cores 1     # 全再生成(重い・数十分)
#   uv run --with snakemake snakemake light --cores 1
#   uv run --with snakemake snakemake --dag | dot -Tsvg > docs/figures/dag.svg
#
# 既知の限界(正直に):
#   - raw OSM の再取得(Overpass)は DAG に含めない。基底は git にある
#     data/<地域>_{lines,substations,plants}.geojson で、断面の日時は各ファイルの
#     先頭の fetched_at(scripts/record_osm_snapshot.py が版の記録に写す)。
#     再取得は明示操作(scripts/osm_refresh_inplace.py)であり、黙って上書きしない設計。
#   - 変電所の属性は all.json に書き足す段なので、そこだけの再実行は
#     build_editor_data の結果に対して行う(all.json から作り直すのが正)。

PY = "PYTHONPATH=. python3"
STAMP = ".stamps"

# ── 基底(コミット済み入力) ─────────────────────────────────────
REGIONS = ["hokkaido", "tohoku", "tokyo", "chubu", "hokuriku",
           "kansai", "chugoku", "shikoku", "kyushu", "okinawa"]
BASE_GEOJSON = expand("data/{r}_lines.geojson", r=REGIONS)


rule all:
    input:
        f"{STAMP}/capacity_sources.done",
        "docs/editor.html",
        "docs/data/MODEL_VERSION.json",
        f"{STAMP}/matpower.done",
        f"{STAMP}/cim.done",
        f"{STAMP}/cim_canonical.done",
        f"{STAMP}/national_overview.done",
        f"{STAMP}/n1_screening.done",


rule light:
    input:
        f"{STAMP}/capacity_sources.done",
        "docs/editor.html",


# ── ① built(all.json)の構築と介入チェーン ────────────────────────
rule build_structures:
    # 変電所の構造 DB(data/structures)を基底の OSM から作る(2026-10-24・決定的)。
    # 変電所の属性・SubSLD・潮流・N-1・MATPOWER・CIM が読む。build_editor_data より前に置く
    input: BASE_GEOJSON
    output: touch(f"{STAMP}/00_build_structures.done")
    shell: f"{PY} scripts/build_structures_batch.py --all"


rule build_editor_data:
    input: f"{STAMP}/00_build_structures.done", BASE_GEOJSON
    output: touch(f"{STAMP}/01_build_editor_data.done")
    shell: f"{PY} scripts/build_editor_data.py"


# 正典 all.json を後から書き換える段(公表の接続・断片の回収・ノード衛生・回線数・電圧の訂正)は 2026-12-24 に
# 無くした。直しは基底のデータ(data/*_supplement.geojson と DB の手直し)にあり、build_editor_data が読む
rule explain_fragments:
    input: f"{STAMP}/01_build_editor_data.done"
    output: touch(f"{STAMP}/02_explain_fragments.done")
    shell: f"{PY} scripts/explain_fragments.py --write"


rule substation_properties:
    input: f"{STAMP}/02_explain_fragments.done"
    output: touch(f"{STAMP}/09_sub_props.done")
    shell: f"{PY} scripts/build_substation_properties.py --attach"


# built 完成の目印(以降の輸出はここに依存)
rule built_ready:
    input: f"{STAMP}/09_sub_props.done"
    output: touch(f"{STAMP}/built_ready.done")


# ── ② 基底の公開ファイルと、出典つきの発電所の容量(潮流が読むので、その前) ──────
rule static_site:
    input: f"{STAMP}/built_ready.done", BASE_GEOJSON
    output: touch(f"{STAMP}/static_site.done")
    shell: f"{PY} scripts/build_static_site.py"


rule capacity_sources:
    input: f"{STAMP}/static_site.done"
    output: touch(f"{STAMP}/capacity_sources.done")
    shell: f"{PY} scripts/apply_capacity_sources.py"


rule generators:
    # 発電機の公開ファイル。発電所の層と、上の段の出典つきの容量から作る(2026-12-24)
    input: f"{STAMP}/capacity_sources.done"
    output: touch(f"{STAMP}/generators.done")
    shell: f"{PY} scripts/export_generators_geojson.py"


# ── ③ built からの輸出群 ───────────────────────────────────────
rule subsld_pages:
    input: f"{STAMP}/built_ready.done"
    output: touch(f"{STAMP}/subsld_pages.done")
    shell:
        f"{PY} scripts/export_subsld_pages.py && "
        f"{PY} scripts/export_subsld_ways.py && "
        f"{PY} scripts/export_loops.py"


rule map_tiers:
    # 地域の名前と発電所の数(docs/data/regions.json)は static_site が書く
    input: f"{STAMP}/built_ready.done", f"{STAMP}/static_site.done"
    output: touch(f"{STAMP}/map_tiers.done")
    # 変電所の属性(地図のカードと CSV)を作ってから、地図の層に結合する(2026-12-24)
    shell:
        f"{PY} scripts/export_substations_geojson.py && "
        f"{PY} scripts/export_map_tiers_from_built.py"


rule gen_sld:
    # 枝の負荷率に潮流の結果を使うので、潮流の後(2026-10-24)
    input: f"{STAMP}/built_ready.done", f"{STAMP}/generators.done", f"{STAMP}/full_powerflow.done"
    output: touch(f"{STAMP}/gen_sld.done")
    shell: f"{PY} scripts/gen_sld_from_built.py"


rule full_powerflow:
    input: f"{STAMP}/built_ready.done", f"{STAMP}/capacity_sources.done"
    output: touch(f"{STAMP}/full_powerflow.done")
    shell: f"{PY} scripts/run_full_powerflow_from_db.py --max-ac-buses 20000"


rule national_overview:
    input: f"{STAMP}/full_powerflow.done"
    output: touch(f"{STAMP}/national_overview.done")
    shell: f"{PY} scripts/gen_national_overview_from_full.py"


# N-1 全枝スクリーニング(正典の 4 島)と、地図の Ybus / N-1 タブが読む要約(2026-10-21)
rule n1_screening:
    input: f"{STAMP}/built_ready.done", f"{STAMP}/capacity_sources.done"
    output: touch(f"{STAMP}/n1_screening.done")
    shell: f"{PY} scripts/sensitivity/n1_screening.py --islands hokkaido okinawa east west --ac-verify 5 && {PY} scripts/export_n1_pages.py"


rule matpower:
    input: f"{STAMP}/built_ready.done", f"{STAMP}/capacity_sources.done"
    output: touch(f"{STAMP}/matpower.done")
    shell: f"{PY} scripts/export_matpower_canonical.py"


# 見出し(作った日時・版)を MODEL_VERSION.json から取るので、版の刻印のあとに走らせる
rule cim:
    input: f"{STAMP}/built_ready.done", "docs/data/MODEL_VERSION.json"
    output: touch(f"{STAMP}/cim.done")
    shell: f"{PY} scripts/export_cim.py"


# 正典の 4 島から CIM/CGMES Level 2(dist/cim_canonical・2026-10-21)。cim2pp で読み戻して確かめる
rule cim_canonical:
    input: f"{STAMP}/built_ready.done", f"{STAMP}/capacity_sources.done", "docs/data/MODEL_VERSION.json"
    output: touch(f"{STAMP}/cim_canonical.done")
    shell: f"{PY} scripts/export_cim_level2.py --topology canonical --verify"

# ── ④ 公開ページ ────────────────────────────────────────────────
rule pages_editor:
    input:
        f"{STAMP}/map_tiers.done",
        f"{STAMP}/subsld_pages.done",
        f"{STAMP}/gen_sld.done",
        f"{STAMP}/capacity_sources.done",
    output: "docs/editor.html"
    shell: f"{PY} scripts/build_pages_editor.py --out docs/editor.html"


# ── ⑤ 版刻印(git HEAD + OSM断面時刻) ─────────────────────────────
rule version_stamp:
    input:
        f"{STAMP}/capacity_sources.done",
        "docs/editor.html",
    output: "docs/data/MODEL_VERSION.json"
    shell:
        f"{PY} scripts/regenerate_all.py --stamp-only && "
        f"{PY} scripts/record_osm_snapshot.py"
