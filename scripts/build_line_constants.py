#!/usr/bin/env python3
"""送電線の導体数の表と、級ごとの線路定数を、公表の資料から作る(介入#89・#90)。

作るもの:

- ``data/reference/conductor_counts.jsonl``  線名ごとの 1 相の導体数と根拠(1 行 1 線)。``src/powerflow/line_media.py`` が読む
- ``config/line_constants.yaml`` の ``medians`` と ``areas``  抵抗と許容電流の中央値(全国と、会社ごと)。``src/converter/line_constants.py`` が読む

原本は ``data/external/system_disclosure/`` の下(各社の様式5 のインピーダンス、空容量・予想潮流の一覧の設備容量)。各社の
資料は再配布できないので git に入れていない。書き出すのは導体数と、級ごとの中央値・本数だけで、線ごとのインピーダンスや
容量は書かない。原本が無い環境では、公表から出した行はいまの表のものを残し、OSM のタグから出す行だけを作り直す。

導体数の根拠は 3 つあり、強い順に使う:

1. ``impedance``  公表の %X・%B から出した特性インピーダンス √(X/B)。導体を束ねると下がり、線の長さには依らない。
                  架空線に地中の区間がまじると下がるので、地中のある線では 2 導体以上の答えを使わない
2. ``osm``        OSM の wires タグ。同じ線名の区間に付いているもの(延長の長いほう)
3. ``capacity``   公表の設備容量を 1 回線の電流に直した値。上の 2 つと比べて 95 % 以上当たる範囲だけで使う。
                  77 kV には使わない(1 導体と 2 導体の電流が重なる)

抵抗と許容電流は級の代表値で、線ごとの値ではない。許容電流は中央値で、1 回線の線は 2 回線の線より細いので分ける。抵抗は、
110 kV 以上で様式5 の値が 10 本以上ある会社・級ではその中央値、ほかは「損失の合う抵抗」(``loss_ohm``)を使う。太さの中央値から
出した抵抗をそのまま使うと、電流の大きい太い線の損失を大きく見すぎる(北海道の 66 kV で 1.6 倍)。

使い方::

    python scripts/build_line_constants.py            # 測るだけ(公表との比べ・答え合わせを出す)
    python scripts/build_line_constants.py --write    # 2 つのファイルを書く
"""
from __future__ import annotations

import argparse
import collections
import csv
import glob
import io
import json
import math
import os
import re
import statistics as st
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.converter import line_constants as lc  # noqa: E402
from src.powerflow.line_media import _COMPANY, base_name, tagged_wires  # noqa: E402
from src.powerflow.line_names import line_name_list  # noqa: E402
from src.powerflow.snapped_topology import _voltage_class_list  # noqa: E402

RAW = ROOT / "data" / "external" / "system_disclosure"
TABLE = ROOT / "data" / "reference" / "conductor_counts.jsonl"
MARK = "# ── この下は scripts/build_line_constants.py --write"
REGIONS = ("hokkaido", "tohoku", "tokyo", "chubu", "hokuriku", "kansai", "chugoku", "shikoku", "kyushu", "okinawa")
HZ = {r: 50 if r in ("hokkaido", "tohoku", "tokyo") else 60 for r in REGIONS}
POWER_FACTOR = 0.95         # 設備容量(MW)→ 電流。各社の一覧は力率 0.95 前後で書いてある
CLASSES = (500, 275, 220, 187, 154, 132, 110, 77, 66, 33, 22)


def klass(kv: float) -> int:
    return min(CLASSES, key=lambda c: abs(c - kv))


def nfkc(s) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(s or "")))


def num(x):
    m = re.match(r"^-?\d+(\.\d+)?", nfkc(x).replace(",", ""))
    return float(m.group()) if m else None


# ── 原本を読む ───────────────────────────────────────────────────────────────

