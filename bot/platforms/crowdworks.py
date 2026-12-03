from __future__ import annotations

import html as _html
import json
import logging
import re
from datetime import datetime

from ..fetcher import Fetcher
from ..models import Project
from ..util import JST, ago_to_minutes, jp_date, text_of
from .base import Platform

log = logging.getLogger(__name__)
BASE = "https://crowdworks.jp"


def _vue_data(html: str) -> dict:
    m = re.search(r'id="vue-container"[^>]*\sdata="([^"]*)"', html)
    if not m:
        raise ValueError("crowdworks: vue-container data not found (page layout changed?)")
    return json.loads(_html.unescape(m.group(1)))


def _abs(url: str) -> str:
    if not url:
        return ""
    return url if url.startswith("http") else BASE + url


def _budget(payment: dict) -> str:
    for kind, v in (payment or {}).items():
        lo, hi = v.get("min_budget"), v.get("max_budget")
        unit = "/時" if "hourly" in kind else ""
        if lo or hi:
            if lo and hi and lo != hi:
                return f"{int(lo):,}〜{int(hi):,}円{unit}"
            return f"〜{int(hi or lo):,}円{unit}"
    return ""


def parse_list(html: str) -> list[Project]:
    data = _vue_data(html)
    out = []
    for item in data["searchResult"]["job_offers"]:
        jo, client = item["job_offer"], item.get("client") or {}
        posted = jo.get("last_released_at")
        out.append(
            Project(
                platform="crowdworks",
                id=str(jo["id"]),
                title=jo.get("title", ""),
                url=f"{BASE}/public/jobs/{jo['id']}",
                summary=jo.get("description_digest", ""),
                category_id=jo.get("category_id"),
                budget=_budget(item.get("payment")),
                posted_at=datetime.fromisoformat(posted) if posted else None,
                closes_at=jp_date(jo.get("expired_on") or ""),
                client_name=client.get("username", ""),
                client_id=str(client.get("user_id", "")),
                client_url=f"{BASE}/public/employers/{client['user_id']}" if client.get("user_id") else "",
                client_avatar=_abs(client.get("user_picture_url", "")),
                extra={"login_required": jo.get("is_login_required")},
            )
        )
    return out


def parse_detail(html: str, p: Project) -> None:
    t = text_of(html)
    if m := re.search(r"掲載日\s*(\d{4}年\d{1,2}月\d{1,2}日)", t):
        p.posted_at = p.posted_at or jp_date(m.group(1))
    if m := re.search(r"応募期限\s*(\d{4}年\d{1,2}月\d{1,2}日)", t):
        p.closes_at = jp_date(m.group(1))
    if m := re.search(r"応募した人\s*(\d+)\s*人", t):
        p.applicants = int(m.group(1))
    if m := re.search(r"契約した人\s*(\d+)\s*人", t):
        p.extra["contracted"] = int(m.group(1))
    if m := re.search(r"募集人数\s*(\d+)\s*人", t):
        p.extra["wanted"] = int(m.group(1))
    # Full description (the list only has a digest) - used for keyword exclusion.
    if (i := t.find("仕事の詳細")) >= 0:
        p.extra["body"] = t[i : i + 5000]


def parse_employer(html: str, p: Project) -> None:
    data = _vue_data(html)
    emp = (data.get("employer_profile_json") or {}).get("employer_user") or {}
    if emp.get("is_official_account"):
        p.client_is_official = True
    last = emp.get("last_accessed_at") or ""
    p.client_last_login_text = last
    p.client_last_login_minutes = ago_to_minutes(last)
    if emp.get("profile_image_src"):
        p.client_avatar = _abs(emp["profile_image_src"])
    p.client_name = emp.get("display_name") or p.client_name


class Crowdworks(Platform):
    name = "crowdworks"
    label = "CrowdWorks"

    def list_urls(self) -> list[str]:
        urls = list(self.cfg.get("list_urls") or [])
        for cid in self.cfg.get("search_category_ids") or []:
            urls.append(f"{BASE}/public/jobs/search?category_id={cid}&order=new")
        return urls

    def parse_page(self, html: str) -> list[Project]:
        return parse_list(html)

    async def enrich(self, f: Fetcher, p: Project) -> Project:
        try:
            parse_detail(await f.get(p.url, detail=True), p)
        except Exception as e:  # login-only jobs, removed jobs, layout changes
            log.info("crowdworks detail %s: %s", p.id, e)
        if p.client_url:
            try:
                parse_employer(await f.get(p.client_url, detail=True), p)
            except Exception as e:
                log.info("crowdworks employer %s: %s", p.client_id, e)
        return p
