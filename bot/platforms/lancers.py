"""Lancers.

NOTE: Lancers was in scheduled maintenance while this module was written, so it
could not be checked against the live pages. It deliberately keys off stable
things (URL shapes like /work/detail/<id> and /client/<name>, and Japanese
labels like 提案数 / 掲載日 / 最終ログイン) instead of CSS class names. Run
`python -m bot.check lancers` once the site is up to confirm it parses.
"""
from __future__ import annotations

import logging
import re

from bs4 import BeautifulSoup

from ..fetcher import Fetcher
from ..models import Project
from ..util import ago_to_minutes, jp_date, text_of
from .base import Platform, dedupe

log = logging.getLogger(__name__)
BASE = "https://www.lancers.jp"
_DETAIL = re.compile(r"^(?:https://www\.lancers\.jp)?/work/detail/(\d+)")
_CLIENT = re.compile(r"^(?:https://www\.lancers\.jp)?/client/([^/?#]+)")


def _abs(u: str) -> str:
    if not u:
        return ""
    if u.startswith("//"):
        return "https:" + u
    return u if u.startswith("http") else BASE + u


def _container(a):
    """Smallest ancestor that holds this job but no other job."""
    jid = _DETAIL.match(a["href"]).group(1)
    el, best = a, a
    for _ in range(12):
        el = el.parent
        if el is None or el.name in ("body", "html"):
            break
        ids = {_DETAIL.match(x["href"]).group(1) for x in el.find_all("a", href=_DETAIL)}
        if ids - {jid}:
            break
        best = el
    return best


def parse_list(html: str) -> list[Project]:
    soup = BeautifulSoup(html, "lxml")
    out: dict[str, Project] = {}
    for a in soup.find_all("a", href=_DETAIL):
        jid = _DETAIL.match(a["href"]).group(1)
        title = a.get_text(" ", strip=True)
        if jid in out:
            if not out[jid].title and title:
                out[jid].title = title
            continue
        box = _container(a)
        text = box.get_text(" ", strip=True)
        p = Project(platform="lancers", id=jid, title=title, url=f"{BASE}/work/detail/{jid}")
        if ca := box.find("a", href=_CLIENT):
            p.client_id = _CLIENT.match(ca["href"]).group(1)
            p.client_url = f"{BASE}/client/{p.client_id}"
            p.client_name = ca.get_text(" ", strip=True) or (ca.find("img") or {}).get("alt", "") or p.client_id
            if img := (ca.find("img") or box.find("img")):
                p.client_avatar = _abs(img.get("data-src") or img.get("src") or "")
        if m := re.search(r"(\d+)\s*件の提案|提案数\s*[:：]?\s*(\d+)", text):
            p.applicants = int(m.group(1) or m.group(2))
        if b := re.search(r"[\d,]+\s*円\s*(?:〜|~|-)?\s*(?:[\d,]+\s*円)?", text):
            p.budget = b.group(0).strip()
        desc = box.find(class_=re.compile("description|text|detail", re.I))
        p.summary = desc.get_text(" ", strip=True) if desc else ""
        # Skip things that clearly are not open jobs (e.g. "募集終了").
        p.extra["closed"] = "募集終了" in text
        out[jid] = p
    return [p for p in out.values() if p.title]


def parse_detail(html: str, p: Project) -> None:
    soup = BeautifulSoup(html, "lxml")
    t = text_of(html)
    if og := soup.find("meta", property="og:description") or soup.find("meta", attrs={"name": "description"}):
        if len(og.get("content", "")) > len(p.summary):
            p.summary = og["content"]
    if not p.title and (h1 := soup.find("h1")):
        p.title = h1.get_text(" ", strip=True)
    if m := re.search(r"掲載日\s*[:：]?\s*(\d{4}年\d{1,2}月\d{1,2}日(?:\s*\d{1,2}:\d{2})?)", t):
        p.posted_at = jp_date(m.group(1))
    if m := re.search(r"(?:募集期限|募集終了日|応募期限)\s*[:：]?\s*(\d{4}年\d{1,2}月\d{1,2}日(?:\s*\d{1,2}:\d{2})?)", t):
        p.closes_at = jp_date(m.group(1))
    if m := re.search(r"提案数\s*[:：]?\s*(\d+)", t) or re.search(r"(\d+)\s*件の提案", t):
        p.applicants = int(m.group(1))
    if not p.client_url and (ca := soup.find("a", href=_CLIENT)):
        p.client_id = _CLIENT.match(ca["href"]).group(1)
        p.client_url = f"{BASE}/client/{p.client_id}"
        p.client_name = p.client_name or ca.get_text(" ", strip=True) or p.client_id
    if m := re.search(r"最終ログイン\s*[:：]?\s*([^\s|｜]{1,20})", t):
        p.client_last_login_text = m.group(1)
        p.client_last_login_minutes = ago_to_minutes(m.group(1))


def parse_client(html: str, p: Project) -> None:
    soup = BeautifulSoup(html, "lxml")
    t = text_of(html)
    if m := re.search(r"最終ログイン\s*[:：]?\s*([^\s|｜]{1,20})", t):
        p.client_last_login_text = m.group(1)
        p.client_last_login_minutes = ago_to_minutes(m.group(1))
    if not p.client_avatar:
        og = soup.find("meta", property="og:image")
        if og and og.get("content"):
            p.client_avatar = _abs(og["content"])
    if re.search(r"ランサーズ公式|公式アカウント", t[:3000]):
        p.client_is_official = True


class Lancers(Platform):
    name = "lancers"
    label = "Lancers"

    def list_urls(self) -> list[str]:
        return list(self.cfg.get("list_urls") or [])

    async def list_new(self, f: Fetcher) -> list[Project]:
        items: list[Project] = []
        for i, url in enumerate(self.list_urls()):
            items += [p for p in parse_list(await f.get(url, detail=i > 0)) if not p.extra.get("closed")]
        return dedupe(items)

    async def enrich(self, f: Fetcher, p: Project) -> Project:
        try:
            parse_detail(await f.get(p.url, detail=True), p)
        except Exception as e:
            log.info("lancers detail %s: %s", p.id, e)
        if p.client_url and p.client_last_login_minutes is None:
            try:
                parse_client(await f.get(p.client_url, detail=True), p)
            except Exception as e:
                log.info("lancers client %s: %s", p.client_id, e)
        return p
