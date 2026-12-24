# CIM / CGMES Mapping — All-Japan-Grid

This document specifies how the All-Japan-Grid dataset (OSM-derived Japanese
transmission grid) is mapped onto the **IEC 61970 Common Information Model
(CIM)** and serialised as **CGMES-compatible RDF/XML**.

本書は、All-Japan-Grid データセット（OSM 由来の日本全国送電網）を国際標準
**IEC 61970 CIM** へマッピングし、**CGMES 互換 RDF/XML** として出力する規則を定義する。

- **Namespace / 名前空間:** `http://iec.ch/TC57/2013/CIM-schema-cim16#` (CIM16 = CGMES 2.4.15)
- **Profiles / プロファイル:** EQ (Equipment) + GL (Geographical Location)
- **Generator / 生成:** `python scripts/export_cim.py`  → `dist/cim/<region>_{EQ,GL}.xml`
- **Implementation / 実装:** `src/cim/` (standard library only / 依存ゼロ)

---

## 1. Why CIM / なぜ CIM 化するか

CIM (IEC 61970/61968) is the international standard information model for power
systems, used for model exchange between TSOs, EMS/SCADA, and analysis tools
(PowerFactory, PSS/E via converters, pandapower `cim2pp`, CIMverter, ENTSO-E
CGMES exchanges). Publishing All-Japan-Grid as CIM makes every substation,
line and plant a **standards-conformant, tool-interoperable object** instead of
an ad-hoc GeoJSON property bag — the dataset becomes a *complete, exchangeable
grid database*.

CIM は電力系統の国際標準情報モデルであり、TSO 間のモデル交換・EMS/SCADA・解析
ツールで広く用いられる。All-Japan-Grid を CIM 化することで、変電所・送電線・
発電所の各要素が独自 GeoJSON プロパティではなく **規格準拠でツール相互運用可能な
オブジェクト** となり、データセットが *交換可能な完全系統 DB* になる。

---

## 2. Profiles & files / プロファイルとファイル

| Profile | File | Contents |
|---|---|---|
| **EQ** (Equipment) | `<region>_EQ.xml` | Topology & electrical objects: containers, substations, voltage levels, lines, terminals, connectivity nodes, generating units, machines |
| **GL** (Geographical Location) | `<region>_GL.xml` | Coordinates: `CoordinateSystem`, `Location`, `PositionPoint` — carries the OSM geometry (WGS84) |

Each `md:FullModel` header declares its profile URI and
`modelingAuthoritySet = https://github.com/lutelute/All-Japan-Grid`.
A `dist/cim/cim_index.json` manifest lists per-region counts and base voltages.

---

## 3. Class mapping / クラスマッピング

### 3.1 Containers & reference / コンテナと参照

| All-Japan-Grid | CIM class | Key attributes / references | Profile |
|---|---|---|---|
| Japan (whole) | `GeographicalRegion` | `IdentifiedObject.name = "Japan"` | EQ |
| Region (10 EPCO areas) | `SubGeographicalRegion` | `.name`, `.Region →` GeographicalRegion | EQ |
| Voltage class (e.g. 275 kV) | `BaseVoltage` | `.nominalVoltage` (kV) — shared, deduplicated per region | EQ |
| WGS84 CRS | `CoordinateSystem` | `.crsUrn = urn:ogc:def:crs:EPSG::4326` | GL |

### 3.2 Substations / 変電所

| Feature | CIM class | Attributes / references |
|---|---|---|
| `data/<r>_substations.geojson` feature | `Substation` | `.name`, `.mRID`, `.Region →` SubGeographicalRegion |
| (voltage container inside it) | `VoltageLevel` | `.Substation →`, `.BaseVoltage →` |
| geometry (Point/Polygon → representative pt) | `Location` + 1 `PositionPoint` | GL |

### 3.3 Transmission lines / 送電線

| Feature | CIM class | Attributes / references |
|---|---|---|
| `data/<r>_lines.geojson` feature | `ACLineSegment` | `.name`, `.mRID`, `Conductor.length` (m, Haversine), `ConductingEquipment.BaseVoltage →` |
| line endpoints ×2 | `Terminal` | `ACDCTerminal.sequenceNumber` (1,2), `.ConductingEquipment →`, `.ConnectivityNode →` |
| connection points ×2 | `ConnectivityNode` | (Level-1: independent per line; see §6) |
| geometry (LineString vertices) | `Location` + N `PositionPoint` | GL — full polyline preserved |

### 3.4 Power plants / 発電所

`fuel_type` selects the CIM `GeneratingUnit` subclass:

