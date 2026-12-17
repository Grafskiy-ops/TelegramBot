"""Удаление товара из списка: номер -> подтверждение."""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from database import Database
from database import shopping as repo
from handlers.shopping import keyboards, texts
from handlers.shopping.callbacks import (
    ItemAction,
    ShopAction,
    ShopCallback,
    ShopItemCallback,
)
from services import shopping as service
from services.pagination import paginate
from utils.telegram import edit_callback_message

router = Router(name="shopping.delete")


async def _render_list(
    callback: CallbackQuery, db: Database, page_number: int, notice: str | None = None
) -> None:
    page = paginate(await repo.get_list(db.conn), page_number)
    await edit_callback_message(
        callback, texts.delete_list(page, notice), keyboards.delete_list(page)
    )


@router.callback_query(ShopCallback.filter(F.action == ShopAction.DELETE))
async def show_delete_list(
    callback: CallbackQuery,
    callback_data: ShopCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()
    await _render_list(callback, db, callback_data.page)
    await callback.answer()


@router.callback_query(ShopItemCallback.filter(F.action == ItemAction.ASK_DELETE))
async def ask_delete(
    callback: CallbackQuery, callback_data: ShopItemCallback, db: Database
) -> None:
    item = await repo.get_item(db.conn, callback_data.item_id)
    if item is None:  # список успел измениться
        await _render_list(callback, db, callback_data.page)
        await callback.answer("Такого товара уже нет в списке.")
        return
    await edit_callback_message(
        callback,
        texts.confirm_delete(item),
        keyboards.confirm_delete(item.id, callback_data.page),
    )
    await callback.answer()


@router.callback_query(ShopItemCallback.filter(F.action == ItemAction.DELETE))
async def delete_item(
    callback: CallbackQuery, callback_data: ShopItemCallback, db: Database
) -> None:
    item = await repo.get_item(db.conn, callback_data.item_id)
    notice = None
    if item is not None and await service.delete_item(db, item.id):
        notice = texts.item_deleted(item.name)
    await _render_list(callback, db, callback_data.page, notice)
    await callback.answer()
