"""Автономный интерактивный HTML-отчёт (один файл, без внешних ресурсов)."""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from typing import List, Optional

from . import __version__
from .findings import RULES, Finding

COMMON_AGENTS = ["*", "Googlebot", "Googlebot-Image", "Bingbot", "Yandex", "DuckDuckBot", "GPTBot", "CCBot"]


def _payload(robots_text: str, robots_path: str, findings: List[Finding], agents: List[str],
             urls: Optional[list], base_url: Optional[str], sitemaps: Optional[list]) -> dict:
    used_rules = {f.rule for f in findings}
    return {
        "version": __version__,
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "robotsPath": robots_path,
        "robots": robots_text,
        "baseUrl": base_url or "",
        "agents": agents,
        "commonAgents": COMMON_AGENTS,
        "findings": [f.to_dict() for f in findings],
        "rules": {r: {"title": RULES[r].title, "help": RULES[r].help} for r in used_rules if r in RULES},
        "urls": urls or [],
        "sitemaps": sitemaps or [],
    }


def render_html(robots_text: str, findings: List[Finding], agents: List[str], robots_path: str = "robots.txt",
                urls: Optional[list] = None, base_url: Optional[str] = None,
                sitemaps: Optional[list] = None, title: str = "robots-lens") -> str:
    data = _payload(robots_text, robots_path, findings, agents, urls, base_url, sitemaps)
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")
    return (TEMPLATE.replace("__TITLE__", html.escape(title))
            .replace("__DATA__", blob)
            .replace("__MATCHER_JS__", MATCHER_JS))


# JS-порт robots_lens.robots + robots_lens.matcher. Поведение сверяется с Python
# в tests/test_html_parity.py.
MATCHER_JS = r"""
const RobotsLens = (() => {
  const UNRESERVED = /[A-Za-z0-9\-._~]/;
  function utf8pct(ch) {
    return Array.from(new TextEncoder().encode(ch)).map(b => '%' + b.toString(16).toUpperCase().padStart(2, '0')).join('');
  }
  function normalizePath(p) {
    let s = '';
    for (const ch of p) s += (ch.codePointAt(0) > 127 || ch === ' ') ? utf8pct(ch) : ch;
    return s.replace(/%([0-9A-Fa-f]{2})/g, (m, h) => {
      const c = String.fromCharCode(parseInt(h, 16));
      return UNRESERVED.test(c) ? c : '%' + h.toUpperCase();
    });
  }
  function urlToPath(url) {
    url = url.trim();
    if (!url) return '/';
    let pq;
    if (url.startsWith('/') && !url.startsWith('//')) {
      pq = url.split('#')[0];
    } else {
      let rest = url.includes('://') ? url.slice(url.indexOf('://') + 3) : url.replace(/^\/\//, '');
      rest = rest.split('#')[0];
      const q = rest.indexOf('?'), sl = rest.indexOf('/');
      let start = sl;
      if (q !== -1 && (sl === -1 || q < sl)) start = -1;
      let path = start === -1 ? '/' : rest.slice(start).split('?')[0];
      const query = q === -1 ? '' : rest.slice(q + 1);
      pq = (path || '/') + (query ? '?' + query : '');
    }
    if (!pq.startsWith('/')) pq = '/' + pq;
    return normalizePath(pq);
  }
  const cache = new Map();
  function compile(pattern) {
    if (cache.has(pattern)) return cache.get(pattern);
    let pat = normalizePath(pattern);
    const anchored = pat.endsWith('$');
    if (anchored) pat = pat.slice(0, -1);
    const rx = new RegExp('^' + Array.from(pat).map(c => c === '*' ? '[\\s\\S]*' : c.replace(/[.*+?^${}()|[\]\\\/]/g, '\\$&')).join('') + (anchored ? '$' : ''));
    cache.set(pattern, rx);
    return rx;
  }
  function agentToken(v) {
    v = v.trim();
    if (v === '*') return '*';
    const m = /^[A-Za-z_-]+/.exec(v);
    return m ? m[0].toLowerCase() : v.toLowerCase();
  }
  function parse(text) {
    if (text.charCodeAt(0) === 0xFEFF) text = text.slice(1);
    const groups = [];
    let cur = null, inAgents = false;
    text.split(/\r\n|\r|\n/).forEach((raw, i) => {
      const lineno = i + 1;
      const hash = raw.indexOf('#');
      const body = (hash === -1 ? raw : raw.slice(0, hash)).trim();
      if (!body || body.indexOf(':') === -1) return;
      const key = body.slice(0, body.indexOf(':')).trim().toLowerCase();
      const value = body.slice(body.indexOf(':') + 1).trim();
      if (key === 'user-agent') {
        if (!cur || !inAgents) { cur = {agents: [], rules: [], start: lineno}; groups.push(cur); }
        cur.agents.push(value); inAgents = true;
      } else if (key === 'allow' || key === 'disallow') {
        if (!cur) return;
        inAgents = false; cur.rules.push({kind: key, pattern: value, line: lineno});
      } else if (key === 'sitemap') {
        // не влияет на группы
      } else if (cur) {
        inAgents = false;
      }
    });
    const byToken = new Map();
    for (const g of groups) for (const a of g.agents) {
      const t = agentToken(a);
      if (!t) continue;
      if (!byToken.has(t)) byToken.set(t, []);
      if (!byToken.get(t).includes(g)) byToken.get(t).push(g);
    }
    return {groups, byToken};
  }
  function select(robots, agent) {
    const tok = agentToken(agent);
    if (tok !== '*' && robots.byToken.has(tok)) return [tok, robots.byToken.get(tok), 'exact'];
    let parent = tok;
    while (parent.includes('-')) {
      parent = parent.slice(0, parent.lastIndexOf('-'));
      if (robots.byToken.has(parent)) return [parent, robots.byToken.get(parent), 'parent'];
    }
    if (robots.byToken.has('*')) return ['*', robots.byToken.get('*'), 'star'];
    return [null, [], 'none'];
  }
  function check(robots, url, agent) {
    if (typeof robots === 'string') robots = parse(robots);
    const path = urlToPath(url);
    const [tok, groups, via] = select(robots, agent);
    if (path === '/robots.txt' || path.startsWith('/robots.txt?'))
      return {url, path, agent, allowed: true, rule: null, group: tok, via: 'robots-txt'};
    let best = null, bestLen = -1;
    for (const g of groups) for (const r of g.rules) {
      if (!r.pattern || !compile(r.pattern).test(path)) continue;
      const len = normalizePath(r.pattern).length;
      if (len > bestLen || (len === bestLen && r.kind === 'allow' && best.kind !== 'allow')) { best = r; bestLen = len; }
    }
    return {url, path, agent, allowed: best ? best.kind === 'allow' : true, rule: best, group: tok, via};
  }
  return {normalizePath, urlToPath, agentToken, parse, select, check};
})();
"""

