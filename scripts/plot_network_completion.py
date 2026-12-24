#!/usr/bin/env python3
"""2026-12-24 の網の組み直し(介入#66〜#88)の、前と後の図を描く。

前の網は git の --before(既定 f8642084 = 組み直しの直前の main)から、後の網は作業ツリーから読む。

  disclosed  公表の接続のうち、モデルでは同じ電圧でつながっていないもの(全国)
             照合の表(手元だけ。git には入れない)が要る: scripts/check_disclosed_connections.py
  cities     6 つの都市で、本系統につながっている線・変電所と、つながっていないもの
  overload   交流の潮流で、負荷率が 100% を超える線(全国)

使い方: python scripts/plot_network_completion.py [disclosed cities overload]
出力:   docs/reports/figs/network_completion_2026-12-24_*.png
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.collections import LineCollection  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FIGS = ROOT / "docs" / "reports" / "figs"
STEM = "network_completion_2026-12-24"
REGIONS = ("hokkaido", "tohoku", "tokyo", "chubu", "hokuriku", "kansai", "chugoku", "shikoku", "kyushu", "okinawa")
OK, NG, INK, SUB, LAND, NET = "#257de0", "#d03b3b", "#191919", "#666666", "#f1f1ef", "#c4c4c0"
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
             "道筋の分からない地中線は直線", fontsize=9, color=SUB)
    fig.subplots_adjust(left=0.012, right=0.99, top=0.935, bottom=0.06, wspace=0.05, hspace=0.12)
    save(fig, "cities")


def overload(before):
    draw = []
    for head, ref in (("前", before), ("後", None)):
        net, hot = [], []
        for r in REGIONS:
            for f in at(ref, f"docs/data/powerflow_full/{r}_ac_lines.geojson")["features"]:
                (hot if (f["properties"].get("loading_pct") or 0) > 100 else net).append(f["geometry"]["coordinates"])

        def one(ax, k, net=net, hot=hot):
            ax.add_collection(LineCollection(net, colors=NET, linewidths=0.35 * k, zorder=1))
            ax.add_collection(LineCollection(hot, colors=NG, linewidths=2.0 * k, zorder=2))
        draw.append((f"{head}: {len(hot):,} 本 / {len(net) + len(hot):,} 本", one))
    japan("交流の潮流で、負荷率が 100% を超える線", draw,
          [Line2D([], [], color=NG, lw=2.4, label="負荷率 100% 超"), Line2D([], [], color=NET, lw=1.5, label="ほかの線")],
          "モデルの 1 つの断面(需要はエリアごとの最大の 85%)。需要・発電の配り方には仮定が入っている(docs/MODEL_INTERVENTIONS.md)。"
          "送電線: © OpenStreetMap contributors、国土地理院の送電線、各社の公表資料", "overload")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="*", default=["disclosed", "cities", "overload"])
    ap.add_argument("--before", default="f8642084", help="前の網を読む git の版")
    args = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    for w in args.what:
        {"disclosed": disclosed, "cities": cities, "overload": overload}[w](args.before)


if __name__ == "__main__":
    main()
