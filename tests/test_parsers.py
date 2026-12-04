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
    assert kinds[:2] == ["header", "rich_text"] and "divider" in kinds and "actions" in kinds
    assert "context" not in kinds  # no "platform · ID · 検出" line
    assert msg["blocks"][0]["text"]["text"] == p.title  # title in the (large, bold) header, no colour square
    assert msg["blocks"][1]["elements"][0]["type"] == "rich_text_quote"  # description as a block quote
    assert p.url in msg["text"]
    assert "[プレビュー]" in build_message(p, preview=True)["text"]
    assert "[プレビュー]" not in str(build_message(p, preview=True)["blocks"])
    sections = [b for b in msg["blocks"] if b["type"] == "section" and "text" in b]
    links = next(b["text"]["text"] for b in sections if "Links" in b["text"]["text"])
    assert p.url in links and p.client_url not in links  # only the project link
    fields = next(b for b in msg["blocks"] if b["type"] == "section" and "fields" in b)
    assert any("約8時間" in f["text"] and "480" not in f["text"] for f in fields["fields"])  # as on the site
    assert len(msg["blocks"][-2]["elements"]) == 1  # only the "Open" button


def test_summary_is_short_quote():
    from bot.format import summary_block

    raw = "【依頼内容】\n既存サイトの改修です。\n\n◯依頼の背景・目的\nよろしくお願いします。\n・WordPress\n・PHP 8\n・MySQL\n1. 要件定義"
    quote = summary_block(raw)["elements"][0]
    assert quote["type"] == "rich_text_quote"
    text = quote["elements"][0]["text"]
    # label-only lines skipped, first 4 content lines kept, "…" because more follows
    assert text == "既存サイトの改修です。\nよろしくお願いします。\n・WordPress\n・PHP 8…"
    long = summary_block("あ" * 3000)["elements"][0]["elements"][0]["text"]
    assert len(long) <= 230 and long.endswith("…")
    assert summary_block("短い説明")["elements"][0]["elements"][0]["text"] == "短い説明"


def test_coconala_last_login_wording():
    from bot.platforms.coconala import coconala_ago

    assert coconala_ago(33) == "33分前" and coconala_ago(130) == "2時間前" and coconala_ago(3000) == "2日前"


def test_pacer_backs_off_and_learns_floor(tmp_path):
    cfg = PacingConfig(interval=60, min_interval=30, max_interval=900, tune_after=2)
    pc = Pacer("x", cfg, tmp_path / "p.json")
    pc.on_success(); pc.on_success()
    assert pc.current == 54  # tuned down 10%
    assert pc.on_block() is True
    assert pc.floor == 81 and pc.current == 108
    assert Pacer("x", cfg, tmp_path / "p.json").floor == 81  # persisted


# --- keyword exclusion / paging / quiet hours ----------------------------------------
import yaml  # noqa: E402

from bot.platforms.base import with_page  # noqa: E402
from bot.platforms.coconala import Coconala  # noqa: E402

GLOBAL = yaml.safe_load((Path(__file__).parent.parent / "config.example.yaml").read_text(encoding="utf-8"))


def _p(title, summary="", body=""):
    p = Project("crowdworks", "1", title, "u", summary=summary, client_name="x")
    p.extra["body"] = body
    return p


def test_default_exclusions():
    plat = Crowdworks({}, GLOBAL)
    excluded = [
        "YouTube動画の編集", "ＹｏｕＴｕｂｅ運用代行", "ユーチューブ台本", "SNS運用代行", "ＳＮＳ投稿作成",
        "Instagramリール制作", "インスタグラム運用", "インスタ投稿の作成",
    ]
    for t in excluded:
        assert plat.excluded_by_keyword(_p(t)), t
    assert plat.excluded_by_keyword(_p("LP制作", body="完成後はSNSで告知します"))  # found in full description
    kept = ["Laravel 管理画面の改修", "AWS EC2インスタンス構築", "DNS設定とサーバー移行", "React SPA 開発"]
    for t in kept:
        assert not plat.excluded_by_keyword(_p(t)), t


