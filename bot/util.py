from __future__ import annotations

import html as _html
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

JST = timezone(timedelta(hours=9))


def text_of(html: str) -> str:
    """Rough visible text of an HTML page, whitespace-collapsed."""
    t = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", " ", html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", _html.unescape(t)).strip()


def jp_date(s: str) -> Optional[datetime]:
    """'2026年12月03日' / '2026/12/03' (+ optional ' 17:05') -> JST datetime."""
    m = re.search(r"(\d{4})[年/.-](\d{1,2})[月/.-](\d{1,2})日?(?:\D{0,3}(\d{1,2}):(\d{2}))?", s or "")
    if not m:
        return None
    y, mo, d, hh, mm = m.groups()
    return datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), tzinfo=JST)


def from_epoch(v) -> Optional[datetime]:
    try:
        return datetime.fromtimestamp(int(v), JST) if v else None
    except (TypeError, ValueError, OSError):
        return None


def ago_to_minutes(s: str) -> Optional[int]:
    """'約8時間' / '3分前' / '2日前' / '1時間以内' / '30 minutes' -> minutes (approximate)."""
    if not s:
        return None
    s = s.strip()
    total, found = 0, False
    for num, unit in re.findall(r"(\d+)\s*(秒|分|時間|日|週間|ヶ月|か月|カ月|年|second|minute|hour|day)", s):
        found = True
        n = int(num)
        total += {
            "秒": 0, "second": 0,
            "分": n, "minute": n,
            "時間": n * 60, "hour": n * 60,
            "日": n * 1440, "day": n * 1440,
            "週間": n * 10080,
            "ヶ月": n * 43200, "か月": n * 43200, "カ月": n * 43200,
            "年": n * 525600,
        }[unit]
    if found:
        return total
    if re.search(r"ログイン中|オンライン|たった今|今", s):
        return 0
    return None


def minutes_since(dt: Optional[datetime]) -> Optional[int]:
    if not dt:
        return None
    return max(0, int((datetime.now(JST) - dt).total_seconds() // 60))


def shorten(s: str, n: int) -> str:
    s = re.sub(r"[ \t　]+", " ", (s or "").replace("\r", "")).strip()
    s = re.sub(r"\n{2,}", "\n", s)
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def seconds_until_active(hours: Optional[dict], now: Optional[datetime] = None) -> float:
    """0 inside active_hours ({start: 8, end: 23}, JST, end exclusive), else seconds until `start`."""
    if not hours:
        return 0.0
    now = now or datetime.now(JST)
    start, end = int(hours.get("start", 0)), int(hours.get("end", 24))
    h = now.hour
    inside = start <= h < end if start <= end else (h >= start or h < end)
    if inside:
        return 0.0
    nxt = now.replace(hour=start, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    return (nxt - now).total_seconds()
