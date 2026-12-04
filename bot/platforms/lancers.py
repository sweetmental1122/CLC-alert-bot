"""Lancers.

Search pages are parsed by their `.p-search-job-media` card classes (checked against
the live site on 2026-12-04, tests/fixtures/lancers_list.html). If Lancers renames
them, a fallback keys off /work/detail/<id> and /client/<name> links only.

Logged-out pages show no posting date; the closing time comes from 「あと6日」.
Since 2026-12-04 the pages are read through a Chrome window (bot/browser.py),
because plain HTTP requests get an AWS WAF CAPTCHA.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

from bs4 import BeautifulSoup

from ..fetcher import Fetcher
from ..models import Project
from ..util import JST, ago_to_minutes, jp_date, text_of
from .base import Platform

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


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _parse_card(card) -> Project | None:
    """One `.p-search-job-media` search card, or a `新着の仕事` carousel item.

    Class names as used by the public Lancers bots (devx1113, ClearRise, tanasato118)."""
    a = card.select_one("a.p-search-job-media__title, .p-search-job__latest-media-title, a[href*='/work/detail/']")
    href = (a.get("href") if a else "") or ""
    m = _DETAIL.match(href) or re.search(r"goToLjpWorkDetail\((\d+)\)", card.get("onclick") or "")
    if not m:
        return None
    jid = m.group(1)
    for tags in a.select("ul.p-search-job-media__tags, .p-search-job-media__tags") if a else []:
        tags.extract()  # NEW / 初回 / PR badges sit inside the title link
    p = Project(platform="lancers", id=jid, title=_clean(a.get_text(" ") if a else ""), url=f"{BASE}/work/detail/{jid}")

    badge = card.select_one('[class*="c-badge--worktype-"]')
    p.extra["work_type"] = _clean(badge.get_text()) if badge else ""
    status = card.select_one(".p-search-job-media__time-text")
    p.extra["closed"] = bool(status and "募集終了" in status.get_text())
    p.extra["pinned"] = card.select_one(".p-search-job-media__tag--top") is not None
    if price := card.select_one(".p-search-job-media__price"):
        p.budget = re.sub(r"\s+円", "円", _clean(price.get_text(" ")))
    # Two description blocks: requirement badges (経験者優遇 …), then the job text excerpt.
    descs = [d for d in (x.get_text("\n", strip=True) for x in card.select(".c-media__description")) if d]
    p.summary = descs[-1] if descs else ""
    if len(descs) > 1:
        p.extra["requirements"] = descs[0].replace("\n", " / ")
    # Logged-out pages show no dates, only 「あと6日」: work the closing time out from that.
    if rem := card.select_one(".p-search-job-media__time-remaining"):
        if m := re.search(r"あと\s*(\d+)\s*(日|時間|分)", rem.get_text()):
            unit = {"日": "days", "時間": "hours", "分": "minutes"}[m.group(2)]
            p.closes_at = datetime.now(JST) + timedelta(**{unit: int(m.group(1))})
    if divs := card.select(".p-search-job__division"):
        p.category = _clean(divs[0].get_text())
    if nums := card.select(".p-search-job-media__propose-number"):
        if nums[0].get_text(strip=True).isdigit():
            p.applicants = int(nums[0].get_text(strip=True))
    if ca := card.select_one(".p-search-job-media__avatar-note a, a[href^='/client/']"):
        if cm := _CLIENT.match(ca.get("href") or ""):
            p.client_id = cm.group(1)
            p.client_url = f"{BASE}/client/{p.client_id}"
        p.client_name = _clean(ca.get_text()) or p.client_id
    if img := card.select_one(".c-avatar__image, .p-search-job-media__avatar img"):
        p.client_avatar = _abs(img.get("data-src") or img.get("src") or "")
    return p


def parse_list(html: str) -> list[Project]:
    soup = BeautifulSoup(html, "lxml")
    # Full search cards first; the 新着の仕事 carousel (title + price only) adds just the
    # jobs that aren't in the list itself.
    cards = soup.select(".p-search-job-media") + soup.select(".p-search-job__latest-carousel-item")
    if cards:
        out: dict[str, Project] = {}
        for card in cards:
            p = _parse_card(card)
            # 求人 = external job ads, not projects you can propose to
            if p and p.title and p.id not in out and p.extra.get("work_type") != "求人":
                out[p.id] = p
        return list(out.values())
    return _parse_list_generic(soup)


def _parse_list_generic(soup) -> list[Project]:
    """Fallback if Lancers renames its card classes: key off /work/detail/ links only."""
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

    def parse_page(self, html: str) -> list[Project]:
        return [p for p in parse_list(html) if not p.extra.get("closed")]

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
