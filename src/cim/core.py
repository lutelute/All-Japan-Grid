"""CIM/CGMES の共通部品: 名前空間、変わらない番号(mRID)、ファイルの見出し、RDF/XML の書き手、zip。

標準は ENTSO-E CGMES 2.4.15(CIM16)。ここで守る決まり(番号は CGMES 2.4.15 本文の規則):

  * そのファイルで定義する物は ``rdf:ID="_<uuid>"``、ほかのプロファイルで定義した物に値を足すときは
    ``rdf:about="#_<uuid>"`` と書く(R.4.1.3)。SSH はすべて ``rdf:about``、TP の Terminal も ``rdf:about``。
  * 参照は ``rdf:resource="#_<uuid>"``、列挙の値は ``rdf:resource="<名前空間><列挙>.<値>"``。
  * どのファイルも先頭に ``md:FullModel`` を置く(R.4.3.2・R.4.3.3)。必須の欄は profile・created・scenarioTime・
    version・description・modelingAuthoritySet。
  * モデルの番号(``md:FullModel`` の rdf:about)は中身から決める。中身が同じなら同じ、変われば変わる(R.4.3.4)。
  * zip には .xml だけを入れ、フォルダを作らない(R.4.6.4)。

標準ライブラリだけで動く。
"""

from __future__ import annotations

import glob
import hashlib
import io
import json
import os
import re
import uuid
import zipfile
from dataclasses import dataclass, replace
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Union
from xml.sax.saxutils import escape

# ---------------------------------------------------------------------------
# 名前空間(CGMES 2.4.15 / CIM16)
# ---------------------------------------------------------------------------
NS_CIM = "http://iec.ch/TC57/2013/CIM-schema-cim16#"
NS_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
NS_MD = "http://iec.ch/TC57/61970-552/ModelDescription/1#"
# ENTSO-E の拡張(shortName・LimitTypeKind など)
NS_ENTSOE = "http://entsoe.eu/CIM/SchemaExtension/3/1#"
# このデータセットの拡張。標準に属性が無いもの(ケーブル区間の長さ・根拠)だけに使う。資産のファイルにしか出ない
NS_AJG = "https://github.com/lutelute/All-Japan-Grid/CIM/SchemaExtension/1#"

_ENUM_NS = {"cim": NS_CIM, "entsoe": NS_ENTSOE, "ajg": NS_AJG}

# CGMES 2.4.15 のプロファイルの URI
PROFILE_EQ = "http://entsoe.eu/CIM/EquipmentCore/3/1"
# ConnectivityNode など、Operation の印が付いたクラスを EQ に書くときは、EquipmentCore とこれの両方を見出しに書く
PROFILE_EQ_OPERATION = "http://entsoe.eu/CIM/EquipmentOperation/3/1"
PROFILE_TP = "http://entsoe.eu/CIM/Topology/4/1"
PROFILE_SSH = "http://entsoe.eu/CIM/SteadyStateHypothesis/1/1"
PROFILE_SV = "http://entsoe.eu/CIM/StateVariables/4/1"
PROFILE_GL = "http://entsoe.eu/CIM/GeographicalLocation/2/1"
PROFILE_EQ_BD = "http://entsoe.eu/CIM/EquipmentBoundary/3/1"
PROFILE_TP_BD = "http://entsoe.eu/CIM/TopologyBoundary/3/1"

# モデルの作り手(Model.modelingAuthoritySet)。島ごとのファイルは末尾に #<島>、境界は #boundary を付ける
MODELING_AUTHORITY = "https://github.com/lutelute/All-Japan-Grid"

# 名前の長さの上限(CGMES 2.4.15 の 6.2 節)
NAME_MAX = 32
DESCRIPTION_MAX = 256
MODEL_DESCRIPTION_MAX = 2000

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL_VERSION_JSON = os.path.join(_ROOT, "docs", "data", "MODEL_VERSION.json")
DATA_DIR = os.path.join(_ROOT, "data")
# 基底の OSM のファイルの先頭にある、断面の日時(scripts/osm_refresh_inplace.py が書く)
_FETCHED_AT = re.compile(r'"fetched_at"\s*:\s*"([^"]+)"')

# 変わらない番号の種。uuid5(_MRID_ROOT, 鍵) は、いつ・どの機械で作っても同じになる
_MRID_ROOT = uuid.UUID("a3e1d2c4-0000-5000-8000-616c6c6a7067")
_MRID_ROOT_BYTES = _MRID_ROOT.bytes


