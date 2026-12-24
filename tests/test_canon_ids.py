"""正典の枝の番号(issue #188)と、直流の連系線(介入#28 のうち残した分)。"""
from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from src.powerflow.canon_ids import edge_ids
from src.powerflow.dc_ties import dc_tie_edges

ROOT = Path(__file__).resolve().parents[1]
CANON = ROOT / "docs" / "data" / "built" / "all.json"

A, B, C = (35.0, 135.0), (35.1, 135.0), (35.2, 135.0)
NODES = [{"id": "r_sub_0", "uid": "w10", "lat": 35.0, "lon": 135.0, "sub": 1},
         {"id": "r_sub_1", "uid": "agj:s:r:乙変電所", "lat": 35.1, "lon": 135.0, "sub": 1},
         {"id": "r_jct", "lat": 35.2, "lon": 135.0, "sub": 0}]


def _edge(a, b, kv, *ways, name=""):
    return {"a": list(a), "b": list(b), "kv": kv, "ways": list(ways), "name": name, "path": [list(a), list(b)]}


EDGES = [_edge(B, A, 154.0, "w300"), _edge(A, B, 154.0, "w200"), _edge(A, B, 66.0, "w100"), _edge(B, C, 0, "w400")]


def test_id_is_made_of_both_ends_and_the_class():
    assert edge_ids(NODES, EDGES) == ["agj:s:r:乙変電所~w10@154#2", "agj:s:r:乙変電所~w10@154",
                                      "agj:s:r:乙変電所~w10@66", "35.20000,135.00000~agj:s:r:乙変電所@0"]


def test_id_does_not_depend_on_order_direction_or_names():
    want = {tuple(e["ways"]): i for e, i in zip(EDGES, edge_ids(NODES, EDGES))}
    rng = random.Random(1)
    for _ in range(5):
        nodes = [dict(n, name=str(rng.random()), id=f"x{rng.random()}") for n in rng.sample(NODES, len(NODES))]
        edges = [dict(e, name=str(rng.random()), a=e["b"], b=e["a"], path=e["path"][::-1])
                 for e in rng.sample(EDGES, len(EDGES))]
        assert {tuple(e["ways"]): i for e, i in zip(edges, edge_ids(nodes, edges))} == want


def test_new_parallel_line_does_not_renumber_the_older_one():
    """OSM の way の番号は、あとから描いた線ほど大きい。線が増えても、前からある線の番号は変わらない。"""
    before = edge_ids(NODES, EDGES[1:2])[0]
    assert edge_ids(NODES, [EDGES[0], EDGES[1]])[1] == before


def test_every_branch_of_the_canon_has_its_own_id():
    canon = json.loads(CANON.read_text(encoding="utf-8"))
    ids = [e["id"] for e in canon["edges"]]
    assert all(ids) and len(ids) == len(set(ids))
    assert ids == edge_ids(canon["nodes"], canon["edges"])
    named = [n for n in canon["nodes"] if n.get("sub")]
    assert sum(bool(n.get("uid")) for n in named) >= 0.99 * len(named), "番号の無い変電所が増えた"


def test_dc_ties_are_two_sections_between_their_stations(monkeypatch):
    canon = json.loads(CANON.read_text(encoding="utf-8"))
    ties = [e for e in canon["edges"] if e.get("dc_tie")]
    assert len(ties) == 2 and all(e["disclosure"] and len(e["path"]) > 2 for e in ties)
    assert len(dc_tie_edges(canon["nodes"])) == 2
    at = {(round(n["lat"], 5), round(n["lon"], 5)) for n in canon["nodes"] if n.get("sub")}
    assert all(tuple(e[k]) in at for e in ties for k in "ab")
    assert dc_tie_edges([n for n in canon["nodes"] if n.get("uid") != "w109850439"]) != []        # 片方だけ残る
    assert dc_tie_edges(NODES) == []                                                              # 地域を限って組んだとき
    monkeypatch.setenv("AGJ_DC_TIES", "off")
    assert dc_tie_edges(canon["nodes"]) == []


def test_ids_reach_the_power_flow_net():
    pytest.importorskip("pandapower")
    import src.powerflow.full_from_built as F
    canon = json.loads(CANON.read_text(encoding="utf-8"))
    net, _, st = F.build_island_net("okinawa", json.loads(json.dumps(canon["nodes"])), canon["edges"], 60.0, {},
                                    nameplates=None)
    known = {e["id"] for e in canon["edges"]}
    line_ids = [i for i in net.line["canon_id"] if i]
    assert line_ids and set(line_ids) <= known
    assert set(net.bus["canon_id"]) - {""} <= {n["id"] for n in canon["nodes"]}
