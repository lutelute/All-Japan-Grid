"""Regression pins for the topology / power-flow quality KPIs.

Two kinds of guards:

- **Exact pins** (okinawa, smallest region): the data files are tracked,
  so the builder output is deterministic — any change here is a real
  behaviour change and must be reviewed, not absorbed.
- **Quality floors** (other regions): bands that hold across deliberate
  data refreshes but catch regressions — coverage must not drop,
  fragmentation and synthetic-line rate must not grow.

The full 10-region solved sweep is gated behind AJGRID_SLOW_TESTS=1
(several minutes); CI keeps the fast subset.

旧系譜(2026-10-21): ここで測るのは地域別のスナップ済みの網(build_network_snapped と
pipeline.build_and_solve)で、正典(docs/data/built/all.json と build_island_net)ではない。
正典の 4 島は tests/test_canonical_islands.py。
"""

import math
import os

import pytest

pytest.importorskip("pandapower")
pytest.importorskip("networkx")

from src.validation.topology_metrics import (  # noqa: E402
    compare,
    gather,
    render,
    solved_metrics,
    tag_coverage,
    topology_metrics,
)


# ── okinawa: exact pins (deterministic on tracked data) ──────────────────────

@pytest.fixture(scope="module")
def okinawa_topo():
    return topology_metrics("okinawa")


def test_okinawa_builder_pins(okinawa_topo):
    # Pinned values for the multi-voltage + evidence-based builder
    # (2026-06-10): substations split into one bus per voltage class
    # (59 sites -> 78 buses incl @u); OSM circuits/cables tags drive the
    # parallel counts (multi_circuit 4 -> 32); the 2.5 km terminal-vertex
    # snap radius reattaches yard-fence gaps (junctions 22 -> 16,
    # components 14 -> 11); the widened _SubIndex search ring fixed the
    # silent ~3 km cap on the 20 km big-plant lookup (gens 16 -> 22).
    # phase-10c: corridor voltage propagation types untagged segments from
    # their unique neighbouring class (unknown 3.3% -> 1.1%), which also
    # merges former @u buses into their classes (75 real subs, 87 branches).
    # 2026-06-11 tap snap (ledger 52): two dead-end stubs join their
    # neighbouring span mid-air (junctions 16 -> 14, branches 87 -> 85,
    # one merged parallel 32 -> 33) — the "bare polyline tee" fix.
    # 2026-06-12 OSM-faithful binding ON by default (ledger 85): polygon-
    # first vertex binding + tip joint + explicit lead-ins replace the
    # blind centroid radii (74 real subs / 28 junctions / 98 branches /
    # 10 components at that step; tokyo A/B: implicit wrong-binds
    # 3,365 -> 0, trunk rho .615 -> .647, 154 kV rho .095 -> .215).
    # 2026-06-12 name-evidence tip binding (ledger 91): 「X変電所~Y変電所線」
    # names bind dead-end tips to the named yards — okinawa gains two
    # name-claimed substations back (74 -> 76 real subs), their joins
    # absorb junction stubs (28 -> 20) and close fragments
    # (10 -> 6 components). Ledger 98: an unknown-kv tip may adopt the
    # NAME-CLAIMED substation's class (unknown->unknown stays forbidden) —
    # one more okinawa tip joins its named yard (21 -> 20 junctions); one more evidenced parallel merge lands a
    # 5-circuit corridor (35 -> 37 multi, max_parallel 4 -> 5).
    m = okinawa_topo
    assert m["builder"] == "snapped"
    # 2026-06-13 (ledger 106): mixed-voltage class expansion default-on —
    # 154;66 etc. under-built circuits restored to each class (76->78 real,
    # 20->21 jct, 98->114 branches). multi_circuit/max_parallel UNCHANGED:
    # circ_eff (ledger 105) keeps the main class's original circuits, so only
    # the added low-voltage circuit (parallel=1) appears — no de-aggregation.
    # 2026-08-16 OSM再抽出の基底データ刷新(0e1bd177 +524ノード / ec57bc3d 幽霊端点治癒)
    # がピン後(06-13)に入り、沖縄の基底が動いた。孤立6件(奥間/与根/宮古島市/
    # 竹富配電塔/知念久手堅/美浜三丁目)はいずれも離島または線路未マッピングで、
    # 主成分シェアは 0.941(floor 0.80)を維持している。
    # (78->79 real, 21->22 jct, 114->115 branches, 6->7 components,
    # 37->38 multi)。n_gens / max_parallel は不変。
    # 2026-12-24 網の完成(docs/reports/network_completion_2026-12-24.md): 沖縄電力の公表の一覧にあって基底に
    # 無かった変電所と線を補い(#69)、引込と線の続きを足した(#76・#79)。公表に無い 132 kV の級は
    # 外した(#73・#78)。回線数は公表の値で入れた(#85)ので、2 回線以上の枝が 38 → 107 本になった。
    # (79->104 real, 22->48 jct, 115->160 branches, 22->27 gens, 7->8 components)
    # 2026-12-26: 鉄塔を共用するだけの線を分け(#94)、推測の引込を網から外した(#79 の見直し)。鉄塔から出て同じ
    # 鉄塔へ戻る輪の分を回線数に足さない(#85 の追補)ので、5 回線の枝は 4 回線になった。
    # (48->44 jct, 160->156 branches, 8->9 components, 107->106 multi, max_parallel 5->4)
    assert m["n_real_subs"] == 104
    assert m["n_junctions"] == 44
    assert m["n_branches"] == 156
    assert m["n_gens"] == 27
    assert m["n_components"] == 9
    assert m["multi_circuit_branches"] == 106
    assert m["max_parallel"] == 4


