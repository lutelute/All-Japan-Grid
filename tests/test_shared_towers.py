"""鉄塔を共用しているだけの 2 本の線をつながない(介入#94、2026-12-24)。

OSM は、2 本の線が同じ鉄塔に載る所を 1 つの頂点で描く。前は同じ級の線が頂点を共有すれば 1 点とみていたので、
通り抜けているだけの線どうしが電気的につながり、公表に無い分岐ができていた。
"""
import json
from collections import defaultdict
from pathlib import Path

import pytest

from src.powerflow import snapped_topology as st, way_sections

ROOT = Path(__file__).resolve().parents[1]
LAT, LON = 1 / 110.95, 1 / 91.2                 # 緯度 35 度での、1 km あたりの緯度・経度


def _at(east_km, north_km):
    return [round(135.0 + east_km * LON, 7), round(35.0 + north_km * LAT, 7)]


T = _at(0, 0)                                   # 2 本の線が載る鉄塔
ENDS = {"W": _at(-4, 0), "E": _at(4, 0), "S": _at(0, -4), "N": _at(0, 4)}


def _way(name, *points, osm_id, **props):
    p = {"power": "line", "voltage": "66000", "circuits": "2", "osm_id": osm_id, "osm_type": "way", **props}
    if name:
        p["name"] = name
    return {"type": "Feature", "properties": p,
            "geometry": {"type": "LineString", "coordinates": [list(q) for q in points]}}


def _yard(name, lon, lat, half_km=0.03):
    x, y = half_km * LON, half_km * LAT
    ring = [[lon - x, lat - y], [lon + x, lat - y], [lon + x, lat + y], [lon - x, lat + y], [lon - x, lat - y]]
    return {"type": "Feature", "properties": {"power": "substation", "name": f"{name}変電所", "voltage": "66000",
                                              "osm_id": 900 + ord(name[0]), "osm_type": "way"},
            "geometry": {"type": "Polygon", "coordinates": [ring]}}


def _build(tmp_path, ways, yards=None, **kw):
    """小さな網を組む。返すのは (網, 変電所の id → 名前)。"""
    yards = yards or ENDS
    d = tmp_path / "data"
    d.mkdir(exist_ok=True)
    fc = lambda f: json.dumps({"type": "FeatureCollection", "features": f})      # noqa: E731
    (d / "testreg_substations.geojson").write_text(fc([_yard(k, *p) for k, p in yards.items()]))
    (d / "testreg_lines.geojson").write_text(fc(ways))
    return st.build_network_snapped("testreg", data_dir=str(d), **kw), {f"testreg_sub_{i}": k for i, k in enumerate(yards)}


def _groups(tmp_path, ways, yards=None, **kw):
    """小さな網を組み、線でつながっている変電所の組を返す(例: {"EW", "NS"})。"""
    net, names = _build(tmp_path, ways, yards, **kw)
    near = defaultdict(set)
    for ln in net.transmission_lines:
        a, b = (e.split("@")[0] for e in (ln.from_substation_id, ln.to_substation_id))
        near[a].add(b)
        near[b].add(a)
    out = set()
    for start in names:
        seen, todo = set(), [start]
        while todo:
            x = todo.pop()
            if x not in seen:
                seen.add(x)
                todo += near[x]
        out.add("".join(sorted(k for i, k in names.items() if i in seen)))
    return out


def _spans(tmp_path, ways, yards=None, **kw):
    """小さな網の線を、{(変電所の名前か "-", 同じく): {(線名, 回線数)}} で返す("-" は鉄塔)。"""
    net, names = _build(tmp_path, ways, yards, **kw)
    out = defaultdict(set)
    for ln in net.transmission_lines:
        ends = sorted(names.get(e.split("@")[0], "-") for e in (ln.from_substation_id, ln.to_substation_id))
        out[tuple(ends)].add((ln.name, ln.num_parallel))
    return dict(out)