def mrid(*parts: object) -> str:
    """鍵 ``parts`` から決まる UUID(バージョン 5)の文字列を返す。

    同じ鍵なら必ず同じ番号になる。鍵には、行番号のように作り直すと変わるものを入れない。

    Args:
        *parts: 鍵の部品。``|`` でつないで使う。

    Returns:
        UUID の文字列(例 ``"3f2504e0-4f89-51d3-9a0c-0305e82c3301"``)。``uuid.uuid5`` と同じ値。
    """
    # uuid.uuid5 は UUID の物を作る分だけ遅い(1 島で数十万回呼ぶ)ので、同じ計算を直に書く
    raw = hashlib.sha1(_MRID_ROOT_BYTES + "|".join(map(str, parts)).encode("utf-8"),
                       usedforsecurity=False).digest()
    b = bytearray(raw[:16])
    b[6] = b[6] & 0x0F | 0x50
    b[8] = b[8] & 0x3F | 0x80
    h = b.hex()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def base_voltage_mrid(kv: float) -> str:
    """公称電圧 ``kv``(kV)の BaseVoltage の番号。L1・L2・境界のファイルで共通。"""
    return mrid("basevoltage", round(float(kv), 3))


def num(value: float) -> str:
    """数値を有効数字 12 桁の文字列にする。

    以前は小数 4〜6 桁に丸めていて、読み戻した網の電圧が元と 1e-5 pu ずれた(北海道)。12 桁なら丸めの影響は
    潮流計算の許容誤差より小さい。
    """
    return f"{float(value) + 0.0:.12g}"


def clip(text: str, limit: int = NAME_MAX) -> str:
    """文字数の上限に合わせて切る(末尾の空白は落とす)。"""
    return text if len(text) <= limit else text[:limit].rstrip()


# ---------------------------------------------------------------------------
# ファイルの見出し(md:FullModel)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ModelInfo:
    """``md:FullModel`` の欄のうち、ファイルの中身から決まらないもの。

    書き出した時刻は入れない(2 回書いて同じバイト列にするため)。
    """

    created: str = "2026-12-24T00:00:00Z"
    scenario_time: str = "2026-12-21T21:22:51Z"
    version: int = 1
    description: str = ""
    modeling_authority: str = MODELING_AUTHORITY

    def with_(self, **changes) -> "ModelInfo":
        """一部の欄を差し替えた写しを返す。"""
        return replace(self, **changes)


def _utc(value: object, default: str) -> str:
    """ISO 8601 の時刻を、末尾 ``Z`` の UTC の書き方にそろえる。"""
    text = str(value or "").strip()
    if not text:
        return default
    return text.replace("+00:00", "Z") if text.endswith("+00:00") else text


def osm_snapshot_time(data_dir: str = DATA_DIR) -> str:
    """設備のもとデータ(基底の OSM)の断面の日時。分からなければ空。

    ``<地域>_lines.geojson`` の ``fetched_at`` のうち、最も新しいもの。基底のファイルから直に読むので、
    MODEL_VERSION.json の ``osm_snapshot``(scripts/record_osm_snapshot.py が同じ欄から書く)を書き直す前でも合う。
    """
    found: List[str] = []
    for path in glob.glob(os.path.join(data_dir, "*_lines.geojson")):
        with open(path, encoding="utf-8") as fh:
            found += _FETCHED_AT.findall(fh.read(4096).split('"features"')[0])
    return max(found, default="")


def _stamp(path: str) -> dict:
    """正典の版の記録(MODEL_VERSION.json)。読めなければ空。

    作り直しの途中(scripts/regenerate_all.py)では、まだ書いていない今回の値を環境変数 AJG_MODEL_STAMP から読む。
    記録は全段が成功してから書くので、ファイルだけを見ると、見出しが 1 つ前の作り直しの日時になる。
    """
    now = os.environ.get("AJG_MODEL_STAMP") if path == MODEL_VERSION_JSON else None
    try:
        if now:
            return json.loads(now)
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def load_model_info(path: str = MODEL_VERSION_JSON, **changes) -> ModelInfo:
    """正典の版(docs/data/MODEL_VERSION.json)と基底のデータから、見出しの値を作る。

    * created      … 正典を作り直した時刻(generated_at)
    * scenarioTime … 設備のもとデータの日時(:func:`osm_snapshot_time`)。需要は特定の日時の実績ではない
    * version      … created の日付と時(UTC)を並べた整数(例 2026122322)。標準の型が整数なので、git の版は
      description に書く。同じ日に作り直しても別の値になるよう、時まで入れる

    分からない欄は :class:`ModelInfo` の既定値を使う。
    """
    base = ModelInfo()
    created = _utc(_stamp(path).get("generated_at"), base.created)
    digits = created[:13].replace("-", "").replace("T", "")
    return base.with_(**{
        "created": created,
        "scenario_time": _utc(osm_snapshot_time(), base.scenario_time),
        "version": int(digits) if digits.isdigit() else base.version,
        **changes})


