"""Линтер robots.txt."""

from __future__ import annotations

import difflib
import re
from collections import Counter, defaultdict
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlsplit

from .findings import Finding
from .matcher import agent_token, pattern_length
from .robots import TYPO_TARGETS, RobotsFile

RESOURCE_HINTS = re.compile(r"(\.css|\.js|\.mjs|\.png|\.jpe?g|\.webp|\.svg|\.gif|/css/|/js/|/static/|/assets/|/images?/|/img/|/fonts?/|/_next/|/wp-content/|/wp-includes/)", re.I)
MAJOR_BOTS = {"*", "googlebot", "bingbot", "yandex"}

_NOTE_RULES = {
    "missing-colon": "missing-colon",
    "rule-outside-group": "rule-outside-group",
    "empty-user-agent": "empty-user-agent",
    "unsupported-directive": "unsupported-directive",
    "nonstandard-directive": "nonstandard-directive",
    "invalid-utf8": "invalid-utf8",
}


def _is_literal(p: str) -> bool:
    return "*" not in p and "$" not in p


def _typo_target(key: str) -> Optional[str]:
    if not key:
        return None
    cand = difflib.get_close_matches(key.replace("_", "-").replace(" ", "-"), TYPO_TARGETS, n=1, cutoff=0.75)
    return cand[0] if cand else None


def lint_robots(rf: RobotsFile) -> List[Finding]:
    f: List[Finding] = []
    path = rf.path

    def add(rule: str, line: int, msg: str, **extra) -> None:
        f.append(Finding(rule, msg, path, line, extra=extra))

    # --- замечания парсера ---
    for n in rf.notes:
        if n.code == "unknown-directive":
            key = n.extra.get("key", "")
            target = _typo_target(key)
            if target:
                add("typo-directive", n.lineno, f"«{key}» — похоже на опечатку в «{target}»", suggestion=target)
            else:
                add("unknown-directive", n.lineno, n.message)
        elif n.code in _NOTE_RULES:
            add(_NOTE_RULES[n.code], n.lineno, n.message)

    if rf.truncated:
        add("file-too-large", 0, f"размер {rf.size_bytes} байт > 512000: правила после 500 КиБ игнорируются")
    if rf.had_bom:
        add("bom", 1, "файл начинается с BOM (EF BB BF)")

    # --- Sitemap ---
    if not rf.sitemaps:
        add("no-sitemap", 0, "в файле нет строки Sitemap")
    for url, line in rf.sitemaps:
        parts = urlsplit(url)
        if not parts.scheme or not parts.netloc:
            add("sitemap-relative", line, f"Sitemap «{url}» — не абсолютный URL")
        elif parts.scheme == "http":
            add("sitemap-insecure", line, f"Sitemap по http: {url}")

    # --- группы ---
    token_groups: Dict[str, List[int]] = defaultdict(list)
    raw_lines = rf.all_lines
    for g in rf.groups:
        for prev, cur in zip(g.agents, g.agents[1:]):
            between = raw_lines[prev.lineno:cur.lineno - 1]
            if any(not ln.strip() for ln in between):
                add("merged-agents", cur.lineno,
                    f"«User-agent: {prev.name}» (строка {prev.lineno}) и «User-agent: {cur.name}» разделены пустой строкой, "
                    f"но это одна группа — правила ниже действуют для обоих")
        for a in g.agents:
            tok = agent_token(a.name)
            if tok:
                token_groups[tok].append(a.lineno)
        if not g.rules and not g.crawl_delays:
            names = ", ".join(a.name or "''" for a in g.agents)
            add("empty-group", g.start_line, f"у группы ({names}) нет правил — для неё разрешено всё")
        for value, line in g.crawl_delays:
            try:
                v = float(value)
                ok = v >= 0
            except ValueError:
                ok = False
            if not ok:
                add("invalid-crawl-delay", line, f"Crawl-delay «{value}» — не неотрицательное число")
            else:
                add("crawl-delay", line, f"Crawl-delay: {value} — Google его игнорирует")

    for tok, lines in token_groups.items():
        if len(lines) > 1:
            shown = "*" if tok == "*" else tok
            add("duplicate-group", lines[1], f"User-agent «{shown}» встречается в группах на строках {', '.join(map(str, lines))}; группы объединяются")

    if rf.groups and "*" not in token_groups:
        add("no-star-group", 0, "нет группы «User-agent: *» — остальным роботам разрешено всё")

    # --- правила, по объединённым группам каждого токена ---
    seen_rule_lines = set()
    merged: Dict[str, list] = defaultdict(list)
    for g in rf.groups:
        for tok in {agent_token(a.name) for a in g.agents if agent_token(a.name)}:
            merged[tok].extend(g.rules)

    for g in rf.groups:
        for r in g.rules:
            if r.lineno in seen_rule_lines:
                continue
            seen_rule_lines.add(r.lineno)
            p = r.pattern
            if not p:
                continue
            if not (p.startswith("/") or p.startswith("*")):
                add("invalid-path", r.lineno, f"шаблон «{p}» не начинается с «/» или «*»")
            if "$" in p[:-1]:
                add("dollar-in-middle", r.lineno, f"в «{p}» символ $ стоит не в конце и сравнивается буквально")
            if len(p) > 1 and p.endswith("*") and not p.endswith("$"):
                add("trailing-wildcard", r.lineno, f"«{p}» эквивалентен «{p.rstrip('*')}»")
            if re.search(r"[A-ZА-ЯЁ]", p) and not re.search(r"%[0-9A-F]{2}", p):
                add("case-mismatch", r.lineno, f"в «{p}» есть заглавные буквы; /Admin и /admin — разные пути")

    reported: set = set()
    for tok, rules in merged.items():
        _lint_rule_set(tok, rules, add, reported)

    return f


