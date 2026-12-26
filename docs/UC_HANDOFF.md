# UC開発への引き渡し条件 — Ybus出荷品質ゲート

別プロジェクトで開発中のUC(起動停止計画)がこの系統モデルを安全に消費するための契約。
**ユーザー指示(2026-06-11): UCを解く際は必ずYbus判定を通すこと。**

## ゲートの実行

```bash
PYTHONPATH=. python -m src.powerflow.ybus_gate tokyo            # フルモデル
PYTHONPATH=. python -m src.powerflow.ybus_gate --backbone tokyo # 縮約モデル
# 終了コード: 0=PASS / 1=FAIL(島名つき) / 2=データ無し
```

プログラムからは `src.powerflow.ybus_gate.ybus_gate(net)` — pandapower netを渡すと
島別の縮約Ybus条件数(1ノルム推定・密逆行列なし)と pass/fail を返す。

## 保証内容（2026-12-24 計測）

全国の網（`docs/data/built/all.json` から組む 4 つの同期系）が **PASS**（閾値 1e11）:

| 同期系 | 縮約 Ybus の条件数（関門の値） | 解き直した電圧の誤差 |
|---|---:|---:|
| 北海道 | 9.6e6 | 4.5e-12 pu |
| 東（東北・東京） | 1.9e10 | 2.0e-11 pu |
| 西（中部〜九州） | 1.7e10 | 4.9e-11 pu |
| 沖縄 | 3.7e4 | 1.0e-13 pu |

- 閾値は「倍精度（相対 1e-16）で解いたとき、最悪でも 5 桁は合う」ところに置いた（`src/powerflow/ybus_gate.py`）
- 右の列は、決めた電圧から方程式を作り、同じ行列で解き直したときの差の最大。どの島も 1e-10 pu より小さい
- 条件数はほとんど、500 kV の構内にある 2〜14 m の線 1 本のアドミタンスで決まる。つながりの悪さではない
- 2026-12-24 までの閾値は 1e9 だった。2026-06 の地域ごとの網（最悪 2.0e8）の 1 桁上に置いた値で、計算の限界から
  決めたものではなかった。最新の OSM で短い構内の線が増え、東と西が 1e9 を超えるようになったので決め直した

## UC側の使い方の約束

1. 網を取得（`ajgrid solve <region> --source db` 等）したら **解く前に ybus_gate**
2. FAILした島の上の最適化結果は数値的に無意味 — 解かずに島名を報告する
3. ゾーン集約UCなら島単位の集約が安全（島はゲート出力 `islands` に列挙）

## モデル側の既知の限界（正直な注意書き）

- 需要 = 実測ピン(東電開示1,222変電所) + 合成残差。時系列ではなく断面
- 定格(max_i_ka)は、公表の設備容量の中央値(会社・級・導体数・回線数ごと)で、線ごとの値ではない — UC の線路制約に使うなら余裕係数を
- 西（中部以西）の交流は、2026-12-24 の網から、線を間引かずに 0.01 MVA で解ける（配布ケースは 1e-6 MVA）。最低の電圧は 0.884 pu。
  それより前の版の値は、10 MVA の許容誤差で止まったもので、本当の解ではない（[報告](reports/network_completion_2026-12-24.md)）
- 詳細: README「66 kV Programme — Verdict & Ceiling」・docs/reports/IMPROVEMENT_LOG.md


## 燃料別帯判定の intake デモ（F5/X3・台帳94）

UCの時系列（または断面）を**実測の年間帯（q50..p95）**に通す入口は
`ajgrid reconcile --uc-csv <file>`。CSV契約は3列:

```csv
area,metric,value_mw
関西,demand_mw,16039
関西,gen_by_fuel:nuclear,6578
関西,gen_by_fuel:thermal_combined,5299
```

- `metric` 語彙: `demand_mw` / `gen_by_fuel:{nuclear,gas,coal,oil,hydro,
  geothermal,biomass,solar,wind,pumped,battery,interconnect,thermal_combined,
  thermal_other}`。**火力を合算でしか公表しない社（関西・中国）は
  `thermal_combined`** — モデル側検証（--solve-region）でも gas+coal+oil 合算で
  同じ帯に通る
- 帯の出典: 東京=TSO需給実績12ヶ月(F2) / 関西9・中国9・北陸14帯=研究室NAS
  `demand_raw`（F7、`scripts/db/calibrate.py --nas03 ...`で再現） /
  需要=OCCTO（M10）。すべて `measured_area_stats`（data/grid.db）
- 実演（UC fy2025r1 の 2023-12-13 関西断面・日量→時平均MW換算）:

```
UC 関西/demand_mw:             16,039 MW -> q50..p95 (q50 15,272 / p95 23,031)
UC 関西/gen_by_fuel:nuclear:    6,578 MW -> >p95    (q50 4,883 / p95 5,636)
UC 関西/gen_by_fuel:hydro:        792 MW -> <q50    (q50 1,369 / p95 2,475)
UC 関西/gen_by_fuel:thermal_combined: 5,299 MW -> <q50 (q50 7,276 / p95 11,741)
UC 関西/gen_by_fuel:solar:        932 MW -> q50..p95
```

読み方: 帯はFY2023-24実測の**年間分布**なので、断面の正否でなく
「分布のどこにいるか」を返す。上の nuclear >p95 は fy2025r1 シナリオの
原子力断面（6.6GW）が検証日（2023-12、4.9GW平均）と**ビンテージ違い**で
あることを正しく検出した例（UC側 ledger 22 と同じ結論に独立到達）。
帯外=エラーではなく「シナリオと実測断面の前提差を述べよ」のシグナル。
