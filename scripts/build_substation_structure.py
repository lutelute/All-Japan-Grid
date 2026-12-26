"""変電所内部構造(node-breaker)の実証ビルダー — GridStitch P2 プロトタイプ.

オーナー方針(2026-07-02): 「線は基本変電所に入る。変電所で電圧階級・タップ・回線・
導体を接続する。そこから負荷に分配供給されるからである。」
本スクリプトはその第一歩として、1変電所の OSM 実データ(busbar/bay/本線の頂点共有)から
node-breaker 構造(SubstationSite / VoltageLevel / BusbarSection / Bay / Terminal /
TransformerSpec)を抽出し、JSON(第一級データ) + 検証図を出力する。

方針(嶺南で実証→スキーマ確定→機械化, オーナー 2026-06-15/2026-07-02):
  - OSM=正: 接続は頂点共有・ポリゴン内包の実証拠のみ。捏造禁止。
  - 全 Terminal に binding(根拠)・confidence・source を刻む。
  - 電圧無タグは 0 のまま保持(@u)。推測で nominal_kv を埋めない。
  - 変圧器は「存在と両端」だけを構造として主張(source=structural)。
    電気定数・タップは出典付きデータが入るまで空欄(合成値は潮流層の責務)。

Usage:
    PYTHONPATH=. .venv/bin/python scripts/build_substation_structure.py \
        --region kansai --name 嶺南変電所 [--out data/structures] [--fig /tmp]
"""
import argparse
import hashlib
import json
import os
from collections import defaultdict
from dataclasses import asdict

from scripts.substation_scope import _font, _segments, _vclasses, load
from src.model.substation_structure import (
    Bay,
    SwitchSpec,
    BusbarSection,
    SubstationSite,
    SubstationStructure,
    Terminal,
    TransformerSpec,
    VoltageLevel,
)
from src.powerflow.snapped_topology import _parse_circuits

_VPREC = 6            # 頂点キー精度(~0.1m) — 構内 snap≈0.1m(GRIDSTITCH_PLAN U2)
_PAD_DEG = 0.01       # 線収集の bbox パディング
_LEADIN_DEG = 0.006   # ポリゴン外の lead-in 許容(~0.6km ≒ fallback_endpoint_km)
_SITE_BUFFER_M = 25.0  # 母線・ベイを柵外で帰属させる幅(node-breaker 層と同じ。門型鉄構が柵の外に立つ)


def _vk(c):
    return (round(c[0], _VPREC), round(c[1], _VPREC))


def _geom_key(coords, name=""):
    """way の安定キー(正規化ジオメトリ SHA1 先頭12桁)。db 幾何キーと同思想。"""
    norm = json.dumps([[round(x, 6), round(y, 6)] for x, y in coords])
    return "g:" + hashlib.sha1((norm + "|" + (name or "")).encode()).hexdigest()[:12]


class _UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def _pick_site(subs, name):
    """名前完全一致優先で変電所 feature を1つ選ぶ。"""
    exact, partial = [], []
    for ft in subs["features"]:
        n = (ft.get("properties") or {}).get("name") or ""
        if n == name:
            exact.append(ft)
        elif name in n:
            partial.append(ft)
    cands = exact or partial
    if not cands:
        raise ValueError(f"変電所 '{name}' が見つかりません")
    if len(cands) > 1:
        print(f"[warn] '{name}' 候補 {len(cands)} 件 → 先頭を採用")
    return cands[0]


def prepare_ways(lines):
    """lines GeoJSON を一括前処理(セグメント単位・bbox付き)。

    地域一括生成で変電所ごとの全走査を避けるため、coords/props/kind/key/bbox を
    1回だけ計算する。単発呼び出しも同じ経路を通る(挙動の単一の正)。
    """
    out = []
    for ft in lines["features"]:
        g = ft.get("geometry") or {}
        p = ft.get("properties") or {}
        kind = p.get("line")
        if kind not in ("busbar", "bay"):
            kind = "main"
        for seg in _segments(g):
            xs = [c[0] for c in seg]
            ys = [c[1] for c in seg]
            out.append({"coords": seg, "props": p, "kind": kind,
                        "key": _geom_key(seg, p.get("name")),
                        "bbox": (min(xs), min(ys), max(xs), max(ys))})
    return out


def internal_way_owners(features, pways, buffer_m=_SITE_BUFFER_M):
    """構内の母線・ベイ way → 帰属する敷地(features の添字)。

    帰属は敷地の多角形で決める(node-breaker 層 ``src.stations.core.SiteLocator`` と同じ規則):
    way 全体が 1 つの敷地に収まれば ``covered``、厳密に入れ子の敷地では最内側
    (``innermost_nested``)、どの敷地にも収まらないときは多角形 1 つの ``buffer_m`` 以内に
    収まれば ``buffer``。それでも決まらない way は頂点ごとに見て、敷地(緩衝帯を含む)に入る
    頂点がすべて同じ 1 つの敷地なら ``partly_covered``(柵の外 30 m 余りの門型鉄構まで描かれた
    ベイ等。沖縄の西原変電所で 33 m)。2 つ以上の敷地にまたがるものと、点の変電所は帰属させない。

    2026-10-07 まで ``extract_structure`` は敷地の外接矩形 +0.01°(約 1 km)に触れる母線・
    ベイを全部その変電所のものにしていた。母線 2,530 本の 25%、ベイ 7,929 本の 23% が
    別の変電所と二重に数えられていた(All-EU-Grid の比較で発覚し、こちらで再現。
    docs/reports/station_node_breaker_adoption_2026-10-07.md)。

    同じ形の feature(地域内の重複描画)は 1 つの敷地として扱う。

    Returns:
        (owner, rep, stats): owner = way key → 代表 feature 添字、rep[i] = feature i の代表添字、
        stats = 帰属の根拠別の件数。
    """
    from shapely.geometry import LineString, Point, shape

    from src.stations.core import SiteLocator

    groups, reps, rep = {}, [], []
    for i, ft in enumerate(features):
        k = shape(ft["geometry"]).wkb
        if k not in groups:
            groups[k] = len(reps)
            reps.append(i)
        rep.append(reps[groups[k]])
    loc = SiteLocator([{"properties": {"osm_type": "way", "osm_id": j},
                        "geometry": shape(features[i]["geometry"])}
                       for j, i in enumerate(reps)], buffer_m)
    internal = [w for w in pways if w["kind"] in ("busbar", "bay")]
    located = loc.locate([LineString(w["coords"]) for w in internal]) if internal else []
    owner, stats = {}, defaultdict(int)
    for w, (gi, method, _cands) in zip(internal, located):
        if gi is None and method is None:
            vs = {r[0] if r[0] is not None else ("?", r[1])
                  for r in loc.locate([Point(c) for c in w["coords"]]) if r[1] is not None}
            if len(vs) == 1 and not isinstance(next(iter(vs)), tuple):
                gi, method = next(iter(vs)), "partly_covered"
            elif vs:
                method = "crossing_sites"
        stats[f"{w['kind']}:{method or 'outside'}"] += 1
        if gi is not None:
            owner[w["key"]] = reps[gi]
    return owner, rep, dict(sorted(stats.items()))


