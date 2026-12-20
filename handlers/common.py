import tempfile
from datetime import datetime
from pathlib import Path

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import FSInputFile, Message

from config import Settings
from database import Database
from keyboards.main_menu import get_main_menu
from utils.pending import discard_pending_upload
from utils.telegram import safe_delete
from utils.text import esc

router = Router(name="common")


def build_welcome(user_name: str, developer_name: str = "") -> str:
    """Приветственное сообщение (HTML). Имена приходят от пользователей,
    поэтому экранируются."""
    text = (
        f"👋 <b>Привет, {esc(user_name)}!</b>\n"
        "Я твой личный бот-помощник. Всё нужное в меню внизу 👇\n"
        "\n"
        "🖨 <b>Принтер</b>\n"
        "<blockquote>Работы и клиенты, оплата и долги, расходы, статистика</blockquote>\n"
        "\n"
        "💼 <b>Финансы</b>\n"
        "<blockquote>Личные доходы и расходы, статистика за любой период</blockquote>\n"
        "\n"
        "🛒 <b>Список покупок</b>\n"
        "<blockquote>Товары, отметка купленного, цены и чеки</blockquote>\n"
        "\n"
        "🍳 <b>Рецепты</b>, 🎸 <b>Гитара</b>\n"
        "<blockquote>Новые разделы — скоро наполнятся</blockquote>\n"
        "\n"
        "💾 /backup — прислать копию базы данных"
    )
    if developer_name:
        text += f"\n\n<i>✨ Создатель: {esc(developer_name)}</i>"
    return text


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, settings: Settings) -> None:
    await discard_pending_upload(state, settings)
    await state.clear()
    await safe_delete(message)

    user_name = message.from_user.full_name if message.from_user else ""
    await message.answer(
        build_welcome(user_name, settings.developer_name),
        reply_markup=get_main_menu(),
    )


@router.message(Command("backup"))
async def cmd_backup(message: Message, db: Database) -> None:
    """Присылает свежую копию базы данных файлом.

    Копия согласованная (VACUUM INTO), даже если бот сейчас работает с базой.
    PDF-файлы работ в неё не входят, но у каждой работы хранится file_id файла в
    Telegram, поэтому «Получить работу» работает и без папки storage/.
    """
    await safe_delete(message)

    # Копию делаем во временной папке: в чат она уходит файлом, на диске не копится.
    with tempfile.TemporaryDirectory() as temp_dir:
        path = Path(temp_dir) / f"database_{datetime.now():%Y-%m-%d_%H-%M-%S}.db"
        await db.backup_to(path)
        await message.answer_document(
            FSInputFile(path),
            caption=(
                "💾 Резервная копия базы данных.\n"
                "PDF-файлы работ в неё не входят: бот присылает их по file_id из "
                "Telegram (у старых работ — из папки storage)."
            ),
        )
