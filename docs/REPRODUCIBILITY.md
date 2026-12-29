# 再現手順 — Reproducibility Recipe

## いまの正典を clone から作り直す（2026-10-24〜）

正典 `docs/data/built/all.json` は、**clone しただけ（git の外のデータなし）で作り直せて、コミットしてあるものとバイト一致します。** CI のジョブ `reproduce-canon` が、push と PR のたびに同じことを確かめます。

```bash
git clone https://github.com/lutelute/All-Japan-Grid && cd All-Japan-Grid
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
PYTHONPATH=. python scripts/regenerate_all.py --light    # 正典と地図の出力(約 2 分・pandapower 不要)
git diff --stat -- docs/data/built/all.json              # 何も出なければ一致
```

### 何から作っているか

再生成を 1 回流して、開いたファイルを全部記録して確かめました（2026-10-24、Python の audit hook）。

- **git で追跡しているもの**: 基底の OSM（`data/*_{lines,substations}.geojson`）、出典の台帳（`data/reference/`）、設定（`config/`）など 83 本。
- **手順の中で作るもの**: 変電所の構造 DB（`data/structures/`）。基底の OSM から作り、決定的です（最初の段 `build_structures`）。
- **台帳で置き換えるもの**: 介入 #44（回線数の出典補完）は、各社の公表の原本（再配布不可）を読みます。原本が手元に無ければ、追跡している台帳 `data/reference/circuit_counts.jsonl` だけから同じ枝に同じ回線数を当てます。原本から作ったときとバイト一致することを確かめてあります。
- **正典は実行日に依りません**。注記の日付は介入の採用日（固定）です。台帳に実行時刻は書きません。
- **入力が欠けていたら止めます**（2026-10-26・issue #97）。`regenerate_all` は最初に、git が追跡している `data/`・`config/` のファイルが全部手元にあるかを確かめ、消えたものや sparse checkout で外したものがあれば作り直さずに終わります（`--allow-missing-inputs` で続けられますが、結果は正典と一致しません）。読む側の多くは「無ければ空」で黙って進むためです。ZIP で取った（git が無い）ときは確かめられないので、その旨をログに出して続けます。

### 潮流・N-1・MATPOWER・CIM まで作り直す

```bash
PYTHONPATH=. python scripts/regenerate_all.py            # 全段(約 11 分)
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

### 正典を変えた PR でやること（2026-11-17 にまとめた）

正典（`docs/data/built/`）の網を変えたら、正典から作るほかの出力も作り直してから PR にする。
2026-11-15 の #64（22・33 kV の級）で 7 を抜かし、翌日から日別断面の北海道が出なくなった（線の 85.3% しか当たらず書き出しを止める）。

1. `regenerate_all.py` を 2 回（断片の回収 #34 が前回の出力を読むので、2 回目を採る）。3 回目で正典がバイト一致することを見る
2. 地図のタイル `scripts/build_map_gl_tiles.py`
3. OCCTO のつなぎ `docs/data/flow_map/occto_lines.json` の bridges（`export_occto_today.bridges`）
4. README の数 `python -m cogapp -I . -r README.md`
5. 週次の島の試験 `AJGRID_SLOW_TESTS=1 pytest tests/test_canonical_islands.py` の記録と、`tests/test_gen_attach_modes.py` の釘
6. desk のデモ `scripts/build_desk_demos.py`（ブラウザで場面ごとに開いて見る）
7. **潮流マップの基準** `PYTHONPATH=. python scripts/export_flow_map_data.py`（`flows_<島>.geojson`・`gens_<島>.geojson`・`meta.json` の署名）。
   過去の日別断面は署名が合わなくなるので、`scripts/rekey_day_flows.py --old-ref <作り直す前のコミット> --skip <計算し直す日> --write`
   で線の鍵で並べ直し（値は当時の計算のまま）、直近の日は `scripts/export_day_flows.py --date <日>` で計算し直す
   （公表データの置き場は `AJG_HKS_DIR`・`AJG_OCCTO_DIR`）。毎時の処理が今日と昨日の断面を書き換えるので、マージの前に main を取り込む

   基準を作り直すと、**UC の 24 時間値（`p24`・`ld24`）は全線から消える**。続けて次の順で入れ直す（2026-11-17 にこの段を抜かし、
   12-30 まで UC 代表日の画面が 24 時刻とも同じ値だった。`docs/reports/uc_24h_2026-12-30.md`）。

   1. 上の基準（`export_flow_map_data.py`）
   2. UC の 24 断面を、いまの網で解く。答えは `data/uc/uc_answer_fy2023r2.json` に置いたものを使う（無ければ解いて書く）。
      `PYTHONPATH=. python scripts/uc_to_pf_built.py --islands hokkaido east west okinawa --all-hours --uc-solution data/uc/uc_answer_fy2023r2.json --dump-line-flows docs/data/powerjp`
      （`docs/data/powerjp/` は git の外。島ごとに分けて回してよい。交流で解けなかった時刻は「! 交流で解けず」の行と `dc_fallback_hours` に出る。rc と `converged` では分からない）
   3. `python scripts/merge_powerjp_timeseries.py`（線の鍵で結合。1 線でも値が無いか、交流で解けていない時刻があれば、何も書かずに rc 1 で止まる。
      2026-12-30 の値は西の 17〜19 時が直流で、わけを確かめて `--allow-dc` で入れた）
   4. `python scripts/slim_flow_map.py`。UC の答えを解き直したときは、右下の稼働率の表も
      `PYTHONPATH=. python scripts/export_flow_map_data.py --uc-utilization` で同じ答えにそろえる（基準の書き出しでは、置いてある答えから一緒に作る）
   5. `PYTHONPATH=. python scripts/export_obs_compare.py`（観測との突き合わせ。公表の表が要る。UC の値が空なら書かずに止まる）
   6. `pytest tests/test_uc_24h.py tests/test_flow_map_integrity.py`
8. 検証の関門 `scripts/ci/verify_matrix.py`（北海道・沖縄の 18 時と 11 時）の記録

### 残っていること

- 基底の OSM（08-16 に取得）の取り直しの手順は `docs/reports/osm_refresh_survey_2026-10-24.md`。

---

以下は 2026-06 の旧系譜（地域別のスナップ済みの網・`ajgrid solve`）の手順です。記録として残しています。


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
# 国土数値情報 P03（発電施設GML; zip内部名はCP932→python zipfileで展開)
curl -A "Mozilla/5.0" -o /tmp/P03-13.zip https://nlftp.mlit.go.jp/ksj/gml/data/P03/P03-13/P03-13.zip
# → data/external/P03-13/P03-13-g.xml に展開後:
PYTHONPATH=. python scripts/db/enrich.py --p03 data/external/P03-13/P03-13-g.xml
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
PYTHONPATH=. python scripts/validate_cgmes.py --all --dir dist/cim_level2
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
宣言し直した（21 ルール・ロジックの再実装はせず既存スクリプトを呼ぶだけ）。
介入適用群（#28/#29/#34/#35/#36 …）は `docs/data/built/all.json` を in-place で
変異させるため、ファイル時刻では依存を表現できず `.stamps/` のセンチネルで順序を固定する。

```bash
uv run --with snakemake --no-project snakemake -n --cores 1     # dry-run（実行計画・21ジョブ）
uv run --with snakemake --no-project snakemake light --cores 1  # 軽い再現: editor + static のみ
uv run --with snakemake --no-project snakemake --cores 1        # 全再生成（重い・数十分）
uv run --with snakemake --no-project snakemake --rulegraph --cores 1 \
  | PYTHONPATH=. python3 scripts/ci/render_rulegraph.py --out docs/figures/dag.svg
