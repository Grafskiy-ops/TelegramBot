"""Меню раздела, «Показать список» и «История цен».

Открытие раздела по кнопке главного меню («🛒 Список покупок») обрабатывается
в handlers/main_menu.py.
"""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from database import shopping as repo
from handlers.shopping import keyboards, texts
from handlers.shopping.callbacks import ShopAction, ShopCallback
from services.pagination import paginate
from utils.telegram import edit_callback_message, safe_delete

router = Router(name="shopping.menu")


@router.callback_query(ShopCallback.filter(F.action == ShopAction.MENU))
async def back_to_menu(callback: CallbackQuery, state: FSMContext) -> None:
    # Сбрасываем незаконченный ввод (названия товаров, цену).
    await state.clear()
    await edit_callback_message(callback, texts.menu(), keyboards.shopping_menu())
    await callback.answer()


@router.callback_query(ShopCallback.filter(F.action == ShopAction.CLOSE))
async def close_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if isinstance(callback.message, Message):
        await safe_delete(callback.message)
    await callback.answer()


@router.callback_query(ShopCallback.filter(F.action == ShopAction.SHOW))
async def show_list(callback: CallbackQuery, state: FSMContext, db: Database) -> None:
    await state.clear()
    items = await repo.get_list(db.conn)
    await edit_callback_message(
        callback, texts.show_list(items), keyboards.back_to_menu()
    )
    await callback.answer()


@router.callback_query(ShopCallback.filter(F.action == ShopAction.HISTORY))
async def show_history(
    callback: CallbackQuery,
    callback_data: ShopCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()
    products = await repo.get_all_products(db.conn)
    page = paginate(products, callback_data.page)
    history = await repo.get_price_history(db.conn)
    await edit_callback_message(
        callback, texts.history(page, history), keyboards.history(page)
    )
    await callback.answer()
