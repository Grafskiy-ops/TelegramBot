"""Единственное, что делает сам бот в чате: приветствие.

Никаких кнопок и меню в чате нет — вся работа происходит в Mini App
(он открывается кнопкой «Открыть» рядом с полем ввода, см. main.py).

Приветствие приходит только в двух случаях:
  * при самом первом запуске бота (его отправляет main.py, см. send_first_launch_welcome);
  * в ответ на команду /start (сама команда при этом удаляется из чата).
Остальные сообщения бот не комментирует.
"""

import logging

from aiogram import Bot, Router
from aiogram.filters import CommandStart
from aiogram.types import Message, ReplyKeyboardRemove

from config import Settings
from utils.text import esc

logger = logging.getLogger(__name__)

router = Router(name="welcome")

# Файл-отметка «приветствие уже отправлено». Лежит в storage/ рядом с базой,
# поэтому переживает перезапуски и обновления бота.
WELCOME_MARKER = "welcome_sent"


def build_welcome(user_name: str, developer_name: str = "") -> str:
    """Приветственное сообщение (HTML). Имена приходят от пользователей,
    поэтому экранируются."""
    text = (
        f"👋 <b>Привет, {esc(user_name or 'друг')}!</b>\n\n"
        "Рад видеть тебя! Здесь собраны инструменты для дел, финансов и повседневных задач.\n\n"
        "📲 Открой Mini App кнопкой <b>«Открыть»</b> рядом с полем ввода — всё управление там.\n\n"
        "🖨 <b>Принтер</b> · клиенты, PDF-работы, оплаты и расходы\n"
        "💰 <b>Финансы</b> · доходы, расходы и статистика\n"
        "🛒 <b>Покупки</b> · список, каталог, цены и чеки\n"
        "✅ <b>Задачи и привычки</b> · планы и отметки\n"
        "🍳 <b>Рецепты</b> · ингредиенты, шаги и таймер\n"
        "🏋️ <b>Тренировки</b> · планы и история занятий\n"
        "🎸 <b>Гитара</b> · песни и инструменты для практики\n\n"
        "Нажми на нужный раздел — и можно начинать."
    )
    if developer_name:
        text += f"\n\n<i>✨ Создатель: {esc(developer_name)}</i>"
    return text


def _marker(settings: Settings):
    return settings.storage_dir / WELCOME_MARKER


def mark_welcome_sent(settings: Settings) -> None:
    """Запоминает, что приветствие уже было, чтобы не слать его при каждом запуске."""
    try:
        settings.storage_dir.mkdir(parents=True, exist_ok=True)
        _marker(settings).touch()
    except OSError:
        logger.exception("Не удалось сохранить отметку о приветствии")


async def send_first_launch_welcome(bot: Bot, settings: Settings) -> None:
    """Отправляет приветствие владельцу при самом первом запуске бота.

    Если отметка уже есть - ничего не делает. Если отправить не удалось (например,
    владелец ещё ни разу не открывал чат с ботом и Telegram это запрещает),
    отметка не ставится и следующий запуск попробует снова; /start работает всегда.
    """
    if _marker(settings).exists():
        return
    try:
        chat = await bot.get_chat(settings.admin_id)
        user_name = chat.full_name or ""
    except Exception:
        user_name = ""
    try:
        await bot.send_message(
            settings.admin_id,
            build_welcome(user_name, settings.developer_name),
            reply_markup=ReplyKeyboardRemove(),
        )
    except Exception:
        logger.warning(
            "Не удалось отправить приветствие при первом запуске "
            "(откройте чат с ботом и отправьте /start).",
            exc_info=True,
        )
        return
    mark_welcome_sent(settings)


@router.message(CommandStart())
async def start(message: Message, settings: Settings) -> None:
    """Команда /start: удаляем само сообщение с командой и присылаем приветствие.

    ReplyKeyboardRemove убирает старое меню с кнопками, если оно ещё осталось
    в чате от прежней версии бота.
    """
    user_name = message.from_user.full_name if message.from_user else ""
    try:
        await message.delete()
    except Exception:
        # Например, прошло больше 48 часов или нет прав: приветствие всё равно нужно.
        logger.warning("Не удалось удалить сообщение с командой /start", exc_info=True)
    await message.answer(
        build_welcome(user_name, settings.developer_name),
        reply_markup=ReplyKeyboardRemove(),
    )
    mark_welcome_sent(settings)
