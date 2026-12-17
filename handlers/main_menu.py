"""Нажатия на кнопки главного меню (reply-клавиатура).

Все кнопки обрабатываются здесь, в самом первом роутере. Благодаря этому
нажатие на кнопку работает всегда, даже если бот в этот момент ждёт ввод
(сумму, имя, файл): иначе текст кнопки был бы принят за ответ на вопрос.

Новый раздел: добавьте кнопку в keyboards/main_menu.py и сюда
хендлер по образцу существующих.
"""

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import Settings

from handlers.finance import keyboards as finance_keyboards
from handlers.finance import texts as finance_texts
from handlers.printer import keyboards as printer_keyboards
from handlers.printer import texts as printer_texts
from handlers.shopping import keyboards as shopping_keyboards
from handlers.shopping import texts as shopping_texts
from keyboards.main_menu import (
    FINANCE_BUTTON,
    GUITAR_BUTTON,
    PRINTER_BUTTON,
    RECIPES_BUTTON,
    SHOPPING_BUTTON,
)
from utils.menu_tracker import MenuTracker
from utils.pending import discard_pending_upload
from utils.telegram import safe_delete

router = Router(name="main_menu")


async def _open_section(
    message: Message,
    state: FSMContext,
    bot: Bot,
    menu: MenuTracker,
    settings: Settings,
    text: str,
    keyboard: InlineKeyboardMarkup,
) -> None:
    # Сбрасываем незаконченный ввод: иначе следующее сообщение пользователя
    # ушло бы в старый обработчик. Принятый, но не оформленный PDF удаляем.
    await discard_pending_upload(state, settings)
    await state.clear()
    await safe_delete(message)
    await menu.send(bot, message.chat.id, text, keyboard)


@router.message(F.text == PRINTER_BUTTON)
async def open_printer(
    message: Message,
    state: FSMContext,
    bot: Bot,
    menu: MenuTracker,
    settings: Settings,
) -> None:
    await _open_section(
        message, state, bot, menu, settings,
        printer_texts.PRINTER_MENU, printer_keyboards.printer_menu(),
    )


@router.message(F.text == FINANCE_BUTTON)
async def open_finance(
    message: Message,
    state: FSMContext,
    bot: Bot,
    menu: MenuTracker,
    settings: Settings,
) -> None:
    await _open_section(
        message, state, bot, menu, settings,
        finance_texts.FINANCE_MENU, finance_keyboards.finance_menu(),
    )


@router.message(F.text == SHOPPING_BUTTON)
async def open_shopping(
    message: Message,
    state: FSMContext,
    bot: Bot,
    menu: MenuTracker,
    settings: Settings,
) -> None:
    await _open_section(
        message, state, bot, menu, settings,
        shopping_texts.SHOPPING_MENU, shopping_keyboards.shopping_menu(),
    )


# --- Разделы-заготовки: «Рецепты», «Гитара» ---------------------------------
# Пока это только кнопки: нажатие открывает сообщение-заглушку с кнопкой
# «Закрыть». Когда появится функционал, вынесите раздел в пакет
# handlers/<раздел>/ (см. README) и замените здесь хендлер на open_section(...).

SECTION_CLOSE = "section:close"


def _placeholder(title: str) -> str:
    return (
        f"<b>{title}</b>\n"
        "<blockquote>Раздел пока в разработке. Скоро здесь появится функционал.</blockquote>"
    )


def _close_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="🔙 Закрыть", callback_data=SECTION_CLOSE)
    return builder.as_markup()


@router.message(F.text == RECIPES_BUTTON)
async def open_recipes(
    message: Message, state: FSMContext, bot: Bot, menu: MenuTracker, settings: Settings
) -> None:
    await _open_section(
        message, state, bot, menu, settings, _placeholder(RECIPES_BUTTON), _close_keyboard()
    )


@router.message(F.text == GUITAR_BUTTON)
async def open_guitar(
    message: Message, state: FSMContext, bot: Bot, menu: MenuTracker, settings: Settings
) -> None:
    await _open_section(
        message, state, bot, menu, settings, _placeholder(GUITAR_BUTTON), _close_keyboard()
    )


@router.callback_query(F.data == SECTION_CLOSE)
async def close_section(callback: CallbackQuery) -> None:
    if isinstance(callback.message, Message):
        await safe_delete(callback.message)
    await callback.answer()
