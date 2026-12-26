#!/usr/bin/env python3
"""本系統につながっていない塊(断片)の 1 つずつに、つながない理由を付ける。

断片には「まだ直していない穴」と「つながないのが正しいもの」(離島の系統、鉄道や工場の受電設備など)がある。
混ざったまま数だけを見ても、網がどこまでできたかは分からない。そこで正典の断片を全部拾い、次の順で理由を付ける。

  1. 台帳 data/reference/fragment_reasons.jsonl(地図・航空写真・公表の表で 1 件ずつ確かめたもの)
  2. 規則(離島の範囲、鉄道会社の設備、発電所の構内・工場の受電設備・配電の小さな設備〔OSM の種類の印〕、33 kV 以下の設備、
     級の違う線に触れる「級の分からない線」、電圧も線名も分からない線)
  3. 候補の表 data/reference/connection_candidates.jsonl(受ける線の推測はあるが、確かめられないので網に入れていない変電所)
  4. どれにも当たらなければ「未確認」。網を作り直して新しい断片ができたときは、ここに出る

結果は docs/data/fragments/reasons.json(--write)。未確認が無いことは tests/test_fragment_reasons.py が見る。

使い方:
    PYTHONPATH=. python scripts/explain_fragments.py                 # 数だけ見る
    PYTHONPATH=. python scripts/explain_fragments.py --show 未確認    # その理由の断片を並べる
    PYTHONPATH=. python scripts/explain_fragments.py --write
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.powerflow.connectivity import compute_connectivity  # noqa: E402

BUILT = ROOT / "docs" / "data" / "built" / "all.json"
LEDGER = ROOT / "data" / "reference" / "fragment_reasons.jsonl"
CANDIDATES = ROOT / "data" / "reference" / "connection_candidates.jsonl"
OUT = ROOT / "docs" / "data" / "fragments" / "reasons.json"

#: 理由の区分。値は、ページと報告に出す説明
REASONS = {
    "island": "離島の系統(本土の網と送電線でつながっていない)",
    "railway": "鉄道の設備(受ける線が公表にも地図にも無い)",
    "customer": "工場・公共施設などの受変電設備(受ける線が公表にも地図にも無い)",
    "private": "会社の自営の網(自家発と工場を結ぶ線)",
    "plant": "発電所の設備・構内の線(電力会社の網への線が地図に無い)",
    "low_voltage": "33 kV 以下の設備(上の級の変電所への線が地図に無い)",
    "class_conflict": "級の分からない線(触れている線と級が合わず、つなぐと違う電圧の系統がつながってしまう)",
    "unlisted_line": "電圧も線名も分からず、公表の線に当たらない線",
    "unfed": "電力会社の変電所だが、受ける線が公表にも地図にも無い",
    "candidate": "受ける線が公表にも地図にも無い変電所(どの線から受けるかの推測は候補の表にあり、網には入れていない)",
    "to_join": "つながる相手が分かっているもの(次に正典を組み直すときにつなぐ)",
    "hvdc": "直流連系の設備",
    "duplicate": "同じ線の古い道筋・二重に描かれた一部",
    "yard": "変電所の構内の母線・短い線(両端とも同じ構内か、相手の線が地図に無い)",
    "not_a_station": "変電所ではない設備(訓練施設など)",
    "unidentified": "何の設備か分からない敷地(航空写真で送電線が見えず、公表の一覧にも無い)",
}
UNEXPLAINED = "未確認"

#: 本土と送電線でつながっていない島の範囲 (緯度の下, 上, 経度の下, 上)
ISLANDS_OFF_GRID = {
    "利尻・礼文": (45.05, 45.52, 140.90, 141.40), "奥尻島": (42.00, 42.32, 139.35, 139.62),
    "佐渡": (37.75, 38.40, 138.15, 138.65), "伊豆諸島": (33.00, 34.82, 139.20, 139.95),
    "小笠原": (24.70, 27.80, 140.80, 142.30), "隠岐": (35.95, 36.42, 132.85, 133.45),
    "見島": (34.70, 34.82, 131.08, 131.20), "対馬": (34.05, 34.75, 129.10, 129.55),
    "壱岐": (33.68, 33.90, 129.60, 129.83), "五島": (32.50, 33.35, 128.50, 129.22),
    "甑島": (31.55, 31.95, 129.60, 129.98), "種子島": (30.30, 30.90, 130.80, 131.12),
    "屋久島": (30.15, 30.52, 130.30, 130.72), "奄美大島": (28.00, 28.60, 129.10, 129.78),
    "喜界島": (28.20, 28.45, 129.85, 130.10), "徳之島": (27.60, 27.95, 128.80, 129.08),
    "沖永良部島": (27.28, 27.48, 128.48, 128.75), "与論島": (27.00, 27.10, 128.35, 128.50),
    "久米島": (26.28, 26.42, 126.65, 126.90), "大東": (25.70, 26.00, 131.10, 131.40),
    "宮古島": (24.60, 24.98, 125.05, 125.50), "八重山": (24.00, 24.70, 122.90, 124.45),
}
RAIL = re.compile("旅客鉄道|鉄道|電鉄|電気軌道|交通局|地下鉄|メトロ|モノレール|ライトレール|高速交通|新交通|JR|ＪＲ|き電|新幹線")
LOW_KV = 33.0
CANDIDATE_KM = 0.35     # 候補の線の端が、変電所の点からこの距離までにあれば、その変電所の候補とみる(線の端は敷地の縁に置いてある)


def _k5(q):
    return (round(q[0], 5), round(q[1], 5))


def _km(path):
    out = 0.0
    for a, b in zip(path, path[1:]):
        out += math.hypot((a[0] - b[0]) * 110.95, (a[1] - b[1]) * 111.32 * math.cos(math.radians(a[0])))
    return out


def off_grid_island(lat, lon):
    return next((name for name, (s, n, w, e) in ISLANDS_OFF_GRID.items() if s <= lat <= n and w <= lon <= e), None)


def fragments(nodes, edges, con=None):
    """正典の点と枝 → 断片の list。1 つは {island, subs, ways, kvs, km, at, touches, names}。"""
    con = con or compute_connectivity(nodes, edges)
    owner, parts = {}, []
    for island, comps in con["fragments"].items():
        for keys in comps:
            owner.update({(island, k): len(parts) for k in keys})
            parts.append({"island": island, "subs": {}, "ways": set(), "kvs": set(), "km": 0.0, "pts": [],
                          "touches": set(), "names": set()})
    main_kv = defaultdict(set)          # 座標 → そこにある本系統の点の級
    for n in nodes:
        at = _k5((n["lat"], n["lon"]))
        island, key = con["point_key"](n["region"], at, n.get("kv"))
        i = owner.get((island, key))
        if i is None:
            main_kv[at].add(round(float(n.get("kv") or 0), 1))
            continue
        part = parts[i]
        part["pts"].append(at)
        part["kvs"].add(round(float(n.get("kv") or 0), 1))
        if n.get("sub"):
            part["subs"].setdefault(n.get("uid") or n["id"], n.get("name") or "")
    for e in edges:
        for island in con["fragments"]:
            hit = {owner.get((island, k)) for k in con["edge_keys"](island, e)} - {None}
            for i in hit:
                part = parts[i]
                part["ways"].update(e.get("ways") or ())
                part["kvs"].add(round(float(e.get("kv") or 0), 1))
                part["km"] += _km(e.get("path") or [e["a"], e["b"]])
                if e.get("name") and e.get("ways"):
                    part["names"].add(e["name"])
                for q in (e["a"], e["b"]):
                    part["touches"] |= main_kv.get(_k5(q), set())
    for part in parts:
        lat = sum(p[0] for p in part["pts"]) / max(1, len(part["pts"]))
        lon = sum(p[1] for p in part["pts"]) / max(1, len(part["pts"]))
        part["at"] = min(part["pts"], key=lambda p: (p[0] - lat) ** 2 + (p[1] - lon) ** 2) if part["pts"] else None
    return [p for p in parts if p["pts"]]


def load_ledger(path=LEDGER):
    """{地物の番号: 行}。同じ番号が 2 度出てきたら誤りなので止める。"""
    out = {}
    if not Path(path).exists():
        return out
    for no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if row["reason"] not in REASONS:
            raise ValueError(f"{path}:{no} 知らない理由 {row['reason']}")
        if row["key"] in out:
            raise ValueError(f"{path}:{no} {row['key']} が 2 度ある")
        out[row["key"]] = row
    return out


def site_properties(data_dir=ROOT / "data"):
    """変電所の地物の番号 → 属性(運用者・種類を見るため)。"""
    from src.powerflow.snapped_topology import _feature_uid
    out = {}
    for path in sorted(Path(data_dir).glob("*_substations*.geojson")):
        for f in json.loads(path.read_text(encoding="utf-8"))["features"]:
            c = f["geometry"]["coordinates"]
            while isinstance(c[0], list):
                c = c[0]
            out.setdefault(_feature_uid(f["properties"], c[1], c[0]), f["properties"])
    return out


def load_candidates(path=CANDIDATES):
    """つなぎの候補の行。無ければ空。"""
    if not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def candidate_note(part, candidates):
    """断片の変電所から出る候補のうち、いちばん近いものの説明。無ければ None。"""
    near = [(_km([(lat, lon), at]), row["id"], row["note"]) for row in candidates
            for lon, lat in (row["path"][0], row["path"][-1]) for at in part["pts"]]
    return min(near)[2] if near and min(near)[0] <= CANDIDATE_KM else None


def explain(part, ledger, props, candidates=()):
    """1 つの断片 → (理由, 説明)。"""
    rows = [ledger[k] for k in [*part["subs"], *sorted(part["ways"])] if k in ledger]
    if rows:
        reason = Counter(r["reason"] for r in rows).most_common(1)[0][0]
        return reason, " ／ ".join(dict.fromkeys(r["note"] for r in rows if r.get("note")))
    name = off_grid_island(*part["at"])
    if name:
        return "island", name
    for uid in part["subs"]:
        p = props.get(uid, {})
        operator = str(p.get("operator") or p.get("operator:ja") or "")
        own_name = "" if p.get("_name_source") else str(p.get("name") or "")
        if p.get("substation") in ("traction", "rail") or RAIL.search(operator) or RAIL.search(own_name):
            return "railway", operator or own_name
    kinds = {str(props.get(uid, {}).get("substation") or "") for uid in part["subs"]}
    if any(props.get(uid, {}).get("plant_sites") for uid in part["subs"]) or "generation" in kinds:
        return "plant", "発電所の構内"
    if "industrial" in kinds:
        return "customer", "OSM の種類が工場の受電設備(substation=industrial)"
    known = {kv for kv in part["kvs"] if kv > 0}
    if kinds == {"minor_distribution"} and not part["ways"]:
        return "low_voltage", "配電の小さな設備(OSM の種類が substation=minor_distribution)"
    if known and max(known) <= LOW_KV:
        return "low_voltage", "・".join(f"{kv:g} kV" for kv in sorted(known))
    if not known and not part["subs"]:
        touch = sorted(kv for kv in part["touches"] if kv > 0)
        if touch:
            return "class_conflict", "触れている線: " + "・".join(f"{kv:g} kV" for kv in touch)
        return "unlisted_line", ""
    note = candidate_note(part, candidates) if part["subs"] else None
    return ("candidate", note) if note else (UNEXPLAINED, "")


def run(built=BUILT, ledger=LEDGER, data_dir=ROOT / "data", candidates=CANDIDATES):
    canon = json.loads(Path(built).read_text(encoding="utf-8"))
    parts, rows, props = fragments(canon["nodes"], canon["edges"]), load_ledger(ledger), site_properties(data_dir)
    guesses, items = load_candidates(candidates), []
    for part in parts:
        reason, note = explain(part, rows, props, guesses)
        items.append({"island": part["island"], "reason": reason, "note": note, "at": list(part["at"]),
                      "kv": max(part["kvs"] or {0}), "km": round(part["km"], 2),
                      "subs": [{"uid": u, "name": n} for u, n in sorted(part["subs"].items())],
                      "ways": sorted(part["ways"])})
    items.sort(key=lambda x: (x["island"], x["reason"], x["at"]))
    used = {k for x in items for k in [*(s["uid"] for s in x["subs"]), *x["ways"]]}
    return items, sorted(set(rows) - used)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--built", default=str(BUILT))
    ap.add_argument("--ledger", default=str(LEDGER))
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--write", action="store_true", help=f"{OUT.relative_to(ROOT)} に書く")
    ap.add_argument("--show", help="この理由(区分の名前か「未確認」)の断片を並べる")
    args = ap.parse_args()
    items, idle = run(args.built, args.ledger, args.data_dir)
    table = defaultdict(Counter)
    for x in items:
        table[x["reason"]][x["island"]] += 1
    islands = ("hokkaido", "east", "west", "okinawa")
    print(f"断片 {len(items)}(変電所 {sum(len(x['subs']) for x in items)})")
    for reason, by in sorted(table.items(), key=lambda t: -sum(t[1].values())):
        print(f"  {sum(by.values()):4d}  {'/'.join(str(by[i]) for i in islands):>12}  {REASONS.get(reason, reason)}")
    print(f"  台帳の行のうち、いまの断片に当たらないもの {len(idle)}")
    if args.show:
        for x in items:
            if x["reason"] == args.show:
                print(x["island"], x["at"], f"{x['kv']:g} kV {x['km']} km", x["subs"], x["ways"][:6], x["note"])
    if args.write:
        doc = {"note": "本系統につながっていない塊と、つながない理由(scripts/explain_fragments.py)",
               "reasons": REASONS, "counts": {r: dict(c) for r, c in sorted(table.items())}, "items": items}
        OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"書いた {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
