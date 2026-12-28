"""線の回線数(介入#85)。併架の合計の分け方と、つなぎ合わせた線の回線数。

OSM は ``voltage=275000;66000`` ``circuits=6`` のように、併架線の回線数を合計で書く。以前のビルダーは合計を
上位電圧に全部付け(下位は 1 回線)ており、275 kV が 6 回線ぶんの容量を持つことになっていた(実際は香取線 2 +
湖南線 4)。いまは、級ごとの数が書いてあればそれを、合計しか無ければ「上の級から 2 回線ずつ、残りは下の級」。
昔の「同じ線路の単一電圧の区間から読む」方法(_circuit_evidence)は AGJ_CIRCUIT_RULE=legacy のときだけ使う。
"""
import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pytest  # noqa: E402

from powerflow.snapped_topology import (  # noqa: E402
    _circuit_evidence, _circuits_by_class, _is_synthetic_line_name, _line_name_list,
    _run_circuits, _split_total, _voltage_class_list,
)


def test_voltage_class_list_keeps_tag_order():
    assert _voltage_class_list("275000;66000") == [275.0, 66.0]
    assert _voltage_class_list("66000;275000") == [66.0, 275.0]
    assert _voltage_class_list("275000") == [275.0]
    assert _voltage_class_list(None) == []


def test_line_name_list_splits_both_separators():
    assert _line_name_list("香取線 / 湖南線") == ["香取線", "湖南線"]
    assert _line_name_list("秦浜線;湘南線") == ["秦浜線", "湘南線"]
    assert _line_name_list("香取線") == ["香取線"]
    assert _line_name_list(None) == []


@pytest.mark.parametrize("raw, names", [
    ("第一福島線・第二福島線", ["第一福島線", "第二福島線"]), ("小川線,小川線-2", ["小川線", "小川線-2"]),
    ("甲線;乙線・丙線", ["甲線", "乙線", "丙線"]),
    ("仙台A,B線", None), ("宗谷1号線・2号線", None), ("東名・名神線", None),        # 片が自分の名前になっていない
    ("新生駒本町線、本町南線、本町北線", None)])                                    # 一覧が、続けて通る 1 本の線をこう書く
def test_names_joined_with_a_middle_dot_are_split_only_when_each_is_a_line(raw, names):
    assert _line_name_list(raw) == (names or [raw])


def test_evidence_only_from_single_voltage_ways():
    props = [
        {"voltage": "275000", "name": "香取線", "circuits": "2"},
        {"voltage": "275000", "name": "香取線", "circuits": "2"},
        {"voltage": "66000", "name": "湖南線", "circuits": "4"},
        {"voltage": "66000", "name": "湖南線", "circuits": "4"},
        # 併架の way 自身は証拠にしない(これが数え過ぎの元)
        {"voltage": "275000;66000", "name": "香取線 / 湖南線", "circuits": "6"},
    ]
    ev = _circuit_evidence(props)
    assert ev == {("香取線", 275.0): 2, ("湖南線", 66.0): 4}


def test_evidence_needs_min_support():
    """1 本だけの way は証拠にしない(端部の 1 回線を全線に広げないため)。"""
    one = [{"voltage": "77000", "name": "勧進橋東線", "circuits": "1"}]
    assert _circuit_evidence(one) == {}
    two = one * 2
    assert _circuit_evidence(two) == {("勧進橋東線", 77.0): 1}


def test_evidence_needs_circuits_tag():
    """circuits タグの無い way は証拠にしない(cables 由来の推定は使わない)。"""
    props = [{"voltage": "154000", "name": "甲線", "cables": "6"}] * 3
    assert _circuit_evidence(props) == {}


def test_evidence_takes_max_not_majority():
    """値が割れたら最大値。端部の 1 回線 way が本線に勝たないように。"""
    props = [
        {"voltage": "500000", "name": "富津火力線", "circuits": "1"},
        {"voltage": "500000", "name": "富津火力線", "circuits": "1"},
        {"voltage": "500000", "name": "富津火力線", "circuits": "1"},
        {"voltage": "500000", "name": "富津火力線", "circuits": "2"},
    ]
    assert _circuit_evidence(props)[("富津火力線", 500.0)] == 2
    tie = [
        {"voltage": "154000", "name": "乙線", "circuits": "1"},
        {"voltage": "154000", "name": "乙線", "circuits": "2"},
    ]
    assert _circuit_evidence(tie)[("乙線", 154.0)] == 2


def test_evidence_ignores_multi_name_ways():
    """名前が複数ある way は電圧との対応が取れないので証拠にしない。"""
    props = [{"voltage": "154000", "name": "甲線;乙線", "circuits": "4"}] * 3
    assert _circuit_evidence(props) == {}


def test_synthetic_names_are_not_evidence():
    """実名の無い線に付けた合成名は、別々の線路が同名になるので証拠にしない。"""
    assert _is_synthetic_line_name("東北電力ネットワーク 66.0kV線")
    assert _is_synthetic_line_name("由利本荘市変電所~鳥海町下直根変電所線")
    assert not _is_synthetic_line_name("香取線")
    props = [{"voltage": "66000", "name": "東北電力ネットワーク 66.0kV線",
              "circuits": "6"}] * 50
    assert _circuit_evidence(props) == {}


