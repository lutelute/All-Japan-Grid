"""Level 2(CGMES 2.4.15)の書き出しの試験。

網を 2 つ使う。

* ``_build_reference_net`` … 小さな合成の網。書いて cim2pp で読み戻した網が、元と電気的に同じかを見る。過去に直した
  誤り(REVIEW_FINDINGS P0)が戻らないことの確かめを兼ねる。

  - #1 並列の回線・変圧器のバンクが、合成のインピーダンスまで残る
  - #2 切ってある線・負荷が、読み戻した網で生き返らない(ACDCTerminal.connected)
  - #3 需要を縮めたあとの発電の配り直し
  - #8 Conductor.length は km(以前は m のまま書いて 1000 倍になっていた)

* ``_build_canonical_like_net`` … 正典の網の列(uid・canon_id・kind・cim_role・geo・plant_id)をまねた網。変電所・
  分岐点・線路・回線・連系線の表し方と、番号(mRID)の決まりを見る。

2026-12-24 に、並列を 1 つの機器に焼き込む書き方をやめ、1 回線・1 台ずつの機器にした(CGMES R.4.2.1.1: 1 つの実物は
1 つの物で表す)。それに合わせて、線と変圧器の名前(``l12`` → ``l12 1L``・``l12 2L``、``t34`` → ``t34 1B``〜``3B``)と
数を確かめる所を直した。
"""

import copy
import json
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict

import numpy as np
import pytest

pp = pytest.importorskip("pandapower")

from src.cim.boundary import BOUNDARY_VOLTAGES, build_boundary, generate_boundary  # noqa: E402
from src.cim.canonical import annotate  # noqa: E402
from src.cim.check import check_references  # noqa: E402
from src.cim.core import DATA_DIR, load_model_info, osm_snapshot_time  # noqa: E402
from src.cim.exporter import export_region  # noqa: E402
from src.cim.level2 import PROFILES, Level2Exporter, net_to_cgmes  # noqa: E402
from src.cim.structure import circuit_names  # noqa: E402

RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
PREFIX = {"http://iec.ch/TC57/2013/CIM-schema-cim16#": "",
          "http://entsoe.eu/CIM/SchemaExtension/3/1#": "entsoe:",
          "http://iec.ch/TC57/61970-552/ModelDescription/1#": "md:",
          "https://github.com/lutelute/All-Japan-Grid/CIM/SchemaExtension/1#": "ajg:"}
BOUNDARY_FILES = ("AllJapan_EQ_BD.xml", "AllJapan_TP_BD.xml")


# ---------------------------------------------------------------------------
# 1. 合成の網: 読み戻して電気的に同じか
# ---------------------------------------------------------------------------
def _build_reference_net():
    """Synthetic net containing every fixed failure mode."""
    net = pp.create_empty_network(sn_mva=100.0, f_hz=60.0)
    b1 = pp.create_bus(net, vn_kv=110.0, name="b1")
    b2 = pp.create_bus(net, vn_kv=110.0, name="b2")
    b3 = pp.create_bus(net, vn_kv=110.0, name="b3")
    b4 = pp.create_bus(net, vn_kv=20.0, name="b4")
    pp.create_ext_grid(net, b1, vm_pu=1.02, name="slack")
    # double-circuit line (P0 #1)
    pp.create_line_from_parameters(
        net, b1, b2, length_km=50.0, r_ohm_per_km=0.06, x_ohm_per_km=0.4,
        c_nf_per_km=11.0, max_i_ka=1.0, parallel=2, name="l12")
    pp.create_line_from_parameters(
        net, b2, b3, length_km=30.0, r_ohm_per_km=0.06, x_ohm_per_km=0.4,
        c_nf_per_km=11.0, max_i_ka=1.0, name="l23")
    # out-of-service line that must NOT re-energize (P0 #2)
    pp.create_line_from_parameters(
        net, b1, b3, length_km=40.0, r_ohm_per_km=0.06, x_ohm_per_km=0.4,
        c_nf_per_km=11.0, max_i_ka=1.0, in_service=False, name="l13_off")
    # 3-bank parallel transformer (P0 #1)
    pp.create_transformer_from_parameters(
        net, b3, b4, sn_mva=40.0, vn_hv_kv=110.0, vn_lv_kv=20.0,
        vk_percent=10.0, vkr_percent=0.5, pfe_kw=30.0, i0_percent=0.1,
        parallel=3, name="t34")
    pp.create_load(net, b4, p_mw=30.0, q_mvar=10.0, name="ld4")
    # poison load: 999 MW, disabled — must stay disconnected (P0 #2)
    pp.create_load(net, b2, p_mw=999.0, q_mvar=300.0, in_service=False,
                   name="poison")
    pp.create_gen(net, b3, p_mw=20.0, vm_pu=1.01, max_p_mw=50.0,
                  min_p_mw=0.0, name="g3")
    pp.runpp(net)
    return net


def _files(out_dir, region="okinawa", zipped=False):
    names = [f"{region}_L2.zip", "AllJapan_BD.zip"] if zipped else [
        *(f"{region}_L2_{p}.xml" for p in PROFILES), *BOUNDARY_FILES]
    return [f"{out_dir}/{n}" for n in names]


def _roundtrip(net, out_dir, region="okinawa"):
    """Export ``net`` as CGMES and import it back via cim2pp."""
    from pandapower.converter.cim.cim2pp.from_cim import from_cim

    summary = net_to_cgmes(net, region, out_dir, f_hz=60.0)
    generate_boundary(out_dir, summary["base_voltages"])
    return from_cim(file_list=_files(out_dir, region))


@pytest.fixture(scope="module")
def nets(tmp_path_factory):
    """(original solved net, solved round-trip net) — built once."""
    net = _build_reference_net()
    net2 = _roundtrip(net, str(tmp_path_factory.mktemp("cgmes")))
    pp.runpp(net2)
    return net, net2


def _bus_map(net, net2):
    """original bus index -> round-trip bus index.

    以前は線と変圧器の名前から母線をたどっていた(cim2pp が ConnectivityNode を母線にしていて、名前が残らなかった)。
    いまは母線・枝型で書くので、TopologicalNode の名前がそのまま母線の名前になる。
    """
    back = {str(n): int(j) for j, n in net2.bus["name"].items()}
    return {int(i): back[str(n)] for i, n in net.bus["name"].items()}


class TestElectricalIdentity:
    # 許す差を 1e-4 pu・1e-3 度 から 1e-6 pu・1e-4 度 に狭めた(書く桁を小数 4〜6 桁から有効数字 12 桁にしたため)
    def test_bus_voltages_match(self, nets):
        net, net2 = nets
        mapping = _bus_map(net, net2)
        assert len(mapping) == len(net.bus) == len(net2.bus), "round-trip lost buses"
        for i, j in mapping.items():
            vm1 = float(net.res_bus.at[i, "vm_pu"])
            vm2 = float(net2.res_bus.at[j, "vm_pu"])
            assert abs(vm1 - vm2) < 1e-6, f"bus{i}: {vm1} != {vm2}"

    def test_bus_angles_match(self, nets):
        net, net2 = nets
        for i, j in _bus_map(net, net2).items():
            a1 = float(net.res_bus.at[i, "va_degree"])
            a2 = float(net2.res_bus.at[j, "va_degree"])
            assert abs(a1 - a2) < 1e-4, f"bus{i}: {a1} != {a2}"


