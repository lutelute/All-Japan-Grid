"""介入#57(変電所でない点に変圧器を張らない)のゲート。

合成の系統(沖縄の陸の上の座標)で build_island_net を通し、
  - 同じ座標に電圧の違う点がある分岐点も、1 つの点に電圧の違う線がつながる分岐点も、変圧器を作らない
  - 変電所なら、これまでどおり変圧器でつなぐ
  - 範囲を台帳の点だけにしたとき(junction_cuts="ledger")は、台帳に無い点は昔のまま
  - 電圧の分からない点は、着いている相手の電圧で解く(介入#86)
を確かめる。あわせて本物の台帳が正典の変電所でない点だけを指していることを確かめる。
"""
from __future__ import annotations

import json
import os

import pytest

pytest.importorskip("pandapower")
nx = pytest.importorskip("networkx")

import src.powerflow.full_from_built as F  # noqa: E402
from src.powerflow import junction_cuts as JC  # noqa: E402

LAT, LON = 26.33, 127.80   # 沖縄市のあたり(陸の上。territory の再属性で okinawa のまま)


def _node(lat, lon, kv, name, sub=0):
    return {"id": f"okinawa_jct_{lat:.4f}:{lon:.4f}:{kv:.0f}", "lat": lat, "lon": lon, "kv": kv, "main": True,
            "deg": 1, "sub": sub, "name": name, "region": "okinawa"}


def _edge(a, b, kv, name):
    return {"a": [a["lat"], a["lon"]], "b": [b["lat"], b["lon"]], "kv": kv, "par": 1, "main": True, "name": name,
            "path": [[a["lat"], a["lon"]], [b["lat"], b["lon"]]]}


def _toy():
    """c1 = 132 kV 線と 66 kV 線が同じ座標を通る(点は電圧ごとに別)。c2 = 132 kV の点に 66 kV の線が 2 本
    (1 本は電圧不明で、名前が 66 kV の線と同じ)がつながる(点は 1 つ)。"""
    c1h, c1l = _node(LAT, LON, 132.0, "c1h"), _node(LAT, LON, 66.0, "c1l")
    a, b = _node(LAT + 0.02, LON, 132.0, "a"), _node(LAT - 0.02, LON, 132.0, "b")
    c = _node(LAT, LON + 0.02, 66.0, "c")
    c2 = _node(LAT + 0.05, LON + 0.03, 132.0, "c2")
    d = _node(LAT + 0.07, LON + 0.03, 132.0, "d")
    e, f = _node(LAT + 0.05, LON + 0.05, 66.0, "e"), _node(LAT + 0.05, LON + 0.01, 0.0, "f")
    nodes = [c1h, c1l, a, b, c, c2, d, e, f]
    edges = [_edge(a, c1h, 132.0, "幹線"), _edge(c1h, b, 132.0, "幹線"), _edge(c1l, c, 66.0, "支線"),
             _edge(d, c2, 132.0, "幹線2"), _edge(c2, e, 66.0, "楠線"), _edge(c2, f, 0.0, "楠線")]
    return nodes, edges


def _ledger(tmp_path, pts):
    p = tmp_path / "junction_misconnects.json"
    p.write_text(json.dumps({"items": [{"no": i, "lat": la, "lon": lo, "adopt": True}
                                       for i, (la, lo) in enumerate(pts)]}), encoding="utf-8")
    return str(p)


def _build(nodes, edges, jc):
    return F.build_island_net("okinawa", json.loads(json.dumps(nodes)), edges, 60.0, {}, junction_cuts=jc,
                              nameplates=None)


def _comp_of(net):
    g = nx.Graph()
    g.add_nodes_from(int(b) for b in net.bus.index)
    for _, r in net.line.iterrows():
        g.add_edge(int(r.from_bus), int(r.to_bus))
    for _, r in net.trafo.iterrows():
        g.add_edge(int(r.hv_bus), int(r.lv_bus))
    names = net.bus["name"]
    comp = {}
    for i, cc in enumerate(nx.connected_components(g)):
        for b in cc:
            comp[str(names[b])] = i
    return comp


def test_transformers_are_built_only_at_substations(tmp_path, monkeypatch):
    """変圧器は変電所にある。線が交差するだけの所では、線は自分の電圧のまま通り過ぎる。"""
    monkeypatch.setattr(JC, "LEDGER_PATH", _ledger(tmp_path, []))
    nodes, edges = _toy()
    net, _, st = _build(nodes, edges, True)
    assert len(net.trafo) == 0 and st["n_junction_cuts"] == 2
    comp = _comp_of(net)
    assert comp["a"] == comp["b"] != comp["c"]        # c1: 132 kV の線は続き、66 kV の線とは切れる
    assert comp["d"] == comp["f"] != comp["e"]        # c2: 電圧不明の線は、正典のとおり 132 kV の点に着いたまま
    for n in nodes:
        n["sub"] = int(n["name"] in ("c1h", "c1l", "c2"))
    net, _, st = _build(nodes, edges, True)
    assert len(net.trafo) == 2 and st["n_junction_cuts"] == 0


