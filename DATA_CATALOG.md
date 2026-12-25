# DATA_CATALOG — All-Japan-Grid データカタログ

「どのファイルに何が入っているか」の一覧。件数は、GeoJSON の `features` の数をデータから書く
(`python -m cogapp -I . -r DATA_CATALOG.md`。古くなっていれば CI の `--check` が落ちる)。

<!-- [[[cog import cog, scripts.readme_numbers as n; cog.out(n.catalog_model()) ]]] -->
**正典モデル** `docs/data/built/all.json`: 18,340 点・19,839 枝。本系統につながらない塊 870(1 件ずつの理由は `docs/data/fragments/reasons.json`)。潮流の結果は `docs/data/powerflow_full/`、N-1 は `docs/data/n1_canon/`。
<!-- [[[end]]] -->

---

## 1. ソースデータ — `data/{region}_{substations,lines,plants}.geojson`（地域別・10地域）

OSM の日本全体の抜き出し(Geofabrik、2026-12-21T21:22:51Z)に、DB の手直し(`data/db/enrichments.jsonl`)を当てた基底。
ファイル命名は `data/{region}_{substations|lines|plants}.geojson`。OSM に無い線と変電所は、**足した地物**として別のファイル
`data/{region}_{substations|lines}_supplement.geojson` に分けてある(`supplement_source`・`position_source`・`source_url` つき)。

<!-- [[[cog cog.out(n.catalog_regions()) ]]] -->
| 地域 / Region | 周波数 | 変電所 substations | 送電線 lines | 発電所 plants | 足した変電所 | 足した線 |
|---|---:|---:|---:|---:|---:|---:|
| 北海道 / hokkaido | 50 Hz | 488 | 4,614 | 631 | 56 | 141 |
| 東北 / tohoku | 50 Hz | 1,080 | 7,263 | 1,681 | 148 | 413 |
| 東京 / tokyo | 50 Hz | 1,970 | 8,743 | 7,918 | 458 | 647 |
| 中部 / chubu | 60 Hz | 1,225 | 6,414 | 4,456 | 583 | 1,261 |
| 北陸 / hokuriku | 60 Hz | 284 | 2,235 | 535 | 79 | 176 |
| 関西 / kansai | 60 Hz | 959 | 4,134 | 1,804 | 494 | 1,119 |
| 中国 / chugoku | 60 Hz | 571 | 3,136 | 1,300 | 233 | 335 |
| 四国 / shikoku | 60 Hz | 265 | 1,457 | 739 | 122 | 226 |
| 九州 / kyushu | 60 Hz | 848 | 3,547 | 4,188 | 99 | 174 |
| 沖縄 / okinawa | 60 Hz | 60 | 117 | 36 | 36 | 44 |
| **合計 / Total** | — | **7,750** | **41,660** | **23,288** | **2,308** | **4,536** |
<!-- [[[end]]] -->

地域の抜き出しは四角いので、境の設備は隣の地域のファイルにも入っている(合計はのべの数)。

ジオメトリ種別:
- `*_substations.geojson` — Point / Polygon（`power=substation`、開閉所含む）
- `*_lines.geojson` — LineString（`power=line` / `power=cable`）
- `*_plants.geojson` — Point（`power=plant`）

主なプロパティ: 変電所・送電線は `name` / `name:ja` / `voltage` / `operator` / `power`、発電所は `name` / `plant:source`(燃料) / `plant:output:electricity`(容量) / `operator`。

> 変電所・送電線・発電所の数は `docs/data/regions.json`（`substations`/`lines`/`plants`/`bounding_box`/`frequency_hz`）と同じ。

---

## 2. 配布派生 — `docs/data/`（GitHub Pages 配信用、生成物だが Git 追跡対象）

ソースを集約・分割・整形した**ビューア / 配布用**の派生 GeoJSON。

### 2.1 集約・電圧分割レイヤ

