"""SubSLD の構造 DB と node-breaker 観測層の突き合わせ(scripts/compare_station_layers.py)。"""
import os
from pathlib import Path

from scripts.build_station_db import structure_crosswalk
from scripts.build_structures_batch import build_region
from scripts.compare_station_layers import kvi, verdict


def test_transformer_pair_verdicts():
    ladder = {(275, 154), (154, 77)}
    levels = {275, 154, 77}
    assert verdict({(275, 154), (154, 77)}, ladder, levels) == "same"
    assert verdict({(275, 154)}, ladder, levels) == "osm_partial"
    # 西濃・東清水: 梯子は 154 を経由するが、実機は 275/77 の直結
    assert verdict({(275, 154), (275, 77)}, ladder, levels) == "ladder_skips"
    # 構造 DB に無い 6 kV への実機
    assert verdict({(77, 6)}, ladder, levels) == "level_not_in_db"


def test_kv_is_truncated_like_the_structure_db():
    assert kvi(6.6) == 6 and kvi(66.0) == 66 and kvi(275) == 275


def test_crosswalk_reaches_every_structure_site_by_osm_key():
    structures, _c, _r = build_region("okinawa")
    xwalk = structure_crosswalk(Path("data"))
    sids = {sid for v in xwalk.values() for sid in v}
    assert {s.site.site_id for s in structures} <= sids


# ------------------------------------------------------------- 介入 #48
from src.model.site_transformers import link_levels  # noqa: E402


def test_no_observation_is_the_ladder():
    assert link_levels([500, 275, 154]) == [(500, 275, "ladder"), (275, 154, "ladder")]


def test_observed_skip_pair_replaces_the_rung_it_makes_redundant():
    # 西濃: 実機は 275/154 と 275/77。梯子の 154/77 は張らない
    assert link_levels([275, 154, 77], [(275, 154), (275, 77)]) == [
        (275, 154, "osm"), (275, 77, "osm")]


def test_levels_the_observation_does_not_reach_stay_on_the_ladder():
    # 東清水: 実機は 275/77 だけ。154 は孤立させず梯子でつなぐ
    assert link_levels([275, 154, 77], [(275, 77)]) == [(275, 77, "osm"), (275, 154, "ladder")]
    # 東毛: 500/275/154/66 に実機 275/66 → 500/275 と 275/154 は梯子で残す
    assert link_levels([500, 275, 154, 66], [(275, 66)]) == [
        (275, 66, "osm"), (500, 275, "ladder"), (275, 154, "ladder")]


def test_observed_pairs_outside_the_site_levels_are_ignored():
    # 6.6 kV の実機は、6 kV の階級に切り捨てで照合する。階級に無い 22 kV は無視
    assert link_levels([66, 6.6], [(66, 6.6), (66, 22)]) == [(66, 6.6, "osm")]


# ------------------------------------------------------------- 介入 #49
def test_published_pairs_take_precedence_and_keep_their_label():
    # 三河: 公表は 275/154 と 275/77。梯子の 154/77 は張らない
    assert link_levels([275, 154, 77], [(275, 154), (275, 77)], "published") == [
        (275, 154, "published"), (275, 77, "published")]


def test_published_pairs_file_holds_voltage_pairs_only():
    """公表一覧の値は転載不可の社がある。リポジトリに入れるのは電圧の組だけ(台数・容量を入れない)。"""
    import json
    from src.model.site_transformers import PUBLISHED_PATH
    d = json.load(open(PUBLISHED_PATH, encoding="utf-8"))
    allowed = {"name", "regions", "structure_sites", "lat", "lon", "pairs", "utility", "source"}
    for s in d["sites"]:
        assert set(s) <= allowed, set(s) - allowed
        assert all(len(p) == 2 and p[0] > p[1] for p in s["pairs"])


# ------------------------------------------------------------- 介入 #50・#51
def test_pair_capacity_file_holds_aggregates_only():
    """変電所ごとの容量は転載不可の社がある。組ごとの中央値と件数だけを入れる。"""
    import json
    from pathlib import Path
    d = json.load(open(Path(__file__).resolve().parents[1] / "config/transformer_capacity_by_pair.json"))
    for k, v in d["pairs"].items():
        hv, lv = (int(x) for x in k.split("/"))
        assert hv > lv and v["n_sites"] >= 5 and v.get("n_units", 5) >= 5
        assert set(v) - {"unit_median_mva", "n_units"} == {"median_mva", "n_sites"}          # 1 台ぶんの中央値と台数(#92)
    for table in d["median_mva_by_count"].values():                                          # 会社・組・台数ごと(#93)
        assert all(set(row) <= {"1", "2", "3", "4"} for row in table.values())


def test_missing_levels_file_holds_voltage_pairs_only():
    import json
    from src.model.site_transformers import MISSING_LEVELS_PATH
    d = json.load(open(MISSING_LEVELS_PATH, encoding="utf-8"))
    for s in d["sites"]:
        assert set(s) <= {"name", "structure_sites", "pairs"}
        assert all(len(p) == 2 and p[0] > p[1] for p in s["pairs"])


def test_tracked_pair_files_exist_and_missing_one_stops(tmp_path):
    """3 つの組のファイルは追跡している。無いときは黙って空を返さず止める(issue #97)。"""
    import subprocess

    import pytest

    from src.model.site_transformers import (MISSING_LEVELS_PATH, OBSERVED_PATH, PUBLISHED_PATH, _ROOT,
                                             by_region_name, by_structure_site, load_observed)
    tracked = set(subprocess.run(["git", "ls-files", "data"], cwd=_ROOT, capture_output=True,
                                 text=True, check=True).stdout.split("\n"))
    for path in (OBSERVED_PATH, PUBLISHED_PATH, MISSING_LEVELS_PATH):
        assert os.path.relpath(path, _ROOT) in tracked
        assert load_observed(path)
    gone = str(tmp_path / "observed_transformer_pairs.json")
    for fn in (load_observed, by_structure_site, lambda p: by_region_name(str, p)):
        with pytest.raises(FileNotFoundError, match="git checkout"):
            fn(gone)


