"""休止・廃止・建設中で、電気の流れていない設備を網から外す(介入#80)。

OSM では、使われなくなった線も、まだ建設中の線も ``power=line`` で描かれていることがある。そのまま読むと、
建設中の幹線や休止線が、通電している線として網に入る。区別の付く印は次の 3 つ:

- タグ: ``disused``・``abandoned``・``demolished``・``razed``・``removed``(``demolished:power`` などの形も)。撤去した線に
  ``power=line`` を残したまま ``demolished:power`` を足した描き方がある(北海道の線 15 本と変電所 4 か所)
- 電圧のタグが ``0``(送電を止めた線に付ける、OSM の書き方)
- 名前: 「休止線」「(廃止線)」「(建設中)」「計画地」「(旧)」など

1 本の way に線名が 2 つ以上あるとき(併架)は、全部に印があるときだけ外す。「【増強後廃線】」は、いまは使っている
線なので外さない。「猪苗代旧幹線」「野中旧線」のように、旧の付く名前のまま使われている線も外さない。機械で付けた
線名(「A変電所~B変電所線」)は、端の変電所の名前が入っているだけなので見ない。

発電所の層(``data/{region}_plants.geojson``)にも同じ印を使う(idle_plant)。廃止した発電所は、容量を 0 にするだけ
だと燃料別の既定の容量に化けるので、発電機に数えないことを印で示す。

印が実際と違うときは、手直し(enrichments)の ``service_state`` に ``in_service`` か ``out_of_service`` を入れると、
そちらを優先する。``standby`` は、発電所の層で、系統に電気を送らない非常用の発電機(データセンターなど)。

``unverified`` は、線は描かれているが、使っている線か確かめられないもの(介入#86)。会社の公表の線の一覧にも地図にも無く、
電圧も書かれていないのに、いまの網の 2 点を並べて結んでいる線に付ける。線は地図に残すが、網にはつながない
(付け漏れは scripts/check_unverified_lines.py が並べる)。
無効化: 環境変数 ``AGJ_SERVICE_STATE=off``。
"""
from __future__ import annotations

import os
import re
from typing import Optional

KEY = "service_state"
_TAGS = tuple(state + form for state in ("disused", "abandoned", "demolished", "razed", "removed", "dismantled")
              for form in ("", ":power"))
_NO = {"", "no", "none", "false", "0"}
_NAME = re.compile(r"休止|廃止線|建設中|工事中|計画地|[(（](旧|廃線)[)）]")
_SPLIT = re.compile(r"[;；/／・]")


def enabled() -> bool:
    return os.environ.get("AGJ_SERVICE_STATE") != "off"


def idle_plant(props, copies: bool = False) -> Optional[str]:
    """発電所の層の地物を、発電機に数えない理由。数えるなら None。

    - ``osm_removed``: OSM から消えた地物。記録として層に残してある(別の番号で描き直されていることが多い)
    - 廃止・休止・建設中(out_of_service)
    - ``same_site``(``copies=True`` のとき): 同じ敷地の 2 つ目の地物(属性 ``plant_site``。src/powerflow/plant_terminals.py)。
      同じ発電所を自分で 1 つにまとめない読み手が使う
    """
    if not enabled():
        return None
    if props.get("_osm_removed"):
        return "osm_removed"
    if copies and props.get("plant_site"):
        return "same_site"
    return out_of_service(props)


def unverified(props) -> bool:
    """線は描かれているが、使っている線か確かめられないか。網にはつながない。"""
    return enabled() and str(props.get(KEY) or "").strip() == "unverified"


def out_of_service(props) -> Optional[str]:
    """電気が流れていないと分かる理由。使われている(または分からない)設備なら None。"""
    state = str(props.get(KEY) or "").strip()
    if state == "in_service":
        return None
    if state in ("out_of_service", "standby"):
        return KEY
    for k in _TAGS:
        if str(props.get(k) or "").strip().lower() not in _NO:
            return k
    volts = [v.strip() for v in str(props.get("voltage") or "").split(";") if v.strip()]
    if volts and all(v == "0" for v in volts):
        return "voltage=0"
    name = str(props.get("name") or "")
    if "~" in name or "_name_source" in props:
        return None
    parts = [p for p in _SPLIT.split(name) if p.strip()]
    if parts and all(_NAME.search(p) for p in parts):
        return "name"
    return None
