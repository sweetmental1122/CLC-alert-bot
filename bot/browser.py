"""Reading a site through a visible Chrome window, for sites that answer plain HTTP
requests with a CAPTCHA (Lancers, since its 2026-12-04 maintenance).

Same interface as fetcher.Fetcher (get / pacer / proxy / aclose), so the platform
code and the watch loop don't change.

What this does NOT do: solve CAPTCHAs, hide that the browser is automated, or run
headless. When Lancers shows its "Human Verification" page, the bot posts to Slack,
brings the window to the front and waits, without reloading, until a person has
solved it. Then it carries on from the same page. Each CAPTCHA also counts as a
block for pacing, so the bot settles on an interval Lancers accepts.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Awaitable, Callable, Optional

from .fetcher import Blocked, Pacer, PacingConfig, SiteDown, _MAINTENANCE_MARKERS

log = logging.getLogger(__name__)

# AWS WAF CAPTCHA / challenge page. The real search page is ~300 KB, the challenge ~2 KB.
_CHALLENGE = re.compile(r"Human Verification|AwsWafIntegration|gokuProps|awswaf", re.I)
_REAL_PAGE = re.compile(r"/work/detail/\d+|/client/")


def is_challenge(html: str) -> bool:
    return len(html) < 60000 and bool(_CHALLENGE.search(html)) and not _REAL_PAGE.search(html)


Notify = Callable[[str], Awaitable[None]]


class BrowserFetcher:
    def __init__(
        self,
        name: str,
        label: str,
        pacing: PacingConfig,
        state_file: Path,
        profile_dir: Path,
        channel: str = "chrome",
        reminder_minutes: float = 30,
        challenge_grace: float = 10,
    ):
        self.name, self.label = name, label
        self.pacer = Pacer(name, pacing, state_file)
        self.proxy = None  # the browser connects directly, like a person browsing
        self.profile_dir = profile_dir
        self.channel = channel
        self.reminder = reminder_minutes * 60
        self.grace = challenge_grace
        self.notify: Optional[Notify] = None  # set by main: posts to this platform's Slack channel
        self._pw = None
        self._ctx = None
        self._page = None
        self._lock = asyncio.Lock()
        self._last_request = 0.0

    # --- browser lifecycle ---------------------------------------------------------
    async def _ensure(self):
        if self._page and not self._page.is_closed():
            return self._page
        if self._ctx is None:
            from playwright.async_api import async_playwright

            self._pw = self._pw or await async_playwright().start()
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            kw = dict(
                user_data_dir=str(self.profile_dir),
                headless=False,
                locale="ja-JP",
                timezone_id="Asia/Tokyo",
                viewport=None,  # use the real window size
                args=["--window-size=1200,900"],
            )
            try:
                self._ctx = await self._pw.chromium.launch_persistent_context(channel=self.channel or None, **kw)
            except Exception as e:
                if not self.channel:
                    raise
                log.warning("[%s] could not start %s (%s); using Playwright's Chromium", self.name, self.channel, e)
                self._ctx = await self._pw.chromium.launch_persistent_context(**kw)
            # Closing the window by hand shouldn't kill the watcher: reopen on next poll.
            self._ctx.on("close", lambda *_: self._forget_context())
            log.info("[%s] browser window opened (profile %s)", self.name, self.profile_dir)
        pages = [p for p in self._ctx.pages if not p.is_closed()]
        self._page = pages[0] if pages else await self._ctx.new_page()
        return self._page

    def _forget_context(self) -> None:
        self._ctx = self._page = None

    async def aclose(self) -> None:
        try:
            if self._ctx:
                await self._ctx.close()
        except Exception:
            pass
        try:
            if self._pw:
                await self._pw.stop()
        except Exception:
            pass
        self._ctx = self._page = self._pw = None

    # --- fetching ------------------------------------------------------------------
    async def get(self, url: str, *, detail: bool = False) -> str:
        async with self._lock:  # one window, one navigation at a time
            if detail:
                wait = self.pacer.cfg.detail_gap - (time.monotonic() - self._last_request)
                if wait > 0:
                    await asyncio.sleep(wait)
            self._last_request = time.monotonic()
            try:
                page = await self._ensure()
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                html = await page.content()
            except Exception as e:
                if "Target" in str(e) and "closed" in str(e):
                    self._forget_context()
                raise SiteDown(f"browser: {type(e).__name__}: {str(e).splitlines()[0]}") from e

            status = resp.status if resp else 200
            if is_challenge(html):
                html = await self._wait_for_human(page, url)
                status = 200
            if status >= 500:
                raise SiteDown(f"maintenance (HTTP {status})" if _MAINTENANCE_MARKERS.search(html) else f"HTTP {status}")
            if status == 404 and detail:
                raise FileNotFoundError(url)
            if status in (403, 429):
                raise Blocked(f"HTTP {status} {url}")
            return html

    async def _content(self, page) -> str:
        try:
            return await page.content()
        except Exception:  # mid-navigation right after the CAPTCHA is solved
            return ""

    async def _wait_for_human(self, page, url: str) -> str:
        # A plain JS challenge passes by itself in a real browser within a few seconds.
        deadline = time.monotonic() + self.grace
        while time.monotonic() < deadline:
            await asyncio.sleep(1)
            html = await self._content(page)
            if html and not is_challenge(html):
                return html

        # Lancers' CAPTCHA comes back every 60 min whatever the polling speed (seen
        # 2026-12-04: 60.3 and 60.4 min apart at 15 s and 22 s), so don't slow down for it.
        # Only mark the episode, so the watcher posts ✅ once it continues.
        first = self.pacer.blocked_since is None
        if first:
            self.pacer.blocked_since = time.time()
        log.warning("[%s] CAPTCHA shown; waiting for someone to solve it in the browser window", self.name)
        try:
            await page.bring_to_front()
        except Exception:
            pass
        await self._say(
            f"⚠️ {self.label}: Lancers is asking for *Human Verification*.\n"
            f"Please solve it in the *{self.label} Chrome window* on `{_host()}`. "
            f"The bot is paused until then and will post here when it continues."
            + ("" if first else " (again)")
        )

        asked = time.monotonic()
        while True:
            await asyncio.sleep(3)
            html = await self._content(page)
            if html and not is_challenge(html):
                waited = (time.monotonic() - asked) / 60
                log.info("[%s] CAPTCHA solved after %.1f min; continuing", self.name, waited)
                if _REAL_PAGE.search(html) or page.url.split("#")[0] == url:
                    return html
                # Solved, but we're not on the page we wanted: load it again.
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                html = await page.content()
                if not is_challenge(html):
                    return html
                asked = time.monotonic()
            if time.monotonic() - asked > self.reminder:
                asked = time.monotonic()
                await self._say(f"⏰ {self.label}: still waiting for the Human Verification in the Chrome window on `{_host()}`.")

    async def _say(self, text: str) -> None:
        if not self.notify:  # e.g. `python -m bot.check`: no Slack, use the console
            print(text, flush=True)
        else:
            try:
                await self.notify(text)
            except Exception as e:
                log.warning("[%s] Slack alert failed: %s", self.name, e)


def _host() -> str:
    import socket

    return socket.gethostname()
