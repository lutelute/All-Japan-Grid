"""Phase 3 (全面改修): 全国連結性の単一権威 src.powerflow.connectivity の不変条件。

national.py(潮流)と built_view_all / build_editor_data(表示)が同一権威を消費する
ことで「Pages島色=潮流の島=census」を構造的に一致させる。合成入力で核心規則を高速検証:
  - 4周波数同期島(east 50Hz / west 60Hz)は近接でも AC stitch されない(非同期)
  - 越境 stitch は同一電圧階級のみ(~110m)
  - OCCTO AC タイの定義は national.load_interconnections に一本化(6本)
"""
import pytest

from src.powerflow.connectivity import REGION_ISLAND, compute_connectivity, pick_class
from src.powerflow.national import ISLANDS, load_interconnections


def test_region_island_map_matches_islands():
    """REGION_ISLAND は ISLANDS の反転(単一の正)。"""
    for isl, (regs, _f) in ISLANDS.items():
        for r in regs:
            assert REGION_ISLAND[r] == isl


def test_east_west_not_ac_merged():
    """東(tokyo,50Hz)と西(chubu,60Hz)は ~7m 同電圧でも別島=AC連結しない。"""
    nodes = [
        {"id": "e", "lat": 35.00000, "lon": 138.00000, "kv": 500, "region": "tokyo", "name": "E"},
        {"id": "w", "lat": 35.00005, "lon": 138.00005, "kv": 500, "region": "chubu", "name": "W"},
    ]
    conn = compute_connectivity(nodes, [])
    assert conn["island_of"][(35.0, 138.0)] == "east"
    assert conn["island_of"][(35.00005, 138.00005)] == "west"
    # 別島なので別グラフ=stitchされず、各島1ノードの単独成分(各々その島のmain)
    assert conn["meta"]["components"]["east"] == 1
    assert conn["meta"]["components"]["west"] == 1
    assert conn["meta"]["n_stitch"] == 0


def test_cross_region_same_vclass_stitched():
    """同一島の越境近接・同電圧階級は stitch して1成分(タイの無い chubu+kyushu で分離検証)。"""
    nodes = [
        {"id": "a", "lat": 37.0, "lon": 140.0, "kv": 500, "region": "chubu", "name": "A"},
        {"id": "b", "lat": 37.00005, "lon": 140.00005, "kv": 500, "region": "kyushu", "name": "B"},
    ]
    conn = compute_connectivity(nodes, [])
    assert conn["meta"]["components"]["west"] == 1
    assert conn["meta"]["n_stitch"] >= 1


def test_cross_region_diff_vclass_not_stitched():
    """同一島の越境近接でも電圧階級が違えば stitch しない(変圧器結合は別経路)。

    chubu+kyushu は直接タイが無いので、stitch 規則を単独で検証できる。
    """
    nodes = [
        {"id": "a", "lat": 37.0, "lon": 140.0, "kv": 500, "region": "chubu", "name": "A"},
        {"id": "b", "lat": 37.00005, "lon": 140.00005, "kv": 66, "region": "kyushu", "name": "B"},
    ]
    conn = compute_connectivity(nodes, [])
    assert conn["meta"]["components"]["west"] == 2
    assert conn["meta"]["n_stitch"] == 0


def test_ac_tie_connects_same_island_pair():
    """OCCTO AC タイ(ic_002 東北-東京)が同一島の region 対を連結する。"""
    nodes = [
        {"id": "a", "lat": 37.5, "lon": 140.9, "kv": 500, "region": "tohoku", "name": "相馬変電所"},
        {"id": "b", "lat": 37.0, "lon": 140.5, "kv": 500, "region": "tokyo", "name": "新いわき変電所"},
    ]
    conn = compute_connectivity(nodes, [])
    # 離れていてもタイで連結(stitchは効かない距離)→ east 1成分・n_tie>=1
    assert conn["meta"]["n_tie"] >= 1
    assert conn["meta"]["components"]["east"] == 1


def test_ac_tie_definitions_single_source():
    """ACタイ定義は national.load_interconnections に一本化(6本・東北東京+西内)。

    2026-08-19 正本化(介入#33)で 7→6: ic_005 中部北陸間は南福光BTB(非同期)、
    ic_007 関西四国間は紀伊水道直流(HVDC)と判明して AC から外れ、欠落していた
    ic_010 北陸関西間(越前嶺南線)が加わった。非同期側は 4 本になる。
    """
    ac, asyncs = load_interconnections()
    assert len(ac) == 6
    assert len(asyncs) == 4
    ids = {t["id"] for t in ac}
    assert "ic_002" in ids  # 東北-東京


def _cross(sub, **attrs):
    """154 kV の線 A—X—B と 66 kV の線 C—X—D が座標 X で重なる。sub=1 なら X は変電所。"""
    x = (36.0, 140.0)
    node = lambda q, kv, sub=0: {"id": f"{q}{kv}", "lat": q[0], "lon": q[1], "kv": kv, "sub": sub,  # noqa: E731
                                 "region": "tokyo", "name": "", **(attrs if q == x else {})}
    a, b, c, d, far = (36.1, 140.0), (35.9, 140.0), (36.0, 140.1), (36.0, 139.9), (36.2, 140.0)
    nodes = [node(x, 154.0, sub), node(x, 66.0, sub), node(a, 154.0), node(b, 154.0), node(far, 154.0),
             node(c, 66.0), node(d, 66.0)]
    edges = [{"a": list(p), "b": list(q), "kv": kv} for p, q, kv in
             ((a, x, 154.0), (x, b, 154.0), (far, a, 154.0), (c, x, 66.0), (x, d, 66.0))]
    return x, c, compute_connectivity(nodes, edges)


def test_lines_crossing_at_a_tower_are_not_connected():
    """線が交差するだけの塔では、電圧の違う線はつながっていない(介入#57)。変電所なら変圧器でつながる。"""
    x, c, conn = _cross(sub=0)
    assert conn["meta"]["components"]["east"] == 2
    on_main = conn["on_main"]
    assert on_main("tokyo", x, 154.0) and not on_main("tokyo", x, 66.0)     # 同じ座標でも、66 kV の点は本系統でない
    assert not on_main("tokyo", c, 66.0) and not on_main("chubu", x, 154.0)
    assert on_main("tokyo", list(x), 0)                                     # 電圧の分からない枝は一番高い電圧の点に着く
    x, c, conn = _cross(sub=1)
    assert conn["meta"]["components"]["east"] == 1 and conn["on_main"]("tokyo", x, 66.0)


def test_lines_meeting_in_a_yard_without_a_transformer_are_not_connected(monkeypatch):
    """変圧器が無いと分かっている敷地では、変電所でも電圧の違う線はつながっていない(介入#87)。"""
    x, c, conn = _cross(sub=1, no_transformer=1)
    assert conn["meta"]["components"]["east"] == 2 and not conn["on_main"]("tokyo", x, 66.0)
    assert conn["on_main"]("tokyo", x, 154.0) and conn["on_main"]("tokyo", x, 0)
    monkeypatch.setenv("AGJ_NO_TRANSFORMER", "off")
    assert _cross(sub=1, no_transformer=1)[2]["meta"]["components"]["east"] == 1


@pytest.mark.parametrize("kv,classes,want", [
    (66, {66.0, 154.0}, 66.0), (0, {66.0, 154.0}, 154.0), (0, {0.0, 154.0}, 0.0), (77, {66.0, 275.0}, 66.0), (66, {0.0}, 0.0)])
def test_edge_end_is_read_by_its_voltage(kv, classes, want):
    assert pick_class(kv, classes) == want
