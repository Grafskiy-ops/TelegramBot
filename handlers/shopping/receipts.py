"""Чеки: год -> месяц -> дата -> чек.

Чек - все товары, купленные (отмеченные) в один день в завершённых покупках.
Если чеки есть только за один год, выбор года пропускается.
"""

from datetime import date

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from database import Database
from database import shopping as repo
from handlers.shopping import keyboards, texts
from handlers.shopping.callbacks import (
    ReceiptCallback,
    ReceiptLevel,
    ShopAction,
    ShopCallback,
)
from services import shopping as service
from utils.telegram import edit_callback_message

router = Router(name="shopping.receipts")


async def _show_years(callback: CallbackQuery, db: Database) -> None:
    dates = await repo.get_receipt_dates(db.conn)
    if not dates:
        await edit_callback_message(callback, texts.NO_RECEIPTS, keyboards.back_to_menu())
        return

    years = sorted({d.year for d in dates})
    if len(years) == 1:  # год один: выбирать нечего
        await _show_months(callback, db, years[0])
        return
    await edit_callback_message(callback, texts.choose_year(), keyboards.receipt_years(years))


async def _show_months(callback: CallbackQuery, db: Database, year: int) -> None:
    dates = await repo.get_receipt_dates(db.conn)
    several_years = len({d.year for d in dates}) > 1
    await edit_callback_message(
        callback,
        texts.choose_month(year),
        keyboards.receipt_months(year, several_years=several_years),
    )


@router.callback_query(ShopCallback.filter(F.action == ShopAction.RECEIPTS))
async def open_receipts(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    await state.clear()
    await _show_years(callback, db)
    await callback.answer()


@router.callback_query(ReceiptCallback.filter(F.level == ReceiptLevel.YEARS))
async def choose_year(callback: CallbackQuery, db: Database) -> None:
    await _show_years(callback, db)
    await callback.answer()


@router.callback_query(ReceiptCallback.filter(F.level == ReceiptLevel.MONTHS))
async def choose_month(
    callback: CallbackQuery, callback_data: ReceiptCallback, db: Database
) -> None:
    await _show_months(callback, db, callback_data.year)
    await callback.answer()


@router.callback_query(ReceiptCallback.filter(F.level == ReceiptLevel.DAYS))
async def choose_day(
    callback: CallbackQuery, callback_data: ReceiptCallback, db: Database
) -> None:
    year, month = callback_data.year, callback_data.month
    days = [
        d for d in await repo.get_receipt_dates(db.conn)
        if d.year == year and d.month == month
    ]
    if not days:
        await callback.answer("За этот месяц чеков нет.")
        return
    await edit_callback_message(
        callback, texts.choose_day(year, month), keyboards.receipt_days(days, year)
    )
    await callback.answer()


@router.callback_query(ReceiptCallback.filter(F.level == ReceiptLevel.VIEW))
async def view_receipt(
    callback: CallbackQuery, callback_data: ReceiptCallback, db: Database
) -> None:
    try:
        day = date(callback_data.year, callback_data.month, callback_data.day)
    except ValueError:
        await callback.answer()
        return
    receipt = await service.get_receipt(db, day)
    await edit_callback_message(
        callback, texts.receipt(receipt), keyboards.receipt_view(day)
    )
    await callback.answer()
