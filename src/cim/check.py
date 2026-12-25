"""書いた CGMES の一式を、番号だけ見て確かめる(読み手のソフトは使わない)。

確かめるのは 2 つ。

* 参照(``rdf:resource="#_…"``・``rdf:about="#_…"``)の行き先が、同じ組のファイルか境界のファイルで定義されている
* 同じ番号(``rdf:ID``)の物を 2 回定義していない(R.4.8.2: 組み合わせるファイルの間で物が重ならない)

XML として読む厳しい検査は scripts/validate_cgmes.py にある。ここは西(XML で 170 MB)でも数秒で済むように、
バイト列のまま探す。
"""

from __future__ import annotations

import re
import zipfile
from collections import Counter
from typing import Dict, Iterable, Iterator, List, Set, Tuple

_DECLARED = re.compile(rb' rdf:ID="_([0-9a-f-]{36})"')
_REFERRED = re.compile(rb' rdf:(?:resource|about)="#_([0-9a-f-]{36})"')


def read_members(paths: Iterable[str]) -> Iterator[Tuple[str, bytes]]:
    """xml と zip の並びから、``(名前, 中身)`` を 1 つずつ返す。"""
    for path in paths:
        if path.endswith(".zip"):
            with zipfile.ZipFile(path) as zf:
                for name in zf.namelist():
                    yield name, zf.read(name)
        else:
            with open(path, "rb") as fh:
                yield path, fh.read()


def check_references(paths: Iterable[str]) -> Dict[str, object]:
    """1 つの組(島の 5 つと境界の 2 つ)を調べる。

    Returns:
        ``declared``(定義された番号の集合)・``references``(参照の数)・``dangling``(行き先の無い番号)・
        ``duplicated``(2 回以上定義された番号)。
    """
    declared: Counter = Counter()
    referred: Counter = Counter()
    for _name, data in read_members(paths):
        declared.update(_DECLARED.findall(data))
        referred.update(_REFERRED.findall(data))
    dangling: List[str] = sorted(m.decode() for m in referred if m not in declared)
    duplicated: List[str] = sorted(m.decode() for m, n in declared.items() if n > 1)
    ids: Set[bytes] = set(declared)
    return {"declared": ids, "references": sum(referred.values()), "dangling": dangling, "duplicated": duplicated}
