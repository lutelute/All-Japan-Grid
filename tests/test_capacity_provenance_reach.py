"""発電容量の出典が下流に届いているかのゲート。

出典必須DBは「値と出典をセットで持つ」ことを保証するが、**その値が成果物に
届いているか**は保証しない。2026-08-09 の監査で二つの穴が見つかったので、
状況が変わったら気づけるようにする。

現状（既知の穴）を assert で固定するのではなく、**穴が塞がったら失敗する**形にして
ある。塞いだ人がテストを更新する動線になる。
"""
from __future__ import annotations

import glob
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GEN_DB = ROOT / "data" / "generator_capacity_sources.jsonl"
APPLIED = ROOT / "docs" / "data" / "generators.geojson"
CIM_INPUT = sorted(glob.glob(str(ROOT / "data" / "*_plants.geojson")))
CIM_OUT = sorted(glob.glob(str(ROOT / "dist" / "cim" / "*_EQ.xml")))


def _gen_source_urls() -> set[str]:
    if not GEN_DB.exists():
        return set()
    return {json.loads(l)["source_url"] for l in open(GEN_DB, encoding="utf-8")
            if l.strip() and "source_url" in l}


@pytest.mark.skipif(not APPLIED.exists(), reason="generators.geojson が無い")
def test_public_generators_are_one_per_plant():
    """発電機の公開ファイルは、発電所 1 か所に 1 地物。

    2026-12-24 までは号機ごとの地物に発電所全体の出典の値が重ねて載っていて、合計すると 73% 多くなった。
    """
    feats = json.load(open(APPLIED, encoding="utf-8"))["features"]
    keys = [f["properties"]["plant"] for f in feats]
    assert len(keys) == len(set(keys)), "同じ発電所が 2 回入っている"
    for f in feats:
        p = f["properties"]
        if "capacity_mw_sourced" in p:
            assert p["capacity_mw"] == pytest.approx(float(p["capacity_mw_sourced"]), abs=0.01), p["name"]


@pytest.mark.skipif(not CIM_INPUT, reason="CIM入力の plants geojson が無い")
def test_cim_input_lacks_capacity_provenance_is_known_gap():
    """CIM が読む plants geojson に出典欄が無い（既知の穴）。

    `apply_capacity_sources.py` の対象は docs/data/ の4ファイルのみで、
    CIM 入力の data/*_plants.geojson は対象外。**塞がったらこのテストが落ちる**ので、
    そのとき CGMES 側の期待値も更新する。
    """
    n_sourced = 0
    for f in CIM_INPUT:
        try:
            d = json.load(open(f))
        except Exception:
            continue
        n_sourced += sum(1 for ft in d.get("features", [])
                         if ft["properties"].get("capacity_mw_sourced") not in (None, "", 0))
    if n_sourced:
        pytest.fail(f"CIM入力に出典が入った（{n_sourced}件）。"
                    "出典がCGMESまで届くようになったので、期待値を更新すること")


@pytest.mark.skipif(not CIM_OUT, reason="CGMES出力が無い")
def test_capacity_provenance_reaches_cgmes():
    """発電容量の出典が CGMES まで届いていること（2026-08-10 に開通）。

    **かつてこのテストは逆を主張していた** — `..._does_not_reach_cgmes_yet` として
    「届いていない」ことを固定し、届いたら失敗して更新を促す動線だった。
    2026-08-10 に `src/cim/exporter` が D層の出典付き容量を引くようにして開通し、
    設計どおりこのテストが落ちたので向きを入れ替える。

    経緯: 出典付き容量は D層 `docs/data/plants_all.geojson` にあったが、CIM は R層
    `data/<region>_plants.geojson` を読むため誰も使っていなかった
    （`capacity_provenance_reach_2026-08-09.md`）。R層は書き換えず読む側がD層を引く。
    """
    urls: set[str] = set()
    for f in CIM_OUT:
        s = open(f, encoding="utf-8", errors="replace").read()
        urls |= set(re.findall(r"IdentifiedObject\.description>(https?://[^<]+)", s))
    assert urls, "CGMES に出典URLが1件も無い（伝播が壊れた）"
    from_gen = urls & _gen_source_urls()
    assert from_gen, (
        "発電容量DBの出典URLが CGMES から消えた。"
        "`src/capacity_sources.sourced_capacity_index` を CIM が引けているか確認すること")
