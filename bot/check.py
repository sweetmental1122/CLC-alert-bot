"""One-shot check without touching the seen-database.

    python -m bot.check                 # fetch each platform once, print what would be sent
    python -m bot.check lancers         # one platform
    python -m bot.check coconala --send # also post the newest matching project to Slack, marked as a preview
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from .config import build, load_config
from .slack import Slack


async def run(names: list[str], send: bool, limit: int) -> None:
    cfg = load_config()
    pairs, _ = build(cfg, names or None)
    slack = None
    if send:
        slack = Slack.from_env([p.name for p, _ in pairs])
    for plat, f in pairs:
        print(f"\n===== {plat.label} =====")
        try:
            items = await plat.list_new(f)
        except Exception as e:
            print(f"  FAILED: {type(e).__name__}: {e}")
            continue
        ok = [p for p in items if plat.passes_list_filter(p)]
        print(f"  {len(items)} listed, {len(ok)} pass category/keyword/admin filters")
        for p in items[: max(limit * 5, 15)]:
            reason = plat.filter_reason(p) or "OK -> would notify"
            when = f"{p.posted_at:%m-%d %H:%M}" if p.posted_at else "--"
            print(f"    {when} cat={p.category_id}/{p.extra.get('parent_category_id', '-')} "
                  f"{p.title[:38]!r}: {reason}")
        final = []
        for p in ok[:limit]:
            await plat.enrich(f, p)
            reason = plat.filter_reason(p)  # re-check with job/client page info
            if reason is None:
                final.append(p)
            flag = f"  [SKIP after job page: {reason}]" if reason else ""
            print(f"\n  - {p.title[:70]}{flag}")
            print(f"    {p.url}")
            print(f"    cat={p.category_id} posted={p.posted_at} closes={p.closes_at} applicants={p.applicants}")
            print(f"    client={p.client_name} {p.client_url} last_login={p.client_last_login_minutes}min ({p.client_last_login_text})")
            print(f"    avatar={p.client_avatar}")
            print(f"    budget={p.budget} summary={p.summary[:80]!r}")
        if slack and final:
            await slack.send_project(final[0], preview=True)
            print(f"  -> sent preview of {final[0].id} to Slack")
        await f.aclose()
    if slack:
        await slack.aclose()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("platforms", nargs="*")
    ap.add_argument("--send", action="store_true", help="post the newest matching project to Slack")
    ap.add_argument("--limit", type=int, default=3, help="how many projects to enrich and print")
    a = ap.parse_args()
    asyncio.run(run(a.platforms, a.send, a.limit))


if __name__ == "__main__":
    main()
