from __future__ import annotations

import asyncio
import json
import logging
import os

import httpx

from .format import build_message
from .models import Project

log = logging.getLogger(__name__)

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