@pytest.fixture(autouse=True)
def _default_rule(monkeypatch):
    monkeypatch.delenv("AGJ_CROSSINGS", raising=False)
    monkeypatch.delenv("AGJ_SHARED_WAYS", raising=False)


EW = ("甲線", ENDS["W"], T, ENDS["E"])
NS = ("乙線", ENDS["S"], T, ENDS["N"])


def test_two_lines_that_only_share_a_tower_stay_apart(tmp_path, monkeypatch):
    ways = [_way(*EW, osm_id=1), _way(*NS, osm_id=2)]
    assert _groups(tmp_path, ways) == {"EW", "NS"}
    monkeypatch.setenv("AGJ_CROSSINGS", "join")                  # 前の決まり: 頂点を共有すれば 1 点
    assert _groups(tmp_path, ways) == {"ENSW"}


def test_lines_marked_as_joined_meet_at_the_tower(tmp_path):
    """公表の接続で本当につながっている 2 本には、両方に joined_at を付ける。片方だけでは相手が決まらない。"""
    mark = {"joined_at": json.dumps([T])}
    assert _groups(tmp_path, [_way(*EW, osm_id=1, **mark), _way(*NS, osm_id=2, **mark)]) == {"ENSW"}
    assert _groups(tmp_path, [_way(*EW, osm_id=1, **mark), _way(*NS, osm_id=2)]) == {"EW", "NS"}


def test_mark_joins_only_the_marked_lines(tmp_path):
    """同じ鉄塔を 3 本が通り抜けるとき、印のある 2 本だけがつながる。"""
    ends = {**ENDS, "P": _at(-3, -3), "Q": _at(3, 3)}
    mark = {"joined_at": [T]}
    ways = [_way(*EW, osm_id=1, **mark), _way(*NS, osm_id=2, **mark), _way("丙線", ends["P"], T, ends["Q"], osm_id=3)]
    assert _groups(tmp_path, ways, ends) == {"ENSW", "PQ"}


def test_branch_that_ends_at_the_tower_is_connected(tmp_path):
    ways = [_way(*EW, osm_id=1), _way("乙線", ENDS["S"], T, osm_id=2)]
    assert _groups(tmp_path, ways) == {"ESW", "N"}


def test_small_loop_at_the_end_of_a_branch_is_still_an_end(tmp_path):
    """枝線の先が、鉄塔のまわりで小さな輪を描いて同じ頂点へ戻っていても、そこで終わる線とみる。"""
    loop = [ENDS["S"], T, _at(0.03, 0.02), _at(-0.03, 0.02), T, _at(0.02, 0.01)]
    assert _groups(tmp_path, [_way(*EW, osm_id=1), _way("乙線", *loop, osm_id=2)]) == {"ESW", "N"}


def test_short_tail_counts_only_when_it_reaches_a_substation():
    """鉄塔から先が 100 m 未満の線は、そこで終わる線とみる。その先で変電所に着くなら、通り抜けている。"""
    track = [(35.0 - 4 * LAT, 135.0), (35.0, 135.0), (35.0 + 0.09 * LAT, 135.0)]
    assert st._line_arms(track, ["J:s", "J:t", "S|n"])["J:t"] == (2, None)
    n, heading = st._line_arms(track, ["J:s", "J:t", "J:n"])["J:t"]
    assert n == 1 and abs(heading) == pytest.approx(180, abs=1)   # 残る向きは南(線の来た側)


def test_line_drawn_as_two_ways_that_meet_at_the_tower(tmp_path):
    """同じ線名の 2 つの端が反対を向いていれば 1 本の線。同じ向きなら、回線ごとに 1 本ずつ描いた枝線。"""
    split = [_way("乙線", ENDS["S"], T, osm_id=2), _way("乙線", T, ENDS["N"], osm_id=3)]
    assert _groups(tmp_path, [_way(*EW, osm_id=1), *split]) == {"EW", "NS"}
    twin = [_way("乙線", ENDS["S"], T, osm_id=2), _way("乙線", _at(0.02, -4), _at(0.02, -2), T, osm_id=3)]
    assert _groups(tmp_path, [_way(*EW, osm_id=1), *twin]) == {"ESW", "N"}


