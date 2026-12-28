"""計算ネットワークの線に、作り直しても変わりにくい鍵を付ける。

潮流マップ(docs/flow_map.html)の線は、これまで「書き出したときの並び順」でしか値と
対応づけられなかった。線名は一意でない(leadin など)ので、モデルを作り直すと並びがずれ、
日別断面(export_day_flows.py)は「線順不一致」で島ごと出力されなくなっていた
(2026-08-27〜10-03、北海道・東・西が欠落)。

鍵 = 両端バスの座標(小数 5 桁)・電圧・向き(from→to)・同じ両端の平行線の通し番号。
潮流の符号は from→to なので、向きは鍵に含める(向きが入れ替わった線は別の線として扱う)。
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter

import pandas as pd


def _coord(geo) -> tuple[float, float] | None:
    try:
        lon, lat = json.loads(geo)["coordinates"][:2]
        return round(float(lat), 5), round(float(lon), 5)
    except Exception:  # noqa: BLE001  座標の無いバス(合成バス等)
        return None


def line_keys(net) -> pd.Series:
    """net.line の各行(index 順)に鍵を返す。座標の無い線は空文字。"""
    geo = {b: _coord(g) for b, g in net.bus["geo"].items()} if "geo" in net.bus else {}
    vn = net.bus["vn_kv"].to_dict()
    seen: Counter = Counter()
    out = {}
    for li, fb, tb in zip(net.line.index, net.line.from_bus, net.line.to_bus):
        a, b = geo.get(int(fb)), geo.get(int(tb))
        if a is None or b is None:
            out[li] = ""
            continue
        base = f"{a[0]:.5f},{a[1]:.5f}|{b[0]:.5f},{b[1]:.5f}|{float(vn.get(int(fb), 0)):g}"
        seen[base] += 1
        out[li] = hashlib.sha1(f"{base}#{seen[base]}".encode()).hexdigest()[:10]
    return pd.Series(out, dtype=object)


def keys_signature(keys) -> str:
    """鍵の並び全体の署名。基準データと日別断面が同じ線構成かを照合する。"""
    return hashlib.sha1("\n".join(keys).encode()).hexdigest()[:12]


def _rows(table, places: dict, numbers: tuple, words: tuple = ()) -> list[str]:
    """表の行を、母線の場所・数(有効 4 桁)・文字の並びにする。無い列は飛ばす。"""
    cols = [[places.get(int(b), "") for b in table[c]] for c in ("from_bus", "to_bus", "hv_bus", "lv_bus", "bus") if c in table]
    cols += [[f"{float(v):.4g}" if v is not None else "" for v in table[c]] for c in numbers if c in table]
    cols += [[str(v) for v in table[c]] for c in words if c in table]
    return ["|".join(r) for r in zip(*cols)]


def model_signature(net) -> str:
    """網の中身の署名。線の定数と回線数・変圧器・発電機(発電所の番号・母線・容量・種別・区域)が同じなら、同じ値になる。

    線の鍵(keys_signature)は両端と電圧だけを見るので、発電所のつなぎ先や線の定数を直しても変わらない。潮流は変わるので、
    日別断面が今の網で計算したものかを、これで見分ける。発電機をつないだ直後、需要を配る前に取る。需要は、公表が変わるたびに
    毎時の処理が表を作り直すので、入れない。数は有効 4 桁に丸めるので、計算機や版の違いの端数では変わらない。
    """
    vn = net.bus["vn_kv"].to_dict()
    place = {int(b): f"{_coord(g)}/{float(vn[b]):g}" for b, g in net.bus["geo"].items()} if "geo" in net.bus else {}
    rows = _rows(net.line, place, ("length_km", "r_ohm_per_km", "x_ohm_per_km", "c_nf_per_km", "max_i_ka", "parallel"), ("in_service",))
    rows += _rows(net.trafo, place, ("sn_mva", "vk_percent", "vkr_percent", "parallel"), ("in_service",))
    rows += _rows(net.gen, place, ("max_p_mw",), ("plant_id", "type", "zone_src", "in_service"))
    return hashlib.sha1("\n".join(sorted(rows)).encode()).hexdigest()[:12]
