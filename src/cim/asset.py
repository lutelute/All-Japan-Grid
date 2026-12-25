"""線の資産の情報(導体数・地中の区間)を、交換の一式とは別のファイルに書く。

CGMES 2.4.15 の EQ には、導体数と地中・架空の別を書く属性が無い。CIM の本体では、資産の仕様を表す AssetInfo の
仲間に置き場があるので、それを使う。

* ``WireSpacingInfo``(IEC 61968 の AssetInfo の下位のクラス) … 1 相あたりの導体数 ``phaseWireCount``、ケーブルか
  ``isCable``、用途 ``usage``
* ``WirePosition`` … 導体の相。CIM では WireSpacingInfo に 1 つ以上要る。位置(xCoord・yCoord)は資料が無いので
  書かない
* ``PowerSystemResource.AssetDatasheet`` … 回線(ACLineSegment)から WireSpacingInfo への参照。1 つしか付けられない

1 つの回線に架空と地中が混じるときは、長いほうの仕様を付ける。残りと、標準に属性が無いものは、このデータセットの
名前空間 ``ajg`` で回線に書く。

* ``ajg:ACLineSegment.cableLength`` … 地中・海底の区間の km
* ``ajg:ACLineSegment.overheadWireCount`` … 地中のほうが長い回線の、架空の区間の導体数
* ``ajg:ACLineSegment.conductorsSource`` … 導体数の根拠
* ``ajg:ACLineSegment.estimatedRouteLength`` … 道筋が測ったものでない区間の km(GL の道筋を使うときの目安)

このファイルのプロファイルの URI は、このデータセットが付けたもので、IEC・ENTSO-E の標準のプロファイルではない。
そのため ``<島>_L2.zip`` には入れない(知らないプロファイルが混じると読めないソフトがある)。

読む列は ``net.line`` の ``n_conductors``(架空の区間の 1 相あたりの導体数。0 は不明)・``conductors_src``(根拠)・
``cable_km``・``est_km``。導体数も地中の区間も、どの線にも値が無ければ(列が無いか、0 だけなら)ファイルを作らない。
"""

from __future__ import annotations

import math
from typing import Dict, Optional, Tuple

from .core import MODELING_AUTHORITY, RdfWriter, clip, mrid, num
from .structure import column, number, text

PROFILE_ASSET = f"{MODELING_AUTHORITY}/CIM/LineAsset/1/0"
COLUMNS = ("n_conductors", "conductors_src", "cable_km", "est_km")
SOURCE_MAX = 256
# usage を transmission と書く電圧(kV)。22・33 kV は配電にも使うので、用途を書かない
TRANSMISSION_KV = 60.0


def build_assets(exporter) -> Optional[RdfWriter]:
    """資産のファイルを組み立てる。書くものが無ければ None。

    Args:
        exporter: 組み立て終わった :class:`src.cim.level2.Level2Exporter`(回線の番号と構造を使う)。
    """
    line, s = exporter.net.line, exporter.structure
    rows = {int(i): v for i, *v in zip(line.index, *(column(line, c) for c in COLUMNS), column(line, "length_km"))}
    # 網を組む側(src/powerflow/full_from_built.py)は、正典に欄が無くても列を 0 で作る。どの線にも値が無いときの 0 は
    # 「地中は 0 km」ではなく「資料が無い」。区別しないと、根拠なしに全部の線を架空と書くことになる
    if not any(number(wires) > 0 or number(cable) > 0 for wires, _source, cable, *_rest in rows.values()):
        return None
    out = RdfWriter(PROFILE_ASSET, info=exporter.info.with_(description=(
        f"All-Japan-Grid {exporter.region} の線の導体数と地中の区間。{exporter.region}_L2_EQ.xml の ACLineSegment に"
        "付く。プロファイルはこのデータセットのもので、CGMES 2.4.15 の標準のプロファイルではない。")))
    sheets: Dict[Tuple[int, Optional[bool], bool], str] = {}
    segments = []
    for i in sorted(s.lines, key=lambda i: (s.circuits[i].key, s.circuits[i].first)):
        wires, source, cable, estimated, length = rows[i]
        wires, source = max(int(number(wires)), 0), text(source)
        cable, estimated, length = number(cable, math.nan), number(estimated), number(length)
        known = cable >= 0          # NaN(分からない)なら False
        if not wires and not known:
            continue
        is_cable = cable > length / 2.0 if known else None
        # 導体数は架空の区間の数なので、地中の仕様には書かない
        sheet = (0 if is_cable else wires, is_cable, s.bus_kv[s.line_ends[i][0]] >= TRANSMISSION_KV)
        sheets.setdefault(sheet, mrid("l2", "WireSpacingInfo", exporter.region, *sheet))
        attrs = {"ajg:ACLineSegment.cableLength": num(cable) if known and cable > 0 else None,
                 "ajg:ACLineSegment.overheadWireCount": wires if wires and is_cable else None,
                 "ajg:ACLineSegment.conductorsSource": clip(source, SOURCE_MAX) if source and wires else None,
                 "ajg:ACLineSegment.estimatedRouteLength": num(estimated) if estimated > 0 else None}
        segments += [(m, attrs, sheets[sheet]) for m in exporter.circuit_ids[i]]
    if not segments:
        return None
    for (wires, is_cable, transmission), m in sorted(sheets.items(), key=lambda x: x[1]):
        kind = {True: "地中", False: "架空", None: "架空か地中か不明"}[is_cable]
        out.obj("WireSpacingInfo", m,
                {"IdentifiedObject.name": f"{kind} {wires} 導体" if wires else kind,
                 "WireSpacingInfo.isCable": is_cable,
                 "WireSpacingInfo.phaseWireCount": wires or None},
                enums={"WireSpacingInfo.usage": "WireUsageKind.transmission" if transmission else None})
        for phase in "ABC":
            out.obj("WirePosition", mrid("l2", "WirePosition", m, phase), {"IdentifiedObject.name": f"{phase} 相"},
                    {"WirePosition.WireSpacingInfo": m}, {"WirePosition.phase": f"SinglePhaseKind.{phase}"})
    for m, attrs, sheet in segments:
        out.obj("ACLineSegment", m, attrs, {"PowerSystemResource.AssetDatasheet": sheet}, about=True)
    return out.depends_on(exporter.eq.model_id)