def model_version_tag(path: str = MODEL_VERSION_JSON) -> str:
    """正典の版の印(MODEL_VERSION.json の model_version)。無ければ空。"""
    return str(_stamp(path).get("model_version") or "")


# ---------------------------------------------------------------------------
# RDF/XML の書き手
# ---------------------------------------------------------------------------
_TAGS: Dict[str, str] = {}


def _tag(name: str) -> str:
    """クラス・属性の名前に接頭辞を付ける(``entsoe:`` などが付いていればそのまま)。"""
    tag = _TAGS.get(name)
    if tag is None:
        tag = _TAGS[name] = name if ":" in name else f"cim:{name}"
    return tag


def _text(value: object) -> str:
    """属性の値を XML の文字列にする。真偽値は ``true``/``false``(xsd:boolean)。"""
    if value is True:
        return "true"
    if value is False:
        return "false"
    text = value if type(value) is str else str(value)
    if "&" in text or "<" in text or ">" in text or '"' in text:
        return escape(text, {'"': "&quot;"})
    return text


def enum_uri(value: str) -> str:
    """列挙の値の URI。``entsoe:LimitTypeKind.patl`` のように接頭辞を付けると、その名前空間になる。"""
    prefix, sep, rest = value.partition(":")
    return _ENUM_NS[prefix] + rest if sep else NS_CIM + value


