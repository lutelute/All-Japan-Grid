#!/usr/bin/env python3
"""2026-12 の網の組み直し(介入#66〜#94)の、前と後の図を描く。

前の網は git の --before(既定 f8642084 = 組み直しの直前の main)から、後の網は作業ツリーから読む。

  disclosed  公表の接続のうち、モデルでは同じ電圧でつながっていないもの(全国)
             照合の表(手元だけ。git には入れない)が要る: scripts/check_disclosed_connections.py
  cities     6 つの都市で、本系統につながっている線・変電所と、つながっていないもの
  cables     東京と大阪で、架空線と地中線の道筋
  overload   交流の潮流で、負荷率が 100% を超える線(全国)

使い方: python scripts/plot_network_completion.py [disclosed cities cables overload]
出力:   docs/reports/figs/network_completion_2026-12-24_*.png
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from collections import Counter
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.collections import LineCollection  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FIGS = ROOT / "docs" / "reports" / "figs"
STEM = "network_completion_2026-12-24"
ISLANDS = (("hokkaido",), ("tohoku", "tokyo"), ("chubu", "hokuriku", "kansai", "chugoku", "shikoku", "kyushu"), ("okinawa",))   # 同期島
OK, NG, INK, SUB, LAND, NET = "#257de0", "#d03b3b", "#191919", "#666666", "#f1f1ef", "#c4c4c0"
CABLE, ROUTED = "#f47230", "#00b894"        # 地中線: 道筋が OSM に描かれているもの・道路に沿わせたもの
#: (題, 緯度, 経度, 中心からの半分の幅 km)
CITIES = (("札幌", 43.06, 141.36, 13), ("東京 23 区", 35.69, 139.75, 14), ("名古屋", 35.13, 136.90, 14),
          ("大阪", 34.67, 135.49, 14), ("広島・呉", 34.31, 132.47, 20), ("沖縄本島", 26.29, 127.78, 22))
plt.rcParams.update({"font.family": "Hiragino Sans", "axes.unicode_minus": False, "text.color": INK})


def at(ref: str | None, path: str):
    """ref の版(None なら作業ツリー)の JSON。"""
    if ref is None:
        return json.loads((ROOT / path).read_text(encoding="utf-8"))
    return json.loads(subprocess.run(["git", "show", f"{ref}:{path}"], cwd=ROOT, check=True, capture_output=True).stdout)


def line_of(e):
    """枝の線形を [(経度, 緯度)] で。"""
    return [(p[1], p[0]) for p in (e.get("path") or [e["a"], e["b"]])]


def width(kv):
    return 1.7 if kv >= 400 else 1.3 if kv >= 180 else 0.95 if kv >= 90 else 0.65


def land(ax, prefs):
    for f in prefs:
        g = f["geometry"]
        for poly in g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]:
            ax.fill(*zip(*poly[0]), facecolor=LAND, edgecolor="white", linewidth=0.5, zorder=0)


def frame(ax, x0, x1, y0, y1):
    ax.set(xlim=(x0, x1), ylim=(y0, y1), xticks=[], yticks=[])
    ax.set_aspect(1 / math.cos(math.radians((y0 + y1) / 2)))
    for s in ax.spines.values():
        s.set_visible(False)


def japan(title, drawers, legend, note, out):
    """全国の図を横に 2 枚。沖縄は左上の枠に描く。drawers: [(題, 描く関数)]"""
    prefs = at(None, "data/reference/japan_prefectures_simplified.geojson")["features"]
    fig, axes = plt.subplots(1, 2, figsize=(13.2, 8.1), facecolor="white")
    for ax, (head, draw) in zip(axes, drawers):
        land(ax, prefs)
        draw(ax, 1.0)
        frame(ax, 128.4, 146.0, 30.9, 45.7)
        ax.set_title(head, fontsize=13, loc="left", color=INK, pad=6)
        inset = ax.inset_axes([0.02, 0.60, 0.27, 0.27])
        land(inset, prefs)
        draw(inset, 1.4)
        frame(inset, 126.5, 128.5, 25.95, 27.15)
        for s in inset.spines.values():
            s.set(visible=True, color="#d8d8d4")
        inset.text(0.04, 0.9, "沖縄", transform=inset.transAxes, fontsize=9, color=SUB)
    fig.suptitle(title, fontsize=15, x=0.02, ha="left", y=0.985, fontweight="bold")
    fig.legend(handles=legend, loc="lower left", bbox_to_anchor=(0.02, 0.035), ncol=len(legend), frameon=False, fontsize=10.5)
    fig.text(0.02, 0.013, note, fontsize=8.6, color=SUB)
    fig.subplots_adjust(left=0.01, right=0.99, top=0.9, bottom=0.08, wspace=0.01)
    save(fig, out)


def save(fig, name):
    FIGS.mkdir(parents=True, exist_ok=True)
    p = FIGS / f"{STEM}_{name}.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    print(p.relative_to(ROOT), f"{p.stat().st_size / 1e3:,.0f} KB")


def disclosed(before):
    from scripts.check_disclosed_connections import TABLE, broken, load_table
    if not TABLE.exists():
        sys.exit(f"照合の表が無い: {TABLE.relative_to(ROOT)}(手元だけのファイル)")
    table = load_table()
    draw = []
    for head, ref in (("前", before), ("後", None)):
        canon = at(ref, "docs/data/built/all.json")
        bad = broken(canon, table)
        net = [line_of(e) for e in canon["edges"] if e["main"]]
        seg = [[r["a"]["at"][::-1], r["b"]["at"][::-1]] for r in bad]

        def one(ax, k, net=net, seg=seg):
            ax.add_collection(LineCollection(net, colors=NET, linewidths=0.35 * k, zorder=1))
            ax.add_collection(LineCollection(seg, colors=NG, linewidths=1.0 * k, zorder=2))
        draw.append((f"{head}: {len(bad):,} 組 / {len(table):,} 組", one))
    japan("公表では直接つながっているのに、モデルではつながっていない変電所の組", draw,
          [Line2D([], [], color=NG, lw=2, label="モデルで同じ電圧の線がつながっていない組(直線で結んだもの)"),
           Line2D([], [], color=NET, lw=1.5, label="本系統の送電線")],
          "公表の接続: 一般送配電 10 社の系統情報の公表(空容量・予想潮流・潮流実績の一覧)の線名・電圧・両端。"
          "送電線: © OpenStreetMap contributors、国土地理院の送電線、各社の公表資料。県の形: 国土数値情報を簡略化", "disclosed")


def cities(before):
    prefs = at(None, "data/reference/japan_prefectures_simplified.geojson")["features"]
    nets = [("前", at(before, "docs/data/built/all.json")), ("後", at(None, "docs/data/built/all.json"))]
    fig, axes = plt.subplots(3, 4, figsize=(15.6, 12.6), facecolor="white")
    for c, (name, lat, lon, half) in enumerate(CITIES):
        dy, dx = half / 111.2, half / (111.2 * math.cos(math.radians(lat)))
        box = (lon - dx, lon + dx, lat - dy, lat + dy)
        for k, (when, canon) in enumerate(nets):
            ax = axes[c // 2][2 * (c % 2) + k]
            land(ax, prefs)
            for main, col, z in ((True, OK, 2), (False, NG, 3)):
                es = [(line_of(e), width(e["kv"] or 0)) for e in canon["edges"] if bool(e["main"]) is main and
                      any(box[0] < p[0] < box[1] and box[2] < p[1] < box[3] for p in line_of(e))]
                ax.add_collection(LineCollection([s for s, _ in es], colors=col, linewidths=[w for _, w in es], zorder=z))
            seen = {}
            for n in canon["nodes"]:
                if n["sub"] and box[0] < n["lon"] < box[1] and box[2] < n["lat"] < box[3]:
                    key = (round(n["lat"], 4), round(n["lon"], 4))
                    seen[key] = seen.get(key, False) or bool(n["main"])
            for main, col in ((True, OK), (False, NG)):
                xy = [(b, a) for (a, b), m in seen.items() if m is main]
                if xy:
                    ax.scatter(*zip(*xy), s=17, color=col, edgecolors="white", linewidths=0.6, zorder=5)
            frame(ax, *box)
            n_ok = sum(seen.values())
            ax.set_title(f"{name}・{when}", fontsize=12.5, loc="left", pad=4)
            ax.text(1.0, 1.013, f"変電所 {n_ok}  つながらない {len(seen) - n_ok}", transform=ax.transAxes, ha="right",
                    fontsize=9.6, color=SUB)
    fig.suptitle("都市の網: 本系統につながっている線と変電所", fontsize=16, x=0.012, ha="left", y=0.988, fontweight="bold")
    fig.legend(handles=[Line2D([], [], color=OK, lw=2, marker="o", mec="white", label="本系統につながっている"),
                        Line2D([], [], color=NG, lw=2, marker="o", mec="white", label="つながっていない(切れ端・孤立)"),
                        Line2D([], [], color=SUB, lw=1.7, label="太い線ほど電圧が高い")],
               loc="lower left", bbox_to_anchor=(0.008, 0.02), ncol=3, frameon=False, fontsize=11)
    fig.text(0.012, 0.010, "変電所の数は敷地の数。送電線: © OpenStreetMap contributors、国土地理院の送電線(加工)、各社の公表資料。"
             "道筋の公開されていない地中線は道路に沿わせてある", fontsize=9, color=SUB)
    fig.subplots_adjust(left=0.012, right=0.99, top=0.935, bottom=0.06, wspace=0.05, hspace=0.12)
    save(fig, "cities")


def _km(p, q):
    return math.hypot((p[1] - q[1]) * 110.95, (p[0] - q[0]) * 111.32 * math.cos(math.radians(p[1])))


def _pieces(feature, sections):
    """線の地物 → [(種類, 折れ線)]。種類は 0 架空・1 地中(OSM の道筋)・2 地中(道路に沿わせた道筋)。

    OSM の地中線のうち、道筋を略して直線で描いた区間は、正典と同じように道路に沿わせた道筋に替える。
    """
    from src.powerflow import line_media
    p, line = feature["properties"], feature["geometry"]["coordinates"]
    if p.get("power") != "cable" and p.get("location") != "underground":
        return [(0, line)]
    if p.get("geometry_source") in line_media.ESTIMATED:
        return [(2, line)]
    routes = line_media.routes_of(p, [(q[1], q[0]) for q in line], sections)
    return [(2, [(lo, la) for la, lo in routes[j][0]]) if j in routes else (1, line[j - 1:j + 1]) for j in range(1, len(line))]


def cables(before):
    """入力の線(OSM と、公表資料から足した線)を、架空・地中(OSM の道筋)・地中(道路に沿わせた道筋)に分けて描く。"""
    from src.powerflow import line_media
    prefs = at(None, "data/reference/japan_prefectures_simplified.geojson")["features"]
    fig, axes = plt.subplots(2, 2, figsize=(12.6, 13.2), facecolor="white")
    kinds = (("架空線", OK, 0.8), ("地中線(道筋は OSM)", CABLE, 1.3), ("地中線(両端を道路に沿って結んだ推定の道筋)", ROUTED, 1.3))
    sections = {before: {}, None: line_media.cable_sections(str(ROOT / "data" / line_media.SECTIONS_FILE))}
    for row, (name, lat, lon, half, region) in zip(axes, (("東京 23 区", 35.69, 139.75, 14, "tokyo"), ("大阪", 34.67, 135.49, 14, "kansai"))):
        dy, dx = half / 111.2, half / (111.2 * math.cos(math.radians(lat)))
        box = (lon - dx, lon + dx, lat - dy, lat + dy)
        for ax, (when, ref) in zip(row, (("前", before), ("後", None))):
            land(ax, prefs)
            segs, km = ([], [], []), [0.0, 0.0, 0.0]
            for suffix in ("", "_supplement"):
                for f in at(ref, f"data/{region}_lines{suffix}.geojson")["features"]:
                    if f["geometry"]["type"] != "LineString" or f["properties"].get("service_state"):
                        continue
                    for kind, line in _pieces(f, sections[ref]):
                        inside = [_km(a, b) for a, b in zip(line, line[1:]) if box[0] < a[0] < box[1] and box[2] < a[1] < box[3]]
                        if inside:
                            segs[kind].append(line)
                            km[kind] += sum(inside)
            for z, (lines, (_, col, w)) in enumerate(zip(segs, kinds), 2):
                ax.add_collection(LineCollection(lines, colors=col, linewidths=w, zorder=z))
            frame(ax, *box)
            ax.set_title(f"{name}・{when}", fontsize=13, loc="left", pad=5)
            ax.text(1.0, 1.013, f"架空 {km[0]:,.0f} km  地中 {km[1] + km[2]:,.0f} km", transform=ax.transAxes, ha="right",
                    fontsize=10.5, color=SUB)
    fig.suptitle("架空線と地中線の道筋", fontsize=16, x=0.015, ha="left", y=0.985, fontweight="bold")
    fig.legend(handles=[Line2D([], [], color=c, lw=2.4, label=n) for n, c, _ in kinds], loc="lower left",
               bbox_to_anchor=(0.008, 0.022), ncol=3, frameon=False, fontsize=11)
    fig.text(0.015, 0.011, "長さは描いた線の長さ(図の枠の中)。線: © OpenStreetMap contributors、国土地理院の送電線(加工)、"
             "各社の公表資料。県の形: 国土数値情報を簡略化", fontsize=9, color=SUB)
    fig.subplots_adjust(left=0.015, right=0.985, top=0.94, bottom=0.062, wspace=0.04, hspace=0.08)
    save(fig, "cables")


def _loaded_lines(ref):
    """→ (100% を超える線の線形, ほかの線の線形, 100% を超える線の数)。

    同じ同期島の地域をまたぐ線は、両方の地域のファイルに入っているので 1 本に数える(同じファイルの中に並んだ 2 本は
    2 本のまま)。前の版のファイルに混ざっている変圧器は除く。本数は、要約にあれば要約の値を使う(ファイルの負荷率は
    小数 1 桁に丸めてあり、100% をわずかに超える線を落とす)。
    """
    hot, net = [], []
    for island in ISLANDS:
        seen = Counter()
        for r in island:
            here = Counter()
            for f in at(ref, f"docs/data/powerflow_full/{r}_ac_lines.geojson")["features"]:
                p, line = f["properties"], f["geometry"]["coordinates"]
                if p.get("trafo"):
                    continue
                key = (p.get("id") or p.get("name"), str(line[0]), str(line[-1]), p.get("p_mw"), p.get("loading_pct"))
                here[key] += 1
                if here[key] > seen[key]:
                    (hot if (p.get("loading_pct") or 0) > 100 else net).append(line)
            seen |= here
    told = [v.get("ac_n_line_overloaded") for v in at(ref, "docs/data/powerflow_full/summary.json")["islands"].values()]
    return hot, net, len(hot) if None in told else sum(told)


def overload(before):
    draw = []
    for head, ref in (("前", before), ("後", None)):
        hot, net, n = _loaded_lines(ref)

        def one(ax, k, net=net, hot=hot):
            ax.add_collection(LineCollection(net, colors=NET, linewidths=0.35 * k, zorder=1))
            ax.add_collection(LineCollection(hot, colors=NG, linewidths=2.0 * k, zorder=2))
        draw.append((f"{head}: {n:,} 本 / {len(net) + len(hot):,} 本", one))
    japan("交流の潮流で、負荷率が 100% を超える線", draw,
          [Line2D([], [], color=NG, lw=2.4, label="負荷率 100% 超"), Line2D([], [], color=NET, lw=1.5, label="ほかの線")],
          "モデルの 1 つの断面(需要はエリアごとの最大の 85%)。需要・発電の配り方には仮定が入っている(docs/MODEL_INTERVENTIONS.md)。"
          "送電線: © OpenStreetMap contributors、国土地理院の送電線、各社の公表資料", "overload")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="*", default=["disclosed", "cities", "cables", "overload"])
    ap.add_argument("--before", default="f8642084", help="前の網を読む git の版")
    args = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    for w in args.what:
        {"disclosed": disclosed, "cities": cities, "cables": cables, "overload": overload}[w](args.before)


if __name__ == "__main__":
    main()