<!-- [[[cog cog.out(n.catalog_layers()) ]]] -->
| ファイル(`docs/data/`) | 地物の数 | 役割 |
|---|---:|---|
| `map/subs_all.geojson` | 9,447 | **正典**の変電所(電圧ごとに 1 点)。地図が描く。事業者・電圧の出どころ・足した変電所の印つき |
| `map/subs_275kv.geojson` | 429 | 同、275 kV 以上 |
| `map/subs_154kv.geojson` | 1,336 | 同、154 kV 以上 |
| `map/lines_all.geojson` | 19,839 | **正典**の枝。地図が描く。OSM の回線数・導体数のタグと、形の質の印つき |
| `map/lines_275kv.geojson` | 1,161 | 同、275 kV 以上 |
| `map/lines_154kv.geojson` | 3,646 | 同、154 kV 以上 |
| `subs_all.geojson` | 7,750 | 基底 OSM の変電所を全地域まとめたもの(`_region`/`_display_name`/`_voltage_kv`) |
| `subs_275kv.geojson` | 379 | 同、275 kV 以上 |
| `subs_154kv.geojson` | 1,019 | 同、154 kV 以上 |
| `substations.geojson` | 7,750 | 基底の変電所の属性(`operator`・`voltage_kv`・`voltage_source`・`frequency_hz` ほか)。地図のカードと CSV のもと |
| `lines_all.geojson` | 41,660 | 基底 OSM の送電線を全地域まとめたもの |
| `lines_275kv.geojson` | 4,994 | 同、275 kV 以上 |
| `lines_154kv.geojson` | 12,720 | 同、154 kV 以上 |
| `plants_all.geojson` | 23,288 | 基底の発電所を全地域まとめたもの(出典つきの容量 `capacity_mw_sourced` を含む) |
| `plants_utility.geojson` | 1,079 | 同、電力会社の発電所 |
| `plants_ipp.geojson` | 949 | 同、電力会社でない発電所(太陽光は 10 MW 以上だけ) |
| `generators.geojson` | 880 | 10 MW 以上の発電機と、燃料ごとの標準の値(起動停止・ランプ・費用など) |
<!-- [[[end]]] -->

### 2.2 潮流計算結果 — `docs/data/powerflow/`（地域別・スナップ済みトポロジ）

> **2.2〜2.4 は昔の系譜**（地域別のスナップ済みの網）の結果。いまの正典の潮流は `docs/data/powerflow_full/`、N-1 は `docs/data/n1_canon/`。

地域別に AC/DC 潮流を解いた結果（pandapower、`topology="snapped"`）。バス/ブランチをノードグラフ化しスナップ＆再接続した版。

| ファイル群 | 役割（1行） |
|---|---|
| `{region}_ac_buses.geojson` / `{region}_ac_lines.geojson` | 地域別 AC 潮流の母線・線路（電圧 vm、潮流結果つき）×10地域 |
| `{region}_dc_buses.geojson` / `{region}_dc_lines.geojson` | 地域別 DC 潮流の母線・線路（位相角 va、loading）×10地域 |
| `all_ac_buses.geojson`（2,344）/ `all_ac_lines.geojson`（2,645）| 全地域 AC 結果を結合した全国バックボーン母線・線路 |
| `pf_buses.geojson`（1,975）/ `pf_branches.geojson`（2,645）| 潮流モデルの母線・ブランチ（解析用トポロジ）|
| `backbone_ring.geojson`（2,306）| 全国基幹送電網（バックボーンリング）の抽出ジオメトリ |
| `routes_{500,275,154,110,77,66}kv.geojson` | 電圧階級ごとに分けた送電ルート・ジオメトリ（6階級）|
| `sld_data.json` | 単線結線図（SLD）描画用データ |
| `summary.json` | 地域別の収束サマリ（`ac/dc_converged`・`vm_min/max`・`n_buses`・`n_lines`・`n_gens`・`total_load_mw`/`total_gen_mw`・`max_loading` 等）|

### 2.3 全国ゾーン潮流 — `docs/data/powerflow_national/`（多島モデル）

地域を**3島系統（east / west / hokkaido / okinawa）**に束ねて解いた全国版（`topology="national_zonal"`、multi_slack + 5km 再接続）。