def impedances() -> list[dict]:
    """様式5: 線ごとの 特性インピーダンス Ω・1 km あたりの R・X・B(長さは X・B から出した電気的な長さ)。沖縄は転載禁止なので使わない。"""
    out = []
    path = RAW / "normalized" / "impedance_lines.csv"
    for r in csv.DictReader(open(path, encoding="utf-8-sig")) if path.exists() else ():
        try:
            kv, base, rp, xp, bp = (float(r[k]) for k in ("voltage_kv", "base_mva", "R_pct", "X_pct", "B_half_pct"))
        except ValueError:
            continue
        if r["utility"] == "okinawa" or xp <= 0 or bp <= 0:
            continue
        zb, hz = kv * kv / base, HZ[r["utility"]]
        x, b = xp / 100 * zb, 2 * bp / 100 / zb
        out.append({"region": r["utility"], "name": base_name(re.sub(r"[（(].*?[)）]", "", r["name"])), "kv": klass(kv),
                    "hz": hz, "zc": math.sqrt(x / b), "r": rp / 100 * zb, "x": x, "b": b,
                    "named": "□" not in r["name"]})
    return out


def _table(path: str) -> list:
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp932"):
        try:
            return list(csv.reader(io.StringIO(raw.decode(enc))))
        except UnicodeDecodeError:
            pass
    return list(csv.reader(io.StringIO(raw.decode("cp932", "ignore"))))


def capacity_rows() -> list[tuple]:
    """空容量・予想潮流の一覧の 1 行(線の 1 区間)ごとの (地域, 線名, 級, 回線数, 1 回線の設備容量 A, 1 回線の予想潮流 A か None)。"""
    out = []

    def add(region, name, kv, circuits, mw, flow=None):
        if name and kv and circuits and mw and mw > 0:
            to_amp = 1000 / circuits / (math.sqrt(3) * kv * POWER_FACTOR)
            out.append((region, base_name(name), klass(kv), int(circuits), mw * to_amp, None if flow is None else flow * to_amp))

    files = sorted({f for p in ("*/capacity*/**/*.csv", "tokyo/yosochoryu_csv/**/*.csv")
                    for f in glob.glob(str(RAW / p), recursive=True)}
                   | set(glob.glob(str(ROOT / "data/external/kansai_td/*.csv"))))
    for f in files:
        rows, head = _table(f), None
        for i, r in enumerate(rows[:12]):
            t = [nfkc(c) for c in r]
            if any("送電線名" in c or c == "線路名" for c in t) and any("設備容量" in c for c in t):
                head = i, t
                break
        if head is None:
            continue
        i, t = head
        col = {k: next((j for j, c in enumerate(t) if any(w in c for w in ws)), None)
               for k, ws in (("name", ("送電線名", "線路名")), ("kv", ("電圧",)), ("n", ("回線数",)), ("mw", ("設備容量",)),
                             ("flow", ("予想",)))}
        if None in (col[k] for k in ("name", "kv", "n", "mw")):
            continue
        region = "kansai" if "kansai" in f else next((r for r in REGIONS if f"/{r}/" in f), None)
        for r in rows[i + 1:]:
            if region and len(r) > max(j for j in col.values() if j is not None):
                flow = num(re.sub(r"^[-−ー▲△+]", "", nfkc(r[col["flow"]]))) if col["flow"] is not None else None
                add(region, nfkc(r[col["name"]]), num(r[col["kv"]]), num(r[col["n"]]), num(r[col["mw"]]), flow)
    pool = RAW / "kyushu" / "keitouzu" / "kuyoryo" / "pool_full.json"
    for r in json.load(open(pool, encoding="utf-8")) if pool.exists() else ():
        if r.get("section") == "line":
            add("kyushu", nfkc(r["line"]), float(r["kv"]), num(r.get("circuits")), num(str(r.get("raw_mid") or "").split(" ")[0]))
    return out


