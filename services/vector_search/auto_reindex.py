"""
Auto Reindex Service — автоматическая переиндексация векторного поиска.

Особенности:
- Фоновый воркер с очередью на переиндексацию
- LRU-кэш для эмбеддингов (избегает повторных вычислений)
- Одинокий VectorSearchEngine — модель грузится один раз
- Полная переиндексация из БД (posts, rss_news, web_news, generated_news, events)
- Метрики переиндексации
"""

import json
import asyncio
from typing import Optional
from datetime import datetime
from collections import OrderedDict

from services.logging_config import get_logger
from services.vector_search.search_engine import VectorSearchEngine

logger = get_logger(__name__)


class ReindexStats:
    """Статистика переиндексации."""

    def __init__(self):
        self.total_reindexed = 0
        self.last_reindex_time: Optional[datetime] = None
        self.reindex_duration_seconds: float = 0.0
        self.errors_count = 0
        self.cache_hits = 0
        self.cache_misses = 0

    def to_dict(self) -> dict:
        """Конвертировать в словарь."""
        return {
            "total_reindexed": self.total_reindexed,
            "last_reindex_time": self.last_reindex_time.isoformat() if self.last_reindex_time else None,
            "reindex_duration_seconds": round(self.reindex_duration_seconds, 2),
            "errors_count": self.errors_count,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "cache_hit_rate": round(
                self.cache_hits / (self.cache_hits + self.cache_misses) * 100, 2
            ) if (self.cache_hits + self.cache_misses) > 0 else 0.0,
        }


class EmbeddingCache:
    """
    LRU-кэш для эмбеддингов.

    Кэширует вычисленные эмбеддинги для текстов,
    чтобы избежать повторных вычислений.
    """

    def __init__(self, max_size: int = 5000):
        """
        Инициализация кэша эмбеддингов.

        Args:
            max_size: Максимальное количество записей
        """
        self.max_size = max_size
        self._cache: OrderedDict[str, list[float]] = OrderedDict()
        self._hits = 0
        self._misses = 0

    def _evict_if_needed(self):
        """Удалить старые записи при переполнении."""
        while len(self._cache) >= self.max_size:
            self._cache.popitem(last=False)

    def get(self, text_hash: str) -> Optional[list[float]]:
        """
        Получить эмбеддинг из кэша.

        Args:
            text_hash: Хэш текста

        Returns:
            Эмбеддинг или None
        """
        if text_hash not in self._cache:
            self._misses += 1
            return None

        # Переместить в конец (LRU)
        self._cache.move_to_end(text_hash)
        self._hits += 1
        return self._cache[text_hash]

    def set(self, text_hash: str, embedding: list[float]):
        """
        Сохранить эмбеддинг в кэш.

        Args:
            text_hash: Хэш текста
            embedding: Вектор эмбеддинга
        """
        self._evict_if_needed()
        self._cache[text_hash] = embedding

    def stats(self) -> dict:
        """Получить статистику кэша."""
        total = self._hits + self._misses
        return {
            "size": len(self._cache),
            "max_size": self.max_size,
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": round(self._hits / total * 100, 2) if total > 0 else 0.0,
        }

    def clear(self):
        """Очистить кэш."""
        self._cache.clear()
        self._hits = 0
        self._misses = 0


