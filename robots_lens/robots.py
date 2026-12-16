"""Парсер robots.txt по RFC 9309 с сохранением номеров строк.

Парсер терпимый: он никогда не падает на «плохом» файле, а разбирает всё,
что можно, и складывает замечания (``ParseNote``) для линтера.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

# Google обрабатывает только первые 500 КиБ файла.
MAX_ROBOTS_BYTES = 500 * 1024

KNOWN_GROUP_KEYS = {"user-agent", "allow", "disallow"}
KNOWN_OTHER_KEYS = {"sitemap", "crawl-delay", "host", "clean-param", "request-rate", "visit-time"}
UNSUPPORTED_KEYS = {"noindex", "nofollow", "noarchive"}

# Ключи, у которых опечатки встречаются чаще всего.
TYPO_TARGETS = ["user-agent", "allow", "disallow", "sitemap", "crawl-delay"]

_IGNORE_RE = re.compile(r"robots-lens\s*:\s*(?:ignore|disable)\b\s*([A-Za-z0-9_,\s-]*)", re.I)


@dataclass
class Line:
    """Одна значимая (не пустая и не только комментарий) строка файла."""

    lineno: int
    raw: str
    key: str  # в нижнем регистре, '' если двоеточия нет
    value: str
    has_colon: bool
    comment: str = ""


@dataclass
class Rule:
    kind: str  # 'allow' | 'disallow'
    pattern: str
    lineno: int

    @property
    def is_allow(self) -> bool:
        return self.kind == "allow"


@dataclass
class Agent:
    name: str  # как записано в файле
    lineno: int

    @property
    def token(self) -> str:
        return self.name.strip().lower()


@dataclass
class Group:
    agents: List[Agent] = field(default_factory=list)
    rules: List[Rule] = field(default_factory=list)
    crawl_delays: List[Tuple[str, int]] = field(default_factory=list)
    other: List[Line] = field(default_factory=list)

    @property
    def start_line(self) -> int:
        return self.agents[0].lineno if self.agents else 0

    @property
    def tokens(self) -> List[str]:
        return [a.token for a in self.agents]


@dataclass
class ParseNote:
    """Замечание парсера: обрабатывается линтером как находка."""

    code: str
    lineno: int
    message: str
    extra: dict = field(default_factory=dict)


@dataclass
class RobotsFile:
    text: str
    groups: List[Group] = field(default_factory=list)
    sitemaps: List[Tuple[str, int]] = field(default_factory=list)
    lines: List[Line] = field(default_factory=list)
    notes: List[ParseNote] = field(default_factory=list)
    ignores: dict = field(default_factory=dict)  # lineno -> set(ids) | {'*'}
    size_bytes: int = 0
    had_bom: bool = False
    truncated: bool = False
    path: str = "robots.txt"

    @property
    def all_lines(self) -> List[str]:
        return split_lines(self.text)


_NL_RE = re.compile(r"\r\n|\r|\n")


def split_lines(text: str) -> List[str]:
    """Разбить на строки только по CR/LF/CRLF (как браузерный порт в HTML-отчёте)."""
    return _NL_RE.split(text)


def _split_comment(raw: str) -> Tuple[str, str]:
    idx = raw.find("#")
    if idx == -1:
        return raw, ""
    return raw[:idx], raw[idx + 1 :]


def _parse_ignore(comment: str):
    m = _IGNORE_RE.search(comment)
    if not m:
        return None
    ids = {p.strip().upper() for p in re.split(r"[,\s]+", m.group(1)) if p.strip()}
    return ids or {"*"}


def decode_robots(data: bytes) -> Tuple[str, bool, bool, List[ParseNote]]:
    """Декодировать байты как UTF-8 (с заменой) и обрезать по лимиту Google."""
    notes: List[ParseNote] = []
    bom = data.startswith(b"\xef\xbb\xbf")
    if bom:
        data = data[3:]
    truncated = len(data) > MAX_ROBOTS_BYTES
    if truncated:
        data = data[:MAX_ROBOTS_BYTES]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        text = data.decode("utf-8", errors="replace")
        line = data[: exc.start].count(b"\n") + 1
        notes.append(ParseNote("invalid-utf8", line, "файл не в UTF-8: недопустимые байты заменены на U+FFFD"))
    return text, bom, truncated, notes


def parse_robots(source, path: str = "robots.txt") -> RobotsFile:
    """Разобрать robots.txt. ``source`` — str или bytes."""
    notes: List[ParseNote] = []
    if isinstance(source, bytes):
        size = len(source)
        text, bom, truncated, notes = decode_robots(source)
    else:
        bom = source.startswith("﻿")
        text = source[1:] if bom else source
        size = len(text.encode("utf-8"))
        truncated = size > MAX_ROBOTS_BYTES
        if truncated:
            text = text.encode("utf-8")[:MAX_ROBOTS_BYTES].decode("utf-8", errors="ignore")

    rf = RobotsFile(text=text, size_bytes=size, had_bom=bom, truncated=truncated, path=path)
    rf.notes.extend(notes)

    current: Optional[Group] = None
    in_agents = False  # последняя значимая строка группы была user-agent

    for lineno, raw in enumerate(split_lines(text), start=1):
        body, comment = _split_comment(raw)
        ign = _parse_ignore(comment) if comment else None
        if ign:
            rf.ignores[lineno] = ign
        stripped = body.strip()
        if not stripped:
            continue
        if ":" in stripped:
            key, value = stripped.split(":", 1)
            line = Line(lineno, raw, key.strip().lower(), value.strip(), True, comment)
        else:
            line = Line(lineno, raw, "", stripped, False, comment)
        rf.lines.append(line)

        if not line.has_colon:
            rf.notes.append(ParseNote("missing-colon", lineno, f"строка без двоеточия: «{stripped}»"))
            continue

        key, value = line.key, line.value
        if key == "user-agent":
            if current is None or not in_agents:
                current = Group()
                rf.groups.append(current)
            current.agents.append(Agent(value, lineno))
            in_agents = True
            if not value:
                rf.notes.append(ParseNote("empty-user-agent", lineno, "пустое значение User-agent"))
            continue

        if key in ("allow", "disallow"):
            if current is None:
                rf.notes.append(
                    ParseNote("rule-outside-group", lineno, f"{key.capitalize()} до первой строки User-agent — правило игнорируется")
                )
                continue
            in_agents = False
            current.rules.append(Rule(key, value, lineno))
            continue

        if key == "sitemap":
            # Sitemap не относится к группам и не завершает их (RFC 9309, 2.3.5).
            rf.sitemaps.append((value, lineno))
            continue

        if key == "crawl-delay":
            if current is None:
                rf.notes.append(ParseNote("rule-outside-group", lineno, "Crawl-delay до первой строки User-agent"))
                continue
            in_agents = False
            current.crawl_delays.append((value, lineno))
            continue

        # Прочие ключи: известные нестандартные, неподдерживаемые или неизвестные.
        if current is not None:
            in_agents = False
            current.other.append(line)
        if key in UNSUPPORTED_KEYS:
            rf.notes.append(ParseNote("unsupported-directive", lineno, f"директива {key} в robots.txt не поддерживается", {"key": key}))
        elif key in KNOWN_OTHER_KEYS:
            rf.notes.append(ParseNote("nonstandard-directive", lineno, f"нестандартная директива {key}", {"key": key}))
        else:
            rf.notes.append(ParseNote("unknown-directive", lineno, f"неизвестная директива «{key}»", {"key": key}))

    return rf


def load_robots(path: str) -> RobotsFile:
    with open(path, "rb") as fh:
        data = fh.read()
    return parse_robots(data, path=path)