def capacities(rows) -> dict:
    """{(地域, 線名, 級): {1 回線の設備容量 A: 回線数}}。"""
    out = collections.defaultdict(dict)
    for region, name, kv, circuits, amp, _flow in rows:
        out[region, name, kv][amp] = circuits
    return out


# ── 線の地物 ─────────────────────────────────────────────────────────────────

def features() -> tuple[dict, dict]:
    """{(地域, 線名, 級): {導体数: 架空の km}}、{同: {地中か: km}}。"""
    tags, media = collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)
    for region in REGIONS:
        for name in (f"{region}_lines.geojson", f"{region}_lines_supplement.geojson"):
            path = ROOT / "data" / name
            for f in json.load(open(path, encoding="utf-8"))["features"] if path.exists() else ():
                p, g = f["properties"], f["geometry"]
                classes, names = _voltage_class_list(p.get("voltage")), line_name_list(p.get("name"))
                if g["type"] != "LineString" or not classes or not names:
                    continue
                co = g["coordinates"]
                km = sum(math.hypot((b[0] - a[0]) * 111.32 * math.cos(math.radians(a[1])), (b[1] - a[1]) * 110.95)
                         for a, b in zip(co, co[1:]))
                under = p.get("power") == "cable" or p.get("location") in ("underground", "underwater")
                wires = {} if under else tagged_wires(p, classes)
                home = next((r for c, r in _COMPANY.items() if str(p.get("operator") or "").startswith(c)), region)
                for i, c in enumerate(classes):
                    for n in ([names[i]] if len(names) == len(classes) else names):
                        key = home, base_name(n), klass(c)
                        media[key][under] += km
                        if wires.get(c) and (len(names) == 1 or len(names) == len(classes)):
                            tags[key][wires[c]] += km
    return tags, media


# ── 導体数 ───────────────────────────────────────────────────────────────────

#: 公表の 1 回線の電流(A)の範囲 → 導体数。公表のインピーダンスか wires タグで数の分かる線と比べて、95 % 以上当たる範囲だけ
CURRENT_RULE = {500: [(0, 6100, 4)], 275: [(1350, 2900, 2)], 220: [(0, 1300, 1), (2100, 9999, 2)], 187: [(0, 1200, 1)],
                154: [(0, 1300, 1)], 132: [(0, 900, 1)], 110: [(0, 900, 1)], 66: [(0, 900, 1)], 33: [(0, 900, 1)]}


def from_capacity(kv: int, amp: float) -> int | None:
    """公表の 1 回線の電流 → 導体数。"""
    return next((n for lo, hi, n in CURRENT_RULE.get(kv, ()) if lo <= amp < hi), None)


def cable_share(media, key) -> float:
    c = media.get(key)
    return c[True] / max(1e-9, sum(c.values())) if c else 0.0


def by_impedance(imp, media) -> dict:
    surge = collections.defaultdict(list)
    for d in imp:
        if d["named"]:
            surge[d["region"], d["name"], d["kv"]].append(d["zc"])
    out = {}
    for key, z in surge.items():
        n = lc.conductors_from_surge(key[2], st.median(z))
        if n == 1 or (n and cable_share(media, key) <= 0.02):
            out[key] = n
    return out


def by_tag(tags) -> dict:
    return {key: max(c.items(), key=lambda t: (t[1], t[0]))[0] for key, c in tags.items()}


def by_capacity(cap, media) -> dict:
    """地中の区間のある線は除く(許容電流が地中線で決まり、架空の導体数を表さない)。"""
    out = {key: from_capacity(key[2], max(v)) for key, v in cap.items() if cable_share(media, key) <= 0.01}
    return {key: n for key, n in out.items() if n}


def counts(imp, cap, tags, media) -> dict:
    """{(地域, 線名, 級): (導体数, 根拠)}。"""
    out = {}
    for basis, table in (("capacity", by_capacity(cap, media)), ("osm", by_tag(tags)), ("impedance", by_impedance(imp, media))):
        out.update({key: (n, basis) for key, n in table.items() if key in media})
    return out