def test_lines_that_share_a_name_are_one_line(tmp_path):
    ways = [_way("甲線;乙線", *EW[1:], osm_id=1), _way(*NS, osm_id=2)]
    assert _groups(tmp_path, ways) == {"ENSW"}


def test_nameless_end_is_not_separated(tmp_path):
    """線名の無い端は、どの線の枝か分からない。前と同じに、その点でつなぐ。"""
    ways = [_way(*EW, osm_id=1), _way(*NS, osm_id=2), _way(None, T, _at(2, 2), osm_id=3)]
    assert _groups(tmp_path, ways) == {"ENSW"}


def test_busbar_is_never_split(tmp_path):
    ways = [_way("甲線", *EW[1:], osm_id=1, line="busbar"), _way(*NS, osm_id=2)]
    assert _groups(tmp_path, ways) == {"ENSW"}


def test_arms_and_headings():
    track = [(35.0, 135.0 + k * LON) for k in (-2, 0, 2)]
    assert st._line_arms(track, ["J:w", "J:t", "J:e"])["J:t"] == (2, None)
    n, heading = st._line_arms(track[:2], ["J:w", "J:t"])["J:t"]
    assert n == 1 and heading == pytest.approx(-90, abs=1)       # 端から西へ出ていく


def test_joined_points_reads_the_three_forms():
    """[経度, 緯度]・[経度, 緯度, 線名]・[経度, 緯度, 線名, 相手の線名]。線名つきの印は、その名前の線にだけ効く。"""
    assert st._joined_points([[135.0, 35.0]]) == st._joined_points("[[135.0, 35.0]]") == [(135.0, 35.0, None)]
    named = [[135.0, 35.0, "甲線"], [135.0, 35.0, "乙線-2", "丙線"]]
    assert st._joined_points(named, "甲線") == [(135.0, 35.0, None)]
    assert st._joined_points(named, "乙線-1") == [(135.0, 35.0, "丙")]
    assert st._joined_points(named, "丁線") == st._joined_points("35.0;135.0") == st._joined_points(None) == []


# ── 1 本の way に並べて描いた 2 本の線 ───────────────────────────────────────
A, B = _at(-1, 0), _at(1, 0)                    # この間を、甲線と乙線が同じ鉄塔で並んで通る
PAIR = {"W": _at(-4, 0), "E": _at(4, 0), "S": _at(-1, -4), "N": _at(1, 4)}


def _pair(**middle):
    """甲線は W–A–B–E、乙線は S–A–B–N。A–B は 1 本の way に 2 本の線を書いてある。"""
    return [_way("甲線", PAIR["W"], A, osm_id=1), _way("乙線", PAIR["S"], A, osm_id=2),
            _way("甲線;乙線", A, B, osm_id=3, **middle),
            _way("甲線", B, PAIR["E"], osm_id=4), _way("乙線", B, PAIR["N"], osm_id=5)]


@pytest.mark.parametrize("middle", [
    {"circuits": "4", "line_circuits": "2;2"},                              # 公表の表から入れた、線ごとの回線数
    {"voltage": "66000;66000", "circuits": "2;2"},                          # 電圧と回線数が、線の数だけ並ぶ
    {"voltage": "66000;66000", "circuits": "4"},                            # 合計を、並びの数で等分できる
])
def test_two_lines_drawn_as_one_way_stay_two_lines(tmp_path, monkeypatch, middle):
    assert _groups(tmp_path, _pair(**middle), PAIR) == {"EW", "NS"}
    monkeypatch.setenv("AGJ_SHARED_WAYS", "join")                            # この直しだけを切る
    assert _groups(tmp_path, _pair(**middle), PAIR) == {"ENSW"}


