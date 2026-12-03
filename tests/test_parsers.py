"""Offline tests against saved pages: `python -m pytest -q`."""
from pathlib import Path

from bot.fetcher import Pacer, PacingConfig
from bot.models import Project
from bot.platforms import coconala, crowdworks, lancers
from bot.platforms.crowdworks import Crowdworks
from bot.slack import build_message
from bot.util import ago_to_minutes

FX = Path(__file__).parent / "fixtures"


def read(name):
    return (FX / name).read_text(encoding="utf-8")


def test_crowdworks_list_detail_employer():
    items = crowdworks.parse_list(read("crowdworks_list.html"))
    assert len(items) == 50
    p = next(i for i in items if i.id == "13640421")
    assert p.client_name == "MK898" and p.client_url.endswith("/public/employers/6297307")
    assert p.posted_at and p.closes_at and p.closes_at.day == 10
    crowdworks.parse_detail(read("crowdworks_detail.html"), p)
    assert p.applicants == 19
    crowdworks.parse_employer(read("crowdworks_employer.html"), p)
    assert p.client_last_login_minutes == 480 and not p.client_is_official
    assert p.client_avatar.startswith("https://crowdworks.jp/attachments/")


def test_crowdworks_admin_excluded():
    plat = Crowdworks({"excluded_clients": ["クラウドワークス テック"]})
    items = crowdworks.parse_list(read("crowdworks_list.html"))
    tech = [i for i in items if i.client_name == "クラウドワークス テック"]
    assert tech and all(not plat.passes_list_filter(i) for i in tech)
    flagged = Project("crowdworks", "1", "t", "u", client_name="someone", client_is_official=True)
    assert plat.is_admin(flagged)


def test_crowdworks_category_filter():
    plat = Crowdworks({"allowed_category_ids": [173]})
    items = crowdworks.parse_list(read("crowdworks_list.html"))
    ok = [i for i in items if plat.passes_list_filter(i)]
    assert ok and all(i.category_id == 173 for i in ok)


def test_coconala_list():
    items = coconala.parse_list(read("coconala_list.html"))
    assert len(items) == 40
    p = items[0]
    assert p.id == "5411994" and p.client_name == "Yua_yu"
    assert p.applicants == 36 and p.client_url == "https://coconala.com/users/2857741"
    assert p.posted_at and p.closes_at and p.client_last_login_minutes is not None
    assert any(i.client_avatar.startswith("https://coconala.com/img/") for i in items)


def test_lancers_list_synthetic():
    # Lancers was in maintenance when written; this checks the link-based logic only.
    html = """<div class="list">
      <div class="job"><a href="/work/detail/111">Laravel 管理画面の改修</a>
        <p class="job-description">既存システムの改修</p><span>3 件の提案</span><span>50,000 円 〜 100,000 円</span>
        <a href="/client/acme"><img src="https://img.lancers.jp/a.png" alt="acme"></a></div>
      <div class="job"><a href="/work/detail/222">React SPA 開発</a><span>募集終了</span>
        <a href="/client/foo">foo</a></div></div>"""
    items = {p.id: p for p in lancers.parse_list(html)}
    a = items["111"]
    assert a.title.startswith("Laravel") and a.applicants == 3 and a.client_url.endswith("/client/acme")
    assert a.client_avatar == "https://img.lancers.jp/a.png" and not a.extra["closed"]
    assert items["222"].extra["closed"] and items["222"].client_id == "foo"


def test_ago_to_minutes():
    assert ago_to_minutes("約8時間") == 480
    assert ago_to_minutes("3分前") == 3
    assert ago_to_minutes("2日前") == 2880
    assert ago_to_minutes("1時間30分") == 90
    assert ago_to_minutes("") is None


def test_slack_message_shape():
    p = crowdworks.parse_list(read("crowdworks_list.html"))[0]
    p.applicants, p.client_last_login_minutes, p.client_last_login_text = 4, 480, "約8時間"
    msg = build_message(p)
    kinds = [b["type"] for b in msg["blocks"]]
    assert kinds[0] == "header" and "divider" in kinds and "actions" in kinds
    assert p.url in msg["text"]
    assert any(p.url in b.get("text", {}).get("text", "") for b in msg["blocks"] if b["type"] == "section")


def test_pacer_backs_off_and_learns_floor(tmp_path):
    cfg = PacingConfig(interval=60, min_interval=30, max_interval=900, tune_after=2)
    pc = Pacer("x", cfg, tmp_path / "p.json")
    pc.on_success(); pc.on_success()
    assert pc.current == 54  # tuned down 10%
    assert pc.on_block() is True
    assert pc.floor == 81 and pc.current == 108
    assert Pacer("x", cfg, tmp_path / "p.json").floor == 81  # persisted