def check(imp, cap, tags, media) -> None:
    """決め方どうしの当たりを延長で見る。インピーダンスは OSM のタグと、ほかの 2 つは インピーダンス → タグ の順の答えと比べる。"""
    tagged, surge, normal = by_tag(tags), by_impedance(imp, media), lc.load()["overhead"]["default"]
    best = {**tagged, **{k: n for k, n in surge.items() if k in media}}
    print("\n■ 当たり(延長。比べられる線のうち、答えの出た分)")
    for label, table, truth in (("impedance(タグと)", surge, tagged), ("osm のタグ(インピーダンスと)", tagged, surge),
                                ("capacity", by_capacity(cap, media), best), ("級の普通の数", {k: normal[k[2]] for k in best}, best)):
        hit, ans, tot = collections.Counter(), collections.Counter(), collections.Counter()
        for key in truth:
            km = media[key][False] if key in media else 0.0
            tot[key[2]] += km
            if key in table:
                ans[key[2]] += km
                hit[key[2]] += km * (table[key] == truth[key])
        print(f"  {label}: 全体 {100 * sum(hit.values()) / max(1e-9, sum(ans.values())):.1f}%",
              " ".join(f"{k} kV {100 * hit[k] / ans[k]:.0f}%({100 * ans[k] / tot[k]:.0f}% に答え)" for k in CLASSES if ans[k]))
    table, known = counts(imp, cap, tags, media), collections.defaultdict(collections.Counter)
    for key, c in media.items():
        known[key[2]][table.get(key, (0, "なし"))[1]] += c[False]
    print("\n■ 線名のある架空線の延長のうち、導体数の根拠")
    for kv in CLASSES:
        t = sum(known[kv].values())
        if t:
            print(f"  {kv} kV {t:,.0f} km", {k: f"{100 * v / t:.0f}%" for k, v in known[kv].most_common()})


# ── 線路定数 ─────────────────────────────────────────────────────────────────

def published(imp) -> tuple[dict, dict]:
    """様式5 の 1 回線ごとの値: {(地域, 級, 導体数): [R Ω/km]}、{(級, 導体数, Hz): [(Zc, X/km, B/km, X/R)]}。

    線の長さは書かれていないので、X と B の積から出す(積は導体の並びにほとんど依らない)。
    """
    res, comp = collections.defaultdict(list), collections.defaultdict(list)
    for d in imp:
        n = lc.conductors_from_surge(d["kv"], d["zc"])
        if n is None or d["zc"] > 430:
            continue
        ind, c = lc.inductance_capacitance(d["kv"], n or 1)
        km = math.sqrt(d["x"] * d["b"]) / (2 * math.pi * d["hz"]) / math.sqrt(ind * 1e-3 * c * 1e-6)
        if n and d["r"] > 0:
            res[d["region"], d["kv"], n].append(d["r"] / km)
        comp[d["kv"], n, d["hz"]].append((d["zc"], d["x"] / km, d["b"] / km, d["x"] / d["r"] if d["r"] > 0 else math.nan))
    return res, comp


def acsr_ohm(amp: float) -> float:
    """1 本の許容電流(A)→ 抵抗(Ω/km)。JIS C 3110 の ACSR 58〜610 mm² の表(255 A・0.497 〜 1065 A・0.0474)に 2 % 以内で合う式。"""
    return 0.0888 * (730.0 / amp) ** 1.653


