#!/usr/bin/env python3
"""解ける潮流の網を CIM/CGMES 2.4.15(Level 2)で書き出す。

``--topology canonical``(既定)は、正典 docs/data/built/all.json の 4 つの同期系(okinawa・hokkaido・east・west)を
配布ケース(scripts/export_matpower_canonical.py)と同じ手順で組んで解き、dist/cim_canonical に書く。

    python scripts/export_cim_level2.py --verify                    # 4 島を書いて、読み戻して確かめる
    python scripts/export_cim_level2.py --regions okinawa --verify  # 沖縄だけ

書くもの(1 つの島につき):

* ``<島>_L2_{EQ,TP,SSH,SV,GL}.xml`` … CGMES の 5 つのファイル
* ``<島>_L2.zip`` … 上の 5 つをまとめたもの。境界の ``AllJapan_BD.zip`` と組で読む
* ``<島>_L2_ASSET.xml``・``.zip`` … 導体数と地中の区間(どれかの線に値があるときだけ)

クラスの対応と仮定は docs/CIM_PROFILE.md にある。``--verify`` は、書いたファイルの参照の行き先を調べ、pandapower の
cim2pp で読み戻して解き、元の網との電圧・位相・損失の差を出す。

``--topology snapped``・``legacy`` は地域別の旧系譜の網(比較用)で、dist/cim_level2 に XML だけを書く。
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import pandapower as pp  # noqa: E402

from src.cim.boundary import generate_boundary, is_boundary_voltage  # noqa: E402
from src.cim.canonical import BUILT_JSON, annotate  # noqa: E402
from src.cim.check import check_references  # noqa: E402
from src.cim.core import load_model_info, model_version_tag  # noqa: E402
from src.cim.level2 import PROFILES, Level2Exporter, net_to_cgmes  # noqa: E402
from src.powerflow.load_estimator import load_demand_config  # noqa: E402
from src.powerflow.nr_guard import AC_TOL_MVA  # noqa: E402
from src.powerflow.pipeline import build_and_solve  # noqa: E402
from src.regions import REGION_FREQUENCY_HZ  # noqa: E402

CANONICAL_ISLANDS = ("okinawa", "hokkaido", "east", "west")
INDEX_NAME = "cim_level2_index.json"
BOUNDARY_XML = ("AllJapan_EQ_BD.xml", "AllJapan_TP_BD.xml")
BOUNDARY_ZIP = "AllJapan_BD.zip"

# 読み戻した網を「同じ」とみなす差。書く桁(12 桁)と潮流計算の許容誤差から見て、これより十分小さくなる
MAX_VM_PU = 1e-6
MAX_VA_DEGREE = 1e-4
MAX_LOSS_MW = 1e-3


# ---------------------------------------------------------------------------
# 正典の網
# ---------------------------------------------------------------------------
class Canon:
    """正典 all.json(読むのは 1 回だけ)と、そこから組む島の網。"""

    def __init__(self) -> None:
        with open(BUILT_JSON, "rb") as fh:
            raw = fh.read()
        self.sha256 = hashlib.sha256(raw).hexdigest()
        self.built = json.loads(raw)

    def net(self, island: str):
        """島の網を組んで解く。返り値は (解いた網, 解き方)。"""
        from scripts.export_matpower_canonical import build_canonical_net, solve_canonical
        from src.powerflow import point_demand as pdm

        nodes, edges = self.built["nodes"], self.built["edges"]
        # 地点需要の CSV(data/external・git の外)があれば配布ケースと同じく使う。無い所(CI)では使わずに組む
        # (10-21 実測: 配布値との差は損失 0.05pt・vm 0.003pu 以内)
        use_pd = os.path.exists(pdm.CSV)
        net0 = build_canonical_net(island, nodes, edges, island_hz(island), point_demand=use_pd)
        net, ok, how, red, _spread = solve_canonical(net0)
        annotate(net, nodes, edges)
        mode = f"canonical-{how}" + ("" if use_pd else "-no-point-demand")
        if red:
            mode = f"canonical-{how}+fold{red.get('n_removed', '?')}"
        return net, (mode if ok else mode + "+not-converged")

    def model_info(self, island: str):
        """ファイルの見出し。書いた時刻は入れず、正典の版から決める。"""
        return load_model_info(description=(
            f"All-Japan-Grid 正典の同期系 {island}({island_hz(island):g} Hz)の潮流計算の網(母線・枝型)。"
            f"正典の版 {model_version_tag() or '不明'}、all.json の sha256 {self.sha256[:16]}。"
            "公開データ(© OpenStreetMap contributors、ODbL 1.0 ほか)から機械で組んだ推定のモデルで、実際の系統の"
            "運用値ではない。scenarioTime は設備のもとデータの日時。需要と発電は代表の 1 断面で、特定の日時の"
            "実績ではない。"))


def island_hz(island: str) -> float:
    """島の周波数。"""
    from scripts.run_full_powerflow_from_db import ISLAND_FREQ
    return ISLAND_FREQ[island]


# ---------------------------------------------------------------------------
# 旧系譜(地域別)の網
# ---------------------------------------------------------------------------
def _extract_net(result):
    """Pull the last pandapower network out of build_and_solve's return tuple."""
    nets = [x for x in result if isinstance(x, pp.auxiliary.pandapowerNet)]
    return nets[-1] if nets else None


