"""Добавление товаров: ввод названий или выбор из базы."""

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from database import shopping as repo
from handlers.shopping import keyboards, texts
from handlers.shopping.callbacks import (
    ItemAction,
    ShopAction,
    ShopCallback,
    ShopItemCallback,
)
from handlers.shopping.states import ShoppingAddItems
from services import shopping as service
from services.pagination import paginate
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="shopping.add")


@router.callback_query(ShopCallback.filter(F.action == ShopAction.ADD))
async def open_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    message = await edit_callback_message(
        callback, texts.ADD_PROMPT, keyboards.add_prompt()
    )
    if message is not None:
        await state.set_state(ShoppingAddItems.waiting_for_names)
        await state.set_data({"prompt_message_id": message.message_id})
    await callback.answer()


@router.message(ShoppingAddItems.waiting_for_names, F.text)
async def process_names(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)
    data = await state.get_data()
    prompt_id: int = data["prompt_message_id"]

    parsed = service.parse_names(message.text)
    if parsed.items:
        result = await service.add_products(db, parsed.items)
        notice = texts.add_result(result.added, result.existing, parsed.too_long)
    elif parsed.too_long:
        notice = texts.add_result([], [], parsed.too_long)
    else:
        notice = texts.NAMES_EMPTY

    # Остаёмся в том же сообщении и ждём следующий товар.
    await edit_prompt(
        bot, message.chat.id, prompt_id,
        texts.with_notice(notice, texts.ADD_PROMPT),
        keyboards.add_prompt(),
    )


# ---- Выбор из базы ----------------------------------------------------------------


async def _render_pick(
    callback: CallbackQuery, db: Database, page_number: int, notice: str | None = None
) -> None:
    products = await repo.get_catalog_not_in_list(db.conn)
    page = paginate(products, page_number)
    await edit_callback_message(
        callback, texts.pick_from_catalog(page, notice), keyboards.pick_from_catalog(page)
    )


@router.callback_query(ShopCallback.filter(F.action == ShopAction.PICK))
async def show_pick(
    callback: CallbackQuery,
    callback_data: ShopCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()
    await _render_pick(callback, db, callback_data.page)
    await callback.answer()


@router.callback_query(ShopItemCallback.filter(F.action == ItemAction.PICK))
async def pick_product(
    callback: CallbackQuery, callback_data: ShopItemCallback, db: Database
) -> None:
    name = await service.add_known_product(db, callback_data.item_id)
    notice = texts.add_result([name], [], []) if name else None
    await _render_pick(callback, db, callback_data.page, notice)
    await callback.answer()