def conductor_ohm(kv: float, amp: float) -> float:
    """公表の 1 本あたりの電流(A)→ 抵抗(Ω/km)。様式5 の抵抗と電流の両方が分かる 336 線で確かめた:

    - 350〜950 A は ACSR の表の関係と 1 割以内で合う
    - 1,100 A を超えると表の 2.1 倍になる。耐熱線(TACSR)は同じ太さの ACSR の 1.55 倍の電流を流せる
    - 66 kV 以上で 400 A に満たない線は、抵抗が 0.18〜0.30 Ω/km で 400 A の線と変わらない(電流は太さでなく弛度などで決まる)

    33・22 kV は、いちばん細い ACSR 58 mm²(255 A)を下限にする。
    """
    amp = amp / 1.55 if amp > 1100 else amp
    return acsr_ohm(min(max(amp, 400.0 if kv >= 66 else 255.0), 1065.0))


def loss_ohm(rows, table, media) -> dict:
    """損失の合う抵抗: {(地域, 級, 導体数): (Ω/km, 区間の数)}。地域 None は全国。

    線ごとの抵抗(設備容量から読んだ太さ)を、公表の予想潮流の 2 乗 × 長さ × 回線数 で重み付けした平均。級の全部の線にこの値を
    使うと、線ごとの抵抗で計算した送電損失と同じになる。地中の区間のある線は除く。
    """
    normal, parts = lc.load()["overhead"]["default"], collections.Counter(r[:3] for r in rows)
    top, low, seen = collections.Counter(), collections.Counter(), collections.Counter()
    for region, name, kv, circuits, amp, flow in rows:
        key = region, name, kv
        if not flow or key not in media or cable_share(media, key) > 0.001:
            continue
        n = table.get(key, (0, ""))[0] or normal[kv]
        w = flow ** 2 * circuits * media[key][False] / parts[key]
        for k in ((region, kv, n), (None, kv, n)):
            top[k] += w * conductor_ohm(kv, amp / n) / n
            low[k] += w
            seen[k] += 1
    return {k: (top[k] / low[k], seen[k]) for k in seen if low[k]}


MIN_LINES = 10      # 代表値を書く線の数の下限。これより少ない中央値は、線ごとの公表値をほとんどそのまま写すことになるので書かない


def ampacities(cap, table, media) -> dict:
    """{(地域, 級, 導体数か "cable"): [(1 回線の電流 A, 回線数)]}。

    級の普通の数の行には、数の分からない線も入れる(計算ではその行を使うため)。設備容量から導体数を決めた線は、普通の数の
    ほかの行には入れない(電流で選んだものの電流を測ることになる)。架空と地中がまじる線は入れない。
    """
    normal, out = lc.load()["overhead"]["default"], collections.defaultdict(list)
    for key, v in cap.items():
        if key not in media:
            continue
        share, (region, _name, kv) = cable_share(media, key), key
        n, basis = table.get(key, (0, ""))
        if share >= 0.9:
            out[region, kv, "cable"].append(max(v.items()))
        elif share <= 0.001 and (n in (0, normal[kv]) or basis != "capacity"):
            out[region, kv, n or normal[kv]].append(max(v.items()))
    return out


def limits(rows) -> dict:
    """[(電流 A, 回線数)] → {max_i_ka, one_circuit_ka}。1 回線の線と 2 回線以上の線がどちらも 10 線以上あれば分ける。"""
    one, more = [a for a, n in rows if n == 1], [a for a, n in rows if n > 1]
    split = min(len(one), len(more)) >= MIN_LINES
    out = {"max_i_ka": round(st.median(more if split else one + more) / 1000, 3)}
    return {**out, "one_circuit_ka": round(st.median(one) / 1000, 3)} if split else out


