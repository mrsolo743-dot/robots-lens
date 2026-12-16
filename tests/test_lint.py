import pytest

from robots_lens.audit import Config, lint_robots_file
from robots_lens.findings import RULES
from robots_lens.lint import lint_robots
from robots_lens.robots import parse_robots

CLEAN = """\
User-agent: *
Disallow: /admin
Disallow: /cart
Allow: /admin/help

Sitemap: https://example.com/sitemap.xml
"""


def rules_of(text) -> list:
    return [f.rule for f in lint_robots(parse_robots(text))]


def finding(text, rule):
    for f in lint_robots(parse_robots(text)):
        if f.rule == rule:
            return f
    raise AssertionError(f"нет находки {rule}: {rules_of(text)}")


def test_clean_file_has_no_findings():
    assert rules_of(CLEAN) == []


@pytest.mark.parametrize("text,rule,line", [
    ("User-agent: *\nDisallow /x\n", "missing-colon", 2),
    ("User-agent: *\nDissallow: /x\n", "typo-directive", 2),
    ("User-agent: *\nUser-agnet: bot\n", "typo-directive", 2),
    ("User-agent: *\nSitemaps: https://e.com/s\n", "typo-directive", 2),
    ("User-agent: *\nFoo-bar: 1\n", "unknown-directive", 2),
    ("Disallow: /x\nUser-agent: *\nDisallow: /y\n", "rule-outside-group", 1),
    ("User-agent:\nDisallow: /x\n", "empty-user-agent", 1),
    ("User-agent: *\nDisallow: private\n", "invalid-path", 2),
    ("User-agent: *\nDisallow: /\n", "disallow-all", 2),
    ("User-agent: *\nDisallow: /x\nAllow: /x\n", "conflicting-rules", 2),
    ("User-agent: *\nDisallow: /x\nDisallow: /x\n", "duplicate-rule", 3),
    ("User-agent: *\nAllow: /x\n", "redundant-allow", 2),
    ("User-agent: *\nDisallow: /a\nDisallow: /a/b\n", "shadowed-rule", 3),
    ("User-agent: a\nDisallow: /x\nUser-agent: b\nDisallow: /y\nUser-agent: a\nDisallow: /z\n", "duplicate-group", 5),
    ("User-agent: a\n\nUser-agent: b\nDisallow: /x\n", "merged-agents", 3),
    ("User-agent: *\nDisallow: /x\nUser-agent: bot\n", "empty-group", 3),
    ("User-agent: *\nDisallow: /x\nCrawl-delay: 5\n", "crawl-delay", 3),
    ("User-agent: *\nCrawl-delay: soon\n", "invalid-crawl-delay", 2),
    ("User-agent: *\nCrawl-delay: -1\n", "invalid-crawl-delay", 2),
    ("User-agent: *\nNoindex: /x\n", "unsupported-directive", 2),
    ("User-agent: *\nHost: e.com\n", "nonstandard-directive", 2),
    ("User-agent: *\nDisallow: /x\nSitemap: /s.xml\n", "sitemap-relative", 3),
    ("User-agent: *\nDisallow: /x\nSitemap: http://e.com/s.xml\n", "sitemap-insecure", 3),
    ("User-agent: *\nDisallow: /x\n", "no-sitemap", 0),
    ("User-agent: *\nDisallow: /assets/\n", "blocks-resources", 2),
    ("User-agent: Googlebot\nDisallow: /*.js$\n", "blocks-resources", 2),
    ("User-agent: *\nDisallow: /a$b\n", "dollar-in-middle", 2),
    ("User-agent: *\nDisallow: /private*\n", "trailing-wildcard", 2),
    ("User-agent: bot\nDisallow: /x\n", "no-star-group", 0),
    ("User-agent: *\nDisallow: /Admin\n", "case-mismatch", 2),
])
def test_rule_triggers(text, rule, line):
    f = finding(text, rule)
    assert f.line == line
    assert f.severity == RULES[rule].severity


def test_bom_and_too_large_and_utf8():
    assert "bom" in rules_of(b"\xef\xbb\xbfUser-agent: *\nDisallow: /x\nSitemap: https://e.com/s\n")
    assert "invalid-utf8" in rules_of(b"User-agent: *\nDisallow: /\xff\n")
    big = ("User-agent: *\n" + "Disallow: /" + "a" * 100 + "\n" * 1) * 6000
    assert "file-too-large" in rules_of(big.encode())


def test_typo_suggestion_extra():
    f = finding("User-agent: *\nDisalow: /x\n", "typo-directive")
    assert f.extra["suggestion"] == "disallow"


def test_disallow_all_not_reported_for_specific_bot():
    assert "disallow-all" not in rules_of("User-agent: *\nDisallow: /x\n\nUser-agent: GPTBot\nDisallow: /\n")


def test_shadowed_rule_not_reported_when_opposite_rule_inside():
    text = "User-agent: *\nDisallow: /a\nAllow: /a/b\nDisallow: /a/b/c\n"
    assert "shadowed-rule" not in rules_of(text)
    # подстановочный Allow тоже может «вмешаться» — правило не перекрыто
    text2 = "User-agent: *\nDisallow: /a\nAllow: /*/b\nDisallow: /a/b/c\n"
    assert "shadowed-rule" not in rules_of(text2)


def test_rule_in_shared_group_reported_once():
    text = "User-agent: a\nUser-agent: b\nDisallow: /x\nDisallow: /x\nSitemap: https://e.com/s\n"
    assert rules_of(text).count("duplicate-rule") == 1


def test_resources_not_reported_for_unrelated_bots():
    assert "blocks-resources" not in rules_of("User-agent: *\nDisallow: /x\nUser-agent: SomeBot\nDisallow: /static/\n")


def test_inline_ignore_comment():
    rf = parse_robots("User-agent: *\nDisallow: / # robots-lens: ignore disallow-all\nSitemap: https://e.com/s\n")
    assert [f.rule for f in lint_robots_file(rf)] == []
    rf2 = parse_robots("User-agent: *\nDisallow: / # robots-lens: ignore other-rule\nSitemap: https://e.com/s\n")
    assert [f.rule for f in lint_robots_file(rf2)] == ["disallow-all"]


def test_config_disable_and_severity():
    rf = parse_robots("User-agent: *\nDisallow: /x\nCrawl-delay: 1\n")
    cfg = Config(disable=["no-sitemap"], severity={"crawl-delay": "error"})
    out = lint_robots_file(rf, cfg)
    assert [(f.rule, f.severity) for f in out] == [("crawl-delay", "error")]


def test_every_robots_rule_is_documented():
    for r in RULES.values():
        assert r.severity in ("error", "warning", "info")
        assert r.title and r.help