@pytest.mark.parametrize("jc", [True, "ledger", False])
def test_yard_without_a_transformer(tmp_path, monkeypatch, jc):
    """変圧器が無いと分かっている敷地(介入#87)。変電所の母線でも、132 kV と 66 kV をつながない。"""
    monkeypatch.setattr(JC, "LEDGER_PATH", _ledger(tmp_path, []))
    nodes, edges = _toy()
    for n in nodes:
        if n["name"] in ("c1h", "c1l"):
            n.update(sub=1, no_transformer=1)
    nodes, edges = [n for n in nodes if n["lon"] == LON or n["name"] in ("c", "c1l")], edges[:3]
    net, _, _ = _build(nodes, edges, jc)
    comp = _comp_of(net)
    assert len(net.trafo) == 0 and comp["a"] == comp["b"] != comp["c"]
    monkeypatch.setenv("AGJ_NO_TRANSFORMER", "off")
    net, _, _ = _build(nodes, edges, jc)
    assert len(net.trafo) == 1 and _comp_of(net)["a"] == _comp_of(net)["c"]


def test_unknown_line_takes_the_voltage_of_what_it_is_joined_to():
    """132 kV の幹線の先に電圧の分からない線が続く。行き先の変電所までは 132 kV で解き、変圧器は作らない。"""
    a, j = _node(LAT + 0.02, LON, 132.0, "a", sub=1), _node(LAT, LON, 132.0, "j")
    x, y = _node(LAT - 0.02, LON, 0.0, "x"), _node(LAT - 0.04, LON, 0.0, "y", sub=1)
    far, end = _node(LAT, LON + 0.05, 0.0, "far"), _node(LAT, LON + 0.07, 0.0, "end")
    edges = [_edge(a, j, 132.0, "幹線"), _edge(j, x, 0.0, "続き"), _edge(x, y, 0.0, "続き"), _edge(far, end, 0.0, "離れ")]
    net, bus_of, _ = _build([a, j, x, y, far, end], edges, True)
    assert [float(net.bus.at[bus_of[i], "vn_kv"]) for i in range(6)] == [132.0, 132.0, 132.0, 132.0, 66.0, 66.0]
    assert len(net.trafo) == 0 and len({c for n, c in _comp_of(net).items() if n in "ajxy"}) == 1


def test_unknown_point_is_not_merged_into_a_real_66kv_point():
    """66 kV の線と、電圧の分からない線の塔の座標が同じでも、1 つのバスにしない。変電所の中なら一番高い母線と同じ。"""
    k, u = _node(LAT, LON, 66.0, "k"), _node(LAT, LON, 0.0, "u")
    b, c = _node(LAT, LON + 0.02, 66.0, "b"), _node(LAT + 0.02, LON, 0.0, "c")
    edges = [_edge(k, b, 66.0, "支線"), _edge(u, c, 0.0, "名無し")]
    comp = _comp_of(_build([k, u, b, c], edges, True)[0])
    assert comp["k"] == comp["b"] != comp["c"] == comp["u"]
    hv = _node(LAT, LON, 132.0, "hv", sub=1)
    net, bus_of, _ = _build([dict(k, sub=1), dict(u, sub=1), b, c, hv], edges, True)
    assert bus_of[1] == bus_of[4] != bus_of[0] and len(net.trafo) == 1


def test_outside_the_ledger_both_junctions_get_transformers(tmp_path, monkeypatch):
    nodes, edges = _toy()
    monkeypatch.setattr(JC, "LEDGER_PATH", _ledger(tmp_path, []))
    net, _, st = _build(nodes, edges, "ledger")
    assert st["n_junction_cuts"] == 0
    assert len(net.trafo) == 2                       # c1 の同じ座標の変圧器 + c2 の #43a
    assert st["n_implicit_stepdown"] == 1
    comp = _comp_of(net)
    assert comp["a"] == comp["c"]                     # c1: 132 kV と 66 kV が変圧器でつながる
    assert comp["d"] == comp["e"] == comp["f"]        # c2: #43a の変圧器でつながる


def test_ledger_points_get_no_transformer_and_lines_keep_their_voltage(tmp_path, monkeypatch):
    nodes, edges = _toy()
    monkeypatch.setattr(JC, "LEDGER_PATH", _ledger(tmp_path, [(LAT, LON), (LAT + 0.05, LON + 0.03)]))
    net, _, st = _build(nodes, edges, "ledger")
    assert st["n_junction_cuts"] == 2
    assert len(net.trafo) == 0 and st["n_implicit_stepdown"] == 0
    comp = _comp_of(net)
    assert comp["a"] == comp["b"] != comp["c"]        # 132 kV の線は続き、66 kV の線とは切れる
    assert comp["d"] != comp["e"]                     # c2: 66 kV の線は 132 kV の点から分かれる
    assert comp["e"] == comp["f"]                     # 電圧不明の「楠線」は同じ名前の 66 kV の線と同じバス
    led = {r["lat"]: r for r in st["junction_cuts_ledger"]}
    r2 = led[round(LAT + 0.05, 5)]
    assert r2["created"] == [{"bus": r2["created"][0]["bus"], "kv": 66.0}]
    assert sorted(m["name"] for m in r2["moved"]) == ["楠線", "楠線"]
    # 線の本数は変わらない(変圧器を消すだけ)
    net0, _, _ = _build(nodes, edges, False)
    assert len(net.line) == len(net0.line)