def medians(imp, amps, loss) -> tuple[dict, dict]:
    """(全国: 級 → 導体数か "cable" → {max_i_ka, one_circuit_ka, i_n, r_ohm_per_km, r_n}、会社ごと: 地域 → 級 → 同じ〔本数なし〕)。

    全国の抵抗は、110 kV 以上は様式5 の中央値、77 kV 以下は損失の合う抵抗(様式5 に載る 66 kV は太い線に偏る)。会社ごとの
    抵抗は、110 kV 以上で様式5 の値が 10 本以上あればその中央値、無ければ損失の合う抵抗(10 区間以上)。10 本に満たない行は、
    いちばん近い数の行から比例(抵抗は反比例)で出す(読む側の line_constants.overhead も同じ。地中線は表の cable の値)。
    """
    own, nation, area = published(imp)[0], {}, {}
    amp, res = collections.defaultdict(list), collections.defaultdict(list)
    for (_region, kv, n), v in amps.items():
        amp[kv, n] += v
    for (_region, kv, n), v in own.items():
        res[kv, n] += v
    ohm = {k: (st.median(v), len(v)) for k, v in res.items() if k[0] > 77 and len(v) >= MIN_LINES}
    ohm.update({(kv, n): v for (region, kv, n), v in loss.items() if region is None and v[1] >= MIN_LINES and (kv, n) not in ohm})
    known = {k for k, v in amp.items() if len(v) >= MIN_LINES}
    for kv in sorted({k for k, _n in known}, reverse=True):
        wires = sorted({n for k, n in (*known, *ohm) if k == kv and n != "cable"})
        near = lambda n, table: min((m for k, m in table if k == kv and m != "cable"), key=lambda m: (abs(m - n), m))      # noqa: E731
        row = {}
        for n in wires:
            m, k = near(n, known), near(n, ohm)
            row[n] = {name: round(v * n / m, 3) for name, v in limits(amp[kv, m]).items()}
            row[n].update(i_n=len(amp[kv, n]) if m == n else 0, r_ohm_per_km=round(ohm[kv, k][0] * k / n, 4), r_n=ohm[kv, n][1] if k == n else 0)
        if (kv, "cable") in known:
            row["cable"] = {**limits([(a, 1) for a, _n in amp[kv, "cable"]]), "i_n": len(amp[kv, "cable"])}
        nation[kv] = row
    for region, kv, n in sorted({*amps, *own, *(k for k in loss if k[0])}, key=lambda k: (REGIONS.index(k[0]), -k[1], str(k[2]))):
        if n not in nation.get(kv, ()):
            continue
        row, r5 = {}, own.get((region, kv, n), ())
        if len(amps.get((region, kv, n), ())) >= MIN_LINES:
            row = limits([(a, 1) for a, _n in amps[region, kv, n]] if n == "cable" else amps[region, kv, n])
        if kv > 77 and len(r5) >= MIN_LINES:
            row["r_ohm_per_km"] = round(st.median(r5), 4)
        elif loss.get((region, kv, n), (0, 0))[1] >= MIN_LINES:
            row["r_ohm_per_km"] = round(loss[region, kv, n][0], 4)
        if row:
            area.setdefault(region, {}).setdefault(kv, {})[n] = row
    return nation, area


def show(imp, nation, area) -> None:
    print("\n■ 公表の中央値 / 式の値(級 導体数 Hz: 回線 | Zc Ω | X Ω/km | B µS/km)")
    comp = published(imp)[1]
    for kv, n, hz in sorted(comp, reverse=True):
        v = comp[kv, n, hz]
        mid = [st.median(x[i] for x in v) for i in range(3)]
        if n == 0:
            q = lc.cable(kv, hz)
            zc = math.sqrt(q["x_ohm_per_km"] / (2 * math.pi * hz * q["c_nf_per_km"] * 1e-9))
            print(f"  {kv} 地中 {hz}: {len(v)} | {mid[0]:.0f} / {zc:.0f} | X/R {st.median(x[3] for x in v if x[3] == x[3]):.1f}"
                  f" / {q['x_ohm_per_km'] / q['r_ohm_per_km']:.1f}")
            continue
        ind, c = lc.inductance_capacitance(kv, n)
        w = 2 * math.pi * hz
        print(f"  {kv} {n} 導体 {hz}: {len(v)} | {mid[0]:.0f} / {lc.surge_impedance(kv, n):.0f} | {mid[1]:.3f} / {w * ind * 1e-3:.3f}"
              f" | {mid[2] * 1e6:.2f} / {w * c:.2f}")
    print("\n■ 全国と会社ごとの代表値(許容電流 A: 2 回線以上 / 1 回線、抵抗 Ω/km。括弧は本数、0 = 近い行から)")
    cell = lambda q: "/".join(f"{1000 * q[k]:.0f}" for k in ("max_i_ka", "one_circuit_ka") if k in q) + (f" A R{q['r_ohm_per_km']:.4f}" if "r_ohm_per_km" in q else " A")  # noqa: E731
    for kv, row in nation.items():
        for n, q in row.items():
            print(f"  {kv} {n}: {cell(q)} (I {q['i_n']} 線・R {q.get('r_n', '-')})", {r: cell(t[kv][n]) for r, t in area.items() if n in t.get(kv, ())})


