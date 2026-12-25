"""介入#82: 需要を配らない敷地(発電所の構内・開閉所・変換所・ケーブルの立ち上がり・調相設備・計測点)。

潮流計算の網は、県ごとの需要を変電所の母線へ電圧の重みで配る(``full_from_built.allocate_loads``)。もとは OSM の
``power=substation`` のすべてに配っていたので、配電用の変圧器が無い所にも需要が付いていた(正典に約 400 か所)。
地物の種類(``substation=``)と名前、発電所の構内の印(``plant_sites``、介入#83)から、需要の無い敷地を見分けて
正典の点に ``kind`` として書く。需要の合計(県・区域)は変えず、残りの変電所へ配る。

* 種類が generation・transition・converter・compensation・switching・measurement のもの
* 名前に「開閉所」「変換所」「ケーブルヘッド」が付くもの
* 発電所の構内の印があり、種類が需要のある変電所(配電用・需要家・鉄道)でなく、電力会社の公表の一覧にも無いもの → "plant"
* 名前が風力・太陽光の発電所のもの、名前が「発電所」で終わり、種類が需要のある変電所でも公表の一覧のものでもないもの → "plant"

需要家(工場・鉄道)の受電設備は、電力会社の変電所と分けて "industrial"・"traction" と書く(:func:`site_kind`)。需要はあるが、
電力会社の配電用変電所とは別の配り方をする(介入#93)。鉄道の変電所には ``substation=traction`` の無いものが約 90 か所あるので、
事業者(``operator``)が鉄道の会社のものも "traction" とみる。

電力会社の公表の変圧器の一覧に配電用の変圧器(2 次 20 kV 未満)があるのに種類が合わない所は、DB の C 層の行で
``substation=distribution`` に直してある(元の値は ``_osm:substation``)。無効化は環境変数 ``AJG_NO_LOAD_KINDS=0``。
"""
from __future__ import annotations

import os
import re
import unicodedata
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
#: 需要家の受電設備の種類(電力会社の公表の変電所の一覧には無い)
CUSTOMER_KINDS = {"industrial": "工場などの受電設備", "traction": "鉄道の変電所"}
#: 鉄道の会社の名前(OSM の ``operator``)
_RAILWAY = re.compile(r"鉄道|電鉄|地下鉄|交通局|モノレール|ライトレール|電気軌道|JR|Railway|Metro")
#: 名前から分かる種類
_NAMES = (("開閉所", "switching"), ("変換所", "converter"), ("ケーブルヘッド", "transition"))
_RENEWABLE = re.compile(r"風力|ウイ?ィ?ンド|太陽光|ソーラー|[Ss]olar|[Ww]ind [Ff]arm")
_PLANT_NAME = re.compile(r"発電所(変電設備)?(（.*）)?$")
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
    if listed or kind in ("distribution", "minor_distribution"):
        return None
    if _RENEWABLE.search(name) or (kind not in _LOAD_KINDS and (props.get("plant_sites") or _PLANT_NAME.search(name))):
        return "plant"
    return None


def site_kind(props: dict) -> str:
    """正典の点に書く種類: 需要の無い敷地(``NO_LOAD_KINDS``)か、需要家の受電設備(``CUSTOMER_KINDS``)。電力会社の変電所は ""。"""
    found = no_load_kind(props)
    if found:
        return found
    if props.get("listed_voltage") or props.get("_osm:substation") or props.get("supplement_source") == "utility_disclosure":
        return ""                                      # 電力会社の公表の一覧にある変電所
    kind = props.get("substation")
    if kind in CUSTOMER_KINDS:
        return kind
    return "traction" if _RAILWAY.search(unicodedata.normalize("NFKC", str(props.get("operator") or ""))) else ""


def merge_kind(a: str, b: str) -> str:
    """同じ敷地の 2 つの地物の種類を 1 つにする。電力会社の変電所("") > 需要家 > 需要の無い敷地 の順に残す。"""
    return min((a or "", b or ""), key=lambda k: (k != "", k in NO_LOAD_KINDS))
