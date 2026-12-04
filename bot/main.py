"""Run the watcher: `python -m bot.main` (see README.md)."""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
import socket
import traceback
from datetime import datetime
from logging.handlers import RotatingFileHandler

from .config import build, data_path, load_config
from .fetcher import Blocked, Fetcher, SiteDown
from .platforms.base import Platform
from .slack import Slack
from .store import SeenStore
from .util import JST, seconds_until_active

log = logging.getLogger("bot")


async def watch(plat: Platform, f: Fetcher, store: SeenStore, slack: Slack, cfg: dict) -> None:
    seed_silently = not cfg.get("notify_existing_on_first_run", False)
    max_per_poll = int(cfg.get("max_notifications_per_poll", 15))
    seeded = store.count(plat.name) > 0
    down_since: float | None = None
    error_alerted = False
    log.info("[%s] watching %s every ~%.0fs", plat.name, plat.list_urls(), f.pacer.current)
    active_hours = plat.cfg.get("active_hours")  # e.g. Lancers: maintenance 23:00-08:00 every night

    while True:
        if (asleep := seconds_until_active(active_hours)) > 0:
            log.info("[%s] outside active hours; sleeping %.1f h until %02d:00 JST",
                     plat.name, asleep / 3600, int(active_hours.get("start", 0)))
            down_since, error_alerted = None, False
            await asyncio.sleep(asleep + 5)
            log.info("[%s] active hours: resuming", plat.name)
            continue
        delay = f.pacer.next_delay()
        try:
            t0 = time.monotonic()
            items = await plat.list_new(f, store.has if seeded else None)
            if f.pacer.on_success():
                await slack.alert(plat.name, f"✅ {plat.label}: access is back to normal. Polling every ~{f.pacer.current:.0f}s.")
            if down_since and time.time() - down_since > 1800:
                await slack.alert(plat.name, f"✅ {plat.label}: site reachable again.")
            down_since, error_alerted = None, False

            new = [p for p in items if not store.has(p.key)]
            if not seeded and seed_silently:
                for p in new:
                    store.add(p.key, plat.name, notified=False)
                seeded = True
                log.info("[%s] first run: remembered %d existing projects (not notified)", plat.name, len(new))
            else:
                seeded = True
                # Oldest first, so Slack order = posting order (lists may come from several URLs).
                new.sort(key=lambda p: p.posted_at.timestamp() if p.posted_at else float("inf"))
                sent = 0
                for p in new:
                    if reason := plat.filter_reason(p):
                        log.debug("[%s] skip %s (%s): %s", plat.name, p.id, p.title[:40], reason)
                        store.add(p.key, plat.name, notified=False)
                        continue
                    await plat.enrich(f, p)
                    # Re-check with what the job/client pages added: full description
                    # (excluded words), category group, official-account flag.
                    if reason := plat.filter_reason(p):
                        log.info("[%s] skip %s (%s): %s", plat.name, p.id, p.title[:40], reason)
                        store.add(p.key, plat.name, notified=False)
                        continue
                    if sent >= max_per_poll:  # runaway guard; the rest go out next poll
                        log.warning("[%s] %d+ new projects in one poll; sending the rest next poll", plat.name, sent)
                        break
                    sent += 1
                    if await slack.send_project(p):
                        store.add(p.key, plat.name, notified=True)
                        log.info("[%s] notified %s %s", plat.name, p.id, p.title[:60])
                    # if Slack failed, the project stays unseen and is retried next poll
            log.debug("[%s] poll ok: %d listed, %d new, %.1fs", plat.name, len(items), len(new), time.monotonic() - t0)

        except Blocked as e:
            if f.pacer.on_block():
                await slack.alert(
                    plat.name,
                    f"⚠️ {plat.label}: the site is answering the bot with a CAPTCHA / bot check ({e}).\n"
                    f"The bot does not try to get past CAPTCHAs, so {plat.label} projects can't be read right now. "
                    f"It will check again every ~{f.pacer.cfg.block_cooldown / 60:.0f} min and post here once "
                    f"access works again."
                )
            delay = f.pacer.cfg.block_cooldown

        except SiteDown as e:
            log.warning("[%s] site unavailable: %s", plat.name, e)
            if down_since is None:
                down_since = time.time()
            elif time.time() - down_since > 1800 and not error_alerted:
                await slack.alert(plat.name, f"🛠️ {plat.label}: unreachable for 30+ min ({e}). Will keep retrying.")
                error_alerted = True
            delay = max(delay, 120)

        except Exception as e:  # parse errors etc.: probably a layout change
            log.error("[%s] %s\n%s", plat.name, e, traceback.format_exc())
            if not error_alerted:
                await slack.alert(plat.name, f"❗ {plat.label}: error while reading the site — `{type(e).__name__}: {e}`. Check the bot log.")
                error_alerted = True
            delay = max(delay, 120)

        await asyncio.sleep(delay)


def _startup_text(plat, f, store_count: int) -> str:
    via = "Chrome window" if hasattr(f, "notify") else "proxy" if f.proxy else "direct connection"
    first = "" if store_count else "\nFirst run: projects already listed are remembered silently; only new ones will be posted."
    return (
        f"🟢 *CLC alert bot started* — {plat.label}\n"
        f"Host: `{socket.gethostname()}` · {datetime.now(JST):%Y-%m-%d %H:%M} JST · via {via}\n"
        f"Watching {len(plat.list_urls())} list page(s), every ~{f.pacer.current:.0f}s.{first}"
    )


async def amain(args, stop: asyncio.Event | None = None) -> None:
    cfg = load_config(args.config)
    pairs, data_dir = build(cfg, args.only)
    store = SeenStore(data_dir / "seen.sqlite3")
    store.prune(int(cfg.get("forget_after_days", 60)))
    slack = Slack.from_env([p.name for p, _ in pairs])
    pairs = [(p, f) for p, f in pairs if slack.has(p.name) or log.error("[%s] no Slack webhook; skipped", p.name)]
    stop = stop or asyncio.Event()
    for p, f in pairs:
        if hasattr(f, "notify"):  # browser mode: CAPTCHA requests go to this platform's channel
            f.notify = lambda text, name=p.name: slack.alert(name, text)
    try:
        for p, f in pairs:
            await slack.alert(p.name, _startup_text(p, f, store.count(p.name)))
        tasks = [asyncio.create_task(watch(p, f, store, slack, cfg)) for p, f in pairs]
        waiter = asyncio.create_task(stop.wait())
        done, _ = await asyncio.wait([*tasks, waiter], return_when=asyncio.FIRST_COMPLETED)
        for t in tasks:
            t.cancel()
        for t in done:
            if t is not waiter and t.exception():
                log.error("watcher crashed: %r", t.exception())
        for p, _ in pairs:
            await slack.alert(p.name, f"🔴 *CLC alert bot stopped* — {p.label} ({datetime.now(JST):%H:%M} JST)")
    finally:
        for _, f in pairs:
            await f.aclose()
        await slack.aclose()


def setup_logging(verbose: bool = False, to_console: bool = True) -> None:
    handlers: list[logging.Handler] = [
        RotatingFileHandler(data_path("bot.log"), maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    ]
    if to_console and sys.stdout is not None:
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace")
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Watch CrowdWorks / Lancers / Coconala and post new projects to Slack")
    ap.add_argument("--config", help="path to config.yaml")
    ap.add_argument("--only", nargs="*", help="run only these platforms")
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap.parse_args(argv)


def main() -> None:
    args = parse_args()
    setup_logging(args.verbose)
    try:
        asyncio.run(amain(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
