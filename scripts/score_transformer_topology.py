"""変電所内の変圧器の結び方(梯子 / 介入 #48)が正しいかを、各社の公表一覧(全国の変圧器台帳)で採点する。

    PYTHONPATH=. .venv/bin/python scripts/score_transformer_topology.py \
        [--registry data/external/system_disclosure/transformer_lists/transformer_registry.csv] \
        [--out docs/reports/<日付>/transformer_topology_score.json]

判断の根拠は「正しいか」(docs/INTERVENTION_VALIDATION.md)。正解は各社の空容量・予想潮流一覧の変圧器の行
(一次・二次[・三次]電圧)。構造 DB の変電所と、地域 + 正規化した名前で対応を取る。

数えるもの(変電所ごと、構造 DB に両端の電圧階級がある組だけ):
    recall    = 公表の組のうち、予測が作れた割合
    precision = 予測の組のうち、公表にある割合(公表一覧がその変電所の変圧器を全部載せている前提)
    exact     = 予測の組の集合が公表と一致した変電所の割合
予測は 梯子(電圧階級の隣どうし)と 観測優先(介入 #48、OSM で観測した組を先に張り残りを梯子)。

公表一覧の値(台数・容量)は All-Rights-Reserved の社があるので、追跡するレポートには件数と割合だけを書く。
変電所ごとの詳細は --detail(非追跡の場所)に書く。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

REGISTRY = ROOT / "data/external/system_disclosure/transformer_lists/transformer_registry.csv"
SUFFIX = re.compile(r"(変電所|開閉所|変換所|発電所|開閉站|S/S|SS)$")


def site_norm(name: str) -> str:
    """変電所名の照合用の正規化(公表一覧と構造 DB の両方に同じものを当てる)。"""
    s = unicodedata.normalize("NFKC", str(name or ""))
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"\(.*?\)", "", s)
    for prefix in ("九州電力送配電", "九州電力", "東北電力ネットワーク(株)", "東北電力ネットワーク",
                   "北海道電力", "中国電力", "関西電力", "中部電力", "東京電力"):
        if s.startswith(prefix) and len(s) > len(prefix) + 1:
            s = s[len(prefix):]
    s = re.sub(r"_\d+$", "", s)
    return SUFFIX.sub("", s)


def kvc(v) -> int | None:
    try:
        return int(float(v) + 1e-9)
    except (TypeError, ValueError):
        return None


#: 関西電力送配電の一覧の地区のうち、ほかの会社の区域にあるもの(東海・北陸の水力発電所と、その変電所)
ELSEWHERE = {"海": "chubu", "陸": "hokuriku"}
#: 同じ名前の変電所が 2 つの地区の一覧にあるとき、その地区の変電所とみなす距離
AREA_KM = 40.0


def list_area(r: dict) -> str:
    """一覧の行の地区。会社の中の同じ名前の別の変電所(兵庫と和歌山の三田、福岡と熊本の大川など)を見分けるのに使う。

    関西電力送配電は行の頭の記号の漢字(神 CE なら神戸)、ほかの会社は県や地区ごとのファイル。会社全体の一覧
    (基幹系統の一覧と、変圧器の種類で表を分けている沖縄電力)は ""。"""
    if r["agj_region"] == "kansai":
        m = re.match(r"[^\x00-\x7f]", r.get("row_text") or "")
        return m.group() if m else ""
    f = Path(r.get("source_file") or "").name
    return "" if r["agj_region"] == "okinawa" or "kikan" in f or f.startswith("500_275kV") else f


def _km(a, b) -> float:
    return math.hypot((a[0] - b[0]) * 111.2, (a[1] - b[1]) * 111.2 * math.cos(math.radians((a[0] + b[0]) / 2)))


def one_place(points) -> bool:
    """座標が全部同じ敷地とみなせる近さか(1 km 前後)。"""
    pts = list(points)
    return all(abs(a[0] - b[0]) + abs(a[1] - b[1]) <= 0.012 for a in pts for b in pts)


class AreaPlaces:
    """一覧の地区ごとの場所。名前が 1 つの地区にだけ載り、変電所も 1 か所だけのものの座標から覚える。

    地区の中の変電所はたがいに近い(離島と道東を除くと、99% は 3 番目に近い変電所まで 30 km 以内)。同じ名前が 2 つの
    地区の一覧にあるときは、変電所ごとに、いちばん近い地区の行だけを当てる。東京電力PG は、都と多摩の両方の一覧に
    同じ変電所を載せるので、足し合わせると台数が 2 倍になる。"""

    def __init__(self, listed: dict, spots: dict):
        """listed: (地域, 名前の鍵) → {地区: 行}、spots: (地域, 名前の鍵) → [(緯度, 経度), …]。"""
        self.at = defaultdict(dict)
        for (region, name), by in listed.items():
            areas = [a for a in by if a and a not in ELSEWHERE]
            pts = spots.get((region, name)) or []
            if len(areas) == 1 and pts and one_place(pts):
                self.at[region, areas[0]][name] = tuple(pts[0][:2])

    def km(self, key: tuple, area: str, at) -> float:
        """地区 ``area`` の、名前の違う変電所のうち、``at`` に 3 番目に近いものまでの距離(覚えの無い地区は無限大)。"""
        d = sorted(_km(at, q) for name, q in self.at[key[0], area].items() if name != key[1])
        return d[min(2, len(d) - 1)] if d else math.inf

    def area_of(self, key: tuple, areas, at) -> str | None:
        """その名前が載っている地区のうち、場所 ``at`` の変電所のもの。どれからも遠ければ None。"""
        areas = [a for a in areas if a and a not in ELSEWHERE]
        if len(areas) < 2:
            return areas[0] if areas else ""
        best = min(areas, key=lambda a: (self.km(key, a, at), a))
        return best if self.km(key, best, at) <= AREA_KM else None


def load_registry(path: Path, meta: dict | None = None) -> dict:
    """(region, 正規化名) → {一覧の地区: 公表の組の集合}(三巻線は 3 組に展開)。meta を渡すと出典(事業者・URL)を集める。"""
    out = defaultdict(lambda: defaultdict(set))
    for r in csv.DictReader(open(path, encoding="utf-8")):
        vs = sorted({v for v in (kvc(r.get("hv_kv")), kvc(r.get("lv_kv")), kvc(r.get("tv_kv"))) if v},
                    reverse=True)
        key = (r["agj_region"], site_norm(r.get("substation_norm") or r["substation_raw"]))
        if meta is not None and vs:
            m = meta.setdefault(key, {"utility": set(), "source_url": set()})
            m["utility"].add(r.get("utility") or "")
            m["source_url"].add(r.get("source_url") or "")
        for i, a in enumerate(vs):
            for b in vs[i + 1:]:
                out[key][list_area(r)].add((a, b))
    return {k: dict(v) for k, v in out.items()}


def score(registry: dict, structures_dir: Path) -> tuple[dict, list]:
    from src.model.site_transformers import PUBLISHED_PATH, by_structure_site, link_levels
    observed = by_structure_site()
    published = by_structure_site(PUBLISHED_PATH)
    rows, seen = [], set()
    # 同じ地域に同じ正規化名の別の変電所(座標が 1 km 以上離れる)があれば、公表の行をどちらにも当てない
    spots = defaultdict(list)
    for p in sorted(structures_dir.glob("*.json")):
        if p.name == "summary.json" or "_site_" in p.name:
            continue
        for s in json.loads(p.read_text())["structures"]:
            spots[(p.stem, site_norm(s["site"]["name"]))].append((s["site"]["lat"], s["site"]["lon"]))

    places = AreaPlaces(registry, spots)

    def ambiguous(key):
        return not one_place(spots.get(key, []))
    for p in sorted(structures_dir.glob("*.json")):
        if p.name == "summary.json" or "_site_" in p.name:
            continue
        d = json.loads(p.read_text())
        for s in d["structures"]:
            key = (d["region"], site_norm(s["site"]["name"]))
            if key not in registry or key in seen:
                continue
            seen.add(key)
            # 公表一覧から足した階級(kv_source="published")は数えない(OSM と構造 DB の判断の採点なので)
            levels = sorted({int(v["nominal_kv"]) for v in s["voltage_levels"]
                             if v["nominal_kv"] and v.get("kv_source") != "published"}, reverse=True)
            by, at = registry[key], (s["site"]["lat"], s["site"]["lon"])
            area = places.area_of(key, by, at)
            truth_all = set().union(by.get("", ()), by.get(area, ()))
            if not truth_all:                              # 一覧にあるのは、遠くの同じ名前の変電所だけ
                continue
            truth = {pr for pr in truth_all if pr[0] in levels and pr[1] in levels}
            ladder = set(zip(levels, levels[1:]))
            obs = observed.get(s["site"]["site_id"])
            linked = {(int(h), int(l)) for h, l, _ in link_levels(levels, obs)} if obs else ladder
            pub = published.get(s["site"]["site_id"])
            model = {(int(h), int(l)) for h, l, _ in link_levels(levels, pub, "published")} if pub else linked
            rows.append({"region": d["region"], "name": s["site"]["name"], "levels": levels,
                         "site_id": s["site"]["site_id"], "aliases": s["site"].get("aliases", []),
                         "lat": s["site"]["lat"], "lon": s["site"]["lon"], "ambiguous_name": ambiguous(key),
                         "key": list(key), "model": sorted(model, reverse=True),
                         "truth": sorted(truth, reverse=True),
                         "truth_level_missing": sorted(truth_all - truth, reverse=True),
                         "ladder": sorted(ladder, reverse=True), "observed_first": sorted(linked, reverse=True),
                         "has_osm_observation": bool(obs)})

    def summ(rs):
        rs = [r for r in rs if r["truth"]]
        if not rs:
            return None
        out = {"sites": len(rs), "truth_pairs": sum(len(r["truth"]) for r in rs)}
        for tag in ("ladder", "observed_first", "model"):
            hit = sum(len(set(map(tuple, r["truth"])) & set(map(tuple, r[tag]))) for r in rs)
            pred = sum(len(r[tag]) for r in rs)
            out[tag] = {"recall": round(hit / out["truth_pairs"], 3),
                        "precision": round(hit / pred, 3) if pred else None,
                        "exact_sites": round(sum(set(map(tuple, r["truth"])) == set(map(tuple, r[tag]))
                                                 for r in rs) / len(rs), 3)}
        return out
    differ = [r for r in rows if r["ladder"] != r["observed_first"]]
    agg = {"matched_sites": len(rows),
           "sites_with_truth_inside_levels": sum(1 for r in rows if r["truth"]),
           "sites_with_truth_level_missing_in_db": sum(1 for r in rows if r["truth_level_missing"]),
           "all": summ(rows), "with_osm_observation": summ([r for r in rows if r["has_osm_observation"]]),
           "without_osm_observation": summ([r for r in rows if not r["has_osm_observation"]]),
           "where_ladder_and_observed_differ": summ(differ)}
    return agg, rows


def export_corrections(rows: list, meta: dict, path: Path) -> dict:
    """公表の組で直す変電所(介入 #49 の入力)。今の結び方(観測優先)が公表と食い違う変電所だけを書く。

    書くのは電圧の組だけ(台数・容量は書かない)。同じ地域に同名の別の変電所がある所は、取り違えを避けて書かない。"""
    from src.model.site_transformers import link_levels
    sites, skipped = [], 0
    for r in rows:
        truth = [tuple(t) for t in r["truth"]]
        if not truth:
            continue
        fixed = {(int(h), int(l)) for h, l, _ in link_levels(r["levels"], truth, "published")}
        if fixed == set(map(tuple, r["observed_first"])):
            continue
        if r["ambiguous_name"]:
            skipped += 1
            continue
        regions = sorted({r["region"], *(a.split("_site_")[0] for a in r["aliases"])})
        m = meta.get(tuple(r["key"]), {})
        sites.append({"name": r["name"], "regions": regions, "structure_sites": [r["site_id"], *r["aliases"]],
                      "lat": r["lat"], "lon": r["lon"], "pairs": [list(t) for t in sorted(truth, reverse=True)],
                      "utility": sorted(x for x in m.get("utility", ()) if x),
                      "source": sorted(x for x in m.get("source_url", ()) if x)})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "note": "各社の空容量・予想潮流一覧(一次資料)の変圧器の電圧の組。今のモデル(観測優先)と食い違う変電所だけ。"
                "電圧の組だけで台数・容量は含まない。オーナー判断(2026-10-08「直す」)でモデルに使う。"
                "生成: scripts/score_transformer_topology.py --export。使い方: src/model/site_transformers.py(介入 #49)",
        "sites": sites}, ensure_ascii=False, indent=1) + "\n")
    return {"exported_sites": len(sites), "skipped_ambiguous_name": skipped}


def export_pair_capacity(path_csv: Path, out: Path, min_sites: int = 5) -> dict:
    """電圧の組ごとの「1 変電所あたりの変圧器容量」の中央値(介入 #50 の入力)。

    公表一覧の値は転載不可の社があるので、変電所ごとの値は書かず、組ごとの中央値と件数だけを書く
    (#45 が線路容量で比だけを書くのと同じ作法)。容量は公表の単位(MW、単位の書かれない表は MW 相当)を
    MVA として扱う(力率 1 の近似)。"""
    import statistics
    site_cap = defaultdict(float)
    unit_cap = defaultdict(list)                  # 1 台ぶん(台数を読み取れた行だけ。台数の分だけ並べる)
    banks = defaultdict(lambda: [0.0, 0])         # 変電所・組ごとの容量と台数(どちらも読み取れた行だけ)
    seen = {}
    for r in csv.DictReader(open(path_csv, encoding="utf-8")):
        hv, lv = kvc(r.get("hv_kv")), kvc(r.get("lv_kv"))
        try:
            cap = float(str(r.get("capacity_value") or "").replace(",", ""))
        except ValueError:
            continue
        site, area = r.get("substation_norm") or r["substation_raw"], list_area(r)
        n = str(r.get("n_units") or "")
        n = int(n) if n.isdigit() and 0 < int(n) <= 20 else 0
        if seen.setdefault((r["utility"], site, hv, lv, header_level(r), n, cap), area) != area:
            continue                              # 東京電力PG が都と多摩の両方の一覧に載せた、同じ変電所の同じ行
        if hv is None and lv is None:             # 上位の電圧を書いていない東京電力PG の行。台数ごとの中央値だけに使う
            hv, lv = 66, header_level(r)
            if not (lv and n and cap > 0):
                continue
            e = banks[r["utility"], site, area, hv, lv]
        elif hv and lv and hv > lv and cap > 0:   # 6.6/6 kV のように切り捨てで同じ階級になる組は除く
            site_cap[(r["utility"], site, area, hv, lv)] += cap
            if not n:
                continue
            unit_cap[(hv, lv)] += [cap / n] * n
            e = banks[r["utility"], site, area, hv, lv]
        else:
            continue
        e[0] += cap
        e[1] += n
    by = defaultdict(list)
    for (_u, _s, _a, hv, lv), c in site_cap.items():
        by[(hv, lv)].append(c)
    pairs = {f"{hv}/{lv}": {"median_mva": round(statistics.median(v)), "n_sites": len(v)}
             | ({"unit_median_mva": float(f"{statistics.median(u):.3g}"), "n_units": len(u)} if len(u := unit_cap[hv, lv]) >= min_sites else {})
             for (hv, lv), v in sorted(by.items(), reverse=True) if len(v) >= min_sites}
    # 配電用と 22・33 kV へ降ろす変圧器: 会社・組・台数(4 台以上は 4)ごとの、変電所の合計の中央値(介入 #93)。台数が多いほど 1 台が
    # 小さい会社がある(中部の 77/6.6 kV は 2 台で 49・3 台で 28)ので、1 台の中央値 × 台数にはしない
    count_cap = defaultdict(list)
    for (u, _s, _a, hv, lv), (c, n) in banks.items():
        if lv < 40:
            for who in (u,) if u == "tokyo" and hv == 66 else (u, "national"):     # 級を仮定した行は、全国の中央値に入れない
                count_cap[who, hv, lv, min(n, 4)].append(c)
    by_count = defaultdict(lambda: defaultdict(dict))
    for (u, hv, lv, n), v in sorted(count_cap.items(), key=lambda x: (x[0][0], -x[0][1], -x[0][2], x[0][3])):
        if len(v) >= min_sites:
            by_count[u][f"{hv}/{lv}"][n] = float(f"{statistics.median(v):.3g}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "note": "電圧の組ごとの、1 変電所あたりの変圧器容量(全台の合計)の中央値 median_mva と、1 台あたりの中央値 "
                "unit_median_mva。一般送配電 10 社の空容量・予想潮流一覧"
                "(非公開の台帳)から集計した統計だけで、変電所ごとの値は含まない。単位は公表の MW を MVA として扱う。"
                f"{min_sites} 変電所未満の組は書かない。median_mva_by_count は、下位が 40 kV 未満の変圧器の、会社(national は全国)・"
                "組・台数(4 は 4 台以上)ごとの、1 変電所あたりの容量の中央値(介入 #93)。東京電力PG の配電用変電所と 22 kV の一覧は"
                "上位の電圧を書いていないので、66 kV とみなした。生成: scripts/score_transformer_topology.py --export-capacity。"
                "使い方: full_from_built.trafo_rating(介入 #50・#92)",
        "pairs": pairs, "median_mva_by_count": by_count}, ensure_ascii=False, indent=1) + "\n")
    return {"pairs": len(pairs)}


# 同じ変電所を、公表の一覧と OSM とで違う字体で書いているもの
FOLD = str.maketrans({"ヶ": "ケ", "ヵ": "カ", "渕": "淵", "嶋": "島", "曾": "曽", "龍": "竜", "濱": "浜", "條": "条",
                      "舘": "館", "﨑": "崎", "髙": "高", "澤": "沢", "鯵": "鰺", "ノ": "の", "之": "の"})
CODE_NAME = re.compile(r"(?:[0-9]{3,4}|[0-9A-Z]{4}|名称不明|他社|-)")      # 名前の代わりの符号。変電所と結び付けられない
NEIGHBOUR = {"tokyo": ("tohoku", "chubu"), "chubu": ("tokyo", "hokuriku", "kansai"), "hokuriku": ("chubu", "kansai"),
             "kansai": ("chubu", "hokuriku", "chugoku", "shikoku"), "chugoku": ("kansai", "shikoku", "kyushu"),
             "shikoku": ("chugoku", "kansai"), "tohoku": ("tokyo",), "kyushu": ("chugoku",)}


KANJI = "一二三四五六七八九"


def name_key(name: str) -> str:
    """一覧と正典の変電所の名前を突き合わせる鍵。「第1」は「第一」にそろえる。"""
    s = site_norm(name).translate(FOLD)
    return re.sub(r"第([1-9])(?![0-9])", lambda m: "第" + KANJI[int(m[1]) - 1], s)


def header_level(r: dict) -> int | None:
    """電圧の無い行の下位の級。東京電力PG は「配電用変電所」「22kV」の見出しの下に、名前と台数だけを書く。"""
    text = r.get("row_text") or ""
    return 6 if "配電用変電所" in text else 22 if "22kV" in text else None


def bank_rows(path_csv: Path) -> dict:
    """(地域, 名前の鍵) → {一覧の地区: {"utility", "source", "banks": {(上位, 下位): 台数}}}。

    級の無い行(東京電力PG)は、上位を None にする。1 つの一覧の中で同じ組が 2 行に分かれていれば足す(増設した変圧器を別の
    行に書く会社がある)。東京電力PG の 22 kV と配電用の両方の見出しに、台数も容量も同じ行がある変電所は、22 kV の行だけを
    数える(4 か所。台数だけが同じものは別の変圧器で、渋谷なら 22 kV が 3 台・配電用が 3 台)。"""
    out, caps = {}, {}
    for r in csv.DictReader(open(path_csv, encoding="utf-8")):
        name = name_key(r.get("substation_norm") or r["substation_raw"])
        name = re.sub(r"[0-9,]+$", "", name) or name                          # 「戸塚1,2」「戸塚3,4,5」は 1 つの変電所
        if not name or CODE_NAME.fullmatch(name):
            continue
        hv, lv = (110 if v == 100 else v for v in (kvc(r.get("hv_kv")), kvc(r.get("lv_kv"))))   # 100 kV は 110 kV の級で持つ
        if hv is None and lv is None:
            lv = header_level(r)
        if hv is not None and lv is not None and hv < lv:
            hv, lv = lv, hv
        try:
            n = int(float(r.get("n_units") or ""))
        except ValueError:
            continue
        if lv is None or hv == lv or n < 1:
            continue
        area = list_area(r)
        e = out.setdefault((r["agj_region"], name), {}).setdefault(area, {"utility": r["utility"], "source": set(), "banks": {}})
        e["source"].add(r["source_url"])
        if hv is None:
            row = (n, str(r.get("capacity_value") or "").strip())
            if row[1] and caps.setdefault((r["agj_region"], name, area), {}).get(28 - lv) == row:
                if lv == 6:
                    continue
                del e["banks"][None, 6]
            caps.setdefault((r["agj_region"], name, area), {})[lv] = row
        e["banks"][hv, lv] = e["banks"].get((hv, lv), 0) + n
    return out


def published_site_names(enrichments: Path) -> dict:
    """(地域, 地物の番号) → 公表の一覧と結び付けた変電所の名前(介入 #73 の ``listed_voltage`` の行の引用から)。"""
    out = {}
    for line in open(enrichments, encoding="utf-8"):
        if '"listed_voltage"' not in line:
            continue
        r = json.loads(line)
        m = re.search(r"公表の変電所「([^」]+)」", r.get("quote") or "")
        if m:
            out[r["region"], r["feature_key"]] = m.group(1).split("・")
    return out


#: 電力会社の変圧器の一覧に載らない敷地の種類(正典の点の ``kind``): 鉄道・工場の受電設備と、調相設備
NOT_LISTED = ("traction", "industrial", "compensation")


def export_banks(path_csv: Path, canon: Path, out: Path, enrichments: Path = ROOT / "data/db/enrichments.jsonl") -> dict:
    """変電所ごとの、電圧の組と変圧器の台数(介入 #92 の入力)。

    鍵は正典の点の ``uid``(OSM の番号か agj の番号)。名前は、公表の一覧と結び付けてある名前(介入 #73)→ 点の名前の順に使う。
    同じ名前の別の変電所は、一覧の地区と場所の近さ(:class:`AreaPlaces`)、敷地の種類、電圧の級で見分ける。
    書かないもの: 容量(転載できない会社がある)、符号だけの行、それでも 1 か所に決まらない同じ名前、公表の電圧の級が
    1 つも合わない所(同じ名前の別の変電所とみる)。敷地が 2 つに分かれている変電所の組は、両方の級がある敷地の 1 つにだけ書く。"""
    listed = published_site_names(enrichments)
    spots = defaultdict(dict)           # (地域, 名前の鍵) → {uid: [緯度, 経度, 名前, 級, 種類, 公表の一覧と結び付けてあるか]}
    for n in json.loads(canon.read_text(encoding="utf-8"))["nodes"]:
        if not n.get("sub") or not n.get("uid") or n.get("kind") in NOT_LISTED:
            continue
        name = re.sub(r"\s*\d+(?:\.\d+)?\s*kV$", "", str(n.get("name") or ""))
        linked = listed.get((n["region"], n["uid"]))
        for x in linked or [name]:
            key = (n["region"], name_key(x))
            if key[1]:
                at = spots[key].setdefault(n["uid"], [n["lat"], n["lon"], name, set(), n.get("kind") or "", bool(linked)])
                at[3].add(kvc(n.get("kv")) or 0)
    published = bank_rows(path_csv)
    places = AreaPlaces(published, {k: list(v.values()) for k, v in spots.items()})
    rows, stat = {}, defaultdict(int)

    def choose(key: tuple, area: str, banks: dict, got: dict) -> dict:
        """候補の敷地 ``got`` のうち、この行の変電所のもの(1 か所に決まらなければ空)。"""
        highs = {h for h, _ in banks if h}
        top = max(highs, default=0)
        got = {u: s for u, s in got.items() if (highs & s[3] if highs else any(v == 0 or 20 < v < 187 for v in s[3]))}
        if not got:
            stat["skipped_other_voltage"] += 1
            return {}
        far = {u: places.km(key, area, s) for u, s in got.items()}
        near = max(15.0, 3 * min(far.values()))
        for keep in (lambda u, s: not s[4], lambda u, s: s[5], lambda u, s: far[u] <= near, lambda u, s: top and top in s[3],
                     lambda u, s: u.startswith("agj:s:")):     # 最後は、公表の一覧にある変電所として足した点
            if one_place(got.values()):
                break
            got = {u: s for u, s in got.items() if keep(u, s)} or got
        if not one_place(got.values()):
            stat["skipped_same_name"] += 1
            return {}
        return got

    for key, by in sorted(published.items()):
        region, name = key
        home, whole = spots.get(key) or {}, by.get("")
        local = [a for a in by if a and a not in ELSEWHERE]
        owner = {u: places.area_of(key, local, s) for u, s in home.items()} if len(local) > 1 else {}
        jobs = []                                              # (地区, 台数の行, 候補の敷地)
        for a in local or [""]:
            e = by.get(a)
            if not e:
                continue
            banks = dict(e["banks"])
            if whole and a and (len(local) == 1 or max(h or 0 for h, _ in whole["banks"]) in
                                {v for u, s in home.items() if owner.get(u) == a for v in s[3]}):
                for pair, k in whole["banks"].items():         # 会社全体の一覧と地区の一覧の両方にある組は 1 回だけ
                    banks[pair] = max(k, banks.get(pair, 0))
            jobs.append((a, e, banks, {u: s for u, s in home.items() if not owner or owner[u] == a}))
        jobs += [(a, by[a], by[a]["banks"], None) for a in by if a in ELSEWHERE]
        for area, e, banks, got in jobs:
            top = max((h for h, _ in banks if h), default=0)
            if not got and (area in ELSEWHERE or not owner):   # 隣の会社の区域に建つ変電所(東京電力PG の新福島など)
                for near in ([ELSEWHERE[area]] if area in ELSEWHERE else []) + list(NEIGHBOUR.get(region, ())):
                    got = {u: s for u, s in spots.get((near, name), {}).items() if top in s[3]}
                    if got:
                        break
            if not got:
                stat["skipped_no_site"] += 1
                continue
            got = choose(key, area, banks, got)
            stat["matched_sites"] += bool(got)
            for (h, lo), k in banks.items() if got else ():
                uid = max(got, key=lambda u: (h in got[u][3], lo in got[u][3], len(got[u][3]), u))
                r = rows.setdefault(uid, {"uid": uid, "name": got[uid][2], "utility": e["utility"], "banks": {},
                                          "source_url": min((x for x in e["source"] if x), default=None)})
                if r["utility"] == e["utility"]:               # 境の変電所が 2 社の一覧にあれば、先に当たった社だけ
                    r["banks"][h, lo] = k
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for uid in sorted(rows):
            r = rows[uid]
            r["banks"] = [[h, lo, k] for (h, lo), k in sorted(r["banks"].items(), key=lambda x: (-(x[0][0] or 0), -x[0][1]))]
            f.write(json.dumps({k: v for k, v in r.items() if v is not None}, ensure_ascii=False, separators=(",", ":")) + "\n")
    return {"listed_sites": sum(map(len, published.values())), "rows": len(rows), **dict(sorted(stat.items()))}


def export_missing_levels(rows: list, path: Path) -> dict:
    """公表一覧にあって構造 DB に無い電圧階級(配電用の 6/22 kV など)と、その変圧器の組(構造 DB 用)。

    電圧の組だけを書く(台数・容量は書かない)。同名の別の変電所がある所は書かない。"""
    sites = []
    for r in rows:
        if not r["truth_level_missing"] or r["ambiguous_name"]:
            continue
        sites.append({"name": r["name"], "structure_sites": [r["site_id"], *r["aliases"]],
                      "pairs": [list(t) for t in r["truth_level_missing"]]})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "note": "各社の空容量・予想潮流一覧にあって、構造 DB の電圧階級に無い階級を含む変圧器の電圧の組。"
                "構造 DB に階級と変圧器(source=published)を足すためだけに使う(潮流モデルは読まない)。"
                "電圧の組だけで台数・容量は含まない。生成: scripts/score_transformer_topology.py --export-levels",
        "sites": sites}, ensure_ascii=False, indent=1) + "\n")
    return {"sites": len(sites), "pairs": sum(len(s["pairs"]) for s in sites)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--registry", type=Path, default=REGISTRY)
    ap.add_argument("--structures", type=Path, default=ROOT / "data/structures")
    ap.add_argument("--out", type=Path, default=ROOT / f"docs/reports/transformer_topology_{date.today().isoformat()}.json")
    ap.add_argument("--detail", type=Path, default=REGISTRY.parent / "topology_score_detail.json",
                    help="変電所ごとの詳細(非追跡の場所に書く)")
    ap.add_argument("--export-capacity", type=Path, default=None,
                    help="電圧の組ごとの容量の中央値を書き出す(介入 #50 の入力。config/transformer_capacity_by_pair.json)")
    ap.add_argument("--export-banks", type=Path, default=None,
                    help="変電所ごとの変圧器の台数を書き出す(介入 #92 の入力。data/reference/transformer_bank_counts.jsonl)")
    ap.add_argument("--canon", type=Path, default=ROOT / "docs/data/built/all.json", help="--export-banks が名前を照合する正典")
    ap.add_argument("--export-levels", type=Path, default=None,
                    help="構造 DB に無い電圧階級の組を書き出す(data/reference/published_missing_levels.json)")
    ap.add_argument("--export", type=Path, default=None,
                    help="公表の組で直す変電所を書き出す(介入 #49 の入力。data/reference/published_transformer_pairs.json)")
    a = ap.parse_args(argv)
    if not a.registry.exists():
        sys.exit(f"{a.registry} が無い(非公開。scripts/fetch_transformer_lists.py で作る)")
    meta = {}
    registry = load_registry(a.registry, meta)
    agg, rows = score(registry, a.structures)
    if a.export:
        agg["export"] = export_corrections(rows, meta, a.export)
    if a.export_capacity:
        agg["export_capacity"] = export_pair_capacity(a.registry, a.export_capacity)
    if a.export_banks:
        agg["export_banks"] = export_banks(a.registry, a.canon, a.export_banks)
    if a.export_levels:
        agg["export_levels"] = export_missing_levels(rows, a.export_levels)
    agg = {"generated": date.today().isoformat(), "registry_sites": len(registry),
           "note": "正解=各社の空容量・予想潮流一覧の変圧器の行。件数と割合だけ(値は非公開)", **agg}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(agg, ensure_ascii=False, indent=1) + "\n")
    a.detail.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(agg, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