def test_voltage_correction_follows_the_wrong_voltage_and_reverts():
    from scripts.apply_voltage_corrections import CORRECTIONS, apply, revert
    built = {"nodes": [
        {"id": "x_sub_1@500", "name": "西島根変電所 500kV", "kv": 500.0, "lat": 34.7, "lon": 131.98, "region": "chugoku"},
        {"id": "x_sub_1@275", "name": "西島根変電所 275kV", "kv": 275.0, "lat": 34.7, "lon": 131.98, "region": "chugoku"},
        {"id": "x_sub_2", "name": "三隅町岡見変電所", "kv": 275.0, "lat": 34.78, "lon": 131.92, "region": "chugoku"}],
        "edges": [{"a": [34.7, 131.98], "b": [34.78, 131.92], "kv": 275.0, "name": "西島根~三隅線"},
                  {"a": [34.7, 131.98], "b": [34.9, 132.1], "kv": 500.0, "name": "500kV の線"}]}
    import copy
    before = copy.deepcopy(built)
    assert CORRECTIONS[0]["to_kv"] == 220.0
    apply(built, write_log=lambda *_: None)
    assert [n["kv"] for n in built["nodes"]] == [500.0, 220.0, 220.0]
    assert built["nodes"][1]["id"] == "x_sub_1@220" and built["edges"][1]["kv"] == 500.0
    revert(built, write_log=lambda *_: None)
    assert built == before


def test_pair_capacity_of_exact_nearest_and_missing():
    from src.powerflow.full_from_built import pair_capacity_of
    t = {(154, 66): 381, (110, 66): 114, (275, 77): 570}
    assert pair_capacity_of(t, 154.0, 66.0) == (381.0, "@pairmed")
    # 沖縄の 132/66 kV は公表に容量が無い。下位が同じ 66 kV で、上位の電圧の比がいちばん近い 154/66 で代える
    assert pair_capacity_of(t, 132.0, 66.0) == (381.0, "@pairnear")
    assert pair_capacity_of(t, 66.0, 22.0) == (None, "")


def test_trafo_rating_treats_a_plate_without_unit_count_as_one_unit():
    """整備計画の表の台数は取り替える台数。変電所全体の台数の記録が無い銘板は、1 台ぶんの値とみる(#50 の 2026-12-24 追補)。"""
    from src.powerflow.full_from_built import trafo_rating
    t = {(275, 154): 900}
    one = {"hv_kv": 275.0, "lv_kv": 154.0, "sn_mva": 200.0, "n_parallel": 1, "units_known": False}
    assert trafo_rating(275.0, 154.0, [one], t, 100.0) == (900.0, 1, "@pairmed")
    assert trafo_rating(275.0, 154.0, [{**one, "sn_mva": 1500.0}], t, 100.0) == (1500.0, 1, "@nameplate")
    assert trafo_rating(275.0, 154.0, [{**one, "units_known": True}], t, 100.0) == (200.0, 1, "@nameplate")
    assert trafo_rating(275.0, 154.0, [{**one, "n_parallel": 3, "units_known": True}], t, 100.0) == (200.0, 3, "@nameplate")
    # 組が違う銘板は使わない。中央値も銘板も無ければ、これまでの推定
    assert trafo_rating(275.0, 66.0, [one], t, 137.0) == (137.0, 1, "")
    # 前の扱い(AGJ_PAIR_CAPACITY=direct): 銘板をそのまま使い、中央値は使わない
    assert trafo_rating(275.0, 154.0, [one], t, 100.0, whole=False) == (200.0, 1, "@nameplate")


def test_ladder_transformers_take_the_published_median(monkeypatch):
    """梯子で張った変圧器にも、組ごとの公表容量の中央値を使う(前は 66 kV ならどこも 100 MVA)。"""
    from src.powerflow.full_from_built import build_island_net
    nodes = [{"id": i, "lat": la, "lon": lo, "kv": kv, "sub": 1, "deg": 1, "name": nm, "region": "tokyo", "main": True}
             for i, (la, lo, kv, nm) in enumerate([(36.0, 139.5, 154.0, "甲変電所 154kV"), (36.0, 139.5, 66.0, "甲変電所 66kV"),
                                                    (36.1, 139.5, 154.0, "乙変電所"), (36.0, 139.6, 66.0, "丙変電所")])]
    edges = [{"a": [36.0, 139.5], "b": [36.1, 139.5], "kv": 154.0, "km": 11.1, "name": "甲乙線", "region": "tokyo"},
             {"a": [36.0, 139.5], "b": [36.0, 139.6], "kv": 66.0, "km": 9.0, "name": "甲丙線", "region": "tokyo"}]
    def mva():
        net, _, _ = build_island_net("east", nodes, edges, 50, {}, nameplates=None)
        return [(round(r.sn_mva), r["name"].split("@")[-1]) for _, r in net.trafo.iterrows()]
    try:
        got = mva()
    except (KeyError, TypeError) as e:      # 枝の書式が変わったら、この試験の標本を直す
        raise AssertionError(f"標本の書式が合わない: {e!r}")
    assert got == [(381, "pairmed")]
    monkeypatch.setenv("AGJ_PAIR_CAPACITY", "direct")
    assert mva()[0][0] == 100