| ファイル群 | 役割（1行） |
|---|---|
| `{region}_ac_buses/lines.geojson` | AC 結果。**実体は系統島で共有**（同一島の地域は同じ結果を参照）|
| `{region}_dc_buses/lines.geojson` | DC 結果（地域別）|
| `summary.json` | 島ごとの収束状況（`island`・`ac_converged`・`vm_min/max`・`n_components`・`n_synthetic_lines`）|

島の割り当て（summary.json 実測）:
- **hokkaido 島**: hokkaido（AC 収束 ✅）
- **east 島**（50Hz）: tohoku / tokyo（AC 収束 ✅）
- **west 島**（60Hz）: chubu / hokuriku / kansai / chugoku / shikoku / kyushu（AC **未収束** ❌）
- **okinawa 島**: okinawa（AC 収束 ✅）
- 実 GeoJSON が存在するのは AC 収束した島の代表（hokkaido / tohoku / tokyo / okinawa）の `*_ac_*` のみ。DC は全地域分あり。

### 2.4 N-1 解析 — `docs/data/n1/`

各地域で送電線 1 回線停止（N-1 contingency）を回したワーストケース集計。

| ファイル | 役割（1行） |
|---|---|
| `{region}_n1.csv` | 地域別 N-1 結果（停止線ごとの最大線路 loading 等）。hokkaido/tohoku/tokyo/chubu/hokuriku/chugoku/shikoku/kyushu/okinawa の 9 ファイル |
| `n1_summary.csv` | 全地域横断サマリ（`base_max_load`・`worst_max_load`・`worst_delta`・`worst_ac_fail`・`worst_line`）。tokyo / kyushu は最悪ケースで AC 発散（`AC_FAIL`）|
| `n1_worst_top.png` | ワースト N-1 を可視化した図 |

### 2.5 その他 `docs/data/` 直下

| ファイル | 役割（1行） |
|---|---|
| `regions.json` | 10地域のメタ（id・和英名・周波数・bounding_box・件数）。**地域件数の正本** |
| `powerflow_before/` | スナップ前（旧トポロジ）の潮流結果。スナップ改善の before/after 比較用（40 ファイル）|
| `powerflow_snapped/` | スナップ版の作業用ステージング（41 ファイル）。**`.gitignore` 対象**（`docs/data/powerflow_snapped/`）→ 配布本体は `powerflow/` |

---

## 3. リファレンスデータ — `data/reference/`（手動整備のマスター）

外部ソース・文献値をもとに**手動整備**する系統モデル構築用マスター。OSM 由来ではない。

| ファイル | 中身・役割 | 出典 |
|---|---|---|
| `voltage_hierarchy.yaml` | 地域別の電圧階級体系（500/275/154/110/77/66kV 等の階層定義）| OCCTO 系統マスタ |
| `generator_defaults.yaml` | 燃料種別ごとの発電機デフォルト（ramp rate・最小起動停止時間・起動停止費用・燃料費・熱効率・CO2 原単位・利用率・耐用年数 等）。`generators.geojson` 生成の入力 | OCCTO 供給計画 / 発電コスト検証委員会(2021) / IEEE Japan |
| `interconnections.yaml` | 地域間連系線の定義と潮流容量（FC・連系線）| OCCTO 公開データ |
| `load_profiles.yaml` | 地域別・時間帯別の負荷プロファイル | 各電力会社公開データ |
| `README.md` | 上記 YAML の構造説明と更新手順 | — |

---

## 4. 監査データ — `data/audit/`（品質監査の出力、Git 非追跡）

> **`.gitignore` 対象**（`data/audit/`）。再生成は `scripts/audit_substation_plant_overlap.py`。

| ファイル | 中身・役割 |
|---|---|
| `substation_plant_overlap.json` | 変電所(`power=substation`)と発電所(`power=plant`)の OSM 分類混在を監査した結果。下記カテゴリ別リスト + `summary` を格納 |

`substation_plant_overlap.json` の構造（実測）:

