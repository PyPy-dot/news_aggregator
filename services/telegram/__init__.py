"""
Telegram services package.

Модули для работы с Telegram:
- connection: Подключение к Telegram
- listener: Мониторинг каналов
- notification: Уведомления

Примечание: CategorizationService удалён — используйте services/categorization/ напрямую.
"""

from services.telegram.notification import (
    NotificationService,
    format_urgent_news_html,
)

__all__ = [
    'NotificationService',
    'format_urgent_news_html',
]