def owned_internal_ways(features, pways):
    """features の添字 → その敷地に帰属する母線・ベイの way key 集合と、根拠別の件数。"""
    owner, rep, stats = internal_way_owners(features, pways)
    by_rep = defaultdict(set)
    for k, o in owner.items():
        by_rep[o].add(k)
    return [by_rep.get(rep[i], set()) for i in range(len(features))], stats


def _collect_ways(pways, bbox):
    """前処理済み ways から bbox に触れるものを収集(way-bbox プレフィルタ)。"""
    x0, y0, x1, y1 = bbox
    out = []
    for w in pways:
        wx0, wy0, wx1, wy1 = w["bbox"]
        if wx1 < x0 or wx0 > x1 or wy1 < y0 or wy0 > y1:
            continue
        if any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in w["coords"]):
            out.append(w)
    return out


def _primary_kv(props):
    """way の主電圧クラス(kV int)。無タグは 0。"""
    cs = _vclasses(props.get("voltage"))
    return int(cs[0]) if cs else 0


def _components(ways, uf_key):
    """頂点共有 union-find → 成分ごとの way リスト。決定的順序。"""
    uf = _UF()
    vown = defaultdict(list)
    for w in ways:
        uf.find(w["key"])
        for c in w["coords"]:
            vown[uf_key(c)].append(w["key"])
    for keys in vown.values():
        for k2 in keys[1:]:
            uf.union(keys[0], k2)
    comp = defaultdict(list)
    bykey = {w["key"]: w for w in ways}
    for w in sorted(ways, key=lambda w: w["key"]):
        comp[uf.find(w["key"])].append(bykey[w["key"]])
    return [comp[r] for r in sorted(comp)]


def _outline_coords(geom):
    """幾何の外形座標列(Polygon/MultiPolygon/Point いずれも安全)。"""
    t = geom.geom_type
    if t == "Polygon":
        return list(geom.exterior.coords)
    if t == "MultiPolygon":
        return list(list(geom.geoms)[0].exterior.coords)
    return [(geom.centroid.x, geom.centroid.y)]   # Point 等


def build_structure(region, name, data_dir="data"):
    """1変電所の node-breaker 構造を OSM 実データから抽出する(単発用)。"""
    subs, lines = load(region, data_dir)
    ft = _pick_site(subs, name)
    pways = prepare_ways(lines)
    owned, _ = owned_internal_ways(subs["features"], pways)
    i = next(i for i, f in enumerate(subs["features"]) if f is ft)
    return extract_structure(region, ft, pways, owned=owned[i])


