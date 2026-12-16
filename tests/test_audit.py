import os

import pytest

from robots_lens.audit import Config, audit_site, diff_robots
from robots_lens.robots import parse_robots

from .conftest import NOW

NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def _urlset(*locs):
    return f'<urlset xmlns="{NS}">' + "".join(f"<url><loc>{u}</loc></url>" for u in locs) + "</urlset>"


def test_demo_before_finds_expected_problems(demo):
    cfg = Config.load(os.path.join(demo["before"], ".robots-lens.json"))
    res = audit_site(demo["before"], cfg, now=NOW)
    found = {f.rule for f in res.findings}
    for rule in ["rule-outside-group", "typo-directive", "conflicting-rules", "blocks-resources", "unsupported-directive",
                 "invalid-crawl-delay", "merged-agents", "sitemap-relative", "blocked-by-robots", "lastmod-invalid",
                 "duplicate-loc", "priority-invalid", "changefreq-invalid", "lastmod-future", "loc-other-host",
                 "sitemap-not-found", "expectation-failed", "loc-not-escaped"]:
        assert rule in found, rule
    c = res.counts()
    assert c["error"] >= 10 and c["warning"] >= 5
    assert res.base_url == "https://books.example.com"
    assert {s.kind for s in res.sitemaps} == {"sitemapindex", "urlset"}
    assert any(s.path.endswith(".gz") for s in res.sitemaps)


def test_demo_after_is_clean(demo):
    cfg = Config.load(os.path.join(demo["after"], ".robots-lens.json"))
    res = audit_site(demo["after"], cfg, now=NOW)
    assert res.findings == []
    assert len(res.urls) == 8
    assert all(e["ok"] for e in res.expectations)


def test_blocked_by_robots_cross_check(write, tmp_path):
    write("site/robots.txt", "User-agent: *\nDisallow: /private\nSitemap: https://e.com/sitemap.xml\n")
    write("site/sitemap.xml", _urlset("https://e.com/", "https://e.com/private/a"))
    res = audit_site(str(tmp_path / "site"), now=NOW)
    blocked = [f for f in res.findings if f.rule == "blocked-by-robots"]
    assert len(blocked) == 1 and "private/a" in blocked[0].message and blocked[0].file == "sitemap.xml"
    st = [u for u in res.urls if u.blocked_for]
    assert st[0].blocked_for == ["*", "Googlebot"]


def test_default_sitemap_not_in_robots(write, tmp_path):
    write("site/robots.txt", "User-agent: *\nDisallow: /x\n")
    write("site/sitemap.xml", _urlset("https://e.com/"))
    res = audit_site(str(tmp_path / "site"), now=NOW)
    rules = {f.rule for f in res.findings}
    assert "not-in-robots" in rules and "no-sitemap" in rules
    assert len(res.urls) == 1


def test_missing_robots(write, tmp_path):
    write("site/sitemap.xml", _urlset("https://e.com/"))
    res = audit_site(str(tmp_path / "site"), now=NOW)
    assert "robots-not-found" in {f.rule for f in res.findings}


def test_nested_index_and_missing_child(write, tmp_path):
    idx = f'<sitemapindex xmlns="{NS}"><sitemap><loc>https://e.com/inner.xml</loc></sitemap>' \
          f'<sitemap><loc>https://e.com/nope.xml</loc></sitemap></sitemapindex>'
    inner = f'<sitemapindex xmlns="{NS}"><sitemap><loc>https://e.com/x.xml</loc></sitemap></sitemapindex>'
    write("site/robots.txt", "User-agent: *\nDisallow: /x\nSitemap: https://e.com/index.xml\n")
    write("site/index.xml", idx)
    write("site/inner.xml", inner)
    res = audit_site(str(tmp_path / "site"), now=NOW)
    rules = [f.rule for f in res.findings]
    assert "nested-index" in rules and "sitemap-not-found" in rules


def test_sitemap_cycle_is_safe(write, tmp_path):
    idx = f'<sitemapindex xmlns="{NS}"><sitemap><loc>https://e.com/index.xml</loc></sitemap></sitemapindex>'
    write("site/robots.txt", "User-agent: *\nDisallow: /x\nSitemap: https://e.com/index.xml\n")
    write("site/index.xml", idx)
    res = audit_site(str(tmp_path / "site"), now=NOW)
    assert len(res.sitemaps) == 1


def test_expectations(write, tmp_path):
    write("site/robots.txt", "User-agent: *\nDisallow: /admin\nSitemap: https://e.com/s.xml\n\nUser-agent: Googlebot\nDisallow: /tmp\n")
    write("site/s.xml", _urlset("https://e.com/"))
    cfg = Config(must_block=["/admin"], must_allow=["/"], agents=["*", "Googlebot"])
    res = audit_site(str(tmp_path / "site"), cfg, now=NOW)
    failed = [f for f in res.findings if f.rule == "expectation-failed"]
    assert len(failed) == 1 and "Googlebot" in failed[0].message
    assert sum(1 for e in res.expectations if e["ok"]) == 3


def test_config_validation(write):
    bad = write("bad.json", '{"agents": ["*"], "unknown": 1}')
    with pytest.raises(ValueError):
        Config.load(bad)
    bad2 = write("bad2.json", '{"severity": {"no-sitemap": "fatal"}}')
    with pytest.raises(ValueError):
        Config.load(bad2)
    assert Config.load(None).agents == ["*", "Googlebot"]


def test_diff_robots():
    old = parse_robots("User-agent: *\nDisallow: /a\n")
    new = parse_robots("User-agent: *\nDisallow: /b\n")
    changes = diff_robots(old, new, ["/a", "/b", "/c"], ["*"])
    assert [(c["url"], c["before"], c["after"]) for c in changes] == [("/a", "blocked", "allowed"), ("/b", "allowed", "blocked")]
    assert changes[1]["new_rule"]["line"] == 2
