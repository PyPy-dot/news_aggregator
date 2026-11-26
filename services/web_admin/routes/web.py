"""
Web Admin — управление Web источниками парсинга.

Маршруты (prefix="/web" задаётся в app.py):

HTML:
- GET    /                  — страница визуального редактора
- GET    /page              — alias для страницы (обратная совместимость)

REST API (через api_router, prefix="/api"):
- GET    /api/sources       — список всех источников
- GET    /api/sources/{id}  —详情 источника
- POST   /api/sources       — создать источник
- PUT    /api/sources/{id}  — обновить источник
- DELETE /api/sources/{id}  — удалить источник
- POST   /api/sources/{id}/parse    — ручной парсинг
- POST   /api/sources/{id}/toggle   — переключить активность
- GET    /api/news          — список Web новостей
- POST   /api/test-parse    — тестовый парсинг по URL + селекторам
- POST   /api/validate-selectors — проверить селекторы на странице
- POST   /api/fetch-page   — получить HTML страницы (для preview)
- POST   /api/analyze-page — DOM-анализ + автодетект кандидатов
"""

import json
import logging
from datetime import datetime
from typing import Any, Dict, Optional, List

from fastapi import APIRouter, HTTPException, Query, Depends, Request
from fastapi.responses import JSONResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from bs4 import BeautifulSoup, Tag
from pathlib import Path

from services.database import get_database_service
from database import RepositoryFactory
from database.models import WebSource, WebNews
from services.web.parser import (
    ParserConfig, ParseResult, ParsedNewsItem, try_parse_date,
    get_web_parser_service, select_element,
)

logger = logging.getLogger(__name__)

# router — HTML-страницы (без /api префикса)
router = APIRouter()

# api_router — REST-эндпоинты (подключается с prefix="/api")
api_router = APIRouter()

# Templates
_BASE_DIR = Path(__file__).parent.parent
_templates = Jinja2Templates(directory=str(_BASE_DIR / "templates"))


# =============================================================================
# HTML-страницы
# =============================================================================

@router.get('/page', response_class=HTMLResponse)
async def web_page(
    request: Request,
    user: dict = Depends(
        __import__('services.web_admin.auth_dependency', fromlist=['get_required_user']).get_required_user
    ),
):
    """HTML страница визуального редактора Web-парсера."""
    from services.web_admin.config import get_version
    return _templates.TemplateResponse(
        request=request,
        name="web.html",
        context={"user": user, "version": get_version()},
    )


@router.get('/', response_class=HTMLResponse)
async def web_page_root(
    request: Request,
    user: dict = Depends(
        __import__('services.web_admin.auth_dependency', fromlist=['get_required_user']).get_required_user
    ),
):
    """Главная страница Web парсинга (путь /web → этот роут)."""
    from services.web_admin.config import get_version
    return _templates.TemplateResponse(
        request=request,
        name="web.html",
        context={"user": user, "version": get_version()},
    )


# =============================================================================
# Источники — список
# =============================================================================

@api_router.get('/')
async def list_web_root() -> Dict[str, Any]:
    """Алиас для GET /web/api/ → список источников."""
    return await list_web()


@api_router.get('/sources')
async def list_web() -> Dict[str, Any]:
    """Получить список всех Web источников."""
    db_service = get_database_service()
    async with db_service.session_context() as session:
        factory = RepositoryFactory(session)
        sources_repo = factory.web_sources()
        news_repo = factory.web_news()

        sources = await sources_repo.get_active(limit=200)

        # Считаем новости для каждого источника
        from sqlalchemy import func, select
        news_counts_result = await session.execute(
            select(WebNews.source_id, func.count(WebNews.id))
            .group_by(WebNews.source_id)
        )
        news_counts = {row[0]: row[1] for row in news_counts_result.all()}

        unprocessed_result = await session.execute(
            select(WebNews.source_id, func.count(WebNews.id))
            .where(WebNews.processed == False)
            .group_by(WebNews.source_id)
        )
        unprocessed_counts = {row[0]: row[1] for row in unprocessed_result.all()}

        # Последняя новость по каждому источнику (для «когда нашёл»)
        last_news_result = await session.execute(
            select(WebNews.source_id, func.max(WebNews.created_at))
            .group_by(WebNews.source_id)
        )
        last_news_map = {row[0]: row[1] for row in last_news_result.all()}

        result = []
        for s in sources:
            # Бейджи по parser_config: article-парсинг / пагинация / черновик
            has_article = False
            has_pagination = False
            is_draft = False
            if s.parser_config:
                try:
                    cfg = json.loads(s.parser_config)
                    has_article = bool(cfg.get('article_selectors') and cfg.get('fetch_article'))
                    has_pagination = bool(cfg.get('pagination'))
                    is_draft = bool(cfg.get('draft')) or not cfg.get('selectors')
                except json.JSONDecodeError:
                    pass

            result.append({
                'id': s.id,
                'name': s.name,
                'url': s.url,
                'category': s.category or '',
                'is_active': s.is_active,
                'last_checked': s.last_checked.isoformat() if s.last_checked else None,
                'check_interval_minutes': s.check_interval_minutes,
                'total_news': news_counts.get(s.id, 0),
                'unprocessed': unprocessed_counts.get(s.id, 0),
                'created_at': s.created_at.isoformat() if s.created_at else None,
                'has_article': has_article,
                'has_pagination': has_pagination,
                'draft': is_draft,
                'last_news_at': last_news_map.get(s.id).isoformat()
                                if last_news_map.get(s.id) else None,
            })

        return {'web_sources': result}