def extract_structure(region, ft, pways, owned=None, observed_by_site=None, published_by_site=None,
                      missing_levels_by_site=None, banks_by_uid=None, unlisted_by_uid=None):
    """変電所 feature 1件から node-breaker 構造を抽出する(一括生成の実体)。

    Args:
        region: 地域 id。
        ft: substations GeoJSON の feature。
        pways: :func:`prepare_ways` の結果(地域全体で共有)。
        owned: この敷地に帰属する母線・ベイの way key(:func:`internal_way_owners`)。
            None のときは旧来の外接矩形 +0.01° の全部(比較用。一括生成では渡すこと)。
        observed_by_site: 構造 DB の site_id → OSM で観測した変圧器の組(介入 #48、
            ``src.model.site_transformers.by_structure_site``)。あればその組を張り、残りの階級を
            梯子でつなぐ。None なら従来の梯子だけ。
        published_by_site: 構造 DB の site_id → 各社の公表一覧の変圧器の組(介入 #49)。あれば観測より先に張る。
        missing_levels_by_site: site_id → 公表一覧にあって、この変電所の階級に無い電圧を含む組。無い階級を
            VoltageLevel(kv_source="published")として足し、その組の変圧器も張る(配電用の 6/22 kV など)。
        banks_by_uid: 変電所の uid → (会社, [(上位, 下位, 台数)])。公表一覧の変圧器の台数(介入 #92、
            ``src.model.site_transformers.load_banks``)。組を先に張り、台数を書く。下位の級(6 kV など)が
            構造 DB に無ければ足す。上位の級が無い組は、同名の別の変電所の値かもしれないので使わない。
            一覧に載る変電所では、梯子と(一覧の組があるときは)観測の組を張らない。
        unlisted_by_uid: 変電所の uid → 一覧に行が無くても張る組(``src.model.site_transformers.load_unlisted_pairs``)。
    """
    from shapely.geometry import Point, shape

    from src.powerflow.snapped_topology import _feature_uid

    props = ft.get("properties") or {}
    poly = shape(ft["geometry"])
    cx, cy = poly.centroid.x, poly.centroid.y
    # ID は実名(props)から導出する。検索クエリ name を使うと同一変電所でも
    # 検索語ごとに別 site_id になり、第一級データの同一性が壊れる(検証で発覚)。
    canon_name = props.get("name") or ""
    site_id = f"{region}_site_{_geom_key([[cx, cy]], canon_name)[2:]}"
    site = SubstationSite(
        site_id=site_id, name=canon_name, region=region,
        operator=props.get("operator"), substation_type=props.get("substation"),
        uid=str(props.get("part_of") or _feature_uid(props, cy, cx)),
        osm_keys=[_geom_key(_outline_coords(poly), canon_name)],
        lat=round(cy, 6), lon=round(cx, 6))

    x0, y0, x1, y1 = poly.bounds
    ways = _collect_ways(pways, (x0 - _PAD_DEG, y0 - _PAD_DEG,
                                 x1 + _PAD_DEG, y1 + _PAD_DEG))
    busbars_w = [w for w in ways if w["kind"] == "busbar"
                 and (owned is None or w["key"] in owned)]
    bays_w = [w for w in ways if w["kind"] == "bay"
              and (owned is None or w["key"] in owned)]
    mains_w = [w for w in ways if w["kind"] == "main"]

    # --- VoltageLevel: ポリゴンタグ ∪ 構内線タグ ---
    kvs = {int(c) for c in _vclasses(props.get("voltage"))}
    for w in busbars_w + bays_w:
        kv = _primary_kv(w["props"])
        if kv:
            kvs.add(kv)
    vls = {}
    for kv in sorted(kvs, reverse=True):
        vls[kv] = VoltageLevel(vl_id=f"{site_id}@{kv}", site_id=site_id,
                               nominal_kv=float(kv), kv_source="tag")

    def _vl_u():
        """@u VoltageLevel の遅延生成(未推定の無印成分がある場合のみ)。"""
        if 0 not in vls:
            vls[0] = VoltageLevel(vl_id=f"{site_id}@u", site_id=site_id,
                                  nominal_kv=0.0, kv_source="unknown")
        return vls[0]

    def _vl_for(kv, source):
        """kv の VoltageLevel を返す(無ければ遅延生成)。kv=0 は @u。

        束縛された引込線のタグ電圧で VL を立てる = オーナー規則「電圧は接続先
        から辿って埋める」。線が実際にこの変電所へ束縛された事実が根拠なので
        kv_source に由来(line-tag 等)を刻む。
        """
        if not kv:
            return _vl_u()
        if kv not in vls:
            vls[kv] = VoltageLevel(vl_id=f"{site_id}@{kv}", site_id=site_id,
                                   nominal_kv=float(kv), kv_source=source)
        return vls[kv]

    # 隣接電圧証拠: bay/本線の頂点 → (kv, kind)
    adj_kv = defaultdict(set)
    for w in bays_w + mains_w:
        kv = _primary_kv(w["props"])
        if not kv:
            continue
        for c in w["coords"]:
            adj_kv[_vk(c)].add((kv, w["kind"]))

    # --- BusbarSection: 電圧クラス別に頂点共有成分化 ---
    # 無印(@u)成分は隣接 bay/本線の電圧から導出を試みる(オーナー規則:
    # 「電圧は接続先から辿って埋める=推測でなく接続」)。支配クラス(2/3以上)
    # があれば該当 VL に所属させ kv_inferred/kv_evidence に証拠を刻む。
    structure = SubstationStructure(site=site, voltage_levels=[])
    bb_of_vertex = {}
    by_kv = defaultdict(list)
    for w in busbars_w:
        by_kv[_primary_kv(w["props"])].append(w)
    bb_seq = defaultdict(int)
    for kv in sorted(by_kv, reverse=True):
        for comp in _components(by_kv[kv], _vk):
            inferred = evidence = None
            vkv = kv
            if kv == 0:
                seen = defaultdict(int)
                for w in comp:
                    for c in w["coords"]:
                        for akv, kind in adj_kv.get(_vk(c), ()):
                            seen[(akv, kind)] += 1
                total = sum(seen.values())
                if total:
                    evidence = ",".join(f"{kind}:{akv}x{n}" for (akv, kind), n
                                        in sorted(seen.items(), key=lambda x: -x[1]))
                    best_kv = max({a for a, _ in seen},
                                  key=lambda a: sum(n for (ak, _), n
                                                    in seen.items() if ak == a))
                    share = sum(n for (ak, _), n in seen.items()
                                if ak == best_kv) / total
                    if share >= 2 / 3:
                        inferred, vkv = float(best_kv), best_kv
            vl = vls.get(vkv) if vkv else None
            if vl is None:
                vl = _vl_u()
            bb_seq[vl.vl_id] += 1
            bb = BusbarSection(busbar_id=f"{vl.vl_id}/bb{bb_seq[vl.vl_id]}",
                               vl_id=vl.vl_id,
                               osm_way_keys=[w["key"] for w in comp],
                               kv_inferred=inferred, kv_evidence=evidence)
            structure.busbars.append(bb)
            for w in comp:
                for c in w["coords"]:
                    bb_of_vertex[_vk(c)] = bb.busbar_id

    # --- Bay: 電圧クラス別成分化 + 触れる母線を記録 ---
    bay_of_vertex = {}
    by_kv_bay = defaultdict(list)
    for w in bays_w:
        by_kv_bay[_primary_kv(w["props"])].append(w)
    for kv in sorted(by_kv_bay, reverse=True):
        vl = _vl_for(kv, "tag")
        for i, comp in enumerate(_components(by_kv_bay[kv], _vk), 1):
            touched = sorted({bb_of_vertex[_vk(c)] for w in comp
                              for c in w["coords"] if _vk(c) in bb_of_vertex})
            bay = Bay(bay_id=f"{vl.vl_id}/bay{i}", vl_id=vl.vl_id,
                      osm_way_keys=[w["key"] for w in comp], busbar_ids=touched)
            structure.bays.append(bay)
            for w in comp:
                for c in w["coords"]:
                    bay_of_vertex.setdefault(_vk(c), bay.bay_id)

    # --- Terminal: 本線端点の束縛(証拠の強い順) ---
    tno = 0
    for w in sorted(mains_w, key=lambda w: w["key"]):
        p = w["props"]
        kv = _primary_kv(p)
        par, par_src = _parse_circuits(p)
        for endc in (w["coords"][0], w["coords"][-1]):
            key = _vk(endc)
            pt = Point(endc[0], endc[1])
            if key in bay_of_vertex:
                attach_kind, attach_id = "bay", bay_of_vertex[key]
                binding, conf = "vertex-shared", 1.0
            elif key in bb_of_vertex:
                attach_kind, attach_id = "busbar", bb_of_vertex[key]
                binding, conf = "vertex-shared", 1.0
            elif poly.covers(pt):
                vl = _vl_for(kv, "line-tag")
                attach_kind, attach_id = "voltage_level", vl.vl_id
                binding, conf = "polygon", 0.9
            elif poly.distance(pt) <= _LEADIN_DEG:
                vl = _vl_for(kv, "line-tag")
                attach_kind, attach_id = "voltage_level", vl.vl_id
                binding, conf = "leadin", 0.7
            else:
                continue
            tno += 1
            vl_id = (attach_id.split("/")[0] if attach_kind != "voltage_level"
                     else attach_id)
            structure.terminals.append(Terminal(
                terminal_id=f"{site_id}/t{tno}", site_id=site_id, vl_id=vl_id,
                attach_kind=attach_kind, attach_id=attach_id,
                line_key=w["key"], line_name=p.get("name"),
                circuit_ref=p.get("ref"), par=par,
                par_source=par_src, binding=binding, confidence=conf))

    # --- TransformerSpec: 既知電圧クラスのラダー隣接対(structural) ---
    # 介入 #48: OSM に巻線電圧つきの実機が描かれた変電所では、観測した組を先に張り、
    # 観測が届かない階級だけ梯子でつなぐ(source="osm-observed" / "structural")。
    # 介入 #49: 各社の公表一覧の組があれば、観測より先にそれを張る(source="published")。
    # 公表一覧にあって構造 DB に無い階級(配電用の 6/22 kV など)は、階級ごと足して同じく公表の組で張る。
    missing = (missing_levels_by_site or {}).get(site_id) or []
    for pr in missing:
        for kv in pr:
            kv = int(kv)
            if kv > 0 and kv not in vls:
                vls[kv] = VoltageLevel(vl_id=f"{site_id}@{kv}", site_id=site_id,
                                       nominal_kv=float(kv), kv_source="published")
    units = {}
    if banks_by_uid and site.uid in banks_by_uid:
        from src.model.site_transformers import resolve_banks
        rows = banks_by_uid[site.uid][1]
        units = resolve_banks(rows, [kv for kv in vls if kv > 0] + [lv for _, lv, _ in rows])
        units = {(h, l): n for (h, l), n in units.items() if h in vls or any(h == low for _, low in units)}
        for _, lv in units:
            if lv not in vls:
                vls[lv] = VoltageLevel(vl_id=f"{site_id}@{lv}", site_id=site_id,
                                       nominal_kv=float(lv), kv_source="published")
    ladder = sorted((kv for kv in vls if kv > 0), reverse=True)
    published = list(units) + list((published_by_site or {}).get(site_id) or []) + list(missing)
    observed = (observed_by_site or {}).get(site_id)
    # 会社の一覧に載る変電所は、一覧の組と、一覧に行が欠けていると分かる組だけ。梯子で足さない(介入 #92 の追補。潮流の網と同じ)
    listed = bool(banks_by_uid) and site.uid in banks_by_uid
    if listed and published:
        observed = None
    unlisted = (unlisted_by_uid or {}).get(site.uid, []) if listed else []
    if published or observed or listed:
        from src.model.site_transformers import link_levels
        groups = [(g, src) for g, src in ((published, "published"), (observed or [], "osm"), (unlisted, "inferred")) if g]
        links = [(int(h), int(l), src) for h, l, src in link_levels(ladder, groups=groups, ladder=not listed)]
    else:
        links = [(hv, lv, "ladder") for hv, lv in zip(ladder, ladder[1:])]
    spec_source = {"osm": "osm-observed", "published": "published", "inferred": "inferred", "ladder": "structural"}
    for i, (hv, lv, src) in enumerate(links, 1):
        structure.transformers.append(TransformerSpec(
            trafo_id=f"{site_id}/tr{i}", site_id=site_id,
            hv_vl_id=vls[hv].vl_id, lv_vl_id=vls[lv].vl_id,
            n_parallel=units.get((hv, lv), 1), units_known=(hv, lv) in units,
            units_source="published" if (hv, lv) in units else None,
            source=spec_source[src]))

    # --- SwitchSpec: ベイから開閉点を導出(オーナー指示 2026-08-28
    # 「開閉器などで経路を選択できるようにしたい」) ---
    # OSM に breaker タグは通常無い。ここで主張するのは「このベイはどの母線区間と
    # どの回線の間にあり、運用上そこが開閉点になりうる」という位置づけだけで、
    # source="inferred-bay" として観測でないことを明示する。
    _bay_terms = defaultdict(list)
    for t in structure.terminals:
        if t.attach_kind == "bay":
            _bay_terms[t.attach_id].append(t)
    _trafo_vls = {tr.hv_vl_id for tr in structure.transformers} | \
                 {tr.lv_vl_id for tr in structure.transformers}
    _sw_n = defaultdict(int)
    for bay in structure.bays:
        bbs = sorted(set(bay.busbar_ids))
        terms = _bay_terms.get(bay.bay_id, [])
        if len(bbs) >= 2:
            kind, nopen = "coupler", True      # 母線連絡は常時開の運用が多い
        elif terms:
            kind, nopen = "feeder", False      # 回線引出は平常時投入
        elif bay.vl_id in _trafo_vls:
            kind, nopen = "trafo", False       # 変圧器引出
        else:
            continue                            # 端子も母線も無いベイは開閉点と見ない
        _sw_n[bay.vl_id] += 1
        structure.switches.append(SwitchSpec(
            switch_id=f"{bay.vl_id}/sw{_sw_n[bay.vl_id]}", vl_id=bay.vl_id,
            kind=kind, bay_id=bay.bay_id, busbar_ids=bbs,
            line_keys=sorted({t.line_key for t in terms if t.line_key}),
            normal_open=nopen, source="inferred-bay"))

    # --- 推定母線(inferred-topology, issue #49 設計 2026-08-27) ---
    # 母線wayゼロのVLに強束縛端子(vertex/polygon)が2本以上ある場合、内部共通母線の
    # 存在は電気的に必然。osm_way_keys=[] + kv_evidence で「推定」と明記(捏造ゼロ:
    # 存在のみ主張・幾何も端子束縛も主張しない)。GIS/屋内型・Point型の受け皿
    _vl_has_bb = {b.vl_id for b in structure.busbars}
    _strong = defaultdict(int)
    for t in structure.terminals:
        if t.binding in ("vertex-shared", "polygon"):
            _strong[t.vl_id] += 1
    for _vl_id in sorted(_strong):
        if _vl_id in _vl_has_bb or _strong[_vl_id] < 2:
            continue
        structure.busbars.append(BusbarSection(
            busbar_id=f"{_vl_id}/bb-inferred", vl_id=_vl_id,
            osm_way_keys=[], name="(inferred)",
            kv_evidence=f"inferred-topology: strong-bound terminals x{_strong[_vl_id]}"))

    # VoltageLevel の確定は全段階の後(bay/terminal が @u を遅延生成しうるため。
    # busbar 直後に確定すると terminals の vl_id が dangling になる)。
    structure.voltage_levels = [vls[k] for k in sorted(vls, reverse=True)]
    return structure, ways, poly


