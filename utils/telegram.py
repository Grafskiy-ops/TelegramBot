"""Мелкие обёртки над вызовами Telegram API, которые нужны в нескольких местах."""

import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)


def _is_not_modified(error: TelegramBadRequest) -> bool:
    return "message is not modified" in error.message


async def safe_delete(message: Message) -> None:
    """Удаляет сообщение; если не получилось (уже удалено, слишком старое), молчит."""
    try:
        await message.delete()
    except TelegramBadRequest as error:
        logger.debug("Не удалось удалить сообщение: %s", error)


async def delete_by_id(bot: Bot, chat_id: int, message_id: int) -> None:
    """Удаляет сообщение по id (когда самого объекта Message под рукой нет)."""
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except TelegramBadRequest as error:
        logger.debug("Не удалось удалить сообщение: %s", error)


async def edit_prompt(
    bot: Bot,
    chat_id: int,
    message_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Редактирует «сообщение-меню» по id.

    Нужна там, где ответ приходит текстом/файлом от пользователя (FSM):
    тогда у нас нет callback.message, только сохранённый id.
    Если текст не изменился, Telegram кидает ошибку: её игнорируем.
    """
    try:
        await bot.edit_message_text(
            text=text,
            chat_id=chat_id,
            message_id=message_id,
            reply_markup=reply_markup,
        )
    except TelegramBadRequest as error:
        if not _is_not_modified(error):
            raise


async def edit_callback_message(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> Message | None:
    """Редактирует сообщение, под которым нажали кнопку.

    Возвращает сообщение или None, если оно недоступно (например, слишком старое).
    """
    message = callback.message
    if not isinstance(message, Message):
        logger.warning("Сообщение для callback %s недоступно", callback.id)
        return None

    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as error:
        if not _is_not_modified(error):
            raise
    return message