def test_okinawa_quality_floors(okinawa_topo):
    m = okinawa_topo
    assert m["largest_comp_share"] >= 0.90    # 2026-12-26: 0.939
    assert m["unknown_kv_share"] <= 0.03
    # circuits/cables tags must keep driving the parallel counts.
    # Floor recalibrated 0.40 -> 0.38 (ledger 85): tip joints and explicit
    # lead-ins are evidence-less single-circuit edges by design, diluting
    # the share (measured 0.3855) without weakening the tag-driven counts.
    # 2026-12-24: 公表の回線数を way のタグへ入れた(#85)ので 0.39 → 0.84。下限も上げる
    assert m["evidenced_circuit_share"] >= 0.80
    # voltage provenance: tags must dominate any inference. The okinawa
    # prop count went 1 -> 0 at ledger 91 (the last untagged segment now
    # joins via its name-claimed tip and merges into the tagged corridor,
    # leaving nothing to propagate) — propagation itself stays covered by
    # the multi-region builds; here we only pin tag dominance.
    assert m["kv_provenance"]["tag"] > m["kv_provenance"].get("prop", 0)


def test_okinawa_tag_coverage():
    t = tag_coverage("okinawa")
    assert t["n_line_features"] == 117
    assert t["voltage_fill"] >= 0.90
    # circuits is the unexploited direct evidence of parallel circuits —
    # if this jumps after a refetch, the builder should start consuming it.
    # 2026-12-24: 公表の値で埋めて 0.84(#85)
    assert t["circuits_fill"] >= 0.80


def test_okinawa_solved_quality():
    s = solved_metrics("okinawa")
    assert s["dc_converged"] is True
    assert s["ac_converged"] is True
    # 3 = main island + genuinely separate islands (Miyako etc.); the
    # pipeline deliberately does NOT fabricate >5 km sea-strait bridges —
    # real islands are solved in place via multi_slack.
    # (4 → 3: 2026-12-24 の網の完成で、本島の断片が 1 つ本系統につながった)
    assert s["n_components"] == 3
    assert s["synthetic_rate"] <= 0.05       # 2026-12-26: 6/153 = 3.9% (phase-10c は 11.1%)
    # 0.647 (2026-06) → 0.770 (2026-08) → 0.934 (2026-12-24): 北部の 66 kV が 1 回線の長い枝
    # だったのを、公表の回線数と欠けていた線で直した。
    assert 0.90 < s["ac_vm_min"] <= 1.05