def test_with_page():
    assert with_page("https://a/x?order=new", 1) == "https://a/x?order=new"
    assert with_page("https://a/x?order=new", 2) == "https://a/x?order=new&page=2"
    assert with_page("https://a/requests", 3) == "https://a/requests?page=3"


def test_coconala_parent_filter():
    plat = Coconala({"allowed_parent_category_ids": [11]}, {})
    items = plat.parse_page(read("coconala_list.html"))
    assert items and all(i.extra["parent_category_id"] == 11 for i in items if plat.passes_list_filter(i))
    assert not plat.passes_list_filter(Project("coconala", "9", "t", "u", extra={"parent_category_id": 5}))


def test_quiet_hours_multiplier(tmp_path, monkeypatch):
    import bot.fetcher as fm

    cfg = PacingConfig(interval=30, min_interval=20, max_interval=900, jitter=0,
                       quiet_hours={"start": 1, "end": 6, "multiplier": 2})
    pc = Pacer("q", cfg, tmp_path / "p.json")

    class FakeDT:
        def __init__(self, h): self.h = h
        def now(self, tz=None):
            from datetime import datetime
            return datetime(2026, 12, 4, self.h, 0, tzinfo=tz)

    monkeypatch.setattr(fm, "datetime", FakeDT(3))
    assert pc.next_delay() == 60
    monkeypatch.setattr(fm, "datetime", FakeDT(10))
    assert pc.next_delay() == 30


# --- regressions found in production (2026-12-04) --------------------------------------
def test_crowdworks_footer_sns_does_not_exclude():
    """The page footer says 'SNSアカウントで利用'; only the job's own text may be checked."""
    plat = Crowdworks({}, GLOBAL)
    p = Project("crowdworks", "13641130", "【口コミ募集】Webデザインスクール受講経験者アンケート", "u")
    crowdworks.parse_detail(read("crowdworks_detail_footer_sns.html"), p)
    assert p.extra["body"] and "SNSアカウント" not in p.extra["body"]
    assert plat.excluded_by_keyword(p) is None


def test_crowdworks_group_filter_learns_from_breadcrumb(tmp_path, monkeypatch):
    import bot.config as cfgmod

    monkeypatch.setattr(cfgmod, "data_path", lambda name="": tmp_path / name)
    plat = Crowdworks({"allowed_groups": ["development", "web_products", "ec"], "excluded_category_ids": [3]}, GLOBAL)
    survey = Project("crowdworks", "1", "アンケート", "u", category_id=108)
    assert plat.filter_reason(survey) is None  # unknown category: allowed until the job page is read
    survey.extra.update(group="survey", enriched=True)
    assert "not watched" in plat.filter_reason(survey)

    ec = Project("crowdworks", "2", "ECサイトのWebアプリ開発", "u", category_id=999)
    crowdworks.parse_detail(read("crowdworks_detail_ec_group.html"), ec)
    assert ec.extra["group"] == "ec"
    plat._learn(ec)
    assert plat.filter_reason(ec) is None
    assert plat._groups[999] == "ec" and (tmp_path / "crowdworks_groups.json").exists()
    assert plat.filter_reason(Project("crowdworks", "3", "x", "u", category_id=173)) is None  # known: development
    assert "excluded" in plat.filter_reason(Project("crowdworks", "4", "x", "u", category_id=3))


