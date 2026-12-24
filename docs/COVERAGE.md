# Coverage — provenance & validation snapshot / 来歴・検証カバレッジ

**正直な精度を一目で.** このモデルは「地図からの接続＋標準値の電気定数」でできている。本書は、そのうち
**電力会社の公表資料で裏付けられた部分**がどれだけあるかの控え。いまの値は `ajgrid coverage`(DB を読むだけ)で
いつでも作り直せる。

> Honest accuracy at a glance. Regenerate the live figures any time with
> **`ajgrid coverage`** (reads `data/grid.db`; rebuild it with `ajgrid db ingest`).

**2026-12-24 の値**

```
Raw features: 72,698  (substations 7,750 / lines 41,660 / plants 23,288)

Backed by the tables the transmission operators publish (一般送配電 10 社の公表資料):
  lines       : 18,721  (44.9%)   the rest (55.1%) rests on OSM tags or on rules
   ├ line name                             : 14,701
   ├ frequency                             : 7,545
   ├ number of circuits                    : 4,257
   └ voltage                               : 3,350
  substations : 4,812  (62.1%)   the rest (37.9%) rests on OSM tags or on rules
   └ voltage classes in the published list : 4,812
```

線と変電所の数は、地域ごとのファイルの数(境の設備は両方の地域に入る)。

## 何が公表で裏付けられ、何が仮定か / Backed vs assumed

| 対象 | 状態 | 根拠 |
|---|---|---|
| 変電所どうしの接続 | 公表の 9,212 組のうち **9,199 組**が、モデルで同じ電圧の線だけを通ってつながる | 各社の公表の区間([報告](reports/network_completion_2026-12-24.md)、`scripts/check_disclosed_connections.py`) |
| 線の回線数 | 公表と比べられる 57,255 km の **95.0%** が一致 | 同上 |
| 変電所の電圧の級 | 4,812(62.1%)が公表の一覧に載っている | `listed_voltage` |
| 発電所の容量 | 潮流に入る 236,474 MW の **98.8%** が、分かっている値(残りは既定値) | [`reports/generation_fleet_audit_2026-12-24.md`](reports/generation_fleet_audit_2026-12-24.md) |
| 変圧器の容量 | 電圧の組ごとの、公表容量の中央値(変電所ごとの値ではない) | `config/transformer_capacity_by_pair.json`、介入 #50 |
| 公表に載っていない接続・位置 | OSM・国土地理院の地図・航空写真・規則 | 線の `supplement_source`、変電所の `position_source`、[介入台帳](MODEL_INTERVENTIONS.md) |
| **線路 R/X/B・変圧器のインピーダンスとタップ** | **全網 100% が標準値** | 電圧の級ごとの文献の典型値。導体や地中の別は見ていない |

## 限界（必読）/ Hard limits

- **電気の計算の結果を、実際の設備の運用の判断に使えない.** R/X/B・変圧器の定数は全網で標準値、常時開放点は
  公開されていない。傾向や比べるための値としては意味があるが、個別の設備の値ではない([VISION.md](VISION.md) §2)
- **公表資料が裏付けるのは、接続・電圧・回線数・容量で、インピーダンスではない.**
- 実際の電気定数を入れるには、事業者・OCCTO との連携が要る([ENGAGEMENT.md](ENGAGEMENT.md))

発電所の裏付けに使っていた国土数値情報 P03(発電施設)は、利用条件が「非商用」なので、2026-12-24 に外した。
発電所の場所・名前・容量は、OSM と会社の公表に置き換えた(`data/reference/plant_layer_fixes.jsonl`)。
