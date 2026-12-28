"""CGMES の境界のファイル(EQ_BD・TP_BD): 全部の島で共通に使う BaseVoltage。

CGMES では、交換に使う公称電圧を境界の EQ(EQ_BD)で 1 回だけ定義し、各モデルの EQ・TP はそれを参照する。
各モデルが同じ電圧を定義し直してはいけない(CGMES 2.4.15 の R.4.5.7.2)。境界に無い電圧は、各モデルが自分の EQ で
定義してよい(同じ規則)。

境界の電圧は :data:`BOUNDARY_VOLTAGES` で固定する。以前は「その回に書いた島が使った電圧」と前回の索引の和で決めて
いて、書き出す順番で中身が変わった(使われていない 30 kV が残っていた)。

BaseVoltage の番号は :func:`src.cim.core.base_voltage_mrid` で決まるので、境界と各モデルは必ず同じ物を指す。
"""

from __future__ import annotations

import os
from typing import Iterable, List, Optional, Tuple

from .core import (MODELING_AUTHORITY, PROFILE_EQ_BD, PROFILE_TP_BD, ModelInfo, RdfWriter, base_voltage_mrid, num,
                   zip_bytes)

# 日本の送電系統の公称電圧(kV)。正典(docs/data/built/all.json)の級は全部この中にある
BOUNDARY_VOLTAGES = [500.0, 275.0, 220.0, 187.0, 154.0, 132.0, 110.0,
                     77.0, 66.0, 33.0, 22.0, 6.6]

EQ_BD_NAME = "AllJapan_EQ_BD.xml"
TP_BD_NAME = "AllJapan_TP_BD.xml"
ZIP_NAME = "AllJapan_BD.zip"

# 境界は正典を作り直しても変わらないので、見出しの日時と版も固定する。電圧の並びを変えたら版を上げる
BOUNDARY_INFO = ModelInfo(
    created="2026-12-24T00:00:00Z", scenario_time="2026-12-24T00:00:00Z", version=2,
    description="All-Japan-Grid の境界。全部の島で共通に使う公称電圧(BaseVoltage)を定義する。",
    modeling_authority=f"{MODELING_AUTHORITY}#boundary")


_BOUNDARY_SET = frozenset(round(v, 3) for v in BOUNDARY_VOLTAGES)


def is_boundary_voltage(kv: float) -> bool:
    """``kv`` が境界のファイルで定義する電圧か。"""
    return round(float(kv), 3) in _BOUNDARY_SET


def _voltages(extra: Optional[Iterable[float]]) -> List[float]:
    """境界に書く電圧。固定の並びは必ず入れ、``extra`` にある電圧を足す。"""
    return sorted(_BOUNDARY_SET | {round(float(v), 3) for v in extra or ()}, reverse=True)


def write_base_voltage(writer: RdfWriter, kv: float) -> None:
    """BaseVoltage を 1 つ書く(境界の EQ と、境界に無い電圧を定義する各モデルの EQ で共通)。

    EQ_BD では name・description・entsoe:shortName が必須(各 1 つ)。
    """
    label = f"{float(kv):g} kV"
    writer.obj("BaseVoltage", base_voltage_mrid(kv),
               attrs={"IdentifiedObject.name": label,
                      "IdentifiedObject.description": f"公称電圧 {label}",
                      "entsoe:IdentifiedObject.shortName": label,
                      "BaseVoltage.nominalVoltage": num(kv)})


def build_boundary(voltages: Optional[Iterable[float]] = None) -> Tuple[RdfWriter, RdfWriter]:
    """境界の EQ と TP を組み立てる(ファイルには書かない)。

    この連系の境目に置く点(境界の TopologicalNode)は無いので、TP_BD は見出しだけになる。
    """
    eq_bd = RdfWriter(PROFILE_EQ_BD, info=BOUNDARY_INFO)
    for kv in _voltages(voltages):
        write_base_voltage(eq_bd, kv)
    tp_bd = RdfWriter(PROFILE_TP_BD, info=BOUNDARY_INFO).depends_on(eq_bd.model_id)
    return eq_bd, tp_bd


def generate_boundary(out_dir: str, voltages: Optional[Iterable[float]] = None, zipped: bool = False) -> dict:
    """``AllJapan_EQ_BD.xml`` と ``AllJapan_TP_BD.xml`` を ``out_dir`` に書く。

    Args:
        out_dir: 書き先。
        voltages: :data:`BOUNDARY_VOLTAGES` に足す公称電圧(kV)。L1(地物の台帳)の EQ は自分では電圧を定義
            しないので、使った電圧を全部渡す。L2 の EQ は境界に無い電圧を自分で定義するので、何も足さなくてよい。
        zipped: True なら、2 本をまとめた ``AllJapan_BD.zip`` も書く。

    Returns:
        電圧の並び・物の数・書いたファイルの場所。
    """
    eq_bd, tp_bd = build_boundary(voltages)
    os.makedirs(out_dir, exist_ok=True)
    eq_path = os.path.join(out_dir, EQ_BD_NAME)
    tp_path = os.path.join(out_dir, TP_BD_NAME)
    eq_bd.write(eq_path)
    tp_bd.write(tp_path)
    out = {
        "voltages_kv": _voltages(voltages),
        "eq_bd_objects": eq_bd.object_count,
        "eq_bd": eq_path,
        "tp_bd": tp_path,
    }
    if zipped:
        out["zip"] = os.path.join(out_dir, ZIP_NAME)
        with open(out["zip"], "wb") as fh:
            fh.write(zip_bytes([(EQ_BD_NAME, eq_bd.to_bytes()), (TP_BD_NAME, tp_bd.to_bytes())]))
    return out