| キー | 件数 | 内容 |
|---|---:|---|
| `category_a_substations_named_as_plants` | 45 | 名称に「発電所」を含む変電所（正規の開閉所と誤分類が混在）|
| `category_b_substation_generation` | 41 | `substation=generation`（昇圧用。誤りではないが発電所と重複しうる）|
| `category_c_tag_value_errors` | 0 | `substation` フィールドに型でなく施設名が入る入力ミス（現データでは 0 件）|
| `category_d_plants_named_as_substations` | 5 | 名称に「変電所」を含む発電所（多くは変電所併設の蓄電池）|
| `colocated_name_mismatches` | 262 | 近接する変電所/発電所で名称が食い違うペア |
| `summary` | — | 上記の件数サマリ（a=45, b=41, c=0, d=5, colocated=262）|

---

## 5. 生成物 — `output/`（再生成可能、Git 非追跡）

> **`.gitignore` 対象**（`output/`）。解析スクリプトの出力先。図・CSV・.mat 等の派生物で、ソースから再生成可能。
> 論文用の重要図は別途 `docs/assets/` と `papers/figs/` に保持。

| サブディレクトリ | 中身・役割 |
|---|---|
| `output/cpf/` | 連続潮流(CPF)= PV カーブ / 電圧安定性。`{region}_pv.json`（hokkaido/kansai/okinawa/tokyo 等）|
| `output/dynamics/` | 動的解析の図（固有値・参加係数・過渡安定・短絡・故障除去）`fig_*.png` / `{region}_modal.png` 等 |
| `output/matpower/` | スナップ版の MATPOWER ケース（`{region}_snapped.mat`）|
| `output/matpower_alljapan/` | 全国 + 地域別 MATPOWER ケース（`alljapan.mat` + 各地域 `.mat`）|
| `output/powerflow_regional/` | 地域別潮流の収束レポート（`ac_convergence_report.md`）とダッシュボード図 |
| `output/psdat/` | psdat-python 連携の固有値 / 故障シミュ図 |
| `output/uc/` | ユニットコミットメント(UC)結果（`uc_result.csv` + dispatch/cost/heatmap 図）|
| `output/uc_national/` | 全国 UC 結果（dispatch stack / fleet capacity / dashboard 図）|
| `output/uc_national_interconnection_result.txt` | 連系線を考慮した全国 UC のテキスト結果 |

---

## 6. その他のデータ資産