def test_way_without_the_circuits_of_each_line_is_not_divided(tmp_path):
    """合計(4 回線)だけでは、どちらの線が何回線か分からない。1 本のまま組む。"""
    assert _groups(tmp_path, _pair(circuits="4"), PAIR) == {"ENSW"}


def test_circuits_of_each_line_follow_the_line(tmp_path):
    spans = _spans(tmp_path, _pair(circuits="3", line_circuits="1;2"), PAIR)
    assert {n for (a, b), x in spans.items() for n in x} >= {("甲線", 2), ("乙線", 2)}
    parts = st._lines_on_way({"name": "甲線;乙線", "voltage": "66000", "circuits": "3", "line_circuits": "1;2", "cables": "9"})
    assert [(p["name"], p["circuits"], p["_src:circuits"], p.get("cables")) for p in parts] == [
        ("甲線", "1", "utility_disclosure", None), ("乙線", "2", "utility_disclosure", None)]


def test_what_counts_as_one_line_on_a_way():
    """回線の番号・区間の番号だけが違う名前は 1 本の線。級の違う線は、前からの併架の扱いのまま。"""
    way = lambda **p: [(q["name"], q["voltage"], q.get("circuits")) for q in st._lines_on_way(p)]      # noqa: E731
    for name in ("甲線1L;甲線2L", "甲線-1;甲線-2"):
        assert way(name=name, voltage="66000", circuits="2", line_circuits="1;1") == [(name, "66000", "2")]
    assert way(name="甲線;乙線", voltage="154000;66000", circuits="2;2") == [("甲線;乙線", "154000;66000", "2;2")]
    assert way(name="甲線;乙線;丙線", voltage="154000;66000;66000", circuits="2;1;2") == [
        ("甲線", "154000", "2"), ("乙線", "66000", "1"), ("丙線", "66000", "2")]


def test_pair_is_not_joined_where_the_way_ends(tmp_path):
    """並んだ 2 本が、別々の way へ分かれる鉄塔。way はそこで終わるが、2 本の線は互いにつながらない。"""
    ways = [_way("甲線;乙線", PAIR["W"], T, osm_id=1, circuits="4", line_circuits="2;2"),
            _way("甲線", T, PAIR["E"], osm_id=2), _way("乙線", T, PAIR["N"], osm_id=3)]
    spans = _spans(tmp_path, ways, PAIR)
    assert spans == {("E", "W"): {("甲線", 2)}, ("N", "W"): {("乙線", 2)}}


def test_pair_goes_on_in_a_way_that_carries_both(tmp_path):
    """先の way に片方の線名しか無くても、回線数が 2 本の合計あれば、両方の線が載っている。"""
    ways = [_way("甲線;乙線", PAIR["W"], T, osm_id=1, circuits="4", line_circuits="2;2"),
            _way("甲線", T, PAIR["E"], osm_id=2, circuits="4")]
    net, names = _build(tmp_path, ways, PAIR)
    assert sum(ln.num_parallel for ln in net.transmission_lines
               if "W" in {names.get(e.split("@")[0]) for e in (ln.from_substation_id, ln.to_substation_id)}) == 4
    assert _groups(tmp_path, ways, PAIR) == {"EW", "N", "S"}


def test_branch_at_the_end_of_a_pair_joins_everything(tmp_path):
    """どの線の枝か分からない枝線が着く鉄塔では、分けない。"""
    ways = [*_pair(circuits="4", line_circuits="2;2"), _way("丙線", B, _at(4, -4), osm_id=6)]
    assert _groups(tmp_path, ways, {**PAIR, "P": _at(4, -4)}) == {"ENPSW"}


