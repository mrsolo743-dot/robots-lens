import json
import os
import subprocess
import sys

import pytest

from robots_lens.cli import main

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(capsys, *args):
    code = main(list(args))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_lint_clean_and_dirty(capsys, write):
    clean = write("ok/robots.txt", "User-agent: *\nDisallow: /x\nSitemap: https://e.com/s.xml\n")
    code, out, _ = run(capsys, "lint", clean, "--no-color")
    assert code == 0 and "замечаний нет" in out
    dirty = write("bad/robots.txt", "User-agent: *\nDissallow: /x\n")
    code, out, _ = run(capsys, "lint", dirty, "--no-color")
    assert code == 1 and "typo-directive" in out


def test_lint_fail_on_levels(capsys, write):
    path = write("w/robots.txt", "User-agent: *\nDisallow: /\nSitemap: https://e.com/s\n")
    assert run(capsys, "lint", path)[0] == 0  # только warning
    assert run(capsys, "lint", path, "--fail-on", "warning")[0] == 1
    assert run(capsys, "lint", path, "--fail-on", "never")[0] == 0


def test_lint_formats(capsys, write):
    path = write("f/robots.txt", "User-agent: *\nDissallow: /x\n")
    code, out, _ = run(capsys, "lint", path, "-f", "json")
    doc = json.loads(out)
    assert doc["summary"]["error"] == 1 and "typo-directive" in [f["rule"] for f in doc["findings"]]
    _, out, _ = run(capsys, "lint", path, "-f", "github")
    assert "::error file=" in out and "line=2" in out and "::notice " in out
    _, out, _ = run(capsys, "lint", path, "-f", "markdown")
    assert "| 🔴 |" in out and "`typo-directive`" in out
    html_path = os.path.join(os.path.dirname(path), "r.html")
    code, _, err = run(capsys, "lint", path, "-f", "html", "-o", html_path)
    assert os.path.exists(html_path) and "Отчёт записан" in err
    content = open(html_path, encoding="utf-8").read()
    assert "RobotsLens" in content and "typo-directive" in content


def test_lint_uses_config_next_to_file(capsys, write):
    path = write("c/robots.txt", "User-agent: *\nDisallow: /x\n")
    write("c/.robots-lens.json", '{"disable": ["no-sitemap"], "must_allow": ["/x"], "agents": ["*"]}')
    code, out, _ = run(capsys, "lint", path, "-f", "json")
    doc = json.loads(out)
    assert [f["rule"] for f in doc["findings"]] == ["expectation-failed"]
    assert code == 1


def test_bad_config_is_usage_error(capsys, write):
    path = write("bc/robots.txt", "User-agent: *\n")
    write("bc/.robots-lens.json", "{not json")
    code, _, err = run(capsys, "lint", path)
    assert code == 2 and "конфиг" in err


def test_test_command(capsys, write):
    path = write("t/robots.txt", "User-agent: *\nDisallow: /private\nAllow: /private/ok\n")
    code, out, _ = run(capsys, "test", path, "/private/x", "/private/ok/1", "-a", "Googlebot")
    assert code == 0
    assert "✖ закрыт" in out and "✔ разрешён" in out and "строка 2" in out and "группа *" in out
    code, out, _ = run(capsys, "test", path, "/private/x", "--expect", "allow")
    assert code == 1 and "Несовпадений" in out
    code, out, _ = run(capsys, "test", path, "/private/x", "-f", "json", "--expect", "block")
    doc = json.loads(out)
    assert code == 0 and doc["mismatches"] == 0 and doc["results"][0]["rule"]["line"] == 2


def test_test_command_urls_file(capsys, write):
    path = write("tf/robots.txt", "User-agent: *\nDisallow: /a\n")
    urls = write("tf/urls.txt", "# список\n/a\n/b\n\n")
    code, out, _ = run(capsys, "test", path, "--urls-file", urls, "-f", "json")
    assert [r["allowed"] for r in json.loads(out)["results"]] == [False, True]


def test_test_requires_urls(capsys, write):
    path = write("tr/robots.txt", "User-agent: *\n")
    assert run(capsys, "test", path)[0] == 2


