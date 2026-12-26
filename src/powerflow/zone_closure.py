"""区域の収支を、公表されている連系線の潮流に合わせる(介入 #62・日別断面で既定 ON・2026-11-14).

日別断面(scripts/export_day_flows.py)は、区域ごとに需要を実績に合わせ、発電を燃料別の実績で
置き換える。ところが次の場合に、区域の(発電 − 需要)が実際の受け渡しからずれ、ずれた分を
基準の母線(スラック)1 点が肩代わりしていた(2026-11-08 の 12 時で 東 3.7 GW・西 2.0 GW・北海道 0.6 GW):

  - 燃料別の実績が無い区域・時刻(東北は約 2 か月遅れ)。容量比例の配分は区域の中で需要と釣り合わせる
    ので、域外への送電(東北 → 東京で約 5 GW)が入らない
  - 実績の出力がモデルの容量を超えて載らない分(帳簿の clipped)
  - 主系統につながらない孤立片の需要(孤立片ごとのスラックが賄う)

区域の境を流れる電力は OCCTO が公表している(連系線の潮流、5 分値)。区域の中の発電機の出力を、
「発電 − 需要 = 域外へ出す量」になるように出力比で配り直す。線路の潮流には合わせない(合わせるのは
区域の境の公表値だけ)ので、線路の潮流実績との一致は、この直しとは独立な確かめになる。

層の扱い: 連系線の潮流は公表値(observed)、配り直した発電機の出力は計算値(derived)。
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import subprocess
from pathlib import Path

# 日別断面(scripts/export_day_flows.py)の既定。2026-11-09・11-13 の 2 日で、OCCTO の地内基幹 317 線路との同時刻の
# 誤差が下がることを確かめて既定 ON にした(docs/reports/sync_scoreboard_2026-11-10.md §12)。
# 無効化: --no-zone-closure / 環境変数 AJG_ZONE_CLOSURE=0
ZONE_CLOSURE_DEFAULT = os.environ.get("AJG_ZONE_CLOSURE", "1") != "0"

# 連系線の名前(OCCTO の表記)→ 鍵。順方向(正)の向きは OCCTO の定義:
#   北本 = 北海道→東北 / 相馬双葉 = 東北→東京 / FC = 東京→中部 / 関西中国 = 関西→中国 /
#   阿南紀北 = 関西→四国 / 本四 = 中国→四国 / 関門 = 中国→九州
# フェンスは 3 つで中部・北陸・関西の輪を表す(2026-11-09〜10 の 92 コマで 中部 − 北陸 − 関西 の中央値 6 MW):
#   中部フェンス = 中部から出る向きが正 / 北陸フェンス = 北陸へ入る向きが正 / 関西フェンス = 関西へ入る向きが正
TIE_KEYS = {
    "北海道・本州間電力連系設備": "hokuhon",
    "相馬双葉幹線": "soma",
    "周波数変換設備": "fc",
    "西播東岡山線・山崎智頭線": "kansai_chugoku",
    # 公表 04(計画潮流)は 2 行に分けて出すが、どちらも連系線の全体の値(2026-12-01〜24 の 552 時刻で、実績に対する比は
    # 東 1.04・西 0.90)。2026-12-26 まで 2 行を足していて、計画に落ちた日の関西と中国の目標が約 3 GW ずつずれていた
    "関西-中国（東）": "kansai_chugoku",
    "阿南紀北直流幹線": "anan_kihoku",
    "本四連系線": "honshi",
    "関門連系線": "kanmon",
    "中部フェンス": "fence_chubu",
    "北陸フェンス": "fence_hokuriku",
    "関西フェンス": "fence_kansai",
}
REQUIRED = ("hokuhon", "soma", "fc", "kansai_chugoku", "anan_kihoku", "honshi", "kanmon",
            "fence_chubu", "fence_hokuriku", "fence_kansai")
# 天気で決まる電源は配り直しに使わない(夜の太陽光に出力を載せない)
WEATHER_TYPES = ("solar", "wind")


def zone_net_export(ic: dict) -> dict | None:
    """連系線の潮流(順方向が正、MW)から、区域ごとの「域外へ出す量」(MW、出す向きが正)を出す。

    ic は TIE_KEYS の鍵 → MW。足りない鍵があれば None(一部だけで収支を閉じない)。
    各社のエリア需給実績の連系線の欄(別の公表)と 2026-11-09 の 24 時刻で比べて、平均の差は
    16〜89 MW だった(docs/reports/sync_scoreboard_2026-11-10.md)。
    """
    v = dict(ic)
    if any(v.get(k) is None for k in REQUIRED):
        return None
    hk, sf, fc = v["hokuhon"], v["soma"], v["fc"]
    kc, ks, cs, ck = v["kansai_chugoku"], v["anan_kihoku"], v["honshi"], v["kanmon"]
    return {
        "hokkaido": hk,
        "tohoku": sf - hk,
        "tokyo": -sf + fc,
        "chubu": -fc + v["fence_chubu"],
        "hokuriku": -v["fence_hokuriku"],
        "kansai": kc + ks - v["fence_kansai"],
        "chugoku": -kc + cs + ck,
        "shikoku": -ks - cs,
        "kyushu": -ck,
    }


def hourly_instant(stamps: dict, day: dt.date) -> list:
    """時刻の印が瞬時値のとき(OCCTO の潮流実績)の 1 時間の平均: 台形 (v(h:00) + 2 v(h:30) + v(h+1:00)) / 4。"""
    out = []
    for h in range(24):
        t0 = dt.datetime.combine(day, dt.time(h, 0))
        a, b, c = (stamps.get(t0 + dt.timedelta(minutes=m)) for m in (0, 30, 60))
        if None in (a, b):
            out.append(None)
        elif c is None:
            out.append((a + b) / 2.0)       # 最新のコマまでしか無い時刻は 2 点の平均
        else:
            out.append((a + 2.0 * b + c) / 4.0)
    return out


def _hourly_slot_end(stamps: dict, day: dt.date) -> list:
    """時刻の印がコマの終わりのとき(公表 04 の 30 分値、「00:30」が最初)の 1 時間の平均。"""
    out = []
    for h in range(24):
        t0 = dt.datetime.combine(day, dt.time(h, 0))
        a, b = (stamps.get(t0 + dt.timedelta(minutes=m)) for m in (30, 60))
        out.append(None if None in (a, b) else (a + b) / 2.0)
    return out


def load_ic_from_occto_today(path: Path, day: dt.date) -> dict | None:
    """毎時の処理が書く当日分(docs/data/flow_map/occto_today.json)から、連系線の実績の 1 時間値を読む。

    返り値 {"kind": "実績", "source": ..., "hourly": {鍵: [24 個]}}。その日が入っていなければ None。
    """
    return _ic_from_occto(json.loads(path.read_text(encoding="utf-8")), day) if path.exists() else None


def _ic_from_occto(d: dict, day: dt.date) -> dict | None:
    """occto_today.json の中身から、その日の連系線の実績の 1 時間値を取り出す。"""
    if day.isoformat() not in (d.get("days") or []):
        return None
    times = [dt.datetime.strptime(t, "%Y-%m-%d %H:%M") for t in d["times"]]
    hourly = {}
    for name, vals in (d.get("ic") or {}).items():
        key = TIE_KEYS.get(name)
        if not key:
            continue
        stamps = {t: float(v[0]) for t, v in zip(times, vals) if v and v[0] is not None}
        hourly[key] = hourly_instant(stamps, day)
    return {"kind": "実績", "source": "OCCTO 系統情報サービス 連系線潮流実績(5 分値 → 30 分ごとの値)", "hourly": hourly}


def load_ic_from_history(root: Path, day: dt.date, rel: str = "docs/data/flow_map/occto_today.json") -> dict | None:
    """過ぎた日の連系線の実績を、git の履歴に残る版から読む(いまの occto_today.json には当日と前日しか無い)。

    毎時の処理がコミットした版のうち、その日が入っているものを新しい順に見て、収支を閉じられる時刻がいちばん多い版を使う
    (翌日の版なら 24 時までそろう)。その日の欄はあるのに連系線が 1 本も無い版がある(2026-12-17 の最後の版)。
    24 時刻そろわないときは、その日が入っている版を 8 つまで見る。git が無い・浅い clone で履歴が無いときは None。
    """
    git = ["git", "-C", str(root), "-c", "core.fsmonitor=false"]
    until = day + dt.timedelta(days=4)
    try:
        hashes = subprocess.run([*git, "log", "--format=%H", f"--since={day}T00:00:00+09:00",
                                 f"--until={until}T00:00:00+09:00", "--", rel],
                                capture_output=True, text=True, check=True).stdout.split()
        best, n_best, seen = None, 0, 0
        for h in hashes:                                                     # 新しい順
            blob = subprocess.run([*git, "show", f"{h}:{rel}"], capture_output=True, check=True).stdout
            got = _ic_from_occto(json.loads(blob), day)
            if not got:
                continue
            seen, n = seen + 1, _closable_hours(got["hourly"])
            if n > n_best:
                best, n_best = got, n
            if n_best == 24 or seen == 8:
                break
        return best
    except (OSError, subprocess.CalledProcessError, ValueError):
        return None


def load_ic_from_kohyo04(path: Path, day: dt.date) -> dict | None:
    """公表 04(連系線の運用容量・計画潮流、30 分値)の月ごとの CSV から、計画潮流の 1 時間値を読む。"""
    if not path.exists():
        return None
    tgt = day.strftime("%Y/%m/%d")
    nxt = (day + dt.timedelta(days=1)).strftime("%Y/%m/%d")
    stamps: dict[str, dict] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.reader(f):
            if len(r) < 9 or r[0] not in (tgt, nxt):
                continue
            key = TIE_KEYS.get(r[2])
            if not key:
                continue
            try:
                hh, mm = (int(x) for x in r[1].split(":")[:2])
                v = float(r[7])          # 順方向計画潮流(MW)
            except ValueError:
                continue
            base = dt.datetime.strptime(r[0], "%Y/%m/%d")
            stamps.setdefault(key, {})[base + dt.timedelta(hours=hh, minutes=mm)] = v
    if not stamps:
        return None
    return {"kind": "計画", "source": "OCCTO 広域予備率Web公表システム 04(順方向計画潮流、30 分値)",
            "hourly": {k: _hourly_slot_end(s, day) for k, s in stamps.items()}}


def occto_dir(root: Path) -> Path:
    """公表 04 の CSV の置き場。環境変数 AJG_OCCTO_DIR があればそこ(毎時の処理は本体のチェックアウトの置き場を渡す)。"""
    return Path(os.environ.get("AJG_OCCTO_DIR") or (root / "data" / "external" / "occto"))


def load_ic(root: Path, day: dt.date, history: bool = False) -> dict | None:
    """その日の連系線の潮流を読む。実績(当日・前日)があればそれ、無ければ計画潮流(公表 04)。

    history=True なら、計画に落ちる前に git の履歴に残る実績を探す(過ぎた日を計算し直すとき)。
    """
    readers = [lambda: load_ic_from_occto_today(root / "docs/data/flow_map/occto_today.json", day)]
    if history:
        readers.append(lambda: load_ic_from_history(root, day))
    readers.append(lambda: load_ic_from_kohyo04(occto_dir(root) / f"kohyo_04_{day:%Y%m}.csv", day))
    for read in readers:
        got = read()
        if got and _complete(got["hourly"]):
            return got
    return None


def _closable_hours(hourly: dict) -> int:
    """収支を閉じるのに要る連系線の値がそろっている時刻の数。"""
    return sum(targets_at({"hourly": hourly}, h) is not None for h in range(24))


def _complete(hourly: dict) -> bool:
    """収支を閉じるのに要る連系線がそろっていて、値のある時刻が 1 つはあるか。"""
    return _closable_hours(hourly) > 0


def targets_at(ic: dict | None, h: int) -> dict | None:
    """h 時の区域ごとの「域外へ出す量」。値が欠ける時刻は None。"""
    if not ic:
        return None
    return zone_net_export({k: (v[h] if h < len(v) else None) for k, v in ic["hourly"].items()})


def boundary_series(ic: dict | None, island: str) -> dict:
    """島の境(FC・北本)の注入の 24 時刻。scripts/export_day_flows.day_boundary_series と同じ形・同じ符号。

    収支を合わせる連系線と同じ出どころの値を使う(出どころが違うと、その差が基準の母線に残る)。
    """
    if not ic:
        return {}
    out = {}
    fc, hb = ic["hourly"].get("fc"), ic["hourly"].get("hokuhon")
    sign = {"west": 1.0, "east": -1.0}.get(island)
    if fc and sign:
        out[("chubu", "tokyo")] = [None if v is None else sign * v for v in fc]
    sign = {"east": 1.0, "hokkaido": -1.0}.get(island)
    if hb and sign:
        out[("hokkaido", "tohoku")] = [None if v is None else sign * v for v in hb]
    return out


def _spread(p, cap, amount: float):
    """amount を出力 p の比で配る。増やすときは容量 cap まで(超える分は残りに回す)、減らすときは 0 まで。

    返り値 (増分, 容量を超えた分)。0 より下げると、発電所が電力を吸い込む向きの潮流になる(2026-12-26 まで、下げる量が
    動かせる発電機の計を超えると、そうなっていた)。下げきれない分は配らず、呼び出し側が帳簿に残す。
    """
    import numpy as np
    add = np.zeros(len(p))
    if amount <= 0:
        tot = float(p.sum())
        return (p * max(amount / tot, -1.0) if tot > 0 else add), 0.0
    rest = float(amount)
    for _ in range(50):
        room = np.maximum(cap - (p + add), 0.0)
        live = (p > 0) & (room > 1e-9)
        w = float(p[live].sum())
        if rest <= 1e-6 or w <= 0:
            break
        step = np.where(live, p / w * rest, 0.0)
        step = np.minimum(step, room)
        add += step
        rest -= float(step.sum())
    over = 0.0
    if rest > 1e-6:                     # 動いている発電機の容量を使い切った分は、容量を超えて載せる(帳簿に残す)
        w = float(p.sum())
        if w > 0:
            add += p / w * rest
            over = rest
    return add, over


def close_zone_balance(net, targets: dict, island: str | None = None, tol_mw: float = 1.0,
                       exclude: set | None = None) -> dict:
    """主系統の中で、区域ごとの(発電 − 需要)を targets(域外へ出す量、MW)に合わせる。net.gen.p_mw を書き換える。

    - 配り先は、その区域の動いている発電機(出力 > 0)。出力の比で配る(分散スラックと同じ形)。止まっている
      発電機は動かさない。太陽光・風力は、ほかに動いている発電機があれば使わない
    - 増やす分は容量まで。動いている発電機の容量を使い切ったら、超えた分も出力比で載せ、帳簿の over_capacity_mw に書く
    - 減らす分は、出力が 0 になるまで。下げきれない分は帳簿の left_mw に書く(島の基準の側が受け持つ)
    - 区域の本籍の島だけで当てる(境の点が別の島の網に入っていても、そこでは当てない)
    - exclude(発電機の番号): 出力が観測で決まっている発電機(介入 #63 の案)。ほかに動いている発電機があれば使わない
    返り値 {区域: {before_mw, target_mw, moved_mw, over_capacity_mw, left_mw, n_units}}。
    """
    import numpy as np

    from src.powerflow.full_from_built import ISLAND_OF, bus_component_index

    comp = bus_component_index(net)
    g = net.gen[net.gen.in_service]
    gz = g["bus"].map(net.bus["zone"])
    if "zone_src" in g.columns:
        src = g["zone_src"]
        gz = gz.where(~(src.notna() & (src != "")), src)
    g_main = g["bus"].map(lambda b: comp.get(int(b), -1) == 0)
    ld = net.load[net.load.in_service]
    lz = ld["bus"].map(net.bus["zone"])
    l_main = ld["bus"].map(lambda b: comp.get(int(b), -1) == 0)
    ledger = {}
    for z, tgt in sorted(targets.items()):
        if island is not None and ISLAND_OF.get(z, (None,))[0] != island:
            continue
        gm = g_main & (gz == z)
        if not gm.any():
            continue
        cur = float(g.loc[gm, "p_mw"].astype(float).sum()) - float(ld.loc[l_main & (lz == z), "p_mw"].astype(float).sum())
        move = float(tgt) - cur
        rec = {"before_mw": round(cur, 1), "target_mw": round(float(tgt), 1), "moved_mw": 0.0,
               "over_capacity_mw": 0.0, "left_mw": 0.0, "n_units": 0}
        if abs(move) > tol_mw:
            p_all = g.loc[gm, "p_mw"].astype(float)
            pick = (p_all > 0) & ~g.loc[gm, "type"].isin(WEATHER_TYPES)
            if exclude:
                free = pick & ~p_all.index.isin(list(exclude))
                if free.any():
                    pick = free
            if not pick.any():
                pick = p_all > 0
            if pick.any():
                idx = p_all.index[pick.to_numpy()]
                p = net.gen.loc[idx, "p_mw"].astype(float).to_numpy()
                cap = net.gen.loc[idx, "max_p_mw"].astype(float).fillna(0.0).clip(lower=0.0).to_numpy()
                add, over = _spread(p, np.maximum(cap, p), move)
                net.gen.loc[idx, "p_mw"] = p + add
                rec.update(moved_mw=round(float(add.sum()), 1), over_capacity_mw=round(over, 1), n_units=int(len(idx)))
            rec["left_mw"] = round(move - rec["moved_mw"], 1) if abs(move - rec["moved_mw"]) > tol_mw else 0.0
        ledger[z] = rec
    return ledger


def summarize(hourly: dict) -> dict:
    """時刻ごとの帳簿 {h: {区域: rec}} を、区域ごとの要約にする(出力の JSON に入れる)。"""
    out: dict = {}
    for h, zs in sorted(hourly.items()):
        for z, r in zs.items():
            s = out.setdefault(z, {"hours": 0, "moved_abs_mwh": 0.0, "moved_max_mw": 0.0, "over_capacity_mwh": 0.0,
                                   "left_abs_mwh": 0.0})
            s["hours"] += 1
            s["moved_abs_mwh"] += abs(r["moved_mw"])
            s["moved_max_mw"] = max(s["moved_max_mw"], abs(r["moved_mw"]))
            s["over_capacity_mwh"] += r["over_capacity_mw"]
            s["left_abs_mwh"] += abs(r.get("left_mw", 0.0))
    return {z: {k: (round(v, 1) if isinstance(v, float) else v) for k, v in s.items()} for z, s in out.items()}
