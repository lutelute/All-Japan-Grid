"""CIM/CGMES Level 2: 解いた潮流の網(pandapower)を CGMES 2.4.15(CIM16)のファイルに書く。

書くファイルは 5 つ。

* EQ  … 設備。変電所・電圧階級・母線・線路・回線・変圧器・負荷・調相設備・発電設備
* TP  … 母線・枝のつながり。TopologicalNode と、端子(Terminal)がどこに着くか
* SSH … 計算の前提。負荷と発電の値・入り切り・電圧の目標値
* SV  … 解いた結果。母線の電圧・注入の機器を流れる電力
* GL  … 位置。変電所の点と線の道筋

形は母線・枝型(bus-branch)。開閉器の資料が無いので ConnectivityNode を書かず、EQ は EquipmentCore だけを使う
(ConnectivityNode は EquipmentOperation の側のクラス)。どの機器をどのクラスにするかの表と仮定は
docs/CIM_PROFILE.md にある。

決まり:

* 番号(mRID)は、行番号ではなく正典の番号から作る(:mod:`src.cim.structure`)。
* 1 回線 = 1 つの ACLineSegment、1 台 = 1 つの PowerTransformer。
* 書いた時刻や行の順番は、ファイルに残らない。同じ網を 2 回書くと同じバイト列になる。
* 書けないもの(開閉器・3 巻線変圧器など)が網にあるときは、黙って落とさずに ``warnings`` に出す。
"""

from __future__ import annotations

import math
import os
import re
from collections import defaultdict
from typing import Dict, Iterable, Iterator, List, NamedTuple, Optional, Tuple

from ..regions import REGION_EN, REGION_JA
from .asset import build_assets
from .boundary import BOUNDARY_VOLTAGES, build_boundary, write_base_voltage
from .core import (DESCRIPTION_MAX, MODELING_AUTHORITY, NAME_MAX, PROFILE_EQ, PROFILE_GL, PROFILE_SSH, PROFILE_SV,
                   PROFILE_TP, ModelInfo, RdfWriter, base_voltage_mrid, clip, load_model_info, mrid, num, zip_bytes)
from .structure import (AUTO_NAME, Groups, NetStructure, column, in_service, number, ranked, route, table, text,
                        with_rank)

PROFILES = ("EQ", "TP", "SSH", "SV", "GL")

# 燃料 -> (発電設備のクラス, FossilFuel の種類)。化石燃料でないものに FossilFuel は付けない
FUELS: Dict[str, Tuple[str, Optional[str]]] = {
    "coal": ("ThermalGeneratingUnit", "coal"),
    "gas": ("ThermalGeneratingUnit", "gas"),
    "lng": ("ThermalGeneratingUnit", "gas"),
    "oil": ("ThermalGeneratingUnit", "oil"),
    "biomass": ("ThermalGeneratingUnit", None),
    "waste": ("ThermalGeneratingUnit", None),
    "geothermal": ("ThermalGeneratingUnit", None),
    "thermal": ("ThermalGeneratingUnit", None),
    "nuclear": ("NuclearGeneratingUnit", None),
    "hydro": ("HydroGeneratingUnit", None),
    "pumped_hydro": ("HydroGeneratingUnit", None),
    "wind": ("WindGeneratingUnit", None),
    # CGMES 2.4.15 の定義文は太陽熱。太陽光の専用のクラスは無い(docs/CIM_PROFILE.md)
    "solar": ("SolarGeneratingUnit", None),
    "battery": ("GeneratingUnit", None),
    "mixed": ("GeneratingUnit", None),
    "unknown": ("GeneratingUnit", None),
}
# pandapower の type の書き方
_FUEL_ALIASES = {"pv": "solar", "wp": "wind", "chp": "thermal"}
# 燃料が分からないときに、名前から決める手がかり
_FUEL_WORDS = (
    ("nuclear", re.compile("原子力|nuclear", re.I)),
    ("wind", re.compile("風力|ウイ?ィ?ンド|wind", re.I)),
    ("solar", re.compile("太陽光|ソーラー|solar|photovoltaic", re.I)),
    ("pumped_hydro", re.compile("揚水|pumped", re.I)),
    ("hydro", re.compile("水力|hydro", re.I)),
    ("geothermal", re.compile("地熱|geothermal", re.I)),
    ("biomass", re.compile("バイオマス|biomass", re.I)),
    ("thermal", re.compile("火力|thermal", re.I)),
)
_OFFSHORE = re.compile("洋上|offshore", re.I)
_PUMPED = re.compile("揚水|pumped", re.I)

# 島の外との電力の出入り(直流連系・地域間の境界)を表す sgen・load の名前
_LINK_NAME = re.compile(r"^(?P<kind>dclink|day_boundary|boundary)_(?P<link>.+?)(?P<side>_from|_to)?$")

# 外部系統(ext_grid)の出力の上限と下限。資料が無いので、制限なしの意味で置く(EQ では必須の欄)
UNLIMITED = 99999.0
# これ以上の電流(kA)は「制限なし」の印とみなし、熱容量を書かない
NO_LIMIT_KA = 1000.0

# 書かない pandapower の表(書くのは bus・line・trafo・load・shunt・gen・sgen・ext_grid)。行があれば警告する
_OTHER_TABLES = ("trafo3w", "switch", "impedance", "dcline", "ward", "xward", "storage", "motor", "asymmetric_load",
                 "asymmetric_sgen", "svc", "tcsc", "ssc", "vsc", "b2b_vsc", "bi_vsc", "line_dc", "bus_dc", "load_dc",
                 "source_dc")


class Injection(NamedTuple):
    """1 か所に付く機器(負荷・発電機・調相・外部系統)の 1 行。"""

    row: int
    bus: int
    name: str           # 組み立てが行番号から付けた名前は空にしてある
    raw_name: str
    on: bool
    values: Dict[str, object]


def label(name: str, suffix: str = "") -> str:
    """32 文字以内の名前。切るときは、後ろに付ける番号を残す。"""
    return clip(name, NAME_MAX - len(suffix)) + suffix


