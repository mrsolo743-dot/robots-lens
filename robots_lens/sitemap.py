"""Разбор и проверка карт сайта: urlset, sitemapindex, текстовые, .gz."""

from __future__ import annotations

import gzip
import zlib
import re
import xml.parsers.expat
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from urllib.parse import urlsplit

from .findings import Finding

SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
MAX_URLS = 50_000
MAX_BYTES = 50 * 1024 * 1024
MAX_LOC = 2048
CHANGEFREQ = {"always", "hourly", "daily", "weekly", "monthly", "yearly", "never"}

_W3C_RE = re.compile(
    r"^(?P<y>\d{4})(?:-(?P<m>\d{2})(?:-(?P<d>\d{2})"
    r"(?:T(?P<H>\d{2}):(?P<M>\d{2})(?::(?P<S>\d{2})(?:\.(?P<f>\d+))?)?(?P<tz>Z|[+-]\d{2}:\d{2}))?)?)?$"
)
_BAD_URL_CHARS = re.compile(r"[\s<>\"{}|\\^`]")


@dataclass
class Entry:
    loc: Optional[str]
    line: int
    lastmod: Optional[str] = None
    changefreq: Optional[str] = None
    priority: Optional[str] = None


@dataclass
class Sitemap:
    path: str
    kind: str  # urlset | sitemapindex | text | invalid
    entries: List[Entry] = field(default_factory=list)
    findings: List[Finding] = field(default_factory=list)
    namespace: Optional[str] = None
    size_bytes: int = 0
    children: List["Sitemap"] = field(default_factory=list)

    @property
    def urls(self) -> List[str]:
        return [e.loc for e in self.entries if e.loc]


class _ForbiddenDTD(Exception):
    pass


def parse_w3c_datetime(value: str) -> Optional[datetime]:
    """Разобрать W3C Datetime; None — если формат неверный."""
    m = _W3C_RE.match(value.strip())
    if not m:
        return None
    g = m.groupdict()
    if g["H"] is not None and g["tz"] is None:
        return None
    try:
        y = int(g["y"])
        mo = int(g["m"] or 1)
        d = int(g["d"] or 1)
        hh = int(g["H"] or 0)
        mm = int(g["M"] or 0)
        ss = int(g["S"] or 0)
        frac = int((g["f"] or "0")[:6].ljust(6, "0"))
        tz = timezone.utc
        if g["tz"] and g["tz"] != "Z":
            sign = 1 if g["tz"][0] == "+" else -1
            th, tm = int(g["tz"][1:3]), int(g["tz"][4:6])
            if th > 23 or tm > 59:
                return None
            tz = timezone(sign * timedelta(hours=th, minutes=tm))
        return datetime(y, mo, d, hh, mm, ss, frac, tzinfo=tz)
    except ValueError:
        return None


def _read_bytes(data: bytes) -> bytes:
    if data[:2] == b"\x1f\x8b":
        return gzip.decompress(data)
    return data


def parse_sitemap(data: bytes, path: str = "sitemap.xml") -> Sitemap:
    """Разобрать карту сайта. DTD запрещены (защита от XXE/«миллиарда смехов»)."""
    try:
        data = _read_bytes(data)
    except (OSError, EOFError, zlib.error) as exc:
        sm = Sitemap(path, "invalid")
        sm.findings.append(Finding("xml-error", f"не удалось распаковать gzip: {exc}", path, 0))
        return sm
    size = len(data)
    head = data.lstrip()[:100]
    if not head.startswith(b"<"):
        return _parse_text_sitemap(data, path, size)

    sm = Sitemap(path, "invalid", size_bytes=size)
    stack: List[str] = []
    current: dict = {}
    text_buf: List[str] = []
    state = {"root": None}

    parser = xml.parsers.expat.ParserCreate(namespace_separator=" ")

    def start(name, attrs):
        ns, _, local = name.rpartition(" ")
        if not stack:
            state["root"] = local
            sm.namespace = ns or None
        stack.append(local)
        text_buf.clear()
        if len(stack) == 2 and local in ("url", "sitemap"):
            current.clear()
            current["line"] = parser.CurrentLineNumber
            current["tag"] = local

    def end(name):
        local = stack.pop()
        txt = "".join(text_buf).strip()
        text_buf.clear()
        if len(stack) == 2 and current:
            if local in ("loc", "lastmod", "changefreq", "priority"):
                current[local] = txt
                current.setdefault(local + "_line", parser.CurrentLineNumber)
        if len(stack) == 1 and local in ("url", "sitemap") and current:
            sm.entries.append(
                Entry(current.get("loc"), current.get("loc_line", current["line"]),
                      current.get("lastmod"), current.get("changefreq"), current.get("priority"))
            )
            current.clear()

    def chars(data_):
        text_buf.append(data_)

    def doctype(*_a):
        raise _ForbiddenDTD()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    parser.StartDoctypeDeclHandler = doctype
    parser.EntityDeclHandler = doctype
    try:
        parser.Parse(data, True)
    except _ForbiddenDTD:
        sm.findings.append(Finding("xml-error", "DTD/объявления сущностей запрещены", path, parser.CurrentLineNumber))
        return sm
    except xml.parsers.expat.ExpatError as exc:
        sm.findings.append(Finding("xml-error", f"ошибка XML: {xml.parsers.expat.ErrorString(exc.code)}", path, exc.lineno))
        return sm

    root = state["root"]
    if root in ("urlset", "sitemapindex"):
        sm.kind = root
        if sm.namespace != SITEMAP_NS:
            sm.findings.append(Finding("wrong-namespace", f"пространство имён «{sm.namespace or 'нет'}», ожидается {SITEMAP_NS}", path, 1))
    else:
        sm.findings.append(Finding("unknown-root", f"корневой элемент <{root}>, ожидается <urlset> или <sitemapindex>", path, 1))
    return sm


