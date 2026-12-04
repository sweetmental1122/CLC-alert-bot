"""Slack Block Kit layout for one project."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from .models import Project
from .util import JST, minutes_since

PLATFORM_LABEL = {"crowdworks": "CrowdWorks", "lancers": "Lancers", "coconala": "ココナラ"}

# The description preview: just the first few lines, enough to get the gist.
PREVIEW_MAX_LINES = 4
PREVIEW_MAX_CHARS = 220

# Lines that are only a section label (【依頼内容】, ◯依頼の背景・目的, ■概要 ...) say little
# on their own, so the preview skips them and shows the text that follows.
_LABEL_ONLY = re.compile(
    r"^\s*(?:【[^】]{1,30}】|[■□◆◇◯〇▼▽▶►●#＃]\s*\S.{0,25}|＜[^＞]{1,30}＞|<[^>]{1,30}>|\[[^\]]{1,30}\])\s*[:：]?\s*$"
)


def _fmt_dt(dt: Optional[datetime], with_ago: bool = False) -> str:
    if not dt:
        return "—"
    dt = dt.astimezone(JST)
    s = dt.strftime("%Y-%m-%d %H:%M") if (dt.hour or dt.minute) else dt.strftime("%Y-%m-%d")
    if with_ago and (m := minutes_since(dt)) is not None:
        if m < 60:
            s += f"（{m}分前）"
        elif m < 1440:
            s += f"（{m // 60}時間前）"
        else:
            s += f"（{m // 1440}日前）"
    return s


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def preview_lines(raw: str) -> tuple[list[str], bool]:
    """First few meaningful lines of a description, and whether more text follows."""
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n").replace("　", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    lines = [ln for ln in lines if ln and not _LABEL_ONLY.match(ln)]
    out, used = [], 0
    for ln in lines:
        if len(out) >= PREVIEW_MAX_LINES or used >= PREVIEW_MAX_CHARS:
            return out, True
        room = PREVIEW_MAX_CHARS - used
        if len(ln) > room:
            out.append(ln[: max(room, 20)].rstrip())
            return out, True
        out.append(ln)
        used += len(ln)
    return out, False


def summary_block(raw: str) -> dict:
    """The description preview as a Slack block quote (the ▌ style)."""
    lines, more = preview_lines(raw)
    if not lines:
        lines = ["（概要なし）"]
    body = "\n".join(lines) + ("…" if more else "")
    return {
        "type": "rich_text",
        "elements": [{"type": "rich_text_quote", "elements": [{"type": "text", "text": body}]}],
    }


def build_message(p: Project, preview: bool = False) -> dict:
    label = PLATFORM_LABEL.get(p.platform, p.platform)
    client = f"<{p.client_url}|{_esc(p.client_name)}>" if p.client_url else (_esc(p.client_name) or "—")
    # Last login exactly as the platform shows it.
    login = _esc(p.client_last_login_text) or "—"

    fields = {
        "type": "section",
        "fields": [
            {"type": "mrkdwn", "text": f"*📅 掲載日 / Posted*\n{_fmt_dt(p.posted_at, with_ago=True)}"},
            {"type": "mrkdwn", "text": f"*⏳ 締切 / Closes*\n{_fmt_dt(p.closes_at)}"},
            {"type": "mrkdwn", "text": f"*👥 応募数 / Applicants*\n{p.applicants if p.applicants is not None else '—'}"},
            {"type": "mrkdwn", "text": f"*💴 予算 / Budget*\n{_esc(p.budget) or '—'}"},
            {"type": "mrkdwn", "text": f"*🧑‍💼 クライアント / Client*\n{client}"},
            {"type": "mrkdwn", "text": f"*🕒 最終ログイン / Last login*\n{login}"},
        ],
    }
    if p.client_avatar and not p.client_avatar.lower().split("?")[0].endswith(".svg"):
        fields["accessory"] = {"type": "image", "image_url": p.client_avatar, "alt_text": p.client_name or "client"}

    # Slack has no font-size control: the header block is its only larger text size
    # (bold, about 3-4 pt above normal message text), so the title uses it.
    title = p.title if len(p.title) <= 150 else p.title[:149] + "…"
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": title, "emoji": True}},
        summary_block(p.extra.get("body") or p.summary),
        fields,
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*🔗 Links*\n```{p.url}```"}},
        {"type": "actions", "elements": [
            {"type": "button", "text": {"type": "plain_text", "text": "案件を開く / Open"}, "url": p.url, "style": "primary"}
        ]},
        {"type": "divider"},
    ]
    # `text` is the push-notification / fallback text, not shown in the message body.
    prefix = "[プレビュー] " if preview else ""
    return {"text": f"{prefix}[{label}] {p.title}\n{p.url}", "blocks": blocks, "unfurl_links": False, "unfurl_media": False}
