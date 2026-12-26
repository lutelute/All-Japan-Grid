"""open-keitouzu の対応表の id を、版の座標と名前から今の正典の id へ引き直す(2026-10-24)。"""
import json
from pathlib import Path

import pytest

from src.topology.keitouzu_ids import IdRebaser, _dist_m, anchor_path, load_anchor, norm_name

ROOT = Path(__file__).resolve().parents[1]
VERSION = "ajg-v1.6.0"


def _node(i, lat, lon, kv, region, name):
    return {"id": i, "lat": lat, "lon": lon, "kv": kv, "region": region, "name": name}


def test_norm_name_drops_company_kv_and_suffix():
    assert norm_name("九州電力 到津変電所") == norm_name("到津変電所 66kV") == "到津"
    assert norm_name("電力設備訓練施設 275kV") != norm_name("北相模変電所 275kV")


def test_name_wins_over_a_closer_other_facility(monkeypatch):
    # 取り直しで重心が 340 m 動いた変電所。18 m 先の別の施設ではなく、同じ名前を選ぶ
    anchor = {"tokyo_sub_20@275": {"lat": 35.53448, "lon": 139.36807, "kv": 275.0,
                                   "region": "tokyo", "name": "北相模変電所 275kV"}}
    monkeypatch.setattr("src.topology.keitouzu_ids.load_anchor", lambda v: anchor)
    nodes = [_node("tokyo_sub_496@275", 35.53464, 139.36809, 275.0, "tokyo", "電力設備訓練施設 275kV"),
             _node("tokyo_sub_535@275", 35.53257, 139.36508, 275.0, "tokyo", "北相模変電所 275kV"),
             _node("tokyo_sub_535@66", 35.53257, 139.36508, 66.0, "tokyo", "北相模変電所 66kV")]
    rb = IdRebaser(nodes)
    assert rb.resolve("tokyo_sub_20@275", VERSION) == "tokyo_sub_535@275"


def test_one_letter_names_are_matched_by_name_too(monkeypatch):
    # 沖縄の「曙変電所」。位置が線の頂点から敷地の中心へ 377 m 直ったとき、座標(300 m)だけでは引けなかった
    anchor = {"okinawa_sub_50": {"lat": 26.24286, "lon": 127.6919, "kv": 66.0, "region": "okinawa", "name": "曙変電所"}}
    monkeypatch.setattr("src.topology.keitouzu_ids.load_anchor", lambda v: anchor)
    nodes = [_node("okinawa_sub_49", 26.24083, 127.68872, 66.0, "okinawa", "曙変電所"),
             _node("okinawa_sub_77", 26.24500, 127.69600, 66.0, "okinawa", "勢理客変電所")]
    assert IdRebaser(nodes).resolve("okinawa_sub_50", VERSION) == "okinawa_sub_49"


def test_same_region_twin_preferred(monkeypatch):
    anchor = {"kyushu_sub_1": {"lat": 33.0, "lon": 130.0, "kv": 66.0, "region": "kyushu", "name": "X変電所"}}
    monkeypatch.setattr("src.topology.keitouzu_ids.load_anchor", lambda v: anchor)
    nodes = [_node("chugoku_sub_9@66", 33.0, 130.0, 66.0, "chugoku", "X変電所 66kV"),
             _node("kyushu_sub_7@66", 33.0, 130.0, 66.0, "kyushu", "X変電所 66kV")]
    assert IdRebaser(nodes).resolve("kyushu_sub_1", VERSION) == "kyushu_sub_7@66"


def test_without_anchor_falls_back_to_same_id(monkeypatch):
    monkeypatch.setattr("src.topology.keitouzu_ids.load_anchor", lambda v: {})
    rb = IdRebaser([_node("a", 0.0, 0.0, 66.0, "r", "A")])
    assert rb.resolve("a", "other") == "a" and rb.resolve("zz", "other") is None


@pytest.mark.skipif(not anchor_path(VERSION).exists(), reason="版の座標の表が無い")
def test_anchor_rebases_every_id_onto_the_same_place():
    nodes = json.loads((ROOT / "docs/data/built/all.json").read_text(encoding="utf-8"))["nodes"]
    by_id = {n["id"]: n for n in nodes}
    anchor = load_anchor(VERSION)
    rb = IdRebaser(nodes)
    renamed = []
    for old, a in anchor.items():
        cur = rb.resolve(old, VERSION)
        assert cur is not None, old
        n = by_id[cur]
        if norm_name(a["name"]) != norm_name(n.get("name")):
            renamed.append((old, a["name"], n.get("name"), round(_dist_m(a["lat"], a["lon"], n["lat"], n["lon"]))))
    # 名前の合わないものも、場所は同じ(200 m 以内)。表記の違い(多摩/多磨・英語名)のほかは、住所から付けた名前を
    # 公表の名前に改めたもの(うるま市変電所→栄野比変電所など、2026-12-26)。同じ名前のものは 10-24 で 650/657、いま 613/657
    assert not [r for r in renamed if r[3] > 200]
    assert len(renamed) <= 0.08 * len(anchor), renamed[:10]
