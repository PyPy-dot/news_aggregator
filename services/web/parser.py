"""
Web Parser Service для парсинга сайтов.

Поддерживает:
- requests + bs4 (статические сайты)
- Конфигурация через JSON
- Извлечение новостей по CSS-селекторам
- Пагинация (next_button, url_pattern, offset)
- Post-processing (clean_html, min_title_length, exclude_patterns)
- Улучшенная обработка дат
"""

import logging
import time
import re
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from dataclasses import dataclass, replace
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

logger = logging.getLogger(__name__)


# --- Date parsing helpers ---

_DATE_FORMATS = [
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%B %d, %Y",           # August 19, 2026
    "%b %d, %Y",           # Aug 19, 2026
    "%d %B %Y",            # 19 August 2026
    "%d %b %Y",            # 19 Aug 2026
    "%d.%m %H:%M",         # 20.08 12:30 (no year)
    "%d.%m",               # 20.08 (day.month only)
]

# Formats that omit the year — current year will be injected after parsing
_YEARLESS_FORMATS = {"%d.%m %H:%M", "%d.%m"}

# Relative time patterns: "2 hours ago", "3 дня назад"
_RE_RELATIVE_EN = re.compile(
    r'(\d+)\s*(minutes?|mins?|hours?|hrs?|days?|weeks?|months?)\s*ago',
    re.IGNORECASE,
)
_RE_RELATIVE_RU = re.compile(
    r'(\d+)\s*(минут?|час?|день?|дня?|дней?|недель?|мес[ая]ц?)\s*назад',
    re.IGNORECASE,
)

_RU_MAP = {
    'минут': 'min', 'минуту': 'min', 'минуты': 'min', 'минута': 'min', 'мин': 'min',
    'час': 'hour', 'часа': 'hour', 'часов': 'hour', 'часы': 'hour',
    'день': 'day', 'дня': 'day', 'дней': 'day', 'дн': 'day',
    'неделю': 'week', 'недели': 'week', 'недель': 'week',
    'месяц': 'month', 'месяца': 'month', 'месяцев': 'month',
}


def try_parse_date(date_str: str) -> Optional[datetime]:
    """
    Попытаться распарсить строку даты разными способами.

    Поддерживает: ISO, форматы Д.М.ГГГ, относительные даты ("2 часа назад").
    """
    if not date_str:
        return None

    date_str = date_str.strip()

    # ISO format
    try:
        return datetime.fromisoformat(date_str.replace('Z', '+00:00'))
    except (ValueError, TypeError):
        pass

    # Relative time patterns
    for match_obj, ru_map in [(_RE_RELATIVE_EN.match(date_str), {}),
                               (_RE_RELATIVE_RU.match(date_str), _RU_MAP)]:
        if match_obj:
            try:
                num = int(match_obj.group(1))
                unit_raw = match_obj.group(2)
                unit = ru_map.get(unit_raw, unit_raw)

                if unit.startswith('min'):
                    return datetime.now() - timedelta(minutes=num)
                elif unit.startswith('hour') or unit.startswith('hr'):
                    return datetime.now() - timedelta(hours=num)
                elif unit.startswith('day') or unit.startswith('дн'):
                    return datetime.now() - timedelta(days=num)
                elif unit.startswith('week'):
                    return datetime.now() - timedelta(weeks=num)
                elif unit.startswith('month') or unit.startswith('мес'):
                    return datetime.now() - timedelta(days=num * 30)
            except (ValueError, AttributeError):
                pass

    # Absolute formats
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(date_str, fmt)
            # If format has no year, inject current year
            if fmt in _YEARLESS_FORMATS and parsed.year == 1900:
                parsed = parsed.replace(year=datetime.now().year)
            return parsed
        except ValueError:
            continue

    return None


# --- Element selector helpers ---

