"""介入#82: 需要を配らない敷地(発電所の構内・開閉所・変換所・ケーブルの立ち上がり・調相設備・計測点)。

潮流計算の網は、県ごとの需要を変電所の母線へ電圧の重みで配る(``full_from_built.allocate_loads``)。もとは OSM の
``power=substation`` のすべてに配っていたので、配電用の変圧器が無い所にも需要が付いていた(正典に約 400 か所)。
地物の種類(``substation=``)と名前、発電所の構内の印(``plant_sites``、介入#83)から、需要の無い敷地を見分けて
正典の点に ``kind`` として書く。需要の合計(県・区域)は変えず、残りの変電所へ配る。

* 種類が generation・transition・converter・compensation・switching・measurement のもの
* 名前に「開閉所」「変換所」「ケーブルヘッド」が付くもの
* 発電所の構内の印があり、種類が需要のある変電所(配電用・需要家・鉄道)でなく、電力会社の公表の一覧にも無いもの → "plant"

電力会社の公表の変圧器の一覧に配電用の変圧器(2 次 20 kV 未満)があるのに種類が合わない所は、DB の C 層の行で
``substation=distribution`` に直してある(元の値は ``_osm:substation``)。無効化は環境変数 ``AJG_NO_LOAD_KINDS=0``。
"""
from __future__ import annotations

import os
from typing import Optional

#: 需要の無い種類 → 日本語の説明
NO_LOAD_KINDS = {
    "generation": "発電所の構内",
    "transition": "ケーブルの立ち上がり",
    "converter": "変換所",
    "compensation": "調相設備",
    "switching": "開閉所",
    "measurement": "計測点",
    "plant": "発電所の構内の開閉設備",
}
#: 名前から分かる種類
_NAMES = (("開閉所", "switching"), ("変換所", "converter"), ("ケーブルヘッド", "transition"))
#: 需要のある変電所の種類
_LOAD_KINDS = frozenset(("distribution", "minor_distribution", "industrial", "traction"))


def enabled() -> bool:
    """需要を配らない種類を使うか(既定 ON)。"""
    return os.environ.get("AJG_NO_LOAD_KINDS") != "0"


def no_load_kind(props: dict) -> Optional[str]:
    """変電所の地物の属性 → 需要の無い敷地なら、その種類(``NO_LOAD_KINDS`` の鍵)。需要のある変電所は None。"""
    kind = props.get("substation")
    if kind in NO_LOAD_KINDS:
        return kind
    if props.get("_osm:substation"):
        return None        # 公表の変圧器の一覧で、配電用の変圧器があると確かめて種類を直したもの
    name = str(props.get("name") or "")
    for word, k in _NAMES:
        if word in name:
            return k
    listed = props.get("listed_voltage") or props.get("supplement_source") == "utility_disclosure"
    if props.get("plant_sites") and kind not in _LOAD_KINDS and not listed:
        return "plant"
    return None
