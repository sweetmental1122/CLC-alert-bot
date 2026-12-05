# CLC alert bot

Watches **CrowdWorks**, **Lancers** and **Coconala** for new web-development projects and posts each one to Slack within about a minute of it appearing.

## What gets posted

Each project is its own Slack message:

- the title in Slack's header style, the largest text size Slack offers, in bold. Slack has no font-size setting, so it can't be made exactly N points larger.
- the first few lines of the description as a block quote, enough to get the gist. Label-only lines such as 【依頼内容】 are skipped, and 「…」 marks that more follows.
- the posted date, closing date, applicants at detection time, budget, the client's name (linking to their profile) and avatar, and the client's last login exactly as the platform states it (CrowdWorks 「約8時間」, Coconala 「33分前」)
- a 🔗 Links code block with the project URL for easy copying, plus an "Open" button

| Field | CrowdWorks | Coconala | Lancers |
|---|---|---|---|
| Source of data | list page + job page + client page (3 requests per new job) | list page only (1 request per poll) | list page + job page (+ client page), in a Chrome window |
| Last login | as the site gives it, e.g. 「約8時間」 | Coconala's own wording, e.g. 「33分前」 | 「最終ログイン」 text, if shown |
| Admin filter | the site's `is_official_account` flag, plus a name list | name list | name list, plus 「公式」 text on the client page |

## Running it (the .exe)

The ready-to-run folder is `dist\`:

```
dist  CLC-alert-bot.exe   the bot (no console window; runs in the background)
  .env                Slack webhooks + proxy (secret, keep private)
  config.yaml         categories, intervals, excluded clients
  data\               created automatically: bot.log, seen-projects database, learned intervals
```

1. Double-click **CLC-alert-bot.exe**. A small green round icon appears in the taskbar tray (click `^` near the clock if it's hidden).
2. Each Slack channel gets a 🟢 *CLC alert bot started* message. From then on, new projects are posted to that platform's channel.
3. Right-click the tray icon for these options:
   - **Open log**
   - **Open folder**
   - **Start with Windows**: tick it to make the bot launch automatically when you log in
   - **Quit**: stops the bot and posts 🔴 *stopped* to each channel
4. If the icon turns red, the bot stopped with an error. Open the log to see why.

Only one copy can run at a time. The bot only runs while the PC is on and you are logged in, so sleep or hibernation pauses it. To change settings, edit `config.yaml` or `.env`, then Quit and start the exe again. You can move the whole `dist` folder anywhere; keep the files together.

### Why wasn't a project posted?

Every skipped project is written to `dataot.log` with the reason, for example `skip 13640563 (...): group 'task' (category 108) not watched` or `contains excluded word 'sns'`. Projects that never passed the first category check are logged only with `-v`.

### Recovering missed projects

If projects were missed (for example because of a filter problem), Quit the bot and run, from the source folder:

```powershell
python -m bot.recover --since "2026-12-04 03:00" --db dist\data\seen.sqlite3          # list what would be sent
python -m bot.recover --since "2026-12-04 03:00" --db dist\data\seen.sqlite3 --send   # post them
```

It re-reads the CrowdWorks and Coconala category lists back to that time and posts anything that should have been sent but wasn't. Then start the bot again.

### Running from source / rebuilding the exe

```powershell
pip install -r requirements.txt pyinstaller
python -m bot.check            # dry pass: prints what would be sent, sends nothing
python -m bot.main             # run in a console window
python -m PyInstaller --clean --noconfirm --onefile --noconsole --name CLC-alert-bot --paths . --collect-submodules bot --add-data "config.example.yaml;." --hidden-import pystray._win32 run_app.py
```

## Slack

Each platform posts to its own channel through an Incoming Webhook URL set in `.env` (`CROWDWORKS_SLACK_WEBHOOK_URL`, `LANCERS_SLACK_WEBHOOK_URL`, `COCONALA_SLACK_WEBHOOK_URL`). To get one, go to Slack → *Apps → Incoming Webhooks → Add to Slack*, pick the channel, and copy the URL. Status alerts (site blocking the bot, site down, layout changed) go to the same channel, or to `SLACK_ALERT_WEBHOOK_URL` if you set it.

## Speed versus CAPTCHA

Each site gets its own loop, so a slowdown on one site doesn't delay the others.

- **One request per check:** CrowdWorks and Coconala are read from the site-wide "newest" list and filtered by category on our side. If every project on page 1 is new (a burst, or after a pause), pages 2–3 are read too, so nothing slips through.
- **Default interval:** 4 seconds for every site, the same as the previous Discord bot's `POLL_INTERVAL_SECONDS`, with ±20% random jitter. Minimum 3 s.
- **Night-time slowdown:** off by default. Uncomment `quiet_hours` in `config.yaml` to poll less often at night.
- **When a site pushes back** (403/429, an AWS WAF challenge, or a CAPTCHA page), the bot:
  - pauses for `block_cooldown`
  - doubles its interval
  - stores 1.5× the interval that got blocked as a new floor in `data/pacing.json`, so it never polls that fast again
  - sends you a Slack alert
- **No CAPTCHA solving.** The bot never tries to solve or get around a CAPTCHA. Slowing down is the only response.
- **User agent:** it sends a plain bot user agent. On Coconala, a client that claims to be full Chrome without running JavaScript is exactly what triggers the WAF challenge.

**Proxies:** set `PROXY_URL` for all sites, or `CROWDWORKS_PROXY` / `LANCERS_PROXY` / `COCONALA_PROXY` per site. Both `http://user:pass@host:port` and the provider format `host:port:user:pass` work. If the proxy refuses a connection, the bot retries through it twice more. Only if it still fails does that one request go out directly, so no projects are missed. Set `proxy_fallback_direct: false` in `config.yaml` to turn this off.