# ── 鉄塔でつながる相手が分かっている線 ───────────────────────────────────────
def test_branch_with_a_known_partner_leaves_the_other_line_alone(tmp_path):
    """枝線の相手が公表の表で分かれば、同じ鉄塔を通り抜けるもう 1 本の線は離れる。"""
    ends = {**ENDS, "P": _at(-3, -3)}
    ways = [_way(*EW, osm_id=1), _way(*NS, osm_id=2)]
    assert _groups(tmp_path, [*ways, _way("丙線", ends["P"], T, osm_id=3)], ends) == {"ENPSW"}
    mark = {"joined_at": [[*T, "丙線", "甲線"]]}
    assert _groups(tmp_path, [*ways, _way("丙線", ends["P"], T, osm_id=3, **mark)], ends) == {"EPW", "NS"}


def test_nameless_line_can_have_a_partner(tmp_path):
    ends, mark = {**ENDS, "P": _at(-3, -3)}, {"joined_at": [T]}
    ways = [_way(*EW, osm_id=1, **mark), _way(*NS, osm_id=2), _way(None, ends["P"], T, osm_id=3, **mark)]
    assert _groups(tmp_path, ways, ends) == {"EPW", "NS"}


# ── 途切れて描かれた線 ───────────────────────────────────────────────────
def test_line_goes_on_through_a_short_way(tmp_path):
    """数十 m の短い way では、線がそこで終わるようにも、横へ向くようにも見える。その先の way まで見て決める。"""
    jog = _at(-0.02, 0.02)
    ways = [_way("甲線", ENDS["W"], T, osm_id=1), _way("甲線", T, jog, osm_id=2), _way("甲線", jog, ENDS["E"], osm_id=3)]
    assert _groups(tmp_path, [*ways, _way(*NS, osm_id=4)]) == {"EW", "NS"}
    track = [(35.0, 135.0), (jog[1], jog[0])]
    ahead = [(jog[1], jog[0]), (35.0, 135.0 + 4 * LON)][1:]
    assert st._line_arms(track, ["J:t", "J:u"])["J:t"][1] == pytest.approx(-45, abs=2)           # それだけを見ると北西
    assert st._line_arms(track, ["J:t", "J:u"], ((), ahead))["J:t"][1] == pytest.approx(90, abs=2)   # 続きは東
    assert st._line_arms(track, ["J:t", "J:u"], ((), ahead))["J:u"][0] == 1                       # 手前は 28 m だけ


def test_line_redrawn_beside_the_tower_is_one_line(tmp_path):
    """片方の線だけが、頂点を共有せず数 m 離れた所から描き直してある。"""
    ways = [_way("甲線", ENDS["W"], T, osm_id=1), _way("甲線", _at(0.012, 0.001), ENDS["E"], osm_id=2), _way(*NS, osm_id=3)]
    assert _groups(tmp_path, ways) == {"EW", "NS"}


def test_loop_into_one_substation_is_a_branch(tmp_path):
    """鉄塔から変電所へ引き込んで折り返す線(π 引込)は、その鉄塔では枝線。"""
    loop = _way("乙線", ENDS["S"], T, _at(0.02, -0.5), _at(0.01, -4), osm_id=2)
    assert _groups(tmp_path, [_way(*EW, osm_id=1), loop]) == {"ESW", "N"}


def test_order_of_the_lines_does_not_change_the_points():
    """分けた点の番号は線名の順。地域の抜き出しごとに線の並びが違っても、同じ線は同じ点になる。"""
    names = {1: "乙", 2: "甲", 3: "丙"}
    at = lambda order: {names[fi]: i for (_, fi), i in st._apart(      # noqa: E731
        {"J:t:66.0": {fi: 2 for fi in order}}, lambda fi, jk: frozenset([names[fi]]), {}, {}).items()}
    assert at([1, 2, 3]) == at([3, 1, 2]) == {"乙": 1, "甲": 2}       # 丙が 0(線名の順のはじめ)


