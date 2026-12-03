from __future__ import annotations

import re
from typing import Iterable

from ..fetcher import Fetcher
from ..models import Project


class Platform:
    name = "base"
    label = "Base"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.allowed_categories = set(int(x) for x in cfg.get("allowed_category_ids") or [])
        self.blocked_categories = set(int(x) for x in cfg.get("excluded_category_ids") or [])
        self.include_kw = [k.lower() for k in cfg.get("include_keywords") or []]
        self.exclude_kw = [k.lower() for k in cfg.get("exclude_keywords") or []]
        names = cfg.get("excluded_clients") or []
        self.excluded_names = {n.strip().lower() for n in names}
        pats = cfg.get("excluded_client_patterns") or []
        self.excluded_patterns = [re.compile(p, re.I) for p in pats]

    # --- to implement per platform -------------------------------------------------
    async def list_new(self, f: Fetcher) -> list[Project]:
        """Fetch the category listing(s); newest first. Cheap: list pages only."""
        raise NotImplementedError

    async def enrich(self, f: Fetcher, p: Project) -> Project:
        """Fill in details that need extra requests (only called for unseen items)."""
        return p

    # --- filtering -----------------------------------------------------------------
    def passes_list_filter(self, p: Project) -> bool:
        if p.category_id is not None:
            if self.allowed_categories and p.category_id not in self.allowed_categories:
                return False
            if p.category_id in self.blocked_categories:
                return False
        hay = f"{p.title}\n{p.summary}".lower()
        if self.include_kw and not any(k in hay for k in self.include_kw):
            return False
        if any(k in hay for k in self.exclude_kw):
            return False
        return not self.is_admin(p)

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
