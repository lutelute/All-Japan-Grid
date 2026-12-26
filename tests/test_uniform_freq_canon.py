"""周波数が県内で一意な県にある設備の、50/60 Hz の所属。

介入#38(2026-08-30、正典化 2026-09-03)は、抜き出しの四角い範囲からこぼれた設備(群馬の設備が「中部」になる
など。実測 253 ノード)を県の周波数で直していた。2026-12-23 からは、ビルダーが地物ごとの根拠で所属を決める
(介入#66・#67)ので既定では使わない。ここでは、正典に残る「県と違う島の点」に根拠があることを確かめる。
#38 の計画の関数は、#66・#67 を切ったときのために残している。
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUILT = ROOT / "docs" / "data" / "built" / "all.json"


def _plan():
    from src.powerflow.region_attribution import plan_uniform_freq_flips
    return plan_uniform_freq_flips


def test_plan_only_touches_uniform_frequency_prefectures():
    """混在県のノードは計画に入らない(#42 の担当・#6 のガード維持)。"""
    from src.powerflow.region_attribution import prefecture_of
    nodes = [
        # 群馬(50Hz 一意)座標なのに region=chubu → 是正対象
        {"id": "a", "lat": 36.3900, "lon": 139.0600, "kv": 66.0, "region": "chubu"},
        # 長野(混在県)座標で region=tokyo → 触らない
        {"id": "b", "lat": 36.3480, "lon": 138.5960, "kv": 66.0, "region": "tokyo"},
        # 既に正しい
        {"id": "c", "lat": 35.6900, "lon": 139.7000, "kv": 66.0, "region": "tokyo"},
    ]
    assert prefecture_of(36.39, 139.06) == "群馬県"
    p = _plan()(nodes, [])
    assert set(p["plan"]) == {0}, p["plan"]
    assert p["plan"][0] == "tokyo"


def test_guard_refuses_a_plan_that_adds_island_crossings():
    """島跨ぎエッジが増える計画は適用しない(#42 と同じ切断ガードの考え方)。"""
    from src.powerflow.region_attribution import apply_uniform_freq_flips
    nodes = [{"id": "a", "lat": 36.3900, "lon": 139.0600, "kv": 66.0, "region": "chubu"},
             {"id": "b", "lat": 36.3901, "lon": 139.0601, "kv": 66.0, "region": "chubu"}]
    # a-b は同じ島(west)なので跨がない。a だけ tokyo へ飛ぶと跨ぎが 0→1 に増える
    edges = [{"a": [36.3900, 139.0600], "b": [36.3901, 139.0601], "kv": 66.0}]
    p = _plan()(nodes, edges)
    if p["cross_edges_after"] > p["cross_edges_before"]:
        res = apply_uniform_freq_flips(nodes, edges)
        assert res["applied"] is False
        assert all(n["region"] == "chubu" for n in nodes), "拒否したのに書き換えた"


def test_points_on_the_other_side_have_evidence():
    """県の周波数と違う島にある点は、その周波数の根拠(タグ・会社名)を持つ設備につながっている。"""
    from src.powerflow.freq_membership import SYNC_ISLAND, own_evidence
    from src.powerflow.region_attribution import AREA_FREQ, UNIFORM_FREQ_PREFS, prefecture_of
    if not BUILT.exists():
        pytest.skip("正典が無い")
    d = json.loads(BUILT.read_text(encoding="utf-8"))
    odd = [n for n in d["nodes"]
           if UNIFORM_FREQ_PREFS.get(prefecture_of(n["lat"], n["lon"]), AREA_FREQ[n["region"]])
           != AREA_FREQ[n["region"]]]
    assert len(odd) <= 40, f"県と違う島の点が多すぎる: {len(odd)}"
    props = {}
    for p in sorted((ROOT / "data").glob("*_lines*.geojson")) + sorted((ROOT / "data").glob("*_substations*.geojson")):
        for f in json.loads(p.read_text(encoding="utf-8"))["features"]:
            q = f["properties"]
            props.setdefault(f"{(q.get('osm_type') or 'way')[0]}{q['osm_id']}" if q.get("osm_id") else q.get("agj_id"), q)
    isl = {}
    for n in d["nodes"]:
        isl.setdefault((round(n["lat"], 5), round(n["lon"], 5)), set()).add(SYNC_ISLAND[n["region"]])
    at = defaultdict(list)
    for e in d["edges"]:
        if e.get("tie"):
            continue
        a, b = (tuple(round(x, 5) for x in e[k]) for k in "ab")
        at[a].append((b, e))
        at[b].append((a, e))
    uid = defaultdict(list)
    for n in d["nodes"]:
        uid[(round(n["lat"], 5), round(n["lon"], 5))].append(n.get("uid"))

    def evidence(n):
        """点から同じ島の線をたどって、最初に見つかる根拠。"""
        hz, here = AREA_FREQ[n["region"]], SYNC_ISLAND[n["region"]]
        todo, seen = [(round(n["lat"], 5), round(n["lon"], 5))], set()
        while todo and len(seen) < 400:
            c = todo.pop(0)
            if c in seen:
                continue
            seen.add(c)
            for u in uid[c]:
                if hz in (own_evidence(props.get(u) or {}, c) or ()):
                    return u
            for other, e in at[c]:
                for w in e.get("ways") or ():
                    if hz in (own_evidence(props.get(w) or {}, c) or ()):
                        return w
                if here in isl.get(other, ()):
                    todo.append(other)
        return None

    assert not [(n["id"], n.get("name")) for n in odd if evidence(n) is None]


def test_ledger_can_reverse_every_flip():
    """(#66・#67 を切って流したときの)帳簿だけで to→from の逆再生ができる。"""
    led = ROOT / "docs" / "data" / "fragments" / "uniform_freq_ledger.json"
    if not led.exists():
        pytest.skip("帳簿が無い")
    with open(led, encoding="utf-8") as f:
        d = json.load(f)
    assert d["marker"] == "intervention38"
    assert d["cross_edges_after"] <= d["cross_edges_before"]
    for f_ in d["flips"]:
        for k in ("id", "from", "to", "lat", "lon"):
            assert k in f_, f"逆再生に必要なキーが無い: {k}"
        assert f_["from"] != f_["to"]
