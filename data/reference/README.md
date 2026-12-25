# Reference Data (リファレンスデータ)

系統モデルを組むときに読む表。会社の公表資料・統計・写真で確かめた結果を、出どころと一緒に置いてある。
線ごとの設備容量・変電所ごとの変圧器の容量・潮流の値は、転載できない会社があるので、ここにもリポジトリのどこにも書いていない
（電圧の級や組ごとの中央値だけを `config/line_constants.yaml`・`config/transformer_capacity_by_pair.json` に置く）。

番号（#）は [介入台帳](../../docs/MODEL_INTERVENTIONS.md) のもの。

## ファイル

### 線と変電所

| ファイル | 中身 | 作るもの / 読むもの |
|---|---|---|
| `conductor_counts.jsonl` | 線（地域・線名・電圧）ごとの 1 相の導体数と根拠（`impedance` 公表のインピーダンス・`capacity` 公表の設備容量・`osm` 同じ線のほかの区間の `wires` タグ）（#90） | `scripts/build_line_constants.py` / `src/powerflow/line_media.py` |
| `cable_route_sections.jsonl` | OSM が道筋を略して直線で描いている地中線の区間を、OSM の道路に沿わせた道筋（#91）。道路の線形は OSM のもの（ODbL） | 手元の道具 / `src/powerflow/line_media.py` |
| `transformer_bank_counts.jsonl` | 変電所ごとの変圧器の電圧の組と台数（会社の公表の一覧から。容量は書いていない）（#92） | `scripts/score_transformer_topology.py --export-banks` / `src/model/site_transformers.py` |
| `published_transformer_pairs.json`・`published_missing_levels.json` | 公表の変圧器の電圧の組が、モデルや構造 DB と違う変電所（#49） | `scripts/score_transformer_topology.py --export`・`--export-levels` / `src/model/site_transformers.py` |
| `connection_candidates.jsonl` | 根拠が推測だけのつなぎの候補。**網には入れていない**（`hit_rate` は、同じ選び方が当たる割合の見込み。`AGJ_CANDIDATES=on` で入る）（#77・#79） | 手元の道具 / `src/powerflow/snapped_topology.py` |
| `fragment_reasons.jsonl` | 本系統につながっていない変電所の 1 件ずつの理由（地図・写真で確かめたもの）（#77） | 目で見て書く / `scripts/explain_fragments.py` |
| `junction_misconnects.json` | 変電所の無い点で、変圧器が実在しないと確かめた所（#57） | 目で見て書く / `src/powerflow/junction_cuts.py` |
| `not_in_service_lines.json` | 建設中・計画・廃止の線（#23） | 資料から書く / `src/powerflow/full_from_built.py` |
| `anan_kihoku_route.json` | 阿南紀北直流幹線の道筋（架空・海底） | 資料から書く / `src/powerflow/dc_ties.py` |
| `circuit_counts.jsonl`・`circuit_counts_manual.jsonl` | 2026-09 に集めた回線数の公表の記録（引用文と URL つき）（#44）。いまの値は線の `circuits` と `_src:circuits` | `scripts/apply_circuit_sources.py` |
| `tepco_endpoint_aliases.json` | 公表資料の端点の書き方を変電所の名前に直す別名の表（#44） | `scripts/apply_circuit_sources.py` |
| `occto_line_shapes.json` | 広域機関が潮流を公表している線の形（OSM と地理院の送電線から） | `scripts/build_occto_line_shapes.py` / `scripts/export_occto_today.py` |
| `keitouzu_ajg_anchor_ajg-v1.6.0.csv` | open-keitouzu と番号を照らしたときの、v1.6.0 の変電所の点の表 | `scripts/keitouzu/build_ajg_anchor.py` |

### 発電所・需要・地域

