"""発電機の出力を、公表されているユニット別の発電実績で置く(介入 #63・日別断面で既定 ON・2026-11-14).

日別断面は、区域の発電を燃料別の実績の合計に合わせ、燃料の中は容量の比で発電機に配っている。どの発電所が
動いているかは入っていない。OCCTO の「ユニット別発電実績公開システム」は、認可出力 10 万 kW 以上のユニットの
30 分ごとの発電量を前日分まで公表している(2026-11-10 に確かめた。468 ユニット・265 発電所)。

ここでは発電所ごとに合算し、名前でモデルの発電機に結び、その出力を観測の値にする。結べない発電所と、
公表に無い小さい発電機は、これまでどおり燃料別の実績の残りを容量の比で受け持つ(scripts/export_day_flows.py)。

層の扱い: ユニット別の発電実績は公表値(observed・速報値)。名前の結びはこのモジュールの判断(derived)で、
結んだ相手と結び方を帳簿に残す。生の CSV は data/external(git の外)に置き、再配布しない。
出典: 電力広域的運営推進機関 ユニット別発電実績公開システム。
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path

# 日別断面(scripts/export_day_flows.py)の既定。その日の原本が置き場に無ければ当たらない(毎時の処理が日に 1 回取る)。
# 2026-11-09・11-13 の 2 日で確かめて既定 ON にした(docs/reports/sync_scoreboard_2026-11-10.md §12)。
# 無効化: --no-unit-actuals / 環境変数 AJG_UNIT_ACTUALS=0
UNIT_ACTUALS_DEFAULT = os.environ.get("AJG_UNIT_ACTUALS", "1") != "0"
TABLE_PATH = Path(__file__).resolve().parents[2] / "config" / "hks_plant_aliases.yaml"

AREA_ZONE = {"北海道": "hokkaido", "東北": "tohoku", "東京": "tokyo", "中部": "chubu", "北陸": "hokuriku",
             "関西": "kansai", "中国": "chugoku", "四国": "shikoku", "九州": "kyushu", "沖縄": "okinawa"}
# 公表の「発電方式・燃種」→ モデルの燃料の組(scripts/export_day_flows.py の _GEN_FUEL_MAP の鍵)。空欄は None(相手の種別に従う)
FUEL_GROUP = {"原子力": "nuclear", "火力(ガス)": "gas", "火力(石炭)": "coal", "火力(石油)": "oil", "水力": "hydro", "その他": "other"}
_OWNERS = ("株式会社", "(株)", "電源開発", "東京電力", "JERA", "関西電力", "中部電力", "東北電力", "九州電力", "中国電力",
           "四国電力", "北陸電力", "北海道電力", "沖縄電力", "相馬共同火力発電", "常磐共同火力", "共同火力発電", "共同火力")
_TAILS = ("原子力発電所", "火力発電所", "水力発電所", "発電所", "パワーステーション", "原子力", "火力")


def plain(s: str) -> str:
    """全角半角と空白だけをそろえた名前。対応表を引く鍵。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(s or "")))


def full_name(s: str) -> str:
    """会社名と号機だけを落とした名前。「火力」「水力」は残すので、鹿島火力発電所と鹿島発電所を分けられる。"""
    s = plain(s).replace("ヶ", "ケ").replace("ｹ", "ケ")           # 袖ケ浦 と 袖ヶ浦
    s = re.sub(r"\((東北|東京|中部|北陸|関西|中国|四国|九州|北海道|沖縄)\)$", "", s)   # 「田子倉発電所(東北)」
    for w in _OWNERS:
        s = s.replace(w, "")
    # 号機・系列・軸の印を落とす: 「新1号機」「第2号機」「4号系列」「1号」「GT2号」「3G」「第1号1軸」
    s = re.sub(r"(新|第|GT)?[0-9]+号((機|系列)|[0-9]*軸)?.*$", "", s)
    return re.sub(r"[0-9]+G$", "", s)


