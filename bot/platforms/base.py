from __future__ import annotations

import re
import unicodedata
from typing import Callable, Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..fetcher import Fetcher
from ..models import Project


def normalize(s: str) -> str:
    """Full-width -> half-width (ＳＮＳ -> SNS), lowercase, for keyword matching."""
    return unicodedata.normalize("NFKC", s or "").lower()


def with_page(url: str, page: int) -> str:
    if page <= 1:
        return url
    parts = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(parts.query) if k != "page"] + [("page", str(page))]
    return urlunsplit(parts._replace(query=urlencode(q)))


class Platform:
    name = "base"
    label = "Base"

    def __init__(self, cfg: dict, global_cfg: Optional[dict] = None):
        g = global_cfg or {}
        self.cfg = cfg
        self.allowed_categories = set(int(x) for x in cfg.get("allowed_category_ids") or [])
        self.blocked_categories = set(int(x) for x in cfg.get("excluded_category_ids") or [])
        self.allowed_parents = set(int(x) for x in cfg.get("allowed_parent_category_ids") or [])
        self.include_kw = [normalize(k) for k in cfg.get("include_keywords") or []]
        # Global exclusions (top of config.yaml) apply to every platform, plus per-platform ones.
        self.exclude_kw = [normalize(k) for k in (g.get("exclude_keywords") or []) + (cfg.get("exclude_keywords") or [])]
        self.exclude_rx = [
            re.compile(p, re.I) for p in (g.get("exclude_patterns") or []) + (cfg.get("exclude_patterns") or [])
        ]
        names = cfg.get("excluded_clients") or []
        self.excluded_names = {n.strip().lower() for n in names}
        pats = cfg.get("excluded_client_patterns") or []
        self.excluded_patterns = [re.compile(p, re.I) for p in pats]
        self.max_pages = int(cfg.get("catch_up_pages", 3))

    # --- to implement per platform -------------------------------------------------
    def list_urls(self) -> list[str]:
        raise NotImplementedError

    def parse_page(self, html: str) -> list[Project]:
        """Parse one listing page (newest first), dropping closed items."""
        raise NotImplementedError

    async def enrich(self, f: Fetcher, p: Project) -> Project:
        """Fill in details that need extra requests (only called for unseen, matching items)."""
        return p

    # --- listing -------------------------------------------------------------------
    async def list_new(self, f: Fetcher, is_seen: Optional[Callable[[str], bool]] = None) -> list[Project]:
        """Page 1 of each list URL. If every item on a page is unseen (a burst, or a long
        pause after a block), also read the next page so nothing slips through."""
        items: list[Project] = []
        first = True
        for url in self.list_urls():
            for page in range(1, self.max_pages + 1):
                batch = self.parse_page(await f.get(with_page(url, page), detail=not first))
                first = False
                items += batch
                if is_seen is None or not batch or any(is_seen(p.key) for p in batch):
                    break
        return dedupe(items)

    # --- filtering -----------------------------------------------------------------
    def excluded_by_keyword(self, p: Project) -> Optional[str]:
        hay = normalize(f"{p.title}\n{p.summary}\n{p.extra.get('body', '')}")
        for k in self.exclude_kw:
            if k in hay:
                return k
        for rx in self.exclude_rx:
            if m := rx.search(hay):
                return m.group(0)
        return None

    def filter_reason(self, p: Project) -> Optional[str]:
        """Why this project is not notified, or None if it should be."""
        if p.category_id is not None:
            if self.allowed_categories and p.category_id not in self.allowed_categories:
                return f"category {p.category_id} not in allowed list"
            if p.category_id in self.blocked_categories:
                return f"category {p.category_id} excluded"
        parent = p.extra.get("parent_category_id")
        if self.allowed_parents and parent is not None and parent not in self.allowed_parents:
            return f"parent category {parent} not in allowed list"
        if self.include_kw:
            hay = normalize(f"{p.title}\n{p.summary}")
            if not any(k in hay for k in self.include_kw):
                return "no include_keywords match"
        if kw := self.excluded_by_keyword(p):
            return f"contains excluded word {kw!r}"
        if self.is_admin(p):
            return f"admin/official client {p.client_name!r}"
        return None

    def passes_list_filter(self, p: Project) -> bool:
        return self.filter_reason(p) is None

    def is_admin(self, p: Project) -> bool:
        if p.client_is_official:
            return True
        name = (p.client_name or "").strip().lower()
        if name and name in self.excluded_names:
            return True
        return any(rx.search(p.client_name or "") for rx in self.excluded_patterns)


def dedupe(items: Iterable[Project]) -> list[Project]:
    seen, out = set(), []
    for p in items:
        if p.key not in seen:
            seen.add(p.key)
            out.append(p)
    return out
