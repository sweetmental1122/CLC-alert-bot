// Lancers → Slack watcher: the "automatic F5" for your own Chrome.
//
// A pinned tab reloads the Lancers search pages on a schedule, like pressing F5.
// New projects that pass the filters go to the Slack channel of the webhook you set
// in the options. Nothing is disguised and no CAPTCHA is solved: if Lancers shows
// Human Verification in the tab, the watcher stops reloading, says so in Slack, and
// waits until you have solved it.
importScripts("slack.js");

const SYSTEM = "https://www.lancers.jp/work/search/system?open=1&sort=started&type%5B%5D=project&type%5B%5D=competition&type%5B%5D=task&work_rank%5B%5D=0&work_rank%5B%5D=1&work_rank%5B%5D=2&work_rank%5B%5D=3";
const WEB = "https://www.lancers.jp/work/search/web?open=1&sort=started&type%5B%5D=project&type%5B%5D=competition&type%5B%5D=task&work_rank%5B%5D=0&work_rank%5B%5D=1&work_rank%5B%5D=2&work_rank%5B%5D=3";

const DEFAULTS = {
  webhook: "",
  enabled: true,
  intervalSec: 30, // one page load per tick, alternating system / web
  activeStart: 8, // Lancers maintenance is 23:00-08:00 JST every night
  activeEnd: 23,
  urls: [SYSTEM, WEB],
  mention: "", // e.g. <@U0123ABCD> to get a phone push for Human Verification alerts
  // Same exclusions as the bot's config.yaml (title + summary + full description).
  excludePatterns: ["youtube|ユーチューブ|ユーチューバー|ようつべ", "(?<![a-z])sns(?![a-z])", "instagram|インスタグラム|インスタ(?!ンス)"],
  excludedClients: ["lancers", "ランサーズ"],
  excludedClientPatterns: ["^ランサーズ", "^lancers"],
};
const MAX_SEEN = 3000;
const MAX_POSTS_PER_LOAD = 10;
const REMIND_MS = 30 * 60 * 1000;

let busy = false; // a page is being processed: don't navigate the tab away meanwhile
let ticking = false; // a timer tick and "Check now" at the same moment must not open two tabs

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const norm = (s) => (s || "").normalize("NFKC").toLowerCase();

async function getSettings() {
  const { settings } = await chrome.storage.local.get("settings");
  return { ...DEFAULTS, ...(settings || {}) };
}
async function getState() {
  const { state } = await chrome.storage.local.get("state");
  return { tabId: null, urlIndex: 0, seen: {}, seededPaths: {}, challengeSince: 0, lastReminder: 0, log: [], ...(state || {}) };
}
async function saveState(st) {
  const ids = Object.keys(st.seen);
  if (ids.length > MAX_SEEN) {
    ids.sort((a, b) => st.seen[a] - st.seen[b]).slice(0, ids.length - MAX_SEEN).forEach((id) => delete st.seen[id]);
  }
  st.log = st.log.slice(-40);
  await chrome.storage.local.set({ state: st });
}
function note(st, msg) {
  st.log.push(`${fmtJst(Date.now()).slice(5)} ${msg}`);
  console.log("[lancers-watcher]", msg);
}

function jstHour() {
  return Number(new Intl.DateTimeFormat("en-US", { timeZone: "Asia/Tokyo", hour: "numeric", hourCycle: "h23" }).format(new Date()));
}
function isActive(s) {
  const h = jstHour();
  return s.activeStart <= s.activeEnd ? h >= s.activeStart && h < s.activeEnd : h >= s.activeStart || h < s.activeEnd;
}