def _try_runpp(net):
    """Try AC power flow with several init strategies; True if any converges.

    max_iteration=100: borderline regions (chubu/kyushu/hokuriku) need more
    than 50 NR iterations — build_and_solve's own fallback chain allows up
    to 300, and judging solvability with a tighter budget than the element
    net was solved with would misclassify real solutions as failures.
    """
    attempts = (
        ("auto", "nr"), ("dc", "nr"), ("flat", "nr"),
        # Iwamoto damped Newton: slower but robust on the ill-conditioned
        # borderline regions (hokuriku's element net converges only here).
        ("dc", "iwamoto_nr"), ("flat", "iwamoto_nr"),
    )
    for init, algorithm in attempts:
        try:
            pp.runpp(net, init=init, algorithm=algorithm, max_iteration=100, tolerance_mva=AC_TOL_MVA)
            return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _cim_solves(net, region):
    """True if ``net`` round-trips through CGMES (cim2pp) and AC-converges."""
    from pandapower.converter.cim.cim2pp.from_cim import from_cim

    with tempfile.TemporaryDirectory(prefix="ajg_cim_") as tmp:
        net_to_cgmes(net, region, tmp, f_hz=REGION_FREQUENCY_HZ.get(region, 50))
        generate_boundary(tmp)
        try:
            net2 = from_cim(file_list=_exchange_files(region, tmp, zipped=False))
        except Exception:  # noqa: BLE001
            return False
    return len(net2.ext_grid) > 0 and _try_runpp(net2)


def _rebalance_generation(net, reserve: float = 1.05) -> None:
    """Scale gen/sgen dispatch to the current demand (in place).

    After demand scaling the original full-demand dispatch would leave
    the SSH physically meaningless (e.g. generation 3.5x load with the
    slack absorbing the surplus — REVIEW_FINDINGS P0 #3), so generation
    is rescaled proportionally to ``total_load * reserve``, mirroring
    build_and_solve's balance_power target.
    """
    active = net.load[net.load.get("in_service", True) == True]  # noqa: E712
    load = float(active["p_mw"].clip(lower=0).sum())
    gen_p = float(net.gen["p_mw"].sum()) if len(net.gen) else 0.0
    sgen_p = float(net.sgen["p_mw"].sum()) if len(net.sgen) else 0.0
    total = gen_p + sgen_p
    if total <= 0 or load <= 0:
        return
    factor = load * reserve / total
    if len(net.gen):
        net.gen["p_mw"] = net.gen["p_mw"] * factor
    if len(net.sgen):
        net.sgen["p_mw"] = net.sgen["p_mw"] * factor


