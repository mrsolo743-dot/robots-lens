# robots-lens

Проверка **robots.txt** и **карт сайта** без сети и без внешних зависимостей.
Отвечает на вопрос «может ли Googlebot обойти этот URL и какое правило это решает», находит типичные ошибки в robots.txt и sitemap.xml и сверяет одно с другим.

Сопоставление путей сделано по [RFC 9309](https://www.rfc-editor.org/rfc/rfc9309) с теми же уточнениями, что у Googlebot. Порядок такой:
- выбор группы по user-agent;
- `*` и `$` в шаблонах;
- правило самого длинного совпадения, при равенстве побеждает Allow;
- нормализация процентного кодирования;
- `/robots.txt` всегда доступен.

![HTML-отчёт](docs/screenshot.png)

## Возможности

- **`test`**: разрешён ли URL для робота. Показывает сработавшее правило и строку, а также какая группа выбрана: своя, родительская (`googlebot-image` → `googlebot`) или `*`. Флаг `--expect allow|block` нужен для CI.
- **`lint`**: 31 правило для robots.txt. Среди них:
  - опечатки в директивах (`Dissallow`);
  - правила вне группы;
  - `Disallow: /` для всех роботов;
  - конфликтующие и перекрытые правила;
  - закрытые CSS/JS;
  - `noindex` в robots.txt;
  - «склеенные» через пустую строку группы;
  - `$` в середине шаблона;
  - файл больше 500 КиБ, BOM, не-UTF-8.
- **`sitemap`**: проверка карт сайта в форматах urlset, sitemapindex, текст и `.gz` (21 правило). Проверяет:
  - XML (DTD запрещены, это защита от XXE);
  - пространство имён;
  - абсолютные URL одного хоста;
  - длину URL и неэкранированные символы;
  - дубликаты;
  - `lastmod` по W3C Datetime и даты в будущем;
  - `priority` и `changefreq`;
  - лимиты 50 000 URL и 50 МБ.
- **`check`**: полный аудит папки сайта. Берёт robots.txt, находит карты из строк `Sitemap` (включая вложенные индексы), проверяет их и сверяет «URL есть в карте, но закрыт в robots.txt». Проверяет ожидания из конфига (`must_allow` / `must_block`).
- **`diff`**: какие URL откроются или закроются после правки robots.txt. Список URL берётся из файла, аргументов или карты сайта.
- **Отчёты** в форматах text, JSON, Markdown (для PR), аннотации GitHub Actions и **автономный интерактивный HTML**. В HTML-отчёте есть:
  - фильтры находок;
  - исходник с подсветкой и переходом к строке;
  - **живой тестер URL**: robots.txt можно править прямо в браузере, ответы пересчитываются сразу;
  - таблица URL из карт по каждому роботу.
- **Конфиг** `.robots-lens.json`: отключение правил, смена важности, список роботов, базовый URL, обязательно открытые и закрытые URL. Отдельное правило можно отключить комментарием `# robots-lens: ignore rule-id` прямо в robots.txt.
- Только стандартная библиотека Python 3.9+. JS-порт сопоставления в HTML-отчёте сверяется с Python на 288 комбинациях URL × робот.

## Пример вывода

```text
$ robots-lens test examples/before/robots.txt /books/preview/x /cart -a Googlebot
✖ закрыт   Googlebot        /books/preview/x
            Disallow: /books/preview  (строка 26); User-agent: googlebot (своя группа)
✔ разрешён  Googlebot        /cart
            нет совпавших правил; User-agent: googlebot (своя группа)

$ robots-lens check examples/before --now 2026-12-15
✖ robots.txt:7   error   typo-directive     «dissallow» — похоже на опечатку в «disallow»
▲ robots.txt:25  warning merged-agents      «User-agent: GPTBot» (строка 23) и «User-agent: googlebot» разделены пустой строкой, но это одна группа…
▲ sitemap-pages.xml:22 warning blocked-by-robots https://books.example.com/books/preview/war-and-peace закрыт для Googlebot — Disallow: /books/preview (robots.txt:26)
✖ sitemap-pages.xml:46 error   priority-invalid <priority>1.5</priority> — вне диапазона 0.0–1.0
…
Итого: ошибок 17, предупреждений 11, советов 7
```

Готовый отчёт по демо-сайту лежит в [`docs/report-demo.html`](docs/report-demo.html). Откройте его в браузере.

## Установка

```bash
git clone https://github.com/mrsolo743-dot/robots-lens.git
cd robots-lens
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
```

Без установки можно запускать как `python -m robots_lens …` из папки проекта.

## Запуск

```bash
robots-lens demo -o demo --report                   # демо-сайт before/after и HTML-отчёты
robots-lens check demo/before                       # аудит папки сайта (robots.txt + карты)
robots-lens check demo/before -f html -o report.html
robots-lens lint path/to/robots.txt --fail-on warning
robots-lens test robots.txt /admin /search?q=1 -a Googlebot -a Bingbot
robots-lens sitemap sitemap.xml --robots robots.txt --base-url https://example.com
robots-lens diff old-robots.txt new-robots.txt --sitemap sitemap.xml -f markdown
robots-lens rules                                   # список правил
robots-lens explain merged-agents                   # описание правила
```

Коды выхода: `0` — всё хорошо, `1` — есть находки не ниже `--fail-on` (по умолчанию `error`), несовпадение с `--expect` или изменения при `diff --fail-on-change`, `2` — ошибка аргументов или файлов.

### Конфиг `.robots-lens.json`

```json
{
  "agents": ["*", "Googlebot", "Bingbot"],
  "base_url": "https://books.example.com",
  "must_allow": ["/", "/books/war-and-peace"],
  "must_block": ["/cart", "/admin/"],
  "disable": ["no-sitemap"],
  "severity": {"crawl-delay": "warning"}
}
```

`check` ищет конфиг в папке сайта, `lint` — рядом с robots.txt; явный путь — `--config`.

### В GitHub Actions

```yaml
- run: pip install robots-lens  # или pip install -e . в репозитории проекта
- run: robots-lens check public/ -f github --fail-on warning
```

## Тесты

```bash
pip install -e ".[dev]"
python -m playwright install chromium   # для тестов HTML-отчёта
python -m pytest -q
```

157 тестов: парсер, сопоставление (включая таблицы примеров Google), правила линтера, карты сайта, аудит, CLI и HTML-отчёт в Chromium (паритет JS/Python, фильтры, тестер). Без Playwright тесты HTML-отчёта пропускаются.

## Структура проекта

```text
robots-lens/
├── robots_lens/
│   ├── robots.py        # парсер robots.txt (RFC 9309) с номерами строк
│   ├── matcher.py       # выбор группы и сопоставление URL
│   ├── lint.py          # правила линтера robots.txt
│   ├── sitemap.py       # разбор (expat, без DTD) и проверка карт сайта
│   ├── audit.py         # аудит папки сайта, конфиг, ожидания, diff
│   ├── findings.py      # каталог правил и модель находки
│   ├── report.py        # text / JSON / Markdown / GitHub
│   ├── html_report.py   # автономный HTML-отчёт + JS-порт сопоставления
│   ├── demo.py          # демо-сайт книжного магазина before/after
│   └── cli.py           # командная строка
├── tests/               # pytest + Playwright
├── examples/            # демо-сайт: before (с ошибками) и after (чистый)
├── docs/                # пример HTML-отчёта и скриншоты
├── .github/workflows/ci.yml
├── ИНСТРУКЦИЯ.md        # проверка и загрузка на GitHub
└── ОБЪЯСНЕНИЕ.md        # как устроен код
```

## Лицензия

MIT
