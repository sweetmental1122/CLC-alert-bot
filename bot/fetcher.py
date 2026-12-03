"""HTTP access with per-platform pacing and block detection.

Pacing is deliberately polite: the bot never tries to defeat a CAPTCHA or a
bot challenge. When a site starts pushing back it slows down, raises its own
learned floor so it does not hit the same limit again, and tells you on Slack.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import httpx

log = logging.getLogger(__name__)
JST = timezone(timedelta(hours=9))

_CHALLENGE_MARKERS = re.compile(
    r"g-recaptcha|hcaptcha|cf-chl|challenge-platform|AwsWafIntegration|gokuProps|captcha", re.I
)
_MAINTENANCE_MARKERS = re.compile(r"メンテナンス中")


class Blocked(Exception):
    """The site answered with a CAPTCHA / bot challenge / rate limit."""


class SiteDown(Exception):
    """Maintenance or server error: wait, but this is not our fault."""


@dataclass
class PacingConfig:
    interval: float  # seconds between list polls when everything is fine
    min_interval: float  # never poll faster than this, even when auto-tuning down
    max_interval: float  # ceiling while backing off
    jitter: float = 0.2  # +/- fraction of randomness
    detail_gap: float = 1.5  # seconds between detail-page requests
    block_cooldown: float = 600  # pause after a block before trying again
    auto_tune: bool = True  # creep toward min_interval while no blocks occur
    tune_after: int = 30  # successful polls before each 10% step down
    # Slow down at night (JST) when few projects are posted: fewer requests per day
    # means a lower bot-detection profile for the daytime polling that matters.
    quiet_hours: Optional[dict] = None  # {"start": 1, "end": 6, "multiplier": 2}


class Pacer:
    def __init__(self, name: str, cfg: PacingConfig, state_file: Path):
        self.name, self.cfg, self.state_file = name, cfg, state_file
        st = self._load().get(name, {})
        # Learned floor: an interval that previously caused a block, plus margin.
        self.floor = max(cfg.min_interval, float(st.get("floor", cfg.min_interval)))
        self.current = max(self.floor, cfg.interval)
        self.ok_streak = 0
        self.blocked_since: Optional[float] = None

    def _load(self) -> dict:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save(self) -> None:
        data = self._load()
        data[self.name] = {"floor": self.floor, "updated": time.time()}
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def next_delay(self) -> float:
        j = self.cfg.jitter
        delay = self.current * random.uniform(1 - j, 1 + j)
        q = self.cfg.quiet_hours
        if q:
            hour = datetime.now(JST).hour
            start, end = int(q.get("start", 1)), int(q.get("end", 6))
            inside = start <= hour < end if start <= end else (hour >= start or hour < end)
            if inside:
                delay *= float(q.get("multiplier", 2))
        return delay

    def on_success(self) -> bool:
        """Returns True if this success ends a blocked period."""
        recovered = self.blocked_since is not None
        self.blocked_since = None
        self.ok_streak += 1
        if self.cfg.auto_tune and self.ok_streak >= self.cfg.tune_after and self.current > self.floor:
            self.current = max(self.floor, self.current * 0.9)
            self.ok_streak = 0
            log.info("[%s] no blocks lately, interval -> %.0fs", self.name, self.current)
        return recovered

    def on_block(self) -> bool:
        """Returns True if this is the first block of an episode."""
        first = self.blocked_since is None
        if first:
            self.blocked_since = time.time()
            # The interval we were at was too fast: never go below 1.5x of it again.
            self.floor = min(self.cfg.max_interval, max(self.floor, self.current * 1.5))
            self._save()
        self.current = min(self.cfg.max_interval, max(self.floor, self.current * 2))
        self.ok_streak = 0
        log.warning("[%s] blocked; floor=%.0fs interval=%.0fs", self.name, self.floor, self.current)
        return first


class Fetcher:
    def __init__(
        self,
        name: str,
        pacing: PacingConfig,
        state_file: Path,
        user_agent: str,
        proxy: Optional[str],
        proxy_fallback_direct: bool = True,
    ):
        self.name = name
        self.pacer = Pacer(name, pacing, state_file)
        self.proxy = proxy
        self.fallback = proxy_fallback_direct
        self._headers = {
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ja,en;q=0.8",
        }
        self.client = self._make(proxy)
        self._direct: Optional[httpx.AsyncClient] = None
        self._last_request = 0.0

    def _make(self, proxy: Optional[str]) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers=self._headers,
            proxy=proxy or None,
            follow_redirects=True,
            timeout=httpx.Timeout(20.0, connect=10.0),
        )

    async def _request(self, url: str) -> httpx.Response:
        proxy_errors = (httpx.ProxyError, httpx.ConnectError, httpx.ConnectTimeout)
        last: Exception | None = None
        # The proxy provider sometimes refuses a connection ("403 Forbidden" on CONNECT)
        # and accepts the next one: retry through the proxy a couple of times first.
        for wait in (0, 1.0, 2.0) if self.proxy else (0,):
            if wait:
                await asyncio.sleep(wait)
            try:
                return await self.client.get(url)
            except proxy_errors as e:
                last = e
        if not (self.proxy and self.fallback):
            raise last  # type: ignore[misc]
        # Proxy still failing: don't miss projects, go direct for this request.
        log.warning("[%s] proxy failed 3x (%s: %s); fetching directly", self.name, type(last).__name__, last)
        self._direct = self._direct or self._make(None)
        return await self._direct.get(url)

    async def get(self, url: str, *, detail: bool = False) -> str:
        if detail:
            wait = self.pacer.cfg.detail_gap - (time.monotonic() - self._last_request)
            if wait > 0:
                await asyncio.sleep(wait)
        self._last_request = time.monotonic()
        try:
            r = await self._request(url)
        except httpx.HTTPError as e:
            raise SiteDown(f"{type(e).__name__}: {e}") from e
        text = r.text
        if r.headers.get("x-amzn-waf-action") or r.status_code in (202, 403, 429):
            raise Blocked(f"HTTP {r.status_code} {r.headers.get('x-amzn-waf-action', '')} {url}")
        if r.status_code >= 500:
            if _MAINTENANCE_MARKERS.search(text):
                raise SiteDown(f"maintenance (HTTP {r.status_code})")
            raise SiteDown(f"HTTP {r.status_code}")
        if r.status_code == 404 and detail:
            raise FileNotFoundError(url)
        r.raise_for_status()
        # A 200 page that is really a challenge page (small, with challenge markers).
        if len(text) < 30000 and _CHALLENGE_MARKERS.search(text):
            raise Blocked(f"challenge page {url}")
        return text

    async def aclose(self) -> None:
        await self.client.aclose()
        if self._direct:
            await self._direct.aclose()
