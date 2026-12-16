"""Текстовые форматы отчётов: text, JSON, Markdown, GitHub-аннотации."""

from __future__ import annotations

import json
from typing import List, Optional

from . import __version__
from .findings import RULES, Finding

ICONS = {"error": "✖", "warning": "▲", "info": "●"}
_COLORS = {"error": "\033[31m", "warning": "\033[33m", "info": "\033[36m"}
_RESET = "\033[0m"


def _counts(findings: List[Finding]) -> dict:
    c = {"error": 0, "warning": 0, "info": 0}
    for f in findings:
        c[f.severity] = c.get(f.severity, 0) + 1
    return c


def _loc(f: Finding) -> str:
    return f"{f.file}:{f.line}" if f.line else f.file


def format_text(findings: List[Finding], color: bool = False, title: str = "") -> str:
    lines = []
    if title:
        lines.append(title)
    for f in findings:
        icon = ICONS.get(f.severity, "?")
        sev = f.severity
        if color:
            icon = _COLORS[sev] + icon + _RESET
        lines.append(f"{icon} {_loc(f)}  {sev:<7} {f.rule:<22} {f.message}")
    c = _counts(findings)
    if not findings:
        lines.append("✔ замечаний нет")
    lines.append(f"Итого: ошибок {c['error']}, предупреждений {c['warning']}, советов {c['info']}")
    return "\n".join(lines) + "\n"


def format_json(findings: List[Finding], extra: Optional[dict] = None) -> str:
    doc = {
        "tool": "robots-lens",
        "version": __version__,
        "summary": _counts(findings),
        "findings": [f.to_dict() for f in findings],
    }
    if extra:
        doc.update(extra)
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def _md_escape(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def format_markdown(findings: List[Finding], title: str = "robots-lens") -> str:
    c = _counts(findings)
    out = [f"## {title}", "",
           f"**Ошибок:** {c['error']} · **Предупреждений:** {c['warning']} · **Советов:** {c['info']}", ""]
    if not findings:
        out.append("✅ Замечаний нет.")
        return "\n".join(out) + "\n"
    out += ["| | Файл | Правило | Сообщение |", "|---|---|---|---|"]
    emoji = {"error": "🔴", "warning": "🟡", "info": "🔵"}
    for f in findings:
        out.append(f"| {emoji[f.severity]} | `{_loc(f)}` | `{f.rule}` | {_md_escape(f.message)} |")
    return "\n".join(out) + "\n"


def format_github(findings: List[Finding]) -> str:
    """Аннотации GitHub Actions: ::error file=…,line=…,title=…::сообщение."""
    level = {"error": "error", "warning": "warning", "info": "notice"}

    def esc(s: str) -> str:
        return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")

    def esc_prop(s: str) -> str:
        return esc(s).replace(":", "%3A").replace(",", "%2C")

    lines = []
    for f in findings:
        props = [f"file={esc_prop(f.file)}"]
        if f.line:
            props.append(f"line={f.line}")
        props.append(f"title={esc_prop('robots-lens ' + f.rule)}")
        lines.append(f"::{level[f.severity]} {','.join(props)}::{esc(f.message)}")
    return "\n".join(lines) + ("\n" if lines else "")


def format_rules() -> str:
    out = []
    for scope, name in (("robots", "robots.txt"), ("sitemap", "sitemap")):
        out.append(f"# {name}")
        for r in RULES.values():
            if r.scope == scope:
                out.append(f"  {r.id:<24} {r.severity:<8} {r.title}")
        out.append("")
    return "\n".join(out)


def explain_rule(rule_id: str) -> Optional[str]:
    r = RULES.get(rule_id)
    if not r:
        return None
    return f"{r.id} ({r.severity}, {r.scope})\n{r.title}\n\n{r.help}\n"
