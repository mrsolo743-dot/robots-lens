"""Проверка HTML-отчёта в настоящем браузере (Playwright, Chromium).

Тесты пропускаются, если Playwright или браузер не установлены.
Главное здесь — паритет: JS-порт сопоставления в отчёте должен давать ровно
те же ответы, что и Python-реализация.
"""

import itertools
import os

import pytest

from robots_lens.audit import Config, audit_site
from robots_lens.html_report import render_html
from robots_lens.matcher import Matcher, url_to_path
from robots_lens.robots import parse_robots

from .conftest import NOW

sync_api = pytest.importorskip("playwright.sync_api")

PARITY_ROBOTS = """\
User-agent: *
Disallow: /private
Allow: /private/public
Disallow: /*.php$
Disallow: /search$
Disallow: /*?sort=
Allow: /$
Disallow: /ツ
Disallow: /%7Ejoe
Disallow: /a%2Fb
Disallow: /a$b

User-agent: Googlebot
User-agent: Bingbot
Disallow: /fish
Allow: /fish
Disallow: /folder
Allow: /folder/sub

User-agent: googlebot-news
Disallow: /

User-agent: a
Disallow: /one
User-agent: b
Disallow: /two
User-agent: a
Disallow: /three
"""

PARITY_URLS = [
    "/", "/private", "/private/x", "/private/public/y", "/index.php", "/index.php?x=1", "/search", "/search?q=1",
    "/list?sort=price", "/list", "/ツ", "/%E3%83%84/x", "/%e3%83%84", "/~joe/a", "/a/b", "/a%2Fb", "/a$b/c",
    "/fish", "/fish.html", "/folder/x", "/folder/sub/y", "/robots.txt", "/one", "/two", "/three",
    "https://example.com", "https://example.com?q=1", "https://example.com/private#frag", "example.com/fish",
    "//example.com/folder/sub", "", "/Private",
]
PARITY_AGENTS = ["*", "Googlebot", "googlebot-image", "Googlebot-News", "Bingbot", "a", "b", "Yandex", "GoogleBot/2.1"]


@pytest.fixture(scope="module")
def browser():
    try:
        with sync_api.sync_playwright() as p:
            b = p.chromium.launch()
            yield b
            b.close()
    except Exception as exc:  # pragma: no cover - нет браузера
        pytest.skip(f"Chromium недоступен: {exc}")


def _open(browser, html: str, tmp_path, name="r.html"):
    path = tmp_path / name
    path.write_text(html, encoding="utf-8")
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(path.as_uri())
    return page, errors


@pytest.fixture
def demo_page(browser, demo, tmp_path):
    cfg = Config.load(os.path.join(demo["before"], ".robots-lens.json"))
    res = audit_site(demo["before"], cfg, now=NOW)
    urls = [{"url": u.url, "sitemap": u.sitemap, "line": u.line, "decisions": u.decisions} for u in res.urls]
    html = render_html(res.robots.text, res.findings, res.agents, res.robots.path, urls, res.base_url)
    page, errors = _open(browser, html, tmp_path)
    yield page, errors, res
    page.close()


def test_js_python_parity(browser, tmp_path):
    rf = parse_robots(PARITY_ROBOTS)
    html = render_html(PARITY_ROBOTS, [], ["*"])
    page, errors = _open(browser, html, tmp_path)
    m = Matcher(rf)
    cases = list(itertools.product(PARITY_URLS, PARITY_AGENTS))
    js = page.evaluate(
        """([text, cases]) => { const r = RobotsLens.parse(text);
            return cases.map(([u, a]) => { const d = RobotsLens.check(r, u, a);
              return [d.path, d.allowed, d.rule ? d.rule.line : null, d.group, d.via]; }); }""",
        [PARITY_ROBOTS, cases],
    )
    for (u, a), got in zip(cases, js):
        d = m.check(u, a)
        want = [d.path, d.allowed, d.rule.lineno if d.rule else None, d.group_token, d.via]
        assert got == want, (u, a)
    assert url_to_path("/ツ") == page.evaluate("RobotsLens.urlToPath('/ツ')")
    assert errors == []
    page.close()


def test_report_renders_without_errors(demo_page):
    page, errors, res = demo_page
    assert errors == []
    cards = page.locator("#cards .card b").all_inner_texts()
    c = res.counts()
    assert cards[:3] == [str(c["error"]), str(c["warning"]), str(c["info"])]
    rows = page.locator("#findings tbody tr")
    assert rows.count() == len(res.findings)


def test_severity_filter_and_search(demo_page):
    page, _, res = demo_page
    page.click(".chip[data-sev=info]")
    page.click(".chip[data-sev=warning]")
    assert page.locator("#findings tbody tr").count() == res.counts()["error"]
    page.fill("#f-search", "typo-directive")
    assert page.locator("#findings tbody tr").count() == 1
    page.fill("#f-search", "no-such-thing")
    assert "Ничего не найдено" in page.inner_text("#findings")


def test_line_link_jumps_to_source(demo_page):
    page, _, _ = demo_page
    page.click("#findings tr[data-rule=typo-directive] a.line")
    assert page.locator("#tab-source").is_visible()
    line = page.locator("#L7")
    assert "Dissallow" in line.inner_text() and "has" in (line.get_attribute("class") or "")


def test_live_tester(demo_page):
    page, _, _ = demo_page
    page.click("nav.tabs button[data-tab=tester]")
    page.fill("#t-agent", "Googlebot")
    page.fill("#t-urls", "/books/preview/x\n/cart")
    rows = page.locator("#t-table tbody tr")
    assert rows.count() == 2
    assert "закрыт" in rows.nth(0).inner_text() and "строка 26" in rows.nth(0).inner_text()
    assert "разрешён" in rows.nth(1).inner_text()
    # правим robots.txt прямо в браузере — результат пересчитывается
    page.fill("#t-robots", "User-agent: Googlebot\nDisallow: /cart\n")
    assert "закрыт" in page.locator("#t-table tbody tr").nth(1).inner_text()
    page.click("#t-reset")
    assert "разрешён" in page.locator("#t-table tbody tr").nth(1).inner_text()


def test_sitemap_urls_tab(demo_page):
    page, _, res = demo_page
    page.click("nav.tabs button[data-tab=urls]")
    total = page.locator("#urls tbody tr").count()
    assert total == len(res.urls)
    page.check("#u-blocked")
    blocked = page.locator("#urls tbody tr").count()
    assert 0 < blocked < total
    assert blocked == sum(1 for u in res.urls if u.blocked_for)
    page.fill("#u-search", "preview")
    assert page.locator("#urls tbody tr").count() == 1


def test_html_escaping(browser, tmp_path):
    evil = "User-agent: *\nDisallow: /<script>alert(1)</script>\n"
    rf = parse_robots(evil)
    from robots_lens.lint import lint_robots
    html = render_html(evil, lint_robots(rf), ["*"])
    page, errors = _open(browser, html, tmp_path, "evil.html")
    assert errors == []
    page.click("nav.tabs button[data-tab=source]")
    assert "<script>alert(1)</script>" in page.inner_text("#L2")
    page.close()
