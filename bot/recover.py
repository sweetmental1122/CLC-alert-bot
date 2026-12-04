"""Post projects that were missed (e.g. because of a filter bug), then mark them notified.

    python -m bot.recover --since "2026-12-04 03:00"            # dry run: list what would be sent
    python -m bot.recover --since "2026-12-04 03:00" --send     # post them to Slack

Stop the running bot first (Quit in the tray menu) so both don't write the database at once.
It reads the per-category newest lists (not the site-wide list, which has moved on), so it
can find projects posted hours ago.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime

from .config import build, data_path, load_config
from .platforms.base import with_page
from .slack import Slack
from .store import SeenStore
from .util import JST

RECOVERY_LISTS = {
    "crowdworks": [
        "https://crowdworks.jp/public/jobs/search?category_id=226&order=new",  # システム開発
        "https://crowdworks.jp/public/jobs/search?category_id=230&order=new",  # ホームページ制作・Webデザイン
        "https://crowdworks.jp/public/jobs/search?category_id=235&order=new",  # ECサイト・ネットショップ構築
    ],
    "coconala": [
        "https://coconala.com/requests/categories/11",  # IT相談・システム開発
        "https://coconala.com/requests/categories/22",  # Webサイト制作・Webデザイン
    ],
}


async def run(since: datetime, send: bool, names: list[str], db: str | None = None) -> None:
    cfg = load_config()
    pairs, _ = build(cfg, names)
    store = SeenStore(db or data_path("seen.sqlite3"))
    slack = Slack.from_env([p.name for p, _ in pairs]) if send else None
    total = 0
    for plat, f in pairs:
        found = {}
        for url in RECOVERY_LISTS.get(plat.name, []):
            for page in (1, 2, 3):
                batch = plat.parse_page(await f.get(with_page(url, page), detail=True))
                recent = [p for p in batch if p.posted_at and p.posted_at >= since]
                for p in recent:
                    found.setdefault(p.key, p)
                if len(recent) < len(batch) or not batch:
                    break  # reached projects older than --since
        candidates = sorted(
            (p for p in found.values() if not store.was_notified(p.key) and plat.filter_reason(p) is None),
            key=lambda p: p.posted_at,
        )
        print(f"\n===== {plat.label}: {len(found)} posted since {since:%m-%d %H:%M}, "
              f"{len(candidates)} not yet notified and pass list filters =====")
        for p in candidates:
            await plat.enrich(f, p)
            reason = plat.filter_reason(p)
            mark = f"skip: {reason}" if reason else ("SEND" if send else "would send")
            print(f"  {p.posted_at:%m-%d %H:%M} {p.id} {p.title[:50]!r} -> {mark}")
            if reason:
                continue
            total += 1
            if slack and await slack.send_project(p):
                store.mark_notified(p.key, plat.name)
        await f.aclose()
    if slack:
        await slack.aclose()
    print(f"\n{total} project(s) {'sent' if send else 'would be sent (add --send)'}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True, help='JST time, e.g. "2026-12-04 03:00"')
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--db", help="seen.sqlite3 to use (default: data/seen.sqlite3 next to the program)")
    ap.add_argument("platforms", nargs="*", default=["crowdworks", "coconala"])
    a = ap.parse_args()
    since = datetime.strptime(a.since, "%Y-%m-%d %H:%M").replace(tzinfo=JST)
    asyncio.run(run(since, a.send, a.platforms, a.db))


if __name__ == "__main__":
    main()
