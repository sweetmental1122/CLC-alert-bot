# CLC alert bot

Watches **CrowdWorks**, **Lancers** and **Coconala** for new web-development projects and posts each one to Slack within about a minute of it appearing.

## What gets posted

Each project is its own Slack message:

- a header with a platform marker: 🟦 CrowdWorks, 🟩 Lancers, 🟧 Coconala
- the client's avatar and a short summary
- the posted date, closing date, applicant count at detection time, budget, client name with a profile link, and the client's last login in minutes
- a code block with the project URL and the client URL, for easy copying, plus "Open" buttons

| Field | CrowdWorks | Coconala | Lancers |
|---|---|---|---|
| Source of data | list page + job page + client page (3 requests per new job) | list page only (1 request per poll) | list page + job page (+ client page) |
| Last login | rough text from the site, e.g. 「約8時間」 = 480 min | exact timestamp → minutes | 「最終ログイン」 text, if shown |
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

- **Default intervals:** CrowdWorks 60 s, Lancers 60 s, Coconala 90 s, each with ±20% random jitter.
- **Auto-tune:** after every 30 clean polls the interval drops by 10%, down to `min_interval` (30 / 40 / 45 s).
- **When a site pushes back** (403/429, an AWS WAF challenge, or a CAPTCHA page), the bot:
  - pauses for `block_cooldown`
  - doubles its interval
  - stores 1.5× the interval that got blocked as a new floor in `data/pacing.json`, so it never polls that fast again
  - sends you a Slack alert
- **No CAPTCHA solving.** The bot never tries to solve or get around a CAPTCHA. Slowing down is the only response.
- **User agent:** it sends a plain bot user agent. On Coconala, a client that claims to be full Chrome without running JavaScript is exactly what triggers the WAF challenge.

**Proxies:** set `PROXY_URL` for all sites, or `CROWDWORKS_PROXY` / `LANCERS_PROXY` / `COCONALA_PROXY` per site. Both `http://user:pass@host:port` and the provider format `host:port:user:pass` work. If the proxy itself can't be reached, that request goes out directly instead, so no projects are missed. Set `proxy_fallback_direct: false` in `config.yaml` to turn this off.

## Categories (defaults in `config.yaml`)

- **CrowdWorks:** polls the groups 226 (システム開発) and 230 (ホームページ制作・Webデザイン). Only the web-related sub-categories listed in `allowed_category_ids` are posted. Mobile apps, games, Windows apps and scraping are left out.
- **Coconala:** polls 11 (IT相談・システム開発) and 22 (Webサイト制作・Webデザイン). PC support, hardware, electronics and IT consulting are excluded.
- **Lancers:** `/work/search/system` and `/work/search/web`, newest first, open jobs only.
- **Keywords:** `include_keywords` / `exclude_keywords` narrow things further, for example `["Laravel", "React"]`.

## Tests

`python -m pytest -q` runs the offline tests against saved pages in `tests/fixtures/`.