def _ensure_solvable(net, region):
    """Return a network whose CGMES round-trip AC-converges.

    Judged by the ACTUAL round-trip (net_to_cgmes -> cim2pp -> runpp),
    not the element net. Since the export now preserves parallel
    circuits, in_service flags and km lengths, the round-trip should be
    electrically identical to the element net and regions are expected
    to pass "native". The legacy fallback ladder (reset parallels, then
    scale demand — now with generation rebalanced to match) remains as
    a documented last resort for ill-conditioned regions.
    """
    if _cim_solves(net, region):
        return net, "native"
    base = copy.deepcopy(net)
    if "parallel" in base.line.columns:
        base.line["parallel"] = 1
    if "parallel" in base.trafo.columns:
        base.trafo["parallel"] = 1
    for lf in [0.8, 0.6, 0.5, 0.4, 0.3, 0.2]:
        n = copy.deepcopy(base)
        n.load["p_mw"] = n.load["p_mw"] * lf
        n.load["q_mvar"] = n.load["q_mvar"] * lf
        _rebalance_generation(n)
        if _cim_solves(n, region):
            return n, f"demand-scaled(x{lf})"
    return net, "unsolvable"


def _legacy_net(region, cfg, topology, reconnect):
    """旧系譜の地域の網を組んで解く。組めなければ (None, 理由)。"""
    try:
        result = build_and_solve(region, cfg, topology=topology, reconnect=reconnect)
        # build_and_solve は、データの無い地域で None を返す。1 つの地域で全体を止めない
        net = _extract_net(result) if result is not None else None
    except Exception as e:  # noqa: BLE001
        return None, f"build-and-solve FAILED: {str(e)[:50]}"
    if net is None:
        return None, "(no pandapower network returned)"
    net, mode = _ensure_solvable(net, region)
    # SV に書く結果を、これから書く網そのものの解にそろえる(REVIEW_FINDINGS P0 #4)
    if not _try_runpp(net):
        mode += "+sv-stale"
    return net, mode


# ---------------------------------------------------------------------------
# 読み戻しの確かめ
# ---------------------------------------------------------------------------
def _exchange_files(region: str, out_dir: str, zipped: bool) -> list:
    """読み手に渡すファイルの組(島の 5 つと境界の 2 つ)。"""
    names = ([f"{region}_L2.zip", BOUNDARY_ZIP] if zipped
             else [f"{region}_L2_{p}.xml" for p in PROFILES] + list(BOUNDARY_XML))
    return [os.path.join(out_dir, n) for n in names]


def _losses(net) -> float:
    return float(net.res_line["pl_mw"].sum()) + (float(net.res_trafo["pl_mw"].sum()) if len(net.trafo) else 0.0)


