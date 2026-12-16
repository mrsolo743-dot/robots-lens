from robots_lens.robots import MAX_ROBOTS_BYTES, parse_robots


def test_basic_structure_and_line_numbers():
    rf = parse_robots("# comment\nUser-agent: *\nDisallow: /a # inline\nAllow: /a/b\n\nSitemap: https://e.com/s.xml\n")
    assert len(rf.groups) == 1
    g = rf.groups[0]
    assert g.tokens == ["*"] and g.start_line == 2
    assert [(r.kind, r.pattern, r.lineno) for r in g.rules] == [("disallow", "/a", 3), ("allow", "/a/b", 4)]
    assert rf.sitemaps == [("https://e.com/s.xml", 6)]
    assert rf.notes == []


def test_keys_are_case_insensitive_and_whitespace_tolerant():
    rf = parse_robots("USER-AGENT :  Bot\n  disALLOW:/x  \n")
    assert rf.groups[0].agents[0].name == "Bot"
    assert rf.groups[0].rules[0].pattern == "/x"


def test_new_group_starts_after_rules():
    rf = parse_robots("User-agent: a\nDisallow: /1\nUser-agent: b\nDisallow: /2\n")
    assert len(rf.groups) == 2
    assert rf.groups[1].tokens == ["b"]


def test_blank_lines_do_not_split_agents():
    rf = parse_robots("User-agent: a\n\nUser-agent: b\nDisallow: /x\n")
    assert len(rf.groups) == 1 and rf.groups[0].tokens == ["a", "b"]


def test_rule_before_user_agent_is_noted():
    rf = parse_robots("Disallow: /x\nUser-agent: *\n")
    assert rf.groups[0].rules == []
    assert [n.code for n in rf.notes] == ["rule-outside-group"]


def test_missing_colon_and_unknown_directives():
    rf = parse_robots("User-agent: *\nDisallow /x\nFoo: bar\nNoindex: /y\nHost: e.com\nCrawl-delay: 5\n")
    codes = [n.code for n in rf.notes]
    assert codes == ["missing-colon", "unknown-directive", "unsupported-directive", "nonstandard-directive"]
    assert rf.groups[0].crawl_delays == [("5", 6)]


def test_crlf_and_cr_line_endings():
    rf = parse_robots("User-agent: *\r\nDisallow: /a\rDisallow: /b\r\n")
    assert [r.lineno for r in rf.groups[0].rules] == [2, 3]


def test_bom_bytes_and_str():
    rf = parse_robots(b"\xef\xbb\xbfUser-agent: *\nDisallow: /x\n")
    assert rf.had_bom and rf.groups[0].tokens == ["*"]
    rf2 = parse_robots("﻿User-agent: *\n")
    assert rf2.had_bom and rf2.groups[0].tokens == ["*"]


def test_invalid_utf8_noted_with_line():
    rf = parse_robots(b"User-agent: *\nDisallow: /\xff\xfe\n")
    assert rf.notes[0].code == "invalid-utf8" and rf.notes[0].lineno == 2


def test_truncation_after_500kib():
    body = "User-agent: *\n" + "Disallow: /aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n" * 12000 + "Disallow: /tail\n"
    rf = parse_robots(body.encode())
    assert rf.truncated and rf.size_bytes > MAX_ROBOTS_BYTES
    assert all(r.pattern != "/tail" for r in rf.groups[0].rules)


def test_ignore_comments():
    rf = parse_robots("User-agent: *\nDisallow: / # robots-lens: ignore disallow-all\nAllow: /x # robots-lens: ignore\n")
    assert rf.ignores[2] == {"DISALLOW-ALL"}
    assert rf.ignores[3] == {"*"}


def test_empty_user_agent_note():
    rf = parse_robots("User-agent:\nDisallow: /x\n")
    assert [n.code for n in rf.notes] == ["empty-user-agent"]
