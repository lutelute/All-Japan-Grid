"""同期島の一覧と、地域間連系線の台帳の読み方。

``src/powerflow/national.py`` から分けた(2026-12-24)。national は旧系譜の組み立て(snapped_topology)を読み込むので、
正典の側(connectivity・full_from_built)がこの表だけのために旧系譜を読み込まないようにする。
"""
from __future__ import annotations

import os

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INTERCONN_YAML = os.path.join(ROOT, "data", "reference", "interconnections.yaml")

# Synchronous AC islands (members are AC-connected; freq uniform within island)
ISLANDS = {
    "hokkaido": (["hokkaido"], 50),
    "east":     (["tohoku", "tokyo"], 50),
    "west":     (["chubu", "hokuriku", "kansai", "chugoku", "shikoku", "kyushu"], 60),
    "okinawa":  (["okinawa"], 60),
}
ALL_REGIONS = [r for regs, _ in ISLANDS.values() for r in regs]


def load_interconnections():
    """Return (ac_ties, async_links) lists of dicts from the OCCTO YAML."""
    with open(INTERCONN_YAML, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    ac, asyn = [], []
    for ic in data.get("interconnections", []):
        rec = {
            "id": ic["id"], "name": ic.get("name_ja", ic["id"]),
            "from_region": ic["from_region"], "to_region": ic["to_region"],
            "capacity_mw": ic.get("capacity_mw", 0),
            "voltage_kv": ic.get("voltage_kv", 500),
            "type": ic.get("type", "AC"),
            "from_sub": ic.get("route", {}).get("from_substation_ja", ""),
            "to_sub": ic.get("route", {}).get("to_substation_ja", ""),
        }
        (ac if rec["type"] == "AC" else asyn).append(rec)
    return ac, asyn
