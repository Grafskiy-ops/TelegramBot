"""Чеки: год -> месяц -> дата -> чек.

Чек - все товары, купленные (отмеченные) в один день в завершённых покупках.
Если чеки есть только за один год, выбор года пропускается.
"""

from datetime import date

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from database import shopping as repo
from handlers.shopping import keyboards, texts
from handlers.shopping.callbacks import (
    ReceiptCallback,
    ReceiptItemAction,
    ReceiptItemCallback,
    ReceiptLevel,
    ShopAction,
    ShopCallback,
)
from handlers.shopping.states import ShoppingEditReceiptPrice
from services import shopping as service
from services.pagination import paginate
from utils.telegram import edit_callback_message, edit_prompt, safe_delete
from utils.text import esc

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


async def _render_receipt(
    callback: CallbackQuery,
    db: Database,
    day: date,
    page_number: int = 0,
    notice: str | None = None,
) -> None:
    receipt = await service.get_receipt(db, day)
    if not receipt.items:
        # Все строки чека удалены: возвращаемся к датам месяца.
        days = [
            d for d in await repo.get_receipt_dates(db.conn)
            if (d.year, d.month) == (day.year, day.month)
        ]
        if days:
            await edit_callback_message(
                callback,
                texts.with_notice(notice, texts.choose_day(day.year, day.month)),
                keyboards.receipt_days(days, day.year),
            )
        else:
            await _show_years(callback, db)
        return
    page = paginate(receipt.items, page_number)
    await edit_callback_message(
        callback, texts.receipt(receipt, page, notice), keyboards.receipt_view(day, page)
    )


@router.callback_query(ReceiptCallback.filter(F.level == ReceiptLevel.VIEW))
async def view_receipt(
    callback: CallbackQuery,
    callback_data: ReceiptCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()  # сюда же ведёт «Назад» из запроса новой цены
    try:
        day = date(callback_data.year, callback_data.month, callback_data.day)
    except ValueError:
        await callback.answer()
        return
    await _render_receipt(callback, db, day, callback_data.page)
    await callback.answer()


# ---- Правка строки чека -----------------------------------------------------------


async def _show_item_card(
    callback: CallbackQuery, db: Database, item_id: int, page: int
) -> bool:
    item = await repo.get_receipt_item(db.conn, item_id)
    if item is None:
        await callback.answer(texts.RECEIPT_ITEM_GONE, show_alert=True)
        return False
    await edit_callback_message(
        callback, texts.receipt_item(item), keyboards.receipt_item_card(item, page)
    )
    return True


@router.callback_query(
    ReceiptItemCallback.filter(F.action == ReceiptItemAction.OPEN)
)
async def open_receipt_item(
    callback: CallbackQuery,
    callback_data: ReceiptItemCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()  # сюда же ведёт «Назад» из запроса новой цены
    if await _show_item_card(callback, db, callback_data.item_id, callback_data.page):
        await callback.answer()


@router.callback_query(
    ReceiptItemCallback.filter(F.action == ReceiptItemAction.EDIT)
)
async def ask_receipt_price(
    callback: CallbackQuery,
    callback_data: ReceiptItemCallback,
    state: FSMContext,
    db: Database,
) -> None:
    item = await repo.get_receipt_item(db.conn, callback_data.item_id)
    if item is None:
        await callback.answer(texts.RECEIPT_ITEM_GONE, show_alert=True)
        return
    message = await edit_callback_message(
        callback,
        texts.ask_receipt_price(item),
        keyboards.back_to_receipt_item(item.id, callback_data.page),
    )
    if message is not None:
        await state.set_state(ShoppingEditReceiptPrice.waiting_for_price)
        await state.set_data(
            {
                "item_id": item.id,
                "page": callback_data.page,
                "prompt_message_id": message.message_id,
            }
        )
    await callback.answer()


@router.message(ShoppingEditReceiptPrice.waiting_for_price, F.text)
async def process_receipt_price(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)
    data = await state.get_data()
    item_id: int = data["item_id"]
    page: int = data["page"]
    prompt_id: int = data["prompt_message_id"]

    item = await repo.get_receipt_item(db.conn, item_id)
    if item is None:
        await state.clear()
        await edit_prompt(
            bot, message.chat.id, prompt_id, texts.RECEIPT_ITEM_GONE,
            keyboards.back_to_menu(),
        )
        return

    try:
        price = service.parse_price(message.text)
    except ValueError:
        await edit_prompt(
            bot, message.chat.id, prompt_id,
            texts.PRICE_ERROR + texts.ask_receipt_price(item),
            keyboards.back_to_receipt_item(item_id, page),
        )
        return

    await service.change_receipt_price(db, item_id, price)
    await state.clear()
    updated = await repo.get_receipt_item(db.conn, item_id)
    await edit_prompt(
        bot, message.chat.id, prompt_id,
        texts.with_notice("✅ Цена изменена.", texts.receipt_item(updated)),
        keyboards.receipt_item_card(updated, page),
    )


@router.callback_query(
    ReceiptItemCallback.filter(F.action == ReceiptItemAction.CLEAR)
)
async def clear_receipt_price(
    callback: CallbackQuery, callback_data: ReceiptItemCallback, db: Database
) -> None:
    if not await service.change_receipt_price(db, callback_data.item_id, None):
        await callback.answer(texts.RECEIPT_ITEM_GONE, show_alert=True)
        return
    await _show_item_card(callback, db, callback_data.item_id, callback_data.page)
    await callback.answer("Цена убрана из чека.")


@router.callback_query(
    ReceiptItemCallback.filter(F.action == ReceiptItemAction.ASK_DELETE)
)
async def confirm_delete_receipt_item(
    callback: CallbackQuery, callback_data: ReceiptItemCallback, db: Database
) -> None:
    item = await repo.get_receipt_item(db.conn, callback_data.item_id)
    if item is None:
        await callback.answer(texts.RECEIPT_ITEM_GONE, show_alert=True)
        return
    await edit_callback_message(
        callback,
        texts.confirm_receipt_delete(item),
        keyboards.confirm_receipt_delete(item.id, callback_data.page),
    )
    await callback.answer()


@router.callback_query(
    ReceiptItemCallback.filter(F.action == ReceiptItemAction.DELETE)
)
async def delete_receipt_item(
    callback: CallbackQuery, callback_data: ReceiptItemCallback, db: Database
) -> None:
    item = await repo.get_receipt_item(db.conn, callback_data.item_id)
    if item is None or item.bought_at is None:
        await callback.answer(texts.RECEIPT_ITEM_GONE, show_alert=True)
        return
    day = item.bought_at.date()
    await service.delete_receipt_item(db, item.id)
    await _render_receipt(
        callback, db, day, callback_data.page, f"🗑 «{esc(item.label)}» удалён из чека."
    )
    await callback.answer()