def test_sitemap_command(capsys, write):
    robots = write("s/robots.txt", "User-agent: *\nDisallow: /secret\n")
    sm = write("s/sitemap.xml", '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                                "<url><loc>https://e.com/secret</loc><priority>9</priority></url></urlset>")
    code, out, _ = run(capsys, "sitemap", sm, "--robots", robots, "--base-url", "https://e.com", "-f", "json",
                       "--now", "2026-12-15T00:00:00Z")
    rules = [f["rule"] for f in json.loads(out)["findings"]]
    assert code == 1 and "priority-invalid" in rules and "blocked-by-robots" in rules


def test_check_command_demo(capsys, demo):
    code, out, _ = run(capsys, "check", demo["before"], "-f", "json", "--now", "2026-12-15")
    doc = json.loads(out)
    assert code == 1
    assert doc["urls_total"] == 14 and doc["urls_blocked"] >= 3
    assert doc["base_url"] == "https://books.example.com"
    code, out, _ = run(capsys, "check", demo["after"], "--now", "2026-12-15", "--no-color")
    assert code == 0 and "замечаний нет" in out


def test_check_html_report(capsys, demo, tmp_path):
    out_file = str(tmp_path / "rep" / "report.html")
    code, _, _ = run(capsys, "check", demo["before"], "-f", "html", "-o", out_file, "--now", "2026-12-15")
    html = open(out_file, encoding="utf-8").read()
    assert code == 1 and html.startswith("<!DOCTYPE html>")
    assert "</script>" in html and html.count("<script>") == 1
    assert "books.example.com" in html


def test_check_agent_override(capsys, demo):
    _, out, _ = run(capsys, "check", demo["after"], "-a", "GPTBot", "-f", "json", "--now", "2026-12-15")
    doc = json.loads(out)
    assert doc["agents"] == ["GPTBot"] and doc["urls_blocked"] == doc["urls_total"]


def test_diff_command(capsys, demo):
    old = os.path.join(demo["before"], "robots.txt")
    new = os.path.join(demo["after"], "robots.txt")
    code, out, _ = run(capsys, "diff", old, new, "--urls-file", os.path.join(demo["before"], "urls.txt"), "--fail-on-change")
    assert code == 1 and "изменилось" in out
    code, out, _ = run(capsys, "diff", old, new, "--url", "/account", "-a", "*", "-f", "json")
    doc = json.loads(out)
    assert code == 0 and doc["changes"][0]["after"] == "blocked"
    _, out, _ = run(capsys, "diff", old, new, "--sitemap", os.path.join(demo["after"], "sitemap-pages.xml"), "-f", "markdown")
    assert out.startswith("## robots-lens diff")
    assert run(capsys, "diff", old, new)[0] == 2


def test_rules_and_explain(capsys):
    code, out, _ = run(capsys, "rules")
    assert code == 0 and "disallow-all" in out and "blocked-by-robots" in out
    code, out, _ = run(capsys, "explain", "merged-agents")
    assert code == 0 and "RFC 9309" in out
    assert run(capsys, "explain", "nope")[0] == 2


def test_missing_files_are_usage_errors(capsys, tmp_path):
    assert run(capsys, "lint", str(tmp_path / "nope.txt"))[0] == 2
    assert run(capsys, "check", str(tmp_path / "nope"))[0] == 2
    assert run(capsys, "sitemap", str(tmp_path / "nope.xml"))[0] == 2
    code, _, err = run(capsys, "check", str(tmp_path), "--now", "not-a-date")
    assert code == 2 and "--now" in err


def test_demo_command(capsys, tmp_path):
    out_dir = str(tmp_path / "d")
    code, out, _ = run(capsys, "demo", "-o", out_dir, "--report")
    assert code == 0
    assert os.path.exists(os.path.join(out_dir, "report-before.html"))
    assert "after: ошибок 0, предупреждений 0, советов 0" in out


def test_module_entry_point():
    r = subprocess.run([sys.executable, "-m", "robots_lens", "--version"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0 and "robots-lens" in r.stdout