| `fuel_type` | CIM class | Rotating machine? |
|---|---|---|
| coal, lng, gas, oil, biomass, waste, geothermal | `ThermalGeneratingUnit` | ✅ `SynchronousMachine` |
| nuclear | `NuclearGeneratingUnit` | ✅ `SynchronousMachine` |
| hydro, pumped_hydro | `HydroGeneratingUnit` | ✅ `SynchronousMachine` |
| wind | `WindGeneratingUnit` | — |
| solar | `SolarGeneratingUnit` | — |
| battery, mixed, unknown | `GeneratingUnit` | — |

> CGMES 2.4.15 lacks Geothermal/Battery generating-unit subclasses, so
> geothermal → Thermal and battery → generic `GeneratingUnit`.

Attributes: `GeneratingUnit.ratedP`, `.maxOperatingP`, `.minOperatingP` (MW,
from `capacity_mw` when > 0). Rotating units add a `SynchronousMachine` with
`RotatingMachine.ratedS` and `.GeneratingUnit →`. Plant geometry → `Location` +
1 `PositionPoint`.

---

## 4. Identity (mRID) / 同一性

Every `IdentifiedObject` carries an `mRID` — a **deterministic UUIDv5** derived
from a stable key (`uuid5(seed, "kind|region|index")`). Re-running the export
on unchanged data always yields the **same mRIDs**, so CIM files are
reproducible and diff-able. References use the CGMES convention
`rdf:ID="_<mrid>"` / `rdf:resource="#_<mrid>"`.

各 `IdentifiedObject` は **決定的 UUIDv5** の mRID を持つ。同一データの再実行で
mRID は不変 → CIM ファイルは再現可能・差分可能。

---

## 5. Voltage handling / 電圧の扱い

Raw OSM `voltage` (volt-valued string, possibly multi-level / DC) is parsed to
kV per `config/data_schema.yaml` rules (split on `;`/`,`, `dc` prefix → DC,
`kv` suffix already-kV else ÷1000, drop ≤ 0). The resulting kV becomes a
`BaseVoltage.nominalVoltage`. **Voltages are recorded as-is (not snapped)** so
the CIM model faithfully reflects the source; standardisation to JP classes is a
separate analysis concern (`_clean_voltage` in `build_snapped_topology.py`).

---

## 6. Levels / 段階

- **Level 1 (this export):** every feature → correct CIM class, with nominal
  voltage, regional container and geographic location. Line `ConnectivityNode`s
  are **independent per line** — a valid *equipment catalogue*, but lines are
  not yet electrically joined at shared buses.
- **Level 2 (`src/cim/level2.py`, `scripts/export_cim_level2.py`):** built from
  the *solved* snapped pandapower network, emitting **EQ + TP + SSH + SV + GL**
  with **shared `ConnectivityNode`s** + `TopologicalNode`s,
  `PowerTransformer` + `PowerTransformerEnd` (with magnetizing g/b),
  `EnergyConsumer` loads, PV `SynchronousMachine`s (each with a voltage
  `RegulatingControl`) and a slack `ExternalNetworkInjection`
  (`referencePriority` + `controlEnabled`). **Validated end-to-end:** the
  export preserves parallel circuits / transformer banks (effective bundle
  impedance), `in_service` switching states (`ACDCTerminal.connected`) and km
  line lengths, so the cim2pp round-trip is **electrically identical** to the
  solved element network (regression-tested to vm differences < 1e-4 pu in
  `tests/test_cim_level2.py`). Across the full country `runpp` converges for
  **all 10 regions**: 8 natively (hokkaido, tohoku, tokyo, chubu, chugoku,
  shikoku, kyushu, okinawa), while the two ill-conditioned regions ship as
  **balanced demand-scaled cases** — hokuriku at x0.8 and kansai at x0.3,
  with generation redispatched to `load x 1.05` so the SSH stays physically
  consistent (recorded as `solve_mode` per region, and the SV profile is the
  solved state of the SSH it ships with). Ybus analysis
  (`scripts/diagnose_ybus.py`) traced kansai's non-convergence to a huge
  admittance spread (|Ydiag| ratio 6.9e20) from ~5 m vertex-snap lines plus a
  demand/capacity shortfall — so the demand scaling is a deliberate, documented
  model adjustment, not a change to the underlying topology. Per-region object
  counts, convergence verdicts and solve modes are recorded in
  `dist/cim_level2/cim_level2_index.json`. The full method
for judging solvability from Ybus is documented in `docs/YBUS_SOLVABILITY.md`. `BaseVoltage` objects are factored
  into a shared **CGMES boundary set** (`AllJapan_EQ_BD.xml` + `AllJapan_TP_BD.xml`,
  `src/cim/boundary.py`) that the EQ/TP profiles reference by mRID — the standard
  convention for interoperability with PowerFactory / CIMverter. Load the
  boundary files alongside the per-region EQ/TP/SSH/SV/GL when importing.