# ── 線名 ─────────────────────────────────────────────────────────────
def test_public_name_wins_even_if_the_old_mark_is_left():
    """仮の名前を公表の名前に替えたあと、_name_source に仮の印だけが残っている線がある。"""
    mark = {"name": "甲線", "_name_source": "endpoints"}
    assert not isinstance(st._marked_name(mark), st._PublicName)
    assert isinstance(st._marked_name({**mark, "_src:name": "utility_disclosure"}), st._PublicName)
    assert type(st._marked_name({"name": "甲線"})) is str                                      # OSM の名前


def test_name_that_stays_when_two_lines_become_one():
    made, public = st._MadeName("A変電所~B変電所線"), st._PublicName("甲線")
    assert st._better_name("leadin", made) == made and st._better_name(made, "leadin") == made
    assert st._better_name(made, public) == public and st._better_name(public, "乙線") == public
    assert st._both_names("甲線", "乙線") == "甲線;乙線" and st._both_names("甲線", "leadin") == "甲線"


def test_branch_of_a_shared_tower_carries_only_the_names_of_its_class():
    assert st._name_of_class("甲線;乙線", [275.0, 66.0], ["甲線", "乙線"], 66.0) == "乙線"
    assert st._name_of_class("甲線;乙線;丙線", [275.0, 66.0, 66.0], ["甲線", "乙線", "丙線"], 66.0) == "乙線;丙線"
    assert st._name_of_class("甲線", [275.0, 66.0], ["甲線"], 66.0) == "甲線"                      # 数が合わなければ、そのまま


# ── 潮流の網に移すとき ───────────────────────────────────────────────────────
@pytest.mark.parametrize("lines,left", [
    ([("甲線", 154.0, 1), ("乙線", 154.0, 2)], [1, 2]),                            # 同じ鉄塔の別の線
    ([("甲線", 154.0, 1), ("甲線-2", 154.0, 2)], [2]),                             # 隣の区域のデータにもある同じ線
    ([("甲線", 154.0, 1), ("", 154.0, 2)], [2]),                                   # 名前の無い写し
    ([("", 0.0, 2), ("甲線", 154.0, 1), ("乙線", 154.0, 1)], [1, 2]),              # 電圧の分からない写し(先に並んでいても)
    ([("丙線", 0.0, 1), ("甲線", 154.0, 1)], [1]),                                 # 同じ。書いてある名前が違っても写し
    ([("甲線", 154.0, 1), ("乙線", 66.0, 1)], [1, 1])])                             # 級の違う線
def test_net_keeps_two_lines_of_a_tower_and_drops_copies(lines, left):
    """両端も道筋も同じ枝は、同じ線を 2 つの区域から取り出した写しなら 1 本にし、同じ鉄塔の別の線なら残す(線名で見分ける)。"""
    F = pytest.importorskip("src.powerflow.full_from_built")
    a, b = [26.33, 127.80], [26.35, 127.80]
    nodes = [{"id": f"{n}@{kv}", "uid": n, "lat": at[0], "lon": at[1], "kv": kv, "main": True, "deg": 1, "sub": 1, "name": n,
              "region": "okinawa"} for n, at in (("x", a), ("y", b)) for kv in (154.0, 66.0)]
    edges = [{"a": a, "b": b, "kv": kv, "par": par, "main": True, "name": name, "path": [a, b]} for name, kv, par in lines]
    net, _, _ = F.build_island_net("okinawa", nodes, edges, 60.0, {}, nameplates=None)
    assert sorted(net.line["parallel"]) == left