def _verify(exporter: Level2Exporter, out_dir: str, zipped: bool) -> dict:
    """書いたファイルを読み戻し、元の網と比べる。

    Returns:
        ``verdict``(``OK …`` で始まれば合格)と、測った値。``ids``(定義した物の番号)と ``note``(画面に出す細かい値)
        は、機械や回ごとに変わるか大きいので索引に残さない。
    """
    from pandapower.converter.cim.cim2pp.from_cim import from_cim

    net, files = exporter.net, _exchange_files(exporter.region, out_dir, zipped)
    refs = check_references(files)
    out = {"ids": refs["declared"], "note": "", "files": [os.path.basename(f) for f in files],
           "references": refs["references"], "dangling": len(refs["dangling"]), "duplicated": len(refs["duplicated"])}
    if refs["dangling"] or refs["duplicated"]:
        return {**out, "verdict": f"reference-FAIL dangling={out['dangling']} duplicated={out['duplicated']}"}
    start = time.time()
    try:
        net2 = from_cim(file_list=files)
    except Exception as e:  # noqa: BLE001
        return {**out, "verdict": f"import-FAIL:{type(e).__name__}"}
    seconds = time.time() - start
    out["read_back"] = {t: len(net2[t]) for t in ("bus", "line", "trafo", "load", "shunt", "gen", "sgen", "ext_grid",
                                                  "ward")}
    if len(net2.ext_grid) == 0:
        return {**out, "verdict": "no-slack"}
    # 解けるかの判断は、旧系譜の _ensure_solvable と同じ手順(_try_runpp)で行う
    if not _try_runpp(net2):
        return {**out, "verdict": "runpp-FAIL"}
    verdict = (f"gen={len(net2.gen)} ext={len(net2.ext_grid)} vmin={float(net2.res_bus.vm_pu.min()):.3f}")
    if not len(net.res_bus):
        return {**out, "verdict": f"OK {verdict}"}
    back = dict(zip(net2.bus["origin_id"], net2.bus.index))
    order = [back[f"_{exporter.node_id[int(b)]}"] for b in net.bus.index]
    diffs = {}
    for col in ("vm_pu", "va_degree"):
        a, b = net.res_bus.loc[net.bus.index, col].to_numpy(), net2.res_bus.loc[order, col].to_numpy()
        live = ~((a != a) & (b != b))       # 両方とも値が無い(電気の来ない)母線は比べない
        diffs[col] = float(abs(a[live] - b[live]).max()) if live.any() else 0.0
    diffs["loss_mw"] = _losses(net2) - _losses(net)
    # 索引には、計算の誤差が残らない桁(合格の幅の 1/1000)に丸めて書く
    out["difference"] = {k: None if v != v else round(v, n) + 0.0 for (k, v), n in zip(diffs.items(), (9, 7, 6))}
    # 片方だけ値が無い母線があると差が NaN になり、ここで落ちる
    same = (diffs["vm_pu"] <= MAX_VM_PU and diffs["va_degree"] <= MAX_VA_DEGREE
            and abs(diffs["loss_mw"]) <= MAX_LOSS_MW)
    out["note"] = (f"dvm={diffs['vm_pu']:.1e} dva={diffs['va_degree']:.1e} dloss={diffs['loss_mw']:.1e}"
                   f" / read {seconds:.1f}")
    return {**out, "verdict": f"{'OK' if same else 'DIFF'} {verdict}"}


