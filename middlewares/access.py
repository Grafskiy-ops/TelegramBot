import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, User

logger = logging.getLogger(__name__)


class AdminOnlyMiddleware(BaseMiddleware):
    """Пропускает только владельца бота. Остальные обновления игнорируются.

    Бот личный, но username бота может узнать кто угодно, поэтому без этой
    проверки любой мог бы добавлять работы и удалять данные.
    """

    def __init__(self, admin_id: int) -> None:
        self._admin_id = admin_id

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")

        if user is None or user.id != self._admin_id:
            logger.warning("Доступ запрещён: user_id=%s", user.id if user else None)
            return None

        return await handler(event, data)