TEMPLATE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#f7f7f5;--panel:#fff;--ink:#1d1f23;--muted:#6b7079;--line:#e4e4df;--accent:#2f6f5e;
--err:#c0392b;--warn:#b7791f;--info:#2b6cb0;--ok:#2f855a;--hl:#fff6d6;--code:#f1f1ec;}
@media (prefers-color-scheme:dark){:root{--bg:#15171a;--panel:#1d2024;--ink:#e7e7e3;--muted:#9aa0a8;--line:#2d3136;
--accent:#6fc2a8;--err:#ff7a6b;--warn:#f0b54a;--info:#7cb2f0;--ok:#6fcf97;--hl:#3a3420;--code:#24282d;}}
*{box-sizing:border-box}
body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{padding:28px 32px 8px;max-width:1180px;margin:0 auto}
h1{margin:0;font-size:24px;letter-spacing:-.01em}
h1 small{font-weight:400;color:var(--muted);font-size:14px;margin-left:8px}
.meta{color:var(--muted);font-size:13px;margin-top:4px}
main{max-width:1180px;margin:0 auto;padding:8px 32px 48px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:16px 0 20px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card b{display:block;font-size:26px;font-variant-numeric:tabular-nums}
.card span{color:var(--muted);font-size:13px}
.card.err b{color:var(--err)}.card.warn b{color:var(--warn)}.card.info b{color:var(--info)}.card.ok b{color:var(--ok)}
nav.tabs{display:flex;gap:4px;border-bottom:1px solid var(--line);margin-bottom:16px;flex-wrap:wrap}
nav.tabs button{background:none;border:0;padding:10px 14px;font:inherit;color:var(--muted);cursor:pointer;border-bottom:2px solid transparent}
nav.tabs button[aria-selected=true]{color:var(--ink);border-bottom-color:var(--accent);font-weight:600}
section[role=tabpanel]{display:none}section[role=tabpanel].active{display:block}
.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px}
.chip{border:1px solid var(--line);background:var(--panel);border-radius:999px;padding:4px 12px;font:inherit;font-size:13px;cursor:pointer;color:var(--ink)}
.chip[aria-pressed=false]{opacity:.45}
input[type=search],input[type=text],textarea,select{font:inherit;background:var(--panel);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:7px 10px}
textarea{font:13px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;width:100%;resize:vertical}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top;font-size:14px}
th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);font-weight:600}
tr:last-child td{border-bottom:0}
.sev{font-weight:600;font-size:12px;text-transform:uppercase}
.sev.error{color:var(--err)}.sev.warning{color:var(--warn)}.sev.info{color:var(--info)}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px}
a.line{color:var(--accent);cursor:pointer;text-decoration:none}a.line:hover{text-decoration:underline}
.src{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:auto}
.src div{display:flex;font:13px/1.6 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre}
.src div span.n{width:48px;flex:none;text-align:right;padding-right:12px;color:var(--muted);user-select:none}
.src div.has{background:var(--hl)}.src div.flash{outline:2px solid var(--accent)}
.src .marks{margin-left:16px;color:var(--muted);font-family:system-ui,sans-serif;font-size:12px}
.k-ua{color:var(--accent);font-weight:600}.k-dis{color:var(--err)}.k-allow{color:var(--ok)}.k-c{color:var(--muted)}
.ok{color:var(--ok);font-weight:600}.bad{color:var(--err);font-weight:600}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media(max-width:860px){.grid2{grid-template-columns:1fr}}
.help{color:var(--muted);font-size:13px}
.empty{padding:24px;text-align:center;color:var(--muted);background:var(--panel);border:1px dashed var(--line);border-radius:10px}
details summary{cursor:pointer}
footer{color:var(--muted);font-size:12px;text-align:center;padding:24px}
</style>
</head>
<body>
<header>
  <h1>robots-lens <small id="hdr-path"></small></h1>
  <div class="meta" id="hdr-meta"></div>
