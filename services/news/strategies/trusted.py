"""
Стратегия обработки новостей от доверенных источников.
"""

import logging
from typing import Any

from services.news.strategies.base import NewsProcessingStrategy

logger = logging.getLogger(__name__)


class TrustedSourceStrategy(NewsProcessingStrategy):
    """
    Стратегия для доверенных источников.

    Публикует новость напрямую без модерации и АРА.
    """

    @property
    def name(self) -> str:
        return 'trusted'

    async def process(self, post_id: int, **kwargs: Any) -> None:
        """
        Обработать новость от доверенного источника.

        Args:
            post_id: ID поста
            **kwargs: channel_id, text, category
        """
        channel_id = kwargs.get('channel_id')
        text = kwargs.get('text', '')
        category = kwargs.get('category', '')

        logger.info(f"✅ ДОВЕРЕННЫЙ ИСТОЧНИК! Публикация без модерации (пост ID={post_id})")

        # Получаем пост для форматирования и отправки подписчикам
        post = await self.posts_repo.get(post_id)
        channel_title = ''
        if post and post.channel:
            channel_title = post.channel.name or post.channel.username or ''

        # Подтягиваем данные для ссылок в подвале сообщения
        from services.bot.bot import get_bot_instance_async

        bot_instance = await get_bot_instance_async(wait=True, timeout=10.0)
        bot_username = ''
        publisher_channel_link = ''
        if bot_instance:
            try:
                me = await bot_instance.get_me()
                bot_username = me.username or ''
            except Exception:
                pass

        # Форматируем текст в едином формате срочной новости
        from services.telegram.notification import format_urgent_news_html
        formatted_text = format_urgent_news_html(
            text=text,
            urgency=post.urgency if post else 4,
            category=category,
            bot_username=bot_username,
            publisher_channel_link=publisher_channel_link,
        )

        # Получаем активные каналы публикации с matching категорией
        publishers = await self.publishers_repo.get_all(active_only=True)

        matching_publishers = [
            pub for pub in publishers
            if pub.category and pub.category.lower() == category.lower()
        ] if category else publishers

        published_count = 0

        if matching_publishers and bot_instance:
            # Публикуем в каналы через PublisherService
            from services.bot.handlers.publisher import PublisherService

            publisher_service = PublisherService(bot_instance)
            for pub in matching_publishers:
                try:
                    published = await publisher_service.publish_to_channel(
                        channel_id=pub.channel_id,
                        text=formatted_text
                    )

                    if published:
                        logger.info(f"  ✅ Опубликовано в канал '{pub.title}' (ID={pub.id})")
                        published_count += 1
                        await self.posts_repo.mark_direct_publish(
                            post_id=post_id,
                            publisher_channel_id=pub.id
                        )
                    else:
                        logger.error(
                            f"  ❌ Не удалось опубликовать в канал '{pub.title}' (ID={pub.id})"
                        )

                except Exception as e:
                    logger.error(
                        f"  ❌ Ошибка публикации в канал '{pub.title}' (ID={pub.id}): {e}"
                    )
        elif matching_publishers:
            logger.warning("⚠️ Бот не инициализирован, публикация в каналы невозможна")
        else:
            logger.info(
                f"⚠️ Нет каналов с категорией '{category}'. "
                f"Новость будет отправлена только подписчикам."
            )

        # Отправляем подписчикам (доверенные источники обычно срочные, urgency=post.urgency)
        if published_count > 0 or not matching_publishers:
            await self._notify_subscribers(
                text=text,
                category=category,
                tags=[],
                news_id=post_id,
                urgency=post.urgency if post else 4,
                bot_username=bot_username,
                publisher_channel_link=publisher_channel_link,
            )

        logger.info(
            f"🚀 Пост ID={post_id} опубликован напрямую "
            f"в {published_count} канал(а/ов)"
        )

    async def _notify_subscribers(
        self,
        text: str,
        category: str,
        tags: list,
        news_id: int,
        urgency: int = 4,
        channel_title: str = '',
        bot_username: str = '',
        publisher_channel_link: str = '',
    ):
        """
        Отправить новость подписчикам.

        Args:
            urgency: Срочность (1-5, >=4 — срочная новость)
            channel_title: Название источника
            bot_username: Username бота для ссылки
            publisher_channel_link: Ссылка на канал публикации
        """
        try:
            from services.telegram.notification import NotificationService

            # Singleton подхватит бот автоматически
            notification_service = NotificationService()

            sent_count = await notification_service.notify_subscribers(
                news_text=text,
                category=category,
                tags=tags,
                news_id=news_id,
                urgency=urgency,
                bot_username=bot_username,
                publisher_channel_link=publisher_channel_link,
            )

            if sent_count > 0:
                logger.info(f"📬 Отправлено {sent_count} уведомлений подписчикам")
            else:
                logger.info("ℹ️ Нет подписчиков для отправки")

        except Exception as e:
            logger.error(f"❌ Ошибка отправки новости подписчикам: {e}")
