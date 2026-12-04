from __future__ import annotations

from ..models import Project
from ..nuxt import NuxtState
from ..util import from_epoch, minutes_since
from .base import Platform

BASE = "https://coconala.com"


def _budget(r: dict) -> str:
    lo, hi = r.get("minBudget") or 0, r.get("maxBudget") or 0
    if r.get("budgetConsultation") or not (lo or hi):
        return "見積り希望"
    if lo and hi and lo != hi:
        return f"{lo:,}〜{hi:,}円"
    return f"〜{(hi or lo):,}円"


def coconala_ago(minutes) -> str:
    """Coconala's own wording on profile pages, e.g. 「最終ログイン： 33分前」."""
    if minutes is None:
        return ""
    if minutes < 60:
        return f"{minutes}分前"
    if minutes < 1440:
        return f"{minutes // 60}時間前"
    return f"{minutes // 1440}日前"


def parse_list(html: str) -> list[Project]:
    state = NuxtState(html)
    lists = state.find_all("requestsList")
    if not lists:
        raise ValueError("coconala: requestsList not found (page layout changed?)")
    out = []
    for r in lists[0]:
        if not r or r.get("isDeleted"):
            continue
        icon = r.get("userIconPath") or r.get("resizableProfileIcon") or ""
        last_login = from_epoch(r.get("userLastLogin"))
        out.append(
            Project(
                platform="coconala",
                id=str(r["requestId"]),
                title=r.get("title") or "",
                url=f"{BASE}/requests/{r['requestId']}",
                summary=r.get("requestContent") or "",
                category_id=r.get("childMasterCategoryId"),
                budget=_budget(r),
                posted_at=from_epoch(r.get("openedAt") or r.get("created")),
                closes_at=from_epoch(r.get("recruitmentDeadline")),
                applicants=r.get("proposalCount"),
                client_name=r.get("userName") or "",
                client_id=str(r.get("userId") or ""),
                client_url=f"{BASE}/users/{r['userId']}" if r.get("userId") else "",
                client_avatar=(icon if icon.startswith("http") else BASE + icon) if icon else "",
                client_last_login_minutes=minutes_since(last_login),
                client_last_login_text=coconala_ago(minutes_since(last_login)),
                extra={
                    "finished": bool(r.get("isRecruitmentFinished")),
                    "parent_category_id": r.get("parentMasterCategoryId"),
                },
            )
        )
    return out


class Coconala(Platform):
    name = "coconala"
    label = "ココナラ"

    def list_urls(self) -> list[str]:
        urls = list(self.cfg.get("list_urls") or [])
        for cid in self.cfg.get("search_category_ids") or []:
            urls.append(f"{BASE}/requests/categories/{cid}")
        return urls

    def parse_page(self, html: str) -> list[Project]:
        return [p for p in parse_list(html) if not p.extra["finished"]]

    # Everything (applicants, deadline, last login, avatar) is on the list page,
    # so no extra requests are needed: enrich() is the base no-op.
