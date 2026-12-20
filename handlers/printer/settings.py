"""Настройки раздела «Принтер»: режим цены работы и цена за лист."""

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from handlers.printer import keyboards, texts
from handlers.printer.callbacks import (
    PrinterAction,
    PrinterCallback,
    SettingsAction,
    SettingsCallback,
)
from handlers.printer.states import ChangePricePerPage
from services import printer_settings as settings_service
from services.numbers import format_number
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="printer.settings")


async def _show_settings(
    callback: CallbackQuery, db: Database, notice: str | None = None
) -> None:
    current = await settings_service.get_settings(db)
    await edit_callback_message(
        callback,
        texts.settings_text(current, notice),
        keyboards.settings_menu(current),
    )


@router.callback_query(PrinterCallback.filter(F.action == PrinterAction.SETTINGS))
async def open_settings(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    # Сюда же ведёт «Назад» из запроса цены: сбрасываем незаконченный ввод.
    await state.clear()
    await _show_settings(callback, db)
    await callback.answer()


@router.callback_query(
    SettingsCallback.filter(F.action == SettingsAction.TOGGLE_WORK_PRICE)
)
async def toggle_work_price(callback: CallbackQuery, db: Database) -> None:
    await settings_service.toggle_manual_work_price(db)
    await _show_settings(callback, db)
    await callback.answer()


@router.callback_query(
    SettingsCallback.filter(F.action == SettingsAction.TOGGLE_SHEET_PRICE)
)
async def toggle_sheet_price(callback: CallbackQuery, db: Database) -> None:
    await settings_service.toggle_manual_sheet_price(db)
    await _show_settings(callback, db)
    await callback.answer()


@router.callback_query(SettingsCallback.filter(F.action == SettingsAction.CHANGE_PRICE))
async def ask_new_price(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    current = await settings_service.get_settings(db)
    message = await edit_callback_message(
        callback,
        f"{texts.PRICE_PER_PAGE_PROMPT}\nСейчас: {format_number(current.price_per_page)}",
        keyboards.back_to_settings(),
    )
    if message is not None:
        await state.set_state(ChangePricePerPage.waiting_for_price)
        await state.update_data(prompt_message_id=message.message_id)
    await callback.answer()


@router.message(ChangePricePerPage.waiting_for_price, F.text)
async def process_new_price(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    prompt_id: int = data["prompt_message_id"]
    chat_id = message.chat.id

    try:
        price = settings_service.parse_price(message.text, allow_zero=False)
    except ValueError:
        current = await settings_service.get_settings(db)
        await edit_prompt(
            bot, chat_id, prompt_id,
            f"{texts.PRICE_PER_PAGE_ERROR}{texts.PRICE_PER_PAGE_PROMPT}\n"
            f"Сейчас: {format_number(current.price_per_page)}",
            keyboards.back_to_settings(),
        )
        return

    updated = await settings_service.set_price_per_page(db, price)
    await state.clear()
    await edit_prompt(
        bot, chat_id, prompt_id,
        texts.settings_text(updated, f"✅ Цена за лист изменена: {format_number(price)}"),
        keyboards.settings_menu(updated),
    )