| ファイル | 中身 | 出どころ |
|---|---|---|
| `plant_layer_fixes.jsonl` | 発電所の層の直し（足した発電所・容量・事業者・位置・廃止）。1 行ごとに引用文と URL | OSM・会社の公表など（各行の `source_url`） |
| `generator_defaults.yaml` | 燃料種別ごとの発電機の既定の値（出力変化速度・起動停止・費用・排出など） | OCCTO 供給計画、発電コスト検証委員会 (2021)、IEEE Japan |
| `capacity_patches.yaml` | OSM に容量の無い火力の、個別の容量 | 各行の出典 |
| `pumped_storage.yaml` | 揚水発電所の一覧 | エレクトリカル・ジャパン（国立情報学研究所） |
| `nuclear_status.yaml`・`nuclear_status_fy2025.yaml` | 原子力発電所の稼働の状態（2023 年度・2025 年度の断面） | 会社と国の公表 |
| `interconnections.yaml` | 地域間連系線の定義と容量（`interconnections_legacy_2024.yaml` は直す前の版で、試験だけが読む） | OCCTO 公開データ |
| `pref_demand_fy2024.json` | 都道府県ごと・電圧ごとの年間の需要（#82・#93） | 経済産業省 電力調査統計 |
| `load_profiles.yaml` | 地域別・時間帯別の負荷の形（サンプル） | 一般的な負荷の形 |
| `voltage_hierarchy.yaml` | 地域ごとの電圧の級の体系 | OCCTO 系統マスタ |
| `freq_boundary_mixed.geojson`・`freq_corridor_whitelist.json` | 50/60 Hz の混ざる市町村と、境を越える幹線の一覧 | 国土数値情報（行政区域 N03・河川 W05）、会社の公表 |
| `japan_prefectures_simplified.geojson` | 都道府県の形（粗くしたもの） | 国土地理院 Global Map Japan v2 |

## generator_defaults.yaml の構造

燃料種別 (`coal`, `lng`, `oil`, `nuclear`, `hydro`, `pumped_hydro`, `geothermal`, `wind`, `solar`, `biomass`, `mixed`, `unknown`) ごとに以下のパラメータを定義:

### Basic
- `name_ja` / `name_en` — 燃料種別名
- `category` — thermal / nuclear / renewable / storage
- `dispatchable` — 出力制御可能かどうか

### Capacity & Ramp
- `typical_unit_mw` — 典型的なユニット出力 (MW)
- `p_min_fraction` — 最低出力比率 (対定格)
- `ramp_up_fraction` / `ramp_down_fraction` — 変化速度 (対定格/h)

### Timing
- `min_up_time_h` / `min_down_time_h` — 最小起動/停止維持時間 (h)
- `startup_time_h` — コールドスタートから同期まで (h)
- `shutdown_time_h` — 解列から完全停止まで (h)

### Costs (JPY)
- `startup_cost_per_mw` / `shutdown_cost_per_mw` — 起動/停止費用 (JPY/MW)
- `fuel_cost_per_mwh` — 燃料費 (JPY/MWh)
- `no_load_cost_per_mw` — 空転費用 (JPY/MW/h)
- `labor_cost_per_h` — 人件費 (JPY/h)

### Efficiency & Emissions
- `heat_rate_kj_per_kwh` — 熱効率 (kJ/kWh)
- `co2_intensity_kg_per_mwh` — CO2排出原単位 (kg/MWh)

### Reliability & Lifecycle
- `planned_outage_rate` / `forced_outage_rate` — 計画/事故停止率
- `capacity_factor` — 年間設備利用率
- `typical_lifetime_years` — 標準耐用年数
- `typical_construction_years` — 建設期間

## generator_defaults.yaml の更新手順

1. `generator_defaults.yaml` を直接編集する
2. 変更後に GeoJSON を再エクスポート:
   ```bash
   python scripts/export_generators_geojson.py --min-mw 10
   ```
3. 結果は `docs/data/generators.geojson` に出力される
4. コミット & push で GitHub Pages に反映

## データソース

- [OCCTO 供給計画](https://www.occto.or.jp/kyokyukeikaku/)
- [発電コスト検証委員会 報告書 (2021)](https://www.enecho.meti.go.jp/committee/council/basic_policy_subcommittee/mitoshi/cost_wg/)

国土数値情報 P03（発電施設）は、利用条件が「非商用」なので 2026-12-24 から使っていない。