def test_flag_off_is_the_old_builder(tmp_path, monkeypatch):
    nodes, edges = _toy()
    monkeypatch.setattr(JC, "LEDGER_PATH", _ledger(tmp_path, [(LAT, LON)]))
    net_off, _, st_off = _build(nodes, edges, False)
    monkeypatch.setattr(JC, "LEDGER_PATH", _ledger(tmp_path, []))
    net_empty, _, _ = _build(nodes, edges, "ledger")
    assert st_off["n_junction_cuts"] == 0
    assert len(net_off.bus) == len(net_empty.bus) and len(net_off.trafo) == len(net_empty.trafo)


def test_real_ledger_points_are_canon_junctions():
    """当てる点に、正典の変電所(sub=1)は無い。外した点には理由がある。

    2026-12-24: 級ごとに線を分けて組むようになり(#73・#74・#76)、台帳の 13 点のうち 5 点は線が交差するだけの
    ただの通過点に戻って、正典の点が無くなった。残る点も、どれも変電所ではない。"""
    pts = JC.load_cut_points()
    assert len(pts) == 13          # 写真と OSM の way で確かめた 17 か所のうち、推し量りの見かけ 3・変圧器の無い写し 1 を除く
    with open(JC.LEDGER_PATH, encoding="utf-8") as fh:
        allit = json.load(fh)["items"]
    assert all(it["kind"] in ("crossing", "duplicate") for it in pts.values())
    assert all(it.get("not_adopted_why") for it in allit if not it["adopt"])
    with open(F.BUILT, encoding="utf-8") as fh:
        db = json.load(fh)
    at = {}
    for n in db["nodes"]:
        at.setdefault((round(n["lat"], 5), round(n["lon"], 5)), []).append(n)
    still = 0
    for c, it in pts.items():
        here = at.get(c, [])
        still += bool(here)
        assert not any(n.get("sub") == 1 for n in here), it["no"]
        assert len(it["kvs"]) >= 2
        assert os.path.basename(it["photo"]).startswith(it["region"])
    assert still == 8, f"正典に点の残る台帳の行が {still} 件(座標の書き方が変わっていないか)"


def test_unknown_kv_override_from_ledger(tmp_path, monkeypatch):
    """台帳の点ごとの指定(unknown_kv)は、範囲を台帳の点だけにしたときに、同じ名前・一番高い電圧の決まりより先に効く。"""
    nodes, edges = _toy()
    edges = [dict(e, name=("新城線" if e["name"] == "楠線" and not e["kv"] else e["name"])) for e in edges]
    p = tmp_path / "jm.json"
    p.write_text(json.dumps({"items": [{"no": 2, "lat": LAT + 0.05, "lon": LON + 0.03, "adopt": True,
                                        "unknown_kv": {"新城線": 66.0}}]}), encoding="utf-8")
    monkeypatch.setattr(JC, "LEDGER_PATH", str(p))
    net, _, st = _build(nodes, edges, "ledger")
    comp = _comp_of(net)
    assert comp["e"] == comp["f"] != comp["d"]        # 指定どおり 66 kV の側へ
    p.write_text(json.dumps({"items": [{"no": 2, "lat": LAT + 0.05, "lon": LON + 0.03, "adopt": True}]}),
                 encoding="utf-8")
    net2, _, _ = _build(nodes, edges, "ledger")
    comp2 = _comp_of(net2)
    assert comp2["d"] == comp2["f"] != comp2["e"]     # 指定が無ければ一番高い電圧(132 kV)の側へ



def test_ledger_is_not_used_for_all_junctions(tmp_path, monkeypatch):
    """変電所でない点の全部に当てるとき(既定)は、台帳の点ごとの指定を使わない(線のデータの級で決める)。"""
    nodes, edges = _toy()
    p = tmp_path / "jm.json"
    p.write_text(json.dumps({"items": [{"no": 2, "lat": LAT + 0.05, "lon": LON + 0.03, "adopt": True,
                                        "unknown_kv": {"楠線": 66.0}}]}), encoding="utf-8")
    monkeypatch.setattr(JC, "LEDGER_PATH", str(p))
    _, _, st = _build(nodes, edges, True)
    assert st["junction_cuts_ledger"] and all(r["auto"] for r in st["junction_cuts_ledger"])
