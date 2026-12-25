# 再現手順 — Reproducibility Recipe

## いまの正典を clone から作り直す（2026-10-24〜）

正典 `docs/data/built/all.json` は、**clone しただけ（git の外のデータなし）で作り直せて、コミットしてあるものとバイト一致します。** CI のジョブ `reproduce-canon` が、push と PR のたびに同じことを確かめます。

```bash
git clone https://github.com/lutelute/All-Japan-Grid && cd All-Japan-Grid
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
PYTHONPATH=. python scripts/regenerate_all.py --light    # 正典と地図の出力(1 分ほど・pandapower 不要)
git diff --stat -- docs/data/built/all.json              # 何も出なければ一致
```

### 何から作っているか

追跡しているファイルだけの写しで作り直し、コミットする正典とバイト一致することを確かめています（2026-10-24 と 2026-12-24）。

- **git で追跡しているもの**: 基底の OSM（`data/*_{lines,substations}.geojson`）、足した線と変電所（`data/*_supplement.geojson`）、出典の台帳（`data/reference/`）、設定（`config/`）。
- **手順の中で作るもの**: 変電所の構造 DB（`data/structures/`）。基底の OSM から作り、決定的です（最初の段 `build_structures`）。
- **公表の表から前もって作ってあるもの**: 線路定数（`config/line_constants.yaml`）、線ごとの導体数（`data/reference/conductor_counts.jsonl`）、変電所ごとの変圧器の台数（`data/reference/transformer_bank_counts.jsonl`）、容量の代表値（`config/transformer_capacity_by_pair.json`）。元の表は再配布できないので、clone からは作り直せません。書いてあるのは級や組ごとの中央値と、導体数・台数だけです。作る道具は `scripts/build_line_constants.py --write` と `scripts/score_transformer_topology.py`（`--help` に書き出しの引数）で、公表の表を取り直したときと、正典の変電所や線名を直したときに流します。
- **再配布できない公表の原本は読みません**（2026-12-24〜）。公表で確かめた接続・電圧・回線数は、足した線と変電所のファイルと、基底の OSM の地物に付けた属性（`_src:*`・`_srcurl:*`）に、出どころつきで入れてあります。前は回線数（介入 #44）が原本か台帳を読んでいました。
- **正典は実行日に依りません**。注記の日付は介入の採用日（固定）です。台帳に実行時刻は書きません。
- **入力が欠けていたら止めます**（2026-10-26・issue #97）。`regenerate_all` は最初に、git が追跡している `data/`・`config/` のファイルが全部手元にあるかを確かめ、消えたものや sparse checkout で外したものがあれば作り直さずに終わります（`--allow-missing-inputs` で続けられますが、結果は正典と一致しません）。読む側の多くは「無ければ空」で黙って進むためです。ZIP で取った（git が無い）ときは確かめられないので、その旨をログに出して続けます。

### 潮流・N-1・MATPOWER・CIM まで作り直す

```bash
PYTHONPATH=. python scripts/regenerate_all.py            # 全段(4 本並列で約 6 分)
```

- 公開値と同じにするには、**地点需要（介入 #30）の表**が要ります。各社の系統情報公表の潮流実績から作る表で、再配布できないので、各自で取ります。

  ```bash
  python -m scripts.fetch_system_disclosure --kind flow_actual   # 各社の公表ページから取得(約 2〜12 分)
  python scripts/convert_chubu_flow.py                          # 中部は Excel 公表なので CSV に直す(約 1 分)
  python scripts/parse_point_demand.py                          # → data/external/system_disclosure/normalized/point_demand.csv
  PYTHONPATH=. python -m scripts.check_point_demand_stamp       # 公開値と同じ表か(違えば事業者ごとに示す)
  ```

