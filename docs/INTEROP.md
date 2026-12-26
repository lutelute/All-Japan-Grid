# Interop — 日本系統を自分のツールに1行で / Import into your own tools

[VISION.md](VISION.md) **Pillar 2（規格と相互運用）** の実体。本プロジェクトが CIM/CGMES と
MATPOWER という**標準交換形式**を公開するのは、誰もがリポジトリ内部に触れずに「日本の系統の
1 つの同期系」を標準ソルバへ取り込めるようにするため。本書はその**取り込みレシピ**と検証状況をまとめる。

対象は、正典(`docs/data/built/all.json`)から書いた 4 つの同期系 — `okinawa`(60 Hz)・`hokkaido`(50 Hz)・
`east`(50 Hz)・`west`(60 Hz)。

> Publishing standards-based exchange formats means anyone can pull a synchronous
> island of Japan's grid into a standard solver in ~1 line. Runnable demo:
> [`examples/import_quickstart.py`](../examples/import_quickstart.py).

```bash
PYTHONPATH=. python3 examples/import_quickstart.py          # okinawa
PYTHONPATH=. python3 examples/import_quickstart.py hokkaido
```

---

## 取り込みマトリクス / Import matrix

| ツール | 入力形式 | 状態 | レシピ |
|---|---|---|---|
| **pandapower** | CIM/CGMES L2 | ✅ 自動テスト済 | `from_cim(file_list=["okinawa_L2.zip", "AllJapan_BD.zip"])` |
| **PowSyBl** | CIM/CGMES L2 | ☑ 手元で確認(pypowsybl 1.18.0・4 つの同期系) | [CIM_PROFILE.md](CIM_PROFILE.md) の 6 節 |
| **pandapower** | MATPOWER `.mat` | ✅ 自動テスト済 | `from_mpc("okinawa.mat")` |
| **MATLAB/Octave MATPOWER** | MATPOWER `.mat` | 📄 文書化（要 MATPOWER） | `mpc = loadcase('okinawa.mat'); runpf(mpc)` |
| **PyPSA** | PYPOWER ブリッジ | 📄 文書化（要 `pip install pypsa`） | 下記 |
| **PSS/E, PowerFactory** | CGMES インポート | 📄 各ツールの CGMES 取込機能 | 各ベンダ手順 |

✅ = `examples/import_quickstart.py` + `tests/test_import_quickstart.py` で実ロード＆潮流を検証。
☑ = 2026-12-24 に手元で読み込んで解けることを確かめた。CI では走らせていない。
📄 = レシピは正しいが追加ツール依存のため本リポジトリの CI では走らせていない（自己責任で利用）。

---

## 1. pandapower ← CIM / CGMES Level 2 ★推奨

1 つの同期系のファイル一式(EQ・TP・SSH・SV・GL を 1 つの zip にしたもの)と、4 つに共通の境界を渡す:

```python
import pandapower as pp
from pandapower.converter.cim.cim2pp.from_cim import from_cim

net = from_cim(file_list=["dist/cim_canonical/okinawa_L2.zip",
                          "dist/cim_canonical/AllJapan_BD.zip"])   # 境界(公称電圧)
pp.runpp(net)
```

- 沖縄と境界は、リポジトリに入っている(`dist/cim_canonical/`)。ほかの 3 つは `ajgrid cim --regions hokkaido` のように
  手元で書く(同じ版の正典からは、同じ中身ができる)。
- `--verify` を付けると、書いたファイルを読み戻して解き、元の網との差(電圧・位相・損失)を出す。
- 標準のプロファイルに無い項目(導体数・地中の区間)は別のファイル `<同期系>_L2_ASSET.xml` にある。
- クラスの対応・番号(mRID)の決まり・仮定は [CIM_PROFILE.md](CIM_PROFILE.md)、Level 1(電気の値を持たない一覧)は
  [CIM_MAPPING.md](CIM_MAPPING.md)。

## 2. pandapower ← MATPOWER `.mat`

```python
from pandapower.converter.matpower.from_mpc import from_mpc
net = from_mpc("dist/matpower_national/okinawa.mat", f_hz=60)
```

`.mat` は作り直せる出力なので追跡していない。`ajgrid matpower` で 4 つの同期系を `dist/matpower_national/` に書くか、
[配布バンドル](../dataset/README.md)か GitHub Releases を使う。エクスポート仕様は
[MATPOWER_EXPORT_GUIDE.md](MATPOWER_EXPORT_GUIDE.md)。

## 3. MATLAB / Octave MATPOWER

```matlab
mpc     = loadcase('okinawa.mat');   % BUS/BRANCH/GEN/GENCOST
results = runpf(mpc);                 % or runopf(mpc) — GENCOST 付き
```

## 4. PyPSA（PYPOWER ブリッジ経由）

PyPSA は CGMES を直接は読まないため、pandapower 経由で PYPOWER ケースに変換して渡す:

```python
import pypsa
from pandapower.converter.pypower.to_ppc import to_ppc
# net は §1 か §2 で読み込んだ pandapower ネットワーク
n = pypsa.Network(); n.import_from_pypower_ppc(to_ppc(net))
```

> ※ PyPSA は任意依存のため本リポジトリの CI では検証していない。API はバージョンで変わりうる。

## 5. PSS/E・PowerFactory 等

これらは CGMES インポート機能を持つので、§1 のプロファイル一式（+境界）を各ツールの
CGMES 取込手順で読み込む。番号(mRID)は正典の番号から決まり、作り直しても変わらない（[CIM_PROFILE.md](CIM_PROFILE.md) の 3 節）。
公式の RDFS(クラスと属性の定義)との照合で違反は 0 件。ENTSO-E の公式の適合検査は受けていない。

---

## 正直な限界 / Honest caveat

本データは **公開データから組んだ網 + 推定の電気パラメータ**（線路定数は、電圧・導体数・架空か地中か・会社ごとの代表値）。
**相対傾向・merit order は有意**だが、**個別設備の運用可否判断には使えない**
（[VISION.md](VISION.md) §2、[README](../README.md) Disclaimer）。権威ある電気値での
置換・検証は Pillar 3 のフロンティア（[ENGAGEMENT.md](ENGAGEMENT.md)）。取り込んだモデルを
運用判断に使う前に、この線引きを必ず読むこと。