class AutoReindexService:
    """
    Сервис автоматической переиндексации.

    Отслеживает изменения в событиях и постах,
    автоматически переиндексирует при необходимости.
    """

    def __init__(
        self,
        embedding_cache_size: int = 5000,
        reindex_batch_size: int = 50,
    ):
        """
        Инициализация сервиса.

        Args:
            embedding_cache_size: Размер кэша эмбеддингов
            reindex_batch_size: Размер пакета для переиндексации
        """
        self.embedding_cache = EmbeddingCache(embedding_cache_size)
        self.reindex_batch_size = reindex_batch_size
        self.stats = ReindexStats()

        # Очередь на переиндексацию
        self._reindex_queue: asyncio.Queue = asyncio.Queue()
        self._running = False
        self._task: Optional[asyncio.Task] = None

        # ID уже добавленных в очередь (для дедупликации)
        self._pending_ids: Set[str] = set()

        # Единый экземпляр поискового движка — загружает модель один раз
        self._search_engine: Optional[VectorSearchEngine] = None

        logger.info("🔄 AutoReindexService инициализирован")

    async def start(self):
        """Запустить фоновую переиндексацию."""
        if self._running:
            logger.warning("⚠️ AutoReindexService уже запущен")
            return

        self._running = True
        self._task = asyncio.create_task(self._reindex_loop())
        logger.info("🚀 AutoReindexService запущен")

    async def stop(self):
        """Остановить фоновую переиндексацию."""
        if not self._running:
            return

        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

        logger.info("👋 AutoReindexService остановлен")

    async def schedule_reindex(self, item_type: str, item_id: int, data: dict):
        """
        Запланировать переиндексацию элемента.

        Args:
            item_type: Тип элемента ('event', 'post', 'news')
            item_id: ID элемента
            data: Данные для индексации
        """
        key = f"{item_type}_{item_id}"

        if key in self._pending_ids:
            logger.debug(f"⏳ {key} уже в очереди на переиндексацию")
            return

        await self._reindex_queue.put((item_type, item_id, data))
        self._pending_ids.add(key)
        logger.debug(f"📋 {key} добавлен в очередь на переиндексацию")

    async def _reindex_loop(self):
        """Фоновый цикл переиндексации."""
        while self._running:
            try:
                # Получаем задачу из очереди
                item_type, item_id, data = await asyncio.wait_for(
                    self._reindex_queue.get(),
                    timeout=60.0,
                )

                start_time = datetime.now()

                try:
                    await self._reindex_item(item_type, item_id, data)
                    self.stats.total_reindexed += 1
                    self.stats.last_reindex_time = datetime.now()

                    duration = (datetime.now() - start_time).total_seconds()
                    self.stats.reindex_duration_seconds = duration

                    logger.info(
                        f"✅ Переиндексирован {item_type} ID={item_id} "
                        f"(за {duration:.2f}с)"
                    )
                except Exception as e:
                    self.stats.errors_count += 1
                    logger.error(
                        f"❌ Ошибка переиндексации {item_type} ID={item_id}: {e}",
                        exc_info=True,
                    )
                finally:
                    # Удаляем из pending
                    key = f"{item_type}_{item_id}"
                    self._pending_ids.discard(key)
                    self._reindex_queue.task_done()

            except asyncio.TimeoutError:
                # Нет задач в очереди
                pass
            except asyncio.CancelledError:
                logger.info("🛑 AutoReindexService остановлен по запросу")
                break
            except Exception as e:
                logger.error(f"❌ Ошибка в цикле переиндексации: {e}", exc_info=True)
                await asyncio.sleep(1)

    async def _reindex_item(self, item_type: str, item_id: int, data: dict):
        """
        Переиндексировать элемент — записать в ChromaDB.

        Использует единый VectorSearchEngine (один экземпляр = одна загруженная модель).

        Args:
            item_type: Тип элемента
            item_id: ID элемента
            data: Данные для индексации
        """
        # Ленивая инициализация search_engine (загружает модель один раз)
        if self._search_engine is None:
            self._search_engine = VectorSearchEngine()
            logger.info("🔍 VectorSearchEngine создан для AutoReindexService")

        text = self._extract_text(item_type, data)
        if not text:
            logger.warning(f"⚠️ Нет текста для индексации {item_type} ID={item_id}")
            return

        if item_type == 'event':
            context = data.get('context_data', '{}')
            if isinstance(context, str):
                try:
                    context = json.loads(context)
                except (json.JSONDecodeError, TypeError):
                    context = {}
            await self._search_engine.add_event(
                id=f"event_{item_id}",
                text=json.dumps(context, ensure_ascii=False),
                event_category=data.get('event_category', ''),
                post_id=data.get('post_id', 0),
                tags=data.get('tags'),
            )

        elif item_type == 'post':
            await self._search_engine.add_post(
                id=f"post_{item_id}",
                text=text,
                channel_id=data.get('channel_id', 0),
                category=data.get('category', ''),
                urgency=data.get('urgency'),
            )

        elif item_type == 'news':
            await self._search_engine.add_news(
                id=f"news_{item_id}",
                text=text,
                category=data.get('category', ''),
                tags=data.get('tags'),
            )

        else:
            logger.warning(f"⚠️ Неизвестный тип {item_type} для индексации ID={item_id}")

    def _extract_text(self, item_type: str, data: dict) -> str:
        """
        Извлечь текст для индексации из данных.

        Args:
            item_type: Тип элемента
            data: Данные элемента

        Returns:
            Текст для индексации
        """
        if item_type == 'event':
            context = data.get('context_data', {})
            if isinstance(context, str):
                try:
                    context = json.loads(context)
                except (json.JSONDecodeError, TypeError):
                    context = {}
            if isinstance(context, dict):
                return ' '.join(str(v) for v in context.values())
            return str(context)

        elif item_type == 'post':
            return data.get('text', data.get('description', ''))

        elif item_type == 'news':
            title = data.get('title', '')
            text = data.get('text', '')
            return f"{title} {text}".strip()

        return ''

    def _parse_json_field(self, value: Optional[str]) -> list:
        """Спарсить JSON-поле (теги)."""
        if not value:
            return []
        if isinstance(value, list):
            return value
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []

    def get_stats(self) -> dict:
        """Получить статистику переиндексации."""
        return {
            "reindex": self.stats.to_dict(),
            "embedding_cache": self.embedding_cache.stats(),
            "queue_size": self._reindex_queue.qsize(),
            "pending_ids": len(self._pending_ids),
        }

    async def force_reindex_all(self) -> dict:
        """
        Принудительная переиндексация всех данных из БД.

        Собирает все записи из posts, rss_news, web_news, generated_news, events
        и переиндексирует через ChromaDB upsert.

        Returns:
            Статистика переиндексации
        """
        logger.info("🔄 Запуск полной переиндексации из БД...")
        start_time = datetime.now()

        # Собираем данные из БД
        events_list, posts_list, news_list = await self._load_data_from_db()

        total = len(events_list) + len(posts_list) + len(news_list)
        logger.info(
            f"📊 Загружено для переиндексации: "
            f"{len(events_list)} событий, {len(posts_list)} постов, {len(news_list)} новостей "
            f"(всего {total})"
        )

        # Очищаем существующие коллекции перед переиндексацией
        await self._clear_collections()

        # Индексируем напрямую (без очереди — быстрее для batch)
        if self._search_engine is None:
            self._search_engine = VectorSearchEngine()
            logger.info("🔍 VectorSearchEngine создан для полной переиндексации")

        success_count = 0
        error_count = 0

        for event in events_list:
            try:
                await self._reindex_item('event', event['id'], event)
                success_count += 1
            except Exception as e:
                error_count += 1
                logger.error(f"❌ Ошибка индексации события {event['id']}: {e}")

        for post in posts_list:
            try:
                await self._reindex_item('post', post['id'], post)
                success_count += 1
            except Exception as e:
                error_count += 1
                logger.error(f"❌ Ошибка индексации поста {post['id']}: {e}")

        for news_item in news_list:
            try:
                await self._reindex_item('news', news_item['id'], news_item)
                success_count += 1
            except Exception as e:
                error_count += 1
                logger.error(f"❌ Ошибка индексации новости {news_item['id']}: {e}")

        duration = (datetime.now() - start_time).total_seconds()
        logger.info(
            f"✅ Полная переиндексация завершена: "
            f"{success_count} успешно, {error_count} ошибок (за {duration:.2f}с)"
        )

        # Логируем статистику
        if self._search_engine:
            self._search_engine.log_stats()

        return {
            "success_count": success_count,
            "error_count": error_count,
            "total": total,
            "duration_seconds": round(duration, 2),
        }

    async def _load_data_from_db(self) -> tuple[list, list, list]:
        """Загрузить данные для индексации из всех таблиц."""
        from services.database import get_database_service
        from sqlalchemy import select
        from database.models import (
            TelegramPost, GeneratedNews, EventContext, RSSNews, WebNews,
        )

        db_service = get_database_service()
        events_list = []
        posts_list = []
        news_list = []

        async with db_service.session_context() as session:
            # 1. События
            result = await session.execute(select(EventContext))
            for row in result.scalars().all():
                events_list.append({
                    'id': row.id,
                    'post_id': row.post_id or 0,
                    'context_data': row.context_data or '{}',
                    'event_category': row.event_category or '',
                    'tags': self._parse_json_field(row.tags),
                })

            # 2. Посты (Telegram)
            result = await session.execute(select(TelegramPost))
            for row in result.scalars().all():
                posts_list.append({
                    'id': row.id,
                    'text': row.text or '',
                    'channel_id': row.channel_id or 0,
                    'category': row.category or '',
                    'urgency': self._parse_urgency(row.urgency),
                })

            # 3. RSS новости → в posts коллекцию
            result = await session.execute(select(RSSNews))
            for row in result.scalars().all():
                text = f"{row.title} {row.description} {row.content}".strip() if row.title else (row.content or '')
                if text:
                    posts_list.append({
                        'id': row.id,
                        'text': text,
                        'channel_id': row.source_id or 0,
                        'category': row.category or '',
                        'urgency': row.urgency,
                    })

            # 4. Web новости → в posts коллекцию
            result = await session.execute(select(WebNews))
            for row in result.scalars().all():
                text = f"{row.title} {row.description} {row.content}".strip() if row.title else (row.content or '')
                if text:
                    posts_list.append({
                        'id': row.id,
                        'text': text,
                        'channel_id': row.source_id or 0,
                        'category': row.category or '',
                        'urgency': row.urgency,
                    })

            # 5. Сгенерированные новости → в news коллекцию
            result = await session.execute(select(GeneratedNews))
            for row in result.scalars().all():
                news_list.append({
                    'id': row.id,
                    'text': row.text or '',
                    'category': row.category or '',
                    'tags': self._parse_json_field(row.tags),
                })

        return events_list, posts_list, news_list

    def _parse_urgency(self, value) -> Optional[int]:
        """Спарсить urgency (в БД может быть строкой)."""
        if value is None:
            return None
        try:
            return int(value)
        except (ValueError, TypeError):
            return None

    async def _clear_collections(self) -> None:
        """Очистить все коллекции ChromaDB перед полной переиндексацией."""
        try:
            if self._search_engine:
                from services.vector_search.chroma_client import (
                    COLLECTION_EVENTS, COLLECTION_NEWS, COLLECTION_POSTS,
                )
                for col_name in (COLLECTION_EVENTS, COLLECTION_NEWS, COLLECTION_POSTS):
                    col = self._search_engine.vector_store.get_collection(col_name)
                    count = col.count()
                    if count > 0:
                        col.delete(where=None)  # Удаляет все
                        logger.info(f"🗑️ Очищена коллекция '{col_name}' ({count} записей)")
        except Exception as e:
            logger.warning(f"⚠️ Не удалось очистить коллекции: {e}")


# Глобальный экземпляр (singleton)
_auto_reindex_service: Optional[AutoReindexService] = None


def get_auto_reindex_service() -> AutoReindexService:
    """Получить глобальный сервис переиндексации."""
    global _auto_reindex_service
    if _auto_reindex_service is None:
        _auto_reindex_service = AutoReindexService()
    return _auto_reindex_service


async def start_auto_reindex():
    """Запустить автопереиндексацию."""
    service = get_auto_reindex_service()
    await service.start()


async def stop_auto_reindex():
    """Остановить автопереиндексацию."""
    service = get_auto_reindex_service()
    await service.stop()
