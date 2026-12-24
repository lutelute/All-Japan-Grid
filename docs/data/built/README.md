# 正典モデル（`docs/data/built/`）の読み方

潮流・N-1・需給・動態・地図のどれも、ここにある網を読みます。元の地物（OSM と、足した線・変電所）から
`scripts/build_editor_data.py` が組み、`scripts/regenerate_all.py` の途中で変電所の構成が書き足されます。
置いた仮定は[介入台帳](../../MODEL_INTERVENTIONS.md)に、作り直し方は[再現の手順](../../REPRODUCIBILITY.md)にあります。

*The canonical network every solver and map reads. `all.json` is the national network and the one to use.*

## ファイル

| ファイル | 中身 |
|---|---|
| **`all.json`** | **全国の網。使うのはこれです** |
| `<地域>.json` | 地域ごとに組んだ網。エディタが地域を開くときに使います |
| `index.json` | 作った網の規模（点・枝・つながった塊の数） |
| `regions_bbox.json` | 地域の抜き出しの四角の範囲 |

**地域別ファイルを足し合わせて全国にしないでください。** 抜き出しは四角いので、境の設備は隣の地域のファイルにも
入っています（2026-12-24 の版で、地域別の点の計は 23,030、全国は 19,271）。`all.json` では写しを 1 つに
まとめてあり（介入 #58〜#60・#75）、点の `region` は、その場所の供給区域です。

## 点（`nodes`）

変電所は、電圧の級ごとに 1 点です。同じ変電所の点は座標が同じです。

| 欄 | 中身 |
|---|---|
| `id` | 作ったときの通し番号。**作り直すと変わります**。控えには `uid` を使ってください |
| `uid` | 元の設備の番号。変電所だけにあります。`w…`・`n…`・`r…` は OSM の way・node・relation、`agj:s:<地域>:<名前>` は足した変電所。作り直しても変わりません |
| `lat`・`lon` | 座標（小数 5 桁） |
| `kv` | 電圧の級（kV）。0 は不明 |
| `sub` | 1 は変電所・開閉所などの設備、0 は線の分岐点 |
| `name` | 名前。級が 2 つ以上ある変電所は末尾に `66kV` のように付きます |
| `region` | 供給区域（10 地域） |
| `main` | 1 は、その同期系のいちばん大きなつながりに入っている点 |
| `deg` | 線でつながった隣の点の数 |
| `kind` | 需要を配らない敷地の種類。`plant`・`generation`（発電所の構内）、`switching`（開閉所）、`transition`（架空と地中の境）、`converter`・`compensation`（介入 #82） |
| `plants` | ここから送り出す発電所の番号（介入 #83） |
| `no_transformer` | 1 は、電圧の違う母線があっても変圧器が無い敷地（介入 #87） |
| `src` | 補った欄の出どころ `{欄: {src, url}}` |
| `sub_props` | 変電所の構成（`kv` 母線の級、`lines` 引き込む線、`circuits` 回線、`trafo` 変圧器）。`all.json` だけ |

設備の点は `uid` と `kv` で 1 つに決まります。例外は、50 Hz と 60 Hz の両方に点を持つ所（佐久間発電所・
新信濃変電所と、糸魚川の 2 か所）で、`region` も合わせて見ます。

## 枝（`edges`）

| 欄 | 中身 |
|---|---|
| `id` | `{端}~{端}@{級}`。端は変電所なら `uid`、分岐点なら座標。同じ 2 点を結ぶ別の線は `#2`・`#3`。作り直しても変わりません。`all.json` だけ |
| `a`・`b` | 両端の座標 `[緯度, 経度]`。**点の番号は持ちません。** 着く点は、同じ座標にある点のうち級の同じもの（`src/powerflow/connectivity.py` の `pick_class`） |
| `kv` | 電圧の級（kV）。0 は不明 |
| `par` | 回線数 |
| `name` | 線の名前 |
| `ways` | もとになった線の番号。`w…` は OSM、`agj:l:…` は足した線、`p:緯度,経度` は番号の無い線（先頭の座標）。変電所の構内のつなぎなどには無い |
| `path` | 線の形 `[緯度, 経度]` の並び。無ければ両端を結ぶ直線 |
| `main` | 両端とも `main` が 1 |
| `tie` | 1 は、地域間連系線の境を 1 本で表した枝 |
| `dc_tie`・`disclosure` | 直流連系線（紀伊水道）と、その根拠 |

潮流の網（`src/powerflow/full_from_built.py`）では、点の `id` が `net.bus`、枝の `id` が `net.line` の `canon_id` に
写ります。解いた結果は、名前ではなくこれで同じ版の `all.json` と突き合わせてください。版をまたいで控えるときは、
点の `id` を `uid` と級に置き換えます。

```python
import json
grid = json.load(open("docs/data/built/all.json"))
subs = {(n["uid"], n["kv"]): n for n in grid["nodes"] if n["sub"]}
```
