import pytest

from robots_lens.matcher import Matcher, agent_token, normalize_path, pattern_matches, url_to_path
from robots_lens.robots import parse_robots


def allowed(robots: str, url: str, agent: str = "*") -> bool:
    return Matcher(parse_robots(robots)).allowed(url, agent)


# Таблица сопоставления путей из документации Google о robots.txt.
GOOGLE_PATH_TABLE = [
    ("/", ["/", "/anything", "/a/b?c=d"], []),
    ("/$", ["/"], ["/page", "/?x=1"]),
    ("/fish", ["/fish", "/fish.html", "/fish/salmon.html", "/fishheads", "/fishheads/yummy.html", "/fish.php?id=anything"],
     ["/Fish.asp", "/catfish", "/?id=fish", "/desert/fish"]),
    ("/fish*", ["/fish", "/fish.html", "/fish/salmon.html", "/fishheads", "/fish.php?id=anything"],
     ["/Fish.asp", "/catfish", "/?id=fish", "/desert/fish"]),
    ("/fish/", ["/fish/", "/fish/?id=anything", "/fish/salmon.htm"],
     ["/fish", "/fish.html", "/animals/fish/", "/Fish/Salmon.asp"]),
    ("/*.php", ["/index.php", "/filename.php", "/folder/filename.php", "/folder/filename.php?parameters",
                "/folder/any.php.file.html", "/filename.php/"], ["/", "/windows.PHP"]),
    ("/*.php$", ["/filename.php", "/folder/filename.php"],
     ["/filename.php?parameters", "/filename.php/", "/filename.php5", "/windows.PHP"]),
    ("/fish*.php", ["/fish.php", "/fishheads/catfish.php?parameters"], ["/Fish.PHP"]),
]


@pytest.mark.parametrize("pattern,yes,no", GOOGLE_PATH_TABLE)
def test_google_path_table(pattern, yes, no):
    for p in yes:
        assert pattern_matches(pattern, url_to_path(p)), (pattern, p)
    for p in no:
        assert not pattern_matches(pattern, url_to_path(p)), (pattern, p)


@pytest.mark.parametrize("rules,url,expected", [
    ("Allow: /p\nDisallow: /", "/page", True),
    ("Allow: /folder\nDisallow: /folder", "/folder/page", True),
    ("Allow: /page\nDisallow: /*.htm", "/page.htm", False),
    ("Allow: /page\nDisallow: /*.ph", "/page.php", True),
    ("Allow: /$\nDisallow: /", "/", True),
    ("Allow: /$\nDisallow: /", "/page.htm", False),
])
def test_google_precedence_examples(rules, url, expected):
    assert allowed("User-agent: *\n" + rules + "\n", url) is expected


def test_longest_match_wins_regardless_of_order():
    a = "User-agent: *\nDisallow: /a/b\nAllow: /a\n"
    b = "User-agent: *\nAllow: /a\nDisallow: /a/b\n"
    assert not allowed(a, "/a/b/c") and not allowed(b, "/a/b/c")
    assert allowed(a, "/a/x") and allowed(b, "/a/x")


def test_empty_disallow_allows_everything():
    assert allowed("User-agent: *\nDisallow:\n", "/anything")


def test_robots_txt_always_allowed():
    rb = "User-agent: *\nDisallow: /\n"
    assert allowed(rb, "/robots.txt")
    assert not allowed(rb, "/robots.txt.bak")


def test_no_groups_means_allowed():
    assert allowed("", "/x")
    d = Matcher(parse_robots("")).check("/x", "Googlebot")
    assert d.via == "none" and d.group_token is None