def note(*pairs: Tuple[str, object]) -> Optional[str]:
    """``鍵=値`` を ``; `` でつないだ説明(IdentifiedObject.description)。空の値は書かない。"""
    return clip("; ".join(f"{k}={v}" for k, v in pairs if v), DESCRIPTION_MAX) or None


def fuel_of(values: Dict[str, object], name: str) -> Tuple[str, str]:
    """``(列にある燃料, クラスを決める燃料)``。列に無いか不明のときは名前から決める。"""
    given = ""
    for col in ("fuel_type", "fuel", "type"):
        word = text(values.get(col)).lower()
        word = _FUEL_ALIASES.get(word, word)
        if word in FUELS:
            given = word
            break
    if given and given != "unknown":
        return given, given
    for fuel, pattern in _FUEL_WORDS:
        if pattern.search(name):
            return given, fuel
    return given, "unknown"


class Level2Exporter:
    """解いた網 1 つ(1 つの同期系)を CGMES の 5 つのファイルにする。"""

    def __init__(self, net, region: str, f_hz: Optional[float] = None, info: Optional[ModelInfo] = None,
                 boundary_voltages: Optional[Iterable[float]] = None, line_routes: bool = True) -> None:
        """書く準備をする(網は変えない)。

        Args:
            net: 解いた pandapower の網。
            region: 書き出す単位の名前(``okinawa``・``east`` など)。ファイル名の頭になる。
            f_hz: 周波数。省くと ``net.f_hz``。
            info: 見出しに書く値。省くと正典の版(docs/data/MODEL_VERSION.json)から作る。
            boundary_voltages: 境界のファイルが :data:`BOUNDARY_VOLTAGES` に加えて定義する電圧。
            line_routes: 線の道筋(``net.line.geo``)を GL に書くか。
        """
        self.net = net
        self.region = region
        self.f_hz = float(f_hz if f_hz is not None else getattr(net, "f_hz", 50.0))
        self.line_routes = line_routes
        self.info = self._model_info(info)
        self._boundary = build_boundary(boundary_voltages)[0]
        self._boundary_kv = {round(float(v), 3) for v in [*BOUNDARY_VOLTAGES, *(boundary_voltages or ())]}
        self.eq = RdfWriter(PROFILE_EQ, info=self.info)
        self.tp = RdfWriter(PROFILE_TP, info=self.info)
        self.ssh = RdfWriter(PROFILE_SSH, info=self.info)
        self.sv = RdfWriter(PROFILE_SV, info=self.info)
        self.gl = RdfWriter(PROFILE_GL, info=self.info)
        self.asset: Optional[RdfWriter] = None
        self.warnings: List[str] = []

        # 線の行の役割(scripts/export_cim_level2.py が付ける)。dc = 直流連系、tie = 地域間連系線の境の印
        roles = dict(zip((int(i) for i in net.line.index), map(text, column(net.line, "cim_role"))))
        self.dc_rows = [i for i, r in roles.items() if r == "dc"]
        self.tie_rows = [i for i, r in roles.items() if r == "tie"]
        self.structure = NetStructure(net, region, skip_lines=self.dc_rows + self.tie_rows)
        s = self.structure
        self.node_id = {b: self._id("TopologicalNode", s.bus_key[b]) for b in s.buses}
        self.line_id = [self._id("Line", g.key) for g in s.line_groups]
        self.container: Dict[int, str] = {}         # 母線 -> VoltageLevel か Line
        self.bus_terminal: Dict[int, str] = {}      # 母線 -> 電圧を見る端子
        self.circuit_ids: Dict[int, List[str]] = {}     # 線の行 -> 回線(ACLineSegment)の番号
        self._used_kv: Dict[float, str] = {}
        self._targets: Dict[int, float] = {}        # 母線 -> 電圧の目標値(pu)
        self.count: Dict[str, int] = defaultdict(int)

    def _model_info(self, info: Optional[ModelInfo]) -> ModelInfo:
        info = info if info is not None else load_model_info()
        if info.modeling_authority == MODELING_AUTHORITY:
            info = info.with_(modeling_authority=f"{MODELING_AUTHORITY}#{self.region}")
        if not info.description:
            info = info.with_(description=(
                f"All-Japan-Grid {self.region}({self.f_hz:g} Hz)の潮流計算の網。公開データから機械で組んだ推定の"
                "モデルで、実際の系統の運用値ではない。"))
        return info

    # -- 小さな部品 ----------------------------------------------------------
    @staticmethod
    def _id(*key: object) -> str:
        return mrid("l2", *key)

    def _base(self, kv: float) -> str:
        """公称電圧の番号。使った電圧を控える(境界に無い電圧は EQ で定義する)。"""
        key = round(float(kv), 3)
        if key not in self._used_kv:
            self._used_kv[key] = base_voltage_mrid(key)
        return self._used_kv[key]

    def _terminal(self, equipment: str, number_: int, bus: int, on: bool = True) -> str:
        """機器の端子。EQ で定義し、TP で着く先、SSH で入り切りを書く。"""
        t = self._id("Terminal", equipment, number_)
        self.eq.obj("Terminal", t, {"IdentifiedObject.name": f"T{number_}", "ACDCTerminal.sequenceNumber": number_},
                    {"Terminal.ConductingEquipment": equipment})
        self.tp.obj("Terminal", t, refs={"Terminal.TopologicalNode": self.node_id[bus]}, about=True)
        # 機器と母線の両方が入っているときだけ「接続」。切ってある線や負荷が、読み戻した網で生き返らないようにする
        self.ssh.obj("Terminal", t, {"ACDCTerminal.connected": bool(on and self.structure.bus_on[bus])}, about=True)
        return t

    def _flow(self, terminal: str, p: float, q: float) -> None:
        """端子を通る電力(機器に入る向きが正)。解いた結果がある機器だけに書く。"""
        if math.isfinite(p) and math.isfinite(q):
            self.sv.obj("SvPowerFlow", self._id("SvPowerFlow", terminal),
                        {"SvPowerFlow.p": num(p), "SvPowerFlow.q": num(q)}, {"SvPowerFlow.Terminal": terminal})

    def _place(self, bus: int) -> Dict[str, str]:
        """1 か所に付く機器の置き場所。VoltageLevel の中では電圧を書かない(電圧は VoltageLevel が持つ)。"""
        refs = {"Equipment.EquipmentContainer": self.container[bus]}
        if bus in self.structure.junctions:
            refs["ConductingEquipment.BaseVoltage"] = self._base(self.structure.bus_kv[bus])
        return refs

    def _rows(self, name: str, columns: Iterable[str]) -> Iterator[Injection]:
        """1 か所に付く機器の表を 1 行ずつ読む。"""
        df = table(self.net, name)
        if df is None:
            return
        cols = {c: column(df, c) for c in columns}
        for n, (i, b, nm, on) in enumerate(zip(df.index, df["bus"], column(df, "name"),
                                               column(df, "in_service", True))):
            raw = text(nm)
            yield Injection(int(i), int(b), "" if AUTO_NAME.match(raw) else raw, raw, in_service(on),
                            {c: v[n] for c, v in cols.items()})

    def _results(self, name: str) -> Dict[int, Tuple[float, float]]:
        """解いた結果の (p, q)。無ければ空。"""
        df = table(self.net, f"res_{name}")
        if df is None:
            return {}
        return {int(i): (float(p), float(q)) for i, p, q in zip(df.index, df["p_mw"], df["q_mvar"])}

    def _keyed(self, items: List[Injection], order: List[tuple], given: Iterable[str] = ()) -> List[Tuple[str, int]]:
        """機器の鍵を決めて、``[(鍵, items の中の番号), …]`` を鍵の順に返す。

        鍵は ``given``(発電所の番号など)にあればそれ、無ければ母線の鍵と名前。同じ鍵が 2 つ以上あるときは、
        ``order``(行の中身)の順に #2・#3 を付ける。
        """
        key = {n: f"{self.structure.bus_key[x.bus]}|{x.name}" for n, x in enumerate(items)}
        key.update({n: k for n, k in enumerate(given) if k})
        rank = ranked(key, dict(enumerate(order)))
        return sorted((with_rank(k, rank[n]), n) for n, k in key.items())

    # -- 全体 ---------------------------------------------------------------
    def build(self) -> "Level2Exporter":
        """5 つのファイル(と、資料があれば資産のファイル)の中身を組み立てる。"""
        self._check_tables()
        self._regions()
        self._stations()
        self._lines()
        self._transformers()
        links = self._loads()
        self._shunts()
        links += self._generators()
        self._external_networks()
        self._equivalent_injections(links)
        self._voltage_controls()
        self._own_base_voltages()
        self._state()
        self._positions()
        self.tp.depends_on(self._boundary.model_id, self.eq.model_id)
        self.ssh.depends_on(self.eq.model_id)
        self.sv.depends_on(self.tp.model_id, self.ssh.model_id)
        self.gl.depends_on(self.eq.model_id)
        self.asset = build_assets(self)
        return self

    def _check_tables(self) -> None:
        for name in _OTHER_TABLES:
            df = table(self.net, name)
            if df is not None:
                self.warnings.append(f"{name} の {len(df)} 行は書いていない")
        tr = table(self.net, "trafo")
        if tr is not None:
            shifted = sum(1 for v in column(tr, "shift_degree") if number(v))
            tapped = sum(1 for pos, neutral, step in zip(*(column(tr, c) for c in ("tap_pos", "tap_neutral",
                                                                                   "tap_step_percent")))
                         if number(step) and number(pos) != number(neutral))
            if shifted:
                self.warnings.append(f"変圧器 {shifted} 行の位相角(shift_degree)は書いていない")
            if tapped:
                self.warnings.append(f"変圧器 {tapped} 行のタップ(中立でない位置)は書いていない")
        ld = table(self.net, "load")
        if ld is not None:
            zip_cols = [c for c in ld.columns if c.startswith(("const_z", "const_i"))]
            mixed = sum(1 for vals in zip(*(column(ld, c) for c in zip_cols)) if any(number(v) for v in vals))
            if mixed:
                self.warnings.append(f"負荷 {mixed} 行の電圧特性(定インピーダンス・定電流の割合)は書いていない")

    # -- 地域・変電所・線路 ---------------------------------------------------
    def _regions(self) -> None:
        s = self.structure
        top = self._id("GeographicalRegion", self.region)
        self.eq.obj("GeographicalRegion", top,
                    {"IdentifiedObject.name": label(f"Japan {self.region.title()} {self.f_hz:g}Hz")})
        zones = sorted({x.zone for x in s.sites} | {g.zone for g in s.line_groups})
        self._zone = {z: self._id("SubGeographicalRegion", self.region, z) for z in zones}
        for z, m in self._zone.items():
            self.eq.obj("SubGeographicalRegion", m,
                        {"IdentifiedObject.name": label(REGION_EN.get(z, z)),
                         "IdentifiedObject.description": REGION_JA.get(z)},
                        {"SubGeographicalRegion.Region": top})

    def _stations(self) -> None:
        """変電所・電圧階級・母線と、全部の TopologicalNode。"""
        s = self.structure
        for b in s.junctions:
            self.container[b] = self.line_id[s.group_of_junction[b]]
        self._site_id = []
        for site in s.sites:
            sub = self._id("Substation", site.key)
            self._site_id.append(sub)
            name = label(site.name)
            self.eq.obj("Substation", sub,
                        {"IdentifiedObject.name": name,
                         "IdentifiedObject.description": note(("uid", ",".join(site.uids)),
                                                              ("kind", ",".join(site.kinds)),
                                                              ("name", site.name if site.name != name else ""))},
                        {"Substation.Region": self._zone[site.zone]})
            levels = [s.bus_kv[b] for b in site.buses]
            for b, kv in zip(site.buses, levels):
                level = self.container[b] = self._id("VoltageLevel", s.bus_key[b])
                # 1 つの VoltageLevel に母線は 1 つ(母線の区分の数は資料が無い)。同じ電圧でつながっていない母線は
                # 別の VoltageLevel にして、母線の名前で見分ける
                same = levels.count(kv) > 1
                self.eq.obj("VoltageLevel", level,
                            {"IdentifiedObject.name": label(s.short_name(b)) if same else f"{kv:g}kV"},
                            {"VoltageLevel.Substation": sub, "VoltageLevel.BaseVoltage": self._base(kv)})
                bar = self._id("BusbarSection", s.bus_key[b])
                self.eq.obj("BusbarSection", bar, {"IdentifiedObject.name": f"{kv:g}kV 母線"},
                            {"Equipment.EquipmentContainer": level})
                self.bus_terminal[b] = self._terminal(bar, 1, b)
        for b in sorted(s.buses, key=s.bus_key.__getitem__):
            full = s.short_name(b)
            name = label(full)
            self.tp.obj("TopologicalNode", self.node_id[b],
                        {"IdentifiedObject.name": name,
                         "IdentifiedObject.description": note(("canon", s.bus_canon[b]),
                                                              ("name", full if full != name else ""))},
                        {"TopologicalNode.BaseVoltage": self._base(s.bus_kv[b]),
                         "TopologicalNode.ConnectivityNodeContainer": self.container[b]})

    def _lines(self) -> None:
        """線路(Line)と、回線ごとの ACLineSegment・熱容量。"""
        s = self.structure
        for g, m in zip(s.line_groups, self.line_id):
            name = label(g.name)
            self.eq.obj("Line", m, {"IdentifiedObject.name": name,
                                    "IdentifiedObject.description": note(("kv", f"{g.kv:g}"),
                                                                         ("name", g.name if g.name != name else ""))},
                        {"Line.Region": self._zone[g.zone]})
        patl = self._id("OperationalLimitType", self.region, "PATL")
        self.eq.obj("OperationalLimitType", patl,
                    {"IdentifiedObject.name": "PATL",
                     "IdentifiedObject.description": "連続して流せる電流(Permanently Admissible Transmission Loading)"},
                    enums={"OperationalLimitType.direction": "OperationalLimitDirectionKind.absoluteValue",
                           "entsoe:OperationalLimitType.limitType": "entsoe:LimitTypeKind.patl"})
        ln = self.net.line
        cols = [column(ln, c) for c in ("length_km", "r_ohm_per_km", "x_ohm_per_km", "c_nf_per_km", "g_us_per_km",
                                        "max_i_ka", "df", "in_service")]
        values = {int(i): v for i, *v in zip(ln.index, *cols)}
        omega = 2.0 * math.pi * self.f_hz
        for i in sorted(s.lines, key=lambda i: (s.circuits[i].key, s.circuits[i].first)):
            length, r, x, c, g, amps, derate, on = values[i]
            length, on = number(length), in_service(on)
            f, t = s.line_ends[i]
            unit = s.circuits[i]
            # 1 回線のインピーダンス。n 回線は n 個の機器になり、並列にすると元の行と同じになる
            electrical = {"Conductor.length": num(length),
                          "ACLineSegment.r": num(number(r) * length),
                          "ACLineSegment.x": num(number(x) * length),
                          "ACLineSegment.bch": num(omega * number(c) * 1e-9 * length),
                          "ACLineSegment.gch": num(number(g) * 1e-6 * length)}
            amps = number(amps) * (number(derate, 1.0) or 1.0)
            limit = num(amps * 1000.0) if 0.0 < amps < NO_LIMIT_KA else None
            kv = self._base(s.bus_kv[f])
            raw = s.line_name[i]
            ids = self.circuit_ids[i] = []
            for no, group, tag in s.split_circuits(i):
                m = self._id("ACLineSegment", unit.key, no)
                ids.append(m)
                base = s.line_groups[group].name
                shown = label(base, f" {tag}" if tag else "")
                whole = raw == base and shown.startswith(base)      # 元の名前がそのまま入っている
                self.eq.obj("ACLineSegment", m,
                            {"IdentifiedObject.name": shown,
                             "IdentifiedObject.description": note(
                                 ("canon", s.line_canon[i]), ("circuit", f"{no}/{unit.total}"),
                                 ("name", "" if whole or AUTO_NAME.match(raw) else raw)),
                             **electrical},
                            {"Equipment.EquipmentContainer": self.line_id[group],
                             "ConductingEquipment.BaseVoltage": kv})
                first = self._terminal(m, 1, f, on)
                self._terminal(m, 2, t, on)
                if limit:
                    limits = self._id("OperationalLimitSet", first)
                    self.eq.obj("OperationalLimitSet", limits, {"IdentifiedObject.name": "熱容量"},
                                {"OperationalLimitSet.Terminal": first})
                    self.eq.obj("CurrentLimit", self._id("CurrentLimit", limits),
                                {"IdentifiedObject.name": "連続", "CurrentLimit.value": limit},
                                {"OperationalLimit.OperationalLimitSet": limits,
                                 "OperationalLimit.OperationalLimitType": patl})
                self.count["circuits"] += 1

    def _transformers(self) -> None:
        """変圧器。1 台 = 1 つの PowerTransformer。"""
        tr = table(self.net, "trafo")
        if tr is None:
            return
        s = self.structure
        cols = [column(tr, c) for c in ("sn_mva", "vn_hv_kv", "vn_lv_kv", "vk_percent", "vkr_percent", "pfe_kw",
                                        "i0_percent", "in_service", "name", "canon_id")]
        rows = {int(i): v for i, *v in zip(tr.index, tr["hv_bus"], tr["lv_bus"], *cols)}
        for i in sorted(rows, key=lambda i: (s.banks[i].key, s.banks[i].first)):
            hv, lv, sn, vhv, vlv, vk, vkr, pfe, i0, on, raw, canon = rows[i]
            hv, lv, on, raw = int(hv), int(lv), in_service(on), text(raw)
            unit = s.banks[i]
            sn = number(sn, 1.0) or 1.0
            vhv, vlv = number(vhv) or s.bus_kv[hv], number(vlv) or s.bus_kv[lv]
            # 銘板の値を高圧側のオームとジーメンスに直す。2 巻線は、高圧側(端 1)に全部、低圧側(端 2)に 0 を書く
            base = vhv * vhv / sn
            z, r = number(vk) / 100.0 * base, number(vkr) / 100.0 * base
            x = math.sqrt(max(z * z - r * r, 0.0))
            g, y = number(pfe) / 1000.0 / (vhv * vhv), number(i0) / 100.0 / base
            b = -math.sqrt(max(y * y - g * g, 0.0))
            generated = raw.startswith("trafo") or not raw
            base_name = f"{vhv:g}/{vlv:g}kV" if generated else raw
            for no in range(unit.first, unit.first + unit.count):
                m = self._id("PowerTransformer", unit.key, no)
                name = label(base_name, f" {no}B" if generated or unit.total > 1 else "")
                self.eq.obj("PowerTransformer", m,
                            {"IdentifiedObject.name": name,
                             "IdentifiedObject.description": note(("canon", text(canon)),
                                                                  ("unit", f"{no}/{unit.total}"),
                                                                  ("name", raw if raw != name else ""))},
                            {"Equipment.EquipmentContainer": self._site_id[s.site_of[hv]]})
                for end, bus, rated, values in ((1, hv, vhv, (r, x, g, b)), (2, lv, vlv, (0.0, 0.0, 0.0, 0.0))):
                    terminal = self._terminal(m, end, bus, on)
                    self.eq.obj("PowerTransformerEnd", self._id("PowerTransformerEnd", m, end),
                                {"IdentifiedObject.name": f"{rated:g}kV 側",
                                 "TransformerEnd.endNumber": end,
                                 "PowerTransformerEnd.r": num(values[0]),
                                 "PowerTransformerEnd.x": num(values[1]),
                                 "PowerTransformerEnd.g": num(values[2]),
                                 "PowerTransformerEnd.b": num(values[3]),
                                 "PowerTransformerEnd.ratedU": num(rated),
                                 "PowerTransformerEnd.ratedS": num(sn)},
                                {"PowerTransformerEnd.PowerTransformer": m,
                                 "TransformerEnd.BaseVoltage": self._base(s.bus_kv[bus]),
                                 "TransformerEnd.Terminal": terminal})
                self.count["banks"] += 1

    # -- 1 か所に付く機器 -----------------------------------------------------
    def _loads(self) -> List[Tuple[Injection, float, float]]:
        """需要。島の外へ送り出す分(連系線)は書かずに返す。"""
        s, links, items = self.structure, [], []
        for x in self._rows("load", ("p_mw", "q_mvar", "scaling", "type")):
            scale = number(x.values["scaling"], 1.0)
            x.values.update(p=number(x.values["p_mw"]) * scale, q=number(x.values["q_mvar"]) * scale)
            if _is_link(x):
                links.append((x, x.values["p"], x.values["q"]))
            else:
                items.append(x)
        results = self._results("load")
        for key, n in self._keyed(items, [(x.values["p"], x.values["q"], x.on) for x in items]):
            x = items[n]
            m = self._id("EnergyConsumer", key)
            name = label(x.name or s.short_name(x.bus), "" if x.name else " 負荷")
            self.eq.obj("EnergyConsumer", m, {"IdentifiedObject.name": name}, self._place(x.bus))
            t = self._terminal(m, 1, x.bus, x.on)
            self.ssh.obj("EnergyConsumer", m, {"EnergyConsumer.p": num(x.values["p"]),
                                               "EnergyConsumer.q": num(x.values["q"])}, about=True)
            if x.on and x.row in results:
                self._flow(t, *results[x.row])
        return links

    def _shunts(self) -> None:
        """調相設備(コンデンサ・リアクトル)。1 段あたりの g・b は、定格電圧での p・q から決める。"""
        s = self.structure
        items = list(self._rows("shunt", ("p_mw", "q_mvar", "vn_kv", "step", "max_step")))
        results = self._results("shunt")
        order = [(number(x.values["q_mvar"]), number(x.values["p_mw"]), number(x.values["step"], 1.0), x.on)
                 for x in items]
        for key, n in self._keyed(items, order):
            x = items[n]
            vn = number(x.values["vn_kv"]) or s.bus_kv[x.bus]
            step = int(number(x.values["step"], 1.0))
            m = self._id("LinearShuntCompensator", key)
            name = label(x.name or s.short_name(x.bus), "" if x.name else " 調相")
            self.eq.obj("LinearShuntCompensator", m,
                        {"IdentifiedObject.name": name,
                         "ShuntCompensator.nomU": num(vn),
                         "ShuntCompensator.maximumSections": max(int(number(x.values["max_step"], 1.0)), step, 1),
                         "ShuntCompensator.normalSections": step,
                         "LinearShuntCompensator.gPerSection": num(number(x.values["p_mw"]) / vn ** 2),
                         "LinearShuntCompensator.bPerSection": num(-number(x.values["q_mvar"]) / vn ** 2)},
                        self._place(x.bus))
            t = self._terminal(m, 1, x.bus, x.on)
            self.ssh.obj("LinearShuntCompensator", m, {"ShuntCompensator.sections": step,
                                                       "RegulatingCondEq.controlEnabled": False}, about=True)
            self.sv.obj("SvShuntCompensatorSections", self._id("SvShuntCompensatorSections", m),
                        {"SvShuntCompensatorSections.sections": step if x.on else 0},
                        {"SvShuntCompensatorSections.ShuntCompensator": m})
            if x.on and x.row in results:
                self._flow(t, *results[x.row])

    def _generators(self) -> List[Tuple[Injection, float, float]]:
        """発電所。``gen`` は電圧を保つ機械、``sgen`` は決まった出力の機械。連系線の sgen は書かずに返す。"""
        links, items, kinds = [], [], []
        columns = ("p_mw", "q_mvar", "vm_pu", "scaling", "sn_mva", "min_p_mw", "max_p_mw", "min_q_mvar", "max_q_mvar",
                   "type", "fuel", "fuel_type", "plant_id")
        for kind in ("gen", "sgen"):
            for x in self._rows(kind, columns):
                scale = number(x.values["scaling"], 1.0)
                x.values.update(p=number(x.values["p_mw"]) * scale, q=number(x.values["q_mvar"]) * scale)
                if kind == "sgen" and _is_link(x):
                    links.append((x, -x.values["p"], -x.values["q"]))
                else:
                    items.append(x)
                    kinds.append(kind)
        results = {kind: self._results(kind) for kind in ("gen", "sgen")}
        order = [(kind, -number(x.values["max_p_mw"]), -x.values["p"], x.values["q"], x.on, x.name,
                  text(x.values["type"]), self.structure.bus_key[x.bus]) for kind, x in zip(kinds, items)]
        for key, n in self._keyed(items, order, (text(x.values["plant_id"]) for x in items)):
            self._machine(kinds[n], key, items[n], results[kinds[n]].get(items[n].row))
        return links

    def _machine(self, kind: str, key: str, x: Injection, result: Optional[Tuple[float, float]]) -> None:
        """発電設備(GeneratingUnit の下位のクラス)と同期機の組。発電所 1 か所を 1 台にまとめている。"""
        s, v = self.structure, x.values
        given, fuel = fuel_of(v, x.name)
        cls, fossil = FUELS[fuel]
        p, q = v["p"], v["q"]
        if result is not None and x.on and all(map(math.isfinite, result)):
            q = result[1] if kind == "gen" else q
        full = x.name or f"{s.short_name(x.bus)} 発電機"
        name = label(full)
        # 発電設備は、クラスが変わったら番号も新しくする(R.4.2.1.6)。同期機のクラスは変わらないので、番号も変わらない
        unit, machine = self._id(cls, key), self._id("SynchronousMachine", key)
        most = max(number(v["max_p_mw"], p), 0.0)
        rated = number(v["sn_mva"])
        plant = text(v["plant_id"])
        enums = {}
        if cls == "WindGeneratingUnit":
            enums["WindGeneratingUnit.windGenUnitType"] = (
                "WindGenUnitKind.offshore" if _OFFSHORE.search(full) else "WindGenUnitKind.onshore")
        pumped = cls == "HydroGeneratingUnit" and (fuel == "pumped_hydro" or bool(_PUMPED.search(full)))
        if pumped:
            enums["HydroGeneratingUnit.energyConversionCapability"] = "HydroEnergyConversionKind.pumpAndGenerator"
        self.eq.obj(cls, unit,
                    {"IdentifiedObject.name": name,
                     "IdentifiedObject.description": note(("plant", plant), ("fuel", given),
                                                          ("name", full if full != name else "")),
                     "Equipment.aggregate": True,
                     "GeneratingUnit.initialP": num(p),
                     "GeneratingUnit.minOperatingP": num(number(v["min_p_mw"])),
                     "GeneratingUnit.maxOperatingP": num(most),
                     # nominalP は正で、定格容量(ratedS)以下という決まり
                     "GeneratingUnit.nominalP": num(most) if most > 0 and (rated <= 0 or most <= rated) else None},
                    {"Equipment.EquipmentContainer": self._site_id[s.site_of[x.bus]]}, enums)
        if fossil:
            self.eq.obj("FossilFuel", self._id("FossilFuel", key), {"IdentifiedObject.name": fossil},
                        {"FossilFuel.ThermalGeneratingUnit": unit}, {"FossilFuel.fossilFuelType": f"FuelType.{fossil}"})
        low, high = (number(v[c], math.nan) for c in ("min_q_mvar", "max_q_mvar"))
        refs = {"RotatingMachine.GeneratingUnit": unit, **self._place(x.bus)}
        if kind == "gen":
            refs["RegulatingCondEq.RegulatingControl"] = self._control(x.bus, number(v["vm_pu"], 1.0), x.on)
        self.eq.obj("SynchronousMachine", machine,
                    {"IdentifiedObject.name": name,
                     "Equipment.aggregate": True,
                     "RotatingMachine.ratedS": num(rated) if rated > 0 else None,
                     "SynchronousMachine.minQ": num(low) if math.isfinite(low) else None,
                     "SynchronousMachine.maxQ": num(high) if math.isfinite(high) else None},
                    refs, {"SynchronousMachine.type": "SynchronousMachineKind.generatorOrMotor" if pumped
                           else "SynchronousMachineKind.generator"})
        t = self._terminal(machine, 1, x.bus, x.on)
        self.ssh.obj(cls, unit, {"GeneratingUnit.normalPF": 0}, about=True)
        # CGMES の符号は、機器に入る向きが正。発電は負になる
        self.ssh.obj("SynchronousMachine", machine,
                     {"RotatingMachine.p": num(-p), "RotatingMachine.q": num(-q),
                      "RegulatingCondEq.controlEnabled": kind == "gen",
                      "SynchronousMachine.referencePriority": 0}, about=True,
                     enums={"SynchronousMachine.operatingMode": "SynchronousMachineOperatingMode.generator"})
        if x.on and result is not None:
            self._flow(t, -result[0], -result[1])
        self.count["machines"] += 1

    def _external_networks(self) -> None:
        """電圧と位相の基準(ext_grid)。1 つのまとまりに 1 つある。"""
        s = self.structure
        items = list(self._rows("ext_grid", ("vm_pu", "max_p_mw", "min_p_mw", "max_q_mvar", "min_q_mvar")))
        results = self._results("ext_grid")
        for key, n in self._keyed(items, [(number(x.values["vm_pu"], 1.0), x.on) for x in items]):
            x = items[n]
            m = self._id("ExternalNetworkInjection", key)
            name = label(x.name or s.short_name(x.bus), "" if x.name else " 基準")
            v = x.values
            self.eq.obj("ExternalNetworkInjection", m,
                        {"IdentifiedObject.name": name,
                         "ExternalNetworkInjection.governorSCD": 0,
                         "ExternalNetworkInjection.maxP": num(number(v["max_p_mw"], UNLIMITED)),
                         "ExternalNetworkInjection.minP": num(number(v["min_p_mw"], -UNLIMITED)),
                         "ExternalNetworkInjection.maxQ": num(number(v["max_q_mvar"], UNLIMITED)),
                         "ExternalNetworkInjection.minQ": num(number(v["min_q_mvar"], -UNLIMITED))},
                        {"RegulatingCondEq.RegulatingControl":
                         self._control(x.bus, number(v["vm_pu"], 1.0), x.on, first=True), **self._place(x.bus)})
            t = self._terminal(m, 1, x.bus, x.on)
            p, q = results.get(x.row, (0.0, 0.0))
            p, q = number(p), number(q)
            # referencePriority = 1 が位相の基準。どのまとまりの基準も同じ 1 にする
            self.ssh.obj("ExternalNetworkInjection", m,
                         {"ExternalNetworkInjection.p": num(-p), "ExternalNetworkInjection.q": num(-q),
                          "ExternalNetworkInjection.referencePriority": 1,
                          "RegulatingCondEq.controlEnabled": True}, about=True)
            if x.on and x.row in results:
                self._flow(t, -p, -q)

    def _equivalent_injections(self, links: List[Tuple[Injection, float, float]]) -> None:
        """島の外との出入り(直流連系・地域間の境界)。変換器の資料が無いので、着く母線の注入として表す。"""
        s = self.structure
        items = []
        for x, p, q in links:
            m = _LINK_NAME.match(x.raw_name)
            kind = "dc" if m and m["kind"] == "dclink" else "interconnector"
            items.append((f"{self.region}|{x.raw_name}|{s.bus_key[x.bus]}", x.raw_name, x.bus, x.on, p, q, kind))
        for name, bus in self._dc_ends():
            items.append((f"{self.region}|{name}|{s.bus_key[bus]}", name, bus, False, 0.0, 0.0, "dc"))
        rank = ranked({n: it[0] for n, it in enumerate(items)}, {n: it[3:6] for n, it in enumerate(items)})
        for key, n in sorted((with_rank(it[0], rank[n]), n) for n, it in enumerate(items)):
            _k, full, bus, on, p, q, kind = items[n]
            m = self._id("EquivalentInjection", key)
            name = label(full)
            self.eq.obj("EquivalentInjection", m,
                        {"IdentifiedObject.name": name,
                         "IdentifiedObject.description": note(("kind", kind), ("name", full if full != name else "")),
                         "EquivalentInjection.regulationCapability": False}, self._place(bus))
            t = self._terminal(m, 1, bus, on)
            self.ssh.obj("EquivalentInjection", m,
                         {"EquivalentInjection.p": num(p), "EquivalentInjection.q": num(q),
                          "EquivalentInjection.regulationStatus": False}, about=True)
            if on:
                self._flow(t, p, q)
            self.count["equivalent_injections"] += 1

    def _dc_ends(self) -> List[Tuple[str, int]]:
        """島の中の直流連系線(``cim_role`` = dc の行)の両端の変換所。``[(名前, 母線), …]``。"""
        s, ln = self.structure, self.net.line
        ends = {int(i): (int(f), int(t), text(nm)) for i, f, t, nm in zip(ln.index, ln["from_bus"], ln["to_bus"],
                                                                          column(ln, "name"))}
        groups, degree, bus_at = Groups(), defaultdict(int), {}
        for i in self.dc_rows:
            f, t, _nm = ends[i]
            groups.join(s.node(f), s.node(t))
            for b in (f, t):
                degree[s.node(b)] += 1
                bus_at[s.node(b)] = b
        names: Dict[object, set] = defaultdict(set)
        for i in self.dc_rows:
            names[groups.find(s.node(ends[i][0]))].add(ends[i][2])
        out = []
        for node, n in degree.items():
            if n == 1:
                b = bus_at[node]
                place = s.sites[s.site_of[b]].name if b in s.site_of else s.short_name(b)
                out.append((f"{min(names[groups.find(node)])}({place})", b))
        return out

    # -- 電圧の制御 -----------------------------------------------------------
    def _control(self, bus: int, vm_pu: float, on: bool, first: bool = False) -> str:
        """母線の電圧の制御。同じ母線の発電機と外部系統で 1 つを共有する(同じ端子に 2 つ置けない)。"""
        known = self._targets.get(bus)
        if known is None or (on and first):
            self._targets[bus] = vm_pu
        elif on and abs(known - vm_pu) > 1e-9:
            self.warnings.append(f"母線 {self.structure.short_name(bus)} の発電機の電圧の目標値がそろっていない")
        return self._id("RegulatingControl", self.structure.bus_key[bus])

    def _voltage_controls(self) -> None:
        s = self.structure
        for bus in sorted(self._targets, key=s.bus_key.__getitem__):
            m = self._id("RegulatingControl", s.bus_key[bus])
            self.eq.obj("RegulatingControl", m, {"IdentifiedObject.name": label(s.short_name(bus), " 電圧")},
                        {"RegulatingControl.Terminal": self.bus_terminal[bus]},
                        {"RegulatingControl.mode": "RegulatingControlModeKind.voltage"})
            self.ssh.obj("RegulatingControl", m,
                         {"RegulatingControl.discrete": False, "RegulatingControl.enabled": True,
                          "RegulatingControl.targetValue": num(self._targets[bus] * s.bus_kv[bus])},
                         enums={"RegulatingControl.targetValueUnitMultiplier": "UnitMultiplier.k"}, about=True)

    def _own_base_voltages(self) -> None:
        """境界に無い電圧だけを、この EQ で定義する(R.4.5.7.2)。"""
        self.own_voltages = sorted((kv for kv in self._used_kv if kv not in self._boundary_kv), reverse=True)
        for kv in self.own_voltages:
            write_base_voltage(self.eq, kv)
        self.eq.depends_on(self._boundary.model_id)

    # -- 解いた結果と位置 -----------------------------------------------------
    def _state(self) -> None:
        s = self.structure
        res = table(self.net, "res_bus")
        solved: Dict[int, Tuple[float, float]] = {}
        if res is not None:
            solved = {int(b): (float(vm), float(va)) for b, vm, va in zip(res.index, res["vm_pu"], res["va_degree"])
                      if math.isfinite(vm) and math.isfinite(va)}
        if not solved:
            self.warnings.append("解いた結果(res_bus)が無いので、SV に電圧を書いていない")
        for reference, members in s.energized_islands():
            nodes = [self.node_id[b] for b in members if b in solved]
            if reference in solved:
                self.sv.obj("TopologicalIsland", self._id("TopologicalIsland", s.bus_key[reference]),
                            {"IdentifiedObject.name": label(s.short_name(reference))},
                            {"TopologicalIsland.AngleRefTopologicalNode": self.node_id[reference],
                             "TopologicalIsland.TopologicalNodes": nodes})
                self.count["islands"] += 1
        for b in sorted(solved, key=s.bus_key.__getitem__):
            vm, va = solved[b]
            self.sv.obj("SvVoltage", self._id("SvVoltage", s.bus_key[b]),
                        {"SvVoltage.v": num(vm * s.bus_kv[b]), "SvVoltage.angle": num(va)},
                        {"SvVoltage.TopologicalNode": self.node_id[b]})

    def _positions(self) -> None:
        s = self.structure
        system = self._id("CoordinateSystem", self.region)
        self.gl.obj("CoordinateSystem", system, {"IdentifiedObject.name": "WGS84",
                                                 "CoordinateSystem.crsUrn": "urn:ogc:def:crs:EPSG::4326"})

        def locate(resource: str, points: List[Tuple[float, float]]) -> None:
            place = self._id("Location", resource)
            self.gl.obj("Location", place, refs={"Location.CoordinateSystem": system,
                                                 "Location.PowerSystemResources": resource})
            for n, (lon, lat) in enumerate(points, 1):
                self.gl.obj("PositionPoint", self._id("PositionPoint", resource, n),
                            {"PositionPoint.sequenceNumber": n, "PositionPoint.xPosition": num(lon),
                             "PositionPoint.yPosition": num(lat)}, {"PositionPoint.Location": place})

        for site, m in zip(s.sites, self._site_id):
            if site.position:
                locate(m, [site.position])
        if self.line_routes and "geo" in self.net.line.columns:
            ln = self.net.line
            shape = dict(zip((int(i) for i in ln.index), ln["geo"].tolist()))
            for i in sorted(s.lines, key=lambda i: (s.circuits[i].key, s.circuits[i].first)):
                points = route(shape[i])
                if points:
                    # 同じ鉄塔に載る回線の道筋は同じなので、1 回線目だけに書く
                    locate(self.circuit_ids[i][0], points)
                    self.count["routes"] += 1

    # -- 書き出し -------------------------------------------------------------
    @property
    def writers(self) -> Dict[str, RdfWriter]:
        """プロファイルの名前 -> 書き手(交換の一式の 5 つ)。"""
        return dict(zip(PROFILES, (self.eq, self.tp, self.ssh, self.sv, self.gl)))

    def write(self, out_dir: str, xml: bool = True, zipped: bool = False) -> dict:
        """ファイルに書き、数のまとめを返す。

        Args:
            out_dir: 書き先。
            xml: ``<島>_L2_<プロファイル>.xml`` を 5 つ書くか。
            zipped: 5 つを ``<島>_L2.zip`` にまとめて書くか。資産のファイルは CGMES 2.4.15 のプロファイルではない
                ので、この zip には入れず ``<島>_L2_ASSET.xml``・``.zip`` に分ける。
        """
        os.makedirs(out_dir, exist_ok=True)
        files, members = {}, []
        for profile, writer in self.writers.items():
            name, data = f"{self.region}_L2_{profile}.xml", writer.to_bytes()
            files[profile] = (name, writer.object_count)
            members.append((name, data))
            if xml:
                _save(out_dir, name, data)
        s = self.structure
        gens = sum(len(self.net[t]) for t in ("gen", "sgen") if table(self.net, t) is not None)
        summary = {
            "region": self.region, "files": files, "buses": len(self.net.bus), "lines": len(self.net.line),
            "trafos": _rows_of(self.net, "trafo"), "loads": _rows_of(self.net, "load"), "gens": gens,
            "ext_grids": _rows_of(self.net, "ext_grid"), "shunts": _rows_of(self.net, "shunt"),
            "substations": len(s.sites), "junctions": len(s.junctions), "line_containers": len(s.line_groups),
            "circuits": self.count["circuits"], "transformer_units": self.count["banks"],
            "machines": self.count["machines"], "equivalent_injections": self.count["equivalent_injections"],
            "topological_islands": self.count["islands"], "line_routes": self.count["routes"],
            "skipped_line_rows": {"dc": len(self.dc_rows), "tie": len(self.tie_rows)},
            "base_voltages": sorted((kv for kv in self._used_kv if kv in self._boundary_kv), reverse=True),
            "own_base_voltages": self.own_voltages,
            "model_ids": {p: w.model_id for p, w in self.writers.items()},
            "warnings": list(dict.fromkeys(self.warnings)),
        }
        if zipped:
            summary["zip"] = _save_zip(out_dir, f"{self.region}_L2.zip", members)
        if self.asset is not None:
            name, data = f"{self.region}_L2_ASSET.xml", self.asset.to_bytes()
            summary["asset"] = (name, self.asset.object_count)
            if xml:
                _save(out_dir, name, data)
            if zipped:
                summary["asset_zip"] = _save_zip(out_dir, f"{self.region}_L2_ASSET.zip", [(name, data)])
        return summary


