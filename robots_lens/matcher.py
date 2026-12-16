"""Сопоставление URL с правилами robots.txt (RFC 9309 + поведение Googlebot).

Алгоритм:
1. Выбрать группы для агента: точное совпадение токена (без учёта регистра);
   если нет — «родительский» токен (``googlebot-image`` → ``googlebot``);
   если нет — группа ``*``. Все группы с выбранным токеном объединяются.
2. Среди правил объединённых групп найти все, чей шаблон совпадает
   с началом пути (``*`` — любая последовательность, ``$`` в конце — конец пути).
3. Побеждает самый длинный шаблон; при равной длине побеждает Allow.
4. ``/robots.txt`` всегда разрешён.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from .robots import Group, RobotsFile, Rule

_UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_TOKEN_RE = re.compile(r"[A-Za-z_-]+")
_PCT_RE = re.compile(r"%([0-9A-Fa-f]{2})")


def normalize_path(path: str) -> str:
    """Привести путь или шаблон к каноническому виду для сравнения.

    * не-ASCII символы кодируются в UTF-8 как %XX;
    * %XX для «незарезервированных» символов раскодируются (%7E → ~);
    * остальные %xx приводятся к верхнему регистру (%2f → %2F).
    """
    out = []
    for ch in path:
        if ord(ch) > 127 or ch == " ":
            out.append("".join("%{:02X}".format(b) for b in ch.encode("utf-8")))
        else:
            out.append(ch)
    s = "".join(out)

    def repl(m: "re.Match[str]") -> str:
        c = chr(int(m.group(1), 16))
        return c if c in _UNRESERVED else "%" + m.group(1).upper()

    return _PCT_RE.sub(repl, s)


def url_to_path(url: str) -> str:
    """Из полного URL или пути получить «путь + ?запрос» без фрагмента."""
    url = url.strip()
    if not url:
        return "/"
    if url.startswith("/") and not url.startswith("//"):
        path_q = url.split("#", 1)[0]
    else:
        parts = urlsplit(url if "://" in url or url.startswith("//") else "//" + url)
        path_q = parts.path or "/"
        if parts.query:
            path_q += "?" + parts.query
    if not path_q.startswith("/"):
        path_q = "/" + path_q
    return normalize_path(path_q)


@lru_cache(maxsize=4096)
def compile_pattern(pattern: str) -> "re.Pattern[str]":
    pat = normalize_path(pattern)
    anchored = pat.endswith("$")
    if anchored:
        pat = pat[:-1]
    regex = "".join(".*" if ch == "*" else re.escape(ch) for ch in pat)
    return re.compile(regex + ("$" if anchored else ""), re.S)


def pattern_matches(pattern: str, path: str) -> bool:
    return compile_pattern(pattern).match(path) is not None


def pattern_length(pattern: str) -> int:
    return len(normalize_path(pattern))


def agent_token(value: str) -> str:
    """Продуктовый токен: начало строки из [A-Za-z_-], в нижнем регистре."""
    value = value.strip()
    if value == "*":
        return "*"
    m = _TOKEN_RE.match(value)
    return m.group(0).lower() if m else value.lower()


@dataclass
class Decision:
    url: str
    path: str
    agent: str
    allowed: bool
    rule: Optional[Rule] = None
    group_token: Optional[str] = None  # какой токен группы применён ('*', 'googlebot'…)
    group_lines: List[int] = field(default_factory=list)
    via: str = "exact"  # exact | parent | star | none | robots-txt
    candidates: List[Rule] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        return "allowed" if self.allowed else "blocked"

    def to_dict(self) -> dict:
        return {
            "url": self.url,
            "path": self.path,
            "agent": self.agent,
            "allowed": self.allowed,
            "group": self.group_token,
            "group_lines": self.group_lines,
            "via": self.via,
            "rule": None
            if self.rule is None
            else {"kind": self.rule.kind, "pattern": self.rule.pattern, "line": self.rule.lineno},
            "matched_rules": [
                {"kind": r.kind, "pattern": r.pattern, "line": r.lineno} for r in self.candidates
            ],
        }


class Matcher:
    """Отвечает на вопрос «можно ли агенту X обходить URL Y»."""

    def __init__(self, robots: RobotsFile):
        self.robots = robots
        self._by_token: Dict[str, List[Group]] = {}
        for g in robots.groups:
            for a in g.agents:
                tok = agent_token(a.name)
                if not tok:
                    continue
                lst = self._by_token.setdefault(tok, [])
                if g not in lst:
                    lst.append(g)

    @property
    def tokens(self) -> List[str]:
        return list(self._by_token)

    def select(self, agent: str):
        """Вернуть (токен, группы, способ выбора)."""
        tok = agent_token(agent)
        if tok in self._by_token and tok != "*":
            return tok, self._by_token[tok], "exact"
        parent = tok
        while "-" in parent:
            parent = parent.rsplit("-", 1)[0]
            if parent in self._by_token:
                return parent, self._by_token[parent], "parent"
        if "*" in self._by_token:
            return "*", self._by_token["*"], "star"
        return None, [], "none"

    def rules_for(self, agent: str) -> List[Rule]:
        _, groups, _ = self.select(agent)
        rules: List[Rule] = []
        for g in groups:
            rules.extend(g.rules)
        return rules

    def check(self, url: str, agent: str = "*") -> Decision:
        path = url_to_path(url)
        tok, groups, via = self.select(agent)
        lines = [g.start_line for g in groups]
        if path == "/robots.txt" or path.startswith("/robots.txt?"):
            return Decision(url, path, agent, True, None, tok, lines, "robots-txt")
        matched: List[Rule] = []
        for g in groups:
            for r in g.rules:
                if r.pattern and pattern_matches(r.pattern, path):
                    matched.append(r)
        if not matched:
            return Decision(url, path, agent, True, None, tok, lines, via, [])
        best = max(matched, key=lambda r: (pattern_length(r.pattern), r.is_allow))
        return Decision(url, path, agent, best.is_allow, best, tok, lines, via, matched)

    def allowed(self, url: str, agent: str = "*") -> bool:
        return self.check(url, agent).allowed