```

![再現DAG](figures/dag.svg)

- 図は `graphviz(dot)` 無しで描く（`scripts/ci/render_rulegraph.py`・networkx+matplotlib）。
  `dot` がある環境なら `snakemake --dag | dot -Tsvg` でも同じ。
- **含めないもの（正直に）**: raw OSM の再取得（Overpass）。`data/osm_raw/` の断面
  （下記 §9）を基底とし、再取得は明示操作。変異チェーンの途中だけの `--forcerun` は
  中間状態になるため非推奨（`build_editor_data` から作り直すのが正）。
- 形の回帰: `tests/test_repro_dag.py`（rule の存在・センチネル連鎖の順序・輸出の built_ready 依存）。

## 9. OSM 断面時刻（osm3s・2026-09-02）

Overpass 生レスポンス（`data/osm_raw/*.json`）の `osm3s.timestamp_osm_base` を走査し、
`docs/data/MODEL_VERSION.json` と `datapackage.json` に `osm_snapshot` として刻印する。

```bash
PYTHONPATH=. python3 scripts/record_osm_snapshot.py --check   # 表示のみ
PYTHONPATH=. python3 scripts/record_osm_snapshot.py           # 両ファイルに刻印（冪等）
```

刻印済みの値（2026-09-02 実測）: **2026-06-15T13:35:44Z 〜 14:25:30Z**、
時刻が読めたファイル 76 / 読めなかったもの 2（`n_files_without` に計上）。

**被覆の限界**: これは在庫の生レスポンスが写した断面時刻であって、基底
`data/*_lines.geojson` が抽出された瞬間そのものではない（geojson 変換時に osm3s が
落ちるため、過去の抽出時刻は復元できない）。以後の OSM 再取得で「生レスポンスを
`data/osm_raw/` に保存してから変換する」運用を守れば、本スクリプトの再実行だけで更新される。

## 10. 検証行列 CI（`.github/workflows/verify.yml`・2026-09-02）

`ci.yml`（pytest 1,260 本）は単体のピンを守るが、「正典から**フル AC 潮流が実際に解けるか**」は
2026-06-27〜09-01 の 2 か月間、誰も見ていなかった（08-16 基底刷新で北海道 cap 318% が
CI の赤の中に埋もれた教訓）。`verify.yml` は毎 push（realtime/flow_map/papers/md は除外）・
PR・週次で **okinawa と hokkaido のピーク断面フル AC** を解き、
`scripts/ci/verify_matrix.py` が閾値でゲートする。east/west フルは重いので載せない。

```bash
PYTHONPATH=. python3 scripts/uc_to_pf_built.py --islands hokkaido okinawa --out out/verify_matrix.json
PYTHONPATH=. python3 scripts/ci/verify_matrix.py --report out/verify_matrix.json
```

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