# ── 実データ ─────────────────────────────────────────────────────────────
def _towers():
    """実データの線を、区間・線ごとに分けて、{鉄塔(4 桁): {線の番号: 線名の集合}} と、印の一覧にする。"""
    at, marks = defaultdict(lambda: defaultdict(set)), []
    for path in sorted((ROOT / "data").glob("*_lines*.geojson")):
        for f in json.loads(path.read_text(encoding="utf-8"))["features"]:
            p = f["properties"]
            if f["geometry"]["type"] != "LineString" or p.get("service_state") == "out_of_service":
                continue
            key = p.get("osm_id") or p.get("agj_id")
            for part in way_sections.split_feature(f):
                for line in st._lines_on_way(part["properties"]):
                    for x, y, *_ in part["geometry"]["coordinates"]:
                        at[round(x, 4), round(y, 4)][key] |= {st._own_line_name(n) for n in st._line_name_list(line.get("name"))}
            value = p.get("joined_at") or ()
            for m in json.loads(value) if isinstance(value, str) else value:
                marks.append((key, p, m))
    return at, marks


def test_every_mark_names_lines_that_pass_its_tower():
    """印は線の頂点の上にあり、書いてある線も相手の線も、その鉄塔を通る。"""
    at, marks = _towers()
    assert len({(round(m[0], 4), round(m[1], 4)) for _, _, m in marks}) >= 90
    alone = defaultdict(set)
    for key, p, m in marks:
        here = at[round(m[0], 4), round(m[1], 4)]
        assert key in here, (key, m)
        assert len(m) < 3 or st._own_line_name(m[2]) in here[key], (key, m)
        assert len(m) < 4 or any(st._own_line_name(m[3]) in names for names in here.values()), (key, m)
        assert p.get("_src:joined_at") == "utility_disclosure" or p.get("supplement_source"), key
        if len(m) < 4:
            alone[round(m[0], 4), round(m[1], 4)].add((key, m[2] if len(m) == 3 else None))
    assert all(len(v) >= 2 for v in alone.values()), [k for k, v in alone.items() if len(v) < 2]     # 1 本だけの印は何もつながない


def test_circuits_of_each_line_add_up_to_the_way():
    """data/ の line_circuits の合計は、その way(区間)の回線数と同じ。線名の数とも合う。区間に書いていない欄は way の値。"""
    n = 0
    for path in sorted((ROOT / "data").glob("*_lines*.geojson")):
        for f in json.loads(path.read_text(encoding="utf-8"))["features"]:
            for own in [{}, *way_sections.parse(f["properties"].get(way_sections.KEY))]:
                p = {**f["properties"], **own}
                if (own or p).get("line_circuits"):
                    each = [int(x) for x in p["line_circuits"].split(";")]
                    lines = {st._own_line_name(x) for x in st._line_name_list(p["name"])}
                    total = int(p.get("circuits") or int(p["cables"]) // 3)       # circuits の無い way は電線の本数 ÷ 3(網と同じ読み方)
                    assert sum(each) == total and len(each) == len(lines) >= 2, (p.get("osm_id"), p["name"])
                    n += 1
    assert n > 900


def test_lines_that_only_share_a_tower_are_apart_in_the_canon():
    """公表の接続で確かめた例: 275 kV の北葛城線と熊野幹線、66 kV の JR 桃野岡部線と上毛幹線は、交わるだけでつながらない。"""
    built = json.loads((ROOT / "docs" / "data" / "built" / "all.json").read_text(encoding="utf-8"))
    at = defaultdict(lambda: defaultdict(set))
    for e in built["edges"]:
        for end in (tuple(e["a"]), tuple(e["b"])):
            for name in str(e.get("name") or "").replace("/", ";").split(";"):
                at[end, e["kv"]][name.strip()].add(e["id"])
    subs = {(n["lat"], n["lon"]) for n in built["nodes"] if n.get("sub")}
    for one, other in (("北葛城線", "熊野幹線"), ("JR桃野岡部線", "上毛幹線"), ("奥多々良木線", "播磨線"), ("狭山線", "旭ヶ丘線")):
        together = [end for (end, _kv), names in at.items() if end not in subs and one in names and other in names]
        assert any(one in names for names in at.values()) and any(other in names for names in at.values()), (one, other)
        assert not together, (one, other, together)