class RdfWriter:
    """CGMES の 1 ファイルを組み立てる。

    :meth:`obj` で物を足し、最後に :meth:`write`(または :meth:`render`・:meth:`to_bytes`)で取り出す。
    見出しは取り出すときに作る。``model_mrid`` を省くと、モデルの番号を中身から決める。
    """

    def __init__(self, profile_uri: Union[str, Sequence[str]], model_mrid: Optional[str] = None,
                 info: Optional[ModelInfo] = None) -> None:
        """1 つのファイルを始める。

        Args:
            profile_uri: 見出しに書くプロファイルの URI(例 :data:`PROFILE_EQ`)。2 つ以上にまたがるファイルは並び。
            model_mrid: モデルの番号。省くと中身から決める。
            info: 見出しの欄。省くと profile と modelingAuthoritySet だけを書く。
        """
        self._lines: List[str] = []
        self._profiles = (profile_uri,) if isinstance(profile_uri, str) else tuple(profile_uri)
        self._given_id = model_mrid
        self._computed_id: Optional[str] = None
        self._info = info
        self._depends: List[str] = []
        self._count = 0
        self._body: Optional[bytes] = None

    @property
    def object_count(self) -> int:
        """書いた物の数(見出しは数えない)。"""
        return self._count

    @property
    def model_id(self) -> str:
        """モデルの番号(UUID)。

        中身(物の並び)・プロファイル・作り手・依存先の番号から決める。依存先が変わると番号も変わるので、EQ を
        作り直せば、それに乗る TP・SSH・SV・GL の番号も変わる(R.4.6.5・R.4.6.6)。
        """
        if self._given_id is not None:
            return self._given_id
        if self._computed_id is None:
            authority = self._info.modeling_authority if self._info else MODELING_AUTHORITY
            digest = hashlib.sha256(self._body_bytes()).hexdigest()
            self._computed_id = mrid("model", *self._profiles, authority, *sorted(self._depends), digest)
        return self._computed_id

    def depends_on(self, *model_ids: str) -> "RdfWriter":
        """依存するモデルの番号を見出しに書く(Model.DependentOn)。"""
        self._depends.extend(model_ids)
        self._computed_id = None
        return self

    def header(self) -> "RdfWriter":
        """何もしない。見出しは取り出すときに必ず付く(従来の呼び方のために残す)。"""
        return self

    def obj(
        self,
        cls: str,
        m: str,
        attrs: Optional[Mapping[str, object]] = None,
        refs: Optional[Mapping[str, object]] = None,
        enums: Optional[Mapping[str, Optional[str]]] = None,
        about: bool = False,
    ) -> "RdfWriter":
        """物を 1 つ書く。

        Args:
            cls: クラスの名前(例 ``"Substation"``)。
            m: 物の番号(先頭の下線は付けない)。
            attrs: 値の属性。``None`` は書かない。
            refs: ほかの物への参照(番号、または番号の並び)。``None`` は書かない。
            enums: 列挙の値(例 ``"WindGenUnitKind.onshore"``、``"entsoe:LimitTypeKind.patl"``)。
            about: True なら ``rdf:about``(ほかのプロファイルで定義した物に値を足す)。

        Returns:
            自分自身(続けて呼べる)。
        """
        add = self._lines.append
        tag = _tag(cls)
        add(f'  <{tag} rdf:about="#_{m}">' if about else f'  <{tag} rdf:ID="_{m}">')
        if attrs:
            for k, v in attrs.items():
                if v is not None:
                    t = _tag(k)
                    add(f"    <{t}>{_text(v)}</{t}>")
        if refs:
            for k, target in refs.items():
                if target is None:
                    continue
                t = _tag(k)
                if type(target) is str:
                    add(f'    <{t} rdf:resource="#_{target}"/>')
                else:
                    for one in target:
                        if one is not None:
                            add(f'    <{t} rdf:resource="#_{one}"/>')
        if enums:
            for k, v in enums.items():
                if v is not None:
                    add(f'    <{_tag(k)} rdf:resource="{enum_uri(v)}"/>')
        add(f"  </{tag}>")
        self._count += 1
        self._body = self._computed_id = None
        return self

    # -- 取り出し -----------------------------------------------------------
    def _body_bytes(self) -> bytes:
        if self._body is None:
            self._body = ("\n".join(self._lines) + "\n").encode("utf-8") if self._lines else b""
        return self._body

    def _header_text(self) -> str:
        # 使っている名前空間だけを宣言する(cim・rdf・md は必ず)
        body = self._body_bytes()
        extra = "".join(f' xmlns:{p}="{ns}"' for p, ns in (("entsoe", NS_ENTSOE), ("ajg", NS_AJG))
                        if f"<{p}:".encode() in body)
        out = ['<?xml version="1.0" encoding="UTF-8"?>',
               f'<rdf:RDF xmlns:cim="{NS_CIM}" xmlns:rdf="{NS_RDF}" xmlns:md="{NS_MD}"{extra}>',
               f'  <md:FullModel rdf:about="urn:uuid:{self.model_id}">']
        info = self._info
        if info is not None:
            out += [f"    <md:Model.scenarioTime>{_text(info.scenario_time)}</md:Model.scenarioTime>",
                    f"    <md:Model.created>{_text(info.created)}</md:Model.created>",
                    f"    <md:Model.description>{_text(clip(info.description, MODEL_DESCRIPTION_MAX))}"
                    "</md:Model.description>",
                    f"    <md:Model.version>{int(info.version)}</md:Model.version>"]
        out += [f"    <md:Model.profile>{p}</md:Model.profile>" for p in self._profiles]
        authority = info.modeling_authority if info is not None else MODELING_AUTHORITY
        out.append(f"    <md:Model.modelingAuthoritySet>{_text(authority)}</md:Model.modelingAuthoritySet>")
        out += [f'    <md:Model.DependentOn rdf:resource="urn:uuid:{d}"/>' for d in self._depends]
        out.append("  </md:FullModel>")
        return "\n".join(out) + "\n"

    def to_bytes(self) -> bytes:
        """RDF/XML の全文を UTF-8 のバイト列で返す。"""
        return self._header_text().encode("utf-8") + self._body_bytes() + b"</rdf:RDF>\n"

    def render(self) -> str:
        """RDF/XML の全文を文字列で返す。"""
        return self.to_bytes().decode("utf-8")

    def write(self, path: str) -> None:
        """RDF/XML を ``path`` に書く(UTF-8)。"""
        with open(path, "wb") as fh:
            fh.write(self.to_bytes())


# ---------------------------------------------------------------------------
# zip
# ---------------------------------------------------------------------------
# zip に書ける最も古い日付。書いた日時を残さず、2 回書いて同じバイト列にする
ZIP_DATE = (1980, 1, 1, 0, 0, 0)


def zip_bytes(members: Iterable[Sequence[object]], level: int = 9) -> bytes:
    """``[(名前, 中身のバイト列), …]`` を 1 つの zip にする。

    日付・属性・並びを固定するので、中身が同じなら同じバイト列になる(圧縮は zlib による。zlib の版が違うと、
    中身が同じでも圧縮後のバイト列が変わることがある)。
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=level) as zf:
        for name, data in members:
            info = zipfile.ZipInfo(str(name), date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o644 << 16
            zf.writestr(info, data, compresslevel=level)
    return buf.getvalue()