# ── 書き出し ─────────────────────────────────────────────────────────────────

def table_text(table, media) -> str:
    rows = sorted(((k, v) for k, v in table.items() if k in media), key=lambda t: (REGIONS.index(t[0][0]), -t[0][2], t[0][1]))
    return "".join(json.dumps({"region": r, "line": n, "kv": kv, "wires": w, "basis": b}, ensure_ascii=False, separators=(",", ":")) + "\n"
                   for (r, n, kv), (w, b) in rows)


def without_originals(tags, media) -> dict:
    """原本の無い環境: 公表から出した行はいまの表のものを残し、OSM のタグから出す行だけを作り直す。"""
    now = {(r["region"], r["line"], r["kv"]): (r["wires"], r["basis"]) for r in map(json.loads, open(TABLE, encoding="utf-8"))}
    out = {k: v for k, v in now.items() if v[1] == "capacity"}
    out.update({k: (n, "osm") for k, n in by_tag(tags).items()})
    out.update({k: v for k, v in now.items() if v[1] == "impedance"})
    return out


def yaml_text(nation, area) -> str:
    text = open(lc.CONFIG, encoding="utf-8").read()
    flow = lambda q: "{" + ", ".join(f"{k}: {v}" for k, v in q.items()) + "}"      # noqa: E731
    lines = ["medians:"]
    for kv, row in nation.items():
        lines += [f"  {kv}:"] + [f"    {n}: {flow(q)}" for n, q in row.items()]
    lines.append("areas:")
    for region, rows in area.items():
        lines.append(f"  {region}:")
        for kv, row in rows.items():
            lines += [f"    {kv}:"] + [f"      {n}: {flow(q)}" for n, q in row.items()]
    start = text.index("\n", text.index(MARK)) + 1
    return text[:start] + "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true", help="表と設定を書く")
    args = ap.parse_args(argv)
    imp, rows = impedances(), capacity_rows()
    cap = capacities(rows)
    tags, media = features()
    if imp and cap:
        print(f"様式5 {len(imp)} 回線 / 設備容量のある線名 {len(cap)} / wires タグのある線名 {len(tags)} / 地物の線名 {len(media)}")
        table = counts(imp, cap, tags, media)
        nation, area = medians(imp, ampacities(cap, table, media), loss_ohm(rows, table, media))
        check(imp, cap, tags, media)
        show(imp, nation, area)
        if args.write:
            lc.CONFIG.write_text(yaml_text(nation, area), encoding="utf-8")
    else:
        print("公表の原本(data/external/system_disclosure)が無いので、公表から出した行と線路定数はいまのものを残します。")
        table = without_originals(tags, media)
    if args.write:
        TABLE.write_text(table_text(table, media), encoding="utf-8")
        print(f"\n{TABLE.relative_to(ROOT)}", collections.Counter(b for k, (_n, b) in table.items() if k in media))
    return 0


if __name__ == "__main__":
    os.chdir(ROOT)
    raise SystemExit(main())