## Lancers in your own Chrome (extension)

`extension\` is a Chrome extension that acts as an automatic F5. It reloads the Lancers search pages (システム開発 and Web, alternately) in a pinned tab of **your everyday Chrome** and posts new projects to Slack, in the same layout and with the same filters as the bot.

It exists because Lancers asks the bot's Chrome window for Human Verification every hour, while people refreshing in a normal Chrome aren't asked. That window is remote-controlled by Playwright, and Chrome openly reports that to every page. The extension doesn't hide or fake anything and never solves a CAPTCHA. If Lancers shows Human Verification in its tab, it stops reloading, posts ⚠️ to Slack, waits until you have solved it, then posts ✅.

**Install (once):**
1. In your normal Chrome, open `chrome://extensions`, turn on **Developer mode** (top right) and click **Load unpacked**. Choose the `extension` folder. Don't do this in the bot's own Chrome window.
2. Click the puzzle icon in the toolbar, then the pin next to *Lancers → Slack watcher*, then its icon.
3. Paste the Lancers channel's Slack webhook (`LANCERS_SLACK_WEBHOOK_URL` in `.env`). Click **Save**, then **Send test message**.
4. A pinned Lancers tab opens. Leave Chrome running; the tab can stay in the background. The first load of each list is only remembered, and from then on new projects are posted.

**Settings (in the extension's window):**
- reload interval: default 30 s per page, which is also Chrome's minimum
- active hours: default 08:00–23:00 JST, because of Lancers' nightly maintenance
- an optional Slack mention for the ⚠️ alerts
- an on/off switch

The window also shows the last check and a short log.

**Don't run it alongside the bot's Lancers watcher on the same channel**, or every project is posted twice. Set `lancers: enabled: false` in `config.yaml` (then Quit and restart the exe), or give the extension a different channel's webhook.

## Categories (defaults in `config.yaml`)

- **CrowdWorks:** reads the site-wide newest list and keeps jobs whose CrowdWorks category group is in `allowed_groups`:
  - `development` (システム開発)
  - `web_products` (ホームページ制作・Webデザイン)
  - `ec` (ECサイト・ネットショップ構築)
  - `ai_machine_learning` (AI・機械学習)

  The group comes from the breadcrumb on the job page and is saved to `data/crowdworks_groups.json`, so new sub-categories are handled automatically. Groups the bot meets but doesn't watch are logged once (`learned group '...'`). iPhone/Android/Windows apps and games are dropped via `excluded_category_ids`.
- **Coconala:** reads the site-wide request list and keeps the parent categories 11 (IT相談・システム開発) and 22 (Webサイト制作・Webデザイン). PC support, hardware, electronics and IT consulting are excluded.
- **Lancers:** `/work/search/system` and `/work/search/web`, newest first, open jobs only. `type[]` leaves out 求人 ads, and `work_rank[]` 0–3 also includes jobs flagged 市場価格と相違, which are otherwise hidden from logged-out visitors.

  **Since its maintenance on 2026-12-04, Lancers answers plain HTTP requests with an AWS WAF CAPTCHA** ("Human Verification"). The bot therefore reads Lancers through **its own Chrome window** (`browser: enabled: true` in `config.yaml`). This uses your installed Google Chrome, with a separate profile in `data\lancers_browser`.
  - The window opens when the bot starts. Leave it open; you can minimise it. If you close it, it reopens on the next poll.
  - When Lancers shows Human Verification, the bot posts ⚠️ to the Lancers channel, brings the window to the front and **waits until you solve it there**. It does not reload while waiting, and it reminds you every 30 minutes. Then it carries on and posts ✅.
  - The bot never solves the CAPTCHA and never hides that the browser is automated.
  - The CAPTCHA comes back 60 minutes after each solve, whatever the polling speed. On 2026-12-04 it did so at ~60 and at ~700 page loads an hour, so it's the verification expiring, not a request limit. Polling more slowly wouldn't avoid it; it would only delay notifications. The interval is therefore not raised after a CAPTCHA (default 10 s, two pages per poll).
  - Lancers is in maintenance every night 23:00–08:00 JST. With `active_hours: {start: 8, end: 23}` the bot sends no requests and no alerts then, and resumes at 08:00.
  - Logged-out Lancers pages show no posting date, so the closing date is worked out from 「あと6日」.
  - Set `browser: enabled: false` to go back to plain HTTP if Lancers lifts the CAPTCHA.
- **Excluded topics (all platforms):** projects mentioning YouTube, SNS or Instagram are not posted. The check covers the title, the summary and the full description. It ignores case and full-width/half-width differences, so ＳＮＳ and ＹｏｕＴｕｂｅ also match. It also catches the Japanese spellings (ユーチューブ, インスタグラム, インスタ), but not インスタンス, as in a server instance. Edit the top-level `exclude_keywords` / `exclude_patterns` in `config.yaml` to add more, for example TikTok.
- **Keywords per platform:** `include_keywords` / `exclude_keywords` narrow things further, for example `["Laravel", "React"]`.

## Tests

`python -m pytest -q` runs the offline tests against saved pages in `tests/fixtures/`.