- 表が無ければ、落とさずに**ピン留めなし**（#30 を切ったのと同じ）で組みます。そのことは実行のログに出ます。地域の合計需要は同じですが、観測のある約 70 局の周りの配り方が公開値と違います。
- 公表のファイルは各社が差し替えることがあります。取った日は `data/realtime/system_disclosure_provenance.jsonl`（毎時の処理）か `data/external/system_disclosure/provenance.jsonl` に、sha256 と一緒に残ります。
- **公開値がどの表から作られたか**は、`docs/data/MODEL_VERSION.json` の `external_inputs.point_demand` と `dist/matpower_national/meta.json` の `point_demand` に、表の sha256・行数と事業者ごとの行数・sha256 で残ります（地点ごとの値は載せません）。手元の表が同じかは次で確かめられます（2026-10-26）。

  ```bash
  PYTHONPATH=. python -m scripts.check_point_demand_stamp   # 同じなら rc=0。違えば、違う事業者と行数を出す
  ```

- **同じ表なら、潮流と N-1 の出力は OS によらず再現します**（2026-10-26、macOS と Linux の clone で確認。`docs/reports/point_demand_refresh_2026-10-26.md`）。潮流の線・バス・地図の層はバイト一致です。違うのは実行の記録（日付・git の版・生成時刻・所要時間）だけです。
- Linux の clone で上の 4 行を流すと、地点需要の表は公開値と同じになりました（2026-10-26 時点。各社が公表を差し替えると変わります）。

### 正典を変えた PR でやること（2026-12-24 に書き直した）

正典（`docs/data/built/`）の網を変えたら、正典から作る出力を全部作り直してから PR にする。公開している出力がどれも同じ網から作られていて、コードから同じ値になることを確かめるための手順。

線路定数や潮流の組み方だけを変えたときも、1 から同じ順に流す。正典は変わらないので CI の `reproduce-canon`（`--light`）では気づけず、流し忘れると、潮流・N-1・MATPOWER・CIM の出力が前の値のまま残る。

1. **正典と、続けて作る出力を作り直す** `PYTHONPATH=. python scripts/regenerate_all.py`（4 本並列で約 6 分）
   - 段ごとに読むファイルと書くファイルを `STEP_IO` に書いてあり、互いに関係の無い段は並列に流す（`--jobs`、既定は 4 本まで）。1 段でも失敗したら先へ進まず、終了コード 1 で終わる
   - 段のスクリプトを直したら `--check-io` を付けて流す。`STEP_IO` に無い読み書きがあれば終了コード 1 になる
   - CI の `reproduce-canon` は `--light` を流し、コミットした出力とバイト一致することを確かめる
2. **ほかの派生物を作り直す** `PYTHONPATH=. python scripts/regenerate_derived.py`（全部が古いとき、4 本並列で約 6 分）
   - 地図のタイル、README と目録の数、デモ、潮流マップの基準、つながりの点検、数値の Ybus、感度、図、島の潮流の検査のうち、前に作ったときから入力（正典・設定・スクリプト）が変わった物だけを流す
   - `--list` で一覧と、古い物の理由が出る。`--check` は、古い物があれば終了コード 1 になる。作ったときの入力の sha256 は `docs/data/derived_fingerprints.json` に入るので、出力と一緒にコミットする
   - git の外の入力（公表の表、鉄塔つきの OSM の抽出 `AJG_OSM_RAW_TOWERS`）が無い環境では、その段だけ理由を出して飛ばす。飛ばした物は、`--check` に古いと出続ける
3. **日別断面を新しい網に合わせる**（2 のあと `day_flows` が古いと出たとき）。線の鍵がどれだけ残るかを `scripts/rekey_day_flows.py --old-ref <作り直す前のコミット>` で見て（`--write` を付けなければ書き換えない）、どちらかを選ぶ
   - ほとんど残る（網の一部だけを直した）: `--skip <計算し直す日> --write` で並べ直す。値は当時の計算のまま
   - 残らない（網を組み直した）: `scripts/regenerate_derived.py --days` で、公開ページに載る直近 30 日を計算し直す（1 日 6〜8 分、`--jobs` 本ずつ並列）。全部の日ができてから入れ替え、使えた公表の実績がいまの断面より少ない日があれば入れ替えない。途中で失敗したら、もう一度流せば残りの日だけを計算する。公表の実績の置き場は `AJG_OCCTO_DIR`・`AJG_HKS_DIR`。それより前の日は当時の計算のまま残す（ページには載らない）
   - 毎時の処理が今日と昨日の断面を書き換えるので、マージの前に main を取り込む