</header>
<main>
  <div class="cards" id="cards"></div>
  <nav class="tabs" role="tablist">
    <button role="tab" aria-selected="true" data-tab="findings">Находки</button>
    <button role="tab" aria-selected="false" data-tab="source">robots.txt</button>
    <button role="tab" aria-selected="false" data-tab="tester">Тестер URL</button>
    <button role="tab" aria-selected="false" data-tab="urls">URL из sitemap</button>
  </nav>

  <section role="tabpanel" id="tab-findings" class="active">
    <div class="toolbar">
      <button class="chip" data-sev="error" aria-pressed="true">Ошибки</button>
      <button class="chip" data-sev="warning" aria-pressed="true">Предупреждения</button>
      <button class="chip" data-sev="info" aria-pressed="true">Советы</button>
      <input type="search" id="f-search" placeholder="Поиск по правилу или тексту" aria-label="Поиск по находкам">
    </div>
    <div id="findings"></div>
  </section>

  <section role="tabpanel" id="tab-source">
    <div class="src" id="src"></div>
  </section>

  <section role="tabpanel" id="tab-tester">
    <p class="help">Правьте robots.txt слева — результат справа пересчитывается сразу. Изменения остаются только в этой вкладке браузера.</p>
    <div class="grid2">
      <div>
        <label for="t-robots"><b>robots.txt</b></label>
        <textarea id="t-robots" rows="18" spellcheck="false"></textarea>
        <button class="chip" id="t-reset" type="button">Вернуть исходный</button>
      </div>
      <div>
        <label for="t-agent"><b>Робот</b></label><br>
        <input type="text" id="t-agent" list="agents" value="Googlebot" aria-label="User-agent">
        <datalist id="agents"></datalist>
        <p><label for="t-urls"><b>URL (по одному в строке)</b></label></p>
        <textarea id="t-urls" rows="6" spellcheck="false"></textarea>
        <div id="t-result" style="margin-top:12px"></div>
      </div>
    </div>
  </section>

  <section role="tabpanel" id="tab-urls">
    <div class="toolbar">
      <label><input type="checkbox" id="u-blocked"> только закрытые</label>
      <input type="search" id="u-search" placeholder="Фильтр URL" aria-label="Фильтр URL">
      <span class="help" id="u-count"></span>
    </div>
    <div id="urls"></div>
  </section>
</main>
<footer>robots-lens <span id="ver"></span> · отчёт создан без сети, все данные внутри файла</footer>
<script>
__MATCHER_JS__
const DATA = __DATA__;
const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const SEV_RU = {error: 'ошибка', warning: 'предупр.', info: 'совет'};

$('#hdr-path').textContent = DATA.robotsPath + (DATA.baseUrl ? ' · ' + DATA.baseUrl : '');
$('#hdr-meta').textContent = 'Создан ' + DATA.generated + ' · агенты: ' + DATA.agents.join(', ');
$('#ver').textContent = DATA.version;

