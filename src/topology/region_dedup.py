"""介入#58(案): 地域をまたぐ写しを 1 つにまとめる(全国の正典をまとめる前に、2026-11-07)。

正典は地域ごとに OSM を取り出して作り(data/<地域>_lines.geojson)、全国でつなげる(build_editor_data.build_national)。
地域の外接矩形は重なっているので、境の線は 2 つの地域の取り出しに丸ごと入り、全国の正典に 2 回入る
(頂点まで同じ形の枝が地域をまたいで 2,513 組)。電圧の推し量りは地域ごとなので、写しの電圧が食い違うこともあり
(片方だけ電圧不明 51 組・分かる電圧が違う 49 組)、潮流計算の網ではそれが変電所の無い所の変圧器になっていた。

写しの見つけ方(根拠): 枝の両端の点と形(頂点の並び。小数 5 桁に丸め、向きをそろえたもの)が同じで、2 つ以上の
  地域から出ている(形が同じでも端の結び方が違うものは写しとしない。path_sig の説明)。
残す写し: 線の中ほどの頂点の座標の領土(都道府県→エリア、src.powerflow.region_attribution.area_of_coord。正典の
  #5 と同じ)の地域。その地域が写しの中に無ければ REGIONS の順の最初。
電圧: 残す写しの枝が電圧不明(kv=0)で、ほかの地域の写しの電圧が 1 つに決まるなら、その電圧を採る(帳簿に書く)。
  分かる電圧どうしが違うときは、残す写し(領土の地域の推し量り)のまま。
併架(同じ形で電圧の違う回線): 地域ごとにひとまとまりで扱い、残す地域の回線をそのまま残す。
点: 写しを落として枝が 1 本も付かなくなった点は消す。ただし変電所の点は、残す地域に同じ座標の点があるときだけ消す。
  まだ枝の付く点は残す(電圧の違う別の線の点。潮流計算の B 案が同じ座標・同じ電圧の点を 1 つのバスにする)。

形が同じでない写し(地域で区切りの点が違い、枝の分け方が違う)は見つけない(控えめな側)。
無効化: 環境変数 AJG_REGION_DEDUP=0 か build_editor_data.py --no-region-dedup。

介入#59(案、2026-11-07): 形は同じで端を結ぶ点だけが違う写し(67 組)は、#58 の前に align_copy_ends で端の点を
1 つにまとめる(点を寄せる)。同じ way の同じ端が、地域 X の取り出しでは点 p、地域 Y では点 q に結ばれていた
(数 m〜500 m)。p と q は同じ場所の 2 つの表し方なので、p を q に寄せると、写しの両端の点がそろい、#58 が
ふつうの写しとしてまとめる。寄せ先は、変電所の点 > ほかの線が付く点 > その座標の領土の地域の点。
無効化: 環境変数 AJG_REGION_DEDUP_ENDS=0 か build_editor_data.py --no-region-dedup-ends。

介入#60(案、2026-11-08): 区切りの違う写し(同じ way を地域ごとに違う点で区切ったので、形が同じにならない写し)は、
#59 の前に align_copy_splits で区切りをそろえ、#58 のあとに heal_copy_splits で要らなくなった区切りを戻す。
地域の取り出しは外接矩形に掛かる way を丸ごと拾うので、その先の way が取り出しに無い地域では線が途中で止まり、
分岐や変電所が取り出しに無い地域では線が区切られずに通り抜ける。どこかの地域で区切られている点(写しの線分で
終わる枝の形の端)と、写しが分かれる点で、すべての地域の写しを区切ると、区切りの間の枝は地域をまたいで形が同じに
なり、#59 が端をそろえ、#58 が 1 つにまとめる。#58 のあとに、区切りで作った点に同じ枝の 2 つの切れ端しか
付かなくなったら、つなぎ直す(区切る前の枝に戻る)。
無効化: 環境変数 AJG_REGION_DEDUP_SPLITS=0 か build_editor_data.py --no-region-dedup-splits。

介入#75(2026-12-22): 変電所の写しは、元の地物の番号(uid = OSM の id か、公表資料から足した設備の番号)で見分ける。
#58〜#60 は枝の形で写しを見つけるので、枝の無い変電所の写し(線が隣の地域のファイルにしか無い。打保・二本木・穂高など)が
孤立した点として残り、枝のある写しどうしも、着いた線の頂点が違うと別の点(数 m〜600 m)になっていた。
  align_substation_copies: 同じ同期系で、どちらにも枝がある写しの点を、領土の地域の写しの点に寄せる(#60 の前)
  drop_bare_substation_copies: 枝の無い写しを、枝のある写しがあれば消す。どの写しにも枝が無ければ領土の地域の 1 つだけ残す(最後)
  drop_idle_junctions: 写しの枝を落としたあと、どの線も着かなくなった分岐点を消す(いちばん最後)
無効化: 環境変数 AJG_SUBSTATION_COPIES=0。
"""
from __future__ import annotations

import collections
import json
import math
import os
from typing import Dict, List, Tuple

REGIONS = ["hokkaido", "tohoku", "tokyo", "chubu", "hokuriku", "kansai", "chugoku", "shikoku", "kyushu", "okinawa"]
REGION_DEDUP_DEFAULT = (os.environ.get("AJG_REGION_DEDUP", "1") == "1")
END_ALIGN_DEFAULT = (os.environ.get("AJG_REGION_DEDUP_ENDS", "1") == "1")
SPLIT_ALIGN_DEFAULT = (os.environ.get("AJG_REGION_DEDUP_SPLITS", "1") == "1")
SUBSTATION_COPIES_DEFAULT = (os.environ.get("AJG_SUBSTATION_COPIES", "1") == "1")
# 介入#31 の例外(2026-11-09 に外した): 合成タイのうち東北東京間連系線だけを潮流で通電のまま残していた。相馬双葉幹線の
# 南いわき地点の 340 m の切れ端(tie_duplication_audit_2026-08-17.md)の代わりをしていたため。#58〜#60 がそろうと、
# 東京の写しの端が南いわき開閉所に寄ってこの切れ端が縫われ、タイの流れは 0 MW になる
# (canon_region_dedup_splits_2026-11-08.md)。どれかを切ると切れ端が戻るので、そのときだけ例外を戻す。
SEAM_TIES = frozenset({"東北東京間連系線"})


def live_synthetic_ties() -> set:
    """潮流で通電のまま残す合成タイ(介入#31 の例外)。#58〜#60 がすべて有効なら空。

    full_from_built.KEEP_LIVE_TIES と apply_circuit_sources.ROUTABLE_TIES はこれを使う(同じ集合になる)。
    スイッチは環境変数だけを見る。build_editor_data.py の --no-region-dedup* で切ったときは、環境変数も 0 にする。
    """
    sewn = REGION_DEDUP_DEFAULT and END_ALIGN_DEFAULT and SPLIT_ALIGN_DEFAULT
    return set() if sewn else set(SEAM_TIES)


#: 枝の延長の内訳の欄(地中・道筋が推定)。枝を区切るときは長さで按分し、つなぎ直すときは足す
KM_FIELDS = ("cable_km", "est_km")

# 寄せる 2 点の間の上限。67 組の実測の最大は 507 m(線の端を変電所の点に結ぶ距離)。これを超える組は寄せない
END_GAP_MAX_M = 600.0


def _k5(la, lo):
    return (round(float(la), 5), round(float(lo), 5))


def path_sig(e) -> tuple:
    """枝の署名: 両端の点(a・b)と形(頂点の並び)を小数 5 桁に丸め、向きをそろえたもの。

    形だけでは足りない(2026-11-07 の試算): 同じ形でも、端をどの点に結ぶかは地域の取り出しで違うことがある
    (阿波変電所~鉢変電所線 500 kV: 中国の写しは線の端の分岐点、四国の写しは阿南周波数変換所の点)。
    境の網はそれぞれの結び方を混ぜてつながっているので、片方を落とすと潮流計算の網(座標がぴったり同じ点だけを
    つなぐ)が切れ、徳島の 469 バス・4,025 MW が西の主系統から外れた。端まで同じものだけを写しとする。"""
    p = tuple(_k5(q[0], q[1]) for q in (e.get("path") or [e["a"], e["b"]]))
    a, b = _k5(*e["a"]), _k5(*e["b"])
    return min((a, b, p), (b, a, p[::-1]))


