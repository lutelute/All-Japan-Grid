"""All-Japan-Grid を CIM(IEC 61970 / ENTSO-E CGMES 2.4.15、CIM16)で書き出す部品。

* Level 2(:mod:`src.cim.level2`) … 正典の網を解いた 1 断面。EQ・TP・SSH・SV・GL の一式で、交換と潮流計算に使う。
  クラスの対応と仮定は docs/CIM_PROFILE.md。
* Level 1(:mod:`src.cim.exporter`) … 元の地物の目録。EQ と GL だけで、電気の値とつながりを持たない。

共通の部品は :mod:`src.cim.core`(番号・見出し・書き手)と :mod:`src.cim.boundary`(公称電圧を定義する境界)。
書き出しは標準ライブラリだけで動く。
"""

from .core import NS_CIM, NS_RDF, NS_MD, mrid, RdfWriter, PROFILE_EQ, PROFILE_GL

__all__ = [
    "NS_CIM",
    "NS_RDF",
    "NS_MD",
    "mrid",
    "RdfWriter",
    "PROFILE_EQ",
    "PROFILE_GL",
]
