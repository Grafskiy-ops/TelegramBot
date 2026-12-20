"""Изменение списка: номер товара -> новое количество."""

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from database import Database
from database import shopping as repo
from handlers.shopping import keyboards, texts
from handlers.shopping.callbacks import (
    ItemAction,
    ShopAction,
    ShopCallback,
    ShopItemCallback,
)
from handlers.shopping.states import ShoppingEditQuantity
from services import shopping as service
from services.pagination import paginate
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="shopping.edit")


async def _list_content(
    db: Database, page_number: int, notice: str | None = None
) -> tuple[str, InlineKeyboardMarkup]:
    page = paginate(await repo.get_list(db.conn), page_number)
    return texts.edit_list(page, notice), keyboards.edit_list(page)


@router.callback_query(ShopCallback.filter(F.action == ShopAction.EDIT))
async def show_edit_list(
    callback: CallbackQuery,
    callback_data: ShopCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()  # сюда же ведёт «Назад» из запроса количества
    text, markup = await _list_content(db, callback_data.page)
    await edit_callback_message(callback, text, markup)
    await callback.answer()


@router.callback_query(ShopItemCallback.filter(F.action == ItemAction.EDIT))
async def ask_quantity(
    callback: CallbackQuery,
    callback_data: ShopItemCallback,
    state: FSMContext,
    db: Database,
) -> None:
    item = await repo.get_item(db.conn, callback_data.item_id)
    if item is None:  # список успел измениться
        text, markup = await _list_content(db, callback_data.page)
        await edit_callback_message(callback, text, markup)
        await callback.answer(texts.ITEM_GONE)
        return
    message = await edit_callback_message(
        callback,
        texts.ask_quantity(item),
        keyboards.back_to_edit_list(callback_data.page),
    )
    if message is not None:
        await state.set_state(ShoppingEditQuantity.waiting_for_quantity)
        await state.set_data(
            {
                "item_id": item.id,
                "page": callback_data.page,
                "prompt_message_id": message.message_id,
            }
        )
    await callback.answer()


@router.message(ShoppingEditQuantity.waiting_for_quantity, F.text)
async def process_quantity(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)
    data = await state.get_data()
    item_id: int = data["item_id"]
    page: int = data["page"]
    prompt_id: int = data["prompt_message_id"]
    chat_id = message.chat.id

    item = await repo.get_item(db.conn, item_id)
    if item is None:
        await state.clear()
        text, markup = await _list_content(db, page, texts.ITEM_GONE)
        await edit_prompt(bot, chat_id, prompt_id, text, markup)
        return

    try:
        quantity, note = service.parse_quantity(message.text, item.note)
    except ValueError:
        await edit_prompt(
            bot, chat_id, prompt_id,
            texts.QUANTITY_ERROR + texts.ask_quantity(item),
            keyboards.back_to_edit_list(page),
        )
        return

    await service.change_quantity(db, item_id, quantity, note)
    await state.clear()
    text, markup = await _list_content(
        db, page, texts.quantity_changed(item.name, note, quantity)
    )
    await edit_prompt(bot, chat_id, prompt_id, text, markup)