# ---------------------------------------------------------------- 検証図


_TOWER_CACHE = {}


def _load_towers(region):
    """鉄塔(power=tower)を粗グリッド索引で返す。構内図に鉄塔の印を描くときだけ使う(構造 DB の中身には効かない)。

    研究室の NAS の 20261105 の抽出(環境変数 AJG_OSM_RAW_TOWERS、src.topology.osm_routes.default_raw_dir、全国 1 ファイル)を読む。
    取得データは Mac に置かない決まりなので Mac の data/osm_raw_towers/ は読まない。全国を 1 回読んで地域で
    使い回す(region は互換のための引数)。無ければ空(印を描かないだけ)。"""
    if "all" in _TOWER_CACHE:
        return _TOWER_CACHE["all"]
    import glob
    from collections import defaultdict as _dd
    from src.topology.osm_routes import default_raw_dir
    grid = _dd(list)
    raw = default_raw_dir()
    for fp in (glob.glob(os.path.join(raw, "tw_*_t*.json")) if raw else []):
        try:
            for el in json.load(open(fp)).get("elements", []):
                if el.get("type", "node") != "node" or (el.get("tags") or {}).get("power") != "tower":
                    continue
                la, lo = el.get("lat"), el.get("lon")
                if la is None:
                    continue
                grid[(round(la, 2), round(lo, 2))].append((lo, la))
        except Exception:   # noqa: BLE001
            continue
    _TOWER_CACHE["all"] = grid
    return grid