def _lint_rule_set(tok: str, rules, add, reported: set) -> None:
    active = [r for r in rules if r.pattern]
    # Повторы и конфликты.
    by_key = defaultdict(list)
    for r in active:
        by_key[r.pattern].append(r)
    for pat, rs in by_key.items():
        kinds = Counter(r.kind for r in rs)
        for kind, cnt in kinds.items():
            if cnt > 1:
                dup = [r for r in rs if r.kind == kind][1:]
                for r in dup:
                    if ("dup", r.lineno) not in reported:
                        reported.add(("dup", r.lineno))
                        add("duplicate-rule", r.lineno, f"{kind.capitalize()}: {pat} уже есть в группе «{tok}»")
        if kinds.get("allow") and kinds.get("disallow"):
            d = next(r for r in rs if r.kind == "disallow")
            if ("conf", d.lineno) not in reported:
                reported.add(("conf", d.lineno))
                a = next(r for r in rs if r.kind == "allow")
                add("conflicting-rules", d.lineno, f"Disallow: {pat} не действует — на строке {a.lineno} Allow с тем же шаблоном")

    disallows = [r for r in active if r.kind == "disallow"]
    if not disallows:
        for r in active:
            if r.kind == "allow" and ("red", r.lineno) not in reported:
                reported.add(("red", r.lineno))
                add("redundant-allow", r.lineno, f"Allow: {r.pattern} — в группе «{tok}» нет Disallow, всё и так разрешено")

    # Перекрытые правила (только буквальные шаблоны — анализ точный).
    for r in active:
        if not _is_literal(r.pattern) or ("dup", r.lineno) in reported:
            continue
        for s in active:
            if s is r or s.kind != r.kind or not _is_literal(s.pattern):
                continue
            if len(s.pattern) >= len(r.pattern) or not r.pattern.startswith(s.pattern):
                continue
            blockers = [
                o for o in active
                if o.kind != r.kind and pattern_length(o.pattern) > pattern_length(s.pattern)
                and (not _is_literal(o.pattern) or o.pattern.startswith(s.pattern))
            ]
            if not blockers and ("sh", r.lineno) not in reported:
                reported.add(("sh", r.lineno))
                add("shadowed-rule", r.lineno,
                    f"{r.kind.capitalize()}: {r.pattern} ничего не меняет — его покрывает {s.kind.capitalize()}: {s.pattern} (строка {s.lineno})")
                break

    if tok in MAJOR_BOTS:
        for r in disallows:
            if r.pattern in ("/", "/*") and tok == "*" and ("all", r.lineno) not in reported:
                reported.add(("all", r.lineno))
                allows = [a for a in active if a.kind == "allow"]
                extra = f" (кроме {len(allows)} Allow)" if allows else ""
                add("disallow-all", r.lineno, f"Disallow: {r.pattern} закрывает весь сайт для всех роботов{extra}")
            elif RESOURCE_HINTS.search(r.pattern) and ("res", r.lineno) not in reported:
                reported.add(("res", r.lineno))
                add("blocks-resources", r.lineno, f"Disallow: {r.pattern} похоже закрывает ресурсы (CSS/JS/изображения) для «{tok}»")


def apply_ignores(findings: Iterable[Finding], ignores: dict, disabled: Iterable[str] = ()) -> List[Finding]:
    """Убрать находки, отключённые конфигом или комментарием ``# robots-lens: ignore``."""
    disabled = set(disabled)
    out = []
    for fd in findings:
        if fd.rule in disabled:
            continue
        ids = ignores.get(fd.line)
        if ids and ("*" in ids or fd.rule.upper() in ids):
            continue
        out.append(fd)
    return out