4. **人が見る**
   - デモのページ（`docs/demos/`）を、ブラウザで場面ごとに開いて見る
   - 2 の `disclosed_connections` の出力で、公表のとおりにつながっている組の数が減っていないか
   - 試験や文書に控えた数が変わったら、理由を確かめてから直す: `tests/test_canonical_islands.py`・`tests/test_gen_attach_modes.py`・`tests/test_junction_trafos.py`、関門のしきい値 `scripts/ci/verify_matrix.py`、`docs/OSM_ROUTES.md` の表

前は 2 と 3 を人が一覧を見て 1 本ずつ流していて、抜けた物が前の網の値のまま残った（2026-11-15 に日別断面、2026-12-24 に点検・突合・数値の Ybus・感度・Ybus の図の 5 種類）。

### 残っていること

- 基底の OSM は 2026-12-21 の断面。取り直すときは `scripts/osm_refresh_inplace.py`（元の並び順を変えずに更新し、新しい地物は末尾に足す）。前の取り直しの調べは `docs/reports/osm_refresh_survey_2026-10-24.md`。
- README の動く絵（`scripts/make_readme_gifs.py`）は 2026-10-21 に撮ったもので、前の網が映っている。公開のページを撮るので、新しい網が公開されてから撮り直す。

---

以下の 0〜7 節は 2026-06 の旧系譜（地域別のスナップ済みの網・`ajgrid solve`）の手順です。記録として残しています。8〜10 節は
いまも使っている仕組み（Snakemake の DAG・OSM の断面の日時・潮流の関門）の説明です。


fresh clone から本プロジェクトの全ヘッドライン数値を再現する完全レシピ。
**正本はDB**（`ajgrid db ingest` が raw + キュレーション資産を完全復元）であり、
潮流パイプラインはファイルを介さず DB から直接再現できる。

## 0. セットアップ

```bash
git clone https://github.com/lutelute/All-Japan-Grid && cd All-Japan-Grid
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m pytest -q          # 950 passed が基準線
```

## 1. DB再構築（機械的更新の起点）

```bash
ajgrid db ingest             # data/*.geojson + data/db/enrichments.jsonl(キュレーション正本)
                             # → data/grid.db (66,177 features + 232k curated rows)
ajgrid coverage              # 来歴カバレッジ（検証済 vs 合成の正直な内訳）
```

## 2. 潮流計算（DBのみから再現）

```bash
ajgrid solve kansai --reconnect --source db --backbone   # AC収束・vm≥0.86
ajgrid solve tokyo  --reconnect --source db              # フルモデル
```

`--source db` はファイル構築と**完全同一**の網を構成する
（回帰テスト `tests/test_db_source_build.py` が同一性をpin）。

## 3. KPI・回帰（改善はすべてこの物差しで測る）

```bash
ajgrid validate --topology --all --solve --backbone \
    --json /tmp/now.json --baseline docs/reports/topology_backbone_stack_2026-06-11.json
```

ヘッドライン（**2026-06-11 当時値**・当時の committed JSON と一致するはず。現状値は §8 の検証行列と `docs/reports/uc_pf_built_*_2026-09-02.json` を正とする）:
backbone/フル両モデル **AC 10/10**・backbone vm_min ≥0.86・合成線率 関西2.0%。

## 4. 外部データ（再配布不可 → 各自取得、コマンドは下記）

```bash
# 関西送配電 空容量CSV（毎日更新）
curl -L -o data/external/kansai_td/154kv_more_line.csv \
  https://www.kansai-td.co.jp/interchange/takusou/pdf/154kv_more_line.csv
# 東電 潮流実績（FY2024通年・基幹）: zipはCP932名 → scripts参照 or 手動展開
curl -A "Mozilla/5.0" -o data/external/tepco/tyouryu_kikan.zip \
  https://www.tepco.co.jp/pg/consignment/system/pdf/tyouryu_kikan.zip
# 国土数値情報 P03(発電施設)は、利用条件が「非商用」なので 2026-12-24 から使わない(公開データは ODbL)
# OCCTO 公表API（30分値・保持~14ヶ月）
python scripts/fetch_occto_kohyo.py --from 2025-04-01 --to 2026-06-09
# 開示集計のDB化（境界回廊の実測重み付け & --from-db 検証が有効になる）
PYTHONPATH=. python scripts/db/calibrate.py   # → measured_line_stats + measured_bus_loads
# 国勢調査2020 1kmメッシュ人口（e-Stat、出典明記で利用可。残余需要のspatial=population用）
python scripts/fetch_estat_mesh.py            # → data/external/estat/ (関東12メッシュ)
```