# Card markup as parsed by the public Lancers bots (devx1113, ClearRise, tanasato118).
LANCERS_CARDS = """<html><body>
<div class="p-search-job__latest-carousel-item"><a class="p-search-job__latest-media-title" href="/work/detail/5700003">Hidden 市場価格と相違 job</a></div>
<div class="c-media p-search-job-media">
  <span class="c-badge c-badge--worktype-project">プロジェクト</span>
  <a class="p-search-job-media__title c-media__title" href="/work/detail/5700001">
    <ul class="p-search-job-media__tags"><li class="p-search-job-media__tag--new">NEW</li></ul>
    Laravel 管理画面の改修
  </a>
  <ul><li class="p-search-job__division">Webシステム開発</li><li class="p-search-job__division">IT・通信</li></ul>
  <div class="c-media__description">PHP / Laravel</div>
  <div class="c-media__description">既存システムの管理画面を改修してください。</div>
  <span class="p-search-job-media__price"><span class="p-search-job-media__number">50,000</span> 円 ~ <span class="p-search-job-media__number">100,000</span> 円 / 固定</span>
  <span class="p-search-job-media__propose-number">3</span>
  <span class="p-search-job-media__time-text">募集中</span>
  <div class="p-search-job-media__avatar"><img class="c-avatar__image" src="//static.lancers.jp/img/a.jpg"></div>
  <div class="p-search-job-media__avatar-note"><a href="/client/sample-co">sample-co</a></div>
</div>
<div class="c-media p-search-job-media">
  <span class="c-badge c-badge--worktype-recruit">求人</span>
  <a class="p-search-job-media__title" href="/work/detail/5700002">外部求人</a>
</div>
<div class="c-media p-search-job-media">
  <a class="p-search-job-media__title" href="/work/detail/5600000">Old job</a>
  <span class="p-search-job-media__time-text">募集終了</span>
</div>
</body></html>"""


def test_lancers_cards():
    items = {p.id: p for p in lancers.parse_list(LANCERS_CARDS)}
    assert set(items) == {"5700001", "5700003", "5600000"}  # 求人 dropped
    p = items["5700001"]
    assert p.title == "Laravel 管理画面の改修"  # NEW badge stripped
    assert p.budget == "50,000円 ~ 100,000円 / 固定"
    assert p.category == "Webシステム開発" and p.applicants == 3
    assert p.client_name == "sample-co" and p.client_url == "https://www.lancers.jp/client/sample-co"
    assert p.client_avatar == "https://static.lancers.jp/img/a.jpg"
    assert "管理画面を改修" in p.summary
    assert items["5600000"].extra["closed"]
    assert {q.id for q in lancers.Lancers({}).parse_page(LANCERS_CARDS)} == {"5700001", "5700003"}


def test_lancers_challenge_detection():
    from bot.browser import is_challenge

    waf = '<html><head><title>Human Verification</title><script src="https://x.token.awswaf.com/x/challenge.js"></script></head></html>'
    assert is_challenge(waf)
    assert not is_challenge(LANCERS_CARDS)


def test_lancers_real_list_and_detail():
    items = lancers.parse_list(read("lancers_list.html"))  # saved from the live site 2026-12-04
    assert len(items) == 20 and not any(p.extra["closed"] for p in items)
    p = items[0]
    assert p.id == "5637358" and p.title.startswith("業種に特化したマッチングポータルサイト開発")
    assert p.budget.startswith("1,000,000円") and p.client_name == "officemarvelous"
    assert p.summary.startswith("■ 依頼の目的・背景") and "経験者優遇" in p.extra["requirements"]
    assert p.closes_at is not None
    d = lancers.parse_list(read("lancers_list.html"))[0]
    lancers.parse_detail(read("lancers_detail.html"), d)
    assert d.applicants == 30


def test_active_hours():
    from datetime import datetime
    from bot.util import JST, seconds_until_active

    h = {"start": 8, "end": 23}
    at = lambda hh, mm=0: datetime(2026, 12, 5, hh, mm, tzinfo=JST)
    assert seconds_until_active(h, at(8)) == 0 and seconds_until_active(h, at(22, 59)) == 0
    assert seconds_until_active(h, at(23)) == 9 * 3600  # 23:00 -> 08:00 next day
    assert seconds_until_active(h, at(0, 30)) == 7.5 * 3600
    assert seconds_until_active(None, at(3)) == 0