class TestParallelPreserved:
    def test_line_effective_impedance(self, nets):
        """P0 #1: 2 回線の線は 2 つの機器になり、並列にすると元の行と同じ抵抗(半分)になる。"""
        _net, net2 = nets
        rows = net2.line[net2.line.name.isin(["l12 1L", "l12 2L"])]
        assert len(rows) == 2 and (rows.parallel == 1).all()
        each = rows.r_ohm_per_km * rows.length_km
        assert each.tolist() == pytest.approx([0.06 * 50.0] * 2)        # 1 回線は元のまま
        assert 1.0 / (1.0 / each).sum() == pytest.approx(0.06 * 50.0 / 2)  # 1.5 ohm effective

    def test_trafo_bank_rating_and_vk(self, nets):
        """P0 #1: 3 台の 40 MVA は 3 つの機器になり、合わせて 120 MVA。vk は元のまま。"""
        _net, net2 = nets
        assert sorted(net2.trafo.name) == ["t34 1B", "t34 2B", "t34 3B"]
        assert (net2.trafo.parallel == 1).all()
        assert net2.trafo.sn_mva.sum() == pytest.approx(120.0)
        assert net2.trafo.vk_percent.tolist() == pytest.approx([10.0] * 3)
        assert net2.trafo.vkr_percent.tolist() == pytest.approx([0.5] * 3)
        assert net2.trafo.pfe_kw.sum() == pytest.approx(90.0)


class TestInServicePreserved:
    def test_open_line_stays_open(self, nets):
        """P0 #2: the in_service=False line must not re-energize."""
        _net, net2 = nets
        row = net2.line[net2.line.name == "l13_off"]
        assert len(row) == 1
        assert not bool(row.iloc[0].in_service)

    def test_poison_load_stays_off(self, nets):
        """P0 #2: the disabled 999 MW load must not contribute demand."""
        _net, net2 = nets
        active = net2.load[net2.load.in_service]
        assert abs(float(active.p_mw.sum()) - 30.0) < 1e-3


class TestLengthUnits:
    def test_length_km_roundtrip(self, nets):
        """P0 #8: 50 km must come back as 50 km, not 50,000."""
        _net, net2 = nets
        row = net2.line[net2.line.name == "l12 1L"].iloc[0]
        assert abs(float(row.length_km) - 50.0) < 0.01


class TestRebalanceGeneration:
    def test_dispatch_follows_scaled_demand(self):
        """P0 #3: after load scaling, gen+sgen total = load * 1.05."""
        from scripts.export_cim_level2 import _rebalance_generation

        net = pp.create_empty_network(sn_mva=100.0)
        b1 = pp.create_bus(net, vn_kv=110.0)
        b2 = pp.create_bus(net, vn_kv=110.0)
        pp.create_ext_grid(net, b1)
        pp.create_line_from_parameters(
            net, b1, b2, length_km=10.0, r_ohm_per_km=0.06,
            x_ohm_per_km=0.4, c_nf_per_km=11.0, max_i_ka=1.0)
        pp.create_load(net, b2, p_mw=100.0, q_mvar=30.0)
        pp.create_gen(net, b2, p_mw=300.0, vm_pu=1.0)
        pp.create_sgen(net, b2, p_mw=60.0)
        # scale demand to 30% then rebalance
        net.load["p_mw"] *= 0.3
        net.load["q_mvar"] *= 0.3
        _rebalance_generation(net)
        total_gen = float(net.gen.p_mw.sum() + net.sgen.p_mw.sum())
        assert abs(total_gen - 30.0 * 1.05) < 1e-6


# ---------------------------------------------------------------------------
# 2. 正典の形をまねた網
# ---------------------------------------------------------------------------
_BUSES = {  # 名前, kV, 種類, uid, canon_id, kind, 経度, 緯度
    "A1": ("甲変電所 132kV", 132, "b", "w1", "okinawa_sub_3@132", "", 127.0, 26.0),
    "A6": ("甲変電所 66kV", 66, "b", "w1", "okinawa_sub_3@66", "", 127.0, 26.0),
    "J": ("okinawa junction 26.1000:127.1000:66", 66, "n", "", "okinawa_jct_26.1000:127.1000:66", "", 127.1, 26.1),
    "B": ("乙変電所", 66, "b", "n2", "okinawa_sub_9", "", 127.2, 26.2),
    "C": ("丙変換所", 66, "b", "w5", "okinawa_sub_4", "converter", 127.3, 26.3),
    "D": ("丁変換所", 66, "b", "w6", "okinawa_sub_5", "converter", 127.6, 26.6),
    "K": ("okinawa junction 26.4000:127.4000:66", 66, "n", "", "okinawa_jct_26.4000:127.4000:66", "", 127.4, 26.4),
    "M": ("okinawa junction 26.5000:127.5000:66", 66, "n", "", "okinawa_jct_26.5000:127.5000:66", "", 127.5, 26.5),
}
_LINES = [  # 端, 端, 名前, 回線, canon_id, km, 役割
    ("A6", "J", "東線;西線", 2, "w1~26.1000,127.1000@66", 10.0, ""),
    ("J", "B", "東線", 1, "26.1000,127.1000~n2@66", 5.0, ""),
    ("J", "C", "送電線_12", 1, "26.1000,127.1000~w5@66", 7.0, ""),
    ("A6", "B", "環線", 1, "w1~n2@66", 9.0, ""),       # 同じ canon_id が 2 行
    ("A6", "B", "環線", 1, "w1~n2@66", 8.0, ""),
    ("B", "D", "丁線", 1, "n2~w6@66", 4.0, ""),
    ("K", "M", "孤立線", 1, "26.4000,127.4000~26.5000,127.5000@66", 3.0, ""),
    ("C", "D", "直流幹線", 2, "w5~w6@66", 30.0, "dc"),
    ("B", "D", "境線", 1, "境~境@66", 1.0, "tie"),
]


def _build_canonical_like_net(without=()):
    """正典の網の列をまねた網。``without`` の名前の線を外す。"""
    net = pp.create_empty_network(f_hz=60.0)
    at = {}
    for key, (name, kv, typ, uid, canon, kind, lon, lat) in _BUSES.items():
        at[key] = pp.create_bus(net, vn_kv=kv, name=name, type=typ, zone="okinawa", geodata=(lon, lat))
        net.bus.loc[at[key], ["uid", "canon_id", "kind"]] = [uid, canon, kind]
    for f, t, name, par, canon, km, role in _LINES:
        if name in without:
            continue
        i = pp.create_line_from_parameters(net, at[f], at[t], length_km=km, r_ohm_per_km=0.12, x_ohm_per_km=0.4,
                                           c_nf_per_km=9.0, max_i_ka=0.6, parallel=par, name=name, in_service=not role)
        ends = [list(_BUSES[f][6:]), [round(_BUSES[f][6] + 0.01, 3), _BUSES[f][7]], list(_BUSES[t][6:])]
        net.line.loc[i, ["canon_id", "cim_role", "geo"]] = [
            canon, role, json.dumps({"type": "LineString", "coordinates": ends})]
    pp.create_transformer_from_parameters(net, at["A1"], at["A6"], sn_mva=100.0, vn_hv_kv=132.0, vn_lv_kv=66.0,
                                          vk_percent=12.0, vkr_percent=0.5, pfe_kw=20.0, i0_percent=0.1, parallel=2,
                                          name="trafo_132/66kV@pairmed")
    net.trafo["canon_id"] = "okinawa_sub_3@132/okinawa_sub_3@66"
    pp.create_ext_grid(net, at["A1"], name="slack_0")
    pp.create_ext_grid(net, at["K"], name="slack_6")
    pp.create_load(net, at["B"], p_mw=30.0, q_mvar=10.0, name="load_0")
    pp.create_load(net, at["C"], p_mw=5.0, q_mvar=0.0, name="boundary_ic7")
    pp.create_shunt(net, at["B"], q_mvar=-6.0, name="shunt_0")
    pp.create_sgen(net, at["C"], p_mw=12.5, q_mvar=1.5, name="dclink_ic9_to")
    pp.create_sgen(net, at["B"], p_mw=3.0, name="乙太陽光発電所", type="solar")
    for name, fuel, most, plant in (("乙原子力発電所", "nuclear", 10.0, "w11"), ("乙揚水発電所", "unknown", 5.0, "w12"),
                                    ("乙洋上風力発電所", "wind", 4.0, "w13"), ("乙発電所", "lng", 8.0, "w14")):
        i = pp.create_gen(net, at["B"], p_mw=most / 2, vm_pu=1.0, name=name, max_p_mw=most, min_p_mw=0.0, type=fuel)
        net.gen.loc[i, "plant_id"] = plant
    pp.runpp(net, tolerance_mva=1e-8)
    return net


