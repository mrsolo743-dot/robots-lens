"""Каталог правил и модель находки."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional

SEVERITIES = ("error", "warning", "info")
SEVERITY_RANK = {"error": 3, "warning": 2, "info": 1}


@dataclass(frozen=True)
class RuleInfo:
    id: str
    severity: str
    scope: str  # robots | sitemap
    title: str
    help: str


_R = RuleInfo

RULES: Dict[str, RuleInfo] = {
    r.id: r
    for r in [
        # ---------------- robots.txt ----------------
        _R("missing-colon", "error", "robots", "Строка без двоеточия",
           "Каждая строка должна иметь вид «Ключ: значение». Строка без двоеточия игнорируется роботами."),
        _R("typo-directive", "error", "robots", "Опечатка в директиве",
           "Директива похожа на известную, но написана с ошибкой (например, Dissallow). Роботы её проигнорируют."),
        _R("unknown-directive", "warning", "robots", "Неизвестная директива",
           "Директива не входит в RFC 9309 и не является известным расширением; роботы её проигнорируют."),
        _R("rule-outside-group", "error", "robots", "Правило вне группы",
           "Allow/Disallow/Crawl-delay до первой строки User-agent не относятся ни к одной группе и игнорируются."),
        _R("empty-user-agent", "error", "robots", "Пустой User-agent",
           "Строка User-agent без значения не совпадает ни с одним роботом."),
        _R("invalid-path", "warning", "robots", "Путь не начинается с / или *",
           "По RFC 9309 шаблон пути начинается с «/». Шаблон без него Google дополнит, другие роботы могут не понять."),
        _R("disallow-all", "warning", "robots", "Сайт закрыт для всех роботов",
           "«Disallow: /» в группе «*» запрещает обход всего сайта. Обычно так остаётся по ошибке после стейджинга."),
        _R("conflicting-rules", "warning", "robots", "Allow и Disallow с одинаковым шаблоном",
           "При равной длине шаблонов побеждает Allow, поэтому Disallow не действует. Скорее всего, это ошибка."),
        _R("duplicate-rule", "info", "robots", "Повтор правила",
           "Одинаковое правило записано в группе несколько раз."),
        _R("redundant-allow", "info", "robots", "Лишний Allow",
           "Allow не перекрывает ни один Disallow этой группы: по умолчанию всё и так разрешено."),
        _R("shadowed-rule", "info", "robots", "Правило перекрыто другим",
           "Правило уточняет более короткое правило того же типа, и внутри этой области нет противоположных правил — "
           "результат проверки без него не изменится. Его можно удалить."),
        _R("duplicate-group", "info", "robots", "User-agent встречается в нескольких группах",
           "Группы с одинаковым User-agent объединяются. Лучше держать правила робота в одном месте."),
        _R("merged-agents", "warning", "robots", "User-agent через пустую строку попали в одну группу",
           "Пустые строки не разделяют группы (RFC 9309): подряд идущие User-agent образуют одну группу, даже если между ними "
           "пустая строка. Если нужна отдельная группа, добавьте ей правила."),
        _R("empty-group", "warning", "robots", "Группа без правил",
           "У группы нет ни одного Allow/Disallow: для этих роботов разрешено всё. Часто это следствие пропущенной строки."),
        _R("crawl-delay", "info", "robots", "Crawl-delay",
           "Google игнорирует Crawl-delay; Bing и Яндекс учитывают. Значение должно быть неотрицательным числом."),
        _R("invalid-crawl-delay", "error", "robots", "Некорректный Crawl-delay",
           "Значение Crawl-delay должно быть неотрицательным числом секунд."),
        _R("unsupported-directive", "warning", "robots", "Noindex/Nofollow в robots.txt",
           "С 2019 года Google не поддерживает noindex/nofollow в robots.txt. Используйте meta robots или X-Robots-Tag."),
        _R("nonstandard-directive", "info", "robots", "Нестандартная директива",
           "Host, Clean-param, Request-rate и подобные понимают не все роботы (Host устарел и у Яндекса)."),
        _R("sitemap-relative", "error", "robots", "Относительный URL в Sitemap",
           "Sitemap должен быть абсолютным URL (https://example.com/sitemap.xml)."),
        _R("sitemap-insecure", "info", "robots", "Sitemap по http",
           "Карта сайта указана по http://. Если сайт работает по https, укажите https-адрес."),
        _R("no-sitemap", "info", "robots", "Нет Sitemap",
           "В robots.txt не указана ни одна карта сайта. Строка Sitemap помогает роботам найти её."),
        _R("blocks-resources", "warning", "robots", "Закрыты CSS/JS/изображения",
           "Google рендерит страницы и должен загружать CSS и JS. Запрет ресурсов ухудшает индексацию."),
        _R("dollar-in-middle", "warning", "robots", "$ не в конце шаблона",
           "Символ $ означает конец пути только в конце шаблона; в середине он сравнивается буквально."),
        _R("trailing-wildcard", "info", "robots", "Лишняя * в конце шаблона",
           "Шаблоны и так сравниваются по префиксу: «/private*» равен «/private»."),
        _R("no-star-group", "info", "robots", "Нет группы User-agent: *",
           "Роботам без своей группы разрешено всё. Если это не задумано, добавьте группу «*»."),
        _R("file-too-large", "error", "robots", "Файл больше 500 КиБ",
           "Google читает только первые 500 КиБ robots.txt; правила дальше игнорируются."),
        _R("invalid-utf8", "warning", "robots", "Файл не в UTF-8",
           "robots.txt должен быть в UTF-8. Недопустимые байты заменены, пути с ними не совпадут."),
        _R("bom", "info", "robots", "BOM в начале файла",
           "Маркер порядка байтов (BOM) понимают не все роботы; лучше сохранить файл без него."),
        _R("case-mismatch", "info", "robots", "Пути чувствительны к регистру",
           "Шаблон содержит заглавные буквы. Пути в robots.txt сравниваются с учётом регистра — проверьте, что это задумано."),
        _R("robots-not-found", "warning", "robots", "Нет robots.txt",
           "В корне сайта нет robots.txt: роботам разрешено всё, а карта сайта не объявлена."),
        _R("expectation-failed", "error", "robots", "Нарушено ожидание из конфига",
           "URL из must_allow оказался закрыт (или из must_block — открыт) для одного из агентов."),
        # ---------------- sitemap ----------------
        _R("xml-error", "error", "sitemap", "Ошибка XML",
           "Файл не является корректным XML (или содержит DTD, которые запрещены из соображений безопасности)."),
        _R("unknown-root", "error", "sitemap", "Неизвестный корневой элемент",
           "Корневой элемент должен быть <urlset> или <sitemapindex>."),
        _R("wrong-namespace", "warning", "sitemap", "Неверное пространство имён",
           "Ожидается xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\"."),
        _R("loc-missing", "error", "sitemap", "Нет <loc>",
           "Каждый <url> и <sitemap> должен содержать <loc>."),
        _R("loc-not-absolute", "error", "sitemap", "Относительный <loc>",
           "<loc> должен быть абсолютным URL с протоколом."),
        _R("loc-other-host", "error", "sitemap", "URL с другого хоста",
           "Карта сайта может содержать URL только своего хоста (и того же протокола)."),
        _R("loc-too-long", "error", "sitemap", "URL длиннее 2048 символов",
           "Протокол sitemaps ограничивает длину URL 2048 символами."),
        _R("loc-not-escaped", "warning", "sitemap", "Неэкранированные символы в URL",
           "Пробелы и спецсимволы в <loc> должны быть закодированы (%20 и т. п.)."),
        _R("too-many-urls", "error", "sitemap", "Больше 50 000 URL",
           "В одной карте сайта — не более 50 000 URL и 50 МБ; разбейте её и используйте sitemapindex."),
        _R("file-too-big", "error", "sitemap", "Файл больше 50 МБ",
           "Несжатый размер карты сайта не должен превышать 50 МБ."),
        _R("lastmod-invalid", "error", "sitemap", "Некорректный <lastmod>",
           "<lastmod> должен быть датой W3C Datetime: 2024-05-01 или 2024-05-01T10:00:00+05:00."),
        _R("lastmod-future", "warning", "sitemap", "<lastmod> в будущем",
           "Дата изменения позже текущей — поисковики перестают доверять таким lastmod."),
        _R("priority-invalid", "error", "sitemap", "Некорректный <priority>",
           "<priority> — число от 0.0 до 1.0."),
        _R("changefreq-invalid", "error", "sitemap", "Некорректный <changefreq>",
           "Допустимо: always, hourly, daily, weekly, monthly, yearly, never."),
        _R("duplicate-loc", "warning", "sitemap", "Повтор URL",
           "Один и тот же URL указан несколько раз."),
        _R("mixed-scheme", "info", "sitemap", "http и https вперемешку",
           "В карте сайта есть и http-, и https-адреса; обычно должен быть один канонический протокол."),
        _R("empty-sitemap", "warning", "sitemap", "Пустая карта сайта",
           "В карте сайта нет ни одного URL."),
        _R("blocked-by-robots", "warning", "sitemap", "URL из sitemap закрыт в robots.txt",
           "Робот найдёт URL в карте сайта, но не сможет его обойти. Уберите URL из карты или откройте его в robots.txt."),
        _R("sitemap-not-found", "error", "sitemap", "Карта сайта не найдена",
           "Карта сайта указана в robots.txt или в индексе, но локальный файл не найден."),
        _R("nested-index", "error", "sitemap", "Индекс внутри индекса",
           "sitemapindex не может ссылаться на другой sitemapindex."),
        _R("not-in-robots", "info", "sitemap", "Карта не указана в robots.txt",
           "Карта сайта существует, но не упомянута в строке Sitemap файла robots.txt."),
    ]
}


@dataclass
class Finding:
    rule: str
    message: str
    file: str
    line: int = 0
    severity: str = ""
    extra: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.severity:
            self.severity = RULES[self.rule].severity if self.rule in RULES else "warning"

    @property
    def title(self) -> str:
        info: Optional[RuleInfo] = RULES.get(self.rule)
        return info.title if info else self.rule

    def to_dict(self) -> dict:
        d = {
            "rule": self.rule,
            "severity": self.severity,
            "title": self.title,
            "message": self.message,
            "file": self.file,
            "line": self.line,
        }
        if self.extra:
            d["extra"] = self.extra
        return d


def sort_findings(findings):
    return sorted(findings, key=lambda f: (f.file, f.line, -SEVERITY_RANK.get(f.severity, 0), f.rule))
