"""Демо-сайт «книжный магазин» в двух состояниях: before (с ошибками) и after (исправлено)."""

from __future__ import annotations

import gzip
import json
import os

BASE = "https://books.example.com"

ROBOTS_BEFORE = """\
# robots.txt книжного магазина — версия со стейджинга
Disallow: /tmp/

User-agent: *
Disallow: /cart
Disallow: /checkout
Dissallow: /account
Disallow: /search$
Disallow: /admin
Disallow: /admin/settings
Disallow: /static/
Disallow: /Catalog/old*
Allow: /cart
Noindex: /drafts/
Crawl-delay: 10

User-agent: Googlebot
User-agent: Bingbot
Disallow: /blog/drafts
Allow: /blog/drafts
Crawl-delay: fast

User-agent: GPTBot

User-agent: googlebot
Disallow: /books/preview

Host: books.example.com
Sitemap: /sitemap_index.xml
"""

ROBOTS_AFTER = """\
# robots.txt книжного магазина
User-agent: *
Disallow: /cart
Disallow: /checkout
Disallow: /account
Disallow: /search
Disallow: /admin
Disallow: /catalog/old
Allow: /catalog/old/bestsellers

# Своя группа заменяет группу «*» целиком, поэтому общие правила повторены
User-agent: Googlebot
User-agent: Bingbot
Disallow: /cart
Disallow: /checkout
Disallow: /account
Disallow: /search
Disallow: /admin
Disallow: /catalog/old
Allow: /catalog/old/bestsellers
Disallow: /blog/drafts
Disallow: /books/preview

# Обучение моделей на наших текстах не разрешаем
User-agent: GPTBot
Disallow: /

Sitemap: https://books.example.com/sitemap_index.xml
"""

NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def _urlset(entries, ns=NS) -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?>', f'<urlset xmlns="{ns}">']
    for e in entries:
        out.append("  <url>")
        out.append(f"    <loc>{e[0]}</loc>")
        if len(e) > 1 and e[1]:
            out.append(f"    <lastmod>{e[1]}</lastmod>")
        if len(e) > 2 and e[2]:
            out.append(f"    <changefreq>{e[2]}</changefreq>")
        if len(e) > 3 and e[3]:
            out.append(f"    <priority>{e[3]}</priority>")
        out.append("  </url>")
    out.append("</urlset>")
    return "\n".join(out) + "\n"


def _index(locs) -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?>', f'<sitemapindex xmlns="{NS}">']
    for loc in locs:
        out += ["  <sitemap>", f"    <loc>{loc}</loc>", "    <lastmod>2026-12-01</lastmod>", "  </sitemap>"]
    out.append("</sitemapindex>")
    return "\n".join(out) + "\n"


PAGES_BEFORE = [
    (f"{BASE}/", "2026-12-01", "daily", "1.0"),
    (f"{BASE}/books/", "2026-12-01T10:00:00+05:00", "daily", "0.9"),
    (f"{BASE}/books/war-and-peace", "2026-11-20", "weekly", "0.8"),
    (f"{BASE}/books/preview/war-and-peace", "2026-11-20", "weekly", "0.5"),
    (f"{BASE}/books/anna karenina", "2026-31-11", "weekly", "0.8"),
    (f"{BASE}/books/war-and-peace", "2026-11-20", "weekly", "0.8"),
    (f"{BASE}/cart", "2026-12-01", "always", "0.3"),
    (f"{BASE}/search", "2026-12-01", "sometimes", "1.5"),
    ("http://books.example.com/about", "2030-01-01", "yearly", "0.4"),
    ("https://cdn.example.net/books/catalog.pdf", "2026-10-01", "monthly", "0.2"),
    (f"{BASE}/Catalog/old/classics", "2026-01-15", "yearly", "0.3"),
]

BLOG_BEFORE = [
    (f"{BASE}/blog/", "2026-12-10", "weekly", "0.7"),
    (f"{BASE}/blog/top-10-books-2026", "2026-12-10", "monthly", "0.6"),
    (f"{BASE}/blog/drafts/new-year-sale", "2026-12-12", "daily", "0.1"),
]

PAGES_AFTER = [
    (f"{BASE}/", "2026-12-01", "daily", "1.0"),
    (f"{BASE}/books/", "2026-12-01T10:00:00+05:00", "daily", "0.9"),
    (f"{BASE}/books/war-and-peace", "2026-11-20", "weekly", "0.8"),
    (f"{BASE}/books/anna-karenina", "2026-11-30", "weekly", "0.8"),
    (f"{BASE}/about", "2026-01-10", "yearly", "0.4"),
    (f"{BASE}/catalog/old/bestsellers", "2026-01-15", "yearly", "0.3"),
]

BLOG_AFTER = [
    (f"{BASE}/blog/", "2026-12-10", "weekly", "0.7"),
    (f"{BASE}/blog/top-10-books-2026", "2026-12-10", "monthly", "0.6"),
]

CONFIG = {
    "agents": ["*", "Googlebot", "Bingbot"],
    "base_url": BASE,
    "must_allow": ["/", "/books/war-and-peace", "/blog/"],
    "must_block": ["/cart", "/admin/", "/account"],
    "severity": {"crawl-delay": "info"},
}


def write_site(root: str, robots: str, pages, blog, blog_gz: bool, missing_child: bool) -> None:
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "robots.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(robots)
    children = [f"{BASE}/sitemap-pages.xml", f"{BASE}/sitemap-blog.xml" + (".gz" if blog_gz else "")]
    if missing_child:
        children.append(f"{BASE}/sitemap-authors.xml")
    with open(os.path.join(root, "sitemap_index.xml"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_index(children))
    with open(os.path.join(root, "sitemap-pages.xml"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_urlset(pages))
    blog_xml = _urlset(blog).encode("utf-8")
    if blog_gz:
        with open(os.path.join(root, "sitemap-blog.xml.gz"), "wb") as fh:
            fh.write(gzip.compress(blog_xml, mtime=0))
    else:
        with open(os.path.join(root, "sitemap-blog.xml"), "wb") as fh:
            fh.write(blog_xml)
    with open(os.path.join(root, ".robots-lens.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(CONFIG, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    with open(os.path.join(root, "urls.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join([
            "/", "/books/war-and-peace", "/books/preview/war-and-peace", "/blog/", "/blog/drafts/x",
            "/search", "/search?q=tolstoy", "/static/app.css", "/account", "/admin/settings",
            "/catalog/old/classics", "/catalog/old/bestsellers", "/tmp/cache",
        ]) + "\n")


def create_demo(out_dir: str) -> dict:
    before = os.path.join(out_dir, "before")
    after = os.path.join(out_dir, "after")
    write_site(before, ROBOTS_BEFORE, PAGES_BEFORE, BLOG_BEFORE, blog_gz=True, missing_child=True)
    write_site(after, ROBOTS_AFTER, PAGES_AFTER, BLOG_AFTER, blog_gz=True, missing_child=False)
    return {"before": before, "after": after}