def _shuffled(net, seed):
    """行を並べ替え、索引を付け直した同じ網。"""
    rng = np.random.default_rng(seed)
    out = copy.deepcopy(net)
    bus = dict(zip(out.bus.index, (rng.permutation(len(out.bus)) + 1000).tolist()))
    ends = {"line": ("from_bus", "to_bus"), "trafo": ("hv_bus", "lv_bus")}
    for name in ("bus", "line", "trafo", "load", "shunt", "gen", "sgen", "ext_grid"):
        df = out[name]
        new = bus if name == "bus" else dict(zip(df.index, (rng.permutation(len(df)) + 500).tolist()))
        for col in () if name == "bus" else ends.get(name, ("bus",)):
            df[col] = df[col].map(bus)
        df = df.rename(index=new)
        out[name] = df.loc[rng.permutation(df.index.to_numpy())]
        out[f"res_{name}"] = out[f"res_{name}"].rename(index=new)
    return out


def _objects(data):
    """ファイルの物を ``[(クラス, 番号, このファイルで定義したか, {属性: [値か参照先]}), …]`` で返す。"""
    def short(tag):
        ns, _, name = tag[1:].partition("}")
        return PREFIX[ns] + name

    out = []
    for el in ET.fromstring(data):
        ident = el.get(RDF + "ID") or el.get(RDF + "about").lstrip("#")
        attrs = defaultdict(list)
        for a in el:
            ref = a.get(RDF + "resource")
            attrs[short(a.tag)].append(a.text if ref is None else ref.lstrip("#"))
        out.append((short(el.tag), ident, el.get(RDF + "ID") is not None, dict(attrs)))
    return out


class _Written:
    """書き出した一式を、番号とクラスで引けるようにしたもの。"""

    def __init__(self, net, out_dir):
        self.net, self.dir = net, str(out_dir)
        self.exporter = Level2Exporter(net, "okinawa", f_hz=60.0).build()
        self.summary = self.exporter.write(self.dir, xml=True, zipped=True)
        generate_boundary(self.dir, zipped=True)
        self.data = {p: w.to_bytes() for p, w in self.exporter.writers.items()}
        self.objects = {p: _objects(d) for p, d in self.data.items()}

    def of(self, profile, cls):
        """``{番号: 属性}``。"""
        return {i: a for c, i, _own, a in self.objects[profile] if c == cls}

    def named(self, profile, cls):
        """``{名前: (番号, 属性)}``。"""
        return {a["IdentifiedObject.name"][0]: (i, a) for i, a in self.of(profile, cls).items()}


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    return _Written(_build_canonical_like_net(), tmp_path_factory.mktemp("canonical_like"))


def _ids(exporter):
    """EQ と TP で定義した物の番号 -> クラス。"""
    return {i: c for p in ("EQ", "TP") for c, i, own, _a in _objects(exporter.writers[p].to_bytes()) if own}


class TestIdentifiers:
    """番号(mRID)は正典の番号から決まり、行の順番・索引・通し番号に左右されない(R.4.1.2: 番号は持続する)。"""

    @pytest.mark.parametrize("seed", [0, 1, 2])
    def test_row_order_does_not_matter(self, written, seed):
        other = Level2Exporter(_shuffled(written.net, seed), "okinawa", f_hz=60.0).build()
        for p, w in other.writers.items():
            assert w.to_bytes() == written.data[p], p

    def test_serial_numbers_of_the_canon_do_not_matter(self, written):
        """正典の点の通し番号(okinawa_sub_3)は作り直すと変わる。番号は uid から作るので変わらない。"""
        net = copy.deepcopy(written.net)
        for df in (net.bus, net.trafo):
            df["canon_id"] = [re.sub(r"_sub_(\d+)", lambda m: f"_sub_{int(m[1]) + 70}", c) for c in df["canon_id"]]
        assert _ids(Level2Exporter(net, "okinawa", f_hz=60.0).build()) == _ids(written.exporter)

    def test_removing_a_line_keeps_the_other_numbers(self, written):
        net = _build_canonical_like_net(without=("送電線_12",))
        less, more = _ids(Level2Exporter(net, "okinawa", f_hz=60.0).build()), _ids(written.exporter)
        assert set(less) < set(more)
        assert Counter(more[i] for i in set(more) - set(less)) == {
            "Line": 1, "ACLineSegment": 1, "Terminal": 2, "OperationalLimitSet": 1, "CurrentLimit": 1}

    def test_same_canon_id_twice(self, written):
        """同じ番号の行が 2 つあれば、行の中身(長さなど)の順に回線の通し番号を続ける。"""
        rows = written.named("EQ", "ACLineSegment")
        assert rows["環線 1L"][1]["Conductor.length"] == ["8"]
        assert rows["環線 2L"][1]["Conductor.length"] == ["9"]
        assert rows["環線 2L"][1]["IdentifiedObject.description"] == ["canon=w1~n2@66; circuit=2/2"]

    def test_islands_do_not_share_numbers(self, written):
        """島ごとのファイルに同じ番号の物を置かない(R.4.8.2)。共通なのは境界の BaseVoltage だけ。"""
        net = copy.deepcopy(written.net)
        for col in ("uid", "canon_id"):
            net.bus[col] = [f"x{c}" if c else c for c in net.bus[col]]
        net.line["canon_id"] = "x" + net.line["canon_id"]
        net.gen["plant_id"] = "x" + net.gen["plant_id"]
        other = Level2Exporter(net, "west", f_hz=60.0).build()
        for p, w in other.writers.items():
            mine = {i for _c, i, own, _a in _objects(w.to_bytes()) if own}
            assert not mine & {i for _c, i, own, _a in written.objects[p] if own}, p