def _towers_in(region, x0, y0, x1, y1):
    grid = _load_towers(region)
    out = []
    la0, la1 = round(y0, 2) - 0.01, round(y1, 2) + 0.01
    lo0, lo1 = round(x0, 2) - 0.01, round(x1, 2) + 0.01
    la = la0
    while la <= la1 + 1e-9:
        lo = lo0
        while lo <= lo1 + 1e-9:
            for pt in grid.get((round(la, 2), round(lo, 2)), []):
                if x0 <= pt[0] <= x1 and y0 <= pt[1] <= y1:
                    out.append(pt)
            lo = round(lo + 0.01, 2)
        la = round(la + 0.01, 2)
    return out


def _gsi_underlay(ax, x0, y0, x1, y1,
                  cache_dir="data/cache/gsi_tiles", max_tiles=196):
    """GeoPane 下敷きの地理院シームレスフォト(全国最新写真)。

    座標は (lon,lat)。タイルはキャッシュ(data/cache/gsi_tiles)し、取得失敗は
    静かにスキップ(オフラインでも図は成立)。出典表記は呼び出し側で入れる。
    z はサイト bbox から自動(タイル数が max_tiles 以下になる最大ズーム)。
    サイトスケールではメルカトル歪みは軽微(検証図用途)。
    """
    import math
    import time
    import urllib.request

    from PIL import Image

    if os.environ.get("SUBSLD_NO_SAT"):     # バッチの白背景モード
        return False

    def ll2t(lat, lon, z):
        n = 2 ** z
        xt = (lon + 180.0) / 360.0 * n
        yt = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
        return xt, yt

    def t2lon(xt, z):
        return xt / 2 ** z * 360.0 - 180.0

    def t2lat(yt, z):
        return math.degrees(math.atan(math.sinh(
            math.pi * (1 - 2 * yt / 2 ** z))))

    for z in range(18, 13, -1):
        xa, yb = ll2t(y1, x0, z)     # 北西
        xb, ya = ll2t(y0, x1, z)     # 南東
        tx0, tx1 = int(xa), int(xb)
        ty0, ty1 = int(yb), int(ya)
        if (tx1 - tx0 + 1) * (ty1 - ty0 + 1) <= max_tiles:
            break
    os.makedirs(cache_dir, exist_ok=True)
    W = (tx1 - tx0 + 1) * 256
    H = (ty1 - ty0 + 1) * 256
    mosaic = Image.new("RGB", (W, H), (245, 245, 245))
    got = 0
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            fp = os.path.join(cache_dir, f"{z}_{tx}_{ty}.jpg")
            if not os.path.exists(fp):
                url = ("https://cyberjapandata.gsi.go.jp/xyz/"
                       f"seamlessphoto/{z}/{tx}/{ty}.jpg")
                try:
                    urllib.request.urlretrieve(url, fp)
                    time.sleep(0.02)          # タイルサーバへの礼儀
                except Exception:   # noqa: BLE001 — オフライン/欠タイルは白のまま
                    continue
            try:
                mosaic.paste(Image.open(fp), ((tx - tx0) * 256,
                                              (ty - ty0) * 256))
                got += 1
            except Exception:       # noqa: BLE001
                continue
    if not got:
        return False
    ext = (t2lon(tx0, z), t2lon(tx1 + 1, z),
           t2lat(ty1 + 1, z), t2lat(ty0, z))
    ax.imshow(mosaic, extent=ext, zorder=0, alpha=0.9)
    return True