def dedup_region_copies(collected: Dict[str, dict], owner_of=None) -> Tuple[Dict[str, dict], dict]:
    """地域ごとの正典 {地域: {"nodes": [...], "edges": [...]}} から地域をまたぐ写しを落とした写しを返す。

    owner_of: (lat, lon) → 地域。既定は area_of_coord(領土)。検査で差し替える。
    Returns: (落としたあとの collected, 帳簿)
    """
    if owner_of is None:
        from src.powerflow.region_attribution import area_of_coord as owner_of
    order = {r: k for k, r in enumerate(REGIONS)}
    groups: Dict[tuple, Dict[str, List[int]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    for reg, v in collected.items():
        for i, e in enumerate(v["edges"]):
            if e.get("tie"):
                continue
            groups[path_sig(e)][reg].append(i)
    drop: Dict[str, set] = collections.defaultdict(set)
    kv_set: Dict[Tuple[str, int], Tuple[float, str]] = {}
    rows = []
    pair = collections.Counter()
    kinds = collections.Counter()
    for sig, by in groups.items():
        if len(by) < 2:
            continue
        shape = sig[2]
        mid = shape[len(shape) // 2]
        own = owner_of(mid[0], mid[1])
        regs = sorted(by, key=lambda r: (order.get(r, 99), r))
        keep = own if own in by else regs[0]
        kv_of = {r: sorted({float(collected[r]["edges"][i].get("kv") or 0) for i in ix}) for r, ix in by.items()}
        keep_kv = kv_of[keep]
        others_known = sorted({k for r in by if r != keep for k in kv_of[r] if k > 0})
        kind = ("same_kv" if all(kv_of[r] == keep_kv for r in by) else
                "kv0_filled" if keep_kv == [0.0] and len(others_known) == 1 else
                "keep_kv0" if keep_kv == [0.0] else
                "kv_differs")
        kinds[kind] += 1
        pair[tuple(sorted(by))] += 1
        if kind == "kv0_filled":
            src = next(e.get("kv_src") or "" for r in regs if r != keep for e in (collected[r]["edges"][i] for i in by[r])
                       if float(e.get("kv") or 0) == others_known[0])
            for i in by[keep]:
                kv_set[(keep, i)] = others_known[0], src
        for r, ix in by.items():
            if r != keep:
                drop[r].update(ix)
        if kind != "same_kv":
            e0 = collected[keep]["edges"][by[keep][0]]
            rows.append({"kind": kind, "keep": keep, "owner": own, "regions": regs,
                         "kv": {r: kv_of[r] for r in regs}, "name": e0.get("name") or "",
                         "mid": [mid[0], mid[1]]})
    out = {}
    n_drop_nodes = 0
    coords_of = {r: {_k5(m["lat"], m["lon"]) for m in v["nodes"]} for r, v in collected.items()}
    for reg, v in collected.items():
        edges = []
        for i, e in enumerate(v["edges"]):
            if i in drop.get(reg, ()):
                continue
            if (reg, i) in kv_set:
                kv, src = kv_set[(reg, i)]
                e = dict(e, kv=kv, kv_src=src, kv_from_copy=1)
            edges.append(e)
        touched = set()
        for i in drop.get(reg, ()):
            e = v["edges"][i]
            touched.add(_k5(*e["a"]))
            touched.add(_k5(*e["b"]))
        live = set()
        for e in edges:
            live.add(_k5(*e["a"]))
            live.add(_k5(*e["b"]))
        nodes = []
        for n in v["nodes"]:
            c = _k5(n["lat"], n["lon"])
            if c in touched and c not in live:
                if n.get("sub"):
                    # 変電所の点は、残す地域に同じ座標の点があるときだけ消す
                    if not any(c in coords_of[r2] for r2 in collected if r2 != reg):
                        nodes.append(n)
                        continue
                n_drop_nodes += 1
                continue
            nodes.append(n)
        out[reg] = dict(v, nodes=nodes, edges=edges)
    ledger = {
        "what": "地域をまたぐ写し(頂点まで同じ形の枝が 2 つ以上の地域から出る)を 1 つにまとめた帳簿(介入#58 案)",
        "n_groups": sum(kinds.values()), "kinds": dict(kinds),
        "n_edges_dropped": sum(len(s) for s in drop.values()), "n_nodes_dropped": n_drop_nodes,
        "n_kv_filled": len(kv_set),
        "pairs": {"|".join(k): v for k, v in sorted(pair.items(), key=lambda kv: -kv[1])},
        "kv_rows": rows,
    }
    return out, ledger


def _m(p, q) -> float:
    """2 点の間の距離(m、平面近似)。"""
    c = math.cos(math.radians((p[0] + q[0]) / 2))
    return math.hypot((p[0] - q[0]) * 111320.0, (p[1] - q[1]) * 111320.0 * c)


def _shape(e) -> tuple:
    """枝の形(頂点の並び、小数 5 桁、向きをそろえたもの)。両端の点は含めない。"""
    p = tuple(_k5(q[0], q[1]) for q in (e.get("path") or [e["a"], e["b"]]))
    return min(p, p[::-1])


def _ends_by_side(e, shape) -> Tuple[tuple, tuple]:
    """枝の両端の点を、形の最初の頂点の側・最後の頂点の側の順に返す(端と頂点の距離の和が小さい組み合わせ)。"""
    a, b = _k5(*e["a"]), _k5(*e["b"])
    s0, s1 = shape[0], shape[-1]
    if _m(a, s0) + _m(b, s1) <= _m(a, s1) + _m(b, s0):
        return a, b
    return b, a


def align_copy_ends(collected: Dict[str, dict], owner_of=None, island_of=None) -> Tuple[Dict[str, dict], dict]:
    """介入#59(案): 形が同じで端を結ぶ点だけが違う地域の写しの、端の点を 1 つに寄せる(#58 の前に呼ぶ)。

    根拠: 頂点の並びが同じ枝は同じ OSM の way。その同じ端を、地域ごとの取り出しが別の点に結んでいた
    (変電所が片方の取り出しにしか無い・同じ変電所の点が地域ごとに数十 m ずれて 2 つある・片方は線の端の分岐点)。
    同じ端の 2 つの表し方なので、点を寄せる(その座標に付くすべての地域の枝の端を寄せ先の座標に書き換える)。
    寄せ先(各組・各端): 変電所の点 > ほかの線が付く点 > 付く線の数 > 座標の領土の地域の写しの点 > 座標の順。
      変電所の点を先にする(2026-11-08): 寄せても枝はすべて寄せ先に付け替わるのでつながりは変わらないが、行き止まりの
      変電所の点(写しだけが付く)を、ほかの線が付く別の地域の分岐点に寄せると、変電所の点が消えた(#60 の試算で
      那須湯本・豊原・中郷区坂本・美波町の 4 か所。#59 だけの 49 か所には、変電所の点を分岐点に寄せたものは無い)。
    点: 寄せた先に同じ電圧の点があれば消し、無ければ寄せ先の座標へ動かす(変電所の点は、寄せ先に同じ電圧の
      変電所の点が無ければ残して動かす)。写しだけが付く行き止まりの点は動かさずに消す(寄せ先に変電所の点が
      無いときの変電所の点だけは動かして残す)。寄せて両端が同じ点になった枝は消す(帳簿に書く)。
    周波数の境: 消すのは、寄せ先に「潮流計算で同じ島(同期系統)に入る」点があるときだけ。島の違う点しか無ければ
      動かして残す(富士市変電所: 東京の点を中部の点にまとめると、東京の線の先が東の島から消えた。2026-11-07 の試算)。
    island_of: (lat, lon, 地域) → 島。既定は潮流計算と同じ領土の再属性(#5)のあとの島。検査で差し替える。
    Returns: (書き換えた collected, 帳簿)
    """
    if owner_of is None:
        from src.powerflow.region_attribution import area_of_coord as owner_of
    if island_of is None:
        island_of = _island_of
    order = {r: k for k, r in enumerate(REGIONS)}
    groups: Dict[tuple, Dict[str, List[int]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    ends_at = collections.Counter()
    for reg, v in collected.items():
        for i, e in enumerate(v["edges"]):
            ends_at[_k5(*e["a"])] += 1
            ends_at[_k5(*e["b"])] += 1
            if e.get("tie"):
                continue
            groups[_shape(e)][reg].append(i)
    sub_at = set()
    regs_at = collections.defaultdict(set)
    names_at = collections.defaultdict(set)
    for reg, v in collected.items():
        for n in v["nodes"]:
            c = _k5(n["lat"], n["lon"])
            regs_at[c].add(reg)
            if n.get("sub"):
                sub_at.add(c)
                names_at[c].add(n.get("name") or "")
    votes = collections.Counter()
    pairs = []          # (寄せる点, 寄せ先, 組の線名, この組の写しの端の数)
    far = []
    for shape, by in sorted(groups.items()):
        if len(by) < 2 or len(shape) < 2:
            continue
        sides = [collections.defaultdict(list), collections.defaultdict(list)]   # 点 → [(地域, 枝)]
        for reg, ix in by.items():
            for i in ix:
                e = collected[reg]["edges"][i]
                for k, c in enumerate(_ends_by_side(e, shape)):
                    sides[k][c].append((reg, i))
        if all(len(sd) == 1 for sd in sides):
            continue                                     # 両端が同じ = #58 がそのまま扱う
        mid = shape[len(shape) // 2]
        own = owner_of(mid[0], mid[1])
        names = sorted({str(collected[r]["edges"][i].get("name") or "") for r, ix in by.items() for i in ix})
        plan = []
        for sd in sides:
            if len(sd) < 2:
                continue
            def key(c):
                other = ends_at[c] - len(sd[c])          # この組の写し以外に、その点に付く枝の端の数
                regs = {r for r, _ in sd[c]}
                return (c in sub_at, other > 0, other, own in regs, -min(order.get(r, 99) for r in regs), c)
            ref = max(sd, key=key)
            for c in sd:
                if c != ref:
                    plan.append((c, ref, len(sd[c])))
        if any(_m(c, ref) > END_GAP_MAX_M for c, ref, _ in plan):
            far.append({"names": names, "gaps_m": [round(_m(c, ref), 1) for c, ref, _ in plan]})
            continue
        for c, ref, nown in plan:
            votes[ref] += 1
            pairs.append((c, ref, names, nown))
    # 寄せる点のつながり(連鎖)ごとに寄せ先を 1 つに決める
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for c, ref, _, _ in pairs:
        ra, rb = find(c), find(ref)
        if ra != rb:
            parent[ra] = rb
    comps = collections.defaultdict(set)
    for x in list(parent):
        comps[find(x)].add(x)
    alias = {}
    for comp in comps.values():
        rep = max(comp, key=lambda c: (votes[c], c in sub_at, ends_at[c], c))
        for c in comp:
            if c != rep:
                alias[c] = rep
    gown = collections.Counter()
    lines_of = collections.defaultdict(set)
    for c, ref, names, nown in pairs:
        gown[c] += nown
        lines_of[c].update(names)
        lines_of[ref].update(names)
    rows = []
    for c, to in sorted(alias.items()):
        other = ends_at[c] - gown[c]
        kind = ("dangling" if other == 0 else
                "same_substation" if (c in sub_at and to in sub_at and
                                      {_site(x) for x in names_at[c]} & {_site(x) for x in names_at[to]}) else
                "substation_pair" if (c in sub_at and to in sub_at) else
                "junction_to_substation" if (to in sub_at) else "other")
        rows.append({"from": list(c), "to": list(to), "gap_m": round(_m(c, to), 1), "kind": kind,
                     "from_regions": sorted(regs_at[c]), "to_regions": sorted(regs_at[to]),
                     "from_subs": sorted(names_at[c]), "to_subs": sorted(names_at[to]),
                     "other_ends_at_from": other, "lines": sorted(lines_of[c])})
    # 枝の端を書き換え、点を寄せる
    out = {}
    n_repoint = n_collapsed = n_moved = n_merged = 0
    collapsed = []
    targets = set(alias.values())
    at_target = collections.defaultdict(list)          # 寄せ先 → [(島, kv, sub)](今ある点)
    for reg, v in collected.items():
        for n in v["nodes"]:
            c = _k5(n["lat"], n["lon"])
            if c in targets:
                at_target[c].append((island_of(c[0], c[1], reg), float(n.get("kv") or 0), bool(n.get("sub"))))
    n_kept_island = 0
    for reg in collected:
        v = collected[reg]
        edges = []
        for e in v["edges"]:
            a, b = _k5(*e["a"]), _k5(*e["b"])
            na, nb = alias.get(a, a), alias.get(b, b)
            if (na, nb) != (a, b):
                n_repoint += 1
                if na == nb:
                    n_collapsed += 1
                    collapsed.append({"region": reg, "name": e.get("name") or "", "kv": e.get("kv"), "at": list(na)})
                    continue
                e = dict(e, a=[na[0], na[1]], b=[nb[0], nb[1]])
            edges.append(e)
        nodes = []
        for n in v["nodes"]:
            c = _k5(n["lat"], n["lon"])
            if c in alias:
                t = alias[c]
                kv, sub = float(n.get("kv") or 0), bool(n.get("sub"))
                isl = island_of(t[0], t[1], reg)
                here = [(k, s) for i2, k, s in at_target[t] if i2 == isl]   # 寄せ先の点のうち、同じ島に入るもの
                # 寄せ先に同じ電圧の点(変電所なら変電所の点)がある。変電所でない点は、どちらかの電圧が不明(0)なら
                # 同じ電圧とみなす(2026-11-08: #60 が区切った電圧不明の分岐点を変電所の座標へ動かして残すと、潮流計算の
                # 網が同じ座標の 2 点を 1 つのバスにし、先に並ぶ分岐点の名前と性質を取って変電所の需要が外れた。桑野・多良など 7 か所)
                if any((k == kv or (not sub and (k == 0 or kv == 0))) and (s or not sub) for k, s in here):
                    n_merged += 1
                    continue
                if here and ends_at[c] - gown[c] == 0 and not (sub and not any(s for _, s in here)):
                    n_merged += 1                        # 写しだけが付く行き止まりの点: 寄せ先が表す(変電所の点は寄せ先に変電所が無ければ残す)
                    continue
                if not here and at_target[t]:
                    n_kept_island += 1                   # 寄せ先には島の違う点しか無い → 動かして残す
                n = dict(n, lat=t[0], lon=t[1])
                at_target[t].append((isl, kv, sub))
                n_moved += 1
            nodes.append(n)
        out[reg] = dict(v, nodes=nodes, edges=edges)
    ledger = {
        "what": "形が同じで端を結ぶ点だけが違う地域の写しの、端の点を 1 つに寄せた帳簿(介入#59 案、#58 の前)",
        "n_points_aliased": len(alias), "n_edge_ends_repointed": n_repoint, "n_edges_collapsed": n_collapsed,
        "n_nodes_moved": n_moved, "n_nodes_merged": n_merged, "n_nodes_kept_other_island": n_kept_island,
        "gap_max_m": END_GAP_MAX_M,
        "kinds": dict(collections.Counter(r["kind"] for r in rows)),
        "rows": rows, "collapsed": collapsed, "too_far": far,
    }
    return out, ledger


LEDGER_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                           "docs", "data", "fragments", "region_dedup_ledger.json")


def load_point_aliases(node_keys, path: str = LEDGER_PATH) -> Dict[tuple, tuple]:
    """#59 の帳簿から「寄せた点 → 寄せ先」を読む。帳簿の座標を最寄りの点に吸着する後段(apply_disclosure_v2)が使う。

    寄せた点は正典から消えているので、吸着すると近くの別の変電所に付くことがあった(扇町五丁目変電所の同一敷地タイが
    約 250 m 離れた多古変電所に付いた。2026-11-07 の試算)。帳簿が古くても誤らないよう、寄せた点が今の正典に無く、
    寄せ先が今の正典にあるものだけを返す。node_keys: 今の正典の点の座標(小数 5 桁)の集まり。"""
    try:
        with open(path, encoding="utf-8") as fh:
            rows = (json.load(fh).get("ends") or {}).get("rows") or []
    except (OSError, ValueError):
        return {}
    out = {}
    for r in rows:
        a, b = _k5(*r["from"]), _k5(*r["to"])
        if a not in node_keys and b in node_keys:
            out[a] = b
    return out


ISLANDS = {"hokkaido": "hokkaido", "tohoku": "east", "tokyo": "east", "chubu": "west", "hokuriku": "west",
           "kansai": "west", "chugoku": "west", "shikoku": "west", "kyushu": "west", "okinawa": "okinawa"}


def _island_of(lat: float, lon: float, region: str) -> str:
    """点が潮流計算で入る島(src.powerflow.full_from_built.ISLAND_OF と同じ分け方)。潮流計算の網と同じく、領土で
    地域を再属性してから(#5。周波数を跨ぐ移動はしない = #38 の退役。所属は #66・#67 で決まっている)島を決める。"""
    from src.powerflow.region_attribution import reattribute_node_regions
    n = {"lat": lat, "lon": lon, "region": region}
    reattribute_node_regions([n])
    return ISLANDS.get(n["region"], n["region"])


def _site(name: str) -> str:
    """変電所の点の名前から、電圧・(untyped)・_N を除いた名前(同じ変電所かの目安)。"""
    import re
    s = re.sub(r"\s*\(untyped\)$|\s*\d+(\.\d+)?kV$", "", name or "").strip()
    return re.sub(r"_\d+$", "", s)


def _pts(e) -> list:
    return [_k5(q[0], q[1]) for q in (e.get("path") or [e["a"], e["b"]])]


def _seg(u, w) -> tuple:
    return (u, w) if u <= w else (w, u)


def _apart_points(collected: Dict[str, dict], at) -> set:
    """at の頂点のうち、どこかの地域で、同じ電圧の 2 本以上の線がつながらずに通る所(介入#94)。

    通り抜ける枝は 1 本ずつ別の線と数え、そこで終わる枝は、着く点ごとに 1 本と数える(同じ点に着く枝はつながっている)。
    """
    out = set()
    for v in collected.values():
        lines = collections.defaultdict(set)          # (頂点, 電圧) → 通り抜ける枝の番号・着く点
        for i, e in enumerate(v["edges"]):
            if e.get("tie") or not e.get("a") or not e.get("b"):
                continue
            p, kv = _pts(e), float(e.get("kv") or 0)
            for q in p[1:-1]:
                if q in at:
                    lines[(q, kv)].add(i)
            for c, q in zip(_ends_by_side(e, p), (p[0], p[-1])):
                if q in at:
                    lines[(q, kv)].add(c)
        out |= {q for (q, _), x in lines.items() if len(x) >= 2}
    return out


def align_copy_splits(collected: Dict[str, dict], island_of=None) -> Tuple[Dict[str, dict], dict]:
    """介入#60(案): 区切りの違う地域の写しを、区切りをそろえて形が同じ写しにする(#59・#58 の前に呼ぶ)。

    根拠: 地域をまたいで同じ線分(隣り合う 2 つの頂点。小数 5 桁で同じ)を持つ枝は、同じ OSM の way の同じ径間。
    写しの線分のうち、ある地域の枝の形がそこで終わる頂点(その地域ではそこに変電所・分岐・way の端がある)と、
    写しが分かれる頂点(片側の線分だけをほかの地域と共有する)で、その頂点を途中に持つ枝を区切る。
    区切りの点: 区切った地域に、枝の電圧の分岐点を作る(id は <地域>_jct_split_…)。
    区切らない頂点:
      - その頂点を通る枝・そこにある点の、分かる電圧が 2 つ以上(電圧の違う併架。同じ座標に電圧の違う点ができると
        潮流計算の網が変電所の無い所の変圧器を作る)
      - 区切る地域と、区切りの理由になった地域とで、島が違う(周波数の境)。島は 2 つの見方の両方で見る:
        潮流計算の島(領土で再属性したあと。#59 の富士市と同じく、区切ると島の違う写しが #58 で落ち、島の中の線が
        切れる)と、地域の名札の島(ISLANDS。全国のつながり・断片の回収(#34)・ノード衛生が使う)。名札だけで見ると、
        愛知・静岡の 60 Hz の所の東京の写しを区切って落とすと、残った切れ端を #34 が東の断片として 116 km 先の
        東清水変電所へつないだ(2026-11-08 の試算)
      - 区切る地域に、もうそこを通る枝のものでない点がある(区切るとその点につながってしまう)
      - どこかの地域で、同じ電圧の 2 本以上の線が、つながらずにその頂点を通っている(介入#94: 鉄塔を共用しているだけの線。
        座標だけの線分では、どちらの線の写しか分からない。両方を同じ座標で区切ると、離してあった線が 1 点でつながる)
    island_of: (lat, lon, 地域) → 島。既定は #59 と同じ。検査で差し替える。
    Returns: (区切った collected, 帳簿)
    """
    if island_of is None:
        island_of = _island_of
    seg_regs = collections.defaultdict(set)
    kv_at = collections.defaultdict(set)              # 頂点 → そこを通る枝・そこにある点の分かる電圧(すべての地域)
    for reg, v in collected.items():
        for e in v["edges"]:
            if e.get("tie") or not e.get("a") or not e.get("b"):
                continue
            p = _pts(e)
            k = float(e.get("kv") or 0)
            if k > 0:
                for q in p:
                    kv_at[q].add(k)
            for u, w in zip(p, p[1:]):
                if u != w:
                    seg_regs[_seg(u, w)].add(reg)
    shared = {s: rs for s, rs in seg_regs.items() if len(rs) >= 2}
    anchor = collections.defaultdict(set)             # 頂点 → {(地域, 端の線分)}: 枝の形が写しの線分で終わる所
    for reg, v in collected.items():
        for e in v["edges"]:
            if e.get("tie") or not e.get("a") or not e.get("b"):
                continue
            p = _pts(e)
            if len(p) < 2:
                continue
            for v0, v1 in ((p[0], p[1]), (p[-1], p[-2])):
                if _seg(v0, v1) in shared:
                    anchor[v0].add((reg, _seg(v0, v1)))
    node_at = set()                                   # (地域, 座標)
    for reg, v in collected.items():
        for n in v["nodes"]:
            c = _k5(n["lat"], n["lon"])
            node_at.add((reg, c))
            if float(n.get("kv") or 0) > 0:
                kv_at[c].add(float(n["kv"]))
    cand = collections.defaultdict(set)               # 頂点 → 理由
    by_of = collections.defaultdict(set)              # (地域, 頂点) → 理由になった地域
    for reg, v in collected.items():
        for e in v["edges"]:
            if e.get("tie") or not e.get("a") or not e.get("b"):
                continue
            p = _pts(e)
            for k in range(1, len(p) - 1):
                q = p[k]
                s0, s1 = _seg(p[k - 1], q), _seg(q, p[k + 1])
                if s0 not in shared and s1 not in shared:
                    continue
                by = {r2 for r2, s in anchor.get(q, ()) if r2 != reg and s in (s0, s1)}
                why = "end"
                if not by:
                    by = (shared.get(s0, set()) - {reg}) ^ (shared.get(s1, set()) - {reg})
                    why = "diverge"
                if by:
                    cand[q].add(why)
                    by_of[(reg, q)] |= by
    kv_skip = {q for q in cand if len(kv_at[q]) >= 2}
    line_skip = _apart_points(collected, cand) - kv_skip
    isl_cache = {}

    def isl(q, r):
        if (q, r) not in isl_cache:
            isl_cache[(q, r)] = island_of(q[0], q[1], r)
        return isl_cache[(q, r)]
    out = {}
    n_split = n_pieces = 0
    island_skip, own_skip = set(), set()
    rows = []
    for reg, v in collected.items():
        edges, nodes = [], list(v["nodes"])
        made = set()
        for i, e in enumerate(v["edges"]):
            if e.get("tie") or not e.get("path") or not e.get("a") or not e.get("b"):
                edges.append(e)
                continue
            p = _pts(e)
            cuts = []
            for k in range(1, len(p) - 1):
                q = p[k]
                if (reg, q) not in by_of or q in kv_skip or q in line_skip:
                    continue
                if q not in made and (reg, q) in node_at:
                    own_skip.add((reg, q))
                    continue
                if any(ISLANDS.get(r2) != ISLANDS.get(reg) or isl(q, r2) != isl(q, reg)
                       for r2 in by_of[(reg, q)]):
                    island_skip.add((reg, q))
                    continue
                cuts.append(k)
            if not cuts:
                edges.append(e)
                continue
            n_split += 1
            a, b = _k5(*e["a"]), _k5(*e["b"])
            if _m(a, p[0]) + _m(b, p[-1]) > _m(a, p[-1]) + _m(b, p[0]):
                a, b = b, a                           # a を形の最初の頂点の側にそろえる
            ks = [0] + cuts + [len(p) - 1]
            m = len(ks) - 1
            leg = [_m(q, r) for q, r in zip(p, p[1:])]
            for j in range(m):
                lo, hi = ks[j], ks[j + 1]
                pa = a if j == 0 else p[lo]
                pb = b if j == m - 1 else p[hi]
                share = sum(leg[lo:hi]) / (sum(leg) or 1.0)
                edges.append(dict(e, a=[pa[0], pa[1]], b=[pb[0], pb[1]],
                                  path=[list(x) for x in e["path"][lo:hi + 1]], _split=(reg, i, j, m),
                                  **{k: e[k] * share for k in KM_FIELDS if e.get(k)}))
                n_pieces += 1
            kv = float(e.get("kv") or 0)
            for k in cuts:
                q = p[k]
                if q in made:
                    continue
                made.add(q)
                nodes.append({"id": f"{reg}_jct_split_{q[0]:.5f}:{q[1]:.5f}:{kv:g}", "lat": q[0], "lon": q[1],
                              "kv": kv, "main": 1 if e.get("main") else 0, "deg": 2, "sub": 0,
                              "name": f"{reg} junction {q[0]:.4f}:{q[1]:.4f}:{kv:g}", "_split_node": 1})
                rows.append({"region": reg, "at": [q[0], q[1]], "why": sorted(cand[q]), "kv": kv,
                             "by": sorted(by_of[(reg, q)]), "name": e.get("name") or ""})
        out[reg] = dict(v, nodes=nodes, edges=edges)
    ledger = {
        "what": "区切りの違う地域の写しの区切りをそろえた帳簿(介入#60 案、#59・#58 の前。heal は #58 のあと)",
        "n_shared_segments": len(shared), "n_candidate_points": len(cand),
        "n_points_skipped_kv": len(kv_skip), "n_points_skipped_line": len(line_skip),
        "n_skipped_island": len(island_skip), "n_skipped_own_node": len(own_skip),
        "n_edges_split": n_split, "n_pieces": n_pieces, "n_nodes_made": len(rows),
        "why": dict(collections.Counter(w for ws in cand.values() for w in ws)),
        "skipped_island": sorted([r, list(q)] for r, q in island_skip),
        "rows": rows,
    }
    return out, ledger


def heal_copy_splits(collected: Dict[str, dict]) -> Tuple[Dict[str, dict], dict]:
    """介入#60(案): #58 のあと、区切りで作った点のうち要らなくなったものを戻す。

    同じ枝の隣り合う 2 つの切れ端が残り、その継ぎ目の座標に付く枝の端がその 2 本だけで、区切りで作った点のほかに
    点が無い(変電所の点などを #59 が寄せていない)なら、2 本をつなぎ直す(区切る前の枝に戻る)。どの枝も付かなく
    なった区切りの点は消す。帳簿に使う印(_split 等)はここで外す。
    """
    ends = collections.Counter()
    others_at = set()
    for v in collected.values():
        for e in v["edges"]:
            ends[_k5(*e["a"])] += 1
            ends[_k5(*e["b"])] += 1
        for n in v["nodes"]:
            if not n.get("_split_node"):
                others_at.add(_k5(n["lat"], n["lon"]))
    n_heal = n_left = 0
    out = {}
    for reg, v in collected.items():
        keep, groups = [], collections.defaultdict(list)
        for e in v["edges"]:
            (groups[e["_split"][:2]] if e.get("_split") else keep).append(e)
        for ps in groups.values():
            ps.sort(key=lambda e: e["_split"][2])
            run = [ps[0]]
            for nx in ps[1:]:
                cur = run[-1]
                q = _k5(*cur["b"])
                if (nx["_split"][2] == cur.get("_hi", cur["_split"][2]) + 1 and q == _k5(*nx["a"]) and ends[q] == 2
                        and q not in others_at and cur.get("kv") == nx.get("kv") and cur.get("par") == nx.get("par")):
                    run[-1] = dict(cur, b=nx["b"], path=cur["path"] + nx["path"][1:], _hi=nx["_split"][2],
                                   **{k: cur.get(k, 0.0) + nx.get(k, 0.0) for k in KM_FIELDS if k in cur or k in nx})
                    n_heal += 1
                else:
                    run.append(nx)
            for e in run:
                if not (e["_split"][2] == 0 and e.get("_hi", 0) == e["_split"][3] - 1):
                    n_left += 1
                keep.append({k: round(x, 3) if k in KM_FIELDS else x
                             for k, x in e.items() if k not in ("_split", "_hi")})
        live = set()
        for e in keep:
            live.add(_k5(*e["a"]))
            live.add(_k5(*e["b"]))
        nodes = []
        for n in v["nodes"]:
            if n.get("_split_node"):
                if _k5(n["lat"], n["lon"]) not in live:
                    continue
                n = {k: x for k, x in n.items() if k != "_split_node"}
            nodes.append(n)
        out[reg] = dict(v, nodes=nodes, edges=keep)
    n_nodes_left = sum(1 for v in out.values() for n in v["nodes"] if "_jct_split_" in str(n.get("id")))
    return out, {"n_joints_healed": n_heal, "n_pieces_left": n_left, "n_split_nodes_left": n_nodes_left}


def _copies_by_uid(collected: Dict[str, dict]):
    by: Dict[str, Dict[str, List[int]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    for reg, v in collected.items():
        for i, n in enumerate(v["nodes"]):
            if n.get("sub") and n.get("uid"):
                by[n["uid"]][reg].append(i)
    ends = {reg: collections.Counter(_k5(*e[x]) for e in v["edges"] if not e.get("tie") for x in ("a", "b"))
            for reg, v in collected.items()}
    return {u: r for u, r in by.items() if len(r) > 1}, ends


def _keeper(regs, nodes, owner_of) -> str:
    """残す(寄せる先の)地域: 領土の地域。写しの中に無ければ REGIONS の順の最初。"""
    order = {r: k for k, r in enumerate(REGIONS)}
    n = nodes[regs[0]]
    own = owner_of(n["lat"], n["lon"])
    return own if own in regs else min(regs, key=lambda r: (order.get(r, 99), r))


def align_substation_copies(collected: Dict[str, dict], owner_of=None) -> Tuple[Dict[str, dict], dict]:
    """介入#75: 同じ設備の写しで、どちらにも枝があるのに点の位置が違うものを、1 つの点に寄せる。"""
    if owner_of is None:
        from src.powerflow.region_attribution import area_of_coord as owner_of
    by, ends = _copies_by_uid(collected)
    at: Dict[str, Dict[tuple, set]] = {
        reg: collections.defaultdict(set) for reg in collected}
    for reg, v in collected.items():
        for n in v["nodes"]:
            if n.get("sub"):
                at[reg][_k5(n["lat"], n["lon"])].add(n.get("uid") or n["id"])
    move: Dict[str, Dict[tuple, tuple]] = collections.defaultdict(dict)
    rows = []
    for uid, regs in sorted(by.items()):
        for isl in sorted({ISLANDS.get(r, r) for r in regs}):
            first = {r: collected[r]["nodes"][ix[0]] for r, ix in regs.items()}
            live = [r for r in regs if ISLANDS.get(r, r) == isl
                    and ends[r][_k5(first[r]["lat"], first[r]["lon"])]]
            if len(live) < 2:
                continue
            keep = _keeper(live, first, owner_of)
            t = _k5(first[keep]["lat"], first[keep]["lon"])
            for r in live:
                c = _k5(first[r]["lat"], first[r]["lon"])
                if c == t or _m(c, t) > END_GAP_MAX_M or len(at[r][c]) > 1:
                    continue
                move[r][c] = t
                rows.append([first[r]["id"], first[keep]["id"], round(_m(c, t))])
    out = {}
    for reg, v in collected.items():
        mv = move.get(reg)
        if not mv:
            out[reg] = v
            continue
        nodes = [dict(n, lat=mv[c][0], lon=mv[c][1]) if (c := _k5(n["lat"], n["lon"])) in mv and n.get("sub") else n
                 for n in v["nodes"]]
        edges = []
        for e in v["edges"]:
            a, b = mv.get(_k5(*e["a"])), mv.get(_k5(*e["b"]))
            edges.append(dict(e, a=list(a or e["a"]), b=list(b or e["b"])) if a or b else e)
        out[reg] = dict(v, nodes=nodes, edges=edges)
    return out, {"n_aligned": len(rows), "aligned": rows}


def drop_bare_substation_copies(collected: Dict[str, dict], owner_of=None) -> Tuple[Dict[str, dict], dict]:
    """介入#75: 枝の無い変電所の写しを消す。同じ設備の点が別の地域に残るときだけ。"""
    if owner_of is None:
        from src.powerflow.region_attribution import area_of_coord as owner_of
    by, ends = _copies_by_uid(collected)
    gone: Dict[str, set] = collections.defaultdict(set)
    rows = []
    for uid, regs in sorted(by.items()):
        first = {r: collected[r]["nodes"][ix[0]] for r, ix in regs.items()}
        live = [r for r in regs if ends[r][_k5(first[r]["lat"], first[r]["lon"])]]
        keep = live or [_keeper(list(regs), first, owner_of)]
        for r, ix in regs.items():
            if r not in keep:
                gone[r].update(ix)
                rows.append([first[r]["id"], first[keep[0]]["id"]])
    out = {reg: (dict(v, nodes=[n for i, n in enumerate(v["nodes"]) if i not in gone[reg]]) if gone.get(reg) else v)
           for reg, v in collected.items()}
    return out, {"n_dropped": sum(len(x) for x in gone.values()), "dropped": rows}


FRAGMENT_COPY_M = 200.0        # 塊の頂点と、本系統の写しの線形との食い違いの上限(端を結ぶ点の選び方の差まで)


def _to_path_m(q: tuple, path: list) -> float:
    """点 q から折れ線 path までの距離(m)。"""
    kx, ky = 111320.0 * math.cos(math.radians(q[0])), 110950.0
    best = float("inf")
    xy = [((p[1] - q[1]) * kx, (p[0] - q[0]) * ky) for p in path]
    for (x1, y1), (x2, y2) in zip(xy, xy[1:] or xy):
        dx, dy = x2 - x1, y2 - y1
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 == 0 else max(0.0, min(1.0, -(x1 * dx + y1 * dy) / l2))
        best = min(best, math.hypot(x1 + t * dx, y1 + t * dy))
    return best


def drop_copied_fragments(collected: Dict[str, dict], main_by_island=None) -> Tuple[Dict[str, dict], dict]:
    """介入#75: 本系統につながっていない塊のうち、全部の線が、ほかの地域のファイルから本系統に入っているものを消す。

    地域の抜き出しの矩形の端では、同じ線が、片方のファイルでは変電所に着き、もう片方では着かない(その変電所がファイルに
    入っていないため)。端の点が 600 m 以上違うと #59・#60 では寄らず、線だけの塊が残る。周波数の分からない線は、
    50 Hz と 60 Hz の両方の網に入り、違うほうの網で塊になる(合っているほうの網には同じ線が本系統として入っている)。
    同じ線かどうかは、もとの地物の番号(枝の ways)と、塊の頂点が写しの線形から FRAGMENT_COPY_M 以内にあることで見る。
    1 本でも写しの無い線があれば、塊の全体を残す(同じ way の切れ残りは写しではない)。
    """
    if main_by_island is None:
        from src.powerflow.connectivity import compute_connectivity
        main_by_island = compute_connectivity(
            [dict(n, region=r) for r, v in collected.items() for n in v["nodes"]],
            [e for v in collected.values() for e in v["edges"]])["main_by_island"]
    twin = collections.defaultdict(list)               # 地物の番号 → 本系統の枝(地域, 線形)
    par: Dict[tuple, tuple] = {}

    def find(x):
        while par.setdefault(x, x) != x:
            par[x] = par[par[x]]
            x = par[x]
        return x
    frag = []
    for reg, v in collected.items():
        isl = ISLANDS.get(reg, reg)
        main = main_by_island.get(isl, set())
        for i, e in enumerate(v["edges"]):
            if e.get("tie") or not e.get("a") or not e.get("b"):
                continue
            a, b = _k5(*e["a"]), _k5(*e["b"])
            if a in main and b in main:
                for w in e.get("ways") or ():
                    twin[w].append((reg, [a] + _pts(e) + [b] if len(e.get("path") or []) > 2 else [a, b]))
            elif a not in main and b not in main:
                par[find((isl, a))] = find((isl, b))
                frag.append((isl, a, reg, i))
    comp = collections.defaultdict(list)
    for isl, a, reg, i in frag:
        comp[find((isl, a))].append((reg, i))

    def copied(reg, e) -> bool:
        paths = []
        for w in e["ways"]:
            other = [p for r, p in twin.get(w, ()) if r != reg]
            if not other:
                return False
            paths += other
        return all(min(_to_path_m(q, p) for p in paths) <= FRAGMENT_COPY_M for q in _pts(e))
    gone = collections.defaultdict(set)
    rows = []
    for members in comp.values():
        real = [(reg, collected[reg]["edges"][i]) for reg, i in members if collected[reg]["edges"][i].get("ways")]
        if not real or not all(copied(reg, e) for reg, e in real):
            continue
        for reg, i in members:
            gone[reg].add(i)
        reg, e = real[0]
        rows.append({"region": reg, "a": list(e["a"]), "b": list(e["b"]), "n_edges": len(members),
                     "name": e.get("name") or "", "kv": e.get("kv")})
    out = {}
    n_nodes = 0
    for reg, v in collected.items():
        if not gone.get(reg):
            out[reg] = v
            continue
        edges = [e for i, e in enumerate(v["edges"]) if i not in gone[reg]]
        was = {_k5(*e[x]) for i, e in enumerate(v["edges"]) if i in gone[reg] for x in ("a", "b")}
        live = {_k5(*e[x]) for e in edges for x in ("a", "b")}
        nodes = [n for n in v["nodes"] if n.get("sub") or (c := _k5(n["lat"], n["lon"])) not in was or c in live]
        n_nodes += len(v["nodes"]) - len(nodes)
        out[reg] = dict(v, nodes=nodes, edges=edges)
    return out, {"n_fragments": len(rows), "n_edges": sum(len(x) for x in gone.values()), "n_nodes": n_nodes, "rows": rows}


def drop_covered_copies(collected: Dict[str, dict]) -> Tuple[Dict[str, dict], dict]:
    """介入#75: 全体がほかの地域の枝と重なり、消してもつながりの変わらない写しを消す。

    区切りをそろえる #60 は、電圧の違う線が同じ鉄塔を通る頂点では区切らない(同じ座標に電圧の違う点ができるため)。
    抜き出しの矩形の端がそこに当たる写しは、#58 でまとまらずに残り、同じ回線を 2 回数えてしまう
    (例: 六地蔵—本巣の 275 kV が、関西と中部の両方から 121 km ずつ入っていた)。
    同じ線かどうかは、もとの地物の番号(ways)・電圧(どちらかが不明なら合うものとする)・線形(FRAGMENT_COPY_M 以内)で見る。
    相手の線形には、枝を結ぶ点まで(変電所の構内の区間)を足して測る。変電所が片方の抜き出しにしか無いと、もう片方の
    写しにだけ構内の頂点が残るため(例: 飛騨新幹線の北笹津変電所、北一宮南岐阜線の川島変電所)。同じ理由で、先に
    何も着いていない端の側の頂点は、相手の枝が着く変電所の点から END_GAP_MAX_M(#59 と同じ)以内なら、線形から離れていても
    よい(例: 讃岐鳴門線の讃岐変電所の北の鉄塔)。残りの頂点が 2 つ以上、線形の上にあることを条件にする。
    消すのは、両端がどちらも次のどれかのときだけ: 先に同じ電圧の枝が無い端(変電所でもない)、または、重なる相手の枝の
    端でもある点。
    """
    alive: Dict[tuple, tuple] = {}
    by_way = collections.defaultdict(set)
    deg = collections.defaultdict(collections.Counter)        # (島, 点) → 電圧 → 枝の端の数
    subs, unknown = set(), set()                              # 変電所のある所と、電圧の分からない点のある所
    for reg, v in collected.items():
        isl = ISLANDS.get(reg, reg)
        subs |= {(isl, _k5(n["lat"], n["lon"])) for n in v["nodes"] if n.get("sub")}
        unknown |= {(isl, _k5(n["lat"], n["lon"])) for n in v["nodes"] if not n.get("kv")}
        for i, e in enumerate(v["edges"]):
            if e.get("tie") or not e.get("a") or not e.get("b"):
                continue
            a, b, kv = _k5(*e["a"]), _k5(*e["b"]), float(e.get("kv") or 0)
            deg[(isl, a)][kv] += 1
            deg[(isl, b)][kv] += 1
            if e.get("ways") and a != b:                      # 頂点が両端だけの枝は path を持たない(_pts は両端を返す)
                path = _pts(e)
                first, last = _ends_by_side(e, path)
                alive[(reg, i)] = (isl, a, b, path, tuple(e["ways"]), kv, [first, *path, last])
                for w in e["ways"]:
                    by_way[(isl, w)].add((reg, i))

    def km(path) -> float:
        return sum(_m(p, q) for p, q in zip(path, path[1:])) / 1000.0

    def dangling(isl, p, kv) -> bool:
        """この枝のほかに、同じ電圧の枝が着いていない、変電所でない点か。

        電圧の分からない枝は、そこに別の電圧の枝も着いていれば数えない(どちらの続きか決まらない。例: 下関小月線の端の鉄塔)。
        電圧の分からない点が同じ座標にあれば、枝はそちらに着いていて(介入#86)、この枝の続きではない(例: 相生線の東の端)。
        """
        here = deg[(isl, p)]
        other = (isl, p) in unknown or any(c for k, c in here.items() if k not in (kv, 0.0))
        n = sum(c for k, c in here.items() if kv == 0 or k == kv or (k == 0 and not other))
        return n <= 1 and (isl, p) not in subs
    gone = collections.defaultdict(set)
    rows = []
    for key in sorted(alive, key=lambda k: (km(alive[k][3]), k)):
        isl, a, b, path, ways, kv, _ = alive[key]
        twins = []
        for w in ways:
            other = [k for k in by_way[(isl, w)] if k[0] != key[0] and k in alive
                     and (kv == 0 or alive[k][5] in (kv, 0.0))]
            if not other:
                break
            twins += other
        else:
            ends = {p for k in twins for p in alive[k][1:3]}
            lines = [alive[k][6] for k in dict.fromkeys(twins)]
            if not all(p in ends or dangling(isl, p, kv) for p in (a, b)):
                continue
            on = [min(_to_path_m(q, x) for x in lines) <= FRAGMENT_COPY_M for q in path]
            if not all(on):
                yards = [p for p in ends if (isl, p) in subs]
                near = [any(_m(q, s) <= END_GAP_MAX_M for s in yards) for q in path]
                first, last = alive[key][6][0], alive[key][6][-1]
                i, j = 0, len(path) - 1                       # 先に何も着いていない端から、線形の上の最初の頂点まで
                while i < j and not on[i] and near[i] and dangling(isl, first, kv):
                    i += 1
                while j > i and not on[j] and near[j] and dangling(isl, last, kv):
                    j -= 1
                if j - i < 1 or not all(on[i:j + 1]):
                    continue
            del alive[key]
            deg[(isl, a)][kv] -= 1
            deg[(isl, b)][kv] -= 1
            gone[key[0]].add(key[1])
            e = collected[key[0]]["edges"][key[1]]
            rows.append({"region": key[0], "a": list(a), "b": list(b), "km": round(km(path), 3),
                         "name": e.get("name") or "", "kv": e.get("kv"), "of": sorted({k[0] for k in twins})})
    out = {}
    for reg, v in collected.items():
        if not gone.get(reg):
            out[reg] = v
            continue
        isl = ISLANDS.get(reg, reg)
        was = {_k5(*e[x]) for i, e in enumerate(v["edges"]) if i in gone[reg] for x in ("a", "b")}
        nodes = [n for n in v["nodes"] if n.get("sub") or (c := _k5(n["lat"], n["lon"])) not in was
                 or sum(deg[(isl, c)].values()) > 0]
        out[reg] = dict(v, nodes=nodes, edges=[e for i, e in enumerate(v["edges"]) if i not in gone[reg]])
    return out, {"n_edges": len(rows), "km": round(sum(r["km"] for r in rows), 1), "rows": rows}


def drop_idle_junctions(collected: Dict[str, dict]) -> Tuple[Dict[str, dict], dict]:
    """介入#75: 写しの枝を落としたあとに残った、どの線も着かない分岐点を消す。

    正典の枝は座標と電圧で点を指す(connectivity.pick_class)。同じ座標に電圧の違う点が並ぶ所では、片方の電圧の写しの
    枝だけが落ちると、その電圧の点だけが残る。座標には別の電圧の線が着いているので、座標だけを見る #58 では消えない。
    変電所の点は、線が無くても設備としてあるので残す。
    """
    from src.powerflow.connectivity import pick_class
    classes = collections.defaultdict(set)                    # (島, 点) → そこにある点の電圧
    for reg, v in collected.items():
        for n in v["nodes"]:
            classes[(ISLANDS.get(reg, reg), _k5(n["lat"], n["lon"]))].add(round(float(n.get("kv") or 0), 1))
    every = {isl for isl, _ in classes}
    used = set()
    for reg, v in collected.items():
        for e in v["edges"]:
            for q in (e.get("a"), e.get("b")):
                if not q:
                    continue
                for isl in every if e.get("tie") else (ISLANDS.get(reg, reg),):     # 連系線の相手の端は別の島にある
                    k = (isl, _k5(*q))
                    if k in classes:
                        used.add((*k, pick_class(e.get("kv"), classes[k])))
    out, rows = {}, []
    for reg, v in collected.items():
        idle = {i for i, n in enumerate(v["nodes"]) if not n.get("sub") and (
            ISLANDS.get(reg, reg), _k5(n["lat"], n["lon"]), round(float(n.get("kv") or 0), 1)) not in used}
        rows += [v["nodes"][i]["id"] for i in sorted(idle)]
        out[reg] = dict(v, nodes=[n for i, n in enumerate(v["nodes"]) if i not in idle]) if idle else v
    return out, {"n_nodes": len(rows), "nodes": rows}


def fold_same_place(collected: Dict[str, dict], owner_of=None) -> Tuple[Dict[str, dict], dict]:
    """介入#75: 同じ同期系で、座標も電圧も同じ点の行を 1 つにまとめる。

    同じ点が 2 行になるのは、変電所の「電圧の分からない母線」に電圧が決まったとき(同じ変電所の行が並ぶ)、線の端が
    地域ごとに違う点に結ばれたとき(変電所の行と分岐点の行が並ぶ)、枝が両方の地域に残ったとき(分岐点の行が並ぶ)。
    枝は座標と電圧で点を指すので、2 行あっても線は増えない。けれども潮流の網は、先に並ぶ行の名前と性質を取る。
    分岐点の行が先に並ぶ変電所は分岐点として扱われ、需要が配られない(豊島 275 kV・蔵前・芳賀・宝積寺で起きた)。

    残すのは、分岐点より変電所の行、領土の地域の行、先に並ぶ行の順。番号(uid)の違う変電所が同じ座標にあるときは
    別の設備なので、どちらも残す。
    """
    if owner_of is None:
        from src.powerflow.region_attribution import area_of_coord as owner_of
    at: Dict[tuple, list] = collections.defaultdict(list)     # (島, 点, 電圧) → [(地域, 番目)]
    for reg, v in collected.items():
        for i, n in enumerate(v["nodes"]):
            at[(ISLANDS.get(reg, reg), _k5(n["lat"], n["lon"]), round(float(n.get("kv") or 0), 1))].append((reg, i))
    made: Dict[tuple, dict] = {}
    gone: Dict[str, set] = collections.defaultdict(set)
    rows = []
    for (_isl, q, _kv), here in at.items():
        if len(here) < 2:
            continue
        node = {k: collected[k[0]]["nodes"][k[1]] for k in here}
        own = owner_of(*q)
        here = sorted(here, key=lambda k: k[0] != own)        # 並べ替えは安定。領土の地域が先、あとは元の並び
        sites: Dict[str, list] = {}
        for k in here:
            if node[k].get("sub"):
                sites.setdefault(node[k].get("uid") or node[k]["id"], []).append(k)
        points = [k for k in here if not node[k].get("sub")]
        groups = list(sites.values()) or [[]]
        groups[0] = groups[0] + points
        for keep, *rest in groups:
            if not rest:
                continue
            rec = dict(node[keep])
            for k in rest:
                n = node[k]
                if n.get("plants"):
                    rec["plants"] = list(dict.fromkeys([*(rec.get("plants") or ()), *n["plants"]]))
                if n.get("src"):
                    rec["src"] = {**n["src"], **(rec.get("src") or {})}
                gone[k[0]].add(k[1])
            if rec.get("no_transformer") and not all(node[k].get("no_transformer") for k in rest if node[k].get("sub")):
                del rec["no_transformer"]
            made[keep] = rec
            rows.append([node[keep]["id"], *(node[k]["id"] for k in rest)])
    touched = set(gone) | {reg for reg, _ in made}
    out = {reg: (dict(v, nodes=[made.get((reg, i), n) for i, n in enumerate(v["nodes"]) if i not in gone[reg]])
                 if reg in touched else v) for reg, v in collected.items()}
    return out, {"n_folded": sum(len(x) for x in gone.values()), "folded": rows}


def merge_region_copies(collected: Dict[str, dict], *, splits: bool = None, ends: bool = None,
                        subs: bool = None, log=lambda s: None) -> Tuple[Dict[str, dict], dict]:
    """地域ごとの正典の写しをまとめる全部の手順(#75 → #60 → #59 → #58 → #60 の戻し → #75)。戻り値の 2 つ目は帳簿。"""
    splits = SPLIT_ALIGN_DEFAULT if splits is None else splits
    ends = END_ALIGN_DEFAULT if ends is None else ends
    subs = SUBSTATION_COPIES_DEFAULT if subs is None else subs
    led_ends = led_splits = led_subs = None
    if subs:
        collected, led_subs = align_substation_copies(collected)
        log(f"  介入#75 substation-copies: 同じ設備の写しの点 {led_subs['n_aligned']} を寄せた")
    if splits:                                        # 区切りの違う写しの区切りをそろえる(#59・#58 の前)
        collected, led_splits = align_copy_splits(collected)
        log(f"  介入#60 region-dedup-splits: 枝 {led_splits['n_edges_split']} を {led_splits['n_pieces']} 本に区切り、"
            f"点 {led_splits['n_nodes_made']} を作った(電圧の違う頂点 {led_splits['n_points_skipped_kv']}・"
            f"島の違う区切り {led_splits['n_skipped_island']} は区切らない)")
    if ends:                                          # 端を結ぶ点だけが違う写しの端の点を寄せてから、#58 でまとめる
        collected, led_ends = align_copy_ends(collected)
        log(f"  介入#59 region-dedup-ends: 端の点 {led_ends['n_points_aliased']} を寄せ、枝の端 "
            f"{led_ends['n_edge_ends_repointed']} を書き換え、両端が同じ点になった枝 {led_ends['n_edges_collapsed']} を消した")
    collected, led = dedup_region_copies(collected)
    if led_ends is not None:
        led["ends"] = led_ends
    if led_splits is not None:
        collected, led_heal = heal_copy_splits(collected)
        led_splits.update(led_heal)
        led["splits"] = led_splits
        log(f"  介入#60 region-dedup-splits: 継ぎ目 {led_heal['n_joints_healed']} をつなぎ直し、"
            f"区切りの点 {led_heal['n_split_nodes_left']} が残った")
    if led_subs is not None:
        collected, led_bare = drop_bare_substation_copies(collected)
        collected, led_frag = drop_copied_fragments(collected)
        collected, led_cover = drop_covered_copies(collected)
        collected, led_bare2 = drop_bare_substation_copies(collected)
        collected, led_idle = drop_idle_junctions(collected)
        collected, led_same = fold_same_place(collected)
        led["substations"] = {**led_subs, "n_dropped": led_bare["n_dropped"] + led_bare2["n_dropped"],
                              "dropped": led_bare["dropped"] + led_bare2["dropped"]}
        led["fragments"] = led_frag
        led["covered"] = led_cover
        led["idle_junctions"] = led_idle
        led["same_place"] = led_same
        log(f"  介入#75 copied-fragments: 本系統に写しのある塊 {led_frag['n_fragments']}(枝 {led_frag['n_edges']}・"
            f"点 {led_frag['n_nodes']})を消した")
        log(f"  介入#75 covered-copies: ほかの地域の枝に全部重なる写し {led_cover['n_edges']} 本・{led_cover['km']} km を消した")
        log(f"  介入#75 substation-copies: 枝の無い写し {led['substations']['n_dropped']} を消した")
        log(f"  介入#75 idle-junctions: 線の着かなくなった分岐点 {led_idle['n_nodes']} を消した")
        log(f"  介入#75 same-place: 座標も電圧も同じ点の行 {led_same['n_folded']} を、残す行にまとめた")
    log(f"  介入#58 region-dedup: 写し {led['n_groups']} 組・枝 {led['n_edges_dropped']}・点 {led['n_nodes_dropped']} を落とし、"
        f"電圧を写しから補った枝 {led['n_kv_filled']}")
    return collected, led
