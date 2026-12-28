"""UC→潮流 ディスパッチ注入層 — UC_HANDOFF契約の消費側（タスク#6）。

設計（docs/UC_HANDOFF.md の契約に従う）:
1. **解く前に ybus_gate** — FAILした島の上では注入も再ソルブもしない
2. **地域×燃料の集計レベルで注入**（v1）— UC側発電機（GeoJSON plants由来の
   シナリオ機集合）とPF側発電機（GridNetwork→pandapower）は別実体で、
   機別1:1対応は存在しない。時刻断面の燃料別合計MWを、PF側の同燃料
   グループへ**容量比例**で配分する。
3. mainの potencia pipeline は変更しない — ``build_and_solve`` が返す
   解き済みnetの ``gen.p_mw`` を上書きして再ソルブする事後注入方式
   （並行開発の衝突回避と、merit-order初期解との比較可能性のため）。

整合性の限界（開示）: UC側の需要（OCCTOエリアピーク×形状）とPF側の需要
（実測ピン+合成残差）は独立に作られている。検証ドライバは PF側 load を
UC断面の地域純需要へスケールして需給を揃え、残差は slack に現れる —
slackの大きさが「UC運用断面とPF網の整合度」のKPIになる。

貯蔵設備の放電（2026-12-26）: 発電所の層は揚水を hydro と書き、蓄電池はシナリオの地域ごとの合計で場所が無い。
どちらも網に同じ燃料の発電機が無く、そのまま slack に落ちていた。揚水は水力の発電機に載せ、蓄電池は、充電を
需要に足すのと同じように需要から引く（``settle_storage``）。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import numpy as np

from src.model.generator import Generator
from src.uc.models import UCResult
from src.uc.scenario import FUEL_MAP
from src.utils.logging_config import get_logger

logger = get_logger(__name__)

#: 発電所の層に区別の無い燃料の受け先。層は揚水を hydro と書くので、UC の揚水の発電は水力の発電機に載せる
PF_FUEL_FALLBACK = {"pumped_hydro": "hydro"}
#: 場所を持たない貯蔵設備（シナリオの地域ごとの合計）。網の発電機に載り切らない分は、充電と同じく需要の側で扱う
UNPLACED_STORAGE = ("battery",)


def normalize_fuel(fuel_type: Optional[str]) -> str:
    """UC側・PF側双方の燃料語彙を共通正規形（lng等）へ揃える。"""
    rf = (fuel_type or "").lower()
    return FUEL_MAP.get(rf, rf or "unknown")


def uc_snapshot(
    uc_result: UCResult,
    generators: List[Generator],
    t: int,
    region: Optional[str] = None,
) -> Dict[str, float]:
    """UC解の時刻断面 t を {正規化燃料: MW} に集計する。

    storageの充電（負値）は発電側には計上しない（需要側に現れるべき量
    だが、v1の単一地域検証では正味発電のみを注入対象とする）。
    """
    gen_map = {g.id: g for g in generators}
    out: Dict[str, float] = {}
    for sched in uc_result.schedules:
        g = gen_map.get(sched.generator_id)
        if g is None or (region and g.region != region):
            continue
        if t >= len(sched.power_output_mw):
            continue
        p = float(sched.power_output_mw[t])
        if p <= 0:
            continue
        fuel = normalize_fuel(g.fuel_type)
        out[fuel] = out.get(fuel, 0.0) + p
    return out


def _active_gens(net, gen_mask=None):
    """注入の対象の発電機（稼働中・slack でない・gen_mask の中）と、その燃料の正規形。"""
    gen = net.gen
    is_slack = (gen["slack"].fillna(False).astype(bool)
                if "slack" in gen.columns else
                np.zeros(len(gen), dtype=bool))
    active = gen["in_service"].astype(bool) & ~is_slack
    if gen_mask is not None:
        active &= gen_mask.reindex(gen.index, fill_value=False).astype(bool)
    return active, gen["type"].map(normalize_fuel)


def settle_storage(net, fuel_mw: Dict[str, float], gen_mask=None) -> Tuple[Dict[str, float], Dict[str, float]]:
    """貯蔵設備の放電を、網の側で受けられる形に直す。→ (載せる燃料別 MW, {燃料: 需要から引く MW})

    揚水は、網に揚水の発電機が無ければ水力の発電機に足す（PF_FUEL_FALLBACK）。蓄電池は、網の蓄電池に載る分だけ
    載せ、残りは需要から引く（UNPLACED_STORAGE。発電所の層の蓄電池は東北 40 MW・九州 50 MW だけで、シナリオは
    地域ごとに 100〜1,200 MW）。充電は、呼び出し元がすでに需要に足している。

    直さないと、どちらもそのまま slack に落ちる。UC は最適値との差 1% で止まるので、貯蔵設備をどの時刻に使うかは、
    入力のわずかな違いや計算機で変わる。沖縄の 11 時の slack は、網が同じでも 34 MW にも 125 MW にもなった。
    """
    active, fuels_pf = _active_gens(net, gen_mask)

    def room(fuel: str) -> float:
        return float(net.gen.loc[active & (fuels_pf == fuel), "max_p_mw"].sum())

    placed, netted = dict(fuel_mw), {}
    for fuel, to in PF_FUEL_FALLBACK.items():
        if placed.get(fuel, 0.0) > 0 and not room(fuel) and room(to):
            placed[to] = placed.get(to, 0.0) + placed.pop(fuel)
    for fuel in UNPLACED_STORAGE:
        mw = placed.get(fuel, 0.0)
        if mw > room(fuel):
            netted[fuel] = mw - room(fuel)
            placed[fuel] = room(fuel)
    return {fuel: mw for fuel, mw in placed.items() if mw or fuel not in netted}, netted


def inject_dispatch(net, fuel_mw: Dict[str, float], gen_mask=None) -> Dict:
    """燃料別MWをPF側genへ容量比例で注入する（slack機は対象外）。

    Args:
        gen_mask: net.gen に対するbooleanマスク（多地域島でzone別に注入する
            場合に対象genを絞る）。Noneなら全gen。

    Returns:
        report dict:
        - injected_mw: 実際に gen.p_mw へ載った合計
        - requested_mw: UC断面の要求合計
        - clipped: {fuel: 超過MW} — PF側容量が要求より小さい燃料
        - unmatched: {fuel: MW} — PF側に該当燃料の発電機がない
        - zeroed_gens: 要求に現れない燃料の稼働genを0化した台数
          （UCでOFFの燃料はPF側でも止める — コミットメントの反映）
    """
    gen = net.gen
    active, fuels_pf = _active_gens(net, gen_mask)

    report = {"requested_mw": round(sum(fuel_mw.values()), 1),
              "injected_mw": 0.0, "clipped": {}, "unmatched": {},
              "zeroed_gens": 0}

    # UC断面に現れない燃料の非slack機は0へ（コミットメントOFFの反映）
    for fuel in set(fuels_pf[active]) - set(fuel_mw):
        mask = active & (fuels_pf == fuel)
        n_on = int((gen.loc[mask, "p_mw"] > 0).sum())
        if n_on:
            net.gen.loc[mask, "p_mw"] = 0.0
            report["zeroed_gens"] += n_on

    for fuel, mw in fuel_mw.items():
        mask = active & (fuels_pf == fuel)
        cap = float(gen.loc[mask, "max_p_mw"].sum())
        if cap <= 0:
            report["unmatched"][fuel] = round(mw, 1)
            continue
        take = min(mw, cap)
        if mw > cap:
            report["clipped"][fuel] = round(mw - cap, 1)
        net.gen.loc[mask, "p_mw"] = (
            gen.loc[mask, "max_p_mw"] / cap * take
        )
        report["injected_mw"] += take
    report["injected_mw"] = round(report["injected_mw"], 1)
    logger.info("UC dispatch injected: %s", report)
    return report


def scale_loads_to(net, target_mw: float, load_mask=None) -> float:
    """PF側の有効負荷合計をUC断面の地域純需要へスケールする。

    Args:
        load_mask: net.load に対するbooleanマスク（多地域島でzone別に
            スケールする場合）。Noneなら全load。

    Returns: 適用した倍率。
    """
    active = net.load["in_service"].astype(bool)
    if load_mask is not None:
        active &= load_mask.reindex(net.load.index, fill_value=False).astype(bool)
    cur = float(net.load.loc[active, "p_mw"].sum())
    if cur <= 0 or target_mw <= 0:
        return 1.0
    ratio = target_mw / cur
    net.load.loc[active, "p_mw"] *= ratio
    net.load.loc[active, "q_mvar"] *= ratio
    return ratio


def inject_dispatch_by_zone(
    net,
    fuel_mw_by_zone: Dict[str, Dict[str, float]],
    zone_demand_mw: Dict[str, float],
    gen_zone_override: Optional[Dict[int, str]] = None,
) -> Dict[str, Dict]:
    """多地域同期島ネット（bus 'zone'=地域名）へ地域別にUC断面を注入する。

    地域ごとに load をUC純需要へスケールし、gen へ容量比例注入する。網に対応する発電機の無い貯蔵設備の
    放電は ``settle_storage`` で直してから載せる（需要から引いた分は report の netted）。
    指定地域に属さないバスの load/gen は触らない。zone列が無い島ネットは
    対象外（build_island_networks 由来であることが前提）。

    Args:
        gen_zone_override: {gen_idx: region} — busのzoneと実際の帰属が
            異なるgen（bbox重複帰属の橘湾火力・敦賀火力等、
            capacity_bridge が生成）の注入先を上書きする。

    Returns: {region: {"load_scale": 倍率, "injection": inject_dispatchのreport}}
    """
    # pandapowerはbusに既定でzone列を持つ（None埋め）— 値の実在で判定する
    if "zone" not in net.bus.columns or net.bus["zone"].isna().all():
        raise ValueError(
            "net.bus の zone が未設定 — build_island_networks 由来の"
            "多地域島ネットにのみ適用できる")
    zone_of_bus = net.bus["zone"]
    gen_zone = net.gen["bus"].map(zone_of_bus)
    for gi, region in (gen_zone_override or {}).items():
        if gi in gen_zone.index:
            gen_zone.loc[gi] = region
    load_zone = net.load["bus"].map(zone_of_bus)
    out: Dict[str, Dict] = {}
    for region, fuel_mw in fuel_mw_by_zone.items():
        fuel_mw, netted = settle_storage(net, fuel_mw, gen_mask=(gen_zone == region))
        ratio = scale_loads_to(
            net, float(zone_demand_mw.get(region, 0.0)) - sum(netted.values()),
            load_mask=(load_zone == region))
        rep = inject_dispatch(net, fuel_mw, gen_mask=(gen_zone == region))
        rep["netted"] = {fuel: round(mw, 1) for fuel, mw in netted.items()}
        out[region] = {"load_scale": round(ratio, 4), "injection": rep}
    return out