def render_figure(structure, ways, poly, out_png, conns_by_key=None,
                  site_kvmax=None, name_kvmax=None):
    """SubSLD(変電所単線結線ビュー) — 実証ペア図(オーナー命名 2026-08-26)。

    左=GeoPane: 構内幾何(敷地ポリゴン・母線・ベイ・端子根拠マーカー)
    右=SLDPane: 単線結線図(沖電式) — 母線=太い水平線・線=刺さる縦ストローク
      (平行ストローク本数=回線数par・破線=leadin根拠・導体数=wiresタグ注記)・
      変圧器=母線間の⧉。データは構造DB(node-breaker)+OSM線タグのみ(捏造ゼロ)。
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _font()

    n_vl = max(len(structure.voltage_levels), 1)
    fig = plt.figure(figsize=(24, max(10.5, 3.2 * n_vl + 3)))
    gs = fig.add_gridspec(1, 2, width_ratios=[1.0, 1.45], wspace=0.06)
    ax1 = fig.add_subplot(gs[0])
    ax2 = fig.add_subplot(gs[1])
    _VC = {500: "#d62728", 275: "#ff7f0e", 220: "#e377c2", 187: "#bcbd22",
           154: "#9467bd", 110: "#1f77b4", 77: "#2ca02c", 66: "#17becf",
           0: "#999999"}

    # --- 左: 構内幾何 ---
    if poly.geom_type == "MultiPolygon":
        rings = [list(g.exterior.coords) for g in poly.geoms]
    elif poly.geom_type == "Polygon":
        rings = [list(poly.exterior.coords)]
    else:                       # Point 変電所は敷地輪郭なし=マーカーのみ
        rings = []
        ax1.plot(poly.centroid.x, poly.centroid.y, "*", color="#4444aa",
                 ms=14, zorder=5)
    x0, y0, x1, y1 = poly.bounds
    sat = _gsi_underlay(ax1, x0 - 0.002, y0 - 0.002, x1 + 0.002, y1 + 0.002)
    for r in rings:
        ax1.plot([c[0] for c in r], [c[1] for c in r],
                 color="#ffd54f" if sat else "#4444aa",
                 lw=1.6, alpha=0.9, zorder=2)
    bykey = {w["key"]: w for w in ways}
    for bb in structure.busbars:
        kv = int(next(vl.nominal_kv for vl in structure.voltage_levels
                      if vl.vl_id == bb.vl_id))
        for k in bb.osm_way_keys:
            cs = bykey[k]["coords"]
            ax1.plot([c[0] for c in cs], [c[1] for c in cs],
                     color=_VC.get(kv, "#999"), lw=3.5, zorder=4)
    for bay in structure.bays:
        kv = int(next(vl.nominal_kv for vl in structure.voltage_levels
                      if vl.vl_id == bay.vl_id))
        for k in bay.osm_way_keys:
            cs = bykey[k]["coords"]
            ax1.plot([c[0] for c in cs], [c[1] for c in cs],
                     color=_VC.get(kv, "#999"), lw=1.2, ls="--", zorder=3)
    seen_lines = set()
    from scripts.substation_scope import _vclasses
    for t in structure.terminals:
        if t.line_key in bykey and t.line_key not in seen_lines:
            seen_lines.add(t.line_key)
            w = bykey[t.line_key]
            cs = w["coords"]
            vcs = _vclasses((w["props"] or {}).get("voltage"))
            lkv = int(vcs[0]) if vcs else 0
            lcol = _VC.get(lkv, "#e8e8e8" if sat else "#333")
            ax1.plot([c[0] for c in cs], [c[1] for c in cs], color=lcol,
                     lw=1.5 if lkv else 1.0, alpha=0.85, zorder=2)
    mk = {"vertex-shared": ("o", "#d62728"), "polygon": ("s", "#1f77b4"),
          "leadin": ("^", "#ff7f0e")}
    for t in structure.terminals:
        if t.line_key not in bykey:
            continue
        cs = bykey[t.line_key]["coords"]
        for endc in (cs[0], cs[-1]):
            m, col = mk[t.binding]
            ax1.plot(endc[0], endc[1], m, color=col, ms=5, zorder=6)
    ax1.set_xlim(x0 - 0.002, x1 + 0.002)
    ax1.set_ylim(y0 - 0.002, y1 + 0.002)
    ax1.set_title(f"{structure.site.name} 構内幾何(太=母線/破線=ベイ/●=vertex ■=polygon ▲=leadin)",
                  fontsize=11)
    ax1.set_aspect("equal")
    # ① 鉄塔マーカー(OSM power=tower・視認補助)
    tws = _towers_in(structure.site.region, x0 - 0.002, y0 - 0.002,
                     x1 + 0.002, y1 + 0.002)
    if tws:
        ax1.plot([t[0] for t in tws], [t[1] for t in tws], "^",
                 ms=4.5, mfc="none", mec="#ffee58" if sat else "#8860d0",
                 mew=1.1, zorder=5, ls="none")
    # ④ ズームインセット: 母線クラスタが敷地に対して小さい大規模所のみ
    core_ws = [bykey[k]["coords"] for bb in structure.busbars
               for k in bb.osm_way_keys if k in bykey]
    if core_ws:
        cxs = [c[0] for w in core_ws for c in w]
        cys = [c[1] for w in core_ws for c in w]
        cw, fw = max(cxs) - min(cxs), (x1 - x0) + 0.004
        if cw > 0 and cw < 0.30 * fw:
            pad = cw * 0.35 + 0.0002
            ix0, ix1 = min(cxs) - pad, max(cxs) + pad
            iy0, iy1 = min(cys) - pad, max(cys) + pad
            axi = ax1.inset_axes([0.66, 0.66, 0.335, 0.335])
            _gsi_underlay(axi, ix0, iy0, ix1, iy1)
            for bb in structure.busbars:
                kv = int(next(vl.nominal_kv for vl in structure.voltage_levels
                              if vl.vl_id == bb.vl_id))
                for k in bb.osm_way_keys:
                    cs = bykey[k]["coords"]
                    axi.plot([c[0] for c in cs], [c[1] for c in cs],
                             color=_VC.get(kv, "#999"), lw=2.6, zorder=4)
            for bay in structure.bays:
                kv = int(next(vl.nominal_kv for vl in structure.voltage_levels
                              if vl.vl_id == bay.vl_id))
                for k in bay.osm_way_keys:
                    cs = bykey[k]["coords"]
                    axi.plot([c[0] for c in cs], [c[1] for c in cs],
                             color=_VC.get(kv, "#999"), lw=1.0, ls="--",
                             zorder=3)
            axi.set_xlim(ix0, ix1)
            axi.set_ylim(iy0, iy1)
            axi.set_xticks([])
            axi.set_yticks([])
            axi.set_aspect("equal")
            for sp in axi.spines.values():
                sp.set_color("#ffd54f")
                sp.set_linewidth(1.6)
            ax1.indicate_inset_zoom(axi, edgecolor="#ffd54f", lw=1.2)
    if sat:
        ax1.text(0.995, 0.008, "出典: 地理院タイル(全国最新写真)",
                 transform=ax1.transAxes, ha="right", va="bottom",
                 fontsize=7, color="#fff",
                 bbox=dict(fc="#0008", ec="none", pad=1.5))

    # --- 右: SLDPane v3(オーナーFB 2026-08-26「入/出・構内接続・変換とスルーを
    # 見せる」): 上スタブ=流入(対向が上位電圧 or 自所トップ階級)・下スタブ=流出
    # (対向が同位=配下, 推定)・灰=対向不明。線は実際の母線セクションに接着。
    # バスタイ(bay跨ぎ)=BT・変圧器=⧉(バンク数注記)・トランス無し階級=スルー明示 ---
    from scripts.build_substation_properties import _parse_wires
    conns_by_key = conns_by_key or {}
    site_kvmax = site_kvmax or {}
    name_kvmax = name_kvmax or {}
    props_of = {w["key"]: w["props"] for w in ways}
    lv_order = sorted(structure.voltage_levels, key=lambda v: -v.nominal_kv)
    top_kv = lv_order[0].nominal_kv if lv_order else 0
    ROW, STUB = 7.4, 1.0
    ypos = {vl.vl_id: -i * ROW for i, vl in enumerate(lv_order)}
    tr_vls = {tr.hv_vl_id for tr in structure.transformers} | {
        tr.lv_vl_id for tr in structure.transformers}
    # 線グループ(名前単位): 接着セクション・方向(in/out/不明)を集約
    groups_of = {}
    for vl in lv_order:
        terms = [t for t in structure.terminals if t.vl_id == vl.vl_id]
        bb_of_bay = {b.bay_id: (b.busbar_ids[0] if b.busbar_ids else None)
                     for b in structure.bays}
        groups = {}
        for t in terms:
            g = groups.setdefault(t.line_name or t.line_key or "?", {
                "par": 1, "bindings": set(), "keys": set(), "bb": None})
            g["par"] = max(g["par"], t.par or 1)
            g["bindings"].add(t.binding)
            if t.line_key:
                g["keys"].add(t.line_key)
            bb = (t.attach_id if t.attach_kind == "busbar"
                  else bb_of_bay.get(t.attach_id)
                  if t.attach_kind == "bay" else None)
            if bb and not g["bb"]:
                g["bb"] = bb
        for nm, g in groups.items():
            far_kvs = []
            _my = structure.site.site_id.split("site_")[-1]   # 幾何ハッシュ
            for k in g["keys"]:
                for c in conns_by_key.get(k, []):
                    for far in (c["from_site"], c["to_site"]):
                        if far.split("site_")[-1] == _my:
                            continue          # 自サイト(別region別名含む)
                        if far in site_kvmax:
                            far_kvs.append(site_kvmax[far])
            if not far_kvs:
                # name-evidence フォールバック: 「A~B線」「X線」から対向サイト名
                # を引く(binding語彙の name-evidence と同思想・推定)
                import unicodedata as _ud
                base = _ud.normalize("NFKC", nm).replace(" ", "")
                base = base[:-1] if base.endswith("線") else base
                mynm = _ud.normalize("NFKC",
                                     structure.site.name or "").replace(" ", "")
                import re as _re
                for part in _re.split(r"[~/・]", base):
                    part = part.strip()
                    part = part[:-1] if part.endswith("線") else part
                    part = part.replace("変電所", "").replace("開閉所", "")
                    if not part or part in mynm:
                        continue
                    for suf in ("変電所", "開閉所", ""):
                        kvm = name_kvmax.get(part + suf)
                        if kvm:
                            far_kvs.append(kvm)
                            break
            if not far_kvs:
                g["dir"] = "unknown"
            elif max(far_kvs) > vl.nominal_kv + 1e-6:
                g["dir"] = "in"          # 対向に上位電圧階級=上流側(推定)
            elif abs(vl.nominal_kv - top_kv) < 1e-6:
                g["dir"] = "in"          # 自所トップ階級の同位対向=系統側(推定)
            else:
                g["dir"] = "out"         # 同位対向=配下へ(推定)
        groups_of[vl.vl_id] = sorted(groups.items())
    MAXS = 26
    n_tr = len(structure.transformers)
    max_slots = max((min(len(g), MAXS) for g in groups_of.values()),
                    default=1)
    W = max(9.0, 0.72 * max_slots)
    trx0 = W + 1.2
    for vl in lv_order:
        y = ypos[vl.vl_id]
        kv = int(vl.nominal_kv)
        col = _VC.get(kv, "#999")
        bbs = [b for b in structure.busbars if b.vl_id == vl.vl_id]
        real_bbs = [b for b in bbs if b.osm_way_keys]
        bb_inferred = not real_bbs           # 実way母線なし→破線「推定」(issue #49)
        bbs = real_bbs or bbs[:1]
        groups = groups_of[vl.vl_id][:MAXS]
        total_par = sum(g["par"] for _, g in groups_of[vl.vl_id])
        label = f"{kv}kV" if kv else "無印(@u)"
        ax2.text(-0.5, y + 0.12, label, ha="right", va="center",
                 fontsize=16, color=col, fontweight="bold")
        sub = (f"母線×{'推定' if bb_inferred else len(bbs)}"
               f"・{len(groups_of[vl.vl_id])}線・{total_par}回線")
        if vl.vl_id not in tr_vls and n_tr:
            sub += "\nスルー(変圧器なし)"
        elif not n_tr:
            sub += "\nスルー/開閉(全体に変圧器なし)"
        ax2.text(-0.5, y - 0.55, sub, ha="right", va="top",
                 fontsize=8.5, color=col)
        # 母線セクション(実セクション位置に接着するため span を記録)
        nb = max(len(bbs), 1)
        span = {}
        for i in range(nb):
            xa = W * i / nb + (0.22 if i else 0.0)
            xb = W * (i + 1) / nb
            bid = bbs[i].busbar_id if i < len(bbs) else None
            span[bid] = (xa, xb)
            ax2.plot([xa, xb], [y, y], color=col, lw=3.5 if bb_inferred else 4.5,
                     zorder=3, solid_capstyle="butt",
                     ls=(0, (7, 4)) if bb_inferred else "-",
                     alpha=0.8 if bb_inferred else 1.0)
        if n_tr:
            ax2.plot([W, trx0 + 0.9 * n_tr], [y, y], color=col, lw=1.1,
                     alpha=0.55, zorder=2)
        # バスタイ(2セクション以上に触れる bay)= 母線下の BT ブリッジ
        for b in structure.bays:
            if b.vl_id == vl.vl_id and len(set(b.busbar_ids)) >= 2:
                ids = [x for x in b.busbar_ids if x in span]
                if len(ids) >= 2:
                    xm = [sum(span[x]) / 2 for x in ids[:2]]
                    ax2.plot(xm, [y - 0.42, y - 0.42], color=col, lw=1.3)
                    for xx in xm:
                        ax2.plot([xx, xx], [y, y - 0.42], color=col, lw=1.3)
                    ax2.text(sum(xm) / 2, y - 0.52, "BT", ha="center",
                             va="top", fontsize=6.5, color=col)
        # セクションごとにスロットを配る(接着先不明は全幅)
        by_bb = {}
        for nm, g in groups:
            by_bb.setdefault(g["bb"], []).append((nm, g))
        for bb_id, gs in by_bb.items():
            xa, xb = span.get(bb_id, (0.0, W))
            for si, (nm, g) in enumerate(gs):
                x = xa + (xb - xa) * (si + 0.5) / len(gs)
                tier = 0.95 * (si % 2)          # 段違い配置でラベル衝突回避
                par = min(g["par"], 4)
                up = g["dir"] != "out"
                gray = g["dir"] == "unknown"
                scol = "#999" if gray else col
                sgn = 1 if up else -1
                dashed = g["bindings"] <= {"leadin"}
                for pp in range(par):
                    dx = (pp - (par - 1) / 2) * 0.09
                    ax2.plot([x + dx, x + dx], [y, y + sgn * STUB],
                             color=scol, lw=1.4,
                             ls=(0, (2.5, 2)) if dashed else "-", zorder=2)
                if g["dir"] in ("in", "out"):   # ② 流向矢印(推定)
                    ax2.plot([x], [y + sgn * STUB * 0.55], marker="v",
                             ms=4.5, color=scol, zorder=3, ls="none")
                if tier:                        # 上段ラベルへのリーダー線
                    ax2.plot([x, x], [y + sgn * STUB,
                                      y + sgn * (STUB + tier)],
                             color=scol, lw=0.6, alpha=0.5, zorder=1)
                wmax = max((_parse_wires(props_of.get(k) or {}) or 0
                            for k in g["keys"]), default=0)
                note = []
                if g["par"] > 1:
                    note.append(f"{g['par']}回線")
                if wmax > 1:
                    note.append(f"{wmax}導体")
                nm_s = nm if len(nm) <= 15 else nm[:14] + "…"
                if up:
                    ax2.text(x, y + STUB + tier + 0.12, nm_s, rotation=60,
                             ha="left", va="bottom", fontsize=7.6,
                             color="#666" if gray else "#111",
                             rotation_mode="anchor")
                    if note:
                        ax2.text(x + 0.30, y + STUB + tier + 0.02,
                                 "・".join(note), rotation=60, ha="left",
                                 va="top", fontsize=6.8, color=scol,
                                 rotation_mode="anchor")
                else:
                    ax2.text(x, y - STUB - tier - 0.12, nm_s, rotation=60,
                             ha="right", va="top", fontsize=7.6,
                             color="#111", rotation_mode="anchor")
                    if note:
                        ax2.text(x + 0.30, y - STUB - tier - 0.02,
                                 "・".join(note), rotation=60, ha="right",
                                 va="bottom", fontsize=6.8, color=scol,
                                 rotation_mode="anchor")
        if len(groups_of[vl.vl_id]) > MAXS:
            ax2.text(W + 0.15, y + 0.5, f"+{len(groups_of[vl.vl_id]) - MAXS}線",
                     fontsize=8, color="#666")
    # 変圧器: hv母線→lv母線 + ⧉ + 接続ドット + バンク数
    for ti, tr in enumerate(structure.transformers):
        x = trx0 + 0.9 * ti
        ya, yb = ypos[tr.hv_vl_id], ypos[tr.lv_vl_id]
        ax2.plot([x, x], [ya, yb], color="#444", lw=1.6, zorder=4)
        for yy in (ya, yb):
            ax2.plot([x], [yy], "o", color="#444", ms=5, zorder=6)
        ym = (ya + yb) / 2
        r = 0.34
        ax2.add_patch(plt.Circle((x, ym + r * 0.62), r, fill=False,
                                 color="#444", lw=1.6, zorder=5))
        ax2.add_patch(plt.Circle((x, ym - r * 0.62), r, fill=False,
                                 color="#444", lw=1.6, zorder=5))
        lab = tr.trafo_id.split("/")[-1]
        if (tr.n_parallel or 1) > 1:
            lab += f" ×{tr.n_parallel}"
        if getattr(tr, "sn_mva", None):
            lab += f"\n{tr.sn_mva:g}MVA"
        if getattr(tr, "tap_min", None) is not None and \
                getattr(tr, "tap_max", None) is not None:
            lab += f"\ntap{tr.tap_min:g}〜{tr.tap_max:g}"
        ax2.text(x + 0.42, ym, lab, fontsize=8, color="#444", va="center")
    if not ypos:                # 無タグ・孤立(VL ゼロ)でも空図で成立させる
        ax2.text(5.0, -1.5, "電圧階級なし(voltage 無タグ・構内線/引込なし)",
                 ha="center", fontsize=11, color="#888")
    ax2.set_xlim(-3.6, (trx0 + 0.9 * max(n_tr, 1)) + 1.2)
    ax2.set_ylim(min(ypos.values(), default=-ROW) - STUB - 3.6,
                 STUB + 3.4)
    ax2.axis("off")
    s = structure.summary()
    ax2.set_title(
        f"SLDPane 単線結線図 — VL{len(structure.voltage_levels)}・母線{s['n_busbars']}・"
        f"ベイ{s['n_bays']}・端子{s['n_terminals']}・変圧器{s['n_transformers']}(structural)",
        fontsize=10, color="#555", loc="left")
    fig.suptitle(f"{structure.site.name} 実証ペア図 SubSLD (OSM=正・全端子に根拠付き) — "
                 "上スタブ=流入/下=流出(対向変電所の電圧階層による推定・灰=対向不明)・"
                 "破線=leadin・BT=バスタイ・二重円=変圧器", fontsize=12, y=0.995)
    fig.tight_layout(rect=(0, 0, 1, 0.97))
    fig.savefig(out_png, dpi=110)
    plt.close(fig)
    return out_png


def main():
    ap = argparse.ArgumentParser(description="変電所 node-breaker 構造の実証抽出")
    ap.add_argument("--region", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--out", default="data/structures")
    ap.add_argument("--fig", default="/tmp")
    args = ap.parse_args()

    structure, ways, poly = build_structure(args.region, args.name,
                                            args.data_dir)
    os.makedirs(args.out, exist_ok=True)
    slug = structure.site.site_id
    out_json = os.path.join(args.out, f"{slug}.json")
    with open(out_json, "w") as f:
        json.dump(asdict(structure), f, ensure_ascii=False, indent=1)
    out_png = os.path.join(args.fig, f"structure_{args.region}_{args.name}_nb.png")
    # 方向推定用: 構造DB(batch生成物)の connections と各サイト最大kv。
    # 跨region線の対向解決のため**全region分をマージ**して読む(v3.1 2026-08-26)。
    # site_id は幾何ハッシュ由来なので同一物理サイトの別region登録は
    # aliases で同値(kvmaxはmax側を採用)
    conns_by_key, site_kvmax, name_kvmax = {}, {}, {}
    from src.regions import REGIONS as _ALL_REGIONS
    for _r in _ALL_REGIONS:
        reg_json = os.path.join("data", "structures", f"{_r}.json")
        if not os.path.exists(reg_json):
            continue
        reg = json.load(open(reg_json))
        for c in reg.get("connections", []):
            conns_by_key.setdefault(c["line_key"], []).append(c)
        for st in reg.get("structures", []):
            kvs = [v["nominal_kv"] for v in st.get("voltage_levels", [])
                   if v.get("nominal_kv")]
            if not kvs:
                continue
            ids = [st["site"]["site_id"]] + list(st["site"].get("aliases") or [])
            for sid in ids:
                site_kvmax[sid] = max(site_kvmax.get(sid, 0), max(kvs))
            snm = (st["site"].get("name") or "").replace(" ", "")
            if snm:
                name_kvmax[snm] = max(name_kvmax.get(snm, 0), max(kvs))
    # ③ 変圧器銘板: batch生成の構造DBにはtransformer_provenance(出典付き)が
    # 適用済み。同一site_idのレコードから sn_mva/tap を引き継ぐ(捏造ゼロ)
    reg_json = os.path.join("data", "structures", f"{args.region}.json")
    if os.path.exists(reg_json):
        for st in json.load(open(reg_json)).get("structures", []):
            if st["site"]["site_id"] != structure.site.site_id:
                continue
            byid = {t["trafo_id"]: t for t in st.get("transformers", [])}
            for tr in structure.transformers:
                rec = byid.get(tr.trafo_id)
                if rec:
                    for f_ in ("sn_mva", "tap_min", "tap_max", "tap_neutral"):
                        if rec.get(f_) is not None:
                            setattr(tr, f_, rec[f_])
            break
    render_figure(structure, ways, poly, out_png, conns_by_key, site_kvmax,
                  name_kvmax)

    print("構造JSON:", out_json)
    print("検証図  :", out_png)
    print(json.dumps(structure.summary(), ensure_ascii=False, indent=1))
    bind_counts = defaultdict(int)
    for t in structure.terminals:
        bind_counts[t.binding] += 1
    print("Terminal binding 内訳:", dict(bind_counts))


if __name__ == "__main__":
    main()
