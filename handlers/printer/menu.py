from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import Settings
from database import Database
from handlers.printer import keyboards, texts
from handlers.printer.callbacks import PrinterAction, PrinterCallback
from services.statistics import collect_statistics
from utils.pending import discard_pending_upload
from utils.telegram import edit_callback_message, safe_delete

router = Router(name="printer.menu")


# Открытие раздела по кнопке «🖨 Принтер» обрабатывается в handlers/main_menu.py.


@router.callback_query(PrinterCallback.filter(F.action == PrinterAction.MENU))
async def back_to_menu(
    callback: CallbackQuery, state: FSMContext, settings: Settings
) -> None:
    # Если выходим из запроса цены, принятый PDF уже не нужен.
    await discard_pending_upload(state, settings)
    await state.clear()
    await edit_callback_message(callback, texts.PRINTER_MENU, keyboards.printer_menu())
    await callback.answer()


@router.callback_query(PrinterCallback.filter(F.action == PrinterAction.CLOSE))
async def close_menu(callback: CallbackQuery) -> None:
    if isinstance(callback.message, Message):
        await safe_delete(callback.message)
    await callback.answer()


@router.callback_query(PrinterCallback.filter(F.action == PrinterAction.STATISTICS))
async def show_statistics(callback: CallbackQuery, db: Database) -> None:
    stats = await collect_statistics(db)
    await edit_callback_message(
        callback, texts.statistics(stats), keyboards.back_to_printer_menu()
    )
    await callback.answer()