const counts = {error: 0, warning: 0, info: 0};
DATA.findings.forEach(f => counts[f.severity]++);
const blocked = DATA.urls.filter(u => Object.values(u.decisions).some(d => !d.allowed)).length;
$('#cards').innerHTML = [
  ['err', counts.error, 'ошибок'], ['warn', counts.warning, 'предупреждений'], ['info', counts.info, 'советов'],
  ['ok', DATA.urls.length, 'URL в картах'], [blocked ? 'err' : 'ok', blocked, 'закрыто в robots.txt'],
].map(([c, n, l]) => `<div class="card ${c}"><b>${n}</b><span>${l}</span></div>`).join('');

// --- вкладки ---
function showTab(name) {
  document.querySelectorAll('nav.tabs button').forEach(b => b.setAttribute('aria-selected', b.dataset.tab === name));
  document.querySelectorAll('section[role=tabpanel]').forEach(s => s.classList.toggle('active', s.id === 'tab-' + name));
}
document.querySelectorAll('nav.tabs button').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));

function gotoLine(n) {
  showTab('source');
  const el = document.getElementById('L' + n);
  if (!el) return;
  el.scrollIntoView({block: 'center'});
  el.classList.add('flash');
  setTimeout(() => el.classList.remove('flash'), 1500);
}
document.addEventListener('click', e => {
  const a = e.target.closest('a.line');
  if (a) { e.preventDefault(); gotoLine(+a.dataset.line); }
});
const isRobots = f => f.file === DATA.robotsPath;
const lineLink = (f) => f.line ? (isRobots(f) ? `<a class="line" href="#L${f.line}" data-line="${f.line}">${esc(f.file)}:${f.line}</a>` : `<span class="mono">${esc(f.file)}:${f.line}</span>`) : `<span class="mono">${esc(f.file)}</span>`;

// --- находки ---
const sevOn = {error: true, warning: true, info: true};
function renderFindings() {
  const q = $('#f-search').value.trim().toLowerCase();
  const rank = {error: 0, warning: 1, info: 2};
  const rows = DATA.findings.slice().sort((a, b) => rank[a.severity] - rank[b.severity]).filter(f => sevOn[f.severity] && (!q || (f.rule + ' ' + f.message + ' ' + f.title).toLowerCase().includes(q)));
  if (!DATA.findings.length) { $('#findings').innerHTML = '<div class="empty">Замечаний нет — отлично!</div>'; return; }
  if (!rows.length) { $('#findings').innerHTML = '<div class="empty">Ничего не найдено по фильтру</div>'; return; }
  $('#findings').innerHTML = '<table><thead><tr><th>Важность</th><th>Где</th><th>Правило</th><th>Сообщение</th></tr></thead><tbody>' +
    rows.map(f => `<tr data-rule="${esc(f.rule)}"><td><span class="sev ${f.severity}">${SEV_RU[f.severity]}</span></td><td>${lineLink(f)}</td>` +
      `<td><code>${esc(f.rule)}</code><div class="help">${esc(f.title)}</div></td><td>${esc(f.message)}` +
      (DATA.rules[f.rule] ? `<details><summary class="help">почему это важно</summary><div class="help">${esc(DATA.rules[f.rule].help)}</div></details>` : '') +
      '</td></tr>').join('') + '</tbody></table>';
}
document.querySelectorAll('.chip[data-sev]').forEach(b => b.addEventListener('click', () => {
  sevOn[b.dataset.sev] = !sevOn[b.dataset.sev];
  b.setAttribute('aria-pressed', sevOn[b.dataset.sev]);
  renderFindings();
}));
$('#f-search').addEventListener('input', renderFindings);
renderFindings();

// --- исходник ---
function hl(line) {
  const h = line.indexOf('#');
  const body = h === -1 ? line : line.slice(0, h), comment = h === -1 ? '' : line.slice(h);
  const m = /^(\s*)([^:]+)(:.*)?$/.exec(body);
  let out = esc(body);
  if (m && m[3] !== undefined) {
    const k = m[2].trim().toLowerCase();
    const cls = k === 'user-agent' ? 'k-ua' : k === 'disallow' ? 'k-dis' : k === 'allow' ? 'k-allow' : '';
    out = esc(m[1]) + (cls ? `<span class="${cls}">${esc(m[2])}</span>` : esc(m[2])) + esc(m[3]);
  }
  return out + (comment ? `<span class="k-c">${esc(comment)}</span>` : '');
}
(function renderSource() {
  const byLine = {};
  DATA.findings.filter(isRobots).forEach(f => (byLine[f.line] = byLine[f.line] || []).push(f));
  const lines = DATA.robots.split(/\r\n|\r|\n/);
  if (!DATA.robots) { $('#src').innerHTML = '<div class="empty">robots.txt пуст или отсутствует</div>'; return; }
  $('#src').innerHTML = lines.map((l, i) => {
    const n = i + 1, fs = byLine[n] || [];
    const marks = fs.length ? `<span class="marks">${fs.map(f => `<span class="sev ${f.severity}">${esc(f.rule)}</span>`).join(' · ')}</span>` : '';
    return `<div id="L${n}" class="${fs.length ? 'has' : ''}"><span class="n">${n}</span><span>${hl(l) || ' '}</span>${marks}</div>`;
  }).join('');
})();