## 5. 外部検証（誠実指標）

```bash
python -m src.validation.external_match kansai \
    --csv data/external/kansai_td/154kv_more_line.csv      # 名前recall等
python -m src.validation.external_tepco                    # 帯別接続recall(trunk/154/66)
python -m src.validation.external_tepco --flows --backbone 0   # 3層内部ρ(フルモデル)
python -m src.validation.external_tepco --flows --backbone 0 --from-db
                                # ↑calibrate済DBから同じ物差しを再現(CSV直読み不要)
```

注意: 外部CSVは更新され続けるため、recall/ρは取得日でわずかに変動する。
committed スコアカード（docs/reports/external_*_2026-06-1*.json）が当時値の正本。

## 6. 成果物の再生成

```bash
bash scripts/regen_powerflow_snapped.sh --promote   # ライブマップ(docs/data/powerflow)
PYTHONPATH=. python scripts/export_cim_level2.py --verify   # CIM L2 + cim2pp往復
PYTHONPATH=. python scripts/validate_cgmes.py --all          # 書いた CIM の参照と番号の検査(dist/cim_canonical)
PYTHONPATH=. python scripts/gen_cim_national_pf.py  # 国家PF図(需要スケール無し)
PYTHONPATH=. python scripts/export_other_freq_layer.py      # 他周波数参考レイヤ
ajgrid solve national                                # 全国ゾーナル(westはDC)
```

## 7. 決定論の注意

- ビルダー・ディスパッチ・縮約は全て決定論（乱数不使用）。同一入力→同一網
- 唯一の非決定要素は**外部データの取得日**（OSM再fetch・各社CSV・OCCTO窓）。
  キュレーションは enrichments.jsonl（git追跡）に在るため再fetchでも保全される
- 各改善の判断根拠とKPI変化は `docs/reports/IMPROVEMENT_LOG.md`（モデル名つき台帳）

## 8. ワンコマンド再現DAG（Snakemake・2026-09-02）

`regenerate_all.py` の STEPS を**ファイル/センチネル依存の DAG**として `Snakefile` に
宣言し直した（ロジックの再実装はせず既存スクリプトを呼ぶだけ）。正典 `docs/data/built/all.json` は
`build_editor_data` が基底から一度に組む。そのあと `substation_properties` が変電所の属性（`sub_props`）を同じファイルに
書き足すので、この 2 段の順序はファイル時刻では表せず、`.stamps/` のセンチネルで固定する。段ごとの読み書きの一覧の本物は
`scripts/regenerate_all.py` の `STEP_IO` で、並列に流したいときもそちらを使う。

```bash
uv run --with snakemake --no-project snakemake -n --cores 1     # dry-run（実行計画）
uv run --with snakemake --no-project snakemake light --cores 1  # 軽い再現: editor + static のみ
uv run --with snakemake --no-project snakemake --cores 1        # 全再生成（重い・数十分）
uv run --with snakemake --no-project snakemake --rulegraph --cores 1 \
  | PYTHONPATH=. python3 scripts/ci/render_rulegraph.py --out docs/figures/dag.svg
```

![再現DAG](figures/dag.svg)

- 図は `graphviz(dot)` 無しで描く（`scripts/ci/render_rulegraph.py`・networkx+matplotlib）。
  `dot` がある環境なら `snakemake --dag | dot -Tsvg` でも同じ。
- **含めないもの**: raw OSM の再取得（Overpass）。基底は git にある `data/<地域>_{lines,substations,plants}.geojson` で、
  取り直しは明示操作（`scripts/osm_refresh_inplace.py`）。`substation_properties` だけの再実行は、`build_editor_data` の
  結果に対して行う（`all.json` から作り直すのが正）。
- 形の回帰: `tests/test_repro_dag.py`（rule の存在・センチネル連鎖の順序・輸出の built_ready 依存）。

