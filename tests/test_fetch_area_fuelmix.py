"""scripts/fetch_area_fuelmix.py: 毎時の取り込みでは東北を取りに行かず、--date では取りに行く(2026-11-09)。

九州と公表 04 の時刻の印は 30 分のコマの終わり。30 分戻して時台に入れる(2026-12-26)。
"""
import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _mod():
    spec = importlib.util.spec_from_file_location("fetch_area_fuelmix", ROOT / "scripts" / "fetch_area_fuelmix.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _run(monkeypatch, tmp_path, argv):
    m = _mod()
    asked = []
    monkeypatch.setattr(m, "_get", lambda url: asked.append(url) or None)   # 網には出ない
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    monkeypatch.setattr(m, "fetch_kansai_today", lambda: (None, None))
    monkeypatch.setattr(m, "merge_kohyo04", lambda cur, date: None)
    monkeypatch.setattr(m, "STORE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["fetch_area_fuelmix.py", *argv])
    assert m.main() == 0
    return asked


def test_hourly_run_does_not_ask_tohoku(monkeypatch, tmp_path):
    asked = _run(monkeypatch, tmp_path, [])
    assert asked                                            # ほかのエリアは取りに行く
    assert not any("tohoku-epco" in u for u in asked)       # 東北の当月・前月のファイルはまだ無い


def test_dated_run_asks_tohoku(monkeypatch, tmp_path):
    asked = _run(monkeypatch, tmp_path, ["--date", "20260915"])
    assert any(u.endswith("eria_jukyu_202609_02.csv") for u in asked)


DAY = dt.date(2026, 12, 1)


def _month(marks, days=("2026/12/01",)):
    """1 日ぶんの 30 分値。値は、そのコマの始まりの時刻(時)。"""
    return "DATE,TIME,エリア需要,火力(LNG)\n" + "".join(f"{d},{hm},{v},{v / 2}\n" for d in days for hm, v in marks)


START = [(f"{t // 2}:{'30' if t % 2 else '00'}", t / 2) for t in range(48)]
END = [(f"{(t + 1) // 2}:{'30' if (t + 1) % 2 else '00'}", t / 2) for t in range(48)]          # 0:30〜24:00


def test_both_ways_of_stamping_a_slot_give_the_same_hours():
    """コマの始まりを書く会社(0:00〜23:30)と、終わりを書く会社(0:30〜24:00)。"""
    m = _mod()
    want = [h + 0.2 for h in range(24)]                                                   # (h + h + 0.5) / 2 を 0.1 刻みに丸めた値
    for marks in (START, END):
        got = m.parse_eria_csv(_month(marks), DAY)
        assert got["demand"] == want and got["lng"][10] == 5.1, marks[0]
    assert not m.labels_slot_end([f"{h}:00" for h in range(24)])                           # 1 時間ごとの表は動かさない


def test_planned_flow_of_the_ties_is_stamped_at_the_end_of_the_slot():
    m = _mod()
    rows = [f'"2026/12/01","{hm}","周波数変換設備","","","","","{v * 10}",""' for hm, v in END]
    got = m.parse_kohyo04("\n".join(["対象年月日,時刻,連系線"] + rows), DAY)
    assert set(got) == {"fc"} and got["fc"][0] == 2.5 and got["fc"][23] == 232.5


def test_old_copy_of_kyushu_is_fetched_again_and_dropped_when_it_cannot_be(monkeypatch, tmp_path):
    """30 分早い値のまま控えた九州だけを取り直す。取れなければ使わない。ほかの区域の控えはそのまま。"""
    m = _mod()
    monkeypatch.setattr(m, "STORE", tmp_path)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    keep, path = {"fuels": {"demand": [1.0] * 24}}, tmp_path / "fuelmix_20261201.json"
    asked = []
    for page in (None, _month(END)):
        path.write_text(json.dumps({"date": "20261201", "zones": {"kyushu": {"fuels": {"demand": [0.0] * 24}}, "tokyo": keep}}))
        monkeypatch.setattr(m, "_get", lambda url, page=page: asked.append(url) or page)
        zones = m.ensure_fuelmix("20261201")["zones"]
        assert zones["tokyo"] == keep and ("kyushu" in zones) == (page is not None)
    assert zones["kyushu"]["parse"] == m.PARSE and zones["kyushu"]["fuels"]["demand"][23] == 23.2
    assert json.loads(path.read_text())["zones"] == zones and len(asked) == 2 and all("kyuden" in u for u in asked)
    m.ensure_fuelmix("20261201")
    assert len(asked) == 2                                                                # 新しい読み方の控えは取りに行かない


def test_one_monthly_page_serves_every_day_of_the_month(monkeypatch, tmp_path):
    asked = _run(monkeypatch, tmp_path, ["--zone", "kyushu", "--date", "20261201", "--date", "20261202", "--date", "20261130"])
    assert len(asked) == 2                                                                # 12 月と 11 月