| パス | 役割 | Git |
|---|---|---|
| `data/wri_global_power_plants.csv` | WRI Global Power Plant Database（全世界。`capacity_mw`/`primary_fuel`/`commissioning_year`/`generation_gwh_*` 等）。発電所の容量・燃料の外部照合用 | 追跡 |
| `data/cache/*.pkl` | GridNetwork のピクルキャッシュ（高速化用、ハッシュ名）| **非追跡**（`*.pkl` / `data/cache/`）|
| `data/external/` | 外部ダウンロード置き場 | **非追跡**（`data/external/`）|
| **研究室の NAS** `osm_jp_power/20261105_agj_transmission/`（場所は公開しない。読む側へは環境変数 `AJG_OSM_RAW_TOWERS` で `json_20261109/` を渡す） | OSM の日本の抽出（Geofabrik `japan-261105.osm.pbf`、2,569,315,374 バイト、OSM 2026-11-05T21:23Z、md5 照合済み）と、送電線・鉄塔・route=power に絞った `power_lines_towers.osm.pbf`（3.7 MB）。SHA256 は同じ場所の `MANIFEST.sha256`（抽出 `1645a9ee…6ede8e`・絞った pbf `e7f71193…dfe9`）。路線・鉄塔の層（`docs/data/osm_routes/`）の入力。2026-11-07 に研究室の計算機から直接取得（取得データは Mac に置かず NAS に置く、オーナーの決まり）。`json/tw_japan_t0.json`（51 MB、SHA256 `843986bc…a4c42c`）は絞った pbf を `scripts/osm_pbf_to_power_json.py` で Overpass の JSON と同じ形にしたもの（11-07、前の地域の四角）。`json_20261109/tw_japan_t0.json`（52 MB、SHA256 `d070e1ae…f5fce4`）は同じ pbf を東北の四角を広げた `config/regions.yaml`（#175・介入#61）で絞り直したもので、新潟の西と佐渡の鉄塔 3,800 基が入る。2026-11-09 から `export_osm_routes.py`・`audit_route_connectivity.py` に渡すのはこちら（`osm_routes.default_raw_dir` は環境変数だけを見る）。`json/` は比べるときのために残す | NAS（git の外） |
| **nas03** `PWS_DB/osm_jp_power/20261107_audit_photos/` | つながりの点検の確かめに使った国土地理院の航空写真（ズーム 17、26 か所ぶん）と、正典の枝・OSM の線・鉄塔を重ねた図。判定は `docs/data/route_audit/mixed_kv_review.json` | NAS（git の外） |
| **nas03** `PWS_DB/osm_jp_power/20260615_overpass_towers/`（pws-160core では `/mnt/nas03/...`） | OSM の送電線・鉄塔（Overpass、2026-06-15 取得、`tw_<地域>_t<番号>.json` 91 ファイル、約 107 MB、OSM 2026-06-15T16:54Z）。2026-11-05 の取り直しの前の入力（比べるときに使う）。古い手順のスクリプト（`rebuild_geojson.py`・`osmnx_ab.py`・`tower_connectivity.py`）が既定で読む（`osm_routes.legacy_raw_dir()`、環境変数 `AJG_OSM_RAW_TOWERS`・旧名 `AGJ_` で変えられる）。2026-11-07 に Mac の `data/osm_raw_towers/` から移した（SHA256 は同じ場所の `MANIFEST.sha256`、全件一致） | NAS（git の外） |
| **nas03** `PWS_DB/osm_jp_power/_partial_20261107/` | 途中で止めた取得（2026-11-07）。`overpass_tiles_2026-11-07/`（Overpass で全国を取り直そうとした 16 区画。2 時間を超えるので Geofabrik に切り替えた）と `geofabrik_incomplete/japan-261105.osm.pbf`（Mac で途中まで落とした不完全なもの、約 400 MB。完全なものは `20261105_agj_transmission/`）。使わない（消すかは利用者が決める）。2026-11-07 に Mac から移した（SHA256 照合済み） | NAS（git の外） |
| `data/osm_raw_towers/` | 2026-11-07 に中身を上の nas03 の 2 か所へ移し、README だけ残した（取得データは Mac に置かない決まり）。AJG のコードはもう読まない | **非追跡**（Mac は README だけ） |
| `docs/data/osm_routes/` | 路線・鉄塔・横断検索の層と補完（推定の番号・線の折れ点・回線数の推定）。derived、正典とは別（`docs/OSM_ROUTES.md`）。作り直しは `scripts/osm_pbf_to_power_json.py` → `scripts/export_osm_routes.py` | 追跡 |

---

## SubSLD法レイヤ（v1.8.0 追加・2026-08-27、数は 2026-12-26）

| ファイル | 内容 | 実測 |
|---|---|---|
| `data/structures/{region}.json`（非追跡・再生成可能） | node-breaker構造DB（Site/VL/Busbar/Bay/Terminal/Trafo・推定母線含む） | 7,744サイト・端子49,540・母線4,608 |
| `data/structures/summary.json` | 全国カタログ（binding分布等） | vertex 11.8% / polygon 29.1% / leadin 59.1% |
| `docs/data/substation_properties.json` | 変電所ごと・電圧の級ごとの線・回線数・導体数（正典から）、変圧器の台数（会社の公表から）、構内の母線・ベイ・変圧器の数（OSM から） | 8,289か所・2.6MB |
| `docs/data/subsld_pages.json` | Pagesビューア用compact（結線・敷地リング・証拠マーカー） | 8,289か所・3.8MB |
| `docs/data/subsld_ways/{region}.json` | 実線形（20m簡約）・GeoPane重畳用 | 41,660 way・計4.7MB |
| `docs/subsld.html` | 全所ビューア（GeoPane×SLDPane・地図/写真トグル） | — |
| `docs/data/fragments/osm_edit_candidates.json` | OSM編集候補（issue #49判読） | 10件 |

生成: `regenerate_all.py` の subsld_pages / subsld_ways / substation_properties 段（全て冪等）。