## 9. OSM の断面の日時

基底 `data/<地域>_{lines,substations,plants}.geojson`（10 地域 × 3 層の 30 ファイル）の先頭には、OSM のどの時点の断面から
作ったか（`fetched_at`）があります。`scripts/record_osm_snapshot.py` がその範囲を集めて、`docs/data/MODEL_VERSION.json` と
`datapackage.json` の `osm_snapshot` に書きます。

```bash
PYTHONPATH=. python3 scripts/record_osm_snapshot.py --check   # 表示だけ
PYTHONPATH=. python3 scripts/record_osm_snapshot.py           # 両方のファイルに書く(何度流しても同じ)
```

いまの値は **2026-12-21T21:22:51Z**（30 ファイルとも同じ）です。OSM を取り直したら流します。流し忘れは
`tests/test_repro_dag.py` が見つけます。

2026-12-24 まで、この道具は手元に残っていた Overpass の生の応答（`data/osm_raw/*.json`）の時刻を読んでいました。基底を
2026-12-21 の断面に更新したあとも、残っていた 6 月の応答から「2026-06-15T13:35:44Z 〜 14:25:30Z」と書き続けていたので、
基底そのものを読む形に直しました。`ajg-v1.6.0`（2026-12-23）までの `osm_snapshot` は、この古い値です。

## 10. 検証行列 CI（`.github/workflows/verify.yml`・2026-09-02）

`ci.yml`（pytest）は単体のピンを守るが、「正典から**フル AC 潮流が実際に解けるか**」は
2026-06-27〜09-01 の 2 か月間、誰も見ていなかった（08-16 基底刷新で北海道 cap 318% が
CI の赤の中に埋もれた教訓）。`verify.yml` は毎 push（realtime/flow_map/papers/md は除外）・
PR・週次で **okinawa と hokkaido のピーク断面フル AC** を解き、
`scripts/ci/verify_matrix.py` が閾値でゲートする。east/west フルは重いので載せない。

```bash
PYTHONPATH=. python3 scripts/uc_to_pf_built.py --islands hokkaido okinawa --out out/verify_matrix.json
PYTHONPATH=. python3 scripts/ci/verify_matrix.py --report out/verify_matrix.json
```

しきい値と、それを決めたときの記録（2026-09-02 の網。いまの網の値は CI の artifact にあります）:

| 島 | 断面 | 実測（2026-09-02 @55482eb） | 閾値 |
|---|---|---|---|
| hokkaido | h18 ピーク | AC conv・vm_min 0.8555・slack 820.8 MW・served 1.0（831 バス） | vm_min ≥0.83・slack ≤1,200・served ≥0.99・solver==ac |
| okinawa | h11 ピーク | AC conv・vm_min 0.9611・slack 111.2 MW・served 1.0（100 バス） | vm_min ≥0.94・slack ≤200・served ≥0.99・solver==ac |

手元の所要時間: UC 求解 + 2 島構築 + 潮流で **51 秒**（M4 Max）。CI には銘板
（`data/structures/`・gitignore）が無く hokkaido の銘板 1 基がヒューリスティック容量へ
戻るが、閾値はその差も余裕の内（下記 §10.1）。`dc_fallback` は不合格（solver==ac 必須）。
結果 JSON と Markdown 要約は artifact `verify-matrix-<sha>` に 30 日保存。

### 10.1 CI 同等条件（銘板無し）の実測

`data/structures/` を読まない条件（`run_full_powerflow_from_db._NAMEPLATES_CACHE = {}`）で
同じ 2 島を解いた結果（2026-09-02 @55482eb）:

| 島 | 銘板 | 結果 | 差分 |
|---|---|---|---|
| hokkaido h18 | 0 基（1 基がヒューリスティックへ） | AC conv・vm_min 0.8555・slack **824.1** MW | slack +3.3 MW・vm_min 不変 |
| okinawa h11 | 0 基（元から 0） | AC conv・vm_min 0.9611・slack 111.2 MW | 不変 |

ゲートは両条件で PASS。閾値を更新するときは、この表と committed JSON の両方を根拠に
「余裕」を明示すること（実測値そのものを閾値にすると基底更新のたびに赤くなる）。