def norm_name(s: str) -> str:
    """発電所の名前を、比べるための形にそろえる(全角半角・空白・会社名・「発電所」などの語尾・号機)。"""
    s = full_name(s)
    changed = True
    while changed:
        changed = False
        for t in _TAILS:
            if s.endswith(t) and len(s) > len(t):
                s = s[: -len(t)]
                changed = True
    return s


def load_day(paths: list[Path], day: dt.date) -> dict:
    """その日の発電所ごとの 1 時間値。{(区域, 発電所名): {"mw": [24 個], "units": {号機: (燃料の組か None, [24 個])}}}。

    CSV の列は「00:30[kWh]」〜「24:00[kWh]」(コマの終わりの時刻、30 分の発電量)。h 時台 = h:30 と (h+1):00 のコマ。
    同じ日が複数のファイルにあれば、あとのファイル(名前の順)の値を採る(速報値の差し替え)。
    燃料は号機ごとに持つ。富山新港のように、石炭・ガス・石油の号機が 1 つの発電所名で並ぶことがある。
    """
    tgt = day.strftime("%Y/%m/%d")
    units: dict = {}
    for p in sorted(paths):
        with open(p, encoding="utf-8-sig", newline="") as f:
            rd = csv.reader(f)
            hdr = next(rd, None)
            if not hdr or "対象日" not in hdr:
                continue
            i_day, i_area, i_plant, i_unit, i_fuel = (hdr.index(k) for k in ("対象日", "エリア", "発電所名", "ユニット名", "発電方式・燃種"))
            slot = {h[:5]: i for i, h in enumerate(hdr) if re.match(r"\d{2}:\d{2}\[kWh\]", h)}
            for r in rd:
                if len(r) <= i_day or r[i_day] != tgt:
                    continue
                zone = AREA_ZONE.get(r[i_area])
                if not zone:
                    continue
                mw = []
                for h in range(24):
                    a, b = r[slot[f"{h:02d}:30"]], r[slot[f"{h + 1:02d}:00"]]
                    try:
                        mw.append((float(a) + float(b)) / 1000.0)      # 30 分の kWh 2 コマ → その 1 時間の平均 MW
                    except ValueError:
                        mw.append(None)
                units[(zone, r[i_plant], r[i_unit])] = (unicodedata.normalize("NFKC", r[i_fuel]), mw)
    plants: dict = {}
    for (zone, plant, unit), (fuel, mw) in units.items():
        rec = plants.setdefault((zone, plant), {"mw": [None] * 24, "units": {}})
        rec["units"][unit] = (FUEL_GROUP.get(fuel), mw)
        for h, v in enumerate(mw):
            if v is not None:
                rec["mw"][h] = (rec["mw"][h] or 0.0) + v
    return plants


def hks_dir(root: Path) -> Path:
    """原本の置き場。環境変数 AJG_HKS_DIR があればそこ(毎時の処理は本体のチェックアウトの置き場を渡す)。"""
    return Path(os.environ.get("AJG_HKS_DIR") or (root / "data" / "external" / "occto" / "hks"))


def find_files(root: Path) -> list[Path]:
    return sorted(hks_dir(root).glob("hks_*.csv"))