# =============================================================================
# Источник —详情
# =============================================================================

@api_router.get('/sources/{source_id}')
async def get_source(source_id: int) -> Dict[str, Any]:
    """Получить详情 источника (для модалки редактирования)."""
    db_service = get_database_service()
    async with db_service.session_context() as session:
        from sqlalchemy import select as sa_select
        result = await session.execute(
            sa_select(WebSource).where(WebSource.id == source_id)
        )
        source = result.scalar_one_or_none()

        if not source:
            raise HTTPException(status_code=404, detail="Источник не найден")

        parser_config = None
        if source.parser_config:
            try:
                parser_config = json.loads(source.parser_config)
            except json.JSONDecodeError:
                parser_config = {'raw': source.parser_config}

        return {
            'id': source.id,
            'name': source.name,
            'url': source.url,
            'category': source.category or '',
            'description': source.description or '',
            'parser_config': parser_config,
            'is_active': source.is_active,
            'check_interval_minutes': source.check_interval_minutes,
            'last_checked': source.last_checked.isoformat() if source.last_checked else None,
            'created_at': source.created_at.isoformat() if source.created_at else None,
        }


# =============================================================================
# Источник — обновление
# =============================================================================

@api_router.put('/sources/{source_id}')
async def update_source(source_id: int, request_body: dict) -> Dict[str, Any]:
    """Обновить источник."""
    db_service = get_database_service()
    async with db_service.session_context() as session:
        from sqlalchemy import select as sa_select
        result = await session.execute(
            sa_select(WebSource).where(WebSource.id == source_id)
        )
        source = result.scalar_one_or_none()

        if not source:
            raise HTTPException(status_code=404, detail="Источник не найден")

        if 'name' in request_body:
            source.name = request_body['name'].strip()
        if 'url' in request_body:
            new_url = request_body['url'].strip()
            # Проверяем уникальность URL
            existing_result = await session.execute(
                sa_select(WebSource).where(WebSource.url == new_url, WebSource.id != source_id)
            )
            if existing_result.scalar_one_or_none():
                raise HTTPException(status_code=400, detail=f"Источник с URL {new_url} уже существует")
            source.url = new_url
        if 'category' in request_body:
            source.category = request_body['category'].strip() or None
        if 'description' in request_body:
            source.description = request_body['description'].strip() or None
        if 'parser_config' in request_body:
            config = request_body['parser_config']
            if isinstance(config, dict):
                config['selectors'] = config.get('selectors', {})
                if not config['selectors'].get('article'):
                    raise HTTPException(status_code=400, detail="Селектор 'article' обязателен")
                if not config['selectors'].get('title'):
                    raise HTTPException(status_code=400, detail="Селектор 'title' обязателен")
                if not config['selectors'].get('link'):
                    raise HTTPException(status_code=400, detail="Селектор 'link' обязателен")
                source.parser_config = json.dumps(config, ensure_ascii=False)
            else:
                raise HTTPException(status_code=400, detail="parser_config должен быть объектом")
        if 'check_interval_minutes' in request_body:
            source.check_interval_minutes = int(request_body['check_interval_minutes'])

        await session.commit()

        return {'success': True, 'id': source.id}


# =============================================================================
# Источник — создание
# =============================================================================

@api_router.post('/sources')
async def create_web_source(request_body: dict) -> Dict[str, Any]:
    """Создать новый Web источник."""
    name = request_body.get('name', '').strip()
    url = request_body.get('url', '').strip()
    parser_config = request_body.get('parser_config', '{}')
    category = request_body.get('category', 'Общее') or 'Общее'
    description = request_body.get('description', '') or ''
    check_interval_minutes = request_body.get('check_interval_minutes', 60)

    if not name or not url:
        raise HTTPException(status_code=400, detail="Имя и URL обязательны")

    # Валидация parser_config
    if isinstance(parser_config, str):
        try:
            config_dict = json.loads(parser_config)
        except json.JSONDecodeError as e:
            raise HTTPException(status_code=400, detail=f"Невалидный JSON в parser_config: {e}")
    else:
        config_dict = parser_config
        parser_config = json.dumps(config_dict, ensure_ascii=False)

    # Черновик (без селекторов) — допустим: пользователь донастроит в редакторе
    selectors = config_dict.get('selectors', {})
    is_draft = bool(config_dict.get('draft')) or not selectors
    if not is_draft:
        if not selectors.get('article'):
            raise HTTPException(status_code=400, detail="Селектор 'article' обязателен")
        if not selectors.get('title'):
            raise HTTPException(status_code=400, detail="Селектор 'title' обязателен")
        if not selectors.get('link'):
            raise HTTPException(status_code=400, detail="Селектор 'link' обязателен")

    db_service = get_database_service()
    async with db_service.session_context() as session:
        factory = RepositoryFactory(session)
        sources_repo = factory.web_sources()

        existing = await sources_repo.get_by_url(url)
        if existing:
            raise HTTPException(status_code=400, detail=f"Источник с URL {url} уже существует")

        source = await sources_repo.create_source(
            name=name,
            url=url,
            parser_config=parser_config,
            category=category,
            description=description,
            check_interval_minutes=check_interval_minutes,
        )

        return {'id': source.id, 'name': source.name, 'url': source.url}


# =============================================================================
# Ручной парсинг
# =============================================================================

