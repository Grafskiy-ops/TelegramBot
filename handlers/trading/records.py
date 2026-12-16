"""Список записей и удаление.

Путь: меню -> «Удалить запись» -> список с номерами 1..N -> выбор номера
-> подтверждение -> запись удалена.
"""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from database import Database
from handlers.trading import keyboards, texts
from handlers.trading.callbacks import (
    DeleteCallback,
    ListCallback,
    RecordCallback,
    RecordMode,
    TradingAction,
    TradingCallback,
)
from services import trading as trading_service
from utils.telegram import edit_callback_message

router = Router(name="trading.records")


async def _render_list(
    callback: CallbackQuery,
    db: Database,
    mode: RecordMode,
    page_number: int,
    notice: str | None = None,
) -> None:
    page = await trading_service.get_results_page(db, page_number)
    await edit_callback_message(
        callback,
        texts.records_list(mode, page, notice),
        keyboards.records_list(mode, page),
    )


@router.callback_query(TradingCallback.filter(F.action == TradingAction.DELETE))
async def open_delete_list(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    await state.clear()
    await _render_list(callback, db, RecordMode.DELETE, 0)
    await callback.answer()


@router.callback_query(TradingCallback.filter(F.action == TradingAction.EDIT))
async def open_edit_list(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    await state.clear()
    await _render_list(callback, db, RecordMode.EDIT, 0)
    await callback.answer()


@router.callback_query(ListCallback.filter())
async def show_list(
    callback: CallbackQuery,
    callback_data: ListCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()
    await _render_list(callback, db, callback_data.mode, callback_data.page)
    await callback.answer()


@router.callback_query(RecordCallback.filter(F.mode == RecordMode.DELETE))
async def confirm_delete(
    callback: CallbackQuery, callback_data: RecordCallback, db: Database
) -> None:
    record = await trading_service.get_result(db, callback_data.record_id)
    if record is None:
        await callback.answer(texts.RECORD_NOT_FOUND, show_alert=True)
        return

    back_page = await trading_service.page_of_result(db, record)
    await edit_callback_message(
        callback, texts.delete_confirm(record), keyboards.delete_confirm(record, back_page)
    )
    await callback.answer()


@router.callback_query(DeleteCallback.filter())
async def delete_record(
    callback: CallbackQuery, callback_data: DeleteCallback, db: Database
) -> None:
    record = await trading_service.get_result(db, callback_data.record_id)
    if record is None:
        await callback.answer(texts.RECORD_NOT_FOUND, show_alert=True)
        return

    # Страницу запоминаем до удаления: после него вернёмся в то же место списка.
    page_number = await trading_service.page_of_result(db, record)
    deleted = await trading_service.delete_result(db, record.id)

    notice = texts.RECORD_DELETED if deleted else texts.RECORD_NOT_FOUND
    await _render_list(callback, db, RecordMode.DELETE, page_number, notice)
    await callback.answer()