def select_element(parent: Tag, selector: str) -> Tuple[Optional[Tag], Optional[str], Optional[str]]:
    """
    Выбрать элемент по CSS-селектору с поддержкой ::attr().

    Returns:
        (element, text_value, attr_value)

    Селекторы:
        "h2 a"                 → element.get_text(strip=True)
        "a::attr(href)"        → element.get('href')
        "img::attr(src)"       → element.get('src')
        "time::attr(datetime)" → element.get('datetime')
        "::attr(href)"         → parent.get('href')  (self-reference)

    Self-reference: если base_selector находит сам parent (напр. "a" внутри <a>),
    используем parent напрямую — это покрывает сайты типа orsk.ru где
    контейнер новости сам является <a href="...">.
    """
    attr_name = None
    base_selector = selector

    # Проверяем ::attr(name) синтаксис
    attr_match = re.search(r'::attr\((\w+)\)\s*$', selector)
    if attr_match:
        attr_name = attr_match.group(1)
        base_selector = selector[:attr_match.start()].strip()

    # Если базовый селектор пустой — берём атрибут у самого parent
    if not base_selector:
        if attr_name:
            return parent, None, parent.get(attr_name)
        return None, None, None

    try:
        elem = parent.select_one(base_selector)
    except Exception:
        return None, None, None

    # Self-reference: select_one может вернуть сам parent (напр. parent="a" и selector="a").
    # В этом случае используем parent напрямую.
    if elem is parent:
        if attr_name:
            return parent, None, parent.get(attr_name)
        return parent, parent.get_text(strip=True), None

    if not elem:
        return None, None, None

    if attr_name:
        return elem, None, elem.get(attr_name)
    else:
        return elem, elem.get_text(strip=True), None


@dataclass
class ParsedNewsItem:
    """Спарсенная новость с сайта."""
    title: str
    link: str
    description: Optional[str] = None
    content: Optional[str] = None
    author: Optional[str] = None
    published_at: Optional[datetime] = None
    image_url: Optional[str] = None
    category: Optional[str] = None


@dataclass
class ParserConfig:
    """Конфигурация парсера для сайта."""
    name: str
    url: str
    category: str
    selectors: Dict[str, str]  # article, title, link, date, content, etc.
    pagination: Optional[Dict[str, Any]] = None
    headers: Optional[Dict[str, str]] = None
    post_processing: Optional[Dict[str, Any]] = None
    # Second-stage parsing: selectors for the individual article page
    article_selectors: Optional[Dict[str, str]] = None
    fetch_article: bool = False  # Enable second-stage parsing


@dataclass
class ParseResult:
    """Результат парсинга."""
    items: List[ParsedNewsItem]
    pages_parsed: int = 0
    errors: List[str] = None

    def __post_init__(self):
        if self.errors is None:
            self.errors = []