// --- Slack -------------------------------------------------------------------------
async function postSlack(webhook, payload) {
  for (let i = 0; i < 4; i++) {
    let r;
    try {
      r = await fetch(webhook, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    } catch (e) {
      await sleep(3000);
      continue;
    }
    if (r.ok) {
      await sleep(1000); // Slack allows ~1 message/second per webhook
      return true;
    }
    if (r.status === 429) {
      await sleep(Number(r.headers.get("Retry-After") || 2) * 1000);
      continue;
    }
    // Blocks rejected (usually an avatar Slack can't fetch): retry without the image, then as text.
    if (payload.blocks && payload.blocks.some((b) => b.accessory)) {
      payload = { ...payload, blocks: payload.blocks.map(({ accessory, ...b }) => b) };
    } else if (payload.blocks) {
      payload = { text: payload.text };
    } else {
      return false;
    }
  }
  return false;
}
async function alert(s, text) {
  if (s.webhook) await postSlack(s.webhook, { text });
}

// --- filters -----------------------------------------------------------------------
function filterReason(s, job) {
  const hay = norm(`${job.title}\n${job.summary}\n${job.description || ""}`);
  for (const p of s.excludePatterns) {
    try {
      const m = new RegExp(p, "i").exec(hay);
      if (m) return `contains excluded word '${m[0]}'`;
    } catch (e) { /* bad pattern in settings: ignore it */ }
  }
  const name = (job.clientName || "").trim().toLowerCase();
  if (name && s.excludedClients.map((x) => x.toLowerCase()).includes(name)) return `admin client ${job.clientName}`;
  if (s.excludedClientPatterns.some((p) => new RegExp(p, "i").test(job.clientName || ""))) return `admin client ${job.clientName}`;
  if (job.official) return `official account ${job.clientName}`;
  return null;
}

// Runs inside the Lancers tab: reads the job page (full description, applicants) and the
// client page (last login), same-origin, like opening them yourself. Must be self-contained.
async function enrichInPage(items) {
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const load = async (url) => {
    const res = await fetch(url, { credentials: "include" });
    const html = await res.text();
    if (!res.ok || /Human Verification/i.test(html.slice(0, 3000))) return null;
    const doc = new DOMParser().parseFromString(html, "text/html");
    doc.querySelectorAll("br").forEach((b) => b.replaceWith("\n"));
    return doc;
  };
  const lastLogin = (doc) => {
    const m = /最終ログイン\s*[:：]?\s*([^\s|｜]{1,20})/.exec((doc.body ? doc.body.textContent : "").replace(/\s+/g, " "));
    return m ? m[1] : "";
  };
  const out = [];
  for (const it of items) {
    const r = { id: it.id };
    try {
      const doc = await load(`/work/detail/${it.id}`);
      if (doc) {
        const og = doc.querySelector('meta[property="og:description"]');
        const parts = [...doc.querySelectorAll(".p-work-detail-lancer__postscript-description")].map((d) => d.textContent.trim());
        const full = parts.join("\n");
        r.description = full.length > (og ? og.content.length : 0) ? full : og ? og.content : "";
        const t = (doc.body ? doc.body.textContent : "").replace(/\s+/g, " ");
        const m = /提案数\s*[:：]?\s*(\d+)/.exec(t);
        if (m) r.applicants = Number(m[1]);
        r.lastLogin = lastLogin(doc);
      }
      if (it.clientUrl && !r.lastLogin) {
        await wait(1500);
        const cdoc = await load(it.clientUrl);
        if (cdoc) {
          r.lastLogin = lastLogin(cdoc);
          const img = cdoc.querySelector('meta[property="og:image"]');
          if (img && img.content) r.avatar = img.content.startsWith("//") ? "https:" + img.content : img.content;
          r.official = /ランサーズ公式|公式アカウント/.test((cdoc.body ? cdoc.body.textContent : "").slice(0, 3000));
        }
      }
    } catch (e) {
      r.error = String(e);
    }
    out.push(r);
    await wait(1500);
  }
  return out;
}

// --- the watcher tab ---------------------------------------------------------------
async function watcherTab(st) {
  if (st.tabId != null) {
    try {
      return await chrome.tabs.get(st.tabId);
    } catch (e) { /* closed by hand: open a new one */ }
  }
  return null;
}

async function tick(force = false) {
  if (ticking) return;
  ticking = true;
  try {
    await tickOnce(force);
  } finally {
    ticking = false;
  }
}

async function tickOnce(force) {
  const s = await getSettings();
  const st = await getState();
  if (!s.enabled || !s.webhook || busy) return;
  if (!force && !isActive(s)) return; // nightly maintenance window: no requests at all
  let tab = await watcherTab(st);
  const url = s.urls[st.urlIndex % s.urls.length];
  if (!tab) {
    tab = await chrome.tabs.create({ url, pinned: true, active: false });
    st.tabId = tab.id;
    st.urlIndex = (st.urlIndex + 1) % s.urls.length;
    note(st, "opened the watcher tab");
    await saveState(st);
    return;
  }
  if (st.challengeSince) {
    // Human Verification is showing: never reload while you may be solving it.
    if (Date.now() - st.lastReminder > REMIND_MS) {
      st.lastReminder = Date.now();
      await saveState(st);
      await alert(s, `⏰ Lancers (Chrome extension): still waiting for the Human Verification in the pinned Lancers tab. ${s.mention}`.trim());
    }
    return;
  }
  st.urlIndex = (st.urlIndex + 1) % s.urls.length;
  await saveState(st);
  await chrome.tabs.update(tab.id, { url });
}

async function onPageLoaded(tabId) {
  if (busy) return;
  busy = true;
  try {
    const [res] = await chrome.scripting.executeScript({ target: { tabId }, files: ["parse.js"] });
    await handle(tabId, res && res.result);
  } catch (e) {
    const st = await getState();
    note(st, `error: ${e.message || e}`);
    await saveState(st);
  } finally {
    busy = false;
  }
}

async function handle(tabId, r) {
  if (!r) return;
  const s = await getSettings();
  const st = await getState();
  st.lastCheck = Date.now();

  if (r.challenge) {
    if (!st.challengeSince) {
      st.challengeSince = st.lastReminder = Date.now();
      note(st, "Human Verification shown; waiting for you");
      await saveState(st);
      await alert(s, `⚠️ Lancers (Chrome extension): Lancers is asking for *Human Verification*.\nPlease solve it in the pinned Lancers tab in Chrome. Reloading is paused until then. ${s.mention}`.trim());
    }
    return;
  }
  if (st.challengeSince) {
    const min = ((Date.now() - st.challengeSince) / 60000).toFixed(1);
    st.challengeSince = 0;
    note(st, `verification passed after ${min} min`);
    await saveState(st);
    await alert(s, "✅ Lancers (Chrome extension): verification passed, watching again.");
  }
  if (r.maintenance) {
    note(st, "Lancers is in maintenance");
    await saveState(st);
    return;
  }
  // Only the configured search pages count (you may have used the tab for something else).
  const path = new URL(r.url).pathname;
  if (!s.urls.some((u) => new URL(u).pathname === path) || !r.jobs.length) {
    await saveState(st);
    return;
  }

  const now = Date.now();
  if (!st.seededPaths[path]) {
    // First load of this list: remember what is already there, post nothing.
    r.jobs.forEach((j) => (st.seen[j.id] = now));
    st.seededPaths[path] = true;
    note(st, `${path}: remembered ${r.jobs.length} existing projects`);
    await saveState(st);
    if (Object.keys(st.seededPaths).length === 1) {
      await alert(s, "🟢 Lancers (Chrome extension) started. Projects already listed are remembered; only new ones will be posted.");
    }
    return;
  }

  // Oldest first, so Slack order = posting order.
  const fresh = r.jobs.filter((j) => !st.seen[j.id] && !j.closed).reverse();
  if (!fresh.length) {
    await saveState(st);
    return;
  }
  const todo = [];
  for (const j of fresh) {
    const why = filterReason(s, j);
    if (why) {
      st.seen[j.id] = now;
      note(st, `skip ${j.id} ${j.title.slice(0, 30)}: ${why}`);
    } else if (todo.length < MAX_POSTS_PER_LOAD) {
      todo.push(j);
    }
  }
  await saveState(st);
  if (!todo.length) return;

  let extra = [];
  try {
    const [res] = await chrome.scripting.executeScript({
      target: { tabId },
      func: enrichInPage,
      args: [todo.map((j) => ({ id: j.id, clientUrl: j.clientUrl }))],
    });
    extra = (res && res.result) || [];
  } catch (e) {
    note(st, `could not read job pages: ${e.message || e}`);
  }
  for (const j of todo) {
    const x = extra.find((e) => e.id === j.id) || {};
    if (x.description) j.description = x.description;
    if (x.applicants != null) j.applicants = x.applicants;
    if (x.lastLogin) j.lastLogin = x.lastLogin;
    if (x.avatar && !j.clientAvatar) j.clientAvatar = x.avatar;
    if (x.official) j.official = true;
    const why = filterReason(s, j); // re-check with the full description
    if (why) {
      st.seen[j.id] = now;
      note(st, `skip ${j.id} ${j.title.slice(0, 30)}: ${why}`);
      continue;
    }
    if (await postSlack(s.webhook, buildMessage(j))) {
      st.seen[j.id] = now;
      st.sent = (st.sent || 0) + 1;
      note(st, `posted ${j.id} ${j.title.slice(0, 40)}`);
    } else {
      note(st, `Slack refused ${j.id}; will retry`); // stays unseen
    }
  }
  await saveState(st);
}

// --- wiring ------------------------------------------------------------------------
async function schedule() {
  const s = await getSettings();
  await chrome.alarms.clear("tick");
  // Chrome's minimum alarm period is 30 s.
  chrome.alarms.create("tick", { periodInMinutes: Math.max(30, Number(s.intervalSec) || 30) / 60, delayInMinutes: 0.05 });
}

chrome.runtime.onInstalled.addListener(schedule);
chrome.runtime.onStartup.addListener(schedule);
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === "tick") tick().catch((e) => console.error(e));
});
chrome.tabs.onUpdated.addListener((tabId, info) => {
  if (info.status !== "complete") return;
  chrome.storage.local.get("state").then(({ state }) => {
    if (state && state.tabId === tabId) onPageLoaded(tabId);
  });
});
chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  (async () => {
    if (msg.type === "settingsChanged") await schedule();
    if (msg.type === "checkNow") await tick(true);
    if (msg.type === "test") {
      const s = await getSettings();
      return { ok: await postSlack(s.webhook, { text: "✅ Lancers (Chrome extension) can post to this channel." }) };
    }
    if (msg.type === "resetSeen") {
      const st = await getState();
      st.seen = {};
      st.seededPaths = {};
      await saveState(st);
    }
    return { ok: true };
  })().then(reply, (e) => reply({ ok: false, error: String(e) }));
  return true; // async reply
});