# ---------------------------------------------------------------------------
# 全体
# ---------------------------------------------------------------------------
def _read_index(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def main() -> int:
    """指定した島(地域)を書き出し、数の表を出す。"""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--regions", nargs="*", default=None,
                        help="既定: 4 島(--topology canonical) / 10 地域(旧系譜)")
    parser.add_argument("--out-dir", default=None,
                        help="既定: dist/cim_canonical(--topology canonical) / dist/cim_level2(旧系譜)")
    parser.add_argument("--topology", default="canonical",
                        help="canonical(既定・正典の 4 島) / snapped・legacy(地域別・旧系譜・比較用)")
    parser.add_argument("--format", choices=("both", "xml", "zip"), default=None,
                        help="書く形。既定: both(--topology canonical) / xml(旧系譜)")
    parser.add_argument("--no-line-routes", action="store_true",
                        help="線の道筋を GL に書かない(変電所の点だけにする)")
    parser.add_argument("--no-reconnect", action="store_true",
                        help="disable 5 km island reconnection (旧系譜だけ)")
    parser.add_argument("--verify", action="store_true",
                        help="書いたファイルを cim2pp で読み戻して解き、元の網と比べる")
    args = parser.parse_args()

    canonical = args.topology == "canonical"
    regions = args.regions or list(CANONICAL_ISLANDS if canonical else REGION_FREQUENCY_HZ)
    out_dir = args.out_dir or ("dist/cim_canonical" if canonical else "dist/cim_level2")
    form = args.format or ("both" if canonical else "xml")
    xml, zipped = form in ("both", "xml"), form in ("both", "zip")

    # 今回書かない地域の行は索引に残す。古い形の行(境界の電圧が実行の履歴で決まっていたころのもの)が使う電圧は、
    # その地域を書き直すまで境界に残す(REVIEW_FINDINGS P0 #5)
    index_path = os.path.join(out_dir, INDEX_NAME)
    kept = {r["region"]: r for r in _read_index(index_path).get("regions", []) if r["region"] not in regions}
    extra = sorted({float(v) for r in kept.values() for v in r.get("base_voltages", []) if not is_boundary_voltage(v)})
    boundary = generate_boundary(out_dir, extra, zipped=zipped)
    print(f"Boundary: {boundary['eq_bd_objects']} BaseVoltages -> {', '.join(BOUNDARY_XML)}")

    canon = Canon() if canonical else None
    cfg = None if canonical else load_demand_config()
    header = (f"{'region':10s} {'bus':>6s} {'line':>6s} {'circ':>6s} {'trafo':>5s} {'load':>5s} {'gen':>6s}"
              "  solve / seconds")
    print(f"\n{header}\n{'-' * len(header)}")
    rows, ids, failed = [], {}, False
    for region in regions:
        start = time.time()
        if canonical:
            net, mode = canon.net(region)
            info, f_hz = canon.model_info(region), island_hz(region)
        else:
            net, mode = _legacy_net(region, cfg, args.topology, not args.no_reconnect)
            info, f_hz = None, REGION_FREQUENCY_HZ.get(region, 50)
            if net is None:
                print(f"{region:10s} {mode}")
                continue
        built = time.time()
        exporter = Level2Exporter(net, region, f_hz=f_hz, info=info, boundary_voltages=extra,
                                  line_routes=not args.no_line_routes).build()
        summary = exporter.write(out_dir, xml=xml, zipped=zipped)
        summary["solve_mode"] = mode
        if canonical:
            summary["lineage"] = "canonical (docs/data/built/all.json)"
            summary["canon_sha256"] = canon.sha256
        rows.append(summary)
        print(f"{region:10s} {summary['buses']:6d} {summary['lines']:6d} {summary['circuits']:6d} "
              f"{summary['trafos']:5d} {summary['loads']:5d} {summary['gens']:6d}  {mode} / "
              f"build {built - start:.1f} write {time.time() - built:.1f}", flush=True)
        for w in summary["warnings"]:
            print(f"    注意: {w}")
        if args.verify:
            result = _verify(exporter, out_dir, zipped)
            ids[region], shown = result.pop("ids"), result.pop("note")
            summary["verify"] = result.pop("verdict")
            summary["verify_detail"] = result
            print(f"  {region:10s} {summary['verify']} {shown}", flush=True)
            failed |= not summary["verify"].startswith("OK")

    # 別の島の物に同じ番号を付けていないか(境界の BaseVoltage だけは共通)
    names = list(ids)
    shared = check_references([os.path.join(out_dir, n) for n in BOUNDARY_XML])["declared"] if ids else set()
    for n, a in enumerate(names):
        for b in names[n + 1:]:
            both = (ids[a] & ids[b]) - shared
            if both:
                failed = True
                print(f"  {a} と {b} に同じ番号の物が {len(both)} 個ある")

    order = list(CANONICAL_ISLANDS) if canonical else list(REGION_FREQUENCY_HZ)
    merged = sorted([*kept.values(), *rows],
                    key=lambda r: order.index(r["region"]) if r["region"] in order else len(order))
    with open(index_path, "w", encoding="utf-8") as fh:
        json.dump({"profiles": [*PROFILES, "EQ_BD", "TP_BD"], "boundary_voltages_kv": boundary["voltages_kv"],
                   "regions": merged}, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(f"\nWrote {len(rows)} region(s) + boundary to {out_dir}/ (index now holds {len(merged)} regions)")
    # 正典は、確かめに落ちたら失敗で終わる。旧系譜は解けない地域があることが分かっているので、表に出すだけ
    return 1 if failed and canonical else 0


if __name__ == "__main__":
    raise SystemExit(main())