class StaticWebParser:
    """
    Парсер для статических сайтов (requests + bs4).

    Поддерживает:
    - CSS-селекторы с ::attr() синтаксисом
    - Пагинацию (next_button, url_pattern, offset)
    - Post-processing (clean_html, min_title_length, exclude_patterns)
    - Улучшенную обработку дат
    """

    DEFAULT_USER_AGENT = (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    )

    def __init__(self, config: ParserConfig, timeout: int = 30):
        self.config = config
        self.timeout = timeout
        self.session = requests.Session()

        if config.headers:
            self.session.headers.update(config.headers)
        else:
            self.session.headers.update({'User-Agent': self.DEFAULT_USER_AGENT})

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------

    def fetch_page(self, url: str) -> Optional[str]:
        """Получить HTML страницу."""
        try:
            response = self.session.get(url, timeout=self.timeout)
            response.raise_for_status()
            # Пытаемся определить encoding
            response.encoding = response.apparent_encoding or response.encoding
            return response.text
        except requests.RequestException as e:
            logger.error(f"❌ Ошибка получения {url}: {e}")
            return None

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    def parse_article(self, soup: BeautifulSoup, article_element: Tag) -> Optional[ParsedNewsItem]:
        """Распарсить одну новость по селекторам."""
        try:
            selectors = self.config.selectors

            # Title
            _, title, _ = select_element(article_element, selectors.get('title', ''))
            if not title:
                return None

            # Link — может быть через ::attr(href) или через .get_text()
            link_elem, link_text, link_attr = select_element(
                article_element, selectors.get('link', ''))
            link = link_attr or link_text
            if not link:
                return None

            # Резолвим relative URL
            link = urljoin(self.config.url, link)

            # Description
            _, description, _ = select_element(
                article_element, selectors.get('description', ''))
            if description:
                description = description[:1000]

            # Content
            _, content, _ = select_element(
                article_element, selectors.get('content', ''))
            if content:
                content = content[:5000]

            # Date
            published_at = None
            date_elem, date_text, date_attr = select_element(
                article_element, selectors.get('date', ''))
            if date_text:
                published_at = try_parse_date(date_text)
            if not published_at and date_attr:
                published_at = try_parse_date(date_attr)

            # Author
            _, author, _ = select_element(
                article_element, selectors.get('author', ''))

            # Image
            _, _, image_url = select_element(
                article_element, selectors.get('image', ''))
            if not image_url:
                # Fallback: первый img в article
                img = article_element.find('img')
                if img:
                    image_url = img.get('src') or img.get('data-src')
            if image_url:
                image_url = urljoin(self.config.url, image_url)

            return ParsedNewsItem(
                title=title,
                link=link,
                description=description,
                content=content,
                author=author,
                published_at=published_at,
                image_url=image_url,
                category=self.config.category,
            )

        except Exception as e:
            logger.debug(f"Ошибка парсинга новости: {e}")
            return None

    def _parse_page(self, url: str) -> List[ParsedNewsItem]:
        """Распарсить одну страницу."""
        html = self.fetch_page(url)
        if not html:
            return []

        soup = BeautifulSoup(html, 'lxml')
        article_selector = self.config.selectors.get('article', '')

        if not article_selector:
            return []

        articles = soup.select(article_selector)
        items = []

        for article in articles:
            item = self.parse_article(soup, article)
            if item:
                items.append(item)

        return items

    def parse_article_page(self, item: ParsedNewsItem) -> ParsedNewsItem:
        """
        Загрузить страницу статьи и извлечь полный контент.

        Использует config.article_selectors для навигации по странице статьи.
        Возвращает обновлённый ParsedNewsItem с content, author, точной датой.
        """
        if not self.config.article_selectors or not item.link:
            return item

        selectors = self.config.article_selectors

        html = self.fetch_page(item.link)
        if not html:
            return item

        soup = BeautifulSoup(html, 'lxml')

        try:
            # Найти контейнер статьи (если указан)
            container_sel = selectors.get('container', '')
            container = soup.select_one(container_sel) if container_sel else soup

            if not container:
                return item

            # Title (точнее, чем из ленты)
            _, title, _ = select_element(container, selectors.get('title', ''))
            if title:
                item = replace(item, title=title)

            # Content (полный текст)
            _, content, _ = select_element(container, selectors.get('content', ''))
            if content:
                # Убираем пустые строки, нормализуем пробелы
                lines = [l.strip() for l in content.split('\n') if l.strip()]
                content = '\n'.join(lines)[:10000]
                item = replace(item, content=content)
                # Description — краткое описание из первых 300 символов
                if not item.description and len(content) > 100:
                    item = replace(item, description=content[:500])

            # Date
            date_elem, date_text, date_attr = select_element(
                container, selectors.get('date', ''))
            if date_text or date_attr:
                published_at = try_parse_date(date_text or date_attr or '')
                if published_at:
                    item = replace(item, published_at=published_at)

            # Author
            _, author, _ = select_element(container, selectors.get('author', ''))
            if author:
                item = replace(item, author=author)

            # Image (из статьи, может быть лучше качеством)
            if not item.image_url:
                _, _, image_url = select_element(container, selectors.get('image', ''))
                if image_url:
                    image_url = urljoin(item.link, image_url)
                    item = replace(item, image_url=image_url)

        except Exception as e:
            logger.debug(f"Ошибка парсинга страницы статьи {item.link}: {e}")

        return item

    # ------------------------------------------------------------------
    # Pagination
    # ------------------------------------------------------------------

    def _get_paginated_urls(self, start_url: str) -> List[str]:
        """
        Получить список URL для парсинга с учётом пагинации.

        Поддерживает:
        - next_button: след. страница по ссылке с селектором
        - url_pattern: шаблон с {page}
        - offset: параметр ?offset=N
        """
        pagination = self.config.pagination
        if not pagination:
            return [start_url]

        ptype = pagination.get('type', 'next_button')
        max_pages = pagination.get('max_pages', 5)
        delay = pagination.get('delay_between_pages', 0)

        urls = [start_url]

        if ptype == 'url_pattern':
            # url_pattern: "https://site.com/page/{page}"
            pattern = pagination.get('url_pattern', '')
            if not pattern or '{page}' not in pattern:
                return urls

            for page_num in range(2, max_pages + 1):
                urls.append(pattern.replace('{page}', str(page_num)))
                if delay:
                    time.sleep(delay)

        elif ptype == 'offset':
            # offset: добавляем ?offset=N к базовому URL
            import urllib.parse
            parsed = urllib.parse.urlparse(start_url)
            query = urllib.parse.parse_qs(parsed.query)
            offset_param = pagination.get('offset_param', 'offset')
            offset_step = pagination.get('offset_step', 20)

            for page_num in range(1, max_pages):
                query[offset_param] = [str(page_num * offset_step)]
                new_query = urllib.parse.urlencode(query, doseq=True)
                new_parsed = parsed._replace(query=new_query)
                urls.append(urllib.parse.urlunparse(new_parsed))
                if delay:
                    time.sleep(delay)

        elif ptype == 'next_button':
            # next_button: ищем ссылку на след. страницу
            next_selector = pagination.get('next_selector', 'a.next')
            current_url = start_url
            pages_found = 1

            while pages_found < max_pages:
                html = self.fetch_page(current_url)
                if not html:
                    break

                soup = BeautifulSoup(html, 'lxml')
                next_elem = soup.select_one(next_selector)

                if not next_elem:
                    break

                next_href = next_elem.get('href', '')
                if not next_href:
                    break

                next_url = urljoin(current_url, next_href)

                # Избегаем циклов
                if next_url in urls:
                    break

                urls.append(next_url)
                pages_found += 1

                if delay:
                    time.sleep(delay)

        return urls

    # ------------------------------------------------------------------
    # Post-processing
    # ------------------------------------------------------------------

    def _apply_post_processing(self, items: List[ParsedNewsItem]) -> List[ParsedNewsItem]:
        """Применить post-processing фильтры."""
        pp = self.config.post_processing
        if not pp:
            return items

        result = []
        for item in items:
            # min_title_length
            min_len = pp.get('min_title_length', 0)
            if min_len and len(item.title) < min_len:
                continue

            # exclude_patterns
            exclude = pp.get('exclude_patterns', [])
            if exclude:
                title_lower = item.title.lower()
                desc_lower = (item.description or '').lower()
                combined = f"{title_lower} {desc_lower}"
                if any(pattern.lower() in combined for pattern in exclude):
                    continue

            # clean_html — убираем HTML-теги из текста
            if pp.get('clean_html', False):
                clean_re = re.compile(r'<[^>]+>')
                if item.title:
                    item = replace(item, title=clean_re.sub('', item.title).strip())
                if item.description:
                    item = replace(item, description=clean_re.sub('', item.description).strip())

            result.append(item)

        return result

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def parse(self, url: Optional[str] = None) -> ParseResult:
        """
        Распарсить сайт (с пагинацией).

        Args:
            url: URL для парсинга (по умолчанию из config)

        Returns:
            ParseResult с новостями, количеством страниц и ошибками
        """
        start_url = url or self.config.url
        result = ParseResult(items=[])

        try:
            urls = self._get_paginated_urls(start_url)
        except Exception as e:
            result.errors.append(f"Ошибка пагинации: {e}")
            urls = [start_url]

        seen_links = set()

        for page_url in urls:
            try:
                items = self._parse_page(page_url)
                items = self._apply_post_processing(items)

                for item in items:
                    if item.link not in seen_links:
                        seen_links.add(item.link)
                        result.items.append(item)

                result.pages_parsed += 1
                logger.debug(f"Страница {page_url}: {len(items)} новостей")

            except Exception as e:
                err_msg = f"Ошибка парсинга {page_url}: {e}"
                result.errors.append(err_msg)
                logger.error(f"❌ {err_msg}")

        # Second stage: fetch each article page for full content
        if self.config.fetch_article and self.config.article_selectors:
            logger.info(f"📄 Загрузка страниц статей ({len(result.items)} новостей)")
            enriched = 0
            for i, item in enumerate(result.items):
                try:
                    item = self.parse_article_page(item)
                    result.items[i] = item
                    if item.content:
                        enriched += 1
                except Exception as e:
                    err_msg = f"Ошибка загрузки статьи {item.link}: {e}"
                    result.errors.append(err_msg)
                    logger.error(f"❌ {err_msg}")

            logger.info(f"📄 Загружено содержимое {enriched}/{len(result.items)} статей")

        logger.info(
            f"📰 Из {start_url} получено {len(result.items)} новостей "
            f"({result.pages_parsed} страниц)"
        )
        return result

    def parse_single_page(self, url: str) -> List[ParsedNewsItem]:
        """Распарсить одну страницу без пагинации."""
        result = self.parse(url)
        return result.items


class WebParserService:
    """Сервис для управления Web парсингом."""

    def __init__(self, timeout: int = 30):
        self.timeout = timeout

    def create_static_parser(self, config: ParserConfig) -> StaticWebParser:
        """Создать статический парсер."""
        return StaticWebParser(config, timeout=self.timeout)

    def parse_site(self, config: ParserConfig) -> ParseResult:
        """Распарсить сайт."""
        parser = self.create_static_parser(config)
        return parser.parse()


# Singleton
_web_parser_service: Optional[WebParserService] = None


def get_web_parser_service() -> WebParserService:
    """Получить экземпляр сервиса."""
    global _web_parser_service
    if _web_parser_service is None:
        _web_parser_service = WebParserService()
    return _web_parser_service
