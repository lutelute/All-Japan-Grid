"""Vertex-graph + tolerance-snap topology builder (additive, A/B candidate).

Motivation
----------
The current ``build_network_from_geojson`` (examples/run_powerflow_all.py)
infers topology by matching each line's two *endpoints* to the nearest
substation within 50 km and **dropping any line whose endpoints resolve to
the same substation**. Empirically this discards the majority of lines
(Tokyo: 6476 / 8295) and ignores line-to-line junctions, leaving the model
fragmented into hundreds of components (Tokyo n_components = 481).

This module builds connectivity from the *full OSM line geometry* instead:

1. Every line vertex becomes a graph node. Consecutive vertices are edges,
   so a line that ends on another line's vertex (an OSM junction / tap) is
   connected even when no substation sits there. Two lines that both run on
   past a shared vertex only share a tower and stay apart (intervention #94,
   ``_apart``); ``joined_at`` marks the towers where they really are joined.
2. Any vertex within ``snap_km`` of a substation is bound to that substation.
3. Degree-2 junction chains are collapsed into single branches; surviving
   junctions (degree >= 3, real taps) become synthetic buses.

Output is a :class:`GridNetwork` that is drop-in compatible with the existing
pandapower / powerflow downstream, so the two topologies can be compared
under identical solving (A/B). Nothing is fabricated: every branch traces a
real OSM line. Genuine gaps that remain are left to the reconnection step
(``src/reconstruction/reconnector.py``) and surfaced transparently.

Usage::

    python -m src.powerflow.snapped_topology shikoku --snap-km 1.5 --diagnose
    # or, programmatically:
    from src.powerflow.snapped_topology import build_network_snapped
    net = build_network_snapped("shikoku", snap_km=1.5)

(``examples/build_snapped_topology`` remains as a back-compat re-export shim.)
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from src.capacity_sources import default_capacity_mw
from src.model.generator import Generator
from src.model.grid_network import GridNetwork
from src.model.substation import Substation
from src.powerflow.freq_membership import SYNC_ISLAND as _SYNC_ISLAND
from src.powerflow.freq_membership import SubstationMembership as _SubstationMembership
from src.powerflow.freq_membership import enabled as _membership_enabled
from src.powerflow.freq_membership import line_membership as _line_membership
from src.powerflow.freq_membership import operator_freq as _operator_freq
from src.powerflow import line_media
from src.powerflow.junction_cuts import no_transformer as _no_transformer
from src.powerflow.plant_terminals import line_marks as _plant_line_marks
from src.powerflow.plant_terminals import site_list as _plant_site_list
from src.powerflow.region_attribution import area_of_coord as _area_of_coord
from src.powerflow.service_state import enabled as _service_state_enabled
from src.powerflow.service_state import out_of_service as _out_of_service
from src.powerflow.service_state import unverified as _unverified
from src.powerflow.site_kind import merge_kind as _merge_kind
from src.powerflow.site_kind import site_kind as _site_kind
from src.powerflow.way_sections import split_sections as _split_sections
from src.model.transmission_line import TransmissionLine
from src.regions import REGION_FREQUENCY_HZ as REGION_FREQ

# Repo data/ resolved relative to src/powerflow/ (this module was promoted
# here from examples/ — Phase C pipeline promotion).
DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "data")


# ── geometry helpers ────────────────────────────────────────────────────────

def _haversine_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
         * math.sin(dlon / 2) ** 2)
    return R * 2 * math.asin(math.sqrt(a))


_SITE_SUFFIX = ("変電所", "開閉所", "変換所", "連系所", "発電所", "変電区分所", "き電区分所", "区分所",
                "Substation", "Switching Station", "Converter Station")
# 電気の結節点でない施設(研究所・保守の拠点・事務所・制御所)。「配電センター」「工場」は自家用・配電の
# 設備のことがあるので入れない(別子配電センターは住友共同電力の配電設備)
_FACILITY_SUFFIX = ("研究所", "電力所", "事業所", "支社", "営業所", "制御所", "給電所")


def _nested_site_rank(props) -> tuple:
    """介入#53: 線の点を変電所の多角形に結ぶときの優先(小さいほど先)。

    (施設か, OSM の実名が無いか)。施設 = 名前が研究所・電力所・制御所などで終わり、変電所の類で終わらない。
    **点を覆う多角形どうし(距離 0 で並ぶとき)にだけ効かせる**。距離より先に見ると、名前だけでは施設と言えない
    ものを外す: 「電源開発株式会社北地域制御所」は OSM で substation=converter・187 kV(北本連系の函館変換所)で、
    距離より先に見た試行ではその 187 kV の線が 600 m 離れた北七飯変電所へ引っ張られた(2026-10-25 に却下)。
    OSM の実名が無い = 名前が無いか、住所から作った名前(_name_source=geocoded)。
    根拠(2026-10-25): 北海道電力 総合研究所の敷地の中の北江別変電所・江別変電所に線が結ばれず、研究所に結ばれていた
    (公表のインピーダンス一覧は北江別線を 西当別変電所→北江別変電所 と書き、open-keitouzu も「北江別」をこのノードに
    対応づけている)。掛川電力所の中の西掛川変電所、住所名(東尾久五丁目)の中の田端変電所も同じ。
    どちらも変電所の実名なら優先は同じで、外側(面積の大きいほう)を選ぶ(南福光連系所 ⊃ 南福光変電所。#32 の前提)。
    無効化: 環境変数 AGJ_NESTED_SITE_RULE=largest(外側だけで選ぶ・2026-10-24 の挙動)
    """
    if os.environ.get("AGJ_NESTED_SITE_RULE") == "largest":
        return (0, 0)
    import re as _re
    name = str(props.get("name") or "").strip()
    stem = _re.sub(r"(_\d+|\s*\d+(\.\d+)?kV)$", "", name)
    facility = bool(stem) and stem.endswith(_FACILITY_SUFFIX) and not stem.endswith(_SITE_SUFFIX)
    no_osm_name = (not name) or props.get("_name_source") == "geocoded"
    return (int(facility), int(no_osm_name))


def _get_centroid(feature):
    geom = feature.get("geometry")
    if not geom:
        return None, None
    t = geom["type"]
    if t == "Point":
        return geom["coordinates"][1], geom["coordinates"][0]
    if t == "Polygon":
        cs = geom["coordinates"][0]
    elif t == "MultiPolygon":
        cs = geom["coordinates"][0][0]
    else:
        return None, None
    return sum(c[1] for c in cs) / len(cs), sum(c[0] for c in cs) / len(cs)


def _outline(feature):
    """敷地の外周の頂点 [(lat, lon)]。点の変電所は空。"""
    geom = feature.get("geometry") or {}
    ring = (geom["coordinates"][0] if geom.get("type") == "Polygon"
            else geom["coordinates"][0][0] if geom.get("type") == "MultiPolygon" else [])
    return [(c[1], c[0]) for c in ring]


def _get_line_coords(feature):
    geom = feature.get("geometry")
    if not geom:
        return []
    t = geom["type"]
    if t == "LineString":
        return [(c[1], c[0]) for c in geom["coordinates"]]
    if t == "MultiLineString":
        return [(c[1], c[0]) for c in geom["coordinates"][0]]
    return []


def _is_other_route(p1, p2, len1, len2, min_len_km=0.5, apart_km=0.15):
    """2 本の折れ線が、同じ 2 点を結ぶ別の道筋か。短い構内の線や、並んで走る線は同じとみなす。"""
    if max(len1, len2) < min_len_km or len(p1) < 2 or len(p2) < 2:
        return False
    if abs(len1 - len2) > max(min_len_km, 0.5 * min(len1, len2)):
        return True                          # 片方が大回り(両端が同じ所に寄った輪など)

    def far(p, q):
        k = math.cos(math.radians(p[0][0]))
        qx = [(b * 111.32 * k, a * 110.95) for a, b in q]
        step = max(1, len(p) // 12)
        pts = p[1:-1:step]
        if len(p) < 6:                       # 点が少ない線は辺の途中も見る
            pts = [(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
                   for a, b in zip(p, p[1:]) for f in (0.25, 0.5, 0.75)] + list(p[1:-1])
        for a, b in pts:
            x, y = b * 111.32 * k, a * 110.95
            best = float("inf")
            for (x0, y0), (x1, y1) in zip(qx, qx[1:]):
                dx, dy = x1 - x0, y1 - y0
                n2 = dx * dx + dy * dy
                t = 0.0 if n2 == 0 else max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / n2))
                best = min(best, math.hypot(x - x0 - t * dx, y - y0 - t * dy))
                if best <= apart_km:
                    break
            if best > apart_km:
                return True
        return False
    return far(p1, p2) or far(p2, p1)


def _parse_voltage_kv(voltage_raw):
    # Canonical max-voltage parser in src.utils.voltage; 0.0 if none.
    from src.utils.voltage import parse_voltage_kv
    return parse_voltage_kv(voltage_raw) or 0.0


# 電圧の級は src/utils/voltage.KV_CLASSES の 1 か所で決める(介入#64 で 22・33 kV を足した)
from src.utils.voltage import KV_CLASSES as _KV_CLASSES  # noqa: E402
from src.utils.voltage import voltage_values_kv as _voltage_values_kv  # noqa: E402
VALID_VOLTAGES = list(_KV_CLASSES)
#: 根拠つきで足した線の出典。端の座標が接続そのもの(公表資料・地理院の送電線)なので、近くの変電所へは寄せない(介入#69・#76)
_EXACT_SOURCES = ("utility_disclosure", "gsi_trace", "osm_geometry", "assumed")
#: 推測の引込の届く距離と級(介入#77)。全国 1,540 本を公表の線・地理院の送電線と突き合わせて決めた:
#: 線の端 → 変電所は 0.75 km まで 95% に裏付けがあり、それより遠いと 79%。線の無い変電所 → 通る線は
#: 0.3 km まで 48%、それより遠いと 12%。機械で付けた線名で変電所に結ぶものは 45%。
#: 網に入れるのは、裏付けが 9 割を超える「線の端 → 変電所(0.75 km まで)」だけ。残りの 2 つは、地理院の送電線で
#: 確かめたものを根拠つきのつなぎとして補足(*_lines_supplement.geojson)に入れ、確かめられないものは候補の表
#: (data/reference/connection_candidates.jsonl)に置いて網には入れない。AGJ_LEADIN=wide で入れる。
LEADIN_TIP_KM = 0.75
LEADIN_TAP_KM = 0.3
LEADIN_TAP_MAX_KV = 110.0     # 級の分からない変電所を、これより上の級の線には着けない
#: 公表の一覧に無い変電所の級を、そこで終わる線から決めるときの距離(介入#78)
SITE_END_TAGGED_KM = 0.05     # 電圧タグのある変電所: 敷地の中で終わる線の級だけを、タグに足す
SITE_END_KM = 0.15            # 電圧タグの無い変電所: 敷地のそばで終わる線の級(無ければ 0.6 km まで)
#: 地中線で、これより長い線分は、道筋を略した直線とみる(都心の 275 kV は両端の変電所を結ぶ直線で描かれている)。
#: 実際にはそこを通っていないので、そばにあるものを着けない(介入#77)
SCHEMATIC_CABLE_KM = 0.5
# 線の端を推測で寄せるとき、相手までの道が線にもうあるなら寄せない(自分の線へ戻る輪ができるだけ)。
# 1 km 以内を、分かれ目を通らずに着くか、まっすぐの距離の 3 倍より短い道のりで着く相手を「もうある」とみる(介入#77)
OWN_LINE_KM, OWN_LINE_RATIO = 1.0, 3.0
_DISTRIBUTION_KV = 20.0   # これより低い電圧(6.6・11 kV など)は配電
_SHINKANSEN_KV = 25.0     # 新幹線の電車線の電圧(単相)。三相の送電線には無い(介入#71)

def _freq_excluded(props, region_hz) -> bool:
    """True if the feature does not belong to this region's AC network.

    The OSM ``frequency`` tag is the PRIMARY evidence (map audit
    2026-06-10): an explicit 50/60 decides membership directly —
    multi-valued tags like ``50;60`` (FC station connectors) belong to
    BOTH sides; ``0`` marks DC equipment (HVDC poles such as
    飛騨信濃直流幹線), which is not an AC branch and is represented as an
    async injection instead. Operator→home-frequency inference handles
    only untagged features, so non-TSO 50 Hz assets (J-POWER's
    佐久間東幹線, JR feeders — 75 lines in the chubu slice) are excluded
    by their own tag, while TEPCO-operated ``frequency=60`` lines in the
    Nagano mixed zone are KEPT (the tag outranks the operator guess).
    """
    tokens = []
    for t in str(props.get("frequency") or "").replace("/", ";").split(";"):
        t = t.strip()
        if not t:
            continue
        try:
            tokens.append(float(t))
        except ValueError:
            pass
    if tokens:
        if any(abs(t - region_hz) < 1e-9 for t in tokens):
            return False                       # explicitly ours (incl. 50;60)
        if any(t == 0 for t in tokens):
            return True                        # DC pole
        if any(t in (50.0, 60.0) for t in tokens):
            return True                        # explicitly the other grid
    op_hz = _operator_freq(props.get("operator"))
    return op_hz is not None and op_hz != region_hz


def _clean_voltage(v_kv):
    """Snap a KNOWN voltage to the nearest standard JP transmission class.

    OSM voltage tags carry non-standard values (25/30/44/100 kV). Leaving them produces
    non-standard buses and extreme transformer voltage ratios that make Ybus ill-conditioned.
    Snapping to the standard classes keeps ratios sane. Unknown (<=0) is preserved so
    ``fix_zero_voltages`` can infer it from connected lines.

    介入#64(2026-11-15): 22・33 kV は級として持つ(前は 66 kV に丸めていた)。30・44 kV は 33 kV、
    25 kV(鉄道のき電線とみられる短い線)と 22 kV より低い値(11 kV など)は 22 kV に寄る。
    級の表は src/utils/voltage.KV_CLASSES。
    """
    if v_kv <= 0:
        return 0.0
    if v_kv > 600:
        v_kv = (v_kv % 1000) if v_kv > 1000 else 500.0
    return float(min(VALID_VOLTAGES, key=lambda x: abs(x - v_kv)))


def _parse_voltage_classes(voltage_raw):
    """混在電圧タグの各回線クラス(clean後・標準JP送電クラス)を集合で返す。

    ``154000;66000`` のような併架(under-build)は物理的に別電圧の独立回線で、
    :func:`parse_voltage_kv` の max丸めでは低電圧側の接続が失われる
    (62kV島の主因, ledger 103)。``expand_mixed_voltage`` がこの集合で
    各クラスを個別に系統へ展開するために使う。22・33 kV は介入#64(2026-11-15)から
    級なので、``66;22`` は {66, 22} になり 2 つの回線に展開される(前は 22 kV が
    66 kV に丸められて単一クラス {66} になり、展開されなかった)。併架の 6.6・11 kV は配電線なので、
    級に入れない(22 kV に寄せると、無い 22 kV の回線が 1 本できる)。
    """
    return {_clean_voltage(kv) for kv in _voltage_values_kv(voltage_raw) if kv >= _DISTRIBUTION_KV}


def _site_voltage(props):
    """変電所の電圧タグ。鉄道の変電所は、電車線の電圧(交流 20・25 kV)を除く。

    20・25 kV は架線へ送り出す側で、受ける送電線の級ではない(除かないと 22 kV の級に丸められ、
    66〜275 kV の線から受けている新幹線の変電所が 22 kV の施設になる)。
    """
    raw = props.get("voltage")
    if props.get("substation") != "traction" or not raw:
        return raw
    keep = [f"{kv * 1000:g}" for kv in _voltage_values_kv(raw) if kv not in (20.0, 25.0)]
    return ";".join(keep) or None


def _segment_distance_km(lat, lon, p1, p2):
    """点から線分 p1-p2((緯度, 経度))までの km と、いちばん近い所の割合(0=p1、1=p2)。

    経度の縮みは点の緯度のものを使う。2026-12-23 までは端の緯度ごとに縮みを変えた座標(経度 × cos 緯度)で
    測っていた。東経 140 度では南北 0.1 km の差が東西 0.14 km の差に化けるので、線の向きによって実際の
    0.5〜2 倍の距離になり、遠い線につないだり近い線を逃したりしていた。
    """
    k = 111.32 * math.cos(math.radians(lat))
    ax, ay = (p1[1] - lon) * k, (p1[0] - lat) * 110.95
    dx, dy = (p2[1] - p1[1]) * k, (p2[0] - p1[0]) * 110.95
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / l2))
    return math.hypot(ax + t * dx, ay + t * dy), t


class _SegmentGrid:
    """線分 ((緯度, 経度), (緯度, 経度)) を升目に入れ、点から ``cell_km`` 以内にあり得る線分の番号を返す。"""

    def __init__(self, segments, cell_km):
        # 升目の東西の幅は、国内でいちばん北(北緯 46 度)で cell_km になる角度。南ではそれより広い
        self.dlat, self.dlon = cell_km / 110.95, cell_km / (111.32 * math.cos(math.radians(46.0)))
        self.cells = defaultdict(list)
        for i, (p, q) in enumerate(segments):
            # register the segment in EVERY cell its bbox touches — long
            # spans between OSM vertices otherwise vanish from the search
            for gy in range(int(min(p[0], q[0]) // self.dlat), int(max(p[0], q[0]) // self.dlat) + 1):
                for gx in range(int(min(p[1], q[1]) // self.dlon), int(max(p[1], q[1]) // self.dlon) + 1):
                    self.cells[(gy, gx)].append(i)

    def near(self, lat, lon):
        cy, cx = int(lat // self.dlat), int(lon // self.dlon)
        seen = set()
        for gy in (cy - 1, cy, cy + 1):
            for gx in (cx - 1, cx, cx + 1):
                for i in self.cells.get((gy, gx), ()):
                    if i not in seen:
                        seen.add(i)
                        yield i


# ── spatial index for substation snapping ───────────────────────────────────

class _SubIndex:
    """Coarse lat/lon bucket index for fast nearest-substation snapping."""

    CELL = 0.02  # ~2.2 km latitude cells

    def __init__(self, subs):
        self.buckets = defaultdict(list)
        for slat, slon, sid in subs:
            self.buckets[(round(slat / self.CELL), round(slon / self.CELL))].append((slat, slon, sid))

    def nearest(self, lat, lon, max_km, skip=None):
        """max_km 以内でいちばん近い変電所。skip(sid) が真のものは飛ばす。"""
        ci, cj = round(lat / self.CELL), round(lon / self.CELL)
        # ring size follows the requested radius (one 0.02-deg cell is
        # ~2.2 km of latitude) so radii beyond the historical 3x3
        # neighbourhood actually search far enough
        r = max(1, int(max_km / (self.CELL * 111.0)) + 1)
        best, bd = None, float("inf")
        for di in range(-r, r + 1):
            for dj in range(-r, r + 1):
                for slat, slon, sid in self.buckets.get((ci + di, cj + dj), ()):  # noqa: E501
                    d = _haversine_km(lat, lon, slat, slon)
                    if d < bd and not (skip and d <= max_km and skip(sid)):
                        bd, best = d, sid
        return (best, bd) if best is not None and bd <= max_km else (None, bd)


# ── core builder ─────────────────────────────────────────────────────────────

def _voltage_class_list(voltage_raw):
    """混在電圧タグを、タグの順番どおりの kV クラスの列で返す(重複も残す)。

    ``_parse_voltage_classes`` は集合なので名前との対応が取れない。
    ``voltage=275000;66000`` と ``name=香取線 / 湖南線`` のように、OSM は
    電圧と線路名を同じ順で並べる慣習があり、その対応を使って
    「どの線路が何 kV か」を読むために順序つきの列が要る。
    """
    return [_clean_voltage(kv) if kv >= _DISTRIBUTION_KV else 0.0
            for kv in _voltage_values_kv(voltage_raw)]


#: ``第一福島線・第二福島線`` のように中黒やカンマで並べた線名の区切り。どの片も自分の名前を持つ線のときだけ割る。
#: 読点は割らない。関西電力送配電の一覧は、続けて通る 1 本の線を ``新生駒本町線、本町南線、本町北線`` と書く
_NAME_JOINT = re.compile(r"[・,，]")
_WHOLE_LINE_NAME = re.compile(r"\D.*線(-\d+)?")


def _line_name_list(name_raw):
    """``香取線 / 湖南線`` や ``秦浜線;湘南線`` を線路名の列にする。

    ``第一福島線・第二福島線`` も 2 本の線の名前。``仙台A,B線``・``宗谷1号線・2号線`` のように、片が線の名前に
    なっていないものは 1 本の線(回線の番号を並べたもの)なので割らない。
    """
    raw = str(name_raw or "")
    if not raw:
        return []
    sep = ";" if ";" in raw else ("/" if "/" in raw else None)
    out = []
    for name in raw.split(sep) if sep else [raw]:
        parts = [p.strip() for p in _NAME_JOINT.split(name)]
        out += parts if len(parts) > 1 and all(_WHOLE_LINE_NAME.fullmatch(p) for p in parts) else [name.strip()]
    return [p for p in out if p]


class _MadeName(str):
    """OSM の実名ではない線名(``_name_source`` のあるもの)。枝の名前には使うが、接続の証拠にはしない。

    同じ名前を実名として持つ線と区別できるように、名前の集合ではなく型で持つ。
    """


class _PublicName(_MadeName):
    """公表の線の表と線形を照合して付けた線名(``_name_source=utility_disclosure``)。実在の線の名前。"""


def _marked_name(props):
    """地物の線名。実名でなければ ``_MadeName``。無ければ None。

    仮の名前を付けたあとで公表の線名が分かった線は、``_name_source`` に仮の名前の印が残り、値の出典(``_src:name``)が
    公表になっている。
    """
    name = props.get("name") or None
    if name is None or "_name_source" not in props:
        return name
    public = "utility_disclosure" in (props["_name_source"], props.get("_src:name"))
    return (_PublicName if public else _MadeName)(name)


#: 1 本の way から分けた線の順番(_lines_on_way)。2 本目からは、同じ way をもう一度数えないための印になる
_BESIDE = "_beside"


def _own_line_name(name) -> str:
    """線名から、回線番号・区間の番号(「植田緑ケ浜線-5」の -5)・末尾の「線」を除いた、線そのものの名前。

    同じ線が、地物によって「中信出川線」とも「中信出川-3」とも書いてある。
    """
    return re.sub(r"線?(-\d+)?$", "", line_media.base_name(name))


def _name_of_class(name, vlist, nlist, cls):
    """併架線の線名のうち、級 ``cls`` の線のものだけ。電圧と線名の数が合わなければ ``name`` のまま。

    ``voltage=275000;66000`` ``name=香取線;湖南線`` は、275 kV の枝が香取線、66 kV の枝が湖南線。公表の線の表と照らせる
    併架の way 411 本では、並びの合うものが 406 本(残り 5 本は線名の側を直した)。
    """
    if len(vlist) != len(nlist) or len(set(vlist)) < 2:
        return name
    own = ";".join(dict.fromkeys(n for n, v in zip(nlist, vlist) if v == cls))
    return (type(name)(own) if isinstance(name, _MadeName) else own) or name


_LINK_LABELS = ("leadin", "namebind")     # 推測で寄せた短いつなぎの目印。線名ではない


def _better_name(cur, new):
    """2 本の線が 1 本の枝になるときに残す線名。実在の線名が機械の名前に、機械の名前がつなぎの目印に勝ち、同じなら先のもの。"""
    def rank(n):
        return (0 if not n else 1 if n in _LINK_LABELS
                else 2 if isinstance(n, _MadeName) and not isinstance(n, _PublicName) else 3)
    return new if rank(new) > rank(cur) else cur


def _both_names(cur, new):
    """1 本の way から分けた 2 本の線が、また同じ 2 点の間に並ぶときの線名。どちらも残す。"""
    if not cur or not new or cur == new or cur in _LINK_LABELS or new in _LINK_LABELS:
        return _better_name(cur, new)
    both = ";".join(dict.fromkeys(_line_name_list(cur) + _line_name_list(new)))
    kinds = {type(cur), type(new)}
    return (_PublicName if _PublicName in kinds else _MadeName)(both) if str not in kinds else both


def _is_synthetic_line_name(name):
    """OSM に実名が無い線に付けた合成名かどうか。

    ``東北電力ネットワーク 66.0kV線``(1,684 way)や ``A変電所~B変電所線`` は
    実在の線路名ではなく、別々の線路が同じ名前を共有してしまう。回線数の
    証拠としては使えない(最大値を取ると無関係な線の回線数が伝播する)。
    """
    n = str(name or "")
    if not n:
        return True
    low = n.lower()
    return ("kv線" in low) or ("~" in n) or ("～" in n)


def _circuit_evidence(feat_props, min_support=2):
    """線路名 → その線路自身の回線数。単一電圧の way だけを証拠にする。

    OSM は併架(``voltage=275000;66000`` ``circuits=6``)のとき回線数を
    合計で書くので、そのままでは「上位電圧が 6 回線」になってしまう
    (実際は 275 kV 2 回線 + 66 kV 4 回線)。同じ線路の単一電圧区間
    (``name=香取線`` ``voltage=275000`` ``circuits=2``)がデータの中に
    あれば、それがその線路自身の回線数の直接証拠になる。

    Returns: {(線路名, kv): 回線数}。値が割れたら **最大値** を採る。
    線路の回線数は区間の最大であって多数決ではない: 2 回線の線路でも
    端部の引込や分岐が 1 回線の way として分かれて登録されることがあり、
    way の本数で多数決すると短い端部が長い本線に勝ってしまう(富津火力線
    500 kV は 1 回線 4 way・2 回線 3 way で、多数決だと 1 になる)。
    逆に 1 回線の線路に 2 回線の区間が現れることはないので、最大値なら
    過小評価(偽の過負荷)を作らない。``min_support`` 本以上の way が
    その線路を支持していることを要求する。
    """
    tally = {}
    for props in feat_props:
        classes = _voltage_class_list(props.get("voltage"))
        if len(classes) != 1:
            continue                      # 併架の way は証拠にしない
        names = _line_name_list(props.get("name"))
        if len(names) != 1 or _is_synthetic_line_name(names[0]):
            continue                      # 名前が複数/合成名なら証拠にしない
        raw = props.get("circuits")
        if raw in (None, ""):
            continue                      # circuits タグのあるものだけ
        n, src = _parse_circuits(props)
        if src != "tag":
            continue
        tally.setdefault((names[0], classes[0]), Counter())[n] += 1
    out = {}
    for key, cnt in tally.items():
        support = sum(cnt.values())
        if support >= min_support:
            out[key] = max(cnt)
    return out


def _parse_circuits(props):
    """Parallel-circuit count from OSM evidence: circuits tag, else cables/3.

    Returns (count, source) where source is "tag" / "cables" / None (no
    evidence — caller falls back to geometric inference, counting 1 per
    way). Clamped to [1, 8] against junk values.
    """
    raw = props.get("circuits")
    if raw not in (None, ""):
        try:
            n = int(str(raw).replace(";", "/").split("/")[0])
            return max(1, min(n, 8)), "tag"
        except ValueError:
            pass
    raw = props.get("cables")
    if raw not in (None, ""):
        try:
            n = int(str(raw).replace(";", "/").split("/")[0]) // 3
            if n >= 1:
                return min(n, 8), "cables"
        except ValueError:
            pass
    return 1, None


#: 回線数の根拠の強さ(2 本を 1 本にまとめたとき、強いほうを残す)
_EV_RANK = {None: 0, "cables": 1, "adjacent": 2, "tag": 3, "manual": 4, "published": 5}


def _circuits_basis(props, src):
    """回線数の根拠。枝の ``par_src`` になる。

    ``published`` 会社の公表 / ``manual`` 1 本ずつ確かめた(航空写真など) / ``tag`` OSM の circuits タグ /
    ``cables`` OSM の電線の本数 ÷ 3 / ``adjacent`` 前後の区間に合わせた / None 記載なし(1 本を 1 回線と数える)
    """
    if src != "tag":
        return src
    origin = props.get("_src:circuits") or props.get("supplement_source")
    return {"utility_disclosure": "published", "manual": "manual", None: "tag"}.get(origin, "adjacent")


def _circuits_by_class(props):
    """級 → その級の回線数。電圧と回線数が同じ数だけ並ぶときだけ読み、それ以外は {}。

    ``voltage=154000;66000`` ``circuits=2;4`` は、154 kV が 2 回線・66 kV が 4 回線(OSM の書き方)。公表の表で
    級ごとの回線数が分かった併架の線も、同じ形で書いてある(介入#85)。同じ級が 2 つ並ぶときは足す。
    ``154000;66000;66000`` のように同じ級を繰り返す並びは、線(か回線)を 1 つずつ数え上げた書き方なので、
    合計だけのタグ(``circuits=6``)でも並びの数で割り切れれば等分する(154 kV 2・66 kV 4)。
    ``154000;66000`` と ``circuits=6`` の組は、どの級が何回線かを言っていないので読まない(分け方は _split_total)。
    """
    classes = _voltage_class_list(props.get("voltage"))
    if len(classes) < 2:
        return {}
    for key, per_circuit in (("circuits", 1), ("cables", 3)):
        parts = [p.strip() for p in str(props.get(key) or "").split(";") if p.strip()]
        if not parts or not all(p.isdigit() for p in parts):
            continue
        counts = [int(p) // per_circuit for p in parts]
        if len(counts) == 1 and len(set(classes)) < len(classes) and counts[0] % len(classes) == 0:
            counts = [counts[0] // len(classes)] * len(classes)
        if len(counts) == 1 and len(set(classes)) == 1 and counts[0] < len(classes):
            return {classes[0]: counts[0]} if classes[0] > 0 and counts[0] >= 1 else {}
        if len(counts) != len(classes):
            continue
        if min(counts) < 1:
            continue
        out = {}
        for kv, n in zip(classes, counts):
            out[kv] = out.get(kv, 0) + n
        return {kv: min(n, 8) for kv, n in out.items() if kv > 0}
    return {}


def _lines_on_way(props) -> list:
    """同じ級の線を 2 本以上並べて 1 本に描いた way の、線ごとの属性(介入#94)。分けないときは [props]。

    線名が ``A線;B線`` の way は、同じ鉄塔に載る別の 2 本の線。1 本のまま組むと、区間の両端で A線と B線が
    つながってしまう。線ごとの回線数が分かる way だけを分ける。

    - ``line_circuits`` = ``2;2``: 公表の線の表と照らして入れた、線の順(線名の順)の回線数
    - 電圧と線名が同じ数だけ並ぶ(``66000;66000`` と ``A線;B線``)。回線数も並ぶか、合計を等分できるもの

    ``A線-1;A線-2``(区間の番号)や ``A線1L;A線2L``(回線の番号)は、1 本の線と数える。
    """
    names = _line_name_list(_marked_name(props))
    classes = _voltage_class_list(props.get("voltage"))
    aligned = len(classes) > 1
    if len(classes) == 1:
        classes = classes * len(names)
    if len(names) < 2 or len(classes) != len(names) or min(classes) <= 0:
        return [props]
    lines: dict = {}                 # (級, 線) → その線の線名の番号
    for i, (kv, name) in enumerate(zip(classes, names)):
        lines.setdefault((kv, _own_line_name(name)), []).append(i)
    if len(lines) == len(set(classes)):
        return [props]               # どの級にも線は 1 本
    count = lambda key: [int(p) if p.strip().isdigit() else 0 for p in str(props.get(key) or "").split(";")]  # noqa: E731
    key, counts = "circuits", count("line_circuits")
    if len(counts) != len(lines) or min(counts) < 1:
        for key, per_circuit in (("circuits", 1), ("cables", 3)) if aligned else ():
            each = [n // per_circuit for n in count(key)]
            if len(each) == 1 and each[0] % len(names) == 0:
                each = [each[0] // len(names)] * len(names)
            if len(each) == len(names) and min(each) >= 1:
                counts = [sum(each[i] for i in ix) for ix in lines.values()]
                break
        else:
            return [props]
    elif props.get("line_circuits"):
        props = {**props, "_src:circuits": "utility_disclosure"}
    wires = line_media.wires_in_order(props, classes)
    rest = {k: v for k, v in props.items() if k not in ("line_circuits", "circuits", "cables", "wires")}
    out = []
    for k, (((kv, _), ix), n) in enumerate(zip(lines.items(), counts)):
        part = {**rest, "voltage": f"{kv * 1000:g}", "name": ";".join(names[i] for i in ix), _BESIDE: k,
                key: str(n * 3 if key == "cables" else n)}
        w = max(wires[i] for i in ix)
        if w:
            part["wires"] = str(w)
        out.append(part)
    return out


def _split_total(classes, total):
    """回線数が合計でしか書いていない併架の線を、上の級から 2 回線ずつ、残りは下の級へ分ける(介入#85)。

    級ごとの回線数が分かっている併架の線 556 本(1,619 km)で確かめると、長さの 96% がこの分け方と同じになる。
    以前の「線路名ごとの単一電圧の区間の回線数」(_circuit_evidence)は 86% で、両者が食い違う所はほとんど
    こちらが正しい。合計が級の数より小さいときは分けられないので {}。
    """
    order = sorted({c for c in classes if c > 0}, reverse=True)
    if len(order) < 2 or total < len(order):
        return {}
    out = {}
    for below, kv in zip(range(len(order) - 1, -1, -1), order):
        out[kv] = min(2, total - below) if below else total
        total -= out[kv]
    return out


def _run_circuits(runs):
    """つなぎ合わせた線の回線数。いちばん長い区間の値にする(介入#85)。

    ``runs`` は {(回線数の根拠, 回線数): km}。最大値を採ると、変電所の手前の短い併架の区間や、1 本だけの
    書き間違いの値が線ぜんぶの回線数になる(新栃木線 75 km が 4 回線、富津火力線 31 km が 8 回線になっていた)。
    根拠のある区間が 1 つでもあれば、その中だけで決める。どこにも根拠が無ければ最大値(1 本に描いた 2 回線の線が、
    端で 2 本に分かれて見えることがあるため)。
    """
    known = {}
    for (basis, n), km in runs.items():
        if basis:
            known[n] = known.get(n, 0.0) + km
    if known:
        return max(known, key=lambda n: (known[n], n))
    return max(n for _, n in runs)


def _run_basis(runs, circuits):
    """つなぎ合わせた線の回線数 ``circuits`` を決めた区間の根拠(いちばん長いもの)。"""
    mine = {basis: km for (basis, n), km in runs.items() if basis and n == circuits}
    return max(mine, key=lambda b: (mine[b], _EV_RANK[b]), default=None)


def _side_by_side(p, q, each_p, each_q):
    """並んだ 2 本の枝を 1 本にまとめたときの回線数。1 本の線の回線数を 2 回数えない(介入#85)。

    ``each`` は {線の番号: その線の回線数}。変電所のそばの短い線は、両端とも(あるいは端と途中の頂点が)同じ敷地に
    着くことがある。線の途中に分岐点があると、変電所と分岐点の間が 2 通りの道に見えるが、線は 1 本なので足さない。
    別の線が並ぶ所は、それぞれの回線数を足す。
    """
    total = p + max(q, 0)
    if not each_p or not each_q:
        return total
    return max(p, q, min(total, sum(_union_max(each_p, each_q).values())))


def _union_max(a, b):
    """2 つの {線の番号: 回線数} を合わせる。両方にある線は大きいほう。"""
    out = dict(a)
    for key, n in b.items():
        out[key] = max(n, out.get(key, 0))
    return out


def _joined_points(value, name=None) -> list:
    """``joined_at`` の値([[経度, 緯度], …] か、その JSON の文字列)→ [(経度, 緯度, 相手の線名か None)]。読めなければ空。

    2 本の線を 1 本に描いた way では、[経度, 緯度, "線名"] と書いて、どの線がつながるかを言う(``name`` はその線の名前)。
    この 2 つの形は、つながる線のそれぞれに付ける。同じ鉄塔に 2 組のつながりがあるときは、
    [経度, 緯度, "線名", "相手の線名"] と書く(片方の線に付ければよい)。
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    mine = {_own_line_name(n) for n in _line_name_list(name)}
    return [(p[0], p[1], _own_line_name(p[3]) if len(p) == 4 else None) for p in value or ()
            if isinstance(p, (list, tuple)) and (len(p) == 2 or len(p) in (3, 4) and _own_line_name(p[2]) in mine)]


THROUGH_DEG = 60.0     # 同じ線名の 2 つの端の向きがこれより開いていれば、鉄塔で区切って描いた 1 本の線とみる(介入#94)
TAIL_KM = 0.1          # 鉄塔から先がこれより短く、変電所にも着かない線は、その鉄塔で終わる線とみる(介入#94)


HEADING_KM = 0.3       # 線の向きは、鉄塔からこれだけ先の所への向きで量る(介入#94)


def _heading(coords, reach_km=HEADING_KM) -> float:
    """線の始点から reach_km ほど進んだ所への向き(度)。"""
    (la, lo), k, dx, dy = coords[0], math.cos(math.radians(coords[0][0])), 0.0, 0.0
    for lat, lon in coords[1:]:
        dx, dy = (lon - lo) * k, lat - la
        if math.hypot(dx, dy) * 111.0 >= reach_km:
            break
    return math.degrees(math.atan2(dx, dy))


def _line_arms(coords, node_ids, onward=((), ())) -> dict:
    """1 本の線が分岐点から何方向へ延びるか(介入#94)。{分岐点: (腕の数, 1 方向だけならその向き)}

    枝線の先は、鉄塔のまわりで小さな輪を描いて同じ頂点に戻ることがある。はじめに着いた頂点より前と、最後に離れる
    頂点より先のそれぞれが、``TAIL_KM`` 以上続くか変電所に着くときに、腕を 1 本と数える。両端が同じ変電所に着く線は、
    鉄塔から変電所へ引き込んで折り返すもの(π 引込)なので、鉄塔では枝線とみる。

    ``onward`` は、始点と終点のそれぞれで、同じ線が次の way に続いているときの、その先の頂点の並び(外へ向かう順)。
    数十 m の短い way は、それだけを見ると先が無いように見え、向きも定まらない。
    """
    round_trip = node_ids[0] == node_ids[-1] and node_ids[0].startswith("S|")
    walk = [0.0]
    for p, q in zip(coords, coords[1:]):
        walk.append(walk[-1] + _haversine_km(*p, *q))
    behind, beyond = (line_media.path_km([end, *more]) if more else 0.0
                      for end, more in zip((coords[0], coords[-1]), onward))
    first, final = {}, {}
    for i, n in enumerate(node_ids):
        first.setdefault(n, i)
        final[n] = i
    out = {}
    for n, i in first.items():
        if n.startswith("S|"):
            continue
        j = final[n]
        before = walk[i] + behind if i > 0 else 0.0
        after = walk[-1] - walk[j] + beyond if j < len(coords) - 1 else 0.0
        back = before >= TAIL_KM or (i > 0 and node_ids[0].startswith("S|"))
        ahead = after >= TAIL_KM or (j < len(coords) - 1 and node_ids[-1].startswith("S|"))
        out[n] = (2, None) if back and ahead and not round_trip else (1, _heading(
            [*coords[j:], *onward[1]] if ahead or (after > before and not back) else [*coords[i::-1], *onward[0]]))
    return out


def _split_ends(arms, names_at, headings, at, reach_km, tips) -> dict:
    """鉄塔の上で途切れて描かれた線の、向こう側の端(介入#94)。{向こう側の端の点: 鉄塔の点}

    2 本の線が載る鉄塔で、片方の線だけが頂点を共有せず、数 m 離れた所から描き直してあることがある。そのままだと、
    その線は鉄塔で終わる枝線に見えて、もう 1 本の線につながってしまう。同じ線名の行き止まりが ``reach_km`` 以内にあり、
    鉄塔から反対の向き(``THROUGH_DEG`` 以上)へ出ていれば、1 本の線の続きとみる。``at`` は {点: (緯度, 経度)}、
    ``tips`` は線の両端の (点, 線の番号)。端のすぐ手前にある途中の頂点は、途切れた端ではない。
    """
    ends = defaultdict(list)              # (線, 級) → そこだけで終わる端の点
    for jk, lines in arms.items():
        if len(lines) == 1 and next(iter(lines.values())) == 1 and (jk, next(iter(lines))) in tips:
            fi = next(iter(lines))
            for name in names_at(fi, jk):
                ends[name, jk.rsplit(":", 1)[1]].append((jk, fi))
    out = {}
    for jk, lines in arms.items():
        if len(lines) < 2 or max(lines.values()) < 2:
            continue
        for fi in [f for f, n in lines.items() if n == 1]:
            names = names_at(fi, jk)
            if any(names & names_at(f, jk) for f in lines if f != fi):
                continue
            near = [(_haversine_km(*at[jk], *at[k]), k) for name in sorted(names)
                    for k, f in ends[name, jk.rsplit(":", 1)[1]] if k not in out
                    and abs((headings[jk, fi] - headings[k, f] + 180) % 360 - 180) >= THROUGH_DEG]
            if near and min(near)[0] <= reach_km:
                out[min(near)[1]] = jk
    return out


def _apart(arms, names_at, headings, joined, beside=None, load=None, stubs=()) -> dict:
    """鉄塔を共用しているだけの線を、線ごとに分ける(介入#94)。{(分岐点, 線の番号): 組の番号}

    2 本の線が同じ鉄塔に載る所を、OSM は 1 つの頂点で描く。そこで終わる線が無ければ、どの線も通り抜けているだけで、
    電気的にはつながっていない。1 点にまとめると、実在しない分岐ができる。

    ``arms`` は {分岐点: {線の番号: 腕の数(通り抜ける 2・終わる 1)}}。線名の重なる線は 1 本の線とみる(way が鉄塔で
    区切ってある)。端だけが集まる線は、``headings``(端から出ていく向き、度)が ``THROUGH_DEG`` より開いていれば
    通り抜け、同じ向きなら枝線(回線ごとに 1 本ずつ描いたもの)。枝線や、線名の無い線の終わる所は、相手の印が無ければ分けない。
    ``joined`` は、公表の接続から本当につながっていると分かった線の {(線の番号, 分岐点): 相手の線名の集合}。相手の
    書いてある印は、その名前の線と 1 つの組にする。相手の無い印は、その点で印のある線どうしを 1 つの組にする。
    ``stubs`` は、その先が行き止まりの、``TAIL_KM`` に満たない線(鉄塔の腕からの引き下ろし)。向きに意味が無いので、
    通り抜けているかを見るときに数えない。
    ``beside`` は {線の番号: もとの way}。1 本の way に並べて描いた線(_lines_on_way)は、way がそこで終わっていても、
    互いにはつながない(_ends_of_pairs)。``load`` は {(分岐点, 線の番号): 回線数}。
    """
    out = {}
    beside, load = beside or {}, load or {}
    for jk, lines in arms.items():
        drawn_as_one = {w for w, n in Counter(beside[fi] for fi in lines if fi in beside).items() if n > 1}
        pairs = {fi for fi in lines if beside.get(fi) in drawn_as_one}
        if len(lines) < 2 or sum(lines.values()) < 4 and not pairs:
            continue
        groups: list = []            # [(線名の集合, {線の番号: 腕の数})]
        for fi, n in lines.items():
            names, members = names_at(fi, jk), {fi: n}
            if n < 2 and not names and not pairs and not joined.get((fi, jk)):
                groups = []
                break
            for g in [g for g in groups if g[0] & names]:
                groups.remove(g)
                names, members = names | g[0], {**g[1], **members}
            groups.append((names, members))
        ties = [[g for g in groups if any(None in joined.get((fi, jk), ()) for fi in g[1])]]
        ties += [[g for g in groups if fi in g[1] or other in g[0]]
                 for fi in lines for other in sorted(joined.get((fi, jk), frozenset()) - {None})]
        for tied in ties:
            tied = [g for g in groups if any(g[1].keys() & t[1].keys() for t in tied)]     # 前の印でまとまった組も含める
            if len(tied) > 1:
                groups = [g for g in groups if g not in tied] + [
                    (frozenset().union(*(g[0] for g in tied)), {fi: n for g in tied for fi, n in g[1].items()})]
        if pairs:                    # 印で相手の分かった枝線は、もう「終わる線」ではない
            groups = _ends_of_pairs(groups, {fi: beside[fi] for fi in pairs}, {fi: load.get((jk, fi), 0) for fi in lines})
        if len(groups) < 2:
            continue
        for _, members in groups:
            if max(members.values()) < 2 and not pairs & members.keys():
                out_deg = [headings[jk, fi] for fi in members if fi not in stubs] or [0.0]
                if max(abs((x - y + 180) % 360 - 180) for x in out_deg for y in out_deg) < THROUGH_DEG:
                    break            # 枝線
        else:
            for i, (_, members) in enumerate(sorted(groups, key=lambda g: (sorted(g[0]), min(g[1])))):
                out.update({(jk, fi): i for fi in members if i})
    return out


def _ends_of_pairs(groups, pairs, load) -> list:
    """1 本の way に並べて描いた線(``pairs`` = {線の番号: もとの way})の一方か両方が、その点で終わるときの組。

    並んだ線は、その先で別の道へ分かれるか、続きがファイルに無い(地域の抜き出しの端)だけで、互いにはつながって
    いない。ただし、続きの線がもう一方の線の名前だけで描いてあり、回線数が並んだ線の合計を満たすなら、両方の線が
    載っている。続きの線の名前が違う(名前が無い)ときは、終わる線の続きとみる。
    """
    ends = [g for g in groups if sum(g[1].values()) == 1]
    for g in [g for g in ends if pairs.keys() & g[1].keys()]:
        (fi,) = g[1]
        both = sum(load[k] for k, w in pairs.items() if w == pairs[fi])
        for h in groups:
            if h is not g and any(pairs.get(k) == pairs[fi] for k in h[1]) and any(
                    load[k] >= both > 0 for k in h[1] if k not in pairs):
                groups = [x for x in groups if x is not g and x is not h] + [(g[0] | h[0], {**g[1], **h[1]})]
                break
    ends = [g for g in groups if sum(g[1].values()) == 1]
    if all(pairs.keys() & g[1].keys() for g in ends):
        return groups
    if not any(pairs.keys() & g[1].keys() for g in ends):
        return []                    # ほかの線の枝線が着く。どの線の枝かは決まらない
    return [g for g in groups if g not in ends] + [
        (frozenset().union(*(g[0] for g in ends)), {fi: n for g in ends for fi, n in g[1].items()})]


def _resolve_db(db):
    """Accept a GridDatabase instance or a path string; None passes through."""
    if db is None or not isinstance(db, str):
        return db
    from src.db.grid_db import GridDatabase
    return GridDatabase(db)


def _normalize_cuts(cuts):
    """編集の disconnect を切断キー集合へ正規化。

    各 cut = 2端点の座標ペア。受理形:
      [[lat,lon],[lat,lon]] / [(lat,lon),(lat,lon)] / {"a":{lat,lon},"b":{lat,lon}}。
    端点は round(.,5)(built_view と同一精度)・順序非依存(frozenset)で照合する。
    真は物理接続=誤接続(合成橋/誤スナップ/手動誤接続)の除去のみに使う(加算でなく抑制)。
    """
    out = set()
    for c in cuts or ():
        try:
            if isinstance(c, dict):
                a, b = c.get("a"), c.get("b")
                pa = (round(float(a["lat"]), 5), round(float(a["lon"]), 5))
                pb = (round(float(b["lat"]), 5), round(float(b["lon"]), 5))
            else:
                (la1, lo1), (la2, lo2) = c
                pa = (round(float(la1), 5), round(float(lo1), 5))
                pb = (round(float(la2), 5), round(float(lo2), 5))
        except (KeyError, TypeError, ValueError):
            continue
        out.add(frozenset((pa, pb)))
    return out


def _load_cut_file(data_dir, region):
    """data_dir の {region}_cuts.json(切断の永続キュレーション)を読む。

    supplement と対をなす加算専用ファイル(git追跡・来歴つき)。存在しなければ空=
    本番モデルは不変(切断を adopt して初めてファイルが生まれモデルに反映される)。
    各要素 = {"a":{lat,lon}, "b":{lat,lon}, "edit_id":..., "note":...}。
    """
    p = os.path.join(data_dir, f"{region}_cuts.json")
    if not os.path.exists(p):
        return []
    try:
        d = json.load(open(p, encoding="utf-8"))
        return d.get("cuts", d) if isinstance(d, dict) else d
    except (OSError, ValueError):
        return []


_SITE_SUFFIX = ("変電所", "変換所", "開閉所", "発電所", "き電区分所")


def _site_base_name(name) -> str:
    """変電所の名前から、種別の語・空白・字体の違いを取ったもの。"""
    s = unicodedata.normalize("NFKC", str(name or "")).replace("ヶ", "ケ")
    for suffix in _SITE_SUFFIX:
        s = s.replace(suffix, "")
    return "".join(s.split())


def _point_twins(features, near_km=0.15) -> set[int]:
    """OSM が同じ変電所を敷地(多角形)と点の両方で描いているときの、点のほうの番号(介入#75)。

    名前が同じで ``near_km`` 以内にある組だけ。線は敷地のほうに着くので、点を残すと
    線の無い変電所が 1 つ余分にできる(例: 275 kV の東内幸町変電所)。
    """
    sites: dict[str, list] = {}
    points = []
    for i, feat in enumerate(features):
        props = feat.get("properties") or {}
        base = _site_base_name(props.get("name"))
        if not base or props.get("_osm_removed"):
            continue
        lat, lon = _get_centroid(feat)
        if lat is None:
            continue
        if (feat.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon"):
            sites.setdefault(base, []).append((lat, lon))
        else:
            points.append((i, base, lat, lon))
    return {i for i, base, lat, lon in points
            if any(_haversine_km(lat, lon, *p) <= near_km for p in sites.get(base, ()))}


def _site_parts(features) -> dict:
    """1 つの変電所が 2 つの敷地に分けて描かれているとき、2 つ目の番号 → 残すほうの番号(介入#75)。

    2 つ目の属性 ``part_of`` に、残すほうの番号("w222336827" など)が書いてある。別の変電所のままにすると、
    2 つの敷地をまたぐ短い線 1 本に、変電所の全部の電力が流れる(池上変電所: 275 kV は北の敷地、66 kV の線は
    10 m 南の敷地に着くので、間の 0.1 km の千鳥線が定格の 10 倍になっていた)。
    """
    want = {i: str(p["part_of"]) for i, f in enumerate(features)
            if (p := f.get("properties") or {}).get("part_of")}
    if not want:
        return {}
    by_uid = {}
    for i, f in enumerate(features):
        lat, lon = _get_centroid(f)
        if lat is not None and i not in want:
            by_uid.setdefault(_feature_uid(f.get("properties") or {}, lat, lon), i)
    return {i: by_uid[uid] for i, uid in want.items() if uid in by_uid}


def _bare_site_twins(sites, used, near_km=0.012) -> dict:
    """線が 1 本も着かない変電所のうち、線の着いた変電所の敷地をもう一度描いたもの → 残す変電所(介入#75)。

    ``sites`` は {sid: feature}、``used`` は線の着いた sid の集合。敷地が重なるか ``near_km`` 以内で隣り合い
    (建物と敷地、柵の内と外など)、会社名が食い違わず、鉄道の変電所と電力会社の変電所の組でもないときだけ
    寄せる。名前が違っても、片方に OSM の実名が無ければ同じものとみる。残すと、線の無い変電所が 1 つ
    余分にできて断片に数えられる(例: 154 kV の天王洲変電所の建物、上ノ国変電所の敷地の中の建物)。
    """
    bare = [s for s in sites if s not in used]
    if not bare:
        return {}
    try:
        from shapely.affinity import scale
        from shapely.geometry import shape
        from shapely.strtree import STRtree
    except ImportError:
        return {}

    def own_name(p):
        return "" if p.get("_name_source") == "geocoded" else _site_base_name(p.get("name"))

    def km(geom, lat):
        """度の図形を、その緯度での km に直す。"""
        return scale(geom, math.cos(math.radians(lat)) * 111.32, 110.95, origin=(0, 0))

    keepers = [s for s in sites if s in used]
    shapes = [shape(sites[s]["geometry"]) for s in keepers]
    tree = STRtree(shapes)
    out = {}
    for s in bare:
        p, g = sites[s]["properties"], shape(sites[s]["geometry"])
        lat = _get_centroid(sites[s])[0]
        best = None
        for j in tree.query(g.buffer(near_km / 80.0)):
            q = sites[keepers[int(j)]]["properties"]
            if (p.get("substation") == "traction") != (q.get("substation") == "traction"):
                continue
            if p.get("operator") and q.get("operator") and p["operator"] != q["operator"]:
                continue
            a, b = own_name(p), own_name(q)
            if a and b and a != b:
                continue
            d = km(g, lat).distance(km(shapes[int(j)], lat))
            if d <= near_km and (best is None or (d, keepers[int(j)]) < best):
                best = (d, keepers[int(j)])
        if best:
            out[s] = best[1]
    return out


def _agreed_classes(touch) -> tuple[set, str]:
    """級の分からない線が触れている相手の級から、その線でありうる級を決める(介入#86)。

    touch: [(相手の級の集合, 端で触れているか)]。相手は、同じ頂点を通る級の分かる線か、着いている変電所。
    線は両端とも同じ級の設備につながるので、全部の相手に共通する級を採る。共通する級が無ければ、途中どうしで
    触れている所(OSM では、交差や並走でも頂点を共有する)を除き、端で触れている相手だけで見る。
    戻り値は (級の集合, 決め方)。集合が空なら、どの級とみても相手のどれかと食い違う。
    """
    both = set.intersection(*(set(c) for c, _ in touch)) if touch else set()
    if both:
        return both, "all"
    ends = [set(c) for c, end in touch if end]
    both = set.intersection(*ends) if ends else set()
    return (both, "ends") if both else (set(), "none")


def _feature_uid(props: dict, lat: float, lon: float) -> str:
    """元の地物の番号。地域の抜き出しが違っても同じ(src.db.geojson_sync.feature_key_for と同じ形)。"""
    if props.get("osm_id"):
        return f"{(props.get('osm_type') or 'way')[0]}{props['osm_id']}"
    return props.get("agj_id") or f"p:{lat:.5f},{lon:.5f}"


def build_network_snapped(region, snap_km=1.5, vertex_prec=4, keep_stubs=True,
                          polygon_bind=True, poly_edge_km=0.15,
                          fallback_snap_km=0.4, fallback_endpoint_km=0.6,
                          tip_joint_km=0.12, leadin_km=1.5, name_bind_km=5.0,
                          line_centric_coords=True,
                          min_voltage_kv=22.0, return_geom=False, data_dir=None,
                          multi_voltage=True, endpoint_snap_km=2.5,
                          propagate_voltage=True, db=None, tap_snap_km=0.12,
                          expand_mixed_voltage=True, drop_busbar_bay=False,
                          mixed_voltage_circuits_by_name=True,
                          group_substations=False, group_km=1.0,
                          join_untagged_tips=False, cuts=None,
                          shared_end_strict=None, keep_alt_routes=None,
                          leadin_rules=None):
    """Build a GridNetwork via vertex-graph + tolerance snapping.

    Args:
        region: region key.
        data_dir: directory holding ``{region}_*.geojson`` (defaults to the
            repo ``data/`` — injectable for tests).
        snap_km: bind a line vertex to a substation within this radius (km).
        vertex_prec: decimal places to merge near-coincident vertices
            (4 ~= 11 m). Lines sharing a coordinate within this precision
            are treated as electrically connected.
        keep_stubs: keep degree-1 dangling junction buses if True.
        min_voltage_kv: skip line features with a KNOWN voltage below this
            (non-transmission distribution/industrial mistags, e.g. a 2 kV
            OSM line). Lines with unknown voltage (0) are kept so legitimate
            unlabelled transmission is not lost.
        endpoint_snap_km: snap radius for a line's TERMINAL vertices.
            Measured on real data (2026-06-10): 6-8% of line endpoints sit
            1.5-2.5 km from their substation (digitisation stops at the
            yard fence) — kansai +506, tokyo +1,340 endpoints recovered at
            2.5 km. Interior vertices keep the tighter ``snap_km`` so
            corridors passing near a substation are not falsely fused.
            Both radii apply only when ``polygon_bind`` is off (or as the
            legacy path when shapely is unavailable).
        polygon_bind: OSM-faithful binding (owner directive 2026-06-12
            「まずはOSMにちゃんと忠実に系統作ってほしい」): a vertex binds to a
            substation when it lies INSIDE the substation's OSM polygon or
            within ``poly_edge_km`` of its boundary — the criterion the map
            itself draws. The blind centroid radius was the measured source
            of BOTH false binds (3,365 tokyo lines attached to substations
            their path never approaches within 1 km) and big-yard misses
            (北総 275 kV left with deg=1): it survives only as a small
            fallback (``fallback_snap_km`` interior /
            ``fallback_endpoint_km`` terminal) for point-mapped
            substations and polygon gaps.
            Measured A/B with tip_joint_km=0.12 + leadin_km=1.5 (tokyo,
            ledger 84): implicit wrong-binds 3,365 -> 0, trunk rho
            .615 -> .647, 154 kV rho .095 -> .215, 66 kV in-band.
            DEFAULT ON since ledger 85: the west-island AC loss that
            first blocked adoption was the prune ladder stopping at 20
            degrees (the de-fused island carries longer honest radials),
            cured by the 12-degree rung — not the short joint edges
            (floor A/B: bit-identical vmin with and without).
        tip_joint_km: join a degree-1 junction TIP to the nearest node of
            the SAME class within this distance (node-to-node complement
            of ``tap_snap_km``'s node-to-segment join). Owner directive:
            「物理的に明らかにそこには線が存在するのを繋げばいいだけ」 — a tip
            metres from another node is the same pole; parallel corridors
            are untouched because only dead-end tips qualify and the class
            guard blocks cross-voltage fusion.
        propagate_voltage: infer the class of voltage-untagged features
            from the corridor they continue: when ALL the known classes
            seen at a feature's vertices agree on exactly one class, the
            feature adopts it (iterated, so the inference walks through
            chains of untagged segments). This is the hokuriku case
            study's root cause — its main 154 kV corridor is 23%
            untagged, which severed the backbone cut and forced an
            11.1% synthetic-line rate. Ambiguous vertices (two classes
            present) are left unknown; inferred branches carry
            ``kv=prop`` provenance, tagged ones ``kv=tag``.
        multi_voltage: model substations as one bus PER voltage class with
            explicit intra-substation transformer stubs (the real busbar
            structure), instead of one bus at the substation's tagged
            voltage. The single-bus form made ``insert_transformers``
            swallow every cross-voltage *line* into a transformer —
            discarding the line's impedance and creating the pathological
            voltage ratios behind the west-island AC failures. Junctions
            are also keyed by voltage class, so two lines of different
            known classes crossing at a shared tower coordinate are no
            longer fused into a false electrical connection (~1% of
            vertices); unknown-voltage lines join the highest known class
            present at the coordinate (their usual continuation).

        db: a ``GridDatabase`` instance or path (e.g. ``data/grid.db``).
            When given, the three layers are composed IN MEMORY from the
            unified database (raw ⟕ enrichments effective view) instead of
            reading ``data/*.geojson`` — the whole power-flow pipeline then
            reproduces from ``ajgrid db ingest`` alone (VISION step 5).
            Round-trip equivalence with the file path is regression-tested.

    Returns:
        GridNetwork with real substations + synthetic junction buses + branches
        tracing real OSM line geometry. Returns None if data missing.
    """
    data_dir = data_dir or DATA_DIR
    db = _resolve_db(db)
    if shared_end_strict is None:
        shared_end_strict = os.environ.get("AGJ_SHARED_END_RULE") != "legacy"
    if keep_alt_routes is None:
        keep_alt_routes = os.environ.get("AGJ_ALT_ROUTES") != "merge"
    if leadin_rules is None:
        leadin_rules = os.environ.get("AGJ_LEADIN") or "tips"
    strict_leadin = leadin_rules != "legacy"      # 推測の引込を、裏付けの多い範囲に絞る(介入#77)
    guess_leadins = leadin_rules != "tips"        # 裏付けが半分ほどの 2 つ(通る線からの引込・線名の結び)も網に入れるか
    route_sections = line_media.cable_sections(os.path.join(data_dir, line_media.SECTIONS_FILE))
    conductors = ({} if os.environ.get("AGJ_CONDUCTORS") == "tag"
                  else line_media.conductor_table(os.path.join(data_dir, line_media.CONDUCTORS_FILE)))
    listed_voltage_only = os.environ.get("AGJ_LISTED_VOLTAGE") != "off"
    site_class_rule = os.environ.get("AGJ_SITE_CLASS") != "off"
    pass_by_rule = os.environ.get("AGJ_PASS_BY") != "off"
    unknown_rule = os.environ.get("AGJ_UNKNOWN_BRIDGE") != "legacy"     # 級の分からない線(介入#86)
    drop_idle_buses = os.environ.get("AGJ_NO_TRANSFORMER") != "off"     # 線の無い母線を作らない(介入#87)
    circuit_rule = os.environ.get("AGJ_CIRCUIT_RULE") != "legacy"       # 併架の分け方と、つないだ線の回線数(介入#85)
    loop_rule = os.environ.get("AGJ_LOOP_CIRCUITS") != "sum"            # 出て戻る線の回線数を 2 回足さない(介入#85)
    disclosed_circuits = os.environ.get("AGJ_DISCLOSED_CIRCUITS") != "off"   # 公表の表から入れた回線数(介入#85)
    crossing_rule = os.environ.get("AGJ_CROSSINGS") != "join"           # 鉄塔を共用するだけの線をつながない(介入#94)
    by_lines = crossing_rule and multi_voltage and os.environ.get("AGJ_SHARED_WAYS") != "join"   # 1 本に描いた 2 本の線を分ける
    # 切断キー(端点ペア round5)を早期に計算。**セグメント単位**(線の隣接点間)で適用するので、
    # 「点と点の間の1区間だけ」を消す(長距離の始点-終点をまるごと消さない)=オーナー要件。
    # 同じキーは post-build でも照合し、端点が変電所/junctionの場合は枝ごと除去(両対応)。
    cutset = _normalize_cuts(list(cuts or []) + _load_cut_file(data_dir, region))
    n_seg_cut = [0]   # セグメント切断のカウンタ(list でクロージャから可変)

    def _is_cut_segment(c0, c1):
        if not cutset:
            return False
        k = frozenset(((round(c0[0], 5), round(c0[1], 5)),
                       (round(c1[0], 5), round(c1[1], 5))))
        if k in cutset:
            n_seg_cut[0] += 1
            return True
        return False

    idle: list = []     # 介入#80: 電気が流れていないので外した設備 (layer, 元の番号, 名前, 理由)

    def _idle(layer, feat):
        props = feat.get("properties") or {}
        why = _out_of_service(props)
        if why:
            idle.append((layer, props.get("osm_id"), props.get("name"), why))
        return why

    def _layer(layer):
        if db is not None:
            from src.db.geojson_sync import export_geojson
            try:
                fc = export_geojson(db, region, layer)
            except Exception:
                return None
            fc = fc if fc.get("features") else fc
        else:
            path = os.path.join(data_dir, f"{region}_{layer}.geojson")
            if not os.path.exists(path):
                return None
            with open(path, encoding="utf-8") as f:
                fc = json.load(f)
        # Additive supplement (I3, ledger 96): ways the original extracts
        # missed — fetched from Overpass around isolated-fragment tips
        # (real trunk lines like 佐久間東幹線/東千葉房総線 were absent).
        # Tracked curated files with provenance; never mutates the base
        # extract (the data covenant forbids destructive regeneration).
        spath = os.path.join(data_dir, f"{region}_{layer}_supplement.geojson")
        if fc is not None and os.path.exists(spath):
            try:
                with open(spath, encoding="utf-8") as f:
                    sup = json.load(f)
                feats = sup.get("features") or []
                if feats:
                    fc = {"type": "FeatureCollection",
                          "features": list(fc.get("features", [])) + feats}
            except Exception:   # noqa: BLE001 — supplement is best-effort
                pass
        if layer == "lines" and fc is not None:
            feats = fc["features"]
            if _service_state_enabled():
                # 休止・廃止・建設中の線は網に入れない(介入#80)
                feats = [f for f in feats if not _idle("lines", f)]
            # 途中で別の線に変わる way は、区間ごとの電圧で分ける(介入#74)
            feats = _split_sections(feats)
            # 同じ鉄塔に並ぶ 2 本の線を 1 本に描いた way は、線ごとに分ける(介入#94)
            if by_lines:
                feats = [f if part is f["properties"] else {**f, "properties": part}
                         for f in feats for part in _lines_on_way(f["properties"])]
            # 両端だけをつなぐ線の道筋は、網の点にしない(介入#91)
            feats = [line_media.as_ends(f) for f in feats]
            feats += line_media.candidate_lines(os.path.join(data_dir, line_media.CANDIDATES_FILE), region)
            fc = {"type": "FeatureCollection", "features": feats}
        return fc

    freq = REGION_FREQ.get(region, 50)
    net = GridNetwork(region=region, frequency_hz=freq)

    subs_data = _layer("substations")
    if not subs_data:
        return None

    # どの線・変電所がこの同期系のものか(介入#66・#67)。変電所は着いている線も見るので先に線を決める
    lines_data = _layer("lines")
    membership = _membership_enabled(region)
    line_keep, sub_member = None, None
    if membership:
        line_feats = lines_data["features"] if lines_data else []
        line_keep = _line_membership(line_feats, _get_line_coords, freq, region)
        sub_member = _SubstationMembership(line_feats, _get_line_coords, line_keep, freq, region)

    sub_coords = []   # (lat, lon, sub_id)
    sub_info = {}     # sub_id -> dict(name, lat, lon, own_cls)
    sub_feat = {}     # sub_id -> 元の地物(敷地の双子を見つけるため。介入#75)
    sub_polys = []    # (geometry dict, sub_id) for polygon-first binding
    sub_poly_rank = []  # 介入#53: 敷地が重なるときの優先(sub_polys と同じ並び)

    # group_substations (P1, owner 2026-06-14「沼津型」): OSMが1変電所を電圧別/
    # 分割ポリゴンで表す(沼津=66kV+77kVの2ポリゴン)と、線が別sidへ分散束縛され
    # 構内が島化する。同名(変電所等の接尾辞除去)かつ group_km 内のポリゴンを1つの
    # canonical sid に統合 → 全ての引込線が同一変電所の電圧別busへ集まり、母線(変圧器
    # スタブ経由)で繋がる。物理: 同名近接の電圧別ヤードは同一変電所=捏造でない。
    _gcanon: dict = {}
    if group_substations:
        import unicodedata as _udg

        def _gname(s):
            s = _udg.normalize("NFKC", str(s or "")).replace("ヶ", "ケ")
            for suf in ("変電所", "変換所", "開閉所", "発電所", "き電区分所",
                        "変電区分所", "電所"):
                s = s.replace(suf, "")
            return "".join(s.split())

    twins, part_sid = set(), {}
    if os.environ.get("AJG_SUBSTATION_COPIES") != "0":
        twins = _point_twins(subs_data["features"])
        part_sid = {i: f"{region}_sub_{j}" for i, j in _site_parts(subs_data["features"]).items()}
    # 2 つ目の敷地(part_of)は、残すほうを読んだあとに読む
    for i, feat in sorted(enumerate(subs_data["features"]), key=lambda t: t[0] in part_sid):
        lat, lon = _get_centroid(feat)
        if lat is None or i in twins:
            continue
        props = feat["properties"]
        if props.get("_osm_removed"):
            continue   # OSM で消えた変電所(番号の並びを守るために席だけ残してある)
        if _service_state_enabled() and _idle("substations", feat):
            continue   # 廃止・建設中の変電所(介入#80)
        if (not sub_member.keep(props, (lat, lon), _outline(feat)) if membership
                else _freq_excluded(props, freq)):
            continue   # not part of this synchronous network
        sid = f"{region}_sub_{i}"
        if part_sid.get(i) in sub_info:
            sid = part_sid[i]
        elif group_substations:
            gn = _gname(props.get("name"))
            if gn:
                prev = _gcanon.get(gn)
                if prev and (((prev[1] - lat) ** 2 + (prev[2] - lon) ** 2) ** 0.5
                             * 111.0 <= group_km):
                    sid = prev[0]            # 既存の同名近接ヤードへ統合
                else:
                    _gcanon[gn] = (sid, lat, lon)
        site_kv = _site_voltage(props)
        vkv = _parse_voltage_kv(site_kv)
        # A spurious sub-transmission tag (e.g. 2 kV) on a substation that
        # actually sits on a 66+ kV line creates a huge per-unit mismatch.
        # Treat known-low voltages as unknown (0) so fix_zero_voltages infers
        # the real level from the connected transmission lines.
        if 0 < vkv < min_voltage_kv:
            vkv = 0.0
        if sid not in sub_info:   # 統合時は最初のヤードの coord/own_cls を温存
            sub_feat[sid] = feat
            # 出典透過(Phase 1-B): GeoJSON の _src:/_srcurl: マーカーを
            # {field: {src, url}} に畳んで持ち回る。built_view がノードに
            # 載せ、docs/data/built(all.json) まで出典が届く。
            prov = {}
            for pk, pv in props.items():
                if not (isinstance(pv, str) and pv):
                    continue
                if pk.startswith("_src:"):
                    prov.setdefault(pk[5:], {})["src"] = pv
                elif pk.startswith("_srcurl:"):
                    prov.setdefault(pk[8:], {})["url"] = pv
            sub_info[sid] = {"name": props.get("name") or sid, "lat": lat,
                             "lon": lon, "own_cls": _clean_voltage(vkv),
                             "prov": prov or None, "uid": _feature_uid(props, lat, lon),
                             "plants": set(_plant_site_list(props)),      # 発電所の構内の変電所(介入#83)
                             "no_xfmr": _no_transformer(props),           # 変圧器の無い敷地(介入#87)
                             "kind": _site_kind(props),                   # 需要の無い敷地(介入#82)・需要家(#93)
                             "small": props.get("substation") == "minor_distribution",
                             "tag_cls": _parse_voltage_classes(site_kv)}
            if listed_voltage_only:
                # 公表資料に載っている変電所は、着く線の級が分かっている(介入#73)。
                # 補足で足した変電所は voltage が公表の一覧そのもの。listed_voltage は、一覧の電圧と
                # 公表の接続の表に出てくる級の和
                if props.get("listed_voltage") or props.get("supplement_source") == "utility_disclosure":
                    sub_info[sid]["listed"] = (_parse_voltage_classes(props.get("listed_voltage"))
                                               | _parse_voltage_classes(props.get("voltage")))
            sub_coords.append((lat, lon, sid))
        else:
            sub_info[sid]["no_xfmr"] &= _no_transformer(props)
            sub_info[sid]["plants"] |= set(_plant_site_list(props))
            sub_info[sid]["kind"] = _merge_kind(sub_info[sid]["kind"], _site_kind(props))
        if polygon_bind and feat.get("geometry", {}).get("type") in (
                "Polygon", "MultiPolygon"):
            sub_polys.append((feat["geometry"], sid))   # 各ポリゴン→同一sidで束縛
            sub_poly_rank.append(_nested_site_rank(props))

    index = _SubIndex(sub_coords)
    uid_sid = {si["uid"]: sid for sid, si in sub_info.items()}
    way_passes: dict = {}   # 線の番号 → 通り過ぎるだけの変電所(介入#81)

    def _pass_by(props):
        """その線が通り過ぎるだけの変電所。公表の表で、その線の行き先に入っていない変電所の番号が
        ``passes_by``(「;」区切り)に書いてある。敷地の中や脇を通っていても、線は着けない(介入#81)。
        2 つの級の線が載っている地物で、片方だけが通り過ぎるときは「番号@154」のように級を付ける。"""
        raw = props.get("passes_by") if pass_by_rule else None
        out = set()
        for item in str(raw).split(";") if raw else ():
            uid, _, cls = item.partition("@")
            if uid in uid_sid:
                out.add((uid_sid[uid], float(cls) if cls else None))
        return frozenset(out)

    def _is_passed(passes, sid, kv):
        """passes(_pass_by の戻り値)の線が、級 kv でその変電所を通り過ぎるだけか。"""
        return bool(passes) and ((sid, None) in passes or (sid, float(kv)) in passes)

    def _tip_passes(nid):
        """行き止まりの点に来ている線が、通り過ぎるだけの変電所。"""
        if not way_passes:
            return frozenset()
        return frozenset().union(*(way_passes.get(w, frozenset())
                                   for e in adj[nid].values() for w in e.get("ways", ())))

    def _tip_circuits(nid):
        """行き止まりの点に来ている線の回線数。端から先の推測のつなぎは同じ線の続きなので、回線数も同じにする(介入#85)。"""
        if not circuit_rule:
            return 1
        return max((int(e.get("parallel", 1)) for e in adj[nid].values()), default=1)

    def _tip_lines(nid):
        """行き止まりの点に来ている線の {番号: 回線数}。端から先の推測のつなぎは同じ線の続き(_side_by_side)。"""
        out = {}
        for e in adj[nid].values():
            out = _union_max(out, e["each"])
        return out

    site_cls: dict = {}     # 公表の一覧に無い変電所 → そこに着く級(介入#78。線を読んでから決める)
    passed_only: set = set()    # そのうち、級の手がかりが「そばを通る線」しか無いもの(介入#77)

    def _known_classes(sid):
        """その変電所に着く線の級。公表の電圧(介入#73)、無ければ終わる線と OSM のタグから決めた級(介入#78)。"""
        return sub_info[sid].get("listed") or site_cls.get(sid)

    def _other_class(sid, kv):
        """級 kv の線が、その変電所には着かず、そばを通るだけだと分かっているか。"""
        known = _known_classes(sid)
        return bool(known) and kv > 0 and all(abs(kv - c) > 1 for c in known)

    # OSM-faithful polygon binding (see docstring). shapely is an optional
    # path: without it the legacy centroid radii apply unchanged.
    poly_tree = poly_geoms = poly_sids = None
    poly_sid_set: set = set()
    if polygon_bind and sub_polys:
        try:
            from shapely.geometry import box as _box
            from shapely.geometry import Point as _Pt
            from shapely.geometry import shape as _shape
            from shapely.strtree import STRtree as _STR
            poly_geoms = [_shape(g) for g, _ in sub_polys]
            poly_rank = sub_poly_rank
            poly_sids = [sid for _, sid in sub_polys]
            poly_sid_set = set(poly_sids)
            poly_tree = _STR(poly_geoms)
        except Exception:   # noqa: BLE001 — fail soft to the legacy radii
            poly_tree = None

    _DEG_KM = 102.0   # rough deg->km at Japanese latitudes (edge distances)
    _bind_cache = {}

    def _poly_pick(lat, lon, reach, reject=None):
        """reach(km)以内の変電所の多角形を 1 つ選ぶ。(sid, 距離 km) か (None, reach)。

        reject(sid) が真の変電所は選ばない(公表の電圧に無い級の線など。介入#73)。

        STRtree.query は候補を木の中の順で返し、その順は OS や shapely/GEOS の版で変わる
        (2026-10-24: 東京の同じ形の多角形 2 つ(基底と補足の重複)のどちらを選ぶかが macOS と
        Linux で違い、CI で正典が一致しなかった)。順に依らない決め方にする:
        距離(覆っていれば 0)→ 介入#53 の優先(覆う多角形どうしで、研究所・電力所などの施設と住所から作った
        名前を後回し)→ 面積の大きいほう → 多角形の番号の小さいほう。
        覆う多角形が重なるとき(全国で約 200 点。例: 南福光連系所の中の南福光変電所)、木の順では
        ほとんど外側の大きい敷地が先に出ていた。正典の振る舞いを変えないよう外側を選ぶ
        (内側を選ぶと #32 の BTB の分割が前提とするバスなどが変わる。どちらが正しいかは別の問題として
        docs/reports/canon_reproducibility_2026-10-24.md に記録)
        """
        eps = reach / _DEG_KM
        pt = _Pt(lon, lat)
        best = None
        for pi in sorted(int(i) for i in poly_tree.query(
                _box(lon - eps, lat - eps, lon + eps, lat + eps))):
            g = poly_geoms[pi]
            d = 0.0 if g.covers(pt) else g.distance(pt) * _DEG_KM
            if d < reach and not (reject and reject(poly_sids[pi])):
                key = (d, *poly_rank[pi], -g.area, pi)
                if best is None or key < best:
                    best = key
        return (poly_sids[best[-1]], best[0]) if best else (None, reach)

    polys_of: dict = defaultdict(list)       # sid -> 敷地の形
    for g, sid in zip(poly_geoms or (), poly_sids or ()):
        polys_of[sid].append(g)

    def _site_km(lat, lon, sid):
        """変電所までの距離(km)。敷地の形があれば敷地から、無ければ点から。"""
        if sid in polys_of:
            pt = _Pt(lon, lat)
            return min(0.0 if g.covers(pt) else g.distance(pt) * _DEG_KM for g in polys_of[sid])
        return _haversine_km(lat, lon, sub_info[sid]["lat"], sub_info[sid]["lon"])

    def _passed_is_nearer(lat, lon, passes, kv, sid):
        """線が通り過ぎるだけの変電所のほうが、選んだ変電所 sid より近いか。

        近ければ、その点は sid へ引き込む根拠にならない。豊島変電所の脇で終わる線を豊島に着けないと決めると、
        0.6 km 先の地下鉄の変電所に着いてしまっていた(介入#81)。
        """
        near = [p for p, _ in passes if _is_passed(passes, p, kv)]
        return bool(near) and min(_site_km(lat, lon, p) for p in near) < _site_km(lat, lon, sid)

    # Name-evidence binding (ledger 91): OSM line names of the form
    # 「X変電所~Y変電所線」 ASSERT the connection. In sparse-mapped terrain
    # (Izu measured: ways stop 1.1-2.3 km short of the named yards) the
    # geometry alone misses what the mapper stated — the old blind radius
    # caught these by accident, the polygon binding lost them and the
    # west-Izu chain sagged 0.89 -> 0.67. An UNBOUND terminal binds to a
    # name-claimed substation when it is within ``name_bind_km``
    # (exact normalized name match only — no substring guessing).
    name_index: dict = {}
    if polygon_bind and name_bind_km:
        import unicodedata as _ud

        def _nname(s):
            s = _ud.normalize("NFKC", str(s or ""))
            s = s.replace("ヶ", "ケ")
            for suf in ("変電所", "変換所", "開閉所", "発電所"):
                s = s.replace(suf, "")
            return "".join(s.split())

        for sid_, si_ in sub_info.items():
            nm_ = _nname(si_["name"])
            if nm_:
                name_index.setdefault(nm_, []).append(sid_)

        _claim_cache: dict = {}

        def _name_claims(osm_name):
            """Feature name -> substation ids it textually asserts."""
            if not osm_name:
                return ()
            if osm_name in _claim_cache:
                return _claim_cache[osm_name]
            sids: list = []
            for part in str(osm_name).replace(";", "/").split("/"):
                stem = part.strip()
                if stem.endswith("線"):
                    stem = stem[:-1]
                for tok in (stem.replace("〜", "~").replace("～", "~")
                            .split("~")):
                    nm_ = _nname(tok)
                    if len(nm_) >= 2:
                        sids.extend(name_index.get(nm_, ()))
            out = tuple(dict.fromkeys(sids))
            _claim_cache[osm_name] = out
            return out
    else:
        def _name_claims(osm_name):   # noqa: ARG001
            return ()

    def _bind_vertex(lat, lon, terminal, kv=0, passes=frozenset()):
        """Vertex -> substation binding: polygon first, small radius after."""
        def other_class(sid):
            # その変電所に無い級の線は、そばを通るだけ(66 kV の変電所の脇の 154 kV など。介入#73・#78)。
            # 公表の表で通り過ぎると分かっている線も着けない(介入#81)
            return _is_passed(passes, sid, kv) or _other_class(sid, kv)

        if poly_tree is None:
            radius = endpoint_snap_km if terminal else snap_km
            sid, _ = index.nearest(lat, lon, max(radius, snap_km), other_class)
            return sid
        key = (round(lat, 6), round(lon, 6), bool(terminal), kv, passes)
        if key in _bind_cache:
            return _bind_cache[key]
        # interior vertices: strict edge band (passing corridors must not
        # fuse). TERMINAL vertices: the line STOPS here — a tip within
        # fallback_endpoint_km of the yard fence is the lead-in OSM left
        # undrawn (poles end at the gantry), so the wider band applies to
        # the POLYGON distance, not the centroid (big yards: fence 0.3 km
        # away can be >0.8 km from the centroid — the gap that re-broke
        # the 438 substations in the first polygon-only A/B).
        reach = fallback_endpoint_km if terminal else poly_edge_km
        best_sid, best_d = _poly_pick(lat, lon, reach, other_class)
        if best_sid is None:
            radius = fallback_endpoint_km if terminal else fallback_snap_km
            # 中心からの距離で着けるのは、敷地の形が無い(点だけの)変電所のための決まり。敷地が分かっていれば、
            # 敷地から poly_edge_km より遠い途中の頂点は通り過ぎているだけとみる(介入#77)
            # 点だけの変電所でも、級の手がかりがそばを通る線しか無ければ、110 kV を超える線と、
            # 推測の引込の上限(LEADIN_TAP_KM)より遠い線には着けない
            passing = strict_leadin and not terminal
            best_sid, _ = index.nearest(
                lat, lon, radius,
                lambda sid: other_class(sid) or (passing and (
                    sid in poly_sid_set or (sid in passed_only and (
                        kv > LEADIN_TAP_MAX_KV or _site_km(lat, lon, sid) > LEADIN_TAP_KM)))))
        if best_sid is not None and _passed_is_nearer(lat, lon, passes, kv, best_sid):
            best_sid = None
        _bind_cache[key] = best_sid
        return best_sid

    def _site_classes(feats, use):
        """公表の一覧に無い変電所 → 着く級の集合。

        - 電圧タグがある: タグの級と、敷地の中で終わる線の級
        - 電圧タグが無い: 敷地のそばで終わる線の級。終わる線が無ければ、そばを通る線のうち最も低い級
          (大きい需要家・鉄道の変電所は、幹線ではなく低いほうの線から受ける)
        """
        def pick(lat, lon, poly_reach, point_reach):
            sid, d = _poly_pick(lat, lon, poly_reach)
            return (sid, d) if sid is not None else index.nearest(lat, lon, point_reach)

        ends: dict = defaultdict(dict)       # sid -> {級: 終わる端から敷地までの距離}
        verts: dict = defaultdict(set)       # 0.01 度のます -> {(lat, lon, 級)}
        for feat in feats:
            coords, kv, vclasses = feat[0], feat[1], feat[8]
            if kv <= 0:
                continue
            last = len(coords) - 1
            for vi, (lat, lon) in enumerate(coords):
                rc = (round(lat, vertex_prec), round(lon, vertex_prec))
                for c in (vclasses if len(vclasses) > 1 else (kv,)):
                    verts[(round(lat, 2), round(lon, 2))].add((lat, lon, c))
                if vi not in (0, last) or len(vclasses) > 1:
                    continue
                if feat[-1]:
                    # 根拠つきで足した線は、敷地の中で終わっているときだけ数える(何本集まっていてもよい)
                    sid, d = pick(lat, lon, SITE_END_TAGGED_KM, SITE_END_TAGGED_KM)
                elif use[rc] > 1:
                    continue
                else:
                    sid, d = pick(lat, lon, fallback_endpoint_km, fallback_endpoint_km)
                if sid is not None and not _is_passed(feat[-4], sid, kv) and not sub_info[sid].get("listed"):
                    ends[sid][kv] = min(d, ends[sid].get(kv, 9.0))
        out = {}
        for sid, si in sub_info.items():
            if si.get("listed"):
                continue
            tag, end = si["tag_cls"], ends.get(sid, {})
            if tag:
                out[sid] = set(tag) | {c for c, d in end.items() if d <= SITE_END_TAGGED_KM}
            elif end:
                out[sid] = {c for c, d in end.items() if d <= SITE_END_KM} or set(end)
            else:
                ci, cj = round(si["lat"], 2), round(si["lon"], 2)
                near = {c for di in (-.01, 0, .01) for dj in (-.01, 0, .01)
                        for lat, lon, c in verts.get((round(ci + di, 2), round(cj + dj, 2)), ())
                        if pick(lat, lon, poly_edge_km, fallback_snap_km)[0] == sid}
                if near:
                    out[sid] = {min(near)}
                    passed_only.add(sid)
        return out

    def _bind_exact(lat, lon, kv, passes=frozenset()):
        """根拠つきで足した線(supplement_source が _EXACT_SOURCES)の頂点 → 変電所。

        足すときに端を変電所の点か敷地の中に置いてあるので、近くの別の変電所へは寄せない。
        その変電所に無い級の線は、敷地の中を通っていても着けない(介入#73・#78)。
        """
        def other_class(sid):
            return _is_passed(passes, sid, kv) or _other_class(sid, kv)

        sid, _ = index.nearest(lat, lon, 0.005, other_class)
        if sid is None and poly_tree is not None:
            sid, _ = _poly_pick(lat, lon, 0.005, other_class)
        return sid

    def _vertex_site(coords, vi, kv, exact, passes):
        """線の vi 番目の頂点が着く変電所(無ければ None)。

        polygon-first binding; terminals keep a wider fallback. 端が別の線の頂点に着いているとき
        (T 分岐、way の継ぎ目)は行き止まりではないので、600 m 先の変電所へは寄せない(介入#70)。
        """
        lat, lon = coords[vi]
        rc = (round(lat, vertex_prec), round(lon, vertex_prec))
        # OSM の線の頂点に着けてある所は、その線と同じ決め方にする(別々に決めると、
        # 同じ点なのに片方だけ変電所に着いて切れる)
        if exact and rc not in coord_osm:
            return _bind_exact(lat, lon, kv, passes)
        terminal = vi in (0, len(coords) - 1) and not (shared_end_strict and coord_use[rc] > 1)
        return _bind_vertex(lat, lon, terminal, kv, passes)

    unknown_lines: list = []     # 介入#86: 級の分からない線の塊と、その級をどう決めたか(点検用)
    crossings: list = []         # 介入#94: 鉄塔を共用しているだけの線を分けた点(点検用)

    def _settle_unknown(feats, known_at):
        """級の分からない線(電圧のタグも、公表の線から付けた級も無い線)の級を、塊ごとに決める(介入#86)。

        変電所の外の頂点でつながる線を 1 つの塊とし、触れている線と着いている変電所の級をくらべる。
        - 共通する級が 1 つ: その級の線とみる(feats を書き換える)
        - 2 つ以上: 級は分からないまま、そのうちいちばん高い級の線に着ける
        - 無い: 級の違う系統をつないでしまうので、触れている線には着けない
        戻り値: {feats の番号: (線に着ける級。0 は着けない, 変電所にも着けないか)}
        """
        rc_of = lambda q: (round(q[0], vertex_prec), round(q[1], vertex_prec))      # noqa: E731
        todo = [fi for fi, f in enumerate(feats) if f[1] <= 0 and len(f[8]) < 2 and fi not in loose]
        root = {fi: fi for fi in todo}

        def find(x):
            while root[x] != x:
                root[x] = root[root[x]]
                x = root[x]
            return x

        tips = {rc_of(f[0][k]) for f in feats if f[1] > 0 for k in (0, -1)}
        first: dict = {}                       # 変電所の外の頂点 -> そこを通る最初の線
        touch: dict = defaultdict(dict)        # 線 -> {頂点: 端で触れているか}
        sites: dict = defaultdict(dict)        # 線 -> {変電所: 端で着いているか}
        for fi in todo:
            coords, passes, exact = feats[fi][0], feats[fi][-4], feats[fi][-1]
            for vi, q in enumerate(coords):
                end, rc = vi in (0, len(coords) - 1), rc_of(q)
                sid = _vertex_site(coords, vi, 0, exact, passes)
                if sid is not None:
                    sites[fi][sid] = sites[fi].get(sid, False) or end
                    continue
                root[find(fi)] = find(first.setdefault(rc, fi))
                if known_at.get(rc):
                    touch[fi][rc] = touch[fi].get(rc, False) or end or rc in tips
        groups = defaultdict(list)
        for fi in todo:
            groups[find(fi)].append(fi)
        out = {}
        for members in groups.values():
            lines, yards = {}, {}
            for fi in members:
                for rc, end in touch[fi].items():
                    lines[rc] = lines.get(rc, False) or end
                for sid, end in sites[fi].items():
                    if _known_classes(sid):
                        yards[sid] = yards.get(sid, False) or end
            if not lines and len(yards) < 2:
                continue               # くらべる相手が無い
            at_line = [(known_at[rc], end) for rc, end in lines.items()]
            at_yard = [(_known_classes(sid), end) for sid, end in yards.items()]
            cls, how = _agreed_classes(at_line + at_yard)
            if len(cls) == 1:
                for fi in members:
                    feats[fi][1], feats[fi][5] = next(iter(cls)), "prop3"
            elif cls:
                out.update({fi: (max(cls), False) for fi in members})
            else:
                split = len(at_yard) > 1 and not _agreed_classes(at_yard)[0]
                out.update({fi: (0, split) for fi in members})
            unknown_lines.append({
                "ways": sorted(w for fi in members for w in feats[fi][12]), "cls": sorted(cls), "how": how,
                "km": round(sum(_haversine_km(*a, *b) for fi in members
                                for a, b in zip(feats[fi][0], feats[fi][0][1:])), 2),
                "lines": [(*rc, sorted(known_at[rc]), end) for rc, end in sorted(lines.items())],
                "sites": [(sub_info[sid]["name"], sorted(_known_classes(sid)), end)
                          for sid, end in sorted(yards.items())]})
        return out

    node_coord = {}   # final bus id -> (lat, lon)

    # Build the vertex graph. Each edge carries length, voltage, and the real
    # OSM coordinate path (oriented a->b) so the true route survives chain
    # collapse and can be rendered instead of a straight bus-to-bus segment.
    adj = defaultdict(dict)            # node -> neighbor -> {len, kv, path:[(lat,lon)...]}
    jct_coord = {}                     # junction key -> (lat, lon)

    _KV_RANK = {"unk": 0, "prop3": 1, "prop2": 1, "prop": 1, "tag": 2}

    def add_edge(a, b, seg, kv, path, parallel=1, evidence=None, name=None,
                 kv_src="unk", mix=None, tap=False, ways=frozenset(), runs=None, each=None):
        """Insert/merge an undirected edge, accumulating parallel circuits.

        Real grids run 2-4 parallel circuits between the same two nodes. The
        vertex-snap collapses them into a single edge, so ``parallel`` carries
        the circuit multiplicity — restoring the transmission capacity the
        simplification would otherwise lose.

        ``parallel`` is the number of circuits *this call* contributes: the
        way's own circuits/cables tag value (or 1 without evidence), the
        chain's circuit count for a contracted edge. Merging the same node
        pair **sums** the contributions, because distinct ways / geometric
        routes between two nodes are physically parallel circuits. Callers
        must not count the same circuit twice — the segment loop dedups node
        pairs per way (``seen_pairs``) so a single way that zig-zags across
        the same pair counts once, not N times.

        ``evidence`` records the strongest circuit-count source seen
        (:data:`_EV_RANK`, None=geometric) for provenance reporting.
        ``ways`` は、この枝のもとになった線の地物の番号(縮約・足し合わせで和集合になる)。
        ``runs`` は、縮約した線の区間ごとの回線数と長さ(_run_circuits)。
        ``each`` は、線の番号ごとの回線数。同じ線が出て戻る所で 2 回足さないために使う(_side_by_side)。
        ``mix`` は、地中か・導体数・道筋が推定かの内訳(line_media)。渡さなければ推測で寄せた短いつなぎ。
        """
        mix = mix or {(False, 0, None, True): seg}
        each = (each or {}) if loop_rule else {}
        cur = adj[a].get(b)
        if cur is None:
            p = max(int(parallel), 1)  # an edge is at least one circuit
            runs = runs or {(evidence, p): seg}
            adj[a][b] = {"len": seg, "kv": kv, "path": list(path), "parallel": p,
                         "ev": evidence, "name": name, "kv_src": kv_src,
                         "mix": mix, "tap": tap, "ways": ways, "runs": runs, "each": each}
            adj[b][a] = {"len": seg, "kv": kv, "path": list(reversed(path)),
                         "parallel": p, "ev": evidence, "name": name,
                         "kv_src": kv_src, "mix": mix, "tap": tap,
                         "ways": ways, "runs": runs, "each": each}
            return
        if keep_alt_routes and _is_other_route(cur["path"], path, cur["len"], seg):
            # 同じ 2 点を別の道筋で結ぶ線(福島幹線と福島東幹線、新旧の幹線など)。
            # 1 本に足し合わせると片方の線形が消え、長さも短いほうになるので別の枝で残す(介入#68)
            alts = cur.setdefault("alts", [])
            adj[b][a]["alts"] = alts
            for alt in alts:
                if not _is_other_route(alt["path"], path, alt["len"], seg):
                    alt["parallel"] = _side_by_side(alt["parallel"], int(parallel), alt["each"], each)
                    alt["each"] = _union_max(alt["each"], each)
                    alt["kv"] = max(alt["kv"], kv)
                    alt["name"] = _better_name(alt["name"], name)
                    alt["ways"] = alt["ways"] | ways
                    alt["mix"] = line_media.merge_parallel(alt["mix"], mix)
                    return
            alts.append({"len": seg, "kv": kv, "path": list(path), "from": a,
                         "parallel": max(int(parallel), 1), "ev": evidence,
                         "name": name, "kv_src": kv_src, "mix": mix,
                         "tap": tap, "ways": ways, "each": each})
            return
        kv2 = max(cur["kv"], kv)
        par = _side_by_side(cur["parallel"], int(parallel), cur["each"], each)
        both = _union_max(cur["each"], each)
        ev = evidence if _EV_RANK.get(evidence, 0) >= _EV_RANK.get(cur.get("ev"), 0) \
            else cur.get("ev")
        ks = kv_src if _KV_RANK.get(kv_src, 0) >= _KV_RANK.get(cur.get("kv_src"), 0) \
            else cur.get("kv_src", "unk")
        # first real line name wins; the lines drawn as one way keep both names
        nm = (_both_names if by_lines and ways & cur["ways"] else _better_name)(cur.get("name"), name)
        tp = bool(cur.get("tap")) or tap
        wy = cur.get("ways", frozenset()) | ways
        rn = {(ev, par): max(seg, cur["len"])}
        if seg < cur["len"] or cur["len"] <= 0:
            # keep the shorter parallel connection's geometry, highest voltage
            extra = {"alts": cur["alts"]} if cur.get("alts") else {}
            mx = line_media.merge_parallel(mix, cur["mix"])
            adj[a][b] = {"len": seg, "kv": kv2, "path": list(path), "parallel": par,
                         "ev": ev, "name": nm, "kv_src": ks, "mix": mx,
                         "tap": tp, "ways": wy, "runs": rn, "each": both, **extra}
            adj[b][a] = {"len": seg, "kv": kv2, "path": list(reversed(path)),
                         "parallel": par, "ev": ev, "name": nm, "kv_src": ks,
                         "mix": mx, "tap": tp, "ways": wy, "runs": rn, "each": both, **extra}
        else:
            mx = line_media.merge_parallel(cur["mix"], mix)
            for side in (cur, adj[b][a]):
                side["kv"] = kv2
                side["parallel"] = par
                side["ev"] = ev
                side["name"] = nm
                side["kv_src"] = ks
                side["mix"] = mx
                side["tap"] = tp
                side["ways"] = wy
                side["runs"] = rn
                side["each"] = both

    sub_classes = defaultdict(set)   # sub_id -> incident line voltage classes
    bind_pts: dict = {}              # sid -> bound vertex coords (D10)
    ev_props = []   # 回線数の証拠表(単一電圧 way)を作るための素材
    feat_cache = []                  # (coords, cls) parsed once
    coord_use = defaultdict(int)     # rounded coord -> 通る地物の数(端が別の線に着いているか)
    coord_osm = set()                # rounded coord のうち、OSM の線が通る所
    coord_pass = defaultdict(frozenset)   # rounded coord -> そこを通る OSM の線が通り過ぎるだけの変電所(介入#81)
    coord_cls = defaultdict(set)     # rounded coord -> known classes present
    exact_tips = set()      # 公表資料から足した線の端。接続は補足のデータが持つので、推測では引き込まない
    jct_plants: dict = defaultdict(set)   # 分岐点 -> そこが構内の発電所(介入#83)。次数 2 でも縮約しない
    unsettled_jct = set()   # 触れている線に着けないと決めた線の点。あとの段で近くの線や変電所に寄せない(介入#86)
    joined_at: dict = defaultdict(set)    # (feat_cache の番号, 頂点) -> そこで本当につながっている相手の線名(介入#94)
    yard_lines = set()      # 母線・ベイ(頂点を共有すれば、つながっている)
    second_lines = set()    # 1 本の way から分けた 2 本目からの線(_lines_on_way)
    beside: dict = {}       # feat_cache の番号 -> もとの way(番号と両端)。1 本の way から分けた線だけ
    loose: set = set()      # feat_cache の番号。使っている線か確かめられず、網につながない線(介入#86)
    not_mine: dict = defaultdict(set)     # 分岐点 -> 同じ鉄塔・同じ way の、ほかの線の点。線の端を寄せる相手にしない(介入#94)
    if lines_data:

        # Pass A: parse + collect the known classes at each vertex, so an
        # unknown-voltage segment can join the class it most likely
        # continues (deterministic, order-independent).
        for fi, feat in enumerate(lines_data["features"]):
            coords = _get_line_coords(feat)
            if len(coords) < 2:
                continue
            props = feat["properties"]
            if not line_keep[fi] if membership else _freq_excluded(props, freq):
                continue   # not part of this synchronous network (50/60/DC)
            if not disclosed_circuits and props.get("_src:circuits") == "utility_disclosure":
                props = {k: v for k, v in props.items() if k not in ("circuits", "_src:circuits")}
                if props.get("_osm:circuits"):      # 公表の値に直す前の、OSM のタグの値
                    props["circuits"] = props["_osm:circuits"]
            # 母線/ベイは変電所の内部結線(送電回廊ではない)。opt-inで送電線集合から
            # 除外すると、multi_voltageの「電圧別bus+変圧器スタブ」が残り、嶺南のような
            # 大規模変電所が154本の内部線で毛玉化する問題が解ける(オーナー指摘)。
            # 物理: 引込線は変電所ポリゴンに直接束縛されるので接続は母線非依存。
            if drop_busbar_bay and props.get("line") in ("busbar", "bay", "internal"):
                continue
            kv = max(_parse_voltage_kv(props.get("voltage")), 0)
            # Skip non-transmission mistags (known voltage below threshold);
            # keep unknown (0) so unlabelled transmission survives.
            if 0 < kv < min_voltage_kv or kv == _SHINKANSEN_KV:
                continue
            kv = _clean_voltage(kv)  # snap known line voltage to a standard class
            # 混在電圧(154;66 併架)の各クラス。expand時のみ計算(off時は空集合)。
            vclasses = (_parse_voltage_classes(props.get("voltage"))
                        if expand_mixed_voltage else set())
            apart = _unverified(props)      # 使っている線か確かめられない。線は残すが、どこにもつながない(介入#86)
            if apart:
                if not multi_voltage:
                    continue
                kv, vclasses = 0, set()
            circ, circ_src = _parse_circuits(props)
            circ_src = _circuits_basis(props, circ_src)
            osm_name = _marked_name(props)
            is_cab = (props.get("power") == "cable"
                      or props.get("location") == "underground")
            vlist, nlist = _voltage_class_list(props.get("voltage")), _line_name_list(osm_name)
            feat_cache.append([coords, kv, circ, circ_src, osm_name,
                               "tag" if kv > 0 else "unk", is_cab,
                               (line_media.wires_of(props, vlist, nlist, region, conductors),
                                line_media.routes_of(props, coords, route_sections),
                                props.get("geometry_source") in line_media.ESTIMATED), vclasses,
                               vlist,
                               nlist,
                               _circuits_by_class(props),
                               frozenset((_feature_uid(props, *coords[0]),)),
                               _pass_by(props), _plant_line_marks(props, coords, vertex_prec),
                               props.get("geometry_source") == "straight" or props.get("ends_only") == "yes",
                               props.get("supplement_source") in _EXACT_SOURCES])
            if apart:
                loose.add(len(feat_cache) - 1)
            if props.get("joined_at"):
                for lo, la, other in _joined_points(props["joined_at"], osm_name):
                    joined_at[len(feat_cache) - 1, round(la, vertex_prec), round(lo, vertex_prec)].add(other)
            if props.get("line") in ("busbar", "bay", "internal"):
                yard_lines.add(len(feat_cache) - 1)
            if feat_cache[-1][-4]:
                for w in feat_cache[-1][-5]:
                    way_passes[w] = way_passes.get(w, frozenset()) | feat_cache[-1][-4]
            again = bool(props.get(_BESIDE))
            if again:
                second_lines.add(len(feat_cache) - 1)
            if _BESIDE in props:
                beside[len(feat_cache) - 1] = (*feat_cache[-1][-5], coords[0], coords[-1])
            for rc in {(round(la, vertex_prec), round(lo, vertex_prec)) for la, lo in (() if apart else coords)}:
                coord_use[rc] += not again
                if not feat_cache[-1][-1]:
                    coord_osm.add(rc)
                    if feat_cache[-1][-4]:
                        coord_pass[rc] |= feat_cache[-1][-4]
            ev_props.append({"voltage": props.get("voltage"),
                             "name": osm_name, "circuits": props.get("circuits")})
            if multi_voltage:
                # 展開する併架線は各クラスを、それ以外は単一kvを座標クラスに播種
                seed = (sorted(vclasses) if len(vclasses) > 1
                        else ([kv] if kv > 0 else []))
                for c in seed:
                    for (lat, lon) in coords:
                        coord_cls[(round(lat, vertex_prec),
                                   round(lon, vertex_prec))].add(c)

        # 併架線の回線数を線路名ごとに読み直すための証拠表(単一電圧 way のみ)。AGJ_CIRCUIT_RULE=legacy のときだけ使う
        circ_ev = (_circuit_evidence(ev_props)
                   if (expand_mixed_voltage and mixed_voltage_circuits_by_name and not circuit_rule)
                   else {})
        mixed_circ_fixes = []

        # Pass A.5: corridor voltage propagation. An untagged feature whose
        # vertices only ever meet ONE known class is that corridor's
        # continuation; adopting the class is iterated so it walks through
        # chains of untagged segments. Two classes at its vertices =
        # ambiguous -> stays unknown (no guessing).
        if multi_voltage and propagate_voltage:
            for _ in range(20):
                changed = False
                for fi, feat in enumerate(feat_cache):
                    coords, kv = feat[0], feat[1]
                    if kv > 0 or fi in loose:
                        continue
                    seen = set()
                    for (lat, lon) in coords:
                        seen |= coord_cls.get(
                            (round(lat, vertex_prec), round(lon, vertex_prec)),
                            set())
                    new_kv = None
                    if len(seen) == 1:
                        new_kv = next(iter(seen))
                        src = "prop"
                    elif len(seen) > 1:
                        # v2(a) (D8, ledger 89): the vertex UNION is multi-
                        # class when the corridor merely CROSSES another
                        # class mid-span. The corridor reading is the
                        # TERMINALS': when both ends see exactly the same
                        # single class, adopt it (160 features nationally;
                        # ambiguous ends still stay unknown — no guessing).
                        t1 = coord_cls.get((round(coords[0][0], vertex_prec),
                                            round(coords[0][1], vertex_prec)),
                                           set())
                        t2 = coord_cls.get((round(coords[-1][0], vertex_prec),
                                            round(coords[-1][1], vertex_prec)),
                                           set())
                        if len(t1) == 1 and t1 == t2:
                            new_kv = next(iter(t1))
                            src = "prop2"
                    if new_kv:
                        feat[1] = new_kv
                        feat[5] = src
                        for (lat, lon) in coords:
                            coord_cls[(round(lat, vertex_prec),
                                       round(lon, vertex_prec))].add(new_kv)
                        changed = True
                if not changed:
                    break

        # 公表の一覧に無い変電所に着く級(介入#78)。線は敷地で終わるか、そばを通り過ぎるかのどちらかで、
        # 通り過ぎる線まで着けると、実在しない母線と変圧器(配電用変電所の脇の 500 kV など)ができる
        if site_class_rule and multi_voltage and poly_tree is not None:
            site_cls.update(_site_classes(feat_cache, coord_use))

        # 級の分からない線が、級の違う 2 つの系統をつながないようにする(介入#86)
        unsettled = _settle_unknown(feat_cache, coord_cls) if unknown_rule and multi_voltage else {}
        unsettled.update(dict.fromkeys(loose, (0, True)))

        # Pass B: map vertices to class-aware nodes and build edges.
        tap_segs = []   # (node_a, node_b, latlon_a, latlon_b, kv) for tap snapping
        seg_passes = {}  # tap_segs の番号 → その線が通り過ぎるだけの変電所(介入#81)
        drawn = []       # (線の番号, 級, 回線数, 頂点ごとの点)
        arms = defaultdict(dict)   # 分岐点 → {線の番号: 腕の数}(介入#94)
        headings = {}              # (分岐点, 線の番号) → そこで終わる線の、出ていく向き
        load = {}                  # (分岐点, 線の番号) → 回線数
        tips = set()               # (線の端の点, 線の番号)
        for fi, (coords, kv, circ, circ_src, osm_name, kv_src, is_cab, (wires, line_routes, est_route),
                 vclasses, vlist, nlist, circ_tagged, ways, passes, plants, straight,
                 exact) in enumerate(feat_cache):
            # 併架線(expand時)は各電圧クラスを独立回線として展開する。それ以外は
            # 従来どおり単一クラス [kv]。
            build_classes = sorted(vclasses) if len(vclasses) > 1 else [kv]
            # 併架線の回線数を電圧クラスへ配る。級ごとに書いてあればその値、合計だけなら上の級から
            # 2 回線ずつ(_split_total)。回線数の書かれていない併架は、各クラス 1 回線。
            circ_by_class = {c: circ_tagged[c] for c in build_classes if c in circ_tagged}
            if circuit_rule and not circ_by_class and circ_src and len(build_classes) > 1:
                circ_by_class = _split_total(build_classes, circ)
            # 以前の配り方(AGJ_CIRCUIT_RULE=legacy): 証拠(同じ線路の単一電圧区間の circuits)のあるクラスは
            # その値、残りを証拠の無いクラスで等分する(最低 1)。証拠が合計を超えるときは配分しない。
            if (not circ_by_class and circ_ev and len(build_classes) > 1
                    and len(vlist) == len(nlist) and len(vlist) > 1):
                ev_for = {}
                for vi_, v_ in enumerate(vlist):
                    n_ = circ_ev.get((nlist[vi_], v_))
                    if n_ and v_ in build_classes and v_ not in ev_for:
                        ev_for[v_] = n_
                known = sum(ev_for.values())
                rest = [c for c in build_classes if c not in ev_for]
                if ev_for and known <= circ:
                    share = max(1, (circ - known) // len(rest)) if rest else 0
                    for c in build_classes:
                        circ_by_class[c] = ev_for.get(c, share)
            for bkv in build_classes:
                # 主クラス(=max電圧=従来の単一kv)は元のcircuitsを維持し、追加で
                # 展開する低電圧クラスのみ1回線とする。混在線のcircuitsが各クラス
                # 1に減ると主送電容量が激減し過負荷になる(関西「国府支線;岩中国府線」
                # 77;33 circuits=3 が77kV側3→1回線で184%過負荷した=I6-2の切り分け結果)
                circ_eff = circ if (len(build_classes) == 1 or bkv == kv) else 1
                # 併架線: タグの合計回線数を上位電圧に全部付けると容量が過大に
                # なる(voltage=275000;66000 circuits=6 は 275kV 2 + 66kV 4 で、
                # 275kV を 6 回線にすると約 3 倍)。上で級へ分けた値を使う。
                new_n = circ_by_class.get(bkv)
                if new_n and circ_tagged:
                    circ_eff = new_n          # 級ごとの数がタグに書いてある。推し量った分ではないので帳簿に残さない
                elif new_n and new_n != circ_eff:
                    line_nm = (nlist[vlist.index(bkv)] if len(nlist) == len(vlist) and bkv in vlist
                               else osm_name)
                    mixed_circ_fixes.append(
                        {"name": osm_name, "line": line_nm, "kv": bkv,
                         "circuits_tag": circ, "circuits_before": circ_eff,
                         "circuits_after": new_n})
                    circ_eff = new_n
                node_ids = []
                last = len(coords) - 1

                # 足した線の両端が同じ変電所に着くのは、脇を通り過ぎる幹線の鉄塔から下ろした引込線。両方を変電所に
                # 着けると線が消えて変電所が孤立するので、幹線の頂点に置いた端は幹線に着ける(姫島など。介入#81)
                ends = [_vertex_site(coords, vi, bkv, exact, passes) for vi in (0, last)] if exact else [None]
                dropped = ends[0] is not None and ends[0] == ends[-1]
                for vi, (lat, lon) in enumerate(coords):
                    rc = (round(lat, vertex_prec), round(lon, vertex_prec))
                    sid = _vertex_site(coords, vi, bkv, exact,
                                       passes | coord_pass.get(rc, frozenset()) if dropped else passes)
                    if fi in unsettled and unsettled[fi][1]:
                        sid = None          # 着く変電所どうしの級も食い違う
                    if sid is not None:
                        bind_pts.setdefault(sid, []).append((lat, lon))
                        sub_info[sid]["plants"] |= plants.get(rc, frozenset())
                    rlat, rlon = round(lat, vertex_prec), round(lon, vertex_prec)
                    if sid is not None:
                        if multi_voltage:
                            sub_classes[sid].add(bkv)
                            node_ids.append(f"S|{sid}|{bkv:g}")
                        else:
                            node_ids.append(sid)
                    else:
                        if multi_voltage:
                            jcls = bkv if bkv > 0 else max(coord_cls.get((rlat, rlon), (0,)))
                            if fi in unsettled and jcls:
                                jcls = unsettled[fi][0]
                            jk = f"J:{rlat}:{rlon}:{jcls:g}"
                        else:
                            jk = f"J:{rlat}:{rlon}"
                        jct_coord[jk] = (lat, lon)
                        node_ids.append(jk)
                        if fi in unsettled and not unsettled[fi][0]:
                            unsettled_jct.add(jk)
                        if rc in plants:
                            jct_plants[jk] |= plants[rc]
                        if exact and vi in (0, last):
                            exact_tips.add(jk)
                drawn.append((fi, bkv, circ_eff, node_ids))
                tips |= {(node_ids[0], fi), (node_ids[-1], fi)}

        def full_names(fi, jk) -> list:
            """分岐点の級での、線 fi の線名(実在の名前だけ)。"""
            _, _, _, _, name, *_, vlist, nlist = feat_cache[fi][:11]
            if isinstance(name, _MadeName) and not isinstance(name, _PublicName):
                return []
            own = _line_name_list(_name_of_class(name, vlist, nlist, float(jk.rsplit(":", 1)[1])))
            return [n for n in own if not _is_synthetic_line_name(n)]

        def names_at(fi, jk) -> frozenset:
            return frozenset(_own_line_name(n) for n in full_names(fi, jk))

        ways_from = defaultdict(list)       # 線の端の点 → [(線の番号, その端から外へ向かう頂点の並び, 反対の端の点)]
        for fi, _, _, node_ids in drawn if crossing_rule and multi_voltage else ():
            coords = feat_cache[fi][0]
            ways_from[node_ids[0]].append((fi, coords, node_ids[-1]))
            ways_from[node_ids[-1]].append((fi, coords[::-1], node_ids[0]))

        def onward(fi, jk) -> list:
            """線 fi の端 jk の先に、同じ線の way が 1 本だけ続いていれば、その先 HEADING_KM ほどの頂点の並び。"""
            path, seen = [], {fi}
            while jk.startswith("J:") and (len(path) < 2 or line_media.path_km(path) < HEADING_KM):
                more = [w for w in ways_from[jk] if w[0] not in seen and names_at(w[0], jk) & names_at(fi, jk)]
                if len(more) != 1:
                    break
                (g, coords, jk), = more
                seen.add(g)
                path += coords[1:]
            return path

        apart, gap_ends = {}, {}
        if crossing_rule and multi_voltage:
            for fi, _, circ_eff, node_ids in drawn:
                more = (onward(fi, node_ids[0]), onward(fi, node_ids[-1])) if by_lines else ((), ())
                for jk, (n, deg) in _line_arms(feat_cache[fi][0], node_ids, more).items():
                    arms[jk][fi] = n
                    headings[jk, fi] = deg
                    load[jk, fi] = circ_eff
            gap_ends = _split_ends(arms, names_at, headings, jct_coord, TAIL_KM, tips) if by_lines else gap_ends
            stubs = {fi for jk, fi in tips if by_lines and arms.get(jk, {}).keys() == {fi}
                     and line_media.path_km(feat_cache[fi][0]) < TAIL_KM}
            for far, jk in gap_ends.items():
                for fi, n in arms.pop(far).items():
                    arms[jk][fi], headings[jk, fi] = n, headings[far, fi]
            node_at = defaultdict(list)
            for jk in arms:
                node_at[tuple(float(x) for x in jk.split(":")[1:3])].append(jk)
            joined = {(fi, jk): others for (fi, *pt), others in joined_at.items() for jk in node_at.get(tuple(pt), ())}
            apart = _apart({jk: a for jk, a in arms.items()
                            if jk not in jct_plants and not yard_lines & a.keys()}, names_at, headings, joined,
                           beside, load, stubs)
            for jk in sorted({jk for jk, _ in apart}):
                rows: dict = {}
                if len({feat_cache[fi][-5] for fi in arms[jk]}) < 2:
                    continue               # 1 本の way から分けた線だけが通る鉄塔
                for fi in arms[jk]:
                    rows.setdefault(apart.get((jk, fi), 0), []).append(fi)
                crossings.append({"at": list(jct_coord[jk]), "kv": float(jk.rsplit(":", 1)[1]), "lines": [
                    {"name": ";".join(dict.fromkeys(n for fi in fis for n in full_names(fi, jk))) or str(feat_cache[fis[0]][4] or ""),
                     "ways": sorted(w for fi in fis for w in feat_cache[fi][-5])}
                    for _, fis in sorted(rows.items())]})
            for (jk, fi), i in list(apart.items()):
                _, la, lo, cls = jk.split(":")
                new = f"J:{la}:{lo}+{i}:{cls}"
                lat, lon = jct_coord[jk]
                jct_coord[new] = (lat + 2e-5 * i, lon)     # 残った点が、座標でまた 1 つにならないように 2 m ずらす
                for marks in (exact_tips, unsettled_jct):
                    if jk in marks:
                        marks.add(new)
                apart[jk, fi] = new

        towers, drawn_beside = defaultdict(set), defaultdict(dict)
        for (jk, _), new in apart.items():
            towers[jk] |= {jk, new}
        for fi, bkv, circ_eff, node_ids in drawn:
            (coords, _kv, _circ, circ_src, osm_name, kv_src, is_cab, (wires, line_routes, est_route),
             _vc, vlist, nlist, _ct, ways, passes, _plants, straight, _exact) = feat_cache[fi]
            node_ids = [apart.get((n, fi), n) for n in (gap_ends.get(n, n) for n in node_ids)]
            if fi in beside:
                drawn_beside[beside[fi], bkv][fi] = {n for n in node_ids if n.startswith("J:")}
            line_name = _name_of_class(osm_name, vlist, nlist, bkv)
            # Add edges between consecutive distinct nodes, with segment
            # length and the real coordinate pair as the (sub-)path. A
            # single way contributes its OWN circuit count (the OSM
            # circuits/cables tag where present — direct evidence — else
            # 1) and only once per node pair even if its vertices revisit
            # it (snapping zig-zag); genuine parallels come from separate
            # ways summing.
            seen_pairs = set()
            for j in range(1, len(coords)):
                a, b = node_ids[j - 1], node_ids[j]
                if a == b:
                    continue
                # セグメント切断: この区間(隣接点間)が切断指定なら辺を作らない=線がここで割れる。
                # 長距離の枝端点でなく「実際にクリックした2点の間」だけを消す(オーナー要件)。
                if _is_cut_segment(coords[j - 1], coords[j]):
                    continue
                chord = _haversine_km(coords[j - 1][0], coords[j - 1][1],
                                      coords[j][0], coords[j][1])
                # 道筋を略して両端だけを結んだ区間は、道路などに沿わせた道筋と長さを使う(介入#91)
                route, seg = line_routes.get(j) or ([coords[j - 1], coords[j]], chord)
                # 道筋が分からず直線で引いた線は、実際にはそこを通っていない。そばにあるものを着けない
                schematic = straight or (is_cab and chord > SCHEMATIC_CABLE_KM)
                est = est_route or (is_cab and chord > SCHEMATIC_CABLE_KM)
                pair = (a, b) if a <= b else (b, a)
                contrib = 0 if pair in seen_pairs else circ_eff
                seen_pairs.add(pair)
                kind = (True, 0, None, est) if is_cab else (False, *wires.get(bkv, (0, None)), est)
                add_edge(a, b, seg, bkv, route,
                         parallel=contrib, evidence=circ_src, name=line_name,
                         kv_src=kv_src, mix={kind: seg}, ways=ways, each={fi: circ_eff})
                if not (schematic and strict_leadin) and fi not in second_lines:
                    if passes:
                        seg_passes[len(tap_segs)] = passes
                    tap_segs.append((a, b, coords[j - 1], coords[j], bkv))
        for group in towers.values():
            for n in group:
                not_mine[n] |= group - {n}
        for lines in drawn_beside.values():
            for fi, own in lines.items():
                other = set().union(*(x for k, x in lines.items() if k != fi)) - own
                for n in own if other else ():
                    not_mine[n] |= other

    def is_jct(n):
        return isinstance(n, str) and n.startswith("J:")

    def _next_door(lat, lon):
        """同じ同期系の、ほかの地域の領土か。地域のファイルは四角い範囲の抜き出しなので、隣の地域に入った所で線が
        途切れて見える。続きの設備は領土の地域のファイルに全部あるので、推測の寄せ・引込はその地域の網に任せる。"""
        if not strict_leadin or region not in _SYNC_ISLAND:
            return False
        area = _area_of_coord(lat, lon)
        return area != region and _SYNC_ISLAND.get(area) == _SYNC_ISLAND[region]

    def _own_line(start):
        """線をたどって OWN_LINE_KM 以内で着く点 → (道のり, 分かれ目を通らずに着くか)。"""
        if not strict_leadin:
            return {}
        seen, heap = {start: (0.0, True)}, [(0.0, start)]
        while heap:
            far, n = heapq.heappop(heap)
            if far > seen[n][0]:
                continue
            alone = seen[n][1] and (n == start or len(adj[n]) == 2)
            for m, e in adj.get(n, {}).items():
                d = far + e["len"]
                if d <= OWN_LINE_KM and d < seen.get(m, (math.inf,))[0]:
                    seen[m] = (d, alone)
                    heapq.heappush(heap, (d, m))
        return seen

    def _other_lines(nid, own_line):
        """線の端 nid を寄せてはいけない点: 同じ鉄塔・同じ way に載るほかの線の点(介入#94)。鉄塔から短い尾が出ていて、
        その先が端になっているときは、鉄塔の点の分も含める。"""
        near = {nid} | {n for n, (far, _) in own_line.items() if far <= TAIL_KM}
        return set().union(*(not_mine[n] for n in near if n in not_mine))

    def _turns_back(own_line, km, *ends):
        """線の端から km の所にある相手まで、線の道がもうあるか。ends は (相手の点, 点から寄せる所までの km)。
        そこへ寄せると端は「行き先が決まった」ことになり、本当の行き先(変電所・ほかの線)が試されない。"""
        return any(own_line[n][1] or own_line[n][0] + off < OWN_LINE_RATIO * km
                   for n, off in ends if n in own_line)

    def _own_subs(start, km):
        """線をたどって着く変電所(その先へは進まない) → (道のり, 分かれ目を通らずに着くか)。
        分かれ目までは長さを問わず、その先は km まで調べる。"""
        if not strict_leadin:
            return {}
        seen, heap, found = {start: (0.0, True)}, [(0.0, start)], {}
        while heap:
            far, n = heapq.heappop(heap)
            if far > seen[n][0]:
                continue
            if not is_jct(n):
                found.setdefault(n.split("|")[1] if multi_voltage else n, (far, seen[n][1]))
                continue
            alone = seen[n][1] and (n == start or len(adj[n]) == 2)
            for m, e in adj.get(n, {}).items():
                d = far + e["len"]
                if (alone or d <= km) and d < seen.get(m, (math.inf,))[0]:
                    seen[m] = (d, alone)
                    heapq.heappush(heap, (d, m))
        return found

    def _came_from(own_subs, sid, km):
        """線の端から km の所にある変電所へ、自分の線がもう着いているか。着いているなら、端の行き先はそこではない。"""
        far, alone = own_subs.get(sid, (math.inf, False))
        return alone or far < OWN_LINE_RATIO * km

    # Mid-span tap snap (user observation 2026-06-11: OSM ways are bare
    # polylines — a tee whose terminal lands mid-span of the through
    # line shares no node and LOOKS disconnected while being physically
    # continuous; counted 201/196/89 such dead-ends in tokyo/chubu/
    # kansai). A degree-1 junction within tap_snap_km of another
    # same-class (or unknown-class) segment is joined to that segment's
    # nearer endpoint; the edge is marked tap=True (prov "tap=snap") so
    # the fabrication stays visible.
    tees = []           # 線の端を、そばを通る線(tap)・そばの点(joint)へ寄せた推測のつなぎの帳簿
    if tap_snap_km and tap_segs:
        seg_grid = _SegmentGrid(((p1, p2) for _a, _b, p1, p2, _kv in tap_segs), max(tap_snap_km * 2, 0.2))
        for nid in [n for n in list(adj) if is_jct(n) and len(adj[n]) == 1]:
            if nid not in jct_coord or nid in unsettled_jct:
                continue
            nb = next(iter(adj[nid]))
            own_kv = adj[nid][nb].get("kv", 0)
            la, lo = jct_coord[nid]
            if _next_door(la, lo):
                continue
            best = (None, tap_snap_km)
            passed = _tip_passes(nid)
            own_line = _own_line(nid)
            others = _other_lines(nid, own_line)
            for si in seg_grid.near(la, lo):
                a, b, p1, p2, kv = tap_segs[si]
                if nid in (a, b) or a in adj.get(nid, {}) or b in adj.get(nid, {}) or a in others or b in others:
                    continue
                # 通常は両クラス既知・同一のみ(経路中のuntagged segmentでの
                # tapは154/66を誤融合させた回帰の原因)。join_untagged_tips時は
                # degree-1のleaf tip(own_kv==0)が既知segに吸着しクラスを継ぐ。
                # leafは片側のみ接続=クラス間ブリッジは起きない(鉄塔の数m近接の救済)。
                if not ((own_kv > 0 and abs(own_kv - kv) <= 1)
                        or (join_untagged_tips and own_kv == 0 and kv > 0)):
                    continue
                d, t = _segment_distance_km(la, lo, p1, p2)
                if d < best[1]:
                    tgt = a if t < 0.5 else b
                    if tgt.startswith("S|") and _is_passed(passed, *tgt.split("|")[1:3]):
                        continue
                    if own_line:
                        span = _haversine_km(*p1, *p2)
                        if _turns_back(own_line, d, (a, t * span), (b, (1 - t) * span)):
                            continue
                    best = ((tgt, p1 if t < 0.5 else p2, kv), d)
            if best[0] is None:
                continue
            tgt, tgt_ll, tgt_kv = best[0]
            add_edge(nid, tgt, max(best[1], 0.01), own_kv or tgt_kv or 0,
                     [(la, lo), tuple(tgt_ll)], parallel=_tip_circuits(nid), evidence=None,
                     name=None, kv_src="unk", tap=True, each=_tip_lines(nid))
            tees.append({"kind": "tap", "at": (la, lo), "to": tuple(tgt_ll), "kv": own_kv or tgt_kv or 0,
                         "km": round(best[1], 3)})

    # Tip joint — node-to-node complement of the tap snap (owner directive
    # 2026-06-12 「物理的に明らかにそこには線が存在するのを繋げばいいだけ」).
    # A degree-1 tip metres from another node of the SAME class is the same
    # physical pole/yard corner (vertex_prec rounding splits measured at
    # 4-6 m); only dead-end tips qualify, so parallel corridors running on
    # shared towers are never fused, and the class guard blocks
    # cross-voltage joins exactly like the tap snap.
    if tip_joint_km:
        ncoords = {}
        for n in adj:
            if is_jct(n):
                if n in jct_coord:
                    ncoords[n] = jct_coord[n]
            elif isinstance(n, str) and n.startswith("S|"):
                si = sub_info.get(n.split("|")[1])
                if si:
                    ncoords[n] = (si["lat"], si["lon"])
        cellj = 0.005
        ngrid = defaultdict(list)
        for n, (la, lo) in ncoords.items():
            ngrid[(round(la / cellj), round(lo / cellj))].append(n)

        def _cls_of(n):
            try:
                return float(n.rsplit(":" if is_jct(n) else "|", 1)[1])
            except (ValueError, IndexError):
                return 0.0

        for nid in [n for n in list(adj) if is_jct(n) and len(adj[n]) == 1]:
            if nid not in ncoords or nid in unsettled_jct:
                continue
            own = _cls_of(nid) or max(
                (adj[nid][m]["kv"] for m in adj[nid]), default=0.0)
            if own <= 0 and not join_untagged_tips:
                continue   # 既定: クラス証拠なしは除外(融合回避)。opt-in時はuntagged leafも救済
            la, lo = ncoords[nid]
            if _next_door(la, lo):
                continue
            ci, cj = round(la / cellj), round(lo / cellj)
            best_n, bd, best_cls = None, tip_joint_km, 0.0
            passed = _tip_passes(nid)
            own_line = _own_line(nid)
            others = _other_lines(nid, own_line)
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    for m in ngrid.get((ci + di, cj + dj), ()):
                        if m == nid or m in adj.get(nid, {}) or m not in adj or m in others:
                            continue
                        if m.startswith("S|") and _is_passed(passed, *m.split("|")[1:3]):
                            continue
                        mcls = _cls_of(m)
                        # 既知同一、または untagged leaf(own==0)が既知へ吸着しクラス継承
                        if not ((mcls > 0 and abs(mcls - own) <= 1)
                                 or (join_untagged_tips and own == 0 and mcls > 0)):
                            continue
                        d = _haversine_km(la, lo, *ncoords[m])
                        if d < bd and not _turns_back(own_line, d, (m, 0.0)):
                            best_n, bd, best_cls = m, d, mcls
            if best_n is None:
                continue
            add_edge(nid, best_n, max(bd, 0.005), own or best_cls,
                     [(la, lo), ncoords[best_n]], parallel=_tip_circuits(nid), evidence=None,
                     name=None, kv_src="unk", tap=True, each=_tip_lines(nid))
            tees.append({"kind": "joint", "at": (la, lo), "to": tuple(ncoords[best_n]), "kv": own or best_cls,
                         "km": round(bd, 3)})

    # Name-evidence lead-in (ledger 91, STRONGEST tip evidence): a degree-1
    # tip whose incident edge is NAMED 「X変電所~Y変電所線」 binds to the
    # nearest claimed substation within name_bind_km. Dead-end tips only —
    # a first attempt bound ALL unbound feature terminals and mid-corridor
    # segments named after their corridor short-circuited the trunk
    # (tokyo trunk rho .666 -> .623); mid-span ends are degree>=2, so the
    # tip restriction removes exactly that failure mode while keeping the
    # sparse-mapped mountain chains (west Izu sagged 0.89 -> 0.67 without
    # these connections; the mapper's name is the connection claim).
    n_namebinds = 0
    leadins = []        # 推測の引込(線の端 → 変電所、変電所 → 通る線)の帳簿。点検と、公表資料との突き合わせに使う
    if name_bind_km and name_index and guess_leadins:
        for nid in [n for n in list(adj) if is_jct(n) and len(adj[n]) == 1]:
            if nid not in jct_coord or nid in unsettled_jct:
                continue
            nb = next(iter(adj[nid]))
            edge = adj[nid][nb]
            if strict_leadin and (nid in exact_tips or isinstance(edge.get("name"), _MadeName)):
                continue
            claimed = _name_claims(edge.get("name"))
            if not claimed:
                continue
            la, lo = jct_coord[nid]
            if _next_door(la, lo):
                continue
            best_c, bd_c = None, name_bind_km
            passed = _tip_passes(nid)
            own_subs = _own_subs(nid, OWN_LINE_RATIO * name_bind_km)
            for csid in claimed:
                if _is_passed(passed, csid, edge.get("kv") or 0):
                    continue
                si_ = sub_info[csid]
                d = _haversine_km(la, lo, si_["lat"], si_["lon"])
                if d < bd_c and not _came_from(own_subs, csid, d):
                    best_c, bd_c = csid, d
            if best_c is None:
                continue
            own = edge.get("kv", 0) or 0
            if strict_leadin and sub_info[best_c].get("listed") and _other_class(best_c, own):
                continue   # 名前は合うが、公表の電圧に無い級
            if own <= 0:
                # class unknown — adopt the CLAIMED substation's class as
                # name-derived grade evidence (緑区~川尻線 46-node fragment:
                # the name asserts both endpoints AND their 66 kV context;
                # ledger 98). unknown->unknown stays forbidden — binding
                # into a 0-class node reproduces the west transformer
                # pathology (the lead-in guard).
                own = sub_info[best_c].get("own_cls") or 0
                if own <= 0:
                    continue
            si_ = sub_info[best_c]
            if multi_voltage:
                sub_classes[best_c].add(own)
                tgt = f"S|{best_c}|{own:g}"
            else:
                tgt = best_c
            if tgt == nid or tgt in adj.get(nid, {}):
                continue
            add_edge(nid, tgt, max(bd_c, 0.02), own,
                     [(la, lo), (si_["lat"], si_["lon"])], parallel=_tip_circuits(nid),
                     evidence=None, name="namebind", kv_src="unk", tap=False, each=_tip_lines(nid))
            leadins.append({"kind": "name", "at": (la, lo), "sub": best_c, "kv": own, "km": round(bd_c, 3)})
            n_namebinds += 1

    # Explicit lead-in (the honest replacement for the old blind radius):
    # OSM frequently ends a feeder at the last pole, 0.6-1.5 km short of
    # the substation it visibly serves. After polygon binding and the tip
    # joint, a REMAINING degree-1 tip with a known class binds to the
    # nearest substation by POLYGON distance within ``leadin_km`` as a
    # labelled "leadin" edge — same physical claim the 2.5 km centroid
    # radius used to make implicitly, now tip-only (passing corridors can
    # no longer fuse: their interior vertices stay free) and visible in
    # the line name for audit/exclusion.
    n_leadins = 0
    if leadin_km and poly_tree is not None:
        for nid in [n for n in list(adj) if is_jct(n) and len(adj[n]) == 1]:
            if nid not in jct_coord:
                continue
            own = max((adj[nid][m]["kv"] for m in adj[nid]), default=0.0)
            if own <= 0:
                continue   # class unknown — no evidence for a feed claim
            if strict_leadin and nid in exact_tips:
                continue
            la, lo = jct_coord[nid]
            if _next_door(la, lo):
                continue
            reach = min(leadin_km, LEADIN_TIP_KM) if strict_leadin else leadin_km
            passed = _tip_passes(nid)
            best_sid, bd = _poly_pick(la, lo, reach, lambda sid: _is_passed(passed, sid, own))
            if best_sid is None:
                best_sid, bd = index.nearest(la, lo, reach, lambda sid: _is_passed(passed, sid, own))
            if best_sid is None:
                continue
            if _passed_is_nearer(la, lo, passed, own, best_sid):
                continue   # もっと近い変電所に着けないと決めた線の端(介入#81)
            if _came_from(_own_subs(nid, OWN_LINE_RATIO * reach), best_sid, bd):
                continue   # 自分の線が出てきた変電所。端の行き先は別にある(介入#77)
            si = sub_info[best_sid]
            if strict_leadin and _other_class(best_sid, own):
                continue   # その級を持たない変電所(66 kV の変電所に 220 kV の線の端、など)
            if multi_voltage:
                sub_classes[best_sid].add(own)
                tgt = f"S|{best_sid}|{own:g}"
            else:
                tgt = best_sid
            if tgt in adj.get(nid, {}):
                continue
            add_edge(nid, tgt, max(bd, 0.02), own,
                     [(la, lo), (si["lat"], si["lon"])], parallel=_tip_circuits(nid),
                     evidence=None, name="leadin", kv_src="unk", tap=False, each=_tip_lines(nid))
            leadins.append({"kind": "tip", "at": (la, lo), "sub": best_sid, "kv": own, "km": round(bd, 3)})
            n_leadins += 1

    # T-tap lead-in: a substation that bound NO vertex at all (the old
    # interior radius used to fuse a passing corridor's mid-vertex into
    # it — crude but it modelled the real T分岐 feeding distribution
    # substations). The honest replacement joins the substation to the
    # nearer endpoint of the nearest passing SEGMENT within ``leadin_km``
    # as a labelled "leadin" edge: the corridor keeps its through-path
    # (flow no longer detours into the yard) and the feed claim is
    # visible in the line name.
    # その前に、同じ敷地をもう一度描いた地物を、線の着いたほうの一部とみて除く(介入#75)。残すと、そばを通る
    # 線から推測で引き込まれ、同じ変電所が 2 つになる
    site_twins = (_bare_site_twins(sub_feat, {s for s, c in sub_classes.items() if c})
                  if multi_voltage and os.environ.get("AJG_SUBSTATION_COPIES") != "0" else {})
    for twin, kept in site_twins.items():
        sub_info[kept]["plants"] |= sub_info[twin]["plants"]
        sub_info[kept]["kind"] = _merge_kind(sub_info[kept]["kind"], sub_info[twin]["kind"])
    if leadin_km and tap_segs and multi_voltage and poly_tree is not None and guess_leadins:
        reach2 = min(leadin_km, LEADIN_TAP_KM) if strict_leadin else leadin_km
        seg_grid2 = _SegmentGrid(((p1, p2) for _a, _b, p1, p2, _kv in tap_segs), max(reach2, 0.5))

        for sid, si in sub_info.items():
            if sub_classes.get(sid) or sid in site_twins or _next_door(si["lat"], si["lon"]):
                continue   # already fed by bound vertices
            own_cls = si.get("own_cls") or 0.0
            known = _known_classes(sid) if strict_leadin else None
            if known and sid in passed_only and min(known) > LEADIN_TAP_MAX_KV:
                known = None   # 手がかりは、そばを通る高い級の線だけ。級は分からないものとして扱う
            if strict_leadin and ("区分所" in (si["name"] or "") or si["small"]):
                continue   # き電区分所と、配電用の小さな箱(minor_distribution)は、送電線から受電しない
            best = (None, reach2)
            for si2 in seg_grid2.near(si["lat"], si["lon"]):
                a, b, p1, p2, kv = tap_segs[si2]
                if kv <= 0:
                    continue   # class-unknown corridor: no claim
                if _is_passed(seg_passes.get(si2), sid, kv):
                    continue
                # the substation's own tagged class, when known,
                # must match the corridor (a 66 kV sub does not
                # tap a 275 kV trunk)
                if known:
                    if _other_class(sid, kv):
                        continue
                elif own_cls > 0 and abs(own_cls - kv) > 1:
                    continue
                elif strict_leadin and own_cls <= 0 and kv > LEADIN_TAP_MAX_KV:
                    continue
                d, t = _segment_distance_km(si["lat"], si["lon"], p1, p2)
                if d < best[1]:
                    tgt = a if t < 0.5 else b
                    best = ((tgt, p1 if t < 0.5 else p2, kv), d)
            if best[0] is None:
                continue
            tgt, tgt_ll, kv = best[0]
            if multi_voltage:
                sub_classes[sid].add(kv)
                snode = f"S|{sid}|{kv:g}"
            else:
                snode = sid
            if tgt == snode or tgt in adj.get(snode, {}):
                continue
            add_edge(snode, tgt, max(best[1], 0.02), kv,
                     [(si["lat"], si["lon"]), tuple(tgt_ll)], parallel=1,
                     evidence=None, name="leadin", kv_src="unk", tap=False)
            leadins.append({"kind": "tap", "at": tuple(tgt_ll), "sub": sid, "kv": kv, "km": round(best[1], 3)})
            n_leadins += 1

    # Collapse degree-2 junction chains into single branches.
    changed = True
    while changed:
        changed = False
        for n in list(adj.keys()):
            if not is_jct(n) or n not in adj or n in jct_plants:
                continue   # 発電所の構内の点は、2 本の線が会うだけでも発電機を繋ぐ先として残す(介入#83)
            nbrs = list(adj[n].keys())
            if len(nbrs) == 2:
                a, b = nbrs
                if a == b:
                    del adj[n]
                    continue
                ea, eb = adj[n][a], adj[n][b]  # paths n->a, n->b
                if ea.get("alts") or eb.get("alts"):
                    continue   # 別ルートの分かれ目。次数 2 に見えても本当の分岐点
                if unknown_rule and (ea["kv"] > 0) != (eb["kv"] > 0):
                    continue   # 級の分からない区間を、級の分かる線に見せない(介入#86)
                la, lb = ea["len"], eb["len"]
                kv = max(ea["kv"], eb["kv"])
                # The circuits running a->n->b are the same circuits, so the
                # contracted edge carries the chain's multiplicity (the count of
                # its longest run) rather than resetting to 1. add_edge then sums
                # this with any pre-existing a-b route (a genuinely distinct
                # parallel path).
                runs = dict(ea["runs"])
                for key, km in eb["runs"].items():
                    runs[key] = runs.get(key, 0.0) + km
                par = (_run_circuits(runs) if circuit_rule
                       else max(ea.get("parallel", 1), eb.get("parallel", 1)))
                ev = (_run_basis(runs, par) if circuit_rule
                      else max(ea.get("ev"), eb.get("ev"), key=lambda b: _EV_RANK.get(b, 0)))
                ks = ea.get("kv_src", "unk")
                if _KV_RANK.get(eb.get("kv_src", "unk"), 0) > _KV_RANK.get(ks, 0):
                    ks = eb.get("kv_src", "unk")
                # name: prefer the longer segment's name (the corridor)
                nm = (_better_name(ea.get("name"), eb.get("name")) if la >= lb
                      else _better_name(eb.get("name"), ea.get("name")))
                # merged a->b path = (a->n) + (n->b), dropping the duplicate n
                path_ab = list(reversed(ea["path"]))[:-1] + eb["path"]
                # remove junction n, connect a-b with summed length
                del adj[a][n]
                del adj[b][n]
                del adj[n]
                add_edge(a, b, la + lb, kv, path_ab, parallel=par, evidence=ev,
                         name=nm, kv_src=ks,
                         mix=line_media.add_up(ea["mix"], eb["mix"]),
                         tap=bool(ea.get("tap")) or bool(eb.get("tap")),
                         ways=ea.get("ways", frozenset()) | eb.get("ways", frozenset()), runs=runs,
                         each=_union_max(ea["each"], eb["each"]))
                changed = True

    # Optionally drop degree-1 junction stubs (dead-ends).
    if not keep_stubs:
        changed = True
        while changed:
            changed = False
            for n in list(adj.keys()):
                if is_jct(n) and n in adj and len(adj[n]) <= 1 and n not in jct_plants:
                    for m in list(adj[n].keys()):
                        adj[m].pop(n, None)
                    del adj[n]
                    changed = True

    # Add surviving junctions as synthetic buses (voltage = max incident kv).
    for n in adj:
        if is_jct(n):
            lat, lon = jct_coord[n]
            inc_kv = max((x["kv"] for m in adj[n]
                          for x in (adj[n][m], *adj[n][m].get("alts", ()))), default=0.0)
            node_coord[n] = (lat, lon)
            net.add_substation(Substation(
                id=n.replace("J:", f"{region}_jct_"),
                name=f"{region} junction {n[2:]}",
                region=region,
                latitude=lat,
                longitude=lon,
                voltage_kv=inc_kv,
                plants=tuple(sorted(jct_plants.get(n, ()))),
            ))

    # Substation buses. multi_voltage: one bus per incident voltage class,
    # named {sid}@{kv} ({sid}@u for the unknown class, which keeps the
    # substation's own tagged voltage as its evidence). Single-class
    # substations keep the plain {sid} id so the common case is unchanged.
    sub_resolved = {}   # (sid, cls) -> final bus id
    xfmr_stubs = []     # (sid, hv_id, lv_id, hv_kv) intra-substation pairs

    def _add_sub_bus(sid, bus_id, name, vn_kv):
        info = sub_info[sid]
        net.add_substation(Substation(
            id=bus_id, name=name, region=region,
            latitude=info["lat"], longitude=info["lon"], voltage_kv=vn_kv,
            provenance=info.get("prov"), uid=info["uid"], plants=tuple(sorted(info["plants"])),
            no_transformer=info["no_xfmr"], kind=info["kind"]))

    # Line-primacy coordinates (D10, owner directive 2026-06-12 「線を基準に
    # している方がかなりいい」): a substation that BOUND line vertices is
    # placed at the mean of those bound points — where the lines actually
    # converge — instead of the polygon centroid. Drawing and electricity
    # then share one coordinate; substations with no bound vertices
    # (leadin/namebind-fed or isolated) keep the centroid.
    if line_centric_coords:
        for sid_, pts_ in bind_pts.items():
            if sid_ in sub_info and pts_:
                sub_info[sid_]["lat"] = sum(p[0] for p in pts_) / len(pts_)
                sub_info[sid_]["lon"] = sum(p[1] for p in pts_) / len(pts_)

    # 線の着いている母線。両端が同じ敷地に着いた線(構内の母線・電車へ送る 25 kV のき電線)は枝にならないので、
    # 級だけが残る。その級が公表の一覧にも電圧タグにも無ければ、母線を作らない(介入#87。作ると、線の無い母線と
    # 実在しない変圧器ができる)
    fed = {tuple(n.split("|")[1:]) for n in adj if n.startswith("S|") and adj[n]} if drop_idle_buses else ()

    for sid, info in sub_info.items():
        if sid in site_twins:
            continue
        classes = sub_classes.get(sid, set()) if multi_voltage else set()
        if drop_idle_buses and len(classes) > 1:
            stated = info.get("listed") or info["tag_cls"]
            classes = ({c for c in classes if (sid, f"{c:g}") in fed or c in stated} or {max(classes)})
            sub_classes[sid] = classes
        known = sorted((c for c in classes if c > 0), reverse=True)
        has_unknown = 0 in classes
        if not multi_voltage or len(classes) <= 1:
            # plain single bus; voltage = the line class if known, else the
            # substation's own tag (original behaviour for isolated subs)
            vn = known[0] if known else info["own_cls"]
            _add_sub_bus(sid, sid, info["name"], vn)
            node_coord[sid] = (info["lat"], info["lon"])
            for c in (classes or {None}):
                sub_resolved[(sid, c)] = sid
            continue
        ladder = []
        for c in known:
            bid = f"{sid}@{c:g}"
            _add_sub_bus(sid, bid, f"{info['name']} {c:g}kV", c)
            node_coord[bid] = (info["lat"], info["lon"])
            sub_resolved[(sid, c)] = bid
            ladder.append((c, bid))
        if has_unknown:
            bid = f"{sid}@u"
            _add_sub_bus(sid, bid, f"{info['name']} (untyped)", info["own_cls"])
            node_coord[bid] = (info["lat"], info["lon"])
            sub_resolved[(sid, 0)] = bid
            if ladder:
                # untyped busbar hangs off the highest class; once
                # fix_zero_voltages types it, insert_transformers either
                # converts the stub (different class) or leaves it as a
                # negligible-impedance coupler (same class)
                xfmr_stubs.append((sid, ladder[0][1], bid, ladder[0][0]))
        # the real intra-substation transformer ladder: adjacent class pairs
        # (none where the yard is known to have no transformer — 介入#87)
        for (hv_c, hv_id), (_lv_c, lv_id) in zip(ladder, ladder[1:]):
            if not info["no_xfmr"]:
                xfmr_stubs.append((sid, hv_id, lv_id, hv_c))

    def node_to_id(n):
        if is_jct(n):
            return n.replace("J:", f"{region}_jct_")
        if n.startswith("S|"):
            _, sid, cls = n.split("|")
            return sub_resolved[(sid, float(cls))]
        return n

    # raw S|sid|cls node coordinates for the geometry lookup below
    for n in adj:
        if isinstance(n, str) and n.startswith("S|"):
            sid = n.split("|")[1]
            node_coord[n] = (sub_info[sid]["lat"], sub_info[sid]["lon"])

    def ckey(lat, lon):
        return (round(lat, 5), round(lon, 5))

    # geom lookup keyed by endpoint bus-coordinate pairs (both directions);
    # value is the real OSM route as [[lon,lat],...] for the live map.
    geom = {}

    # Emit branches (each undirected edge once).
    seen = set()
    k = 0
    for a in adj:
        for b in adj[a]:
            key = tuple(sorted((a, b)))
            if key in seen:
                continue
            seen.add(key)
            routes = [(adj[a][b], adj[a][b].get("path") or [])]
            for alt in adj[a][b].get("alts", ()):
                routes.append((alt, alt["path"] if alt["from"] == a
                               else list(reversed(alt["path"]))))
            for edge, path_latlon in routes:
                length, kv = edge["len"], edge["kv"]
                if length <= 0:
                    length = 0.1
                # connection provenance: endpoint kinds (S=substation, J=junction)
                # and the circuit-count evidence source — honest disclosure of
                # how each branch came to exist
                kind_a = "J" if is_jct(a) else "S"
                kind_b = "J" if is_jct(b) else "S"
                made = line_media.summary(edge["mix"])
                med_cable = made["cable_km"] > 0.5 * length
                prov = (f"conn={kind_a}-{kind_b};circuits={edge.get('ev') or 'geom'};"
                        f"kv={edge.get('kv_src', 'unk')}"
                        + (";med=cable" if med_cable else "")
                        + (";tap=snap" if edge.get("tap") else ""))
                try:
                    net.add_transmission_line(TransmissionLine(
                        id=f"{region}_line_{k}",
                        # real OSM line name where known — enables matching the
                        # model against per-line ground truth (TEPCO/OCCTO flow
                        # disclosures, TSO availability CSVs)
                        name=edge.get("name") or f"{region}_line_{k}",
                        from_substation_id=node_to_id(a),
                        to_substation_id=node_to_id(b),
                        voltage_kv=max(kv, 0),
                        length_km=length,
                        region=region,
                        coordinates=list(path_latlon),
                        num_parallel=edge.get("parallel", 1),
                        circuits_src=edge.get("ev") or "",
                        voltage_src="adjacent" if edge.get("kv_src", "").startswith("prop") else "",
                        description=prov,
                        is_cable=med_cable,
                        n_bundle=made["wires"],
                        wires_src=made["wires_src"],
                        cable_km=made["cable_km"],
                        est_km=made["est_km"],
                        ways=tuple(sorted(edge.get("ways", ()))),
                    ))
                    k += 1
                except ValueError:
                    pass
            path_latlon = routes[0][1]
            # register geometry keyed by the two endpoint bus coordinates
            if return_geom and path_latlon and a in node_coord and b in node_coord:
                ll = [[lon, lat] for (lat, lon) in path_latlon]  # GeoJSON order
                ac_, bc_ = node_coord[a], node_coord[b]
                geom[(ckey(*ac_), ckey(*bc_))] = ll
                geom[(ckey(*bc_), ckey(*ac_))] = list(reversed(ll))

    # Intra-substation transformer stubs: 50 m lines between the per-class
    # buses. insert_transformers converts each into a standard-ladder
    # transformer (500/275, 275/154, ...) — and since the swallowed line is
    # a stub by construction, no real line impedance is lost any more
    # (previously whole cross-voltage LINES were eaten into transformers).
    for sid, hv_id, lv_id, hv_kv in xfmr_stubs:
        info = sub_info[sid]
        try:
            net.add_transmission_line(TransmissionLine(
                id=f"{sid}_xfmr_{hv_id.split('@')[-1]}_{lv_id.split('@')[-1]}",
                name=f"{info['name']} intra-substation {hv_kv:g}kV stub",
                from_substation_id=hv_id,
                to_substation_id=lv_id,
                voltage_kv=hv_kv,
                length_km=0.05,
                region=region,
                coordinates=[(info["lat"], info["lon"]), (info["lat"], info["lon"])],
                num_parallel=1,
            ))
        except ValueError:
            pass

    # Generators -> nearest real substation (unchanged heuristic).
    plants_data = _layer("plants")
    if plants_data:
        for i, feat in enumerate(plants_data["features"]):
            lat, lon = _get_centroid(feat)
            if lat is None:
                continue
            props = feat["properties"]
            cap = props.get("capacity_mw")
            try:
                cap = float(cap) if cap is not None else None
            except (ValueError, TypeError):
                cap = None
            fuel = props.get("plant:source") or props.get("fuel_type") or "unknown"
            if isinstance(fuel, str) and fuel.startswith("http"):
                fuel = "unknown"
            if cap is None or cap <= 0:
                cap = default_capacity_mw(fuel)              # 介入#25
            sid, _ = index.nearest(lat, lon, 5.0)
            if sid is None and cap >= 100:
                sid, _ = index.nearest(lat, lon, 20.0)
            if sid is None:
                continue
            sid = site_twins.get(sid, sid)
            # Pick the connection bus among the substation's voltage classes:
            # big plants feed the grid at transmission level, small ones at
            # the lowest class present (matches JP interconnection practice).
            bus_id = sid
            if multi_voltage:
                known = sorted((c for c in sub_classes.get(sid, ()) if c > 0))
                if known:
                    cls = known[-1] if cap >= 200 else known[0]
                    bus_id = sub_resolved.get((sid, cls), sid)
                elif (sid, 0) in sub_resolved:
                    bus_id = sub_resolved[(sid, 0)]
            try:
                net.add_generator(Generator(
                    id=f"{region}_gen_{i}",
                    name=props.get("name") or f"{region}_plant_{i}",
                    capacity_mw=cap,
                    fuel_type=fuel,
                    connected_bus_id=bus_id,
                    region=region,
                    latitude=lat,
                    longitude=lon,
                ))
            except (ValueError, TypeError):
                pass

    # E8b: 切断(disconnect)機構 — 誤接続として人間が確認した枝を生成しない。
    # built_view と同一の端点座標(変電所/junction位置を round(.,5))で照合するので、
    # エディタで見えている枝とモデルの枝が一対一で対応する。捏造の逆操作(抑制)・可逆
    # (編集を取消せば次回build で枝は復活)。基底extract/supplement は一切変異しない。
    # cutset は早期計算済(セグメント単位で既に適用)。ここでは端点が変電所/junction の
    # 「枝まるごと」ケースのみ後段で除去する(2点が枝端点=長距離枝を意図的に消す場合)。
    if cutset:
        pos = {s.id: (round(s.latitude, 5), round(s.longitude, 5))
               for s in net.substations}
        kept, n_cut = [], 0
        for ln in net.transmission_lines:
            a, b = ln.from_substation_id, ln.to_substation_id
            if (a in pos and b in pos
                    and frozenset((pos[a], pos[b])) in cutset):
                n_cut += 1
                continue
            kept.append(ln)
        net.transmission_lines = kept
        net._rebuild_indices()
        net.metadata["cut_lines"] = str(n_cut)
        net.metadata["cut_segments"] = str(n_seg_cut[0])

    # 併架線の合計の回線数を級へ分けた件数(帳簿は net.mixed_voltage_circuit_fixes)
    try:
        fixes = mixed_circ_fixes
    except NameError:
        fixes = []
    net.mixed_voltage_circuit_fixes = fixes
    net.tees = tees
    net.leadins = [dict(x, sub_name=sub_info[x["sub"]]["name"], sub_uid=sub_info[x["sub"]].get("uid", ""),
                        sub_at=(sub_info[x["sub"]]["lat"], sub_info[x["sub"]]["lon"]))
                   for x in leadins]
    net.idle_facilities = idle          # 電気が流れていないので外した設備(介入#80)
    net.unknown_lines = unknown_lines   # 級の分からない線の級をどう決めたか(介入#86)
    net.crossings = crossings           # 鉄塔を共用しているだけの線を分けた点(介入#94)
    # 同じ敷地の 2 つ目の地物(寄せたもの, 残したもの)(介入#75)
    net.site_twins = [(sub_info[a]["uid"], sub_info[b]["uid"]) for a, b in sorted(site_twins.items())]
    if idle:
        net.metadata["idle_facilities"] = str(len(idle))
    if fixes:
        net.metadata["mixed_voltage_circuit_fixes"] = str(len(fixes))
    if return_geom:
        return net, geom
    return net


def diagnose(region, snap_km=1.5):
    """Build and report connectivity stats (uses networkx)."""
    import networkx as nx

    net = build_network_snapped(region, snap_km=snap_km)
    if net is None:
        print(f"{region}: no data")
        return
    g = nx.Graph()
    real_subs = [s.id for s in net.substations if "_jct_" not in s.id]
    g.add_nodes_from(s.id for s in net.substations)
    for ln in net.transmission_lines:
        g.add_edge(ln.from_substation_id, ln.to_substation_id)
    n_comp = nx.number_connected_components(g)
    # components containing >=1 real substation
    comp_of = {}
    for ci, comp in enumerate(nx.connected_components(g)):
        for n in comp:
            comp_of[n] = ci
    real_comps = set(comp_of[s] for s in real_subs if s in comp_of)
    sizes = sorted((len(c) for c in nx.connected_components(g)), reverse=True)
    largest = sizes[0] if sizes else 0
    iso_real = sum(1 for s in real_subs if g.degree(s) == 0)
    n_jct = sum(1 for s in net.substations if "_jct_" in s.id)
    print(f"{region:9s} snap={snap_km}km | real_subs={len(real_subs)} junctions={n_jct} "
          f"branches={len(net.transmission_lines)} gens={len(net.generators)} | "
          f"total_components={n_comp} real_sub_components={len(real_comps)} "
          f"isolated_real_subs={iso_real} largest_comp={largest} "
          f"coverage={100.0*largest/max(len(net.substations),1):.0f}%")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("regions", nargs="*", default=["okinawa", "shikoku", "hokuriku", "tokyo"])
    ap.add_argument("--snap-km", type=float, default=1.5)
    ap.add_argument("--diagnose", action="store_true")
    args = ap.parse_args()
    regions = args.regions or ["okinawa", "shikoku", "hokuriku", "tokyo"]
    for r in regions:
        diagnose(r, snap_km=args.snap_km)


if __name__ == "__main__":
    main()