class TestStructure:
    """変電所・母線・線路の入れ物。"""

    def test_one_substation_per_site(self, written):
        """同じ敷地(uid)の母線と、変圧器で結ばれた母線は 1 つの変電所。"""
        subs = written.named("EQ", "Substation")
        assert set(subs) == {"甲変電所", "乙変電所", "丙変換所", "丁変換所", "分岐 26.4000:127.4000 66kV"}
        levels = [a for a in written.of("EQ", "VoltageLevel").values()
                  if a["VoltageLevel.Substation"] == [subs["甲変電所"][0]]]
        assert sorted(a["IdentifiedObject.name"][0] for a in levels) == ["132kV", "66kV"]
        for a in written.of("EQ", "PowerTransformer").values():
            assert a["Equipment.EquipmentContainer"] == [subs["甲変電所"][0]]
        assert subs["丙変換所"][1]["IdentifiedObject.description"] == ["uid=w5; kind=converter"]

    def test_one_busbar_per_voltage_level(self, written):
        bars = written.of("EQ", "BusbarSection")
        assert Counter(a["Equipment.EquipmentContainer"][0] for a in bars.values()) == {
            i: 1 for i in written.of("EQ", "VoltageLevel")}
        ends = {a["Terminal.ConductingEquipment"][0] for a in written.of("EQ", "Terminal").values()}
        assert set(bars) <= ends

    def test_junction_is_a_node_of_the_line(self, written):
        """鉄塔の分岐点は変電所にせず、線路(Line)の中の TopologicalNode にする。"""
        lines = written.named("EQ", "Line")
        node = written.named("TP", "TopologicalNode")["分岐 26.1000:127.1000 66kV"][1]
        assert node["TopologicalNode.ConnectivityNodeContainer"] == [lines["東線"][0]]
        assert node["IdentifiedObject.description"] == ["canon=okinawa_jct_26.1000:127.1000:66"]

    def test_every_piece_has_a_substation(self, written):
        """分岐点だけの孤立した断片でも、基準を置いた点は変電所にする。線路の中の点を近くの変電所に割り当てて読む
        ソフト(PowSyBl)は、変電所の無い断片を読めなかった(2026-12-24)。"""
        sub, attrs = written.named("EQ", "Substation")["分岐 26.4000:127.4000 66kV"]
        assert attrs["IdentifiedObject.description"] == ["kind=junction"]
        levels = {i for i, a in written.of("EQ", "VoltageLevel").items() if a["VoltageLevel.Substation"] == [sub]}
        source = written.named("EQ", "ExternalNetworkInjection")["分岐 26.4000:127.4000 66kV 基準"][1]
        assert set(source["Equipment.EquipmentContainer"]) == levels

        net = _build_canonical_like_net()
        net.ext_grid = net.ext_grid.iloc[:1]            # 基準の無い断片でも同じ
        assert Level2Exporter(net, "okinawa", f_hz=60.0).build().write(written.dir + "/dead")["substations"] == 5

    def test_lines_by_name(self, written):
        """線路は線名ごと。線名が 2 つある 2 回線の区間は、1 回線ずつ分ける。名前の無い線は区間ごと。"""
        lines = written.named("EQ", "Line")
        assert set(lines) == {"東線", "西線", "送電線_12", "環線", "丁線", "孤立線"}
        circuits = defaultdict(list)
        for a in written.of("EQ", "ACLineSegment").values():
            circuits[a["Equipment.EquipmentContainer"][0]].append(a["IdentifiedObject.name"][0])
        assert {n: sorted(circuits[i]) for n, (i, _a) in lines.items()} == {
            "東線": ["東線", "東線"], "西線": ["西線"], "送電線_12": ["送電線_12"], "環線": ["環線 1L", "環線 2L"],
            "丁線": ["丁線"], "孤立線": ["孤立線"]}

    def test_circuit_names(self):
        assert circuit_names("A線;B線", 2) == ["A線", "B線"]
        assert circuit_names("A線 / B線", 4) == ["A線", "B線"]
        assert circuit_names("A線;B線", 3) == ["A線;B線"]     # どの回線がどちらか決められない
        assert circuit_names("A線;A線", 1) == ["A線"]
        assert circuit_names("", 2) == [""]

    def test_name_lengths(self, written):
        """name は 32 文字、description は 256 文字まで(R.4.10)。切ったときは元の名前を description に残す。"""
        long_name = "とても長い名前の" * 6 + "変電所"
        net = copy.deepcopy(written.net)
        net.bus.loc[net.bus["uid"] == "n2", "name"] = long_name
        texts = [_objects(w.to_bytes()) for w in Level2Exporter(net, "okinawa", f_hz=60.0).build().writers.values()]
        for objects in [*written.objects.values(), *texts]:
            for _c, _i, _own, a in objects:
                assert len(a.get("IdentifiedObject.name", [""])[0]) <= 32
                assert len(a.get("IdentifiedObject.description", [""])[0]) <= 256
        sub = next(a for c, _i, _own, a in texts[0] if c == "Substation" and "uid=n2" in str(a))
        assert sub["IdentifiedObject.name"] == [long_name[:32]]
        assert sub["IdentifiedObject.description"] == [f"uid=n2; name={long_name}"]


