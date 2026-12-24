"""発電所の容量のうち既定値で埋めた分(介入#25)と、出典つきの容量が潮流まで届いていること。

2026-08-09 の監査では、総容量 477 GW の 48.3% が燃料ごとの既定値だった。出典つきの容量(2026-08-10)と発電所の層の
作り直し(2026-12)で、既定値は 1% ほどになった。既定値そのものも、出力の分かる同じ燃料の発電所の下4分位に直した
(2026-12-24。それまでの石炭 600 MW が製紙工場の自家発に入り、室蘭の 66 kV を 179% にしていた)。
"""
from __future__ import annotations

import importlib.util
import json
import re
import statistics as st
from collections import defaultdict
from pathlib import Path

import pytest

import src.capacity_sources as cs
import src.powerflow.full_from_built as pf

ROOT = Path(__file__).resolve().parents[1]
PLANTS = sorted((ROOT / "data").glob("*_plants.geojson"))

pytestmark = pytest.mark.skipif(not PLANTS, reason="plants geojson が無い")


def _audit_module():
    spec = importlib.util.spec_from_file_location("audit_fleet_test",
                                                  ROOT / "scripts" / "capacity" / "audit_generation_fleet.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture(scope="module")
def known():
    """燃料 → 出力の分かる(動いている・1 か所 1 回の)発電所の出力。"""
    out = defaultdict(list)
    for _, fuel, mw, how, _ in _audit_module().fleet(ROOT / "data", cs.sourced_capacity_index()):
        if how != "default" and mw > 0:
            out[fuel].append(mw)
    return out


def test_defaults_live_in_one_place():
    """既定値の表は 1 つだけ。写しがあると、片方だけ直したときに監査の数字が潮流と合わなくなる。"""
    assert pf._DEFAULT_CAP is cs.DEFAULT_CAPACITY_MW and pf._CAP_FALLBACK == cs.DEFAULT_CAPACITY_FALLBACK_MW
    assert _audit_module().DEFAULT_CAPACITY_MW is cs.DEFAULT_CAPACITY_MW
    copies = {p.relative_to(ROOT).as_posix() for d in ("src", "scripts") for p in (ROOT / d).rglob("*.py")
              if re.search(r'"coal":\s*[\d.]+,\s*"gas":\s*[\d.]+,\s*"oil":\s*[\d.]+', p.read_text(encoding="utf-8"))}
    assert copies == {
        "src/capacity_sources.py",
        "src/powerflow/legacy_build.py",       # 昔の網を組み直して比べるための旧系譜。値も昔のまま
        "src/dynamics/network/builder.py",     # 動態の網(別の発電所の一覧と混ぜて使う)。自分の表を持つ
        "scripts/enrich_plants_p03.py",        # 容量ではなく、同じ発電所とみなす距離の表
    }, copies


def test_defaults_follow_the_known_plants(known):
    """既定値は、出力の分かる同じ燃料の発電所の下4分位の近く。大きく離れたら、層か既定値のどちらかがおかしい。"""
    for fuel, values in known.items():
        if len(values) < 10 or fuel in ("solar", "nuclear"):     # 原子力に出力の分からないものは無い
            continue
        q1 = st.quantiles(values, n=4)[0]
        assert 0.5 <= cs.DEFAULT_CAPACITY_MW[fuel] / q1 <= 2.0, (fuel, cs.DEFAULT_CAPACITY_MW[fuel], q1)


def test_solar_default_stays_small(known):
    """太陽光の既定値は、分かっている発電所の下4分位と真ん中の間。

    出力を調べて足したのは大きい所ばかりなので、真ん中は約 18,500 か所の小さな太陽光を代表しない。昔の 10 MW は、
    太陽光を実績の最大の 318% に膨らませていた(2026-08-10 に 0.10 MW へ)。
    """
    q1, median, _ = st.quantiles(known["solar"], n=4)
    assert q1 <= cs.DEFAULT_CAPACITY_MW["solar"] <= median


def test_layer_has_no_negative_capacity():
    """「容量不明」の印だった -1 は無くなった。分からないものは値を入れない(素直に合計しても負にならない)。"""
    bad = [(p.name, f["properties"].get("name")) for p in PLANTS
           for f in json.loads(p.read_text(encoding="utf-8"))["features"]
           if isinstance(f["properties"].get("capacity_mw"), (int, float)) and f["properties"]["capacity_mw"] < 0]
    assert not bad, bad[:5]


def test_powerflow_does_not_ingest_negative_capacity():
    """それでも負の値が来たら、潮流は既定値に置き換える(負の発電出力をモデルに入れない)。"""
    src = (ROOT / "src" / "powerflow" / "full_from_built.py").read_text(encoding="utf-8")
    assert "cap is None or cap <= 0" in src, "非正の容量の置き換えが消えた"


def test_default_share_is_disclosed_and_small():
    """既定値で埋めた割合が監査の報告に書いてあり、どのエリアも既定値だけになっていないこと。"""
    reports = sorted((ROOT / "docs" / "reports").glob("generation_fleet_audit_*.json"))
    d = json.loads(reports[-1].read_text(encoding="utf-8"))
    assert 0 < d["synth_share"] < 0.05, "既定値で埋めた割合が増えた。出典つきの容量か層の容量が届いていない"
    assert d["default_cap"] == cs.DEFAULT_CAPACITY_MW, "既定値を変えたら監査を取り直す"
    assert d["n_negative_sentinel"] == 0
    assert max(r["synth_share"] for r in d["regions"]) < 0.1


# ── 出典つきの容量が潮流まで届いているか(2026-08-10 に塞いだ穴) ─────────────
def test_sourced_capacity_reaches_the_powerflow():
    """出典つきの容量は公開ファイル docs/data/plants_all.geojson にあり、潮流は data/*_plants.geojson を読む。

    潮流の側が座標で引く形でつないでいる(docs/reports/capacity_provenance_reach_2026-08-09.md)。
    """
    idx = pf.sourced_capacity_index()
    assert len(idx) >= 300, f"出典つきの容量の索引が痩せている: {len(idx)} 件"
    keys = set()
    for p in PLANTS:
        region = p.name.replace("_plants.geojson", "")
        for f in json.loads(p.read_text(encoding="utf-8"))["features"]:
            if (f.get("geometry") or {}).get("type") == "Point":
                keys.add(cs.geo_key(region, *f["geometry"]["coordinates"][:2]))
    lost = [k for k in idx if k not in keys]
    assert not lost, f"層に無い座標の出典つき容量(公開ファイルが層より古い): {lost[:5]}"


def test_sourced_capacity_is_on_by_default():
    src = (ROOT / "src" / "powerflow" / "full_from_built.py").read_text(encoding="utf-8")
    assert "USE_SOURCED_CAPACITY = True" in src, "出典つきの容量が既定で切れている"
    assert "--sourced-capacity" in src, "無効化のスイッチが無い"


def test_audit_reads_the_same_sourced_layer():
    """監査も、潮流と同じ索引から出典つきの容量を引く(片方だけ直すと食い違う。2026-08-10 に一度起きた)。"""
    assert _audit_module().sourced_capacity_index is cs.sourced_capacity_index
