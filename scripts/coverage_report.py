#!/usr/bin/env python3
"""Provenance & validation coverage report for the unified grid DB.

The point of this tool is **honesty made measurable**: it reports how much
of the model is backed by an *authoritative* source (the tables that the ten
transmission operators publish: 空容量・予想潮流・系統情報) versus how much is
OSM-derived or synthetic — so a user can see
the limits of the data at a glance instead of inferring them. This is the
reporting half of the provenance promise in docs/VISION.md (Pillar 5) and
the honest-current-state framing of §2.

    python scripts/coverage_report.py --db data/grid.db
    ajgrid coverage                      # same, via the unified CLI

It only reads the DB, so it is safe to run anywhere a ``grid.db`` exists
(rebuild one with ``ajgrid db ingest``). With no authoritative rows it still
prints a valid report (0% backed).

国土数値情報 P03(発電施設)は利用条件が「非商用」なので、2026-12-24 から発電所の層に使っていない。
古い DB に ``p03_db`` の行が残っているときだけ、その数を別に出す。
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sqlalchemy as sa  # noqa: E402

from src.db.grid_db import GridDatabase  # noqa: E402

LAYERS = ("substations", "lines", "plants")
#: sources that carry an *authoritative* (published by the operator itself) value, as
#: opposed to OSM tags or synthetic/heuristic fill.
AUTHORITATIVE = {"utility_disclosure": "一般送配電事業者の公表資料"}
#: 公表の値を数える欄(層, 欄, 表示名)
PUBLISHED_FIELDS = (
    ("lines", "name", "line name"),
    ("lines", "frequency", "frequency"),
    ("lines", "circuits", "number of circuits"),
    ("lines", "voltage", "voltage"),
    ("substations", "listed_voltage", "voltage classes in the published list"),
)


def _pct(n, d):
    return f"{(100.0 * n / d):.1f}%" if d else "—"


def gather(db_path):
    db = GridDatabase(db_path)
    out = {"db": db_path}
    with db._engine.connect() as c:
        out["raw"] = dict(
            c.execute(sa.text(
                "select layer, count(*) from raw_features group by layer")).all())
        out["by_source"] = c.execute(sa.text(
            "select source, count(*) n from enrichments "
            "group by source order by n desc")).all()
        q = ("select count(distinct region || '/' || feature_key) from enrichments "
             "where source='utility_disclosure' and layer=:l")
        out["published"] = {lay: c.execute(sa.text(q), {"l": lay}).scalar() or 0
                            for lay in ("lines", "substations")}
        out["published_fields"] = {
            (lay, f): c.execute(sa.text(q + " and field=:f"), {"l": lay, "f": f}).scalar() or 0
            for lay, f, _ in PUBLISHED_FIELDS}
        # 古い DB にだけ残っている国土数値情報 P03 の行(いまの層は使っていない)
        out["p03_plants"] = c.execute(sa.text(
            "select count(distinct region || '/' || feature_key) from enrichments "
            "where source='p03_db' and layer='plants'")).scalar() or 0
    return out


def render(d) -> str:
    raw = d["raw"]
    subs, lines, plants = (raw.get(k, 0) for k in LAYERS)
    L = []
    L.append(f"Provenance & validation coverage — {d['db']}")
    L.append("=" * 60)
    L.append(f"Raw features: {sum(raw.values()):,}  "
             f"(substations {subs:,} / lines {lines:,} / plants {plants:,})")
    L.append("")
    L.append("Backed by the tables the transmission operators publish (一般送配電 10 社の公表資料):")
    for lay, n_all in (("lines", lines), ("substations", subs)):
        n = d["published"].get(lay, 0)
        L.append(f"  {lay:12s}: {n:,}  ({_pct(n, n_all)})   the rest ({_pct(n_all - n, n_all)}) "
                 f"rests on OSM tags or on rules")
        fs = [(lab, d["published_fields"].get((la, f), 0)) for la, f, lab in PUBLISHED_FIELDS if la == lay]
        for i, (lab, k) in enumerate(fs):
            L.append(f"   {'└' if i == len(fs) - 1 else '├'} {lab:38s}: {k:,}")
    L.append("  plants      : capacities with a cited source are kept outside this DB "
             "(data/generator_capacity_sources.jsonl)")
    if d.get("p03_plants"):
        L.append(f"  ⚠ this DB still holds 国土数値情報 P03 rows ({d['p03_plants']:,} plants). P03 is "
                 f"non-commercial; rebuild with `ajgrid db ingest`")
    L.append("")
    L.append("Enrichments by provenance (source):")
    for src, n in d["by_source"]:
        tag = f"   ← authoritative: {AUTHORITATIVE[src]}" if src in AUTHORITATIVE else ""
        L.append(f"  {src:22s} {n:>8,}{tag}")
    L.append("")
    L.append("KNOWN LIMITATION (do not skip): electrical parameters are SYNTHETIC for the")
    L.append("whole network. Line R/X/B are computed from conductor geometry, the number of")
    L.append("conductors, overhead or cable, and medians of the published tables; transformer")
    L.append("impedance/tap are class typicals. None is the value of an individual asset.")
    L.append("The published tables back connections, voltages, circuits, conductor and")
    L.append("transformer counts, and those medians.")
    L.append("Trends and merit order are meaningful; individual-asset operation is not.")
    L.append("See docs/VISION.md §2 and docs/INTEROP.md.")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="data/grid.db", help="SQLite path")
    args = ap.parse_args(argv)
    if not os.path.exists(args.db):
        print(f"no DB at {args.db} — build one with `ajgrid db ingest`",
              file=sys.stderr)
        return 2
    print(render(gather(args.db)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