class TestEquipment:
    """機器のクラスと値。"""

    def test_generating_units_by_fuel(self, written):
        units = {c: sorted(written.named("EQ", c)) for c in (
            "NuclearGeneratingUnit", "ThermalGeneratingUnit", "HydroGeneratingUnit", "WindGeneratingUnit",
            "SolarGeneratingUnit", "GeneratingUnit")}
        assert units == {"NuclearGeneratingUnit": ["乙原子力発電所"], "ThermalGeneratingUnit": ["乙発電所"],
                         "HydroGeneratingUnit": ["乙揚水発電所"], "WindGeneratingUnit": ["乙洋上風力発電所"],
                         "SolarGeneratingUnit": ["乙太陽光発電所"], "GeneratingUnit": []}
        gas, = written.of("EQ", "FossilFuel").values()
        assert gas["FossilFuel.fossilFuelType"][0].endswith("#FuelType.gas")
        assert gas["FossilFuel.ThermalGeneratingUnit"] == [written.named("EQ", "ThermalGeneratingUnit")["乙発電所"][0]]
        wind = written.named("EQ", "WindGeneratingUnit")["乙洋上風力発電所"][1]
        assert wind["WindGeneratingUnit.windGenUnitType"][0].endswith("#WindGenUnitKind.offshore")
        pumped = written.named("EQ", "SynchronousMachine")["乙揚水発電所"][1]
        assert pumped["SynchronousMachine.type"][0].endswith("#SynchronousMachineKind.generatorOrMotor")

    def test_number_follows_the_class(self, written):
        """発電設備は、クラスが変わったら番号も新しくなる(R.4.2.1.6)。同期機とほかの物の番号は変わらない。"""
        net = copy.deepcopy(written.net)
        net.gen["type"] = "coal"        # 原子力・揚水・風力は火力になり、LNG は火力のまま
        before, after = _ids(written.exporter), _ids(Level2Exporter(net, "okinawa", f_hz=60.0).build())
        assert sorted(before[i] for i in set(before) - set(after)) == [
            "HydroGeneratingUnit", "NuclearGeneratingUnit", "WindGeneratingUnit"]
        assert Counter(after[i] for i in set(after) - set(before)) == {"ThermalGeneratingUnit": 3, "FossilFuel": 3}

    def test_links_are_equivalent_injections(self, written):
        """島の外との出入り(直流連系・地域間の境界)は同期機にせず、EquivalentInjection にする。符号は機器に入る向き。"""
        links = written.named("EQ", "EquivalentInjection")
        assert set(links) == {"dclink_ic9_to", "boundary_ic7", "直流幹線(丙変換所)", "直流幹線(丁変換所)"}
        assert links["dclink_ic9_to"][1]["IdentifiedObject.description"] == ["kind=dc"]
        assert links["boundary_ic7"][1]["IdentifiedObject.description"] == ["kind=interconnector"]
        ssh = written.of("SSH", "EquivalentInjection")
        assert {n: (ssh[i]["EquivalentInjection.p"], ssh[i]["EquivalentInjection.q"]) for n, (i, _a) in links.items()} \
            == {"dclink_ic9_to": (["-12.5"], ["-1.5"]), "boundary_ic7": (["5"], ["0"]),
                "直流幹線(丙変換所)": (["0"], ["0"]), "直流幹線(丁変換所)": (["0"], ["0"])}
        assert "dclink_ic9_to" not in written.named("EQ", "SynchronousMachine")

    def test_dc_and_tie_rows_are_not_ac_lines(self, written):
        """直流連系線は両端の注入(切)で表し、地域間連系線の境の印は書かない。数は summary に残す。"""
        assert not {"直流幹線", "境線"} & set(written.named("EQ", "Line"))
        assert written.summary["skipped_line_rows"] == {"dc": 1, "tie": 1}
        assert written.summary["circuits"] == 8 and written.summary["lines"] == 9
        ends = {a["Terminal.ConductingEquipment"][0]: i for i, a in written.of("EQ", "Terminal").items()}
        for name in ("直流幹線(丙変換所)", "直流幹線(丁変換所)"):
            t = ends[written.named("EQ", "EquivalentInjection")[name][0]]
            assert written.of("SSH", "Terminal")[t]["ACDCTerminal.connected"] == ["false"]

    def test_current_limits(self, written):
        """回線ごとに、連続して流せる電流(PATL)を 1 組。"""
        assert {a["CurrentLimit.value"][0] for a in written.of("EQ", "CurrentLimit").values()} == {"600"}
        kind, = written.of("EQ", "OperationalLimitType").values()
        assert kind["entsoe:OperationalLimitType.limitType"] == [
            "http://entsoe.eu/CIM/SchemaExtension/3/1#LimitTypeKind.patl"]
        ends = written.of("EQ", "Terminal")
        limited = Counter(ends[a["OperationalLimitSet.Terminal"][0]]["Terminal.ConductingEquipment"][0]
                          for a in written.of("EQ", "OperationalLimitSet").values())
        assert limited == {i: 1 for i in written.of("EQ", "ACLineSegment")}

    def test_one_voltage_control_per_bus(self, written):
        """同じ端子に RegulatingControl は 1 つだけ。同じ母線の発電機 4 台は 1 つを共有する。"""
        controls = written.of("EQ", "RegulatingControl")
        assert len(controls) == 3       # 甲(基準)・乙(発電機)・孤立した断片(基準)
        assert len({a["RegulatingControl.Terminal"][0] for a in controls.values()}) == 3
        shared = Counter(a["RegulatingCondEq.RegulatingControl"][0] for a in written.of(
            "EQ", "SynchronousMachine").values() if "RegulatingCondEq.RegulatingControl" in a)
        assert list(shared.values()) == [4]

    def test_state_is_the_solved_result(self, written):
        """SV の電圧と電力は、元の網を解いた結果。"""
        res, exporter = written.net.res_bus, written.exporter
        volts = {a["SvVoltage.TopologicalNode"][0]: a for a in written.of("SV", "SvVoltage").values()}
        for b, kv in written.net.bus["vn_kv"].items():
            a = volts[f"_{exporter.node_id[b]}"]
            assert float(a["SvVoltage.v"][0]) == pytest.approx(res.at[b, "vm_pu"] * kv, abs=1e-8)
            assert float(a["SvVoltage.angle"][0]) == pytest.approx(res.at[b, "va_degree"], abs=1e-8)
        assert len(written.of("SV", "TopologicalIsland")) == 2
        # 1 か所に付く機器を流れる電力の合計は、線と変圧器の損失を打ち消す
        total = sum(float(a["SvPowerFlow.p"][0]) for a in written.of("SV", "SvPowerFlow").values())
        lost = written.net.res_line["pl_mw"].sum() + written.net.res_trafo["pl_mw"].sum()
        assert total == pytest.approx(-lost, abs=1e-6)

    def test_positions(self, written):
        """GL は x = 経度、y = 緯度。線の道筋は、同じ鉄塔に載る回線のうち 1 回線目だけに書く。"""
        places = {i: a["Location.PowerSystemResources"][0] for i, a in written.of("GL", "Location").items()}
        points = defaultdict(list)
        for a in written.of("GL", "PositionPoint").values():
            points[places[a["PositionPoint.Location"][0]]].append(
                (int(a["PositionPoint.sequenceNumber"][0]), float(a["PositionPoint.xPosition"][0]),
                 float(a["PositionPoint.yPosition"][0])))
        assert points[written.named("EQ", "Substation")["乙変電所"][0]] == [(1, 127.2, 26.2)]
        first, second = (written.named("EQ", "ACLineSegment")[n][0] for n in ("環線 1L", "環線 2L"))
        assert sorted(points[first]) == [(1, 127.0, 26.0), (2, 127.01, 26.0), (3, 127.2, 26.2)]
        assert second in points     # 別の行(別の道筋)なので書く
        west = written.named("EQ", "ACLineSegment")["西線"][0]
        assert west not in points   # 東線と同じ行の 2 回線目

    def test_unwritten_tables_are_reported(self, written):
        """書けないものを黙って落とさない。"""
        net = _build_canonical_like_net()
        pp.create_switch(net, 1, 3, et="b")
        warnings = Level2Exporter(net, "okinawa", f_hz=60.0).build().write(written.dir + "/warned")["warnings"]
        assert warnings == ["switch の 1 行は書いていない"]
        assert written.summary["warnings"] == []


# 公式の RDFS(CGMES 2.4.15、4Sep2020 の版)で多重度の下限が 1 の属性。ここで使うクラスの分だけを機械で抜き出した
_UNIT = ["GeneratingUnit.initialP", "GeneratingUnit.maxOperatingP", "GeneratingUnit.minOperatingP",
         "IdentifiedObject.name"]
