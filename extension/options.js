const $ = (id) => document.getElementById(id);
const say = (t, bad = false) => { $("msg").textContent = t; $("msg").style.color = bad ? "#c0392b" : "#0a7a2f"; };

async function load() {
  const { settings = {} } = await chrome.storage.local.get("settings");
  $("webhook").value = settings.webhook || "";
  $("interval").value = settings.intervalSec || 30;
  $("start").value = settings.activeStart ?? 8;
  $("end").value = settings.activeEnd ?? 23;
  $("mention").value = settings.mention || "";
  $("enabled").checked = settings.enabled ?? true;
  await showStatus();
}

async function showStatus() {
  const { state = {} } = await chrome.storage.local.get("state");
  const seen = Object.keys(state.seen || {}).length;
  const parts = [
    `Last check: ${state.lastCheck ? fmtJst(state.lastCheck) : "—"}`,
    `posted: ${state.sent || 0}`,
    `remembered: ${seen}`,
  ];
  if (state.challengeSince) parts.push("⚠️ waiting for Human Verification in the pinned tab");
  $("summary").textContent = parts.join(" · ");
  $("log").textContent = (state.log || []).slice().reverse().join("\n");
}

$("save").onclick = async () => {
  const webhook = $("webhook").value.trim();
  if (webhook && !webhook.startsWith("https://hooks.slack.com/")) return say("That isn't a Slack webhook URL.", true);
  const { settings = {} } = await chrome.storage.local.get("settings");
  Object.assign(settings, {
    webhook,
    intervalSec: Math.max(30, Number($("interval").value) || 30),
    activeStart: Math.min(23, Math.max(0, Number($("start").value) || 0)),
    activeEnd: Math.min(24, Math.max(1, Number($("end").value) || 24)),
    mention: $("mention").value.trim(),
    enabled: $("enabled").checked,
  });
  await chrome.storage.local.set({ settings });
  await chrome.runtime.sendMessage({ type: "settingsChanged" });
  say("Saved.");
};
$("test").onclick = async () => {
  say("Sending…");
  const r = await chrome.runtime.sendMessage({ type: "test" });
  say(r && r.ok ? "Sent: check the Slack channel." : "Slack refused it: check the webhook URL (and Save first).", !(r && r.ok));
};
$("check").onclick = async () => {
  await chrome.runtime.sendMessage({ type: "checkNow" });
  say("Reloading the Lancers tab…");
  setTimeout(showStatus, 4000);
};

load();
setInterval(showStatus, 5000);
