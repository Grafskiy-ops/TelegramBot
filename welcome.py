"""Единственное, что делает сам бот в чате: приветствие.

Никаких кнопок и меню в чате нет — вся работа происходит в Mini App
(он открывается кнопкой «Открыть» рядом с полем ввода, см. main.py).
"""

from aiogram import Router
from aiogram.types import Message, ReplyKeyboardRemove

from config import Settings
from utils.text import esc

router = Router(name="welcome")


def build_welcome(user_name: str, developer_name: str = "") -> str:
    """Приветственное сообщение (HTML). Имена приходят от пользователей,
    поэтому экранируются."""
    text = (
        f"👋 <b>Привет, {esc(user_name)}!</b>\n"
        "Это твой личный помощник. Вся работа происходит в приложении — "
        "в чате ничего нажимать не нужно.\n"
        "\n"
        "📲 <b>Как открыть</b>\n"
        "<blockquote>Нажми кнопку «Открыть» слева от поля ввода сообщения.</blockquote>\n"
        "\n"
        "Что внутри:\n"
        "🖨 <b>Принтер</b> — работы и PDF, клиенты, оплаты и долги, расходы\n"
        "💼 <b>Финансы</b> — доходы и расходы, статистика за любой период\n"
        "🛒 <b>Покупки</b> — список, база товаров, цены, чеки и карты магазинов\n"
        "⚙️ <b>Настройки</b> — тема, цена за лист и резервная копия базы"
    )
    if developer_name:
        text += f"\n\n<i>✨ Создатель: {esc(developer_name)}</i>"
    return text


@router.message()
async def welcome(message: Message, settings: Settings) -> None:
    """Любое сообщение владельца (включая /start) получает приветствие.

    ReplyKeyboardRemove убирает старое меню с кнопками, если оно ещё осталось
    в чате от прежней версии бота.
    """
    user_name = message.from_user.full_name if message.from_user else ""
    await message.answer(
        build_welcome(user_name, settings.developer_name),
        reply_markup=ReplyKeyboardRemove(),
    )