REQUIRED = {
    "EQ": {
        "ACLineSegment": ["ACLineSegment.bch", "ACLineSegment.r", "ACLineSegment.x", "IdentifiedObject.name"],
        "BusbarSection": ["IdentifiedObject.name"],
        "CurrentLimit": ["CurrentLimit.value", "IdentifiedObject.name", "OperationalLimit.OperationalLimitSet",
                         "OperationalLimit.OperationalLimitType"],
        "EnergyConsumer": ["IdentifiedObject.name"],
        "EquivalentInjection": ["EquivalentInjection.regulationCapability", "IdentifiedObject.name"],
        "ExternalNetworkInjection": ["ExternalNetworkInjection.governorSCD", "ExternalNetworkInjection.maxP",
                                     "ExternalNetworkInjection.maxQ", "ExternalNetworkInjection.minP",
                                     "ExternalNetworkInjection.minQ", "IdentifiedObject.name"],
        "FossilFuel": ["FossilFuel.ThermalGeneratingUnit", "FossilFuel.fossilFuelType", "IdentifiedObject.name"],
        "GeographicalRegion": ["IdentifiedObject.name"],
        "HydroGeneratingUnit": _UNIT,
        "Line": ["IdentifiedObject.name"],
        "LinearShuntCompensator": ["IdentifiedObject.name", "LinearShuntCompensator.bPerSection",
                                   "LinearShuntCompensator.gPerSection", "ShuntCompensator.maximumSections",
                                   "ShuntCompensator.nomU", "ShuntCompensator.normalSections"],
        "NuclearGeneratingUnit": _UNIT,
        "OperationalLimitSet": ["IdentifiedObject.name"],
        "OperationalLimitType": ["IdentifiedObject.name", "entsoe:OperationalLimitType.limitType"],
        "PowerTransformer": ["IdentifiedObject.name"],
        "PowerTransformerEnd": ["IdentifiedObject.name", "PowerTransformerEnd.PowerTransformer",
                                "PowerTransformerEnd.b", "PowerTransformerEnd.r", "PowerTransformerEnd.ratedU",
                                "PowerTransformerEnd.x", "TransformerEnd.BaseVoltage", "TransformerEnd.Terminal",
                                "TransformerEnd.endNumber"],
        "RegulatingControl": ["IdentifiedObject.name", "RegulatingControl.Terminal", "RegulatingControl.mode"],
        "SolarGeneratingUnit": _UNIT,
        "SubGeographicalRegion": ["IdentifiedObject.name", "SubGeographicalRegion.Region"],
        "Substation": ["IdentifiedObject.name", "Substation.Region"],
        "SynchronousMachine": ["IdentifiedObject.name", "SynchronousMachine.type"],
        "Terminal": ["IdentifiedObject.name", "Terminal.ConductingEquipment"],
        "ThermalGeneratingUnit": _UNIT,
        "VoltageLevel": ["IdentifiedObject.name", "VoltageLevel.BaseVoltage", "VoltageLevel.Substation"],
        "WindGeneratingUnit": [*_UNIT, "WindGeneratingUnit.windGenUnitType"],
    },
    "TP": {
        "Terminal": ["Terminal.TopologicalNode"],
        "TopologicalNode": ["TopologicalNode.BaseVoltage", "TopologicalNode.ConnectivityNodeContainer"],
    },
    "SSH": {
        "EnergyConsumer": ["EnergyConsumer.p", "EnergyConsumer.q"],
        "EquivalentInjection": ["EquivalentInjection.p", "EquivalentInjection.q"],
        "ExternalNetworkInjection": ["ExternalNetworkInjection.p", "ExternalNetworkInjection.q",
                                     "ExternalNetworkInjection.referencePriority", "RegulatingCondEq.controlEnabled"],
        "HydroGeneratingUnit": ["GeneratingUnit.normalPF"],
        "LinearShuntCompensator": ["RegulatingCondEq.controlEnabled", "ShuntCompensator.sections"],
        "NuclearGeneratingUnit": ["GeneratingUnit.normalPF"],
        "RegulatingControl": ["RegulatingControl.discrete", "RegulatingControl.enabled",
                              "RegulatingControl.targetValue", "RegulatingControl.targetValueUnitMultiplier"],
        "SolarGeneratingUnit": ["GeneratingUnit.normalPF"],
        "SynchronousMachine": ["RegulatingCondEq.controlEnabled", "RotatingMachine.p", "RotatingMachine.q",
                               "SynchronousMachine.operatingMode", "SynchronousMachine.referencePriority"],
        "Terminal": ["ACDCTerminal.connected"],
        "ThermalGeneratingUnit": ["GeneratingUnit.normalPF"],
        "WindGeneratingUnit": ["GeneratingUnit.normalPF"],
    },
    "SV": {
        "SvPowerFlow": ["SvPowerFlow.Terminal", "SvPowerFlow.p", "SvPowerFlow.q"],
        "SvShuntCompensatorSections": ["SvShuntCompensatorSections.ShuntCompensator",
                                       "SvShuntCompensatorSections.sections"],
        "SvVoltage": ["SvVoltage.TopologicalNode", "SvVoltage.angle", "SvVoltage.v"],
        "TopologicalIsland": ["IdentifiedObject.name", "TopologicalIsland.AngleRefTopologicalNode",
                              "TopologicalIsland.TopologicalNodes"],
    },
    "GL": {
        "CoordinateSystem": ["CoordinateSystem.crsUrn"],
        "Location": ["Location.CoordinateSystem", "Location.PowerSystemResources"],
        "PositionPoint": ["PositionPoint.Location", "PositionPoint.xPosition", "PositionPoint.yPosition"],
    },
}
# 値が 2 つ以上あってよい属性(ほかはどれも 1 つまで)
_MANY = {"TopologicalIsland.TopologicalNodes"}


class TestStandard:
    """CGMES 2.4.15 のプロファイルの決まり。"""

    @pytest.mark.parametrize("profile", PROFILES)
    def test_required_attributes(self, written, profile):
        for cls, ident, _own, attrs in written.objects[profile]:
            if cls == "md:FullModel":
                continue
            missing = [a for a in REQUIRED[profile][cls] if a not in attrs]     # 知らないクラスなら KeyError
            assert not missing, (cls, ident, missing)
            assert not [a for a, v in attrs.items() if len(v) > 1 and a not in _MANY], (cls, ident)

    @pytest.mark.parametrize("profile", PROFILES)
    def test_only_names_in_the_profile(self, written, profile):
        """クラスと属性の名前が、そのプロファイルにある(pandapower が持つ 2.4.15 のスキーマの表と照合する)。"""
        from pandapower.converter.cim.cim_tools import get_cim_schema

        schema = get_cim_schema("2.4.15")[profile.lower()]
        for cls, _i, _own, attrs in written.objects[profile]:
            if cls != "md:FullModel":
                names = {a.split(":")[-1].split(".")[-1] for a in attrs}
                assert names <= set(schema[cls]["fields"]), (cls, names - set(schema[cls]["fields"]))

    def test_no_connectivity_node(self, written):
        """母線・枝型なので、EquipmentOperation のクラスを書かない(見出しは EquipmentCore だけ)。"""
        assert "ConnectivityNode" not in {c for c, *_ in written.objects["EQ"]}

    def test_definition_and_addition(self, written):
        """定義は rdf:ID、ほかのプロファイルで定義した物に値を足すときは rdf:about(R.4.1.3)。"""
        own = {p: {c for c, _i, o, _a in v if o} for p, v in written.objects.items()}
        added = {p: {c for c, _i, o, _a in v if not o} - {"md:FullModel"} for p, v in written.objects.items()}
        assert own["SSH"] == set() and added["TP"] == {"Terminal"} and own["TP"] == {"TopologicalNode"}
        assert added["EQ"] == added["SV"] == added["GL"] == set()
        defined = {i: c for v in written.objects.values() for c, i, o, _a in v if o}
        for v in written.objects.values():
            for c, i, o, _a in v:
                assert o or c == "md:FullModel" or defined[i] == c

    def test_references_resolve(self, written):
        """参照の行き先が、同じ組のファイルか境界のファイルに全部ある。"""
        for zipped in (False, True):
            found = check_references(_files(written.dir, zipped=zipped))
            assert found["dangling"] == [] and found["duplicated"] == [], zipped
            assert found["references"] > 200
        # 境界を外すと、行き先が無くなるのは公称電圧だけ
        alone = check_references(_files(written.dir)[:5])
        volts = {i for c, i, _own, _a in _objects(build_boundary()[0].to_bytes()) if c == "BaseVoltage"}
        assert alone["dangling"] and {f"_{i}" for i in alone["dangling"]} <= volts

    def test_checker_finds_errors(self, written, tmp_path):
        """検査そのものが、行き先の無い参照と二重の定義を見つける。"""
        eq = written.data["EQ"]
        level = written.named("EQ", "Substation")["乙変電所"][0].encode()
        broken = tmp_path / "broken.xml"
        broken.write_bytes(eq.replace(b'rdf:ID="' + level, b'rdf:ID="_00000000' + level[9:]))
        files = [str(broken), *_files(written.dir)[1:]]
        assert check_references(files)["dangling"] == [level[1:].decode()]
        broken.write_bytes(eq)
        assert len(check_references([*_files(written.dir), str(broken)])["duplicated"]) > 50