def _parse_text_sitemap(data: bytes, path: str, size: int) -> Sitemap:
    sm = Sitemap(path, "text", size_bytes=size)
    text = data.decode("utf-8", errors="replace").lstrip("﻿")
    for i, line in enumerate(text.splitlines(), start=1):
        if line.strip():
            sm.entries.append(Entry(line.strip(), i))
    return sm


def load_sitemap(path: str) -> Sitemap:
    with open(path, "rb") as fh:
        return parse_sitemap(fh.read(), path)


def validate_sitemap(sm: Sitemap, base_url: Optional[str] = None, now: Optional[datetime] = None) -> List[Finding]:
    """Проверить записи карты сайта. Возвращает находки (включая ошибки разбора)."""
    out: List[Finding] = list(sm.findings)
    if sm.kind == "invalid":
        return out
    path = sm.path
    now = now or datetime.now(timezone.utc)
    base = urlsplit(base_url) if base_url else None

    if not sm.entries:
        out.append(Finding("empty-sitemap", "в карте сайта нет записей", path, 1))
    if sm.size_bytes > MAX_BYTES:
        out.append(Finding("file-too-big", f"размер {sm.size_bytes} байт > 50 МБ", path, 0))
    if len(sm.entries) > MAX_URLS:
        out.append(Finding("too-many-urls", f"{len(sm.entries)} записей > {MAX_URLS}", path, 0))

    seen = {}
    schemes = set()
    for e in sm.entries:
        if not e.loc:
            out.append(Finding("loc-missing", "запись без <loc>", path, e.line))
            continue
        loc = e.loc
        parts = urlsplit(loc)
        if not parts.scheme or not parts.netloc:
            out.append(Finding("loc-not-absolute", f"«{loc}» — не абсолютный URL", path, e.line))
        else:
            schemes.add(parts.scheme.lower())
            if base and base.netloc and parts.netloc.lower() != base.netloc.lower():
                out.append(Finding("loc-other-host", f"{loc}: хост {parts.netloc}, ожидается {base.netloc}", path, e.line))
        if len(loc) > MAX_LOC:
            out.append(Finding("loc-too-long", f"длина URL {len(loc)} > {MAX_LOC}", path, e.line))
        if _BAD_URL_CHARS.search(loc) or any(ord(c) > 127 for c in loc):
            out.append(Finding("loc-not-escaped", f"«{loc[:120]}» содержит неэкранированные символы", path, e.line))
        if loc in seen:
            out.append(Finding("duplicate-loc", f"{loc} уже был на строке {seen[loc]}", path, e.line))
        else:
            seen[loc] = e.line
        if e.lastmod is not None:
            dt = parse_w3c_datetime(e.lastmod)
            if dt is None:
                out.append(Finding("lastmod-invalid", f"<lastmod>{e.lastmod}</lastmod> — не W3C Datetime", path, e.line))
            elif dt > now + timedelta(days=1):
                out.append(Finding("lastmod-future", f"<lastmod>{e.lastmod}</lastmod> позже текущей даты", path, e.line))
        if e.changefreq is not None and e.changefreq.strip().lower() not in CHANGEFREQ:
            out.append(Finding("changefreq-invalid", f"<changefreq>{e.changefreq}</changefreq>", path, e.line))
        if e.priority is not None:
            try:
                pv = float(e.priority)
                if not 0.0 <= pv <= 1.0:
                    raise ValueError
            except ValueError:
                out.append(Finding("priority-invalid", f"<priority>{e.priority}</priority> — вне диапазона 0.0–1.0", path, e.line))
    if len(schemes) > 1:
        out.append(Finding("mixed-scheme", "в карте есть и http-, и https-адреса", path, 0))
    return out
