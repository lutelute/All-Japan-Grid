# CIM / CGMES Level 2 の決まり(正典 → CGMES 2.4.15)

*How the canonical network (`docs/data/built/all.json`) is written as ENTSO-E CGMES 2.4.15 (CIM16).*

正典の 4 つの同期系(`okinawa`・`hokkaido`・`east`・`west`)を解いた網を、ENTSO-E CGMES 2.4.15(CIM16)で書くときの
対応・仮定・読み方です。書くのは `scripts/export_cim_level2.py`、部品は `src/cim/` にあります。地物を 1 つずつ書く
Level 1(電気の値を持たない)は [CIM_MAPPING.md](CIM_MAPPING.md) にあります。

```bash
python scripts/export_cim_level2.py --verify                    # 4 島を dist/cim_canonical に書き、読み戻して確かめる
python scripts/export_cim_level2.py --regions okinawa --verify  # 沖縄だけ
```

## 1. ファイル

| ファイル | 中身 |
|---|---|
| `<島>_L2.zip` | 交換の一式。`<島>_L2_{EQ,TP,SSH,SV,GL}.xml` の 5 つ |
| `AllJapan_BD.zip` | 境界。公称電圧を定義する `AllJapan_EQ_BD.xml` と、見出しだけの `AllJapan_TP_BD.xml` |
| `<島>_L2_ASSET.zip` | 導体数と地中の区間(4 節)。標準のプロファイルではない。どれかの線に値があるときだけ書く |
| `cim_level2_index.json` | 機器の数、モデルの番号、読み戻しの結果 |

- 読むときは、島の一式と境界の 2 つを渡します。4 島は互いに参照しません。
- 同じ中身を、zip にしない XML でも書きます(`--format both|xml|zip`)。
- 形は母線・枝型(bus-branch)です。開閉器の資料が無いので ConnectivityNode を書かず、EQ は EquipmentCore だけを使います。

## 2. 対応表

### 2.1 変電所と母線

| 正典(点)・網 | CIM |
|---|---|
| `uid` が同じ点と、変圧器で結ばれた点の集まり | `Substation` 1 つ。説明に `uid=…; kind=…`(`kind` は正典の敷地の種類) |
| 変電所の点(電圧の級ごと) | `VoltageLevel`・`BusbarSection`(端子つき)・`TopologicalNode` を 1 つずつ |
| 線の分岐点(`uid` が無い点) | `TopologicalNode` だけ。変電所は作らず、`ConnectivityNodeContainer` に `Line` を書く |
| `id` | `TopologicalNode` の説明に `canon=<id>` |
| `name` | `IdentifiedObject.name`。32 文字で切り、切ったときは説明に `name=<全体>` |
| `kv` | `BaseVoltage`(境界のファイルにあるものを指す) |
| `region` | `SubGeographicalRegion`。`GeographicalRegion` は島ごとに 1 つ |
| `lat`・`lon` | 変電所の `Location`・`PositionPoint`(GL)。x = 経度、y = 緯度、EPSG:4326 |

### 2.2 線

| 正典(枝)・網 | CIM |
|---|---|
| `name` | `Line`。同じ名前・同じ電圧で、つながっている区間を 1 つにまとめる。名前の無い枝は、枝ごとに 1 つ |
| `par`(回線数 n) | `ACLineSegment` n 個。説明に `circuit=1/n` |
| `id` | `ACLineSegment` の説明に `canon=<id>` |
| 長さ・r・x・c・g(`net.line`) | `Conductor.length`(km)、`ACLineSegment.r`・`x`(Ω)・`bch`・`gch`(S)。1 回線の全長の値で、n 回線を並列にすると元の行と同じになる |
| 熱容量 `net.line.max_i_ka` | `OperationalLimitSet`・`CurrentLimit.value`(A)・`OperationalLimitType`(PATL)。1 回線に 1 組、端 1 の端子に付ける |
| `path` | `ACLineSegment` の `Location`・`PositionPoint`(GL)。1 つの枝の 1 回線目だけに付ける |
| `tie` = 1 | 書かない(実際の線が別の枝にある)。数は索引の `skipped_line_rows` |
| `dc_tie` = 1 | 交流の線にしない。両端の変換所に `EquivalentInjection`(0 MW、端子は切) |

### 2.3 変圧器・需要・調相・基準

