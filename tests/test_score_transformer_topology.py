"""全国の変圧器台帳での採点(scripts/score_transformer_topology.py)の照合部分。"""
import json

from scripts.score_transformer_topology import export_pair_capacity, load_registry, site_norm


def test_site_names_from_both_sides_meet():
    assert site_norm("九州電力 木佐木変電所") == site_norm("木佐木") == "木佐木"
    assert site_norm("西濃変電所(2)") == site_norm("西濃") == "西濃"
    assert site_norm("大間町変電所_2") == "大間町"
    assert site_norm("新綾部変電所") != site_norm("綾部変電所")


def test_three_winding_rows_expand_to_pairs(tmp_path):
    p = tmp_path / "r.csv"
    p.write_text("utility,agj_region,substation_raw,substation_norm,hv_kv,lv_kv,tv_kv\n"
                 "okinawa,okinawa,X変電所,X,66,22,13.8\n"
                 "tokyo,tokyo,東毛,東毛,275,66,\n", encoding="utf-8")
    r = load_registry(p)
    assert r[("okinawa", "X")] == {"": {(66, 22), (66, 13), (22, 13)}}          # 一覧の地区("" = 書いていない)ごと
    assert r[("tokyo", "東毛")] == {"": {(275, 66)}}


def test_capacity_statistics_need_five_substations(tmp_path):
    """公表の値は転載できない会社があるので、5 変電所に満たない組・台数の中央値は書かない。"""
    head = "utility,agj_region,source_file,substation_raw,substation_norm,hv_kv,lv_kv,n_units,capacity_value\n"
    rows = [f"tohoku,tohoku,a.csv,{i}変電所,{i},154,66,2,{200 + 10 * i}\n" for i in range(5)]
    rows += [f"tohoku,tohoku,a.csv,{i}変電所,{i},66,6.6,1,{10 + i}\n" for i in range(4)] + [f"tohoku,tohoku,a.csv,{i}変電所,{i},66,6.6,2,{30 + i}\n" for i in range(5, 10)]
    csv_path, out = tmp_path / "r.csv", tmp_path / "o.json"
    csv_path.write_text(head + "".join(rows), encoding="utf-8")
    export_pair_capacity(csv_path, out)
    got = json.loads(out.read_text(encoding="utf-8"))
    assert got["pairs"]["154/66"] == {"median_mva": 220, "n_sites": 5, "unit_median_mva": 110.0, "n_units": 10}
    assert got["median_mva_by_count"] == {who: {"66/6": {"2": 37.0}} for who in ("tohoku", "national")}      # 1 台は 4 か所だけ