def test_group_selection_exact_parent_star():
    rb = ("User-agent: *\nDisallow: /star\n\n"
          "User-agent: googlebot\nDisallow: /gb\n\n"
          "User-agent: googlebot-news\nDisallow: /news\n")
    m = Matcher(parse_robots(rb))
    d = m.check("/gb", "Googlebot")
    assert d.via == "exact" and not d.allowed
    assert m.check("/star", "Googlebot").allowed  # группа * не применяется
    d = m.check("/gb", "Googlebot-Image")
    assert d.via == "parent" and d.group_token == "googlebot" and not d.allowed
    d = m.check("/news", "Googlebot-News")
    assert d.via == "exact" and not d.allowed and m.check("/gb", "Googlebot-News").allowed
    d = m.check("/star", "Bingbot")
    assert d.via == "star" and not d.allowed


def test_agent_matching_is_case_insensitive_and_uses_token():
    rb = "User-agent: GoogleBot/2.1\nDisallow: /x\n"
    assert not allowed(rb, "/x", "googlebot")
    assert not allowed(rb, "/x", "Googlebot/2.1 (+http://www.google.com/bot.html)")
    assert agent_token("Googlebot/2.1") == "googlebot"
    assert agent_token(" * ") == "*"


def test_groups_with_same_agent_are_merged():
    rb = "User-agent: a\nDisallow: /one\n\nUser-agent: b\nDisallow: /two\n\nUser-agent: a\nDisallow: /three\n"
    m = Matcher(parse_robots(rb))
    assert not m.allowed("/one", "a") and not m.allowed("/three", "a")
    assert m.allowed("/two", "a")


def test_consecutive_agents_share_group():
    rb = "User-agent: a\nUser-agent: b\nDisallow: /x\n"
    m = Matcher(parse_robots(rb))
    assert not m.allowed("/x", "a") and not m.allowed("/x", "b")


def test_sitemap_does_not_break_group():
    rb = "User-agent: a\nSitemap: https://e.com/s.xml\nUser-agent: b\nDisallow: /x\n"
    m = Matcher(parse_robots(rb))
    assert not m.allowed("/x", "a")


def test_percent_encoding_normalization():
    assert normalize_path("/%7Euser") == "/~user"
    assert normalize_path("/a%2fb") == "/a%2Fb"
    assert normalize_path("/ツ") == "/%E3%83%84"
    rb = "User-agent: *\nDisallow: /ツ\n"
    assert not allowed(rb, "/%E3%83%84")
    assert not allowed(rb, "/%e3%83%84/page")
    rb2 = "User-agent: *\nDisallow: /%7Ejoe\n"
    assert not allowed(rb2, "/~joe/index.html")
    rb3 = "User-agent: *\nDisallow: /a%2Fb\n"
    assert allowed(rb3, "/a/b")  # %2F — зарезервированный символ, не раскодируется


def test_query_string_is_part_of_path():
    rb = "User-agent: *\nDisallow: /*?sort=\n"
    assert not allowed(rb, "https://e.com/list?sort=price")
    assert allowed(rb, "https://e.com/list")


@pytest.mark.parametrize("url,path", [
    ("https://example.com", "/"),
    ("https://example.com/a/b?c=1#frag", "/a/b?c=1"),
    ("https://example.com?q=1", "/?q=1"),
    ("example.com/page", "/page"),
    ("//example.com/x", "/x"),
    ("/already/path", "/already/path"),
    ("", "/"),
    ("http://user@host:8080/p", "/p"),
])
def test_url_to_path(url, path):
    assert url_to_path(url) == path


def test_decision_to_dict_and_candidates():
    m = Matcher(parse_robots("User-agent: *\nDisallow: /a\nAllow: /a/b\n"))
    d = m.check("/a/b/c", "*")
    data = d.to_dict()
    assert data["allowed"] is True
    assert data["rule"] == {"kind": "allow", "pattern": "/a/b", "line": 3}
    assert len(data["matched_rules"]) == 2
    assert d.verdict == "allowed"


def test_dollar_in_middle_is_literal():
    rb = "User-agent: *\nDisallow: /a$b\n"
    assert not allowed(rb, "/a$b/c")
    assert allowed(rb, "/a")