| 網 | CIM |
|---|---|
| `net.trafo` の 1 行(`parallel` = n) | `PowerTransformer` n 個。それぞれに `PowerTransformerEnd` 2 つ。高圧側(端 1)に r・x・g・b を書き、低圧側(端 2)は 0 |
| `sn_mva`・`vn_hv_kv`・`vn_lv_kv` | `PowerTransformerEnd.ratedS`(1 台の値。両側に同じ値)・`ratedU` |
| `net.load` | `EnergyConsumer`。`p`・`q` は SSH |
| `net.shunt` | `LinearShuntCompensator`。`sections` は SSH、解いた結果は SV の `SvShuntCompensatorSections` |
| `net.ext_grid`(電圧と位相の基準) | `ExternalNetworkInjection`。SSH の `referencePriority` = 1 |
| 直流連系・地域間の境界の注入(名前が `dclink_`・`boundary_` で始まる `net.sgen`・`net.load`) | `EquivalentInjection`。説明に `kind=dc` か `kind=interconnector` |

### 2.4 発電

発電所 1 か所を、発電設備 1 つと `SynchronousMachine` 1 つで書きます。

| 燃料(`net.gen.type`。不明のときは名前から) | 発電設備のクラス |
|---|---|
| `nuclear` | `NuclearGeneratingUnit` |
| `coal`・`gas`・`lng`・`oil` | `ThermalGeneratingUnit` と `FossilFuel`(`lng` は gas) |
| `biomass`・`waste`・`geothermal`・`thermal` | `ThermalGeneratingUnit` |
| `hydro`・`pumped_hydro` | `HydroGeneratingUnit`。揚水は `energyConversionCapability` = pumpAndGenerator |
| `wind` | `WindGeneratingUnit` |
| `solar` | `SolarGeneratingUnit` |
| `battery`・`mixed`・分からないもの | `GeneratingUnit` |

| 網 | CIM |
|---|---|
| `p_mw` | `GeneratingUnit.initialP`(EQ)と `RotatingMachine.p`(SSH。機器に入る向きが正なので、符号は逆) |
| `min_p_mw`・`max_p_mw` | `minOperatingP`・`maxOperatingP`。`nominalP` は最大出力と同じ値 |
| `min_q_mvar`・`max_q_mvar` | `SynchronousMachine.minQ`・`maxQ` |
| `vm_pu`(`net.gen`・`net.ext_grid`) | `RegulatingControl`。母線に 1 つで、同じ母線の発電機が共有する。`targetValue`(kV)は SSH |
| 発電所の元の番号、燃料 | 発電設備の説明に `plant=…; fuel=…` |

### 2.5 解いた結果と見出し

| 網・正典 | CIM |
|---|---|
| `net.res_bus` | `SvVoltage.v`(kV)・`angle`(度) |
| 負荷・発電機・調相・基準の結果 | `SvPowerFlow`(機器に入る向きが正) |
| 線と変圧器でつながったまとまり | `TopologicalIsland`。基準の母線が `AngleRefTopologicalNode` |
| `MODEL_VERSION.json` の `generated_at` | `Model.created`。`Model.version` はその日付と時(例 `2026122322`) |
| `data/<地域>_lines.geojson` の `fetched_at`(最も新しいもの) | `Model.scenarioTime`。設備のもとデータ(OSM)の日時で、需要の日時ではない |
| `model_version` と、`all.json` の sha256 | `Model.description` |
| 依存先(`Model.DependentOn`) | EQ → EQ_BD、TP → EQ・EQ_BD、SSH → EQ、SV → TP・SSH、GL → EQ |

## 3. 番号(mRID)

番号は、次の鍵から作る UUID(バージョン 5)です。行番号と、正典の点の `id`(通し番号。作り直すと変わる)は使いません。

| 物 | 鍵 |
|---|---|
| 変電所の点(`VoltageLevel`・`BusbarSection`・`TopologicalNode`) | `uid`・供給区域・電圧。50 Hz と 60 Hz の両方に点を持つ所があるので、供給区域も入れる |
| 分岐点 | 座標と電圧から付いた `id` |
| `Substation` | 中の点の「`uid`・供給区域」のうち、文字の順で先頭のもの |
| `Line` | 島・名前・電圧。同じ名前の線路が離れた所にもあるときは、枝の `id` を添える。名前の無い線は枝の `id` |
| `ACLineSegment` | 枝の `id` と、回線の通し番号 |
| `PowerTransformer` | 両側の点の鍵と、台の通し番号 |
| 発電設備・`SynchronousMachine` | 発電所の元の番号。無ければ点の鍵と名前 |
| 負荷・調相・端子・熱容量など | 付いている物の鍵 |

- 同じ鍵の行が 2 つ以上あるときは、行の中身(両端・長さ・インピーダンス・容量・名前)の順に並べます。線と変圧器は
  通し番号を続け、ほかは鍵に `#2`・`#3` を付けます。行を並べ替えても、索引を付け直しても、番号は変わりません。
- 発電設備のクラスが変わると、番号も変わります(CGMES の規則 R.4.2.1.6)。
- モデルの番号(`md:FullModel`)は、中身と依存先から決めます。中身が同じなら、書いた日が違っても同じです。
- 同じ網を 2 回書くと、XML も zip も同じバイト列になります。zip は、圧縮に使う zlib の版が違うと変わることがあります。

