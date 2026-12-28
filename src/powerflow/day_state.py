"""日別断面(docs/data/flow_map/days/<日>.json)が、いまの網と、いまの発電の置き方で計算したものかを見分ける。

毎時の処理(scripts/export_day_flows.py)は、入力が前回と同じ時刻を使い回す。作り直しの道具(scripts/regenerate_derived.py)は、
前の網で計算した日を見つけて計算し直す。どちらも、断面に残した次の印を、いまの値と比べる。

- base_sig: 線の並び(線の両端と電圧)。基準(flows_<島>.geojson)の線に結べるかを決める
- model_sig: 線の定数と回線数・変圧器・発電所(src/powerflow/line_keys.model_signature)。線の並びが同じでも、発電所のつなぎ先を
  直せば潮流は変わる。2026-12-26 まではこれを見ていなかったので、発電所を直しても、前の計算の断面が「最新」のまま残った
- 時刻ごとの署名(hour_inputs)の「手法」と「表」: 発電の置き方の版と、公表の発電所の対応表の印

標準ライブラリだけで動く(数値計算のライブラリを入れない CI のジョブでも読む)。
"""
from __future__ import annotations

# 発電の置き方の版(燃料別の実績で置く手法(a))。置き方を変えたら上げる。前の版で計算した時刻は使い回さない。
# a2 = 太陽光の不足分を需要側で引く / a3 = 島外の区域を帳簿から除く / a4 = 島間連系(FC・北本)に OCCTO の潮流を入れる(2026-08-19)
# a5 = ユニット別の実績を、発電所の番号の対応表で結び、号機ごとの燃料で引く。九州の実績と連系線の計画の時刻を 30 分戻す。
#      燃料別の実績が無い区域の残りを、域外へ出す量まで含めて配る。収支合わせで出力を 0 より下げない(2026-12-26)
METHOD = "a5"


def same_net(day_island: dict | None, meta_island: dict | None) -> bool:
    """日別断面の 1 島ぶんが、いまの基準(docs/data/flow_map/meta.json の 1 島ぶん)と同じ網で計算したものか。"""
    return bool(day_island and meta_island) and all(
        day_island.get(a) is not None and day_island.get(a) == meta_island.get(b)
        for a, b in (("base_sig", "sig"), ("model_sig", "model_sig")))


def marks() -> dict:
    """時刻ごとの署名に入る印のうち、網の外で決まるものの、いまの値。"""
    out = {"手法": METHOD}
    try:
        from src.powerflow.unit_actuals import table_tag
        out["表"] = table_tag()
    except ImportError:                 # PyYAML の無い環境では、対応表の印は見ない
        pass
    return out


def is_current(day: dict, meta: dict, islands) -> bool:
    """断面の全部の島が、いまの網で計算してあり、全部の時刻が、いまの発電の置き方で計算してあるか。"""
    if not all(same_net((day.get("islands") or {}).get(i), meta.get(i)) for i in islands):
        return False
    now = marks()
    for sig in (day.get("hour_inputs") or {}).values():         # 例: 組:4ab8|手法:a5|需要:…|燃料:…|収支:実績|機:264|表:1f0c…
        got = dict(x.partition(":")[::2] for x in sig.split("|"))
        if got.get("手法") != now["手法"] or got.get("表", now.get("表")) != now.get("表", got.get("表")):
            return False                # 「表」は、ユニット別の実績のある時刻にだけ付く
    return True