class TestHeaders:
    """見出し(md:FullModel)。"""

    @staticmethod
    def _head(data):
        cls, ident, _own, attrs = _objects(data)[0]
        assert cls == "md:FullModel"
        return ident, attrs

    def test_fields(self, written):
        info = load_model_info()
        for p, data in written.data.items():
            _ident, head = self._head(data)
            assert head["md:Model.created"] == [info.created] and info.created.endswith("Z")
            assert head["md:Model.scenarioTime"] == [info.scenario_time]
            assert int(head["md:Model.version"][0]) == info.version
            assert 0 < len(head["md:Model.description"][0]) <= 2000
            assert head["md:Model.modelingAuthoritySet"] == ["https://github.com/lutelute/All-Japan-Grid#okinawa"]
            assert len(head["md:Model.profile"]) == 1, p

    def test_scenario_time_is_the_date_of_the_base_osm(self, tmp_path):
        """scenarioTime は、基底の OSM のファイルにある断面の日時(地域で違えば最も新しいもの)。

        MODEL_VERSION.json の osm_snapshot を使っていたころは、基底を 2026-12-21 の断面に更新したあとも 2026-06-15 と
        書いていた。
        """
        for region, at in (("okinawa", "2026-12-21T21:22:51Z"), ("tohoku", "2026-11-05T21:23:02Z")):
            head = {"type": "FeatureCollection", "fetched_at": at, "features": [{"properties": {"fetched_at": "2099"}}]}
            (tmp_path / f"{region}_lines.geojson").write_text(json.dumps(head), encoding="utf-8")
        assert osm_snapshot_time(str(tmp_path)) == "2026-12-21T21:22:51Z"
        assert osm_snapshot_time(str(tmp_path / "none")) == ""
        with open(f"{DATA_DIR}/okinawa_lines.geojson", encoding="utf-8") as fh:
            assert load_model_info().scenario_time >= json.load(fh)["fetched_at"]

    def test_depends_on(self, written):
        """TP・SSH・GL は EQ に、SV は TP と SSH に、EQ は境界に依存する。"""
        ident = {p: self._head(d)[0] for p, d in written.data.items()}
        needs = {p: set(self._head(d)[1]["md:Model.DependentOn"]) for p, d in written.data.items()}
        boundary = f"urn:uuid:{build_boundary()[0].model_id}"
        assert needs == {"EQ": {boundary}, "TP": {boundary, ident["EQ"]}, "SSH": {ident["EQ"]},
                         "SV": {ident["TP"], ident["SSH"]}, "GL": {ident["EQ"]}}

    def test_model_id_follows_the_content(self, written):
        """中身が同じなら同じ番号、変われば変わる(R.4.3.4)。見出しの時刻だけが違うときは変わらない。"""
        later = load_model_info(created="2027-01-01T00:00:00Z", description="別の説明")
        same = Level2Exporter(written.net, "okinawa", f_hz=60.0, info=later).build()
        assert {p: w.model_id for p, w in same.writers.items()} == written.summary["model_ids"]
        net = copy.deepcopy(written.net)
        net.load.loc[net.load["name"] == "load_0", "p_mw"] = 31.0
        moved = Level2Exporter(net, "okinawa", f_hz=60.0).build()
        changed = {p for p, w in moved.writers.items() if w.model_id != written.summary["model_ids"][p]}
        assert changed == {"SSH", "SV"}


class TestFiles:
    """ファイルの形。"""

    def test_same_bytes_twice(self, written, tmp_path):
        """2 回書いて同じバイト列になる(XML・zip・境界)。"""
        net_to_cgmes(_build_canonical_like_net(), "okinawa", str(tmp_path), f_hz=60.0, zipped=True)
        generate_boundary(str(tmp_path), zipped=True)
        for path in _files(written.dir) + _files(written.dir, zipped=True):
            name = path.rsplit("/", 1)[1]
            with open(path, "rb") as fh:
                assert fh.read() == (tmp_path / name).read_bytes(), name

    def test_zip_holds_only_the_five_files(self, written):
        """zip の中身は 5 つの .xml だけで、フォルダも作った日時も入れない(R.4.6.3・R.4.6.4)。"""
        with zipfile.ZipFile(f"{written.dir}/okinawa_L2.zip") as zf:
            assert zf.namelist() == [f"okinawa_L2_{p}.xml" for p in PROFILES]
            assert {i.date_time for i in zf.infolist()} == {(1980, 1, 1, 0, 0, 0)}
            assert [zf.read(n) for n in zf.namelist()] == list(written.data.values())

    def test_reads_back_from_zip(self, written):
        """cim2pp は zip のまま読める。読み戻した網は、元と同じ電圧に解ける。"""
        from pandapower.converter.cim.cim2pp.from_cim import from_cim

        net, back = written.net, from_cim(file_list=_files(written.dir, zipped=True))
        pp.runpp(back, tolerance_mva=1e-8)
        assert {t: len(back[t]) for t in ("bus", "line", "trafo", "load", "shunt", "gen", "sgen", "ext_grid", "ward")} \
            == {"bus": 8, "line": 8, "trafo": 2, "load": 1, "shunt": 1, "gen": 4, "sgen": 1, "ext_grid": 2, "ward": 4}
        order = [back.bus.index[back.bus["origin_id"] == f"_{written.exporter.node_id[b]}"][0] for b in net.bus.index]
        for col, limit in (("vm_pu", 1e-9), ("va_degree", 1e-7)):
            assert np.abs(net.res_bus[col].to_numpy() - back.res_bus.loc[order, col].to_numpy()).max() < limit
        assert back.line["max_i_ka"].tolist() == pytest.approx([0.6] * 8)
        assert dict(zip(back.gen["name"], back.gen["type"])) == {
            "乙原子力発電所": "Nuclear", "乙揚水発電所": "Hydro", "乙洋上風力発電所": "WP", "乙発電所": "Thermal"}
        ward = back.ward[back.ward["in_service"]].set_index("name")
        assert ward["ps_mw"].to_dict() == {"dclink_ic9_to": -12.5, "boundary_ic7": 5.0}


class TestBoundary:
    def test_voltages_do_not_depend_on_the_run(self):
        """境界の電圧は決まった集合。使う電圧を渡しても減らない(番号も変わらない)。"""
        assert build_boundary([66.0])[0].model_id == build_boundary()[0].model_id
        assert build_boundary([30.0])[0].model_id != build_boundary()[0].model_id

    def test_other_voltages_are_defined_in_eq(self, nets, tmp_path):
        """境界に無い電圧(ここでは 20 kV)は、その網の EQ で定義する(R.4.5.7.2)。"""
        assert 20.0 not in BOUNDARY_VOLTAGES
        summary = net_to_cgmes(nets[0], "okinawa", str(tmp_path), f_hz=60.0)
        assert summary["own_base_voltages"] == [20.0] and summary["base_voltages"] == [110.0]
        generate_boundary(str(tmp_path))
        found = check_references(_files(str(tmp_path)))
        assert found["dangling"] == [] and found["duplicated"] == []