## 4. 標準のプロファイルに無いので、別のファイルに書くもの

CGMES 2.4.15 の EQ には、導体数と、地中か架空かを書く属性がありません。CIM の資産のクラスを使って
`<島>_L2_ASSET.xml`(`.zip`)に書きます。プロファイルの URI と名前空間 `ajg` は、このデータセットが付けたものです。

| `net.line` の列(正典の枝の欄) | CIM |
|---|---|
| `n_conductors`(`wires`)1 相あたりの導体数 | `WireSpacingInfo.phaseWireCount` |
| `cable_km`(`cable_km`)地中・海底の区間 | 線の長さの半分を超えれば `WireSpacingInfo.isCable` = true。km は `ajg:ACLineSegment.cableLength` |
| 電圧が 60 kV 以上 | `WireSpacingInfo.usage` = transmission |
| `conductors_src`(`wires_src`)導体数の根拠 | `ajg:ACLineSegment.conductorsSource` |
| `est_km`(`est_km`)道筋が測ったものでない区間 | `ajg:ACLineSegment.estimatedRouteLength` |

- 回線(`ACLineSegment`)から、`PowerSystemResource.AssetDatasheet` で `WireSpacingInfo` を指します。
- 地中の区間のほうが長い回線は、架空の区間の導体数を `ajg:ACLineSegment.overheadWireCount` に書きます。
- 分からない値(導体数 0 など)は書きません。どの線にも導体数と地中の区間の値が無い網では、資料が無いとみなしてファイルを
  作りません(全部の線を架空と書かないため)。
- `WireSpacingInfo` と `AssetDatasheet` の定義は、CIM17・CIM100 の公開資料で確かめました。CIM16 の UML では確かめていません。

## 5. 仮定と、書かないもの

- **母線**は、電圧の級ごとに 1 つとします。母線の区分の数は資料がありません。
- **開閉器**は書きません。
- **機器の付いた分岐点**(負荷・発電機・調相・変圧器・基準)は `Substation` にし、説明に `kind=junction` と書きます。
  線でつながったまとまりに変電所が 1 つも無いときも、分岐点の 1 つを変電所にします。線路の中の点を近くの変電所に
  割り当てて読むソフトがあるためです。
- **分岐点の入れ物**は、着いている回線がいちばん多い線路にします。
- **線名が 2 つ以上ある区間**(`A線;B線`)は、書かれた順に、同じ数の回線を割り当てます。割り切れないときは、書かれた
  ままの名前を 1 つの線路とみなします。
- **発電所**は、号機に分けず 1 台にまとめます(`Equipment.aggregate` = true)。太陽光と風力も `SynchronousMachine` で
  書きます。インバータ電源の専用のクラスは 2.4.15 にありません。
- **太陽光**は `SolarGeneratingUnit` に入れます。2.4.15 の定義文は太陽熱ですが、太陽光の専用のクラスがありません
  (後の版には `PhotoVoltaicUnit` があります)。
- **風力**は、名前に「洋上」があれば offshore、ほかは onshore とします。
- **基準**(`ExternalNetworkInjection`)の出力の上下限は ±99999(制限なし)、`governorSCD` は 0 です。必須の属性ですが
  資料がありません。
- **直流連系**は変換器を書かず、着く母線の `EquivalentInjection` にします(規則 R.4.7.5.1 の簡略な表し方)。
- **需要・発電の出力・調相・熱容量・変圧器の容量**は推定か代表値です。実績や、設備ごとの公表値の写しではありません。
  決め方は[介入台帳](MODEL_INTERVENTIONS.md)にあります。
- 変圧器のタップと位相角、3 巻線変圧器、短絡・動特性のデータは書きません。網にタップ・位相角・開閉器などの行があれば
  書き出しのときに注意を出し、索引の `warnings` に残します。

## 6. 読み方の例

**pandapower**(3.4.0 で確認)。zip のまま読めます。

```python
import pandapower as pp
from pandapower.converter.cim.cim2pp.from_cim import from_cim

d = "dist/cim_canonical"
net = from_cim(file_list=[f"{d}/okinawa_L2.zip", f"{d}/AllJapan_BD.zip"])
pp.runpp(net)

# 正典の点と枝の id(同じ版の all.json と突き合わせる)
net.bus["canon"] = net.bus["description"].str.extract(r"canon=([^;]+)", expand=False)
net.line["canon"] = net.line["description"].str.extract(r"canon=([^;]+)", expand=False)
```

母線・線・変圧器の mRID は `origin_id` の列に入ります(先頭に `_` が付く)。cim2pp は、`EquivalentInjection` を `ward`、
1 回線を `parallel` = 1 の 1 行として読みます。

