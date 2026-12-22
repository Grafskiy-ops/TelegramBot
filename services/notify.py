"""Уведомления разработчику (DEVELOPER_ID): ошибки и завершение работы бота."""

import asyncio
import logging
import traceback
from datetime import datetime

from aiogram import Bot

from config import Settings
from utils.text import esc

logger = logging.getLogger(__name__)

# Лимит Telegram - 4096 символов на сообщение; оставляем запас под заголовок и теги.
_MAX_TRACE = 3200
# Сообщение о завершении отправляется, когда бот уже останавливается:
# не даём сети подвесить выход.
_SEND_TIMEOUT = 15


def _stamp() -> str:
    return datetime.now().strftime("%d.%m.%Y %H:%M:%S")


def format_exception(exc: BaseException) -> str:
    """Хвост traceback (самое важное в конце), обрезанный под лимит Telegram."""
    trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
    if len(trace) > _MAX_TRACE:
        trace = "…\n" + trace[-_MAX_TRACE:]
    return trace


async def notify_developer(bot: Bot, settings: Settings, text: str) -> bool:
    """Отправляет HTML-сообщение в чат DEVELOPER_ID. Никогда не бросает исключений:
    сбой уведомления не должен ломать ни обработку ошибки, ни остановку бота."""
    if settings.developer_id is None:
        return False
    try:
        await asyncio.wait_for(
            bot.send_message(settings.developer_id, text), timeout=_SEND_TIMEOUT
        )
        return True
    except Exception:
        logger.exception("Не удалось отправить сообщение разработчику")
        return False


async def notify_error(
    bot: Bot, settings: Settings, title: str, exc: BaseException
) -> bool:
    text = (
        f"⚠️ <b>{esc(title)}</b>\n"
        f"<i>{_stamp()}</i>\n\n"
        f"<pre>{esc(format_exception(exc))}</pre>"
    )
    return await notify_developer(bot, settings, text)


async def notify_shutdown(
    bot: Bot, settings: Settings, reason: str, exc: BaseException | None = None
) -> bool:
    text = f"🛑 <b>Бот завершил работу</b>\n<i>{_stamp()}</i>\nПричина: {esc(reason)}"
    if exc is not None:
        text += f"\n\n<pre>{esc(format_exception(exc))}</pre>"
    return await notify_developer(bot, settings, text)
