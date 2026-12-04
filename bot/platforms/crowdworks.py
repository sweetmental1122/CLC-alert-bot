from __future__ import annotations

import html as _html
import json
import logging
import re
from datetime import datetime

from bs4 import BeautifulSoup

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
    # Only the job's own description: the rest of the page has site-wide text
    # (e.g. the footer's "SNSアカウントで利用") that must not trigger exclusions.
    soup = BeautifulSoup(html, "lxml")
    desc = soup.select_one("section.detail_information td.confirm_outside_link") or soup.select_one(
        "section.detail_information"
    )
    if desc is not None:
        p.extra["body"] = desc.get_text("\n", strip=True)
    # Breadcrumb: the group this job's category belongs to, plus the group's other
    # categories (used to learn category -> group without hand-maintained lists).
    if m := re.search(r'href="/public/jobs/group/([a-z0-9_]+)', html):
        p.extra["group"] = m.group(1)
        p.extra["group_categories"] = sorted(
            {int(x) for x in re.findall(r"/public/jobs/category/(\d+)\?ref=from_public_job_offer_category", html)}
        )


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


# Category -> group, as observed on CrowdWorks group pages. Extended automatically
# (and saved to data/crowdworks_groups.json) from job-page breadcrumbs.
KNOWN_GROUPS = {
    "development": [1, 2, 8, 9, 12, 25, 51, 78, 83, 173, 179, 282, 284, 342, 349],
    "web_products": [14, 15, 16, 17, 20, 77, 285, 286],
    "ec": [84, 137, 315, 316, 317],
}


class Crowdworks(Platform):
    name = "crowdworks"
    label = "CrowdWorks"

    def __init__(self, cfg: dict, global_cfg: dict | None = None):
        super().__init__(cfg, global_cfg)
        self.allowed_groups = set(cfg.get("allowed_groups") or [])
        self._groups: dict[int, str] = {c: g for g, cats in KNOWN_GROUPS.items() for c in cats}
        self._groups_file = None
        try:
            from ..config import data_path

            self._groups_file = data_path("crowdworks_groups.json")
            if self._groups_file.exists():
                saved = json.loads(self._groups_file.read_text(encoding="utf-8"))
                self._groups.update({int(k): v for k, v in saved.items()})
        except Exception as e:
            log.warning("crowdworks group map not loaded: %s", e)
        self._logged_groups: set[str] = set()

    def list_urls(self) -> list[str]:
        urls = list(self.cfg.get("list_urls") or [])
        for cid in self.cfg.get("search_category_ids") or []:
            urls.append(f"{BASE}/public/jobs/search?category_id={cid}&order=new")
        return urls

    def parse_page(self, html: str) -> list[Project]:
        return parse_list(html)

    def group_of(self, p: Project) -> str | None:
        return p.extra.get("group") or (self._groups.get(p.category_id) if p.category_id is not None else None)

    def filter_reason(self, p: Project) -> str | None:
        if self.allowed_groups:
            group = self.group_of(p)
            if group is not None and group not in self.allowed_groups:
                return f"group {group!r} (category {p.category_id}) not watched"
            if group is None and p.extra.get("enriched"):
                return f"group of category {p.category_id} unknown (job page unreadable)"
            # group None = category not seen before: allowed for now. The job page
            # tells us its group during enrich(), and the bot re-checks after that.
        return super().filter_reason(p)

    def _learn(self, p: Project) -> None:
        group = p.extra.get("group")
        if not group:
            return
        cats = set(p.extra.get("group_categories") or [])
        if p.category_id is not None:
            cats.add(p.category_id)
        new = {c for c in cats if self._groups.get(c) != group}
        if not new:
            return
        self._groups.update({c: group for c in new})
        if group not in self.allowed_groups and group not in self._logged_groups:
            self._logged_groups.add(group)
            log.info("crowdworks: learned group %r (not watched; add it to allowed_groups to include it)", group)
        if self._groups_file:
            try:
                self._groups_file.write_text(json.dumps(self._groups, indent=0, sort_keys=True), encoding="utf-8")
            except OSError:
                pass

    async def enrich(self, f: Fetcher, p: Project) -> Project:
        try:
            parse_detail(await f.get(p.url, detail=True), p)
            self._learn(p)
        except Exception as e:  # login-only jobs, removed jobs, layout changes
            log.info("crowdworks detail %s: %s", p.id, e)
        p.extra["enriched"] = True
        if self.allowed_groups and self.group_of(p) not in self.allowed_groups:
            return p  # not web/system work: skip the client-page request
        if p.client_url:
            try:
                parse_employer(await f.get(p.client_url, detail=True), p)
            except Exception as e:
                log.info("crowdworks employer %s: %s", p.client_id, e)
        return p
