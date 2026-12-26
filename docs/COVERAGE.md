# Coverage — provenance & validation snapshot / 来歴・検証カバレッジ

**正直な精度を一目で.** このモデルは「地図からの接続＋計算と中央値で決めた電気定数」でできている。本書は、そのうち
**電力会社の公表資料で裏付けられた部分**がどれだけあるかの控え。いまの値は `ajgrid coverage`(DB を読むだけ)で
いつでも作り直せる。

> Honest accuracy at a glance. Regenerate the live figures any time with
> **`ajgrid coverage`** (reads `data/grid.db`; rebuild it with `ajgrid db ingest`).

**2026-12-26 の値**

```
Raw features: 72,698  (substations 7,750 / lines 41,660 / plants 23,288)

Backed by the tables the transmission operators publish (一般送配電 10 社の公表資料):
  lines       : 19,871  (47.7%)   the rest (52.3%) rests on OSM tags or on rules
   ├ line name                             : 15,157
   ├ frequency                             : 7,545
   ├ number of circuits                    : 5,024
   └ voltage                               : 3,780
  substations : 4,853  (62.6%)   the rest (37.4%) rests on OSM tags or on rules
   └ voltage classes in the published list : 4,821
```

線と変電所の数は、地域ごとのファイルの数(境の設備は両方の地域に入る)。

## 何が公表で裏付けられ、何が仮定か / Backed vs assumed

| 対象 | 状態 | 根拠 |
|---|---|---|
| 変電所どうしの接続 | 公表の 9,212 組のうち **9,200 組**が、モデルで同じ電圧の線だけを通ってつながる | 各社の公表の区間([報告](reports/network_completion_2026-12-24.md)、`scripts/check_disclosed_connections.py`) |
| 線の回線数 | 公表と比べられる 61,849 km の **97.2%** が一致。正典の延長 83,707 km の 95.7% に根拠がある(OSM のタグ 60.3%・公表 32.7%・電線の本数 2.5% ほか) | 枝の `par_src`、介入 #85 |
| 1 相の導体数 | 架空の延長の **67%** に根拠がある(公表のインピーダンスと設備容量 44%・OSM の `wires` 23%)。ほかは電圧の級の普通の数 | 枝の `wires_src`、介入 #90 |
| 地中か架空か・道筋 | 地中と水底は 4,701 km。道筋が推定(道路に沿わせたか直線)なのは 4,552 km(5.4%) | 枝の `cable_km`・`est_km`、介入 #91 |
| 変電所の電圧の級 | OSM の変電所 7,750 のうち 4,821(62.2%)が公表の一覧に載っている | `listed_voltage`、介入 #73 |
| 変圧器の台数 | 正典の変電所の敷地 8,289 のうち **5,795**(69.9%)に、公表の台数がある | `data/reference/transformer_bank_counts.jsonl`、介入 #92 |
| 変圧器の容量 | 電圧の組ごとの、公表の 1 台の容量の中央値 × 台数(変電所ごとの値ではない) | `config/transformer_capacity_by_pair.json`、介入 #50・#92 |
| 発電所の容量 | 潮流に入る 236,547 MW の **98.8%** が、分かっている値(残りは既定値) | [`reports/generation_fleet_audit_2026-12-26.md`](reports/generation_fleet_audit_2026-12-26.md) |
| 公表に載っていない接続・位置 | OSM・国土地理院の地図・航空写真・規則 | 線の `supplement_source`、変電所の `position_source`、[介入台帳](MODEL_INTERVENTIONS.md) |
| **線路の R・X・B と許容電流** | **全網が計算値と中央値**(1 本ごとの値ではない)。X と B は導体の並び・導体数・地中か架空か・周波数から、抵抗と許容電流は公表値の会社・級・導体数ごとの中央値 | `config/line_constants.yaml`、介入 #89 |
| **変圧器のインピーダンスとタップ** | **全網 100% が標準値** | 電圧の組ごとの文献の典型値 |

## 限界（必読）/ Hard limits

- **電気の計算の結果を、実際の設備の運用の判断に使えない.** R/X/B と変圧器の定数は、計算値・中央値・標準値で、
  個別の設備の値ではない。傾向や比べるための値としては意味がある([VISION.md](VISION.md) §2)
- **ふだん開いている点を入れていない.** 東京電力の公表の系統図には印があるが、モデルはまだ全部つながった網として
  解いている。都市の 275 kV や 66 kV の環の流れは、実際と違う
- **公表資料が裏付けるのは、接続・電圧・回線数・導体数・変圧器の台数と、定数の中央値まで.** 1 本ごと・1 台ごとの
  電気の定数ではない
- 実際の電気定数を入れるには、事業者・OCCTO との連携が要る([ENGAGEMENT.md](ENGAGEMENT.md))

発電所の裏付けに使っていた国土数値情報 P03(発電施設)は、利用条件が「非商用」なので、2026-12-24 に外した。
発電所の場所・名前・容量は、OSM と会社の公表に置き換えた(`data/reference/plant_layer_fixes.jsonl`)。
