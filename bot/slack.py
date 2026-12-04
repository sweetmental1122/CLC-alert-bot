from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime
from typing import Optional

import httpx

from .models import Project
from .util import JST, minutes_since, shorten

log = logging.getLogger(__name__)

PLATFORM_STYLE = {
    "crowdworks": ("🟦", "CrowdWorks"),
    "lancers": ("🟩", "Lancers"),
    "coconala": ("🟧", "ココナラ"),
}


def _fmt_dt(dt: Optional[datetime], with_ago: bool = False) -> str:
    if not dt:
        return "—"
    dt = dt.astimezone(JST)
    s = dt.strftime("%Y-%m-%d %H:%M") if (dt.hour or dt.minute) else dt.strftime("%Y-%m-%d")
    if with_ago and (m := minutes_since(dt)) is not None:
        s += f"（{_fmt_minutes(m)}前）"
    return s


def _fmt_minutes(m: int) -> str:
    if m < 60:
        return f"{m}分"
    if m < 1440:
        return f"{m // 60}時間{m % 60}分" if m % 60 else f"{m // 60}時間"
    return f"{m // 1440}日"


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_message(p: Project, preview: bool = False) -> dict:
    icon, label = PLATFORM_STYLE.get(p.platform, ("⬜", p.platform))
    if p.client_last_login_minutes is not None:
        login = f"{p.client_last_login_minutes}分前"
        if p.client_last_login_minutes >= 60:
            login += f"（{_fmt_minutes(p.client_last_login_minutes)}）"
        if p.client_last_login_text and not p.client_last_login_text.endswith("前"):
            login += f" ※サイト表示: {p.client_last_login_text}"
    else:
        login = p.client_last_login_text or "—"

    summary = {"type": "section", "text": {"type": "mrkdwn", "text": _esc(shorten(p.summary, 600)) or "（概要なし）"}}
    if p.client_avatar and not p.client_avatar.lower().split("?")[0].endswith(".svg"):
        summary["accessory"] = {"type": "image", "image_url": p.client_avatar, "alt_text": p.client_name or "client"}

    fields = [
        f"*📅 掲載日 / Posted*\n{_fmt_dt(p.posted_at, with_ago=True)}",
        f"*⏳ 締切 / Closes*\n{_fmt_dt(p.closes_at)}",
        f"*👥 応募数 / Applicants*\n{p.applicants if p.applicants is not None else '—'}",
        f"*💴 予算 / Budget*\n{_esc(p.budget) or '—'}",
        f"*🧑‍💼 クライアント / Client*\n<{p.client_url}|{_esc(p.client_name)}>" if p.client_url else f"*🧑‍💼 クライアント / Client*\n{_esc(p.client_name) or '—'}",
        f"*🕒 最終ログイン / Last login*\n{login}",
    ]
    links = p.url + ("\n" + p.client_url if p.client_url else "")
    buttons = [{"type": "button", "text": {"type": "plain_text", "text": "案件を開く / Open"}, "url": p.url, "style": "primary"}]
    if p.client_url:
        buttons.append({"type": "button", "text": {"type": "plain_text", "text": "クライアント / Client"}, "url": p.client_url})

    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": shorten(f"{icon} {p.title}", 150), "emoji": True}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"*{label}*  ·  ID {p.id}  ·  検出 {datetime.now(JST):%H:%M:%S}" + ("  ·  🔍 *表示確認用プレビュー（新着ではありません / not a new project）*" if preview else "")}]},
        summary,
        {"type": "section", "fields": [{"type": "mrkdwn", "text": t} for t in fields]},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*🔗 Links*\n```{links}```"}},
        {"type": "actions", "elements": buttons},
        {"type": "divider"},
    ]
    return {"text": f"{icon} [{label}] {p.title}\n{p.url}", "blocks": blocks, "unfurl_links": False, "unfurl_media": False}


class Slack:
    """Posts through Slack Incoming Webhooks: one webhook (channel) per platform.

    The webhook for a platform comes from `<PLATFORM>_SLACK_WEBHOOK_URL`
    (e.g. CROWDWORKS_SLACK_WEBHOOK_URL), falling back to SLACK_WEBHOOK_URL.
    """

    def __init__(self, webhooks: dict[str, str], alert_webhook_url: str = ""):
        self.webhooks = {k: v for k, v in webhooks.items() if v}
        if not self.webhooks:
            raise ValueError("No Slack webhook configured: set <PLATFORM>_SLACK_WEBHOOK_URL or SLACK_WEBHOOK_URL in .env")
        self.alert_webhook_url = alert_webhook_url
        self.client = httpx.AsyncClient(timeout=15)
        self._locks: dict[str, asyncio.Lock] = {}

    @classmethod
    def from_env(cls, platforms) -> "Slack":
        default = os.getenv("SLACK_WEBHOOK_URL", "")
        hooks = {name: os.getenv(f"{name.upper()}_SLACK_WEBHOOK_URL", "") or default for name in platforms}
        return cls(hooks, os.getenv("SLACK_ALERT_WEBHOOK_URL", ""))

    def has(self, platform: str) -> bool:
        return platform in self.webhooks

    async def _post(self, url: str, payload: dict) -> bool:
        lock = self._locks.setdefault(url, asyncio.Lock())
        async with lock:  # Slack allows ~1 message/second per webhook
            for _ in range(5):
                try:
                    r = await self.client.post(url, json=payload)
                except httpx.HTTPError as e:
                    log.warning("slack unreachable: %s", e)
                    await asyncio.sleep(5)
                    continue
                if r.status_code == 200:
                    await asyncio.sleep(1.0)
                    return True
                if r.status_code == 429:
                    await asyncio.sleep(float(r.headers.get("Retry-After", 2)))
                    continue
                # Blocks rejected (usually an avatar URL Slack can't fetch):
                # first retry without the image, then as plain text.
                if "blocks" in payload:
                    log.warning("slack rejected message (%s %s); simplifying", r.status_code, r.text[:200])
                    if any("accessory" in b for b in payload["blocks"]):
                        payload = {**payload, "blocks": [{k: v for k, v in b.items() if k != "accessory"} for b in payload["blocks"]]}
                    else:
                        payload = {"text": payload.get("text", "")}
                    continue
                log.error("slack post failed: %s %s", r.status_code, r.text[:300])
                return False
            return False

    async def send_project(self, p: Project, preview: bool = False) -> bool:
        return await self._post(self.webhooks[p.platform], build_message(p, preview))

    async def alert(self, platform: str, text: str) -> bool:
        url = self.alert_webhook_url or self.webhooks.get(platform)
        return await self._post(url, {"text": text}) if url else False

    async def aclose(self) -> None:
        await self.client.aclose()


def preview(p: Project) -> str:
    return json.dumps(build_message(p), ensure_ascii=False, indent=1)
