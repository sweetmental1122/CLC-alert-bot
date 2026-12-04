"""Slack Block Kit layout for one project."""
from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Optional

from .models import Project
from .util import JST, minutes_since

PLATFORM_LABEL = {"crowdworks": "CrowdWorks", "lancers": "Lancers", "coconala": "ココナラ"}

SUMMARY_MAX_CHARS = 1200
SUMMARY_MAX_LINES = 28

# Line starts that make a line a bullet item / a heading.
_BULLET = re.compile(r"^\s*(?:[・･•●○◦▪▫‣\-－‐―*＊✓✔☑☆★→⇒]|[0-9０-９]+[.)．）]|[①-⑳])\s*")
_NUMBERED = re.compile(r"^\s*(?:[0-9０-９]+[.)．）]|[①-⑳])\s*")
_HEADING = re.compile(r"^\s*(?:【[^】]{1,30}】\s*$|[■□◆◇◯〇▼▽▶►#＃]\s*\S.{0,30}$|＜[^＞]{1,30}＞\s*$|<[^>]{1,30}>\s*$|\[[^\]]{1,30}\]\s*$)")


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


def _text(t: str, **style) -> dict:
    el = {"type": "text", "text": t}
    if style:
        el["style"] = style
    return el


def summary_block(raw: str) -> dict:
    """Turn a plain-text job description into a Slack rich_text block:
    headings in bold, bullet/numbered lines as real lists, paragraphs kept together."""
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n").replace("　", " ")
    lines = [ln.rstrip() for ln in text.split("\n")]
    # Collapse runs of blank lines, drop leading/trailing blanks.
    cleaned: list[str] = []
    for ln in lines:
        if ln.strip() or (cleaned and cleaned[-1].strip()):
            cleaned.append(ln)
    while cleaned and not cleaned[-1].strip():
        cleaned.pop()

    truncated = False
    out_lines, used = [], 0
    for ln in cleaned:
        if len(out_lines) >= SUMMARY_MAX_LINES or used + len(ln) > SUMMARY_MAX_CHARS:
            truncated = True
            break
        out_lines.append(ln)
        used += len(ln)
    if truncated and out_lines and not out_lines[-1].strip():
        out_lines.pop()

    elements: list[dict] = []
    para: list[str] = []
    items: list[str] = []
    numbered = False

    def flush_para():
        if para:
            elements.append({"type": "rich_text_section", "elements": [_text("\n".join(para) + "\n")]})
            para.clear()

    def flush_list():
        nonlocal numbered
        if items:
            elements.append({
                "type": "rich_text_list",
                "style": "ordered" if numbered else "bullet",
                "elements": [{"type": "rich_text_section", "elements": [_text(i)]} for i in items],
            })
            items.clear()
        numbered = False

    for ln in out_lines:
        s = ln.strip()
        if not s:
            flush_list()
            flush_para()
            continue
        if _HEADING.match(s):
            flush_list()
            flush_para()
            elements.append({"type": "rich_text_section", "elements": [_text(s, bold=True)]})
            continue
        if _BULLET.match(s):
            flush_para()
            is_num = bool(_NUMBERED.match(s))
            if items and is_num != numbered:
                flush_list()
            numbered = is_num
            item = _BULLET.sub("", s, count=1).strip()
            if item:
                items.append(item)
            continue
        flush_list()
        para.append(s)
    flush_list()
    flush_para()

    if truncated:
        elements.append({"type": "rich_text_section", "elements": [
            _text("…（続きは案件ページで / continued on the project page）", italic=True)
        ]})
    if not elements:
        elements = [{"type": "rich_text_section", "elements": [_text("（概要なし）", italic=True)]}]
    return {"type": "rich_text", "elements": elements}


def _bot_icon(platform: str) -> str:
    """Optional: the image URL of this channel's bot avatar (e.g. CROWDWORKS_SLACK_ICON_URL)."""
    return os.getenv(f"{platform.upper()}_SLACK_ICON_URL", "") or os.getenv("SLACK_ICON_URL", "")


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

    meta = f"*{label}*  ·  ID {p.id}  ·  検出 {datetime.now(JST):%H:%M:%S}"
    if preview:
        meta += "  ·  🔍 *表示確認用プレビュー（新着ではありません / not a new project）*"
    context = []
    if icon := _bot_icon(p.platform):
        context.append({"type": "image", "image_url": icon, "alt_text": label})
    context.append({"type": "mrkdwn", "text": meta})

    title = p.title if len(p.title) <= 150 else p.title[:149] + "…"
    blocks = [
        {"type": "context", "elements": context},
        {"type": "header", "text": {"type": "plain_text", "text": title, "emoji": True}},
        summary_block(p.extra.get("body") or p.summary),
        fields,
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*🔗 Links*\n```{p.url}```"}},
        {"type": "actions", "elements": [
            {"type": "button", "text": {"type": "plain_text", "text": "案件を開く / Open"}, "url": p.url, "style": "primary"}
        ]},
        {"type": "divider"},
    ]
    return {"text": f"[{label}] {p.title}\n{p.url}", "blocks": blocks, "unfurl_links": False, "unfurl_media": False}