def _save(out_dir: str, name: str, data: bytes) -> None:
    with open(os.path.join(out_dir, name), "wb") as fh:
        fh.write(data)


def _save_zip(out_dir: str, name: str, members: List[Tuple[str, bytes]]) -> dict:
    data = zip_bytes(members)
    _save(out_dir, name, data)
    return {"name": name, "bytes": len(data)}


def _rows_of(net, name: str) -> int:
    df = table(net, name)
    return 0 if df is None else len(df)


def _is_link(x: Injection) -> bool:
    """島の外との出入りを表す行か(直流連系 ``dclink_…``、地域間の境界 ``boundary_…``・``day_boundary_…``)。"""
    return bool(_LINK_NAME.match(x.raw_name)) or text(x.values.get("type")) == "boundary_import"


def net_to_cgmes(net, region: str, out_dir: str, f_hz: Optional[float] = None, info: Optional[ModelInfo] = None,
                 boundary_voltages: Optional[Iterable[float]] = None, line_routes: bool = True, xml: bool = True,
                 zipped: bool = False) -> dict:
    """網を CGMES のファイルに書く(:class:`Level2Exporter` を 1 回で使う形)。返り値は数のまとめ。"""
    exporter = Level2Exporter(net, region, f_hz=f_hz, info=info, boundary_voltages=boundary_voltages,
                              line_routes=line_routes)
    return exporter.build().write(out_dir, xml=xml, zipped=zipped)
