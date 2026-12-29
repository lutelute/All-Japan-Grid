"""自動の取得を休止中のサイト(scripts/stopped_sites.py)へ、どの scripts も取りに行かないこと。網には出ない。"""
from __future__ import annotations

import datetime as dt
import io
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from scripts import export_day_flows as edf
from scripts import fetch_area_fuelmix as fam
from scripts import fetch_denkiyoho as fd
from scripts import fetch_system_disclosure as fsd
from scripts import fetch_transformer_lists as ftl
from scripts import stopped_sites as ss

ROOT = Path(__file__).resolve().parents[1]
WHY = ss.STOPPED_SITES["kyuden.co.jp"]


@pytest.fixture
def net(monkeypatch):
    """取りに行った URL の控え。answer(url) が本文(None なら失敗)"""
    asked: list[str] = []

    class Net:
        urls = asked
        answer = staticmethod(lambda url: None)

    def urlopen(req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        asked.append(url)
        body = Net.answer(url)
        if body is None:
            raise urllib.error.URLError("試験")
        return io.BytesIO(body)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    for m in (edf, fam, fd, ftl):
        monkeypatch.setattr(m.time, "sleep", lambda s: None)
    return Net


def both(net, monkeypatch, run):
    """いまの行き先と、休止の印を空にしたとき(前と同じ)の行き先"""
    run()
    now = list(net.urls)
    net.urls.clear()
    monkeypatch.setattr(ss, "STOPPED_SITES", {})
    run()
    return now, list(net.urls)


def only_kyushu_is_gone(now, before):
    assert [u for u in before if "kyuden" in u], "印が無ければ行っていたはず(試験が効いていない)"
    assert now == [u for u in before if "kyuden" not in u]


@pytest.mark.parametrize("url,hit", [
    ("https://www.kyuden.co.jp/td_power_usages/csv/juyo-hourly-20261229.csv", True), ("https://kyuden.co.jp/", True), ("http://WWW.KYUDEN.CO.JP/a", True),
    ("https://www.energia.co.jp/?from=kyuden.co.jp", False), ("https://notkyuden.co.jp/", False), ("https://kyuden.co.jp.example.com/", False), ("", False)])
def test_stopped_looks_at_the_host(url, hit):
    assert ss.stopped(url) == (WHY if hit else None)


def test_denkiyoho(net, monkeypatch, tmp_path):
    csv = "2026/12/29 9:00 UPDATE\n\nDATE,TIME,当日実績(万kW),予測値(万kW)\n2026/12/29,0:00,10,11\n\n".encode("cp932")
    net.answer = staticmethod(lambda url: csv)
    assert fd.main(["--out-dir", str(tmp_path)]) == 0
    lat = json.loads((tmp_path / "latest.json").read_text())
    assert lat["zones"]["kyushu"] == {"error": "stopped", "source": fd.SOURCES["kyushu"], "reason": WHY} and WHY in lat["note"]
    assert sum("hourly_mw" in z for z in lat["zones"].values()) == 9
    net.urls.clear()
    only_kyushu_is_gone(*both(net, monkeypatch, lambda: fd.main(["--out-dir", str(tmp_path)])))


@pytest.mark.parametrize("argv", [[], ["--date", "20260915"]])
def test_fuelmix_keeps_what_was_fetched_before(net, monkeypatch, tmp_path, argv):
    monkeypatch.setattr(fam, "STORE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["x", *argv])
    day = argv[1] if argv else f"{dt.date.today():%Y%m%d}"
    old = {"fuels": {"demand": [1.0] * 24}, "source_url": "x", "updated": "y"}
    (tmp_path / f"fuelmix_{day}.json").write_text(json.dumps({"date": day, "unit": "MW", "zones": {"kyushu": old}}))
    assert fam.main() == 0
    cur = json.loads((tmp_path / f"fuelmix_{day}.json").read_text())
    assert cur["zones"] == {"kyushu": old} and cur["stopped"] == {"kyushu": WHY}
    net.urls.clear()
    only_kyushu_is_gone(*both(net, monkeypatch, fam.main))


def test_ensure_fuelmix(net, monkeypatch, tmp_path):
    monkeypatch.setattr(fam, "STORE", tmp_path)
    only_kyushu_is_gone(*both(net, monkeypatch, lambda: fam.ensure_fuelmix("20261230")))


def test_day_demand(net, monkeypatch):
    monkeypatch.setattr(edf, "HALTED", {})
    assert edf.day_demand(dt.date(2026, 12, 30)) == {} and edf.HALTED == {"kyushu": WHY}
    net.urls.clear()
    only_kyushu_is_gone(*both(net, monkeypatch, lambda: edf.day_demand(dt.date(2026, 12, 30))))


@pytest.mark.parametrize("argv", [["--kind", "flow_actual"], []])       # 毎時の処理の週 1 回・nas03 の保管庫の週 1 回
def test_system_disclosure(net, monkeypatch, tmp_path, capsys, argv):
    monkeypatch.setattr(fsd, "OUTDIR", tmp_path)
    monkeypatch.setattr(fsd, "PROVENANCE", tmp_path / "p.jsonl")
    monkeypatch.setattr(sys, "argv", ["x", *argv])
    net.answer = staticmethod(lambda url: b"<html></html>")
    assert fsd.main() == 0
    assert "取らない: " + WHY in capsys.readouterr().out and not (tmp_path / "kyushu").exists()
    net.urls.clear()
    only_kyushu_is_gone(*both(net, monkeypatch, fsd.main))


def test_system_disclosure_by_hand_says_why(net, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "argv", ["x", "--utility", "kyushu", "--dry-run"])
    assert fsd.main() == 0 and net.urls == [] and WHY in capsys.readouterr().out


def test_transformer_lists_keep_the_previous_record(net, capsys):
    prev = {"files": [{"utility": "kyushu", "path": "a"}, {"utility": "chugoku", "path": "b"}], "resolve": {"kyushu": {"urls": ["k"]}, "chugoku": {"urls": ["c"]}}}
    man = ftl.fetch(["kyushu"], prev)
    assert net.urls == [] and WHY in capsys.readouterr().out
    assert sorted(f["path"] for f in man["files"]) == ["a", "b"] and man["resolve"]["kyushu"] == {"urls": ["k"]}


@pytest.mark.parametrize("ask", [
    lambda u: fd.fetch(u)[0], fam._get, edf._get, lambda u: pytest.raises(ss.StoppedSite, fsd.get, u) and None, lambda u: pytest.raises(ss.StoppedSite, ftl.http_get, u) and None])
def test_last_gate(net, ask):
    """一覧で除き忘れても、取りに行く直前で止まる"""
    assert ask("https://www.kyuden.co.jp/x.csv") is None and net.urls == []


def test_every_fetcher_of_a_stopped_site_asks_first():
    """休止中のサイトの URL を持ち、網へ出る scripts は、stopped_sites に聞いていること"""
    seen = []
    for p in sorted((ROOT / "scripts").rglob("*.py")):
        s = p.read_text(encoding="utf-8", errors="replace")
        if p.name != "stopped_sites.py" and any(d in s for d in ss.STOPPED_SITES) and any(w in s for w in ("urlopen", "requests.get", "urlretrieve", "curl")):
            seen.append(p.name)
            assert "from scripts.stopped_sites import" in s, p
    assert set(seen) == {"export_day_flows.py", "fetch_area_fuelmix.py", "fetch_denkiyoho.py", "fetch_transformer_lists.py"}


@pytest.mark.parametrize("args", [["scripts/fetch_denkiyoho.py"], ["scripts/fetch_area_fuelmix.py"], ["-m", "scripts.fetch_system_disclosure"], ["-I", "scripts/fetch_transformer_lists.py"]])
def test_starts_the_way_the_cycle_starts_it(args):
    """毎時の処理・保管庫・手での呼び方のまま、起動できる(--help まで)"""
    r = subprocess.run([sys.executable, *args, "--help"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-500:]