@api_router.post('/sources/{source_id}/parse')
async def parse_source(source_id: int) -> Dict[str, Any]:
    """Запустить ручной парсинг источника."""
    from services.web.processor import WebProcessorService

    db_service = get_database_service()
    async with db_service.session_context() as session:
        factory = RepositoryFactory(session)

        web_processor = WebProcessorService(repo_factory=factory)
        received, added = await web_processor.parse_source(source_id)

        return {
            'source_id': source_id,
            'received': received,
            'added': added,
        }


@api_router.post('/sources/{source_id}/toggle')
async def toggle_source(source_id: int) -> Dict[str, Any]:
    """Переключить активность источника."""
    db_service = get_database_service()
    async with db_service.session_context() as session:
        factory = RepositoryFactory(session)
        sources_repo = factory.web_sources()

        ok = await sources_repo.toggle_active(source_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Источник не найден")

        return {'success': True}


@api_router.delete('/sources/{source_id}')
async def delete_source(source_id: int) -> Dict[str, Any]:
    """Удалить источник."""
    db_service = get_database_service()
    async with db_service.session_context() as session:
        factory = RepositoryFactory(session)
        sources_repo = factory.web_sources()

        ok = await sources_repo.delete_source(source_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Источник не найден")

        return {'success': True}


# =============================================================================
# Новости источника
# =============================================================================

@api_router.get('/news')
async def list_web_news(
    limit: int = Query(50, le=200),
    processed: Optional[bool] = None,
    source_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Получить список Web новостей."""
    db_service = get_database_service()
    async with db_service.session_context() as session:
        factory = RepositoryFactory(session)
        news_repo = factory.web_news()

        if processed is None:
            items = await news_repo.get_unprocessed(limit=limit)
        else:
            from sqlalchemy import select as sa_select, desc as sa_desc
            stmt = (
                sa_select(news_repo.model)
                .where(news_repo.model.processed == processed)
                .order_by(sa_desc(news_repo.model.created_at))
                .limit(limit)
            )
            if source_id:
                stmt = stmt.where(news_repo.model.source_id == source_id)
            result = await session.execute(stmt)
            items = result.scalars().all()

        return {
            'web_news': [
                {
                    'id': n.id,
                    'title': n.title,
                    'link': n.link,
                    'category': n.category,
                    'urgency': n.urgency,
                    'processed': n.processed,
                    'source_id': n.source_id,
                    'created_at': n.created_at.isoformat() if n.created_at else None,
                }
                for n in items
            ]
        }


# =============================================================================
# Тестовый парсинг и валидация
# =============================================================================

@api_router.post('/fetch-page')
async def fetch_page(request_body: dict) -> Dict[str, Any]:
    """
    Получить HTML страницы (для preview в GUI).

    Body: { "url": "https://...", "timeout": 15 }
    """
    url = request_body.get('url', '').strip()
    timeout = request_body.get('timeout', 15)

    if not url:
        return {'success': False, 'error': 'URL не указан'}

    # Базовая валидация URL
    if not url.startswith(('http://', 'https://')):
        return {'success': False, 'error': 'URL должен начинаться с http:// или https://'}

    try:
        import requests as req
        session = req.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                          '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })

        response = session.get(url, timeout=timeout)
        response.raise_for_status()
        response.encoding = response.apparent_encoding or response.encoding
        html = response.text

        # Обрезаем для передачи по сети (ограничим до 500KB)
        if len(html) > 500_000:
            html = html[:500_000]

        return {
            'success': True,
            'html': html,
            'url': url,
            'status_code': response.status_code,
            'truncated': len(response.text) > 500_000,
        }

    except Exception as e:
        logger.error(f"Ошибка загрузки страницы {url}: {e}")
        return {'success': False, 'error': str(e), 'url': url}


@api_router.post('/validate-selectors')
async def validate_selectors(request_body: dict) -> Dict[str, Any]:
    """
    Проверить CSS-селекторы на странице.

    Body: {
        "url": "https://...",
        "selectors": {
            "article": "div.news-item",
            "title": "h2 a",
            "link": "h2 a::attr(href)",
            "description": "p.summary",
            "date": "time",
            "author": "span.author",
            "image": "img::attr(src)"
        }
    }

    Returns: {
        "success": true,
        "total_matches": 15,
        "preview": [
            {"title": "...", "link": "...", "description": "...", ...}
        ],
        "selector_stats": {
            "article": {"found": 15},
            "title": {"found": 15, "empty": 0},
            ...
        }
    }
    """
    url = request_body.get('url', '').strip()
    selectors = request_body.get('selectors', {})

    # Optional: second-stage article selectors validated against a separate URL
    article_url = request_body.get('article_url', '').strip()
    article_selectors = request_body.get('article_selectors', {})
    # Normalize article_selectors keys: frontend sends container/title/content/date/author/image
    # (without "article_" prefix thanks to getArticleFieldSelectors())

    if not url:
        return {'success': False, 'error': 'URL не указан'}
    if not selectors.get('article'):
        return {'success': False, 'error': 'Селектор "article" обязателен'}
    if not selectors.get('title'):
        return {'success': False, 'error': 'Селектор "title" обязателен'}
    if not selectors.get('link'):
        return {'success': False, 'error': 'Селектор "link" обязателен'}

    # Загружаем страницу
    try:
        import requests as req
        session = req.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                          '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })
        response = session.get(url, timeout=15)
        response.raise_for_status()
        response.encoding = response.apparent_encoding or response.encoding
        html = response.text
    except Exception as e:
        return {'success': False, 'error': f'Не удалось загрузить страницу: {e}'}

    soup = BeautifulSoup(html, 'lxml')

    # Считаем совпадения для article
    try:
        articles = soup.select(selectors['article'])
    except Exception as e:
        return {'success': False, 'error': f'Ошибка селектора "article": {e}'}

    if not articles:
        return {
            'success': True,
            'total_matches': 0,
            'preview': [],
            'selector_stats': {
                'article': {'found': 0, 'error': 'Ноль совпадений — проверьте селектор'}
            },
            'hint': 'Попробуйте другие селекторы: div, article, li, .post, .news-item, [class*="article"]',
        }

    # Анализируем каждый селектор внутри article
    selector_stats = {'article': {'found': len(articles)}}
    preview_items = []

    # Селекторы для извлечения (content — для article-страниц)
    extract_fields = ['title', 'link', 'description', 'content', 'date', 'author', 'image']

    for field in extract_fields:
        sel = selectors.get(field)
        if not sel:
            continue

        field_found = 0
        field_empty = 0
        field_errors = 0

        for article_elem in articles:
            try:
                elem, text_val, attr_val = select_element(article_elem, sel)
                if elem:
                    field_found += 1
                    if not text_val and not attr_val:
                        field_empty += 1
                else:
                    field_errors += 1
            except Exception:
                field_errors += 1

        selector_stats[field] = {
            'found': field_found,
            'empty': field_empty,
            'errors': field_errors,
        }

    # Строим preview (до 100 элементов для визуального редактора)
    from urllib.parse import urljoin

    for article_elem in articles[:100]:
        item = {}
        for field in extract_fields:
            sel = selectors.get(field)
            if not sel:
                continue
            try:
                elem, text_val, attr_val = select_element(article_elem, sel)
                if field == 'link' and (attr_val or text_val):
                    val = attr_val or text_val
                    val = urljoin(url, val)
                    item[field] = val
                elif field == 'date' and (text_val or attr_val):
                    raw = text_val or attr_val
                    parsed = try_parse_date(raw)
                    item[field] = {
                        'raw': raw,
                        'parsed': parsed.isoformat() if parsed else None,
                    }
                else:
                    val = text_val or attr_val
                    # content can be long — allow more room for preview
                    max_len = 1500 if field == 'content' else 200
                    item[field] = val[:max_len] if val else None
            except Exception:
                item[field] = None

        preview_items.append(item)

    # --- Second stage: validate article_selectors against article_url ---
    article_stats = {}
    article_preview = {}
    if article_url and article_selectors:
        try:
            response2 = session.get(article_url, timeout=15)
            response2.raise_for_status()
            response2.encoding = response2.apparent_encoding or response2.encoding
            article_soup = BeautifulSoup(response2.text, 'lxml')

            # Find the article container
            container_sel = article_selectors.get('container', '')
            if container_sel:
                container = article_soup.select_one(container_sel)
                if container:
                    article_preview['container'] = True
                    article_stats['container'] = {'found': 1}

                    # Validate each inner selector
                    for field in ['title', 'content', 'date', 'author', 'image']:
                        sel = article_selectors.get(field)
                        if not sel:
                            continue
                        try:
                            elem, text_val, attr_val = select_element(container, sel)
                            found = bool(elem)
                            empty = found and not text_val and not attr_val

                            article_stats[field] = {'found': 1 if found else 0, 'empty': 1 if empty else 0}

                            if found and (text_val or attr_val):
                                val = text_val or attr_val
                                if field == 'date':
                                    parsed = try_parse_date(val)
                                    article_preview[field] = {
                                        'raw': val,
                                        'parsed': parsed.isoformat() if parsed else None,
                                    }
                                elif field == 'image':
                                    article_preview[field] = urljoin(article_url, val)
                                elif field == 'content':
                                    article_preview[field] = val[:1500] if val else None
                                else:
                                    article_preview[field] = val[:200] if val else None
                        except Exception as e:
                            article_stats[field] = {'found': 0, 'errors': 1}
                else:
                    article_stats['container'] = {'found': 0, 'error': 'Container not found'}
        except Exception as e:
            article_stats['_error'] = str(e)

    # Enrich preview items with article data if available
    if article_preview:
        for item in preview_items[:1]:  # enrich only the first item (sample)
            for field, val in article_preview.items():
                if field != 'container' and val is not None:
                    item[f'article_{field}'] = val

    result = {
        'success': True,
        'total_matches': len(articles),
        'preview': preview_items,
        'selector_stats': selector_stats,
        'url': url,
    }
    if article_stats:
        result['article_stats'] = article_stats
        result['article_preview'] = article_preview

    return result


@api_router.post('/test-parse')
async def test_parse(request_body: dict) -> Dict[str, Any]:
    """
    Тестовый парсинг по URL + селекторам (без сохранения).

    Body: {
        "url": "https://...",
        "category": "Технологии",
        "selectors": { "article": "...", "title": "...", ... },
        "pagination": { "type": "next_button", ... },
        "headers": { ... },
        "post_processing": { ... }
    }

    Returns: { "success": true, "items": [...], "pages_parsed": N, "errors": [...] }
    """
    url = request_body.get('url', '').strip()
    category = request_body.get('category', 'Общее') or 'Общее'
    selectors = request_body.get('selectors', {})
    pagination = request_body.get('pagination')
    headers = request_body.get('headers')
    post_processing = request_body.get('post_processing')
    article_selectors = request_body.get('article_selectors')
    fetch_article = request_body.get('fetch_article', False)

    if not url:
        return {'success': False, 'error': 'URL не указан'}

    if not selectors.get('article') or not selectors.get('title') or not selectors.get('link'):
        return {'success': False, 'error': 'Селекторы article, title и link обязательны'}

    config = ParserConfig(
        name='test',
        url=url,
        category=category,
        selectors=selectors,
        pagination=pagination,
        headers=headers,
        post_processing=post_processing,
        article_selectors=article_selectors,
        fetch_article=fetch_article,
    )

    parser_service = get_web_parser_service()
    parser = parser_service.create_static_parser(config)
    result: ParseResult = parser.parse(url)

    # Сериализуем результат
    items = []
    for item in result.items:
        item_dict = {
            'title': item.title,
            'link': item.link,
            'description': (item.description or '')[:300],
            'content': (item.content or '')[:2000],
            'author': item.author,
            'published_at': item.published_at.isoformat() if item.published_at else None,
            'image_url': item.image_url,
            'category': item.category,
        }
        items.append(item_dict)

    return {
        'success': len(result.items) > 0 or not result.errors,
        'items': items,
        'total': len(result.items),
        'pages_parsed': result.pages_parsed,
        'errors': result.errors[:10],
    }


# =============================================================================
# Анализ страницы — DOM-дерево + автодетект селекторов
# =============================================================================

_SKIP_TAGS = {'script', 'style', 'noscript', 'link', 'meta', 'head', 'br', 'hr', 'input', 'button'}
_MAX_TREE_DEPTH = 12
_MAX_CHILDREN = 50
_TEXT_PREVIEW_LEN = 80


def _build_dom_tree(
    element,
    depth: int = 0,
    parent_selector: str = '',
    max_depth: int = _MAX_TREE_DEPTH,
) -> Optional[Dict[str, Any]]:
    """
    Построить упрощённое DOM-дерево для визуализации.

    Пропускает script/style/мета, обрезаем по глубине,
    дедупликация повторяющихся детей.
    """
    if depth > max_depth:
        return None

    if not isinstance(element, Tag):
        return None

    tag = element.name
    if tag in _SKIP_TAGS:
        return None

    # Получаем классы и id
    classes = element.get('class', [])
    if isinstance(classes, list):
        classes = [str(c) for c in classes]
    else:
        classes = [str(classes)]

    elem_id = element.get('id')

    # Строим CSS-селектор
    selector_parts = []
    if tag:
        selector_parts.append(tag)
    if elem_id:
        selector_parts[-1] += f'#{elem_id}'
    if classes:
        selector_parts[-1] += '.'.join([''] + classes)

    css_selector = f' {parent_selector} > {selector_parts[-1]}' if parent_selector else selector_parts[-1]
    css_selector = css_selector.strip()

    # Текстовое содержимое
    text = element.get_text(strip=True)
    text_preview = text[:_TEXT_PREVIEW_LEN] if text else None

    # Рекурсивно строим детей
    children = []
    skipped_count = 0

    for child in element.children:
        if not isinstance(child, Tag):
            continue
        child_tree = _build_dom_tree(child, depth + 1, css_selector, max_depth)
        if child_tree:
            children.append(child_tree)
        else:
            skipped_count += 1

    # Дедупликация: если > 3 одинаковых по структуре — показываем до 3 + счётчик
    if len(children) > 3:
        # Группируем по (tag, classes)
        groups: Dict[str, list] = {}
        for c in children:
            key = f"{c['tag']}{'.' + '.'.join(c.get('classes', [])) if c.get('classes') else ''}"
            if key not in groups:
                groups[key] = []
            groups[key].append(c)

        deduped = []
        duplicates_info = []
        for key, group in groups.items():
            if len(group) > 3:
                deduped.extend(group[:3])
                duplicates_info.append({'key': key, 'total': len(group), 'shown': 3})
            else:
                deduped.extend(group)

        if len(deduped) > _MAX_CHILDREN:
            deduped = deduped[:_MAX_CHILDREN]

        children = deduped

    return {
        'tag': tag or '#text',
        'classes': classes if classes else None,
        'id': elem_id or None,
        'attrs': dict(list(element.attrs.items())[:5]),  # первые 5 атрибутов
        'text_preview': text_preview,
        'css_selector': css_selector,
        'children': children[:_MAX_CHILDREN],
        'children_count': len(children),
        'skipped': skipped_count,
        'duplicates': duplicates_info if len(children) > 3 else None,
    }


def _find_container_candidates(soup: BeautifulSoup) -> List[Dict[str, Any]]:
    """
    Найти кандидаты на контейнер новости — повторяющиеся элементы
    содержащие заголовки и ссылки.
    """
    candidates = []

    # Ищем по типичным паттернам
    patterns = [
        ('article', 'article'),
        ('div[class*="news"]', 'div'),
        ('div[class*="post"]', 'div'),
        ('div[class*="article"]', 'div'),
        ('div[class*="card"]', 'div'),
        ('div[class*="item"]', 'div'),
        ('li[class*="news"]', 'li'),
        ('li[class*="post"]', 'li'),
        ('a[class*="news"]', 'a'),       # <a class="news-item"> — контейнер = ссылка
        ('a[class*="post"]', 'a'),
        ('.news-item', 'class'),
        ('.post-item', 'class'),
        ('.article', 'class'),
        ('.card', 'class'),
    ]

    for pattern, _ in patterns:
        try:
            elements = soup.select(pattern)
        except Exception:
            continue

        if len(elements) < 2:
            continue

        # Проверяем, содержат ли заголовки и ссылки
        # scores: list of (score, flags_dict) — flags сохраняем для 'reason' кандидата
        scores = []
        for elem in elements[:10]:  # проверяем первые 10
            has_heading = bool(elem.select_one('h1, h2, h3, h4, h5, h6'))
            has_link = bool(elem.select_one('a[href]'))
            has_text = len(elem.get_text(strip=True)) > 10
            has_img = bool(elem.select_one('img'))

            # Self-reference: контейнер сам является ссылкой с контентом
            is_link_container = (
                elem.name == 'a'
                and elem.get('href')
                and elem.get('href') not in ('', '#')
                and (has_img or has_heading or has_text)
            )

            if is_link_container and (has_heading or has_img):
                score = 0.95
                reason = 'container is <a href> (self-ref)'
            elif has_heading and has_link:
                score = 0.9
                reason = 'has heading + link'
            elif has_link and has_text:
                score = 0.7
                reason = 'has link + text'
            elif has_heading and has_text:
                score = 0.6
                reason = 'has heading + text'
            else:
                score = 0.3
                reason = 'weak match'

            scores.append((score, {
                'has_heading': has_heading,
                'has_link': has_link,
                'is_link_container': is_link_container,
                'reason': reason,
            }))

        avg_score = sum(s for s, _ in scores) / len(scores) if scores else 0

        if avg_score >= 0.5:
            # Формируем селектор
            sample = elements[0]
            cls = sample.get('class', [])
            if isinstance(cls, list):
                cls = ' '.join(str(c) for c in cls if c)

            sel = f"{sample.name}"
            if cls:
                # Берём первый значимый класс
                for c in cls.split():
                    if c and len(c) > 2 and c not in ('col', 'row', 'container', 'wrapper', 'flex', 'grid'):
                        sel += f".{c}"
                        break

            # Флаги и причина — по dominant strategy (максимальный score среди первых 10).
            # Self-ref-контейнер (<a href>) не требует внутренних heading/link —
            # поэтому has_heading/has_link отражают стратегию, а не DOM-факт.
            dom_score, dom_flags = max(scores, key=lambda t: t[0]) if scores else (0, {})
            reason = dom_flags.get('reason', '')
            is_link_container = dom_flags.get('is_link_container', False)
            if is_link_container:
                has_heading = has_link = False  # self-ref: внутренние не нужны
            else:
                # Обычный контейнер: берём фактические флаги доминирующего элемента
                has_heading = dom_flags.get('has_heading', False)
                has_link = dom_flags.get('has_link', False)

            candidates.append({
                'selector': sel,
                'count': len(elements),
                'confidence': round(avg_score, 2),
                'sample_text': elements[0].get_text(strip=True)[:60] if elements else '',
                'reason': reason,
                'has_heading': has_heading,
                'has_link': has_link,
                'is_link_container': is_link_container,
            })

    # Убираем дубликаты и сортируем
    seen = set()
    unique = []
    for c in candidates:
        if c['selector'] not in seen:
            seen.add(c['selector'])
            unique.append(c)

    unique.sort(key=lambda x: (-x['confidence'], -x['count']))
    return unique[:5]


def _find_inner_candidates(
    container: Tag,
    field_name: str,
) -> List[Dict[str, Any]]:
    """
    Найти кандидатов на внутренний элемент внутри контейнера.

    Поддерживает self-reference: если контейнер сам является целевым элементом
    (напр. <a class="news-item" href="..."> — контейнер = ссылка), возвращает
    соответствующий кандидат.
    """
    results = []

    if field_name == 'title':
        # Заголовки
        for sel in ['h1, h2, h3, h4, h5, h6', 'h1 a, h2 a, h3 a, h4 a']:
            for elem in container.select(sel):
                text = elem.get_text(strip=True)
                if 5 < len(text) < 200:
                    parent_sel = _get_relative_selector(container, elem)
                    results.append({
                        'selector': parent_sel,
                        'sample': text[:60],
                        'length': len(text),
                        'strategy': 'semantic tag',
                    })

        # Fallback: span с title-like классами (.news-title, .title, etc.)
        if not results:
            for sel in ['.news-title, .title, .post-title, h1 b, h2 b, h3 b']:
                for elem in container.select(sel):
                    text = elem.get_text(strip=True)
                    if 5 < len(text) < 200:
                        results.append({
                            'selector': _get_relative_selector(container, elem),
                            'sample': text[:60],
                            'length': len(text),
                            'strategy': 'fallback',
                        })

    elif field_name == 'link':
        # Self-reference: контейнер сам является <a href="...">
        if container.name == 'a' and container.get('href'):
            href = container.get('href', '')
            if href and href not in ('#', ''):
                results.append({
                    'selector': '::attr(href)',
                    'sample': href[:60],
                    'self_ref': True,
                    'strategy': 'self-ref',
                })

        # Дочерние ссылки
        for elem in container.select('a[href]'):
            # Пропускаем сам контейнер (уже обработан выше)
            if elem is container:
                continue
            href = elem.get('href', '')
            if href and href not in ('#', ''):
                parent_sel = _get_relative_selector(container, elem) + '::attr(href)'
                results.append({
                    'selector': parent_sel,
                    'sample': href[:60],
                    'strategy': 'semantic tag',
                })

    elif field_name == 'date':
        # Семантические элементы
        for elem in container.select('time, [datetime], [pubdate]'):
            text = elem.get_text(strip=True) or elem.get('datetime', '')
            if text:
                if elem.get('datetime'):
                    results.append({
                        'selector': _get_relative_selector(container, elem) + '::attr(datetime)',
                        'sample': elem.get('datetime')[:40],
                        'strategy': 'semantic attr',
                    })
                results.append({
                    'selector': _get_relative_selector(container, elem),
                    'sample': text[:40],
                    'strategy': 'semantic tag',
                })

        # Классы-датчики: .news-date, .date, .post-date, .published, time
        for sel in ['.news-date, .date, .post-date, .published, .time, [class*="date"]']:
            for elem in container.select(sel):
                text = elem.get_text(strip=True)
                if text and len(text) < 50:
                    results.append({
                        'selector': _get_relative_selector(container, elem),
                        'sample': text[:40],
                        'strategy': 'class pattern',
                    })

    elif field_name == 'description':
        for sel in ['p', '.summary', '.excerpt', '.description', '.news-text', 'div']:
            for elem in container.select(sel):
                text = elem.get_text(strip=True)
                if 20 < len(text) < 500:
                    results.append({
                        'selector': _get_relative_selector(container, elem),
                        'sample': text[:60],
                        # 'p' — семантический тег, остальные — class-паттерны
                        'strategy': 'semantic tag' if sel == 'p' else 'class pattern',
                    })
                    break  # один на селектор

    elif field_name == 'image':
        # Изображения внутри контейнера
        for elem in container.select('img'):
            src = elem.get('src') or elem.get('data-src')
            if src and src not in ('', '#'):
                results.append({
                    'selector': _get_relative_selector(container, elem) + '::attr(src)',
                    'sample': src[:60],
                    'strategy': 'semantic attr',
                })
                break  # первое изображение

        # Fallback: img внутри .preview / .thumbnail
        if not results:
            for sel in ['.preview img', '.thumbnail img', '.featured img']:
                elem = container.select_one(sel)
                if elem:
                    src = elem.get('src') or elem.get('data-src')
                    if src:
                        results.append({
                            'selector': f'{sel}::attr(src)',
                            'sample': src[:60],
                            'strategy': 'fallback',
                        })
                        break

    elif field_name == 'author':
        for sel in ['.author, [class*="author"], .byline, [rel="author"]']:
            for elem in container.select(sel):
                text = elem.get_text(strip=True)
                if 2 < len(text) < 100:
                    results.append({
                        'selector': _get_relative_selector(container, elem),
                        'sample': text[:40],
                        'strategy': 'class pattern',
                    })

    # Дедупликация
    seen = set()
    unique = []
    for r in results:
        if r['selector'] not in seen:
            seen.add(r['selector'])
            unique.append(r)

    return unique[:5]


def _get_css_selector(elem: Tag) -> str:
    """Получить CSS-селектор для элемента (через родителей до root)."""
    parts = []
    current = elem
    max_ancestors = 3

    for _ in range(max_ancestors):
        if not isinstance(current, Tag) or not current.parent:
            break

        tag = current.name
        cls = current.get('class', [])
        if isinstance(cls, list):
            cls = [str(c) for c in cls]
        elem_id = current.get('id')

        s = tag
        if elem_id:
            s += f'#{elem_id}'
        elif cls:
            for c in cls:
                if c and len(c) > 2 and c not in ('col', 'row', 'flex', 'grid'):
                    s += f'.{c}'
                    break

        parts.append(s)
        current = current.parent

    parts.reverse()
    return ' > '.join(parts) if parts else '*'


def _get_relative_selector(container: Tag, elem: Tag) -> str:
    """
    Построить CSS-селектор от container до elem (включительно).

    Результат работает при container.select_one(result) —
    в отличие от _get_css_selector(), не включает родителей контейнера.
    """
    # Build path from elem up to container
    path = []
    current = elem
    while isinstance(current, Tag) and current is not container:
        tag = current.name
        cls = current.get('class', [])
        if isinstance(cls, list):
            cls = [str(c) for c in cls]
        elem_id = current.get('id')

        s = tag
        if elem_id:
            s += f'#{elem_id}'
        elif cls:
            for c in cls:
                if c and len(c) > 2 and c not in ('col', 'row', 'flex', 'grid'):
                    s += f'.{c}'
                    break

        path.append(s)
        current = current.parent

    if not path:
        return '.'  # elem IS the container

    path.reverse()
    return ' > '.join(path)


@api_router.post('/analyze-page')
async def analyze_page(request_body: dict) -> Dict[str, Any]:
    """
    Проанализировать страницу для визуального редактора парсера.

    Body: { "url": "https://...", "timeout": 15 }

    Returns:
    {
        "success": true,
        "dom_tree": { "tag": "body", "children": [...] },
        "candidates": {
            "container": [{"selector": "article.news-item", "count": 15, "confidence": 0.9}],
            "title": [...],
            "link": [...],
            "description": [...],
            "date": [...]
        },
        "page_info": {"url": "...", "title": "...", "size_kb": 45}
    }
    """
    url = request_body.get('url', '').strip()
    timeout = request_body.get('timeout', 15)

    if not url:
        return {'success': False, 'error': 'URL не указан'}
    if not url.startswith(('http://', 'https://')):
        return {'success': False, 'error': 'URL должен начинаться с http:// или https://'}

    # Загружаем страницу
    try:
        import requests as req
        session = req.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                          '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })
        response = session.get(url, timeout=timeout)
        response.raise_for_status()
        response.encoding = response.apparent_encoding or response.encoding
        html = response.text
    except Exception as e:
        return {'success': False, 'error': f'Не удалось загрузить страницу: {e}'}

    soup = BeautifulSoup(html, 'lxml')

    # Информация о странице
    page_title = ''
    title_tag = soup.select_one('title')
    if title_tag:
        page_title = title_tag.get_text(strip=True)

    # Строим DOM-дерево из <body> (или <html> если body нет)
    body = soup.find('body') or soup
    dom_tree = _build_dom_tree(body, depth=0, parent_selector='')

    # Автодетект кандидатов
    candidates = {}

    # Контейнеры
    container_candidates = _find_container_candidates(soup)
    candidates['container'] = container_candidates

    # Внутренние элементы — анализируем лучший контейнер
    best_container = container_candidates[0] if container_candidates else None

    if best_container:
        container_selector = best_container['selector']
        containers = soup.select(container_selector)
        if containers:
            first_container = containers[0]
            candidates['title'] = _find_inner_candidates(first_container, 'title')
            candidates['link'] = _find_inner_candidates(first_container, 'link')
            candidates['description'] = _find_inner_candidates(first_container, 'description')
            candidates['date'] = _find_inner_candidates(first_container, 'date')
            candidates['image'] = _find_inner_candidates(first_container, 'image')
            candidates['author'] = _find_inner_candidates(first_container, 'author')
    else:
        for key in ['title', 'link', 'description', 'date', 'image', 'author']:
            candidates[key] = []

    return {
        'success': True,
        'dom_tree': dom_tree,
        'candidates': candidates,
        'page_info': {
            'url': url,
            'title': page_title,
            'size_kb': round(len(html) / 1024, 1),
        },
        # HTML в ответе — чтобы фронтенд не дублировал запрос fetch-page (F3-2)
        'html': html[:500_000],
        'truncated': len(html) > 500_000,
    }


@api_router.post('/analyze-article')
async def analyze_article(request_body: dict) -> Dict[str, Any]:
    """
    Проанализировать страницу статьи (second stage).

    Body: { "url": "https://site.com/news/123...", "timeout": 15 }

    Returns DOM-дерево + кандидатов для article_selectors:
    container, title, content, date, author, image.
    """
    url = request_body.get('url', '').strip()
    timeout = request_body.get('timeout', 15)

    if not url:
        return {'success': False, 'error': 'URL не указан'}
    if not url.startswith(('http://', 'https://')):
        return {'success': False, 'error': 'URL должен начинаться с http:// или https://'}

    try:
        import requests as req
        session = req.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                          '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })
        response = session.get(url, timeout=timeout)
        response.raise_for_status()
        response.encoding = response.apparent_encoding or response.encoding
        html = response.text
    except Exception as e:
        return {'success': False, 'error': f'Не удалось загрузить страницу: {e}'}

    soup = BeautifulSoup(html, 'lxml')

    page_title = ''
    title_tag = soup.select_one('title')
    if title_tag:
        page_title = title_tag.get_text(strip=True)

    body = soup.find('body') or soup
    dom_tree = _build_dom_tree(body, depth=0, parent_selector='')

    # Для страницы статьи ищем контейнер статьи + контент
    candidates = {}

    # Контейнер статьи — типичные паттерны
    article_patterns = [
        'article',
        '[class*="article"]',
        '[class*="post"]',
        '[class*="newsview"]',
        '[class*="content"]',
        '[id*="article"]',
        '[id*="content"]',
        '[id="text"]',
        '#text',
        '.fullnews',
    ]

    article_container = None
    for pat in article_patterns:
        try:
            elem = soup.select_one(pat)
        except Exception:
            continue
        if elem and len(elem.get_text(strip=True)) > 100:
            article_container = elem
            break

    if article_container:
        # CSS selector for container
        container_sel = _get_css_selector(article_container)
        candidates['container'] = [{
            'selector': container_sel,
            'count': 1,
            'confidence': 0.9,
            'sample_text': article_container.get_text(strip=True)[:60],
        }]

        # Find inner candidates
        for field in ['title', 'content', 'date', 'author', 'image']:
            candidates[field] = _find_inner_candidates(article_container, field)

        # Special: content — ищем div с текстом статьи (#text, .newsview-text, .article-body)
        if not candidates.get('content'):
            for sel in ['#text, .newsview-text, .article-body, .post-content, .entry-content']:
                content_elem = article_container.select_one(sel)
                if content_elem and len(content_elem.get_text(strip=True)) > 50:
                    candidates['content'] = [{
                        'selector': _get_relative_selector(article_container, content_elem),
                        'sample': content_elem.get_text(strip=True)[:1500],
                    }]

        if not candidates.get('content'):
            candidates['content'] = []
    else:
        candidates['container'] = []
        for key in ['title', 'content', 'date', 'author', 'image']:
            candidates[key] = []

    return {
        'success': True,
        'dom_tree': dom_tree,
        'candidates': candidates,
        'page_info': {
            'url': url,
            'title': page_title,
            'size_kb': round(len(html) / 1024, 1),
        },
        # HTML в ответе — чтобы фронтенд не дублировал запрос fetch-page (F3-2)
        'html': html[:500_000],
        'truncated': len(html) > 500_000,
    }
