"""全国連結性の単一権威(全面改修 Phase 3)。

`national.py`(潮流アセンブリ)と `built_view_all`(表示)で食い違っていた連結性計算を
**一本化**する。物理的に正しいモデルを node/edge リストだけで(pandapower 非依存・表示にも
潮流前段にも使える軽量版)再現する:

  - **4周波数同期島**(`ISLANDS`): hokkaido(50) / east=tohoku+tokyo(50) /
    west=chubu+hokuriku+kansai+chugoku+shikoku+kyushu(60) / okinawa(60)。
    連結性は**島内のみ**で計算(東50Hz と 西60Hz を AC で繋がない=非同期)。
  - **越境stitch**: 県境スライス重複を **同一電圧階級・~110m**(`STITCH_CELL`)で連結
    (national.stitch_slice_boundaries と同一規則)。
  - **同じ座標の点**: 変電所なら構内の変圧器でつながっているとみる。変電所でない座標に電圧の違う点が
    重なっているのは、線が交差するか同じ鉄塔に載っている所で、**電圧ごとに別の点**とみる
    (`PointKeys`。潮流計算の網が変圧器を張らないのと同じ規則=介入#57)。変圧器が無いと分かっている
    敷地(属性 no_transformer=介入#87)も同じ。
  - **OCCTO AC タイ**(`interconnections.yaml` type=AC): 島内の region 対を明示連結
    (例 ic_002 東北-東京 / ic_004-009 西内)。**非同期(HVDC/FC)は AC 連結に含めない**。

正(島grouping・タイ定義)は `national.ISLANDS` / `national.load_interconnections` に一本化
(本モジュールはそれを import = 単一の正)。
"""
from __future__ import annotations

from collections import defaultdict

import networkx as nx

from src.powerflow.junction_cuts import no_transformer
from src.powerflow.islands import ISLANDS, load_interconnections
from src.utils.geo_utils import haversine_distance

STITCH_CELL = 0.001  # ~110m, national.stitch_slice_boundaries(cell=0.001) と同一

# region -> island_id(ISLANDS を反転 = 単一の正)
REGION_ISLAND = {r: isl for isl, (regs, _f) in ISLANDS.items() for r in regs}


def _k5(la, lo):
    return (round(la, 5), round(lo, 5))


def pick_class(kv, classes):
    """枝の電圧と、その座標にある点の電圧 → 枝が着く点の電圧。

    正典の枝は座標と電圧で点を指す。同じ電圧の点に着く。電圧の分からない枝(0)は、電圧の分からない点があれば
    そこに、無ければいちばん高い電圧の点に着く(正典を作るときの約束と同じ。介入#86)。
    """
    kv = round(float(kv or 0), 1)
    if kv in classes:
        return kv
    return min(classes, key=lambda c: abs(c - kv)) if kv > 0 else max(classes)


class PointKeys:
    """連結を数えるときの点の鍵。ふつうは座標そのもの。

    電圧の違う点か線が集まっている座標のうち、変圧器の無い所(変電所でない所と、変圧器が無いと分かっている敷地)
    だけ、(緯度, 経度, 電圧) を鍵にして分ける。
    """

    def __init__(self, nodes, edges=()):
        kvs, subs, bare = defaultdict(set), set(), set()
        for n in nodes:
            k = _k5(n["lat"], n["lon"])
            kvs[k].add(round(float(n.get("kv") or 0), 1))
            if n.get("sub"):
                (bare if no_transformer(n) else subs).add(k)
        for e in edges:
            kv = round(float(e.get("kv") or 0), 1)
            if kv > 0:
                kvs[tuple(e["a"])].add(kv)
                kvs[tuple(e["b"])].add(kv)
        for k in bare:
            # 変電所の中の電圧の分からない母線は、いちばん高い電圧の母線の一部とみる(潮流計算の網と同じ)
            kvs[k] = {v for v in kvs[k] if v > 0} or kvs[k]
        self.split = {k: v for k, v in kvs.items() if len(v) > 1 and k not in subs}

    def __call__(self, coord, kv):
        k = tuple(coord)
        classes = self.split.get(k)
        return k if classes is None else (*k, pick_class(kv, classes))