// --- тестер ---
const agentsList = Array.from(new Set([...DATA.agents, ...DATA.commonAgents]));
$('#agents').innerHTML = agentsList.map(a => `<option value="${esc(a)}">`).join('');
$('#t-robots').value = DATA.robots;
const sampleUrls = DATA.urls.slice(0, 5).map(u => u.url);
$('#t-urls').value = (sampleUrls.length ? sampleUrls : ['/', '/admin/', '/search?q=test']).join('\n');
function runTester() {
  const robots = RobotsLens.parse($('#t-robots').value);
  const agent = $('#t-agent').value || '*';
  const urls = $('#t-urls').value.split('\n').map(s => s.trim()).filter(Boolean);
  if (!urls.length) { $('#t-result').innerHTML = '<div class="empty">Введите URL</div>'; return; }
  const viaRu = {exact: 'своя группа', parent: 'родительская группа', star: 'группа *', none: 'нет групп', 'robots-txt': 'robots.txt всегда доступен'};
  $('#t-result').innerHTML = '<table id="t-table"><thead><tr><th>URL</th><th>Итог</th><th>Правило</th></tr></thead><tbody>' + urls.map(u => {
    const d = RobotsLens.check(robots, u, agent);
    const rule = d.rule ? `<code>${d.rule.kind === 'allow' ? 'Allow' : 'Disallow'}: ${esc(d.rule.pattern)}</code> <span class="help">строка ${d.rule.line}</span>` : '<span class="help">нет совпадений</span>';
    return `<tr><td class="mono">${esc(u)}</td><td class="${d.allowed ? 'ok' : 'bad'}">${d.allowed ? 'разрешён' : 'закрыт'}</td><td>${rule}<div class="help">${esc(d.group === null ? '—' : 'User-agent: ' + d.group)} · ${viaRu[d.via]}</div></td></tr>`;
  }).join('') + '</tbody></table>';
}
['#t-robots', '#t-agent', '#t-urls'].forEach(s => $(s).addEventListener('input', runTester));
$('#t-reset').addEventListener('click', () => { $('#t-robots').value = DATA.robots; runTester(); });
runTester();

// --- URL из sitemap ---
function renderUrls() {
  if (!DATA.urls.length) { $('#urls').innerHTML = '<div class="empty">Карты сайта не проверялись или пусты</div>'; $('#u-count').textContent = ''; return; }
  const only = $('#u-blocked').checked, q = $('#u-search').value.trim().toLowerCase();
  const rows = DATA.urls.filter(u => (!only || Object.values(u.decisions).some(d => !d.allowed)) && (!q || u.url.toLowerCase().includes(q)));
  $('#u-count').textContent = `показано ${rows.length} из ${DATA.urls.length}`;
  $('#urls').innerHTML = '<table><thead><tr><th>URL</th><th>Карта</th>' + DATA.agents.map(a => `<th>${esc(a)}</th>`).join('') + '</tr></thead><tbody>' +
    rows.slice(0, 2000).map(u => `<tr><td class="mono">${esc(u.url)}</td><td class="mono">${esc(u.sitemap)}:${u.line}</td>` +
      DATA.agents.map(a => { const d = u.decisions[a]; return `<td class="${d.allowed ? 'ok' : 'bad'}">${d.allowed ? '✓' : '✗'}` +
        (d.rule && !d.allowed ? ` <a class="line" href="#L${d.rule.line}" data-line="${d.rule.line}">стр. ${d.rule.line}</a>` : '') + '</td>'; }).join('') + '</tr>').join('') +
    '</tbody></table>';
}
$('#u-blocked').addEventListener('change', renderUrls);
$('#u-search').addEventListener('input', renderUrls);
renderUrls();
window.RobotsLens = RobotsLens;
</script>
</body>
</html>
"""
