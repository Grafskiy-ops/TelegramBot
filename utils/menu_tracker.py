import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BufferedInputFile, InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)


class MenuTracker:
    """Помнит последнее «сообщение-меню» в каждом чате.

    Когда отправляется новое меню, старое удаляется, чтобы чат не
    засорялся. При остановке бота удаляются все оставшиеся меню.
    """

    def __init__(self) -> None:
        self._last_message_ids: dict[int, int] = {}

    async def send(
        self,
        bot: Bot,
        chat_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> Message:
        await self._delete_last(bot, chat_id)

        message = await bot.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
        )
        self._last_message_ids[chat_id] = message.message_id
        return message

    async def send_photo(
        self,
        bot: Bot,
        chat_id: int,
        photo: bytes,
        caption: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> Message:
        """Отправляет картинку (из памяти, на диск она не пишется) как новое меню.

        Старое меню удаляется только после успешной отправки: если Telegram
        откажет, у пользователя останется прежнее сообщение."""
        previous = self._last_message_ids.pop(chat_id, None)

        message = await bot.send_photo(
            chat_id=chat_id,
            photo=BufferedInputFile(photo, filename="chart.png"),
            caption=caption,
            reply_markup=reply_markup,
        )
        self._last_message_ids[chat_id] = message.message_id

        if previous is not None:
            await self._delete(bot, chat_id, previous)
        return message

    async def clear(self, bot: Bot) -> None:
        for chat_id in list(self._last_message_ids):
            await self._delete_last(bot, chat_id)

    async def _delete_last(self, bot: Bot, chat_id: int) -> None:
        message_id = self._last_message_ids.pop(chat_id, None)
        if message_id is not None:
            await self._delete(bot, chat_id, message_id)

    @staticmethod
    async def _delete(bot: Bot, chat_id: int, message_id: int) -> None:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except TelegramBadRequest as error:
            logger.debug("Не удалось удалить меню: %s", error)