class TestAssets:
    """導体数・地中の区間。CGMES 2.4.15 の EQ に置き場が無いので、別のファイルに書く。"""

    def test_no_columns_no_file(self, written, tmp_path):
        assert written.exporter.asset is None and "asset" not in written.summary

    def test_zeros_only_no_file(self, tmp_path):
        """網を組む側は、正典に欄が無くても列を 0 で作る。0 だけの列から「全部の線が架空」と書いてはいけない。"""
        net = _build_canonical_like_net()
        net.line["n_conductors"], net.line["conductors_src"], net.line["cable_km"] = 0, "", 0.0
        exporter = Level2Exporter(net, "okinawa", f_hz=60.0).build()
        assert exporter.asset is None and "asset" not in exporter.write(str(tmp_path), zipped=True)
        assert not list(tmp_path.glob("*ASSET*"))
        # 1 本でも値があれば書く
        net.line.loc[net.line.index[0], "n_conductors"] = 2
        assert Level2Exporter(net, "okinawa", f_hz=60.0).build().asset is not None

    def test_wire_and_cable(self, tmp_path):
        net = _build_canonical_like_net()
        facts = {"東線;西線": (2, "impedance", 0.0, 0.0), "東線": (0, "", 5.0, 1.5), "送電線_12": (4, "tag", 6.0, 0.0),
                 "丁線": (1, "osm", 0.0, 0.0)}
        for n, col in enumerate(("n_conductors", "conductors_src", "cable_km", "est_km")):
            net.line[col] = [facts.get(name, (0, "", 0.0, 0.0))[n] for name in net.line["name"]]
        exporter = Level2Exporter(net, "okinawa", f_hz=60.0).build()
        summary = exporter.write(str(tmp_path), zipped=True)
        assert summary["asset"][0] == "okinawa_L2_ASSET.xml" and summary["asset_zip"]["name"] == "okinawa_L2_ASSET.zip"
        # 交換の一式には影響しない
        with zipfile.ZipFile(tmp_path / "okinawa_L2.zip") as zf:
            assert "okinawa_L2_ASSET.xml" not in zf.namelist()

        objects = _objects((tmp_path / "okinawa_L2_ASSET.xml").read_bytes())
        head = objects[0][3]
        assert head["md:Model.DependentOn"] == [f"urn:uuid:{exporter.eq.model_id}"]
        assert "entsoe.eu" not in head["md:Model.profile"][0]       # 標準のプロファイルを名乗らない
        sheets = {i: a for c, i, _o, a in objects if c == "WireSpacingInfo"}
        names = {i: a["IdentifiedObject.name"][0] for c, i, _o, a in _objects(exporter.eq.to_bytes())
                 if c == "ACLineSegment"}
        got = {}
        for c, i, own, a in objects:
            if c == "ACLineSegment":
                assert not own
                sheet = sheets[a["PowerSystemResource.AssetDatasheet"][0]]
                got.setdefault(names[i], []).append((
                    sheet["WireSpacingInfo.isCable"][0], sheet.get("WireSpacingInfo.phaseWireCount", [None])[0],
                    a.get("ajg:ACLineSegment.cableLength", [None])[0],
                    a.get("ajg:ACLineSegment.overheadWireCount", [None])[0],
                    a.get("ajg:ACLineSegment.conductorsSource", [None])[0],
                    a.get("ajg:ACLineSegment.estimatedRouteLength", [None])[0]))
        assert sorted(got.pop("東線"), key=str) == [("false", "2", None, None, "impedance", None),
                                                   ("true", None, "5", None, None, "1.5")]
        overhead = [("false", None, None, None, None, None)]
        assert got == {"西線": [("false", "2", None, None, "impedance", None)],
                       # 7 km のうち 6 km が地中なので地中の仕様を付け、架空の 4 導体は回線に書く
                       "送電線_12": [("true", None, "6", "4", "tag", None)],
                       "丁線": [("false", "1", None, None, "osm", None)],
                       "環線 1L": overhead, "環線 2L": overhead, "孤立線": overhead}
        # 相ごとの WirePosition(CIM では 1 つ以上要る)
        phases = Counter(a["WirePosition.WireSpacingInfo"][0] for c, _i, _o, a in objects if c == "WirePosition")
        assert phases == {i: 3 for i in sheets}

    def test_annotate_copies_the_canon(self, tmp_path):
        """正典の枝の欄(wires・wires_src・cable_km・est_km)を、網の列に写す。どの枝にも無ければ列を作らない。"""
        net = _build_canonical_like_net()
        net.line = net.line.drop(columns=["cim_role", "geo"])
        nodes = [{"id": "okinawa_sub_9", "uid": "n2", "kind": "switching"}]
        edges = [{"id": "w1~n2@66", "a": [26.0, 127.0], "b": [26.2, 127.2], "path": [[26.0, 127.0], [26.2, 127.2]]},
                 {"id": "w5~w6@66", "dc_tie": 1}, {"id": "境~境@66", "tie": 1}]
        annotate(net, nodes, edges)
        assert net.line["cim_role"].tolist() == ["", "", "", "", "", "", "", "dc", "tie"]
        assert json.loads(net.line["geo"].iloc[3])["coordinates"] == [[127.0, 26.0], [127.2, 26.2]]     # 経度・緯度
        assert net.bus.set_index("canon_id").loc["okinawa_sub_9", ["uid", "kind"]].tolist() == ["n2", "switching"]
        assert "n_conductors" not in net.line.columns
        edges[0].update(wires=2, wires_src="tag")
        annotate(net, nodes, edges)
        assert net.line["n_conductors"].tolist() == [0, 0, 0, 2, 2, 0, 0, 0, 0]
        assert net.line["conductors_src"].iloc[3] == "tag" and net.line["cable_km"].tolist() == [0.0] * 9


class TestLevel1:
    """地物の目録(Level 1、src/cim/exporter.py)のうち、Level 2 と共通の部品を使う所。"""

    def test_length_is_in_km(self, tmp_path):
        """Conductor.length は km(2026-12-24 まで m で書いていた。CGMES の Length は km に固定)。"""
        line = {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[127.0, 26.0], [127.1, 26.0]]},
                "properties": {"power": "line", "name": "試験線", "voltage": "66000"}}
        for kind, features in (("substations", []), ("lines", [line]), ("plants", [])):
            (tmp_path / f"okinawa_{kind}.geojson").write_text(
                json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")
        summary = export_region("okinawa", str(tmp_path), str(tmp_path / "out"))
        assert summary["counts"]["lines"] == 1
        eq, gl = (_objects((tmp_path / "out" / f"okinawa_{p}.xml").read_bytes()) for p in ("EQ", "GL"))
        length, = (float(a["Conductor.length"][0]) for c, _i, _o, a in eq if c == "ACLineSegment")
        assert length == pytest.approx(math.radians(0.1) * 6371.0 * math.cos(math.radians(26.0)), rel=2e-3)

        # ConnectivityNode は EquipmentOperation のクラスなので、両方のプロファイルを名乗る(R.4.4.2)
        assert "ConnectivityNode" in {c for c, *_ in eq}
        assert eq[0][3]["md:Model.profile"] == ["http://entsoe.eu/CIM/EquipmentCore/3/1",
                                                "http://entsoe.eu/CIM/EquipmentOperation/3/1"]
        assert gl[0][3]["md:Model.DependentOn"] == [eq[0][1]]