def load_table(path: Path = TABLE_PATH) -> list[dict]:
    """公表の発電所 → 発電所の層の対応表(config/hks_plant_aliases.yaml)の行。無ければ空。"""
    if not Path(path).exists():
        return []
    import yaml
    return (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("aliases") or []


def table_tag(path: Path = TABLE_PATH) -> str:
    """対応表の中身の印(説明の書き直しでは変わらない)。日別断面を使い回してよいかの判定に使う。"""
    rows = [{k: v for k, v in row.items() if k in ("zone", "plant", "units", "hks", "island")} for row in load_table(path)]
    return hashlib.sha1(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:8]


def published_names(row: dict) -> list[str]:
    """対応表の 1 行に入っている公表の発電所名。1 つなら文字列でもよい。"""
    return [row["hks"]] if isinstance(row["hks"], str) else list(row["hks"])


def load_aliases(path: Path) -> dict:
    """対応表の、名前だけの形 {(区域, 公表の発電所名): モデルの発電機の名前}。網の番号を持たない読み手(ajg-lfc)が使う。"""
    return {(row["zone"], name): row["model"] for row in load_table(path) if row.get("model") for name in published_names(row)}


_THERMAL = {"gas", "coal", "oil", "biomass", "waste", "geothermal", "unknown"}
# 公表の燃料の組 → 結んでよいモデルの種別。火力どうしは、混焼や転換で書き方が揺れるので分けない
_COMPAT = {"nuclear": {"nuclear"}, "hydro": {"hydro"}, "gas": _THERMAL, "coal": _THERMAL, "oil": _THERMAL,
           "other": _THERMAL, None: _THERMAL}
CONTAINS_MIN_LEN = 3       # 短い名前の「含む」は取り違えやすい(船町 → 山川入船町指宿市発電所)
CAP_RATIO = 1.25           # 観測の最大の合計が、相手の容量のこの倍を超えたら結ばない(奥美濃 → 奥美濃所内水力)


def _gen_zone(net) -> dict:
    """発電機の番号 → 区域。会社や公表のエリアで決めたもの(zone_src)があればそれ、無ければ母線の区域。"""
    z = net.gen["bus"].map(net.bus["zone"])
    if "zone_src" in net.gen.columns:
        src = net.gen["zone_src"]
        z = z.where(~(src.notna() & (src != "")), src)
    return z.to_dict()


def match_plants(net, plants: dict, island: str, table: list[dict] | None = None) -> tuple[dict, list]:
    """公表の発電所を、この島の網の発電機に結ぶ。

    返り値 (pins, ledger)。pins = {(区域, 発電所名) か (区域, 発電所名, 号機): [発電機の番号, …]}。
    ledger は発電所ごとの結び方 {"zone", "hks", "how", "model", "why"}。

    1. table = 対応表(load_table)にある発電所は、書いてある発電所の番号(net.gen の plant_id)の発電機に結ぶ。
       番号の無い行は「層に無い」と確かめたもので、結ばない。番号の発電機がこの網に無ければ、同じ名前・同じ区域のものを探す。
    2. 対応表に無い発電所(新しく公表に出たもの)は、名前で探す。full = 会社名と号機を落とした名前が同じ → exact = 「火力」
       「発電所」などの語尾も落として同じ → contains = 片方がもう片方を含む(3 字以上)、の順。どの段でも、区域が同じで、
       燃料が食い違わず、観測の最大(その発電機に先に結んだ分との合計)が容量の CAP_RATIO 倍以内の相手だけを見る。
       違う発電所が 2 つ以上残れば結ばない。
    結べない発電所の分は、これまでどおり燃料別の実績の残りとして容量の比で配られる。名前だけで結んでいたときは、姉崎火力の
    ような同じ名前の別の発電所や、語尾だけが違う発電所に、火力の値を載せていた(2026-12-26)。
    """
    from src.powerflow.full_from_built import ISLAND_OF
    rows = {(r["zone"], plain(name)): r for r in table or [] for name in published_names(r)}
    g, zone_of = net.gen[net.gen.in_service], _gen_zone(net)
    ids = g["plant_id"] if "plant_id" in g.columns else g["name"]
    sites: dict = {}                     # 発電所の番号 → {gens, names, type, zone, cap, room}
    for gi, pid, nm, typ, cap in zip(g.index, ids, g["name"].astype(str), g["type"].astype(str), g["max_p_mw"]):
        st = sites.setdefault(str(pid), {"gens": [], "names": set(), "types": set(), "zones": set(), "cap": 0.0})
        st["gens"].append(int(gi))
        st["names"].add(nm)
        st["types"].add(typ)
        st["zones"].add(zone_of[gi])
        st["cap"] += max(float(cap or 0.0), 0.0)
    room = {pid: CAP_RATIO * st["cap"] for pid, st in sites.items()}

    def peak(units):
        return max((sum(v[h] or 0.0 for _f, v in units) for h in range(24)), default=0.0)

    def named(name, zone):
        return [pid for pid, st in sites.items() if name in st["names"] and zone in st["zones"]]

    mine = {}
    for key in sorted(plants):
        row = rows.get((key[0], plain(key[1])))
        if ((row or {}).get("island") or ISLAND_OF.get(key[0], (None,))[0]) == island:
            mine[key] = row
    pins, found = {}, {}

    def put(key, pids, how, units):
        pins[key] = [gi for pid in pids for gi in sites[pid]["gens"]]
        tot = sum(sites[pid]["cap"] for pid in pids) or 1.0
        for pid in pids:
            room[pid] -= peak(units) * sites[pid]["cap"] / tot
        rec = found.setdefault(key[:2], {"how": how, "model": set()})
        rec["model"] |= {n for pid in pids for n in sites[pid]["names"]}

    for key, row in mine.items():                       # 1. 対応表
        if row is None:
            continue
        units = plants[key]["units"]
        want = {plain(u): p for u, p in (row.get("units") or {}).items()}
        for name in (units if want else [None]):
            pids = want.get(plain(name)) if want else row.get("plant")
            pids = [pids] if isinstance(pids, str) else pids or []
            got = [p for p in pids if p in sites] or (named(row.get("model"), key[0]) if pids else [])
            if got:
                put(key if name is None else (*key, name), got, "table",
                    list(units.values()) if name is None else [units[name]])
    left = [k for k, row in mine.items() if row is None]
    taken = {f(k[1]) for k in mine for f in (full_name, norm_name)}
    for how in ("full", "exact", "contains"):            # 2. 名前
        f = full_name if how == "full" else norm_name
        by: dict = {}
        for pid, st in sites.items():
            for nm in st["names"]:
                by.setdefault(f(nm), set()).add(pid)
        for key in [k for k in left if k not in found]:
            n, units = f(key[1]), list(plants[key]["units"].values())
            if how != "contains":
                cand = by.get(n, set()) if n else set()
            elif len(n) < CONTAINS_MIN_LEN:
                continue
            else:                        # ほかの公表の発電所とそろえた名前が同じ相手は除く(新潟 と 東新潟 の取り違えを避ける)
                cand = {p for m, ps in by.items() if len(m) >= CONTAINS_MIN_LEN and (n in m or m in n) and m not in taken for p in ps}
            cand = [p for p in sorted(cand) if key[0] in sites[p]["zones"] and peak(units) <= room[p]
                    and any(sites[p]["types"] & _COMPAT[grp] for grp, _v in units)]
            if len(cand) == 1:
                put(key, cand, how, units)
            elif cand:
                found[key] = {"how": None, "model": set(), "why": "同じ名前の発電所が 2 つ以上"}
    ledger = []
    for key, row in mine.items():
        rec = found.get(key) or {"how": None, "model": set()}
        why = rec.get("why") or (None if rec["how"] else "対応表で、層に無いと確かめた" if row is not None and not _ids(row)
                                 else "対応表の発電所が、この網に無い" if row is not None else "名前の合う発電所が無い")
        ledger.append({"zone": key[0], "hks": key[1], "how": rec["how"], "model": sorted(rec["model"]) or None, "why": why})
    return pins, ledger


def _ids(row: dict) -> list[str]:
    """対応表の 1 行が指す発電所の番号。"""
    got = [*(row.get("units") or {}).values(), row.get("plant") or []]
    return sorted({p for x in got for p in ([x] if isinstance(x, str) else x)})


def pinned_at(net, pins: dict, plants: dict, h: int) -> dict:
    """h 時の {発電機の番号: (MW, {燃料の組: MW})}。発電所に発電機が複数結ばれていれば、容量の比で配る。

    燃料の組は公表の号機のもの。「その他」は、公表のエリアの実績では「火力(その他)」に入るので、ガスの組
    (LNG + その他)から引く。相手がバイオマスならバイオマス。公表が空欄なら、モデルの種別。
    """
    out: dict = {}
    for key, gis in pins.items():
        units = plants[key[:2]]["units"]
        caps = [max(float(net.gen.at[gi, "max_p_mw"] or 0.0), 0.0) for gi in gis]
        tot = sum(caps)
        for group, mw in ([units[key[2]]] if len(key) == 3 else units.values()):
            if mw[h] is None:
                continue
            for gi, c in zip(gis, caps):
                typ = str(net.gen.at[gi, "type"])
                fuel = group if group not in (None, "other") else typ if group is None or typ == "biomass" else "gas"
                part = max(mw[h], 0.0) * ((c / tot) if tot > 0 else 1.0 / len(gis))
                by = out.setdefault(gi, {})
                by[fuel] = by.get(fuel, 0.0) + part
    return {gi: (sum(by.values()), by) for gi, by in out.items()}


def apply_pins(net, pinned: dict) -> dict:
    """発電機の出力を観測の値にする。容量を超える値は容量を引き上げて載せ、引き上げた分を返す。"""
    raised = 0.0
    for gi, (mw, _fuel) in pinned.items():
        cap = float(net.gen.at[gi, "max_p_mw"] or 0.0)
        if mw > cap:
            raised += mw - cap
            net.gen.at[gi, "max_p_mw"] = mw
        net.gen.at[gi, "p_mw"] = mw
    return {"n": len(pinned), "mw": round(sum(v[0] for v in pinned.values()), 1), "raised_cap_mw": round(raised, 1)}


def rebalance_unpinned(net, zone: str, pinned: dict, export_mw: float = 0.0, off: tuple = ()) -> dict:
    """燃料別の実績が無い区域で、観測の無い発電機の出力を「需要 + 域外へ出す量 − 観測のある発電機の合計」に合わせ直す。

    容量比例の配分は区域の中で需要と釣り合わせる(balance_by_zone)。そこへ観測の出力を置くと二重になるので、
    残りの発電機を容量の比で配り直す。観測の合計がそれを超える区域では、残りは 0 になる。

    export_mw = 公表されている連系線の潮流から出した、域外へ出す量(出す向きが正。zone_closure.targets_at)。2026-12-26 まで
    これを見ていなかったので、東京へ送る東北では残りが 0 になり、足りない分(平均 3 GW)を、あとの収支合わせ(#62)が、
    観測を載せた発電機に載せ直していた。off = この時刻には出力の無い種別(夜の太陽光)。
    """
    gz = net.gen["bus"].map(net.bus["zone"])
    if "zone_src" in net.gen.columns:
        src = net.gen["zone_src"]
        gz = gz.where(~(src.notna() & (src != "")), src)
    zm = (gz == zone) & net.gen.in_service
    pin_sum = sum(mw for gi, (mw, _f) in pinned.items() if bool(zm.get(gi, False)))
    free = zm & ~net.gen.index.isin(list(pinned))
    load = float(net.load.loc[(net.load.bus.map(net.bus["zone"]) == zone) & net.load.in_service, "p_mw"].sum())
    caps = net.gen.loc[free, "max_p_mw"].astype(float).clip(lower=0.0).where(~net.gen.loc[free, "type"].isin(off), 0.0)
    rest = max(load + export_mw - pin_sum, 0.0)
    cap_sum = float(caps.sum())
    if cap_sum > 0:
        net.gen.loc[free, "p_mw"] = caps * min(rest / cap_sum, 1.0)
    return {"load_mw": round(load, 1), "export_mw": round(export_mw, 1), "pinned_mw": round(pin_sum, 1), "rest_mw": round(rest, 1)}
