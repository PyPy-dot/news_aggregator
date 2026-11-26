# Универсальный веб-парсер — Static режим (Phase 1)

## Что делаем

Добавляем полноценный GUI для управления Web-парсерами статических сайтов в веб-админку:
- Страница `/web` со списком источников (её сейчас нет)
- Визуальный конфигуратор парсера с Live Preview
- API для тестового парсинга и валидации селекторов
- Улучшенный бэкенд с поддержкой пагинации и更好的 обработки

## Что уже есть

- `services/web/parser.py` — StaticWebParser (requests + bs4), парсит по JSON-селекторам
- `services/web/processor.py` — сохраняет raw-новости, отправляет в CategorizationQueue
- `routes/web.py` — базовый CRUD API (список, создание, toggle, delete, ручной parse)
- Модель `WebSource` с полем `parser_config` (JSON text)
- **Нет HTML-страницы** `/web` — только API

## План файлов

### Бэкенд (обновление + новые файлы)

1. **`services/web/parser.py`** — расширение StaticWebParser:
   - Поддержка пагинации (next_button, url_pattern, offset)
   - Поддержка relative URL resolution (уже частично есть)
   - Post-processing: clean_html, min_title_length, exclude_patterns
   - Улучшенная обработка дат (humanize-date fallback)

2. **`services/web_admin/routes/web.py`** — расширение:
   - `GET /web` — HTML страница (новая)
   - `POST /api/test-parse` — тестовый парсинг по URL + селекторам (без сохранения)
   - `POST /api/validate-selectors` — проверить селекторы на странице, вернуть совпадения
   - `POST /api/detect-selectors` — AI-ассистент (опционально, через LLM)
   - `GET /api/sources/{id}/history` — история парсингов (когда добавим tracking)

3. **`services/web_admin/templates/web.html`** — новая страница:
   - Таблица источников (название, URL, категория, статус, last_checked, news count)
   - Кнопка «+ Добавить источник» → модалка с конфигуратором
   - Модалка-конфигуратор:
     - Шаг 1: URL, имя, категория, интервал
     - Шаг 2: Селекторы (формa с live-preview)
     - Шаг 3: Пагинация (опционально)
     - Шаг 4: Тест → таблица результатов
   - Модалка редактирования источника
   - Быстрые действия: parse now, toggle, delete

### Архитектура Live Preview

```
Пользователь вводит URL
  → GET /api/fetch-page?url=... → возвращает HTML (или ошибку)
  → Фронтенд рендерит в iframe/preview
  → Пользователь вводит селектор (напр. div.news-card)
  → POST /api/validate-selectors → {url, selectors}
  → Бэкенд: fetch → bs4 → применяет селекторы → возвращает preview-данные
```

### JSON-конфиг парсера (Static)

```jsonc
{
  "mode": "static",
  "selectors": {
    "article": "div.news-item",
    "title": "h2 a",
    "link": "h2 a::attr(href)",
    "description": "p.summary",
    "date": "time::attr(datetime)",
    "author": "span.author",
    "image": "img::attr(src)"
  },
  "pagination": {
    "type": "next_button",           // "next_button" | "url_pattern" | "offset"
    "next_selector": "a.next-page",
    "url_pattern": "https://site.com/page/{page}",
    "max_pages": 10,
    "delay_between_pages": 2
  },
  "headers": {
    "User-Agent": "..."
  },
  "post_processing": {
    "clean_html": true,
    "min_title_length": 10,
    "exclude_patterns": ["реклама", "ads", "advertisement"]
  }
}
```

### Порядок реализации

1. Расширяем `parser.py` (пагинация, post-processing)
2. Расширяем `routes/web.py` (test-parse, validate-selectors API)
3. Создаём `templates/web.html` (страница + модалки + JS)
4. Регистрируем `GET /web` в `app.py`
5. Тестируем end-to-end