**PowSyBl**(pypowsybl 1.18.0 で確認)。島と境界の XML を 1 つの zip にまとめて渡します。

```python
import zipfile
import pypowsybl

d = "dist/cim_canonical"
with zipfile.ZipFile("okinawa_all.zip", "w", zipfile.ZIP_DEFLATED) as out:
    for part in ("okinawa_L2.zip", "AllJapan_BD.zip"):
        with zipfile.ZipFile(f"{d}/{part}") as src:
            for name in src.namelist():
                out.writestr(name, src.read(name))
network = pypowsybl.network.load("okinawa_all.zip")
```

**導体数と地中の区間**(4 節のファイル)。cim2pp は知らないプロファイルを読めないので、交換の一式と一緒に渡しません。

```python
import xml.etree.ElementTree as ET

RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
CIM = "{http://iec.ch/TC57/2013/CIM-schema-cim16#}"
AJG = "{https://github.com/lutelute/All-Japan-Grid/CIM/SchemaExtension/1#}"
root = ET.parse("dist/cim_canonical/okinawa_L2_ASSET.xml").getroot()
sheets = {e.get(RDF + "ID"): e for e in root.iter(CIM + "WireSpacingInfo")}
for seg in root.iter(CIM + "ACLineSegment"):
    sheet = sheets[seg.find(CIM + "PowerSystemResource.AssetDatasheet").get(RDF + "resource")[1:]]
    print(seg.get(RDF + "about")[1:],       # net.line.origin_id と同じ番号
          sheet.findtext(CIM + "WireSpacingInfo.isCable"),
          sheet.findtext(CIM + "WireSpacingInfo.phaseWireCount"),
          seg.findtext(AJG + "ACLineSegment.cableLength"))
```

## 7. 確かめ方と規模

`--verify` は、参照の行き先が島の一式か境界に全部あることを調べ、zip のまま cim2pp で読み戻して解き、元の網と比べます。
電圧の差 1e-6 pu・角度の差 1e-4 度・全損失の差 1e-3 MW を超えるか、別の島と同じ番号の物があると、失敗で終わります。
クラスと属性の名前・必須の属性・番号の決まりは `tests/test_cim_level2.py`、正典からの書き出しは
`tests/test_cim_canonical.py` で確かめます。

2026-12-26 の正典の規模:

| | 沖縄 | 北海道 | 東 | 西 |
|---|---:|---:|---:|---:|
| 母線(`TopologicalNode`) | 148 | 976 | 7,228 | 9,951 |
| うち変電所の外の分岐点 | 43 | 344 | 3,124 | 4,608 |
| 変電所(`Substation`) | 96 | 555 | 3,707 | 4,708 |
| 線路(`Line`) | 105 | 587 | 4,200 | 6,904 |
| 線の行 → 回線(`ACLineSegment`) | 147 → 258 | 975 → 1,629 | 7,330 → 14,411 | 10,186 → 19,189 |
| 変圧器の行 → 台(`PowerTransformer`) | 9 → 9 | 76 → 131 | 392 → 963 | 630 → 1,308 |
| 発電所(`SynchronousMachine`) | 30 | 607 | 9,320 | 10,676 |
| `<島>_L2.zip` | 0.3 MB | 2.8 MB | 16.4 MB | 21.4 MB |

変圧器の台数は、会社の一覧に台数の載る変電所ではその台数、ほかは 1 台です(介入 #92)。いまの数は、書き出しのたびに
`dist/cim_canonical/cim_level2_index.json` に入ります。

## 8. 標準の資料

- CGMES 2.4.15 の本文(この文書の R.x.y は、その規則の番号):
  <https://www.entsoe.eu/Documents/CIM_documents/Grid_Model_CIM/140807_ENTSOE_CGMES_v2.4.15.pdf>
- プロファイルの RDFS(2.4.15、2020-09-04 の版): <https://github.com/sogno-platform/cgmes-application-profiles-library> の
  `CGMES/PastReleases/v2-4/Original/RDFS/`
- ENTSO-E の適合試験のデータ(MicroGrid・SmallGrid): <https://github.com/powsybl/powsybl-core> の `cgmes/cgmes-conformity/`
- 変圧器の端の決まり: <https://cim-cgmes.github.io/Classes/PowerTransformerEnd>
- `WireSpacingInfo`: <https://modellen.netbeheernederland.nl/tc57cim/cim17/schema/class/WireSpacingInfo.html>
- `PowerSystemResource.AssetDatasheet`: <https://zepben.github.io/evolve/docs/cim/cim100/TC57CIM/IEC61968/Assets/AssetInfo>
- `PhotoVoltaicUnit`(後の版): <https://modellen.netbeheernederland.nl/cgmes/Core%20Equipment/PhotoVoltaicUnit/>
