"""Удаление записей и общий для удаления/редактирования список записей.

Путь: меню -> «Удалить запись» -> Расходы/Доходы -> список с номерами (id)
-> выбор номера -> подтверждение -> запись удалена.
"""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from database import Database
from database.models import TransactionKind
from handlers.finance import keyboards, texts
from handlers.finance.callbacks import (
    DeleteCallback,
    FinanceAction,
    FinanceCallback,
    ListCallback,
    RecordCallback,
    RecordMode,
)
from services import finance as finance_service
from utils.telegram import edit_callback_message

router = Router(name="finance.records")


async def _choose_kind(
    callback: CallbackQuery, state: FSMContext, mode: RecordMode
) -> None:
    await state.clear()
    await edit_callback_message(
        callback, texts.choose_record_kind(mode), keyboards.kind_picker(mode)
    )
    await callback.answer()


@router.callback_query(FinanceCallback.filter(F.action == FinanceAction.DELETE))
async def choose_kind_to_delete(callback: CallbackQuery, state: FSMContext) -> None:
    await _choose_kind(callback, state, RecordMode.DELETE)


@router.callback_query(FinanceCallback.filter(F.action == FinanceAction.EDIT))
async def choose_kind_to_edit(callback: CallbackQuery, state: FSMContext) -> None:
    await _choose_kind(callback, state, RecordMode.EDIT)


@router.callback_query(ListCallback.filter())
async def show_list(
    callback: CallbackQuery,
    callback_data: ListCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()
    await _render_list(
        callback, db, callback_data.mode, callback_data.kind, callback_data.page
    )
    await callback.answer()


async def _render_list(
    callback: CallbackQuery,
    db: Database,
    mode: RecordMode,
    kind: TransactionKind,
    page_number: int,
    notice: str | None = None,
) -> None:
    page = await finance_service.get_records_page(db, kind, page_number)
    await edit_callback_message(
        callback,
        texts.records_list(mode, kind, page, notice),
        keyboards.records_list(mode, kind, page),
    )


# ---- Удаление ----------------------------------------------------------------


@router.callback_query(RecordCallback.filter(F.mode == RecordMode.DELETE))
async def confirm_delete(
    callback: CallbackQuery, callback_data: RecordCallback, db: Database
) -> None:
    record = await finance_service.get_record(db, callback_data.record_id)
    if record is None:
        await callback.answer(texts.RECORD_NOT_FOUND, show_alert=True)
        return

    back_page = await finance_service.page_of_record(db, record)
    await edit_callback_message(
        callback, texts.delete_confirm(record), keyboards.delete_confirm(record, back_page)
    )
    await callback.answer()


@router.callback_query(DeleteCallback.filter())
async def delete_record(
    callback: CallbackQuery, callback_data: DeleteCallback, db: Database
) -> None:
    record = await finance_service.get_record(db, callback_data.record_id)
    if record is None:
        await callback.answer(texts.RECORD_NOT_FOUND, show_alert=True)
        return

    # Страницу запоминаем до удаления: после него вернёмся в то же место списка.
    page_number = await finance_service.page_of_record(db, record)
    deleted = await finance_service.delete_record(db, record.id)

    notice = texts.RECORD_DELETED if deleted else texts.RECORD_NOT_FOUND
    await _render_list(callback, db, RecordMode.DELETE, record.kind, page_number, notice)
    await callback.answer()