def _centroid(nodes):
    pts = [(n["lat"], n["lon"]) for n in nodes if n.get("lat") is not None]
    if not pts:
        return None
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def _find_tie_node(region_nodes, sub_name, target_centroid, voltage_kv):
    """タイ端点を終端する node を選ぶ(national._find_tie_bus の node-list 版)。

    1) OCCTO 名称の先頭一致 → 2) 相手region centroid に最も近い高圧 bus。
    """
    if not region_nodes:
        return None
    key = (sub_name or "").replace("変電所", "").replace("変換所", "").strip()
    if len(key) >= 2:
        for n in region_nodes:
            if n.get("name") and key[:3] in n["name"]:
                return n
    hv = [n for n in region_nodes if (n.get("kv") or 0) >= max(voltage_kv * 0.8, 150)]
    cands = hv or region_nodes
    if target_centroid is None:
        return cands[0]
    return min(cands, key=lambda n: haversine_distance(
        n["lat"], n["lon"], target_centroid[0], target_centroid[1]))


def compute_connectivity(nodes, edges, stitch_cell=STITCH_CELL):
    """物理的に正しい全国連結性を計算(周波数島ごと)。

    Args:
        nodes: [{id, lat, lon, kv, region, name, sub}] (built_view / build_editor_data の node)
        edges: [{a:[lat,lon], b:[lat,lon], kv}] (モデル枝の端点)

    Returns dict:
        main_keys: set[k5]            各島の最大成分(=本系統)に属する座標キー(全島の和)
        main_by_island: {island_id: set[k5]}  島ごとの本系統。東西の境では同じ座標に両方の島の点が
                                      あるので、点・枝が本系統かどうかはその島の集合で見る
        off_main: {island_id: set[(lat, lon, kv)]}  座標は本系統でも、その電圧の点は本系統でないもの
        on_main(region, coord, kv): その点(枝の端)が本系統か。上の 2 つを合わせて見る
        fragments: {island_id: [set(点の鍵), ...]}  本系統につながっていない塊(大きい順)
        point_key(region, coord, kv): (island_id, 点の鍵)
        edge_keys(island_id, edge): その島での、枝の両端の点の鍵(その島の枝でなければ空)
        island_of: {k5: island_id}    座標キー→所属周波数島
        tie_edges: [(k5_a, k5_b, name)]  追加した AC タイ枝(表示用)
        meta: {n_stitch, n_tie, components:{island: n}, main_size:{island: n}}
    """
    ac_ties, _async = load_interconnections()

    # 島ごとに node を仕分け + 座標→島 索引
    by_island = defaultdict(list)
    island_of = {}
    island_keys = defaultdict(set)   # island -> その島に属する座標キー集合
    for n in nodes:
        isl = REGION_ISLAND.get(n.get("region"))
        if not isl:
            continue
        by_island[isl].append(n)
        k = _k5(n["lat"], n["lon"])
        island_of.setdefault(k, isl)
        island_keys[isl].add(k)

    main_keys = set()
    main_by_island = {}
    off_main = {}
    keys_of = {}
    tie_edges = []
    n_stitch = n_tie = 0
    components = {}
    main_size = {}
    fragments = {}

    for isl, (regs, _freq) in ISLANDS.items():
        isl_nodes = by_island.get(isl, [])
        if not isl_nodes:
            continue
        # intra: 両端がこの島の枝。
        # 判定は「先勝ちの island_of」でなく **島ごとのキー集合**で行う。
        # 境界スライスの重複で同一座標に別島ラベルのコピーが載ると（東西境界203キー・
        # 北海道/東北17キーを実測）、先勝ち判定では片島がキーを奪い、もう片島の枝が
        # 黙って捨てられて境界が断片化する（下北半島が本系統に合流できなかった実害）。
        keys = island_keys[isl]
        isl_edges = [e for e in edges if e.get("a") and e.get("b")
                     and tuple(e["a"]) in keys and tuple(e["b"]) in keys]
        g = nx.Graph()
        point = keys_of[isl] = PointKeys(isl_nodes, isl_edges)

        def node_key(n, point=point):
            return point(_k5(n["lat"], n["lon"]), n.get("kv"))

        g.add_nodes_from(node_key(n) for n in isl_nodes)
        g.add_edges_from((point(e["a"], e.get("kv")), point(e["b"], e.get("kv"))) for e in isl_edges)
        # 越境stitch: 同一電圧階級・~cell・異なる region(national と同一規則)
        cellmap = defaultdict(list)
        for n in isl_nodes:
            cellmap[(round(n["lat"] / stitch_cell), round(n["lon"] / stitch_cell),
                     round(float(n.get("kv") or 0), 1))].append(n)
        for grp in cellmap.values():
            if len(grp) < 2 or len({n.get("region") for n in grp}) < 2:
                continue
            base = node_key(grp[0])
            for n in grp[1:]:
                kk = node_key(n)
                if kk != base:
                    g.add_edge(base, kk)
                    n_stitch += 1
        # AC タイ: 島内 region 対を明示連結
        reg_nodes = defaultdict(list)
        for n in isl_nodes:
            reg_nodes[n.get("region")].append(n)
        cents = {r: _centroid(reg_nodes.get(r, [])) for r in regs}
        for tie in ac_ties:
            fr, to = tie["from_region"], tie["to_region"]
            if fr in regs and to in regs:
                fn = _find_tie_node(reg_nodes.get(fr, []), tie["from_sub"],
                                    cents.get(to), tie["voltage_kv"])
                tn = _find_tie_node(reg_nodes.get(to, []), tie["to_sub"],
                                    cents.get(fr), tie["voltage_kv"])
                if fn and tn:
                    ka, kb = _k5(fn["lat"], fn["lon"]), _k5(tn["lat"], tn["lon"])
                    if ka != kb:
                        g.add_edge(node_key(fn), node_key(tn))
                        tie_edges.append((ka, kb, tie["name"]))
                        n_tie += 1
        comps = sorted(nx.connected_components(g), key=len, reverse=True)
        components[isl] = len(comps)
        fragments[isl] = comps[1:]
        if comps:
            main_by_island[isl] = {k[:2] for k in comps[0]}
            off_main[isl] = {(*k, kv) for k, classes in point.split.items() for kv in classes
                             if k in main_by_island[isl]} - set(comps[0])
            main_keys |= main_by_island[isl]
            main_size[isl] = len(main_by_island[isl])

    def on_main(region, coord, kv):
        isl = REGION_ISLAND.get(region)
        k = tuple(coord)
        return (k in main_by_island.get(isl, ())
                and keys_of[isl](k, kv) not in off_main.get(isl, ()))

    def point_key(region, coord, kv):
        isl = REGION_ISLAND.get(region)
        return isl, keys_of[isl](coord, kv) if isl in keys_of else None

    def edge_keys(isl, e):
        a, b = tuple(e["a"]), tuple(e["b"])
        if a not in island_keys[isl] or b not in island_keys[isl]:
            return ()
        return keys_of[isl](a, e.get("kv")), keys_of[isl](b, e.get("kv"))

    return {
        "main_keys": main_keys, "main_by_island": main_by_island, "off_main": off_main,
        "on_main": on_main, "island_of": island_of, "tie_edges": tie_edges,
        "fragments": fragments, "point_key": point_key, "edge_keys": edge_keys,
        "meta": {"n_stitch": n_stitch, "n_tie": n_tie,
                 "components": components, "main_size": main_size},
    }
