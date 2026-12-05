// Slack Block Kit layout for one Lancers project: the same layout as the Python bot
// (bot/format.py), so messages from the extension and from the bot look alike.
// Loaded by background.js with importScripts(); pure functions only.

const PREVIEW_MAX_LINES = 4;
const PREVIEW_MAX_CHARS = 220;
// Lines that are only a section label (【依頼内容】, ■概要 ...) are skipped in the preview.
const LABEL_ONLY = /^\s*(?:【[^】]{1,30}】|[■□◆◇◯〇▼▽▶►●#＃]\s*\S.{0,25}|＜[^＞]{1,30}＞|<[^>]{1,30}>|\[[^\]]{1,30}\])\s*[:：]?\s*$/;

function esc(s) {
  return (s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function fmtJst(ms) {
  if (!ms) return "—";
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Tokyo", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(new Date(ms)).map((x) => [x.type, x.value])
  );
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;
}

function previewLines(raw) {
  const text = (raw || "").replace(/\r\n?/g, "\n").replace(/　/g, " ");
  const lines = text.split("\n").map((l) => l.replace(/[ \t]+/g, " ").trim()).filter((l) => l && !LABEL_ONLY.test(l));
  const out = [];
  let used = 0;
  for (const ln of lines) {
    if (out.length >= PREVIEW_MAX_LINES || used >= PREVIEW_MAX_CHARS) return [out, true];
    const room = PREVIEW_MAX_CHARS - used;
    if (ln.length > room) {
      out.push(ln.slice(0, Math.max(room, 20)).trimEnd());
      return [out, true];
    }
    out.push(ln);
    used += ln.length;
  }
  return [out, false];
}

function buildMessage(job) {
  const [lines, more] = previewLines(job.description || job.summary);
  const body = (lines.length ? lines : ["（概要なし）"]).join("\n") + (more ? "…" : "");
  const client = job.clientUrl ? `<${job.clientUrl}|${esc(job.clientName)}>` : esc(job.clientName) || "—";
  const fields = {
    type: "section",
    fields: [
      { type: "mrkdwn", text: "*📅 掲載日 / Posted*\n—" }, // Lancers shows no date to logged-out pages
      { type: "mrkdwn", text: `*⏳ 締切 / Closes*\n${fmtJst(job.closesAt)}` },
      { type: "mrkdwn", text: `*👥 応募数 / Applicants*\n${job.applicants ?? "—"}` },
      { type: "mrkdwn", text: `*💴 予算 / Budget*\n${esc(job.budget) || "—"}` },
      { type: "mrkdwn", text: `*🧑‍💼 クライアント / Client*\n${client}` },
      { type: "mrkdwn", text: `*🕒 最終ログイン / Last login*\n${esc(job.lastLogin) || "—"}` },
    ],
  };
  const avatar = job.clientAvatar || "";
  if (avatar && !avatar.toLowerCase().split("?")[0].endsWith(".svg")) {
    fields.accessory = { type: "image", image_url: avatar, alt_text: job.clientName || "client" };
  }
  const title = job.title.length <= 150 ? job.title : job.title.slice(0, 149) + "…";
  return {
    text: `[Lancers] ${job.title}\n${job.url}`, // push-notification / fallback text
    blocks: [
      { type: "header", text: { type: "plain_text", text: title, emoji: true } },
      { type: "rich_text", elements: [{ type: "rich_text_quote", elements: [{ type: "text", text: body }] }] },
      fields,
      { type: "section", text: { type: "mrkdwn", text: `*🔗 Links*\n\`\`\`${job.url}\`\`\`` } },
      { type: "actions", elements: [{ type: "button", text: { type: "plain_text", text: "案件を開く / Open" }, url: job.url, style: "primary" }] },
      { type: "divider" },
    ],
    unfurl_links: false,
    unfurl_media: false,
  };
}
