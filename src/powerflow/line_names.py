"""線名の読み方: 1 つの name に並んだ線名を分ける、回線や区間の番号を除いて線そのものの名前にする。

地物から網を組む ``snapped_topology`` と、組んだ正典から計算用の網を作る ``full_from_built`` の両方が使う。後の側は
``snapped_topology`` を読み込まない決まり(``tests/test_canonical_no_legacy_import.py``)なので、ここに置く。
"""
from __future__ import annotations

import re

from src.powerflow.line_media import base_name

#: ``第一福島線・第二福島線`` のように中黒やカンマで並べた線名の区切り。どの片も自分の名前を持つ線のときだけ割る。
#: 読点は割らない。関西電力送配電の一覧は、続けて通る 1 本の線を ``新生駒本町線、本町南線、本町北線`` と書く
_NAME_JOINT = re.compile(r"[・,，]")
_WHOLE_LINE_NAME = re.compile(r"\D.*線(-\d+)?")


def line_name_list(name_raw) -> list:
    """``香取線 / 湖南線`` や ``秦浜線;湘南線`` を線路名の列にする。

    ``第一福島線・第二福島線`` も 2 本の線の名前。``仙台A,B線``・``宗谷1号線・2号線`` のように、片が線の名前に
    なっていないものは 1 本の線(回線の番号を並べたもの)なので割らない。
    """
    raw = str(name_raw or "")
    if not raw:
        return []
    sep = ";" if ";" in raw else ("/" if "/" in raw else None)
    out = []
    for name in raw.split(sep) if sep else [raw]:
        parts = [p.strip() for p in _NAME_JOINT.split(name)]
        out += parts if len(parts) > 1 and all(_WHOLE_LINE_NAME.fullmatch(p) for p in parts) else [name.strip()]
    return [p for p in out if p]


def own_line_name(name) -> str:
    """線名から、回線番号・区間の番号(「植田緑ケ浜線-5」の -5)・末尾の「線」を除いた、線そのものの名前。

    同じ線が、地物によって「中信出川線」とも「中信出川-3」とも書いてある。
    """
    return re.sub(r"線?(-\d+)?$", "", base_name(name))