def test_okinawa_keeps_the_66kv_layer_when_asked_for_a_backbone():
    """沖縄の 132 kV は母線が 20 に届かないので、基幹だけの網に絞らず 66 kV まで残す。

    2026-12-24 まではここで「132 kV だけの網の電圧 >= 0.95」を見ていた(母線 23)。公表に無い 132 kV の級を
    外した(#73・#78)ところ 132 kV の母線が reduce_to_backbone の下限 20 を割り、しきい値が 66 kV へ下がる。
    基幹の網の電圧は、154 kV 以上に絞れる四国で見る(下の試験)。"""
    s = solved_metrics("okinawa", backbone_kv=154.0)
    assert s["dc_converged"] is True and s["ac_converged"] is True
    assert s["backbone"]["effective_min_kv"] == 66.0 and s["backbone"]["reduced"] is False
    assert s["ac_vm_min"] >= 0.90


def test_shikoku_backbone_product_quality():
    s = solved_metrics("shikoku", backbone_kv=154.0)
    assert s["backbone"]["effective_min_kv"] == 154.0 and s["backbone"]["reduced"] is True
    assert s["dc_converged"] is True and s["ac_converged"] is True
    assert s["ac_vm_min"] >= 0.95            # 2026-12-24: 1.005(前の版 0.990)


# ── quality floors on a second (mid-size) region ─────────────────────────────

def test_shikoku_quality_floors():
    m = topology_metrics("shikoku")
    # 2026-06 baseline: 56 components, 56.8% coverage, 31.9% unknown kv.
    # 2026-12-24: 47 components, 63.1% coverage, 4.8% unknown kv(網の完成)。下限を締めた。
    # Floors are set below baseline; improvements tighten them, regressions trip.
    assert m["n_components"] <= 60
    assert m["largest_comp_share"] >= 0.58
    assert m["unknown_kv_share"] <= 0.10


# ── report rendering / baseline diff (no data dependency) ────────────────────

def _row(region, comps, synth_rate, ac):
    return {
        "region": region,
        "tags": {"circuits_fill": 0.5},
        "topology": {"n_components": comps, "largest_comp_share": 0.9,
                     "unknown_kv_share": 0.1},
        "solved": {"n_buses": 10, "n_lines": 9, "n_synthetic_lines": 1,
                   "synthetic_rate": synth_rate, "dc_converged": True,
                   "ac_converged": ac, "ac_vm_min": 0.95,
                   "ac_max_loading_pct": 80.0},
    }


def test_render_includes_all_regions():
    out = render([_row("okinawa", 11, 0.12, True), _row("shikoku", 56, 0.05, False)])
    assert "okinawa" in out and "shikoku" in out
    assert "12.0%" in out  # synthetic rate is the headline KPI


def test_compare_flags_changes_and_unchanged():
    base = [_row("okinawa", 11, 0.12, True)]
    cur = [_row("okinawa", 5, 0.03, True)]
    out = compare(cur, base)
    assert "n_components: 11 -> 5" in out
    assert "synthetic_rate: 0.12 -> 0.03" in out
    same = compare(base, base)
    assert "unchanged" in same


def test_compare_handles_missing_baseline_region():
    out = compare([_row("tokyo", 100, 0.06, True)], [])
    assert "no baseline" in out


# ── external-flows sweep level (disclosure CSVs are local-only) ──────────────

def test_external_flow_metrics_skips_unconfigured_region():
    from src.validation.topology_metrics import external_flow_metrics
    assert external_flow_metrics("okinawa") is None