---

## 7. National counts / 全国件数

Generated by `scripts/export_cim.py`. Substations and lines match the measured counts in `DATA_CATALOG.md`; plants leave out 138 of the 23,288 records (72 second records of the same site, 48 retired, idle or not yet built, 18 no longer in OSM), so the total is 23,150. The same numbers are in `dist/cim/cim_index.json`. / 変電所と線は `DATA_CATALOG.md` と同じ。発電所は、23,288 件から 138 件を除いた数（同じ敷地の 2 つ目の地物 72、廃止・休止・建設中 48、OSM から消えた地物 18）。

| Region | Substations | Lines | Plants | EQ objects | GL objects |
|---|--:|--:|--:|--:|--:|
| Hokkaido | 488 | 4,614 | 624 | 32,564 | 60,097 |
| Tohoku | 1,080 | 7,263 | 1,656 | 52,475 | 86,735 |
| Tokyo | 1,970 | 8,743 | 7,893 | 66,563 | 103,163 |
| Chubu | 1,225 | 6,414 | 4,429 | 48,294 | 94,714 |
| Hokuriku | 284 | 2,235 | 529 | 15,481 | 26,988 |
| Kansai | 959 | 4,134 | 1,786 | 33,412 | 55,036 |
| Chugoku | 571 | 3,136 | 1,292 | 24,340 | 44,413 |
| Shikoku | 265 | 1,457 | 735 | 11,190 | 19,716 |
| Kyushu | 848 | 3,547 | 4,171 | 32,274 | 55,504 |
| Okinawa | 60 | 117 | 35 | 1,297 | 1,736 |
| **Total** | **7,750** | **41,660** | **23,150** | **317,890** | **548,102** |

All 10 regions are well-formed XML with **zero dangling internal references**.

---

## 8. Usage / 使い方

```bash
# Generate all regions (-> dist/cim/, ~331 MB raw XML, ~35 MB zipped)
python scripts/export_cim.py

# One region
python scripts/export_cim.py --regions okinawa --out-dir dist/cim
```

The generated RDF/XML is consumable by CIM-aware tools. A tracked sample
(`dist/cim/okinawa_{EQ,GL}.xml`) is kept in the repository; the full national
set is regenerable and published as a zipped GitHub Release asset.

---

## 9. Interoperability validation / 相互運用性検証

The Level-1 export was validated against **pandapower 3.4 `cim2pp`** — an
independent, industry CGMES parser. Feeding `okinawa_{EQ,GL}.xml` to
`cim2pp.from_cim`, the parser **recognised and processed** the CIM objects:
`BaseVoltage`, `Terminal`, `ConnectivityNode` and `GeneratingUnit` were all
parsed into its internal tables. This confirms the output is genuine,
tool-readable CGMES — not merely well-formed XML.

A full pandapower *network* is **not** built from EQ+GL alone: the parser needs
the steady-state operating data (`in_service`, etc.) carried by the **TP/SSH
profiles**, which Level 1 deliberately omits (it stops at `in_service` = NaN).
Producing a solvable CGMES power-flow case (EQ + GL + TP + SSH + SV) is the
Level-2 goal (§6).

Level-1 出力を独立した CGMES パーサ **pandapower 3.4 `cim2pp`** で検証した。
`okinawa_{EQ,GL}.xml` を読ませると `BaseVoltage`・`Terminal`・`ConnectivityNode`・
`GeneratingUnit` が正しく認識・処理され、出力が単なる整形 XML ではなく **本物の
ツール可読 CGMES** であることを確認した。EQ+GL のみでは完全な pandapower
ネットワークは構築されない（`in_service` 等の定常状態を持つ TP/SSH が必要）。
求解可能な CGMES 潮流ケース（EQ+GL+TP+SSH+SV）の生成は Level 2 の課題（§6）。

---

## 10. Limitations / 制限

- **Level-1 connectivity** only (see §6): lines are not yet joined at shared
  buses; not a ready-to-solve power-flow case on its own.
- Electrical line parameters (`r`, `x`, `b`) are **not** emitted in Level 1
  (they are synthetic, voltage-class typicals — see `DATA_DICTIONARY.md`);
  they belong to the Level-2 analysis profile.
- CGMES 2.4.15 subclass gaps (geothermal, battery) handled by fallback (§3.4).
- Same caveats as the underlying OSM dataset apply (see the README disclaimer):
  operator/ownership attribution is not authoritative.
