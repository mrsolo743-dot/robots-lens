"""Командная строка robots-lens."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import List, Optional

from . import __version__
from .audit import CONFIG_NAME, Config, audit_site, check_expectations, diff_robots, lint_robots_file
from .findings import SEVERITY_RANK, Finding, sort_findings
from .html_report import render_html
from .matcher import Matcher
from .report import explain_rule, format_github, format_json, format_markdown, format_rules, format_text
from .robots import load_robots, parse_robots
from .sitemap import load_sitemap, validate_sitemap

EXIT_OK, EXIT_FINDINGS, EXIT_USAGE = 0, 1, 2


class UsageError(Exception):
    pass


def _parse_now(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise UsageError(f"--now: неверная дата «{value}»") from exc
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _config_for(explicit: Optional[str], near: str) -> Config:
    path = explicit
    if not path:
        cand = os.path.join(near if os.path.isdir(near) else os.path.dirname(os.path.abspath(near)), CONFIG_NAME)
        path = cand if os.path.exists(cand) else None
    try:
        return Config.load(path)
    except (ValueError, json.JSONDecodeError) as exc:
        raise UsageError(f"ошибка конфига: {exc}") from exc


def _should_fail(findings: List[Finding], fail_on: str) -> bool:
    if fail_on == "never":
        return False
    limit = SEVERITY_RANK[fail_on]
    return any(SEVERITY_RANK.get(f.severity, 0) >= limit for f in findings)


def _write(text: str, output: Optional[str]) -> None:
    if output:
        os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
        with open(output, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        print(f"Отчёт записан: {output}", file=sys.stderr)
    else:
        sys.stdout.write(text)


def _use_color(args) -> bool:
    if getattr(args, "no_color", False) or os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty() and not getattr(args, "output", None)


def _emit(findings, args, *, robots_text="", robots_path="robots.txt", agents=None, urls=None,
          base_url=None, sitemaps=None, extra=None, title="robots-lens") -> None:
    fmt = args.format
    if fmt == "text":
        out = format_text(findings, color=_use_color(args))
    elif fmt == "json":
        out = format_json(findings, extra)
    elif fmt == "markdown":
        out = format_markdown(findings, title)
    elif fmt == "github":
        out = format_github(findings)
    elif fmt == "html":
        out = render_html(robots_text, findings, agents or ["*"], robots_path, urls, base_url, sitemaps, title)
    else:  # pragma: no cover - argparse не пропустит
        raise UsageError(fmt)
    _write(out, args.output)


# ---------------------------------------------------------------- команды

def cmd_lint(args) -> int:
    if not os.path.exists(args.robots):
        raise UsageError(f"файл не найден: {args.robots}")
    cfg = _config_for(args.config, args.robots)
    rf = load_robots(args.robots)
    findings = lint_robots_file(rf, cfg)
    if cfg.must_allow or cfg.must_block:
        _, exp = check_expectations(Matcher(rf), cfg, rf.path)
        findings = sort_findings(findings + cfg.finalize(exp))
    _emit(findings, args, robots_text=rf.text, robots_path=rf.path, agents=cfg.agents, title=f"robots-lens: {rf.path}")
    return EXIT_FINDINGS if _should_fail(findings, args.fail_on) else EXIT_OK


def _read_url_list(path: str) -> List[str]:
    with open(path, encoding="utf-8") as fh:
        return [ln.strip() for ln in fh if ln.strip() and not ln.lstrip().startswith("#")]


def cmd_test(args) -> int:
    if not os.path.exists(args.robots):
        raise UsageError(f"файл не найден: {args.robots}")
    urls = list(args.urls)
    if args.urls_file:
        urls += _read_url_list(args.urls_file)
    if not urls:
        raise UsageError("укажите хотя бы один URL или --urls-file")
    agents = args.agent or ["*"]
    m = Matcher(load_robots(args.robots))
    results = [m.check(u, a) for u in urls for a in agents]
    mismatches = 0
    if args.expect:
        want = args.expect == "allow"
        mismatches = sum(1 for d in results if d.allowed != want)
    if args.format == "json":
        doc = {"tool": "robots-lens", "version": __version__, "results": [d.to_dict() for d in results]}
        if args.expect:
            doc["expect"] = args.expect
            doc["mismatches"] = mismatches
        sys.stdout.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    else:
        via_ru = {"exact": "своя группа", "parent": "родительская группа", "star": "группа *",
                  "none": "групп нет", "robots-txt": "robots.txt всегда доступен"}
        for d in results:
            mark = "✔ разрешён" if d.allowed else "✖ закрыт  "
            rule = f"{d.rule.kind.capitalize()}: {d.rule.pattern}  (строка {d.rule.lineno})" if d.rule else "нет совпавших правил"
            grp = f"User-agent: {d.group_token}" if d.group_token else "—"
            bad = ""
            if args.expect and d.allowed != (args.expect == "allow"):
                bad = "  ← не совпадает с --expect"
            print(f"{mark}  {d.agent:<16} {d.path}")
            print(f"            {rule}; {grp} ({via_ru[d.via]}){bad}")
        if args.expect:
            print(f"Несовпадений с ожиданием «{args.expect}»: {mismatches}")
    return EXIT_FINDINGS if mismatches else EXIT_OK


def cmd_sitemap(args) -> int:
    now = _parse_now(args.now)
    findings: List[Finding] = []
    urls = []
    rf = None
    if args.robots:
        if not os.path.exists(args.robots):
            raise UsageError(f"файл не найден: {args.robots}")
        rf = load_robots(args.robots)
    agents = args.agent or ["*"]
    m = Matcher(rf) if rf else None
    for path in args.files:
        if not os.path.exists(path):
            raise UsageError(f"файл не найден: {path}")
        sm = load_sitemap(path)
        findings.extend(validate_sitemap(sm, args.base_url, now))
        if m and sm.kind != "sitemapindex":
            for e in sm.entries:
                if not e.loc:
                    continue
                dec = {a: m.check(e.loc, a).to_dict() for a in agents}
                urls.append({"url": e.loc, "sitemap": sm.path, "line": e.line, "decisions": dec})
                blocked = [a for a, d in dec.items() if not d["allowed"]]
                if blocked:
                    r = dec[blocked[0]]["rule"]
                    findings.append(Finding("blocked-by-robots",
                                            f"{e.loc} закрыт для {', '.join(blocked)} — {r['kind'].capitalize()}: {r['pattern']} (robots.txt:{r['line']})",
                                            sm.path, e.line))
    findings = sort_findings(findings)
    _emit(findings, args, robots_text=rf.text if rf else "", robots_path=rf.path if rf else "robots.txt",
          agents=agents, urls=urls, base_url=args.base_url, title="robots-lens: sitemap")
    return EXIT_FINDINGS if _should_fail(findings, args.fail_on) else EXIT_OK


def cmd_check(args) -> int:
    if not os.path.isdir(args.site):
        raise UsageError(f"папка не найдена: {args.site}")
    cfg = _config_for(args.config, args.site)
    if args.agent:
        cfg.agents = args.agent
    res = audit_site(args.site, cfg, base_url=args.base_url, now=_parse_now(args.now))
    urls = [{"url": u.url, "sitemap": u.sitemap, "line": u.line, "decisions": u.decisions} for u in res.urls]
    sitemaps = [{"path": s.path, "kind": s.kind, "entries": len(s.entries)} for s in res.sitemaps]
    extra = {"base_url": res.base_url, "agents": res.agents, "sitemaps": sitemaps,
             "urls_total": len(urls), "urls_blocked": sum(1 for u in res.urls if u.blocked_for),
             "expectations": res.expectations}
    _emit(res.findings, args, robots_text=res.robots.text if res.robots else "",
          robots_path=res.robots.path if res.robots else "robots.txt", agents=res.agents, urls=urls,
          base_url=res.base_url, sitemaps=sitemaps, extra=extra, title=f"robots-lens: {res.base_url or args.site}")
    return EXIT_FINDINGS if _should_fail(res.findings, args.fail_on) else EXIT_OK


def cmd_diff(args) -> int:
    for p in (args.old, args.new):
        if not os.path.exists(p):
            raise UsageError(f"файл не найден: {p}")
    urls = list(args.url or [])
    if args.urls_file:
        urls += _read_url_list(args.urls_file)
    for sm_path in args.sitemap or []:
        urls += load_sitemap(sm_path).urls
    if not urls:
        raise UsageError("нужен список URL: --url, --urls-file или --sitemap")
    agents = args.agent or ["*"]
    changes = diff_robots(load_robots(args.old), load_robots(args.new), urls, agents)
    if args.format == "json":
        sys.stdout.write(json.dumps({"tool": "robots-lens", "checked": len(urls) * len(agents), "changes": changes},
                                    ensure_ascii=False, indent=2) + "\n")
    elif args.format == "markdown":
        lines = ["## robots-lens diff", "", f"Проверено пар URL×агент: {len(urls) * len(agents)}, изменилось: {len(changes)}", ""]
        if changes:
            lines += ["| URL | Агент | Было | Стало | Правило |", "|---|---|---|---|---|"]
            for c in changes:
                r = c["new_rule"]
                rule = f"`{r['kind'].capitalize()}: {r['pattern']}` (стр. {r['line']})" if r else "—"
                arrow = {"allowed": "✅ открыт", "blocked": "⛔ закрыт"}
                lines.append(f"| `{c['url']}` | {c['agent']} | {arrow[c['before']]} | {arrow[c['after']]} | {rule} |")
        sys.stdout.write("\n".join(lines) + "\n")
    else:
        for c in changes:
            r = c["new_rule"]
            rule = f"{r['kind'].capitalize()}: {r['pattern']} (строка {r['line']})" if r else "нет правила"
            sign = "+ открыт" if c["after"] == "allowed" else "- закрыт"
            print(f"{sign}  {c['agent']:<14} {c['url']}   ← {rule}")
        print(f"Проверено пар URL×агент: {len(urls) * len(agents)}; изменилось: {len(changes)}")
    return EXIT_FINDINGS if (changes and args.fail_on_change) else EXIT_OK


def cmd_rules(args) -> int:
    sys.stdout.write(format_rules())
    return EXIT_OK


def cmd_explain(args) -> int:
    text = explain_rule(args.rule)
    if text is None:
        raise UsageError(f"неизвестное правило: {args.rule} (список — robots-lens rules)")
    sys.stdout.write(text)
    return EXIT_OK


def cmd_demo(args) -> int:
    from .demo import create_demo

    paths = create_demo(args.output)
    print(f"Демо-сайт создан: {paths['before']} и {paths['after']}")
    if args.report:
        for name, path in paths.items():
            cfg = Config.load(os.path.join(path, CONFIG_NAME))
            res = audit_site(path, cfg, now=_parse_now("2026-12-15T00:00:00Z"))
            urls = [{"url": u.url, "sitemap": u.sitemap, "line": u.line, "decisions": u.decisions} for u in res.urls]
            html = render_html(res.robots.text, res.findings, res.agents, res.robots.path, urls, res.base_url,
                               None, f"robots-lens: демо {name}")
            out = os.path.join(args.output, f"report-{name}.html")
            with open(out, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(html)
            c = res.counts()
            print(f"  {name}: ошибок {c['error']}, предупреждений {c['warning']}, советов {c['info']} → {out}")
    print(f"Попробуйте: robots-lens check {paths['before']}")
    return EXIT_OK


# ---------------------------------------------------------------- парсер аргументов

def _add_output(p, formats=("text", "json", "markdown", "github", "html")) -> None:
    p.add_argument("-f", "--format", choices=formats, default="text", help="формат отчёта (по умолчанию text)")
    p.add_argument("-o", "--output", help="записать отчёт в файл")
    p.add_argument("--fail-on", choices=["error", "warning", "info", "never"], default="error",
                   help="код выхода 1, если есть находки этой важности и выше (по умолчанию error)")
    p.add_argument("--no-color", action="store_true", help="без цвета в терминале")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="robots-lens", description="Проверка robots.txt и карт сайта без сети (RFC 9309).")
    p.add_argument("--version", action="version", version=f"robots-lens {__version__}")
    sub = p.add_subparsers(dest="command", metavar="КОМАНДА")
    sub.required = True

    s = sub.add_parser("lint", help="проверить robots.txt")
    s.add_argument("robots")
    s.add_argument("-c", "--config", help=f"файл конфига (по умолчанию {CONFIG_NAME} рядом с robots.txt)")
    _add_output(s)
    s.set_defaults(func=cmd_lint)

    s = sub.add_parser("test", help="разрешён ли URL для робота и каким правилом")
    s.add_argument("robots")
    s.add_argument("urls", nargs="*", help="URL или пути")
    s.add_argument("-a", "--agent", action="append", help="робот (можно несколько раз), по умолчанию *")
    s.add_argument("--urls-file", help="файл со списком URL")
    s.add_argument("--expect", choices=["allow", "block"], help="код выхода 1, если хоть один URL не совпал с ожиданием")
    s.add_argument("-f", "--format", choices=["text", "json"], default="text")
    s.set_defaults(func=cmd_test)

    s = sub.add_parser("sitemap", help="проверить карты сайта (xml, index, txt, .gz)")
    s.add_argument("files", nargs="+")
    s.add_argument("--robots", help="robots.txt для сверки «URL закрыт в robots»")
    s.add_argument("-a", "--agent", action="append", help="роботы для сверки")
    s.add_argument("--base-url", help="ожидаемый хост, например https://example.com")
    s.add_argument("--now", help="текущая дата для проверки lastmod (ISO 8601)")
    _add_output(s)
    s.set_defaults(func=cmd_sitemap)

    s = sub.add_parser("check", help="полный аудит папки сайта: robots.txt + карты + сверка")
    s.add_argument("site", help="папка, которая соответствует корню сайта")
    s.add_argument("-c", "--config", help=f"файл конфига (по умолчанию SITE/{CONFIG_NAME})")
    s.add_argument("-a", "--agent", action="append", help="роботы для сверки (заменяет agents из конфига)")
    s.add_argument("--base-url", help="адрес сайта; по умолчанию берётся из строки Sitemap")
    s.add_argument("--now", help="текущая дата для проверки lastmod (ISO 8601)")
    _add_output(s)
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("diff", help="какие URL откроются/закроются после правки robots.txt")
    s.add_argument("old")
    s.add_argument("new")
    s.add_argument("--url", action="append", help="URL (можно несколько раз)")
    s.add_argument("--urls-file")
    s.add_argument("--sitemap", action="append", help="взять URL из карты сайта")
    s.add_argument("-a", "--agent", action="append")
    s.add_argument("-f", "--format", choices=["text", "json", "markdown"], default="text")
    s.add_argument("--fail-on-change", action="store_true", help="код выхода 1, если доступность изменилась")
    s.set_defaults(func=cmd_diff)

    s = sub.add_parser("rules", help="список правил")
    s.set_defaults(func=cmd_rules)
    s = sub.add_parser("explain", help="описание правила")
    s.add_argument("rule")
    s.set_defaults(func=cmd_explain)

    s = sub.add_parser("demo", help="создать демо-сайт (before/after)")
    s.add_argument("-o", "--output", default="demo")
    s.add_argument("--report", action="store_true", help="сразу построить HTML-отчёты")
    s.set_defaults(func=cmd_demo)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except UsageError as exc:
        print(f"robots-lens: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except OSError as exc:
        print(f"robots-lens: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
