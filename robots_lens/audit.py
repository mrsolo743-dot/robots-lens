"""Полный аудит сайта: robots.txt + карты сайта + перекрёстная проверка."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from .findings import Finding, sort_findings
from .lint import apply_ignores, lint_robots
from .matcher import Matcher
from .robots import RobotsFile, load_robots, parse_robots
from .sitemap import Sitemap, load_sitemap, validate_sitemap

CONFIG_NAME = ".robots-lens.json"
DEFAULT_AGENTS = ["*", "Googlebot"]


@dataclass
class Config:
    disable: List[str] = field(default_factory=list)
    severity: Dict[str, str] = field(default_factory=dict)
    agents: List[str] = field(default_factory=lambda: list(DEFAULT_AGENTS))
    base_url: Optional[str] = None
    must_allow: List[str] = field(default_factory=list)
    must_block: List[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Optional[str]) -> "Config":
        if not path or not os.path.exists(path):
            return cls()
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            raise ValueError(f"{path}: ожидается JSON-объект")
        known = {"disable", "severity", "agents", "base_url", "must_allow", "must_block"}
        unknown = set(raw) - known
        if unknown:
            raise ValueError(f"{path}: неизвестные ключи {sorted(unknown)}")
        cfg = cls()
        cfg.disable = list(raw.get("disable", []))
        cfg.severity = dict(raw.get("severity", {}))
        for k, v in cfg.severity.items():
            if v not in ("error", "warning", "info"):
                raise ValueError(f"{path}: severity.{k} = {v!r}, допустимо error/warning/info")
        cfg.agents = list(raw.get("agents", DEFAULT_AGENTS)) or list(DEFAULT_AGENTS)
        cfg.base_url = raw.get("base_url")
        cfg.must_allow = list(raw.get("must_allow", []))
        cfg.must_block = list(raw.get("must_block", []))
        return cfg

    def finalize(self, findings: List[Finding]) -> List[Finding]:
        out = [f for f in findings if f.rule not in set(self.disable)]
        for f in out:
            if f.rule in self.severity:
                f.severity = self.severity[f.rule]
        return out


@dataclass
class UrlStatus:
    url: str
    sitemap: str
    line: int
    decisions: Dict[str, dict]

    @property
    def blocked_for(self) -> List[str]:
        return [a for a, d in self.decisions.items() if not d["allowed"]]


@dataclass
class AuditResult:
    robots: Optional[RobotsFile]
    sitemaps: List[Sitemap]
    findings: List[Finding]
    agents: List[str]
    base_url: Optional[str]
    urls: List[UrlStatus] = field(default_factory=list)
    expectations: List[dict] = field(default_factory=list)

    def counts(self) -> Dict[str, int]:
        c = {"error": 0, "warning": 0, "info": 0}
        for f in self.findings:
            c[f.severity] = c.get(f.severity, 0) + 1
        return c


def lint_robots_file(rf: RobotsFile, cfg: Optional[Config] = None) -> List[Finding]:
    cfg = cfg or Config()
    found = apply_ignores(lint_robots(rf), rf.ignores)
    return sort_findings(cfg.finalize(found))


def check_expectations(m: Matcher, cfg: Config, path: str) -> (List[dict], List[Finding]):
    """Проверить must_allow / must_block из конфига."""
    exp, findings = [], []
    for want, urls in (("allow", cfg.must_allow), ("block", cfg.must_block)):
        for url in urls:
            for agent in cfg.agents:
                d = m.check(url, agent)
                ok = d.allowed == (want == "allow")
                exp.append({"url": url, "agent": agent, "expect": want, "ok": ok, "decision": d.to_dict()})
                if not ok:
                    why = f"правило «{d.rule.kind.capitalize()}: {d.rule.pattern}» (строка {d.rule.lineno})" if d.rule else "ни одно правило не совпало"
                    findings.append(Finding(
                        "expectation-failed",
                        f"{url} для {agent}: ожидалось {'разрешено' if want == 'allow' else 'запрещено'}, а {'разрешено' if d.allowed else 'запрещено'} — {why}",
                        path, d.rule.lineno if d.rule else 0, severity="error",
                    ))
    return exp, findings


def _local_path_for(url: str, site_root: str) -> str:
    parts = urlsplit(url)
    rel = parts.path.lstrip("/") if parts.scheme else url.lstrip("/")
    return os.path.join(site_root, *rel.split("/"))


def audit_site(site_root: str, cfg: Optional[Config] = None, base_url: Optional[str] = None,
               now: Optional[datetime] = None, robots_path: Optional[str] = None,
               sitemap_paths: Optional[List[str]] = None) -> AuditResult:
    """Аудит папки сайта: site_root/robots.txt и карты, указанные в нём (или sitemap.xml)."""
    cfg = cfg or Config()
    findings: List[Finding] = []
    robots_path = robots_path or os.path.join(site_root, "robots.txt")
    rf: Optional[RobotsFile] = None
    if os.path.exists(robots_path):
        rf = load_robots(robots_path)
        rf.path = os.path.relpath(robots_path, site_root) if site_root else robots_path
        findings.extend(apply_ignores(lint_robots(rf), rf.ignores))
    else:
        rf = parse_robots("", path="robots.txt")
        findings.append(Finding("robots-not-found", "файл robots.txt не найден", "robots.txt", 0))

    base_url = base_url or cfg.base_url
    if not base_url:
        for url, _ in rf.sitemaps:
            p = urlsplit(url)
            if p.scheme and p.netloc:
                base_url = f"{p.scheme}://{p.netloc}"
                break

    # Какие карты читать.
    targets: List[tuple] = []  # (путь, URL или None)
    if sitemap_paths:
        targets = [(p, None) for p in sitemap_paths]
    else:
        for url, _line in rf.sitemaps:
            targets.append((_local_path_for(url, site_root), url))
        default = os.path.join(site_root, "sitemap.xml")
        if not targets and os.path.exists(default):
            targets.append((default, None))
            if rf.groups or rf.sitemaps or os.path.exists(robots_path):
                findings.append(Finding("not-in-robots", "sitemap.xml есть, но не указан в robots.txt", rf.path, 0))

    sitemaps: List[Sitemap] = []
    seen_paths = set()

    def rel(p: str) -> str:
        try:
            return os.path.relpath(p, site_root)
        except ValueError:
            return p

    def load(p: str, url: Optional[str], parent: Optional[Sitemap], depth: int) -> None:
        if p in seen_paths:
            return
        seen_paths.add(p)
        if not os.path.exists(p):
            src = parent.path if parent else rf.path
            findings.append(Finding("sitemap-not-found", f"{url or p}: файл {rel(p)} не найден", src, 0))
            return
        sm = load_sitemap(p)
        sm.path = rel(p)
        sitemaps.append(sm)
        findings.extend(validate_sitemap(sm, base_url, now))
        if sm.kind == "sitemapindex":
            if depth > 0:
                findings.append(Finding("nested-index", "sitemapindex ссылается на другой индекс", sm.path, 0))
                return
            for e in sm.entries:
                if e.loc:
                    load(_local_path_for(e.loc, site_root), e.loc, sm, depth + 1)

    for p, url in targets:
        load(p, url, None, 0)

    # Перекрёстная проверка: URL из карт против robots.txt.
    m = Matcher(rf)
    agents = cfg.agents
    statuses: List[UrlStatus] = []
    for sm in sitemaps:
        if sm.kind == "sitemapindex":
            continue
        for e in sm.entries:
            if not e.loc:
                continue
            decisions = {a: m.check(e.loc, a).to_dict() for a in agents}
            st = UrlStatus(e.loc, sm.path, e.line, decisions)
            statuses.append(st)
            if st.blocked_for:
                d = decisions[st.blocked_for[0]]
                r = d["rule"]
                why = f"{r['kind'].capitalize()}: {r['pattern']} (robots.txt:{r['line']})" if r else ""
                findings.append(Finding("blocked-by-robots", f"{e.loc} закрыт для {', '.join(st.blocked_for)} — {why}", sm.path, e.line))

    expectations, exp_findings = check_expectations(m, cfg, rf.path)
    findings.extend(exp_findings)

    return AuditResult(rf, sitemaps, sort_findings(cfg.finalize(findings)), agents, base_url, statuses, expectations)


def diff_robots(old: RobotsFile, new: RobotsFile, urls: List[str], agents: List[str]) -> List[dict]:
    """Сравнить доступность URL в двух версиях robots.txt."""
    mo, mn = Matcher(old), Matcher(new)
    changes = []
    for url in urls:
        for a in agents:
            do, dn = mo.check(url, a), mn.check(url, a)
            if do.allowed != dn.allowed:
                changes.append({
                    "url": url, "agent": a,
                    "before": do.verdict, "after": dn.verdict,
                    "old_rule": do.to_dict()["rule"], "new_rule": dn.to_dict()["rule"],
                })
    return changes


__all__ = ["Config", "AuditResult", "audit_site", "lint_robots_file", "diff_robots", "parse_robots"]
