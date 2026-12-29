"""自動の取得を休止中のサイト(ドメイン: わけ)。サイトへ取りに行く scripts は、行く直前に必ずここへ聞く。

戻すときは、STOPPED_SITES から 1 行を消すだけ。取った分は消さない・使ってよい。
"""
from __future__ import annotations

from urllib.parse import urlsplit

STOPPED_SITES = {
    "kyuden.co.jp": "自動の取得を休止中(2026-12-29〜)",
}


class StoppedSite(RuntimeError):
    """自動の取得を休止中のサイトへ行こうとした"""


def stopped(url: str) -> str | None:
    """休止中のサイト(ドメインと、その下の全部)の URL なら、そのわけ。そうでなければ None"""
    host = (urlsplit(url).hostname or "").lower()
    return next((why for d, why in STOPPED_SITES.items() if host == d or host.endswith("." + d)), None)


def refuse(url: str) -> None:
    """休止中のサイトの URL なら StoppedSite を上げる(取りに行く関数の頭に置く)"""
    if why := stopped(url):
        raise StoppedSite(f"取りに行かない: {url}: {why}")