# ── 級ごとに書かれた回線数(介入#85) ─────────────────────────────────────────
@pytest.mark.parametrize("props,by_class", [
    ({"voltage": "154000;66000", "circuits": "2;4"}, {154.0: 2, 66.0: 4}),
    ({"voltage": "66000;154000", "circuits": "4;2"}, {154.0: 2, 66.0: 4}),     # 電圧の並びの順に読む
    ({"voltage": "66000;66000", "circuits": "2;2"}, {66.0: 4}),                 # 同じ級が 2 つなら足す
    ({"voltage": "154000;66000", "cables": "6;12"}, {154.0: 2, 66.0: 4}),
    ({"voltage": "154000;66000", "circuits": "6"}, {}),                         # 合計だけでは級が分からない
    ({"voltage": "154000", "circuits": "2"}, {}),
    ({"voltage": "500000", "circuits": "1/3"}, {}),
    ({"voltage": "154000;66000", "circuits": "2;x"}, {}),
    ({"voltage": "154000;66000"}, {}),
    # 同じ級を繰り返す並びは、線(か回線)の数え上げ。合計が並びの数で割り切れれば等分する
    ({"voltage": "77000;77000;22000", "circuits": "3"}, {77.0: 2, 22.0: 1}),
    ({"voltage": "154000;66000;66000", "circuits": "6"}, {154.0: 2, 66.0: 4}),
    ({"voltage": "66000;66000", "cables": "12"}, {66.0: 4}),
    ({"voltage": "110000;110000;66000", "circuits": "4"}, {}),                  # 割り切れなければ決めない
])
def test_counts_listed_like_the_voltages_are_read_per_class(props, by_class):
    assert _circuits_by_class(props) == by_class


@pytest.mark.parametrize("classes,total,split", [
    ([275.0, 66.0], 6, {275.0: 2, 66.0: 4}),                # 香取線 2 + 湖南線 4
    ([154.0, 66.0], 4, {154.0: 2, 66.0: 2}),
    ([154.0, 66.0], 3, {154.0: 2, 66.0: 1}),
    ([154.0, 66.0], 2, {154.0: 1, 66.0: 1}),
    ([500.0, 275.0, 66.0], 8, {500.0: 2, 275.0: 2, 66.0: 4}),
    ([500.0, 275.0, 66.0], 4, {500.0: 2, 275.0: 1, 66.0: 1}),
    ([154.0, 66.0], 1, {}), ([154.0], 4, {}), ([154.0, 0.0], 4, {})])
def test_total_of_a_shared_line_goes_two_to_each_upper_class(classes, total, split):
    assert _split_total(classes, total) == split


@pytest.mark.parametrize("runs,n", [
    ({(True, 2): 75.0, (True, 4): 1.5}, 2),                 # 変電所の手前の短い併架の区間が、線ぜんぶの数にならない
    ({(True, 1): 3.0, (False, 2): 40.0}, 1),                # 根拠のある区間があれば、その中で決める
    ({(True, 1): 5.0, (True, 2): 5.0}, 2),
    ({(False, 1): 40.0, (False, 2): 0.3}, 2)])              # どこにも根拠が無ければ最大値
def test_joined_line_takes_the_count_of_its_longest_known_stretch(runs, n):
    assert _run_circuits(runs) == n


@pytest.mark.parametrize("circuits,rule,parallels", [
    ("2;4", None, {154.0: 2, 66.0: 4}),
    ("6", None, {154.0: 2, 66.0: 4}),
    ("6", "legacy", {154.0: 6, 66.0: 1})])          # 以前: 合計は主の級、下の級は 1 回線
def test_builder_gives_each_class_its_own_count(tmp_path, monkeypatch, circuits, rule, parallels):
    import json
    from src.powerflow.snapped_topology import build_network_snapped
    if rule:
        monkeypatch.setenv("AGJ_CIRCUIT_RULE", rule)

    def point(lat, name, num):
        return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [135.0, lat]},
                "properties": {"power": "substation", "voltage": "154000;66000", "name": name,
                               "osm_type": "node", "osm_id": num}}

    line = {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[135.0, 35.0], [135.0, 35.1]]},
            "properties": {"power": "line", "voltage": "154000;66000", "circuits": circuits, "osm_type": "way", "osm_id": 9}}
    for name, feats in (("substations", [point(35.0, "甲", 1), point(35.1, "乙", 2)]), ("lines", [line])):
        (tmp_path / f"testreg_{name}.geojson").write_text(json.dumps({"features": feats}))
    net = build_network_snapped("testreg", data_dir=str(tmp_path))
    got = {ln.voltage_kv: ln.num_parallel for ln in net.transmission_lines if "_xfmr_" not in ln.id}
    assert got == parallels


@pytest.mark.parametrize("disclosed,osm,parallel", [(None, None, 2), ("off", None, 1), (None, "4", 2), ("off", "4", 4)])
def test_counts_from_the_public_tables_can_be_switched_off(tmp_path, monkeypatch, disclosed, osm, parallel):
    """公表の表から入れた回線数(印は _src:circuits = utility_disclosure)は、環境変数で使わないようにできる。
    公表の値に直す前の OSM のタグの値(_osm:circuits)があれば、そこへ戻る。"""
    import json
    from src.powerflow.snapped_topology import build_network_snapped
    if disclosed:
        monkeypatch.setenv("AGJ_DISCLOSED_CIRCUITS", disclosed)
    subs = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [135.0, lat]},
             "properties": {"power": "substation", "voltage": "66000", "name": n, "osm_type": "node", "osm_id": i}}
            for i, (lat, n) in enumerate([(35.0, "甲"), (35.1, "乙")], 1)]
    line = {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[135.0, 35.0], [135.0, 35.1]]},
            "properties": {"power": "line", "voltage": "66000", "circuits": "2", "_src:circuits": "utility_disclosure",
                           "osm_type": "way", "osm_id": 9, **({"_osm:circuits": osm} if osm else {})}}
    for name, feats in (("substations", subs), ("lines", [line])):
        (tmp_path / f"testreg_{name}.geojson").write_text(json.dumps({"features": feats}))
    net = build_network_snapped("testreg", data_dir=str(tmp_path))
    assert [ln.num_parallel for ln in net.transmission_lines] == [parallel]
