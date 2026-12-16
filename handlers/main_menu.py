"""Нажатия на кнопки главного меню (reply-клавиатура).

Все кнопки обрабатываются здесь, в самом первом роутере. Благодаря этому
нажатие на кнопку работает всегда, даже если бот в этот момент ждёт ввод
(сумму, имя, файл): иначе текст кнопки был бы принят за ответ на вопрос.

Новый раздел: добавьте кнопку в keyboards/main_menu.py и сюда
хендлер по образцу существующих.
"""

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardMarkup, Message

from config import Settings

from handlers.finance import keyboards as finance_keyboards
from handlers.finance import texts as finance_texts
from handlers.trading import keyboards as trading_keyboards
from handlers.trading import texts as trading_texts
from handlers.printer import keyboards as printer_keyboards
from handlers.printer import texts as printer_texts
from keyboards.main_menu import FINANCE_BUTTON, PRINTER_BUTTON, TRADING_BUTTON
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


@router.message(F.text == TRADING_BUTTON)
async def open_trading(
    message: Message,
    state: FSMContext,
    bot: Bot,
    menu: MenuTracker,
    settings: Settings,
) -> None:
    await _open_section(
        message, state, bot, menu, settings,
        trading_texts.TRADING_MENU, trading_keyboards.trading_menu(),
    )
