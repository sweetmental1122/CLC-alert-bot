// Runs inside the Lancers watcher tab (chrome.scripting.executeScript with files).
// The whole file is one expression; its value is returned to background.js.
// Card classes as used by the Python bot (bot/platforms/lancers.py), checked 2026-12-04.
(() => {
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const abs = (u) => (!u ? "" : u.startsWith("//") ? "https:" + u : u.startsWith("http") ? u : "https://www.lancers.jp" + u);
  const text = (el) => (el ? (el.innerText || el.textContent || "").trim() : "");

  const html = document.documentElement ? document.documentElement.outerHTML : "";
  const hasJobs = !!document.querySelector('a[href*="/work/detail/"]');
  // AWS WAF "Human Verification" page: tiny, no job links.
  const challenge =
    /Human Verification/i.test(document.title) ||
    (!hasJobs && html.length < 60000 && /awswaf|AwsWafIntegration|gokuProps/i.test(html));
  const maintenance = !hasJobs && /メンテナンス中/.test(document.body ? document.body.textContent : "");

  const jobs = [];
  const seen = new Set();
  // Full search cards first; the 新着の仕事 carousel (title + price only) adds just the missing jobs.
  const cards = [
    ...document.querySelectorAll(".p-search-job-media"),
    ...document.querySelectorAll(".p-search-job__latest-carousel-item"),
  ];
  for (const card of cards) {
    const a = card.querySelector("a.p-search-job-media__title, .p-search-job__latest-media-title, a[href*='/work/detail/']");
    const href = a ? a.getAttribute("href") || "" : "";
    const m = /\/work\/detail\/(\d+)/.exec(href) || /goToLjpWorkDetail\((\d+)\)/.exec(card.getAttribute("onclick") || "");
    if (!m || seen.has(m[1])) continue;
    const id = m[1];

    let title = "";
    if (a) {
      const c = a.cloneNode(true); // NEW / 初回 / PR badges sit inside the title link
      c.querySelectorAll(".p-search-job-media__tags").forEach((e) => e.remove());
      title = clean(c.textContent);
    }
    if (!title) continue;
    const badge = card.querySelector('[class*="c-badge--worktype-"]');
    const workType = badge ? clean(badge.textContent) : "";
    if (workType === "求人") continue; // external job ads
    seen.add(id);

    const status = card.querySelector(".p-search-job-media__time-text");
    const price = card.querySelector(".p-search-job-media__price");
    // Two description blocks: requirement badges (経験者優遇 …), then the job text excerpt.
    const descs = [...card.querySelectorAll(".c-media__description")].map(text).filter(Boolean);
    const rem = card.querySelector(".p-search-job-media__time-remaining");
    const rm = rem && /あと\s*(\d+)\s*(日|時間|分)/.exec(rem.textContent);
    const div = card.querySelector(".p-search-job__division");
    const nums = card.querySelectorAll(".p-search-job-media__propose-number");
    const n0 = nums.length ? clean(nums[0].textContent) : "";
    const ca = card.querySelector(".p-search-job-media__avatar-note a, a[href^='/client/']");
    const cm = ca && /\/client\/([^/?#]+)/.exec(ca.getAttribute("href") || "");
    const img = card.querySelector(".c-avatar__image, .p-search-job-media__avatar img");

    jobs.push({
      id,
      title,
      url: `https://www.lancers.jp/work/detail/${id}`,
      workType,
      closed: !!(status && status.textContent.includes("募集終了")),
      budget: price ? clean(price.textContent).replace(/\s+円/g, "円") : "",
      summary: descs.length ? descs[descs.length - 1] : "",
      requirements: descs.length > 1 ? descs[0].replace(/\n/g, " / ") : "",
      category: div ? clean(div.textContent) : "",
      applicants: /^\d+$/.test(n0) ? Number(n0) : null,
      clientName: ca ? clean(ca.textContent) || (cm ? cm[1] : "") : "",
      clientUrl: cm ? `https://www.lancers.jp/client/${cm[1]}` : "",
      clientAvatar: img ? abs(img.getAttribute("data-src") || img.getAttribute("src") || "") : "",
      // Logged-out pages show no dates, only 「あと6日」: work the closing time out from that.
      closesAt: rm ? Date.now() + Number(rm[1]) * { 日: 86400, 時間: 3600, 分: 60 }[rm[2]] * 1000 : null,
    });
  }
  return { url: location.href, challenge, maintenance, jobs };
})();