def test_render_and_compare_carry_external_flows():
    row = _row("tokyo", 100, 0.06, True)
    row["external_flows"] = {
        "interior_spearman_rho": 0.473, "trunk_spearman_rho": 0.615,
        "n_interior_trunk": 74, "kv154_spearman_rho": 0.089,
        "n_interior_154": 36, "kv66_spearman_rho": 0.145,
        "n_interior_66": 307,
    }
    out = render([row])
    assert "flows vs disclosure" in out and "0.473" in out

    base = [dict(row, external_flows=dict(row["external_flows"],
                                          kv66_spearman_rho=0.112))]
    diff = compare([row], base)
    assert "kv66_spearman_rho: 0.112 -> 0.145" in diff
    # rows without the level stay silent (CI has no disclosure CSVs)
    plain = _row("tokyo", 100, 0.06, True)
    assert "flows" not in render([plain])


# ── full sweep (slow, opt-in) — 旧系譜の記録 ─────────────────────────────────
# 2026-10-21 まで閾値は全地域一律の n_components <= 25 だった。これは導入時(06-10)の基準値でも
# 四国 35 で成り立たず、週次は 06-14 の初回から 19 回すべて赤だった(先頭から 3 番目の東京で止まり、
# 残り 7 地域は測られていなかった)。東京は 369b445a(06-13・山梨/静岡の欠落 436 線+114 変電所の
# 補完)で 22 → 107 になった被覆の拡大で、劣化ではない。そこで地域ごとの実測を記録として固定し、
# 帯(±20%・最小 ±2)を外れたら全地域ぶん並べて落とす。外れても劣化とは限らない: 測り直して理由つきで更新する。
# 記録: 2026-10-21 origin/main 88d8a6c9・py3.12/pandapower 3.5.6・CI と同じ(地点需要 CSV なし)
LEGACY_SWEEP_RECORD = {  # region: (solved n_components, synthetic_rate, ac_converged)
    "hokkaido": (12, 0.0366, True), "tohoku": (24, 0.0464, False),  # tohoku は AC 非収束(未解バス 1,999)
    "tokyo": (99, 0.0649, True), "chubu": (202, 0.0711, True), "hokuriku": (25, 0.0724, True),
    "kansai": (15, 0.0944, True), "chugoku": (15, 0.0782, True), "shikoku": (42, 0.0368, True),
    "kyushu": (12, 0.0722, True), "okinawa": (4, 0.0300, True)}


@pytest.mark.slow
@pytest.mark.legacy_lineage
@pytest.mark.skipif(not os.environ.get("AJGRID_SLOW_TESTS"),
                    reason="set AJGRID_SLOW_TESTS=1 for the full 10-region sweep (旧系譜の記録)")
def test_legacy_snapped_sweep_matches_record():
    from src.regions import REGIONS

    rows = gather(list(REGIONS), solve=True)
    assert [r["region"] for r in rows] == list(LEGACY_SWEEP_RECORD)
    off = []
    for row in rows:
        reg, s = row["region"], row["solved"]
        comps, synth, ac = LEGACY_SWEEP_RECORD[reg]
        if s is None or s["dc_converged"] is not True:
            off.append(f"{reg}: DC が解けない")
            continue
        d = max(2, math.ceil(comps * 0.2))
        if not comps - d <= s["n_components"] <= comps + d:
            off.append(f"{reg}: n_components {s['n_components']}(記録 {comps}±{d})")
        if s["synthetic_rate"] > synth + 0.02:
            off.append(f"{reg}: synthetic_rate {s['synthetic_rate']}(記録 {synth})")
        if s["ac_converged"] is not ac:
            off.append(f"{reg}: AC {s['ac_converged']}(記録 {ac})")
    assert not off, "旧系譜の記録から外れた(劣化とは限らない。測り直して理由つきで更新):\n" + "\n".join(off)


def test_no_silent_unsolved_buses_okinawa_and_hokkaido():
    """Every in-service bus must carry a finite AC result. Pandas stats
    skip NaN, which hid hokkaido's 758 slack-stranded buses behind a
    'converged, vm 1.000' headline (ledger 25/26) — n_unsolved_buses
    pins the honest count at zero."""
    for region in ("okinawa", "hokkaido"):
        s = solved_metrics(region)
        assert s["ac_converged"] is True, region
        assert s["n_unsolved_buses"] == 0, region
