import gzip
from datetime import datetime, timezone

import pytest

from robots_lens.sitemap import SITEMAP_NS, parse_sitemap, parse_w3c_datetime, validate_sitemap

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


def urlset(body: str, ns: str = SITEMAP_NS) -> bytes:
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="{ns}">\n{body}</urlset>\n'.encode()


def url(loc, lastmod=None, changefreq=None, priority=None) -> str:
    s = f"  <url>\n    <loc>{loc}</loc>\n"
    if lastmod:
        s += f"    <lastmod>{lastmod}</lastmod>\n"
    if changefreq:
        s += f"    <changefreq>{changefreq}</changefreq>\n"
    if priority:
        s += f"    <priority>{priority}</priority>\n"
    return s + "  </url>\n"


def rules(data: bytes, base="https://e.com"):
    return [f.rule for f in validate_sitemap(parse_sitemap(data), base, NOW)]


def test_parse_urlset_with_lines():
    sm = parse_sitemap(urlset(url("https://e.com/a", "2026-01-01", "daily", "0.5") + url("https://e.com/b")))
    assert sm.kind == "urlset" and sm.namespace == SITEMAP_NS
    assert sm.urls == ["https://e.com/a", "https://e.com/b"]
    assert sm.entries[0].line == 4 and sm.entries[1].line == 10
    assert sm.entries[0].lastmod == "2026-01-01" and sm.entries[0].priority == "0.5"
    assert rules(urlset(url("https://e.com/a", "2026-01-01", "daily", "0.5"))) == []


def test_parse_index():
    data = (f'<sitemapindex xmlns="{SITEMAP_NS}"><sitemap><loc>https://e.com/s1.xml</loc></sitemap>'
            f'<sitemap><loc>https://e.com/s2.xml</loc></sitemap></sitemapindex>').encode()
    sm = parse_sitemap(data)
    assert sm.kind == "sitemapindex" and sm.urls == ["https://e.com/s1.xml", "https://e.com/s2.xml"]


def test_gzip_and_text_sitemaps():
    sm = parse_sitemap(gzip.compress(urlset(url("https://e.com/a"))))
    assert sm.urls == ["https://e.com/a"]
    sm2 = parse_sitemap(b"https://e.com/a\n\nhttps://e.com/b\n")
    assert sm2.kind == "text" and sm2.urls == ["https://e.com/a", "https://e.com/b"]
    assert sm2.entries[1].line == 3


def test_dtd_is_rejected():
    evil = b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">]><urlset><url><loc>&lol;</loc></url></urlset>'
    sm = parse_sitemap(evil)
    assert sm.kind == "invalid"
    assert [f.rule for f in sm.findings] == ["xml-error"]


def test_xml_error_has_line():
    sm = parse_sitemap(b'<urlset xmlns="x">\n<url>\n<loc>a</loc>\n</urlset>')
    f = sm.findings[0]
    assert f.rule == "xml-error" and f.line == 4


def test_bad_gzip():
    sm = parse_sitemap(b"\x1f\x8b broken")
    assert sm.kind == "invalid" and sm.findings[0].rule == "xml-error"


def test_unknown_root_and_namespace():
    assert rules(b"<rss><channel/></rss>") == ["unknown-root"]
    assert "wrong-namespace" in rules(urlset(url("https://e.com/a"), ns="http://example.com/ns"))


@pytest.mark.parametrize("entry,rule", [
    ("  <url><lastmod>2026-01-01</lastmod></url>\n", "loc-missing"),
    (url("/relative"), "loc-not-absolute"),
    (url("https://other.com/a"), "loc-other-host"),
    (url("https://e.com/" + "a" * 2100), "loc-too-long"),
    (url("https://e.com/a b"), "loc-not-escaped"),
    (url("https://e.com/привет"), "loc-not-escaped"),
    (url("https://e.com/a", "2026-13-01"), "lastmod-invalid"),
    (url("https://e.com/a", "2026-01-01T10:00"), "lastmod-invalid"),
    (url("https://e.com/a", "2030-01-01"), "lastmod-future"),
    (url("https://e.com/a", None, None, "2"), "priority-invalid"),
    (url("https://e.com/a", None, None, "high"), "priority-invalid"),
    (url("https://e.com/a", None, "often"), "changefreq-invalid"),
    (url("https://e.com/a") + url("https://e.com/a"), "duplicate-loc"),
    (url("https://e.com/a") + url("http://e.com/b"), "mixed-scheme"),
    ("", "empty-sitemap"),
])
def test_validation_rules(entry, rule):
    assert rule in rules(urlset(entry))


def test_too_many_urls():
    body = "".join(f"<url><loc>https://e.com/{i}</loc></url>" for i in range(50_001))
    assert "too-many-urls" in rules(urlset(body))


@pytest.mark.parametrize("value,ok", [
    ("2026", True), ("2026-05", True), ("2026-05-01", True),
    ("2026-05-01T10:00Z", True), ("2026-05-01T10:00:30+05:00", True), ("2026-05-01T10:00:30.123-03:30", True),
    ("2026-5-1", False), ("2026-02-30", False), ("2026-05-01 10:00", False), ("2026-05-01T25:00Z", False),
    ("yesterday", False), ("2026-05-01T10:00:00+25:00", False),
])
def test_w3c_datetime(value, ok):
    assert (parse_w3c_datetime(value) is not None) is ok


def test_timezone_is_applied():
    dt = parse_w3c_datetime("2026-05-01T10:00:00+05:00")
    assert dt.astimezone(timezone.utc).hour == 5
