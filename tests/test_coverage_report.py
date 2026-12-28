"""The coverage report must surface authoritative-vs-synthetic honestly.

It is the tool that makes the data's limits *measurable*, so these tests pin
that it always names the share backed by the operators' published tables AND the
synthetic-electrical limitation — a regression here would let the tool overstate the model.
"""

from scripts.coverage_report import gather, render
from src.cli import build_parser

_SAMPLE = {
    "db": "x.db",
    "raw": {"substations": 7750, "lines": 41660, "plants": 23288},
    "published": {"lines": 18747, "substations": 4812},
    "published_fields": {("lines", "name"): 14701, ("lines", "frequency"): 7545, ("lines", "circuits"): 4257,
                         ("lines", "voltage"): 3350, ("substations", "listed_voltage"): 4812},
    "p03_plants": 0,
    "by_source": [("legacy_marker", 213953), ("utility_disclosure", 34988),
                  ("overpass_db", 20)],
}


def test_render_reports_authoritative_share_and_limits():
    out = render(_SAMPLE)
    assert "18,747  (45.0%)" in out and "4,812  (62.1%)" in out      # 公表で裏付けた割合
    assert "55.0%" in out and "37.9%" in out                         # 残りは OSM か規則
    assert "authoritative: 一般送配電事業者の公表資料" in out           # provenance tag on the source
    assert "KNOWN LIMITATION" in out                                 # synthetic R/X/B disclosed
    assert "SYNTHETIC" in out
    assert "P03" not in out                                          # 使っていないものは名前も出さない


def test_render_zero_authoritative_is_still_honest():
    d = dict(_SAMPLE, published={}, published_fields={}, by_source=[("legacy_marker", 213953)])
    out = render(d)
    assert "0  (0.0%)" in out and "100.0%" in out
    assert "KNOWN LIMITATION" in out


def test_old_db_with_p03_rows_is_flagged():
    """国土数値情報 P03 は非商用。古い DB に行が残っていたら、作り直すように言う。"""
    out = render(dict(_SAMPLE, p03_plants=3109))
    assert "P03" in out and "3,109" in out and "non-commercial" in out


def test_gather_counts_by_region_and_feature(tmp_path):
    import sqlalchemy as sa

    from src.db.grid_db import GridDatabase
    path = str(tmp_path / "g.db")
    db = GridDatabase(path)
    with db._engine.begin() as c:
        for reg in ("tokyo", "chubu"):          # 境の設備は両方の地域に入る → 地域ごとに 1 と数える
            c.execute(sa.text("insert into enrichments (layer, region, feature_key, field, source, value, updated_at) "
                              "values ('lines', :r, 'way/1', 'voltage', 'utility_disclosure', '154000', 'x')"), {"r": reg})
    d = gather(path)
    assert d["published"] == {"lines": 2, "substations": 0}
    assert d["published_fields"][("lines", "voltage")] == 2 and d["p03_plants"] == 0


def test_cli_exposes_coverage_subcommand():
    args, _ = build_parser().parse_known_args(["coverage", "--db", "x.db"])
    assert args.command == "coverage" and args.db == "x.db"
