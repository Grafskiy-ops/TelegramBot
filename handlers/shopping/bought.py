"""Отметка купленного, завершение покупки и ввод цен.

Путь: «Отметить купленное» (кнопки с названиями) -> «Завершить» ->
«Указать цены» (по одному товару, можно пропустить) или «Продолжить».
Купленные товары убираются из списка, когда процедура закончена.
"""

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
from handlers.shopping.states import ShoppingSetPrice
from services import shopping as service
from services.pagination import paginate
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="shopping.bought")


# ---- Отметка купленного -----------------------------------------------------------


async def _render_bought(
    callback: CallbackQuery,
    db: Database,
    page_number: int,
    *,
    last_bought: int | None = None,
    notice: str | None = None,
) -> None:
    """Экран отметки. last_bought - id только что отмеченного товара (для быстрой отмены)."""
    items = await repo.get_list(db.conn)
    # Кнопки есть только у ещё не купленных товаров; купленные остаются в тексте.
    pending = paginate([item for item in items if not item.is_bought], page_number)
    undo = next(
        (item for item in items if item.id == last_bought and item.is_bought), None
    )
    await edit_callback_message(
        callback,
        texts.bought_screen(items, pending, notice),
        keyboards.bought_list(
            pending,
            last_bought=undo,
            has_bought=any(item.is_bought for item in items),
        ),
    )


@router.callback_query(ShopCallback.filter(F.action == ShopAction.BOUGHT))
async def show_bought(
    callback: CallbackQuery,
    callback_data: ShopCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()
    await _render_bought(callback, db, callback_data.page)
    await callback.answer()


@router.callback_query(ShopItemCallback.filter(F.action == ItemAction.BUY))
async def mark_bought(
    callback: CallbackQuery, callback_data: ShopItemCallback, db: Database
) -> None:
    await service.mark_bought(db, callback_data.item_id)
    await _render_bought(
        callback, db, callback_data.page, last_bought=callback_data.item_id
    )
    await callback.answer()


@router.callback_query(ShopItemCallback.filter(F.action == ItemAction.UNBUY))
async def unmark_bought(
    callback: CallbackQuery, callback_data: ShopItemCallback, db: Database
) -> None:
    """Снимает отметку «куплено» (и по кнопке быстрой отмены, и из списка купленных)."""
    item = await repo.get_item(db.conn, callback_data.item_id)
    if item is None or not await service.unmark_bought(db, callback_data.item_id):
        await callback.answer("Отметка уже снята.")
        await _render_bought(callback, db, 0)
        return
    await _render_bought(callback, db, 0, notice=texts.bought_undone(item.name))
    await callback.answer()


@router.callback_query(ShopCallback.filter(F.action == ShopAction.UNBOUGHT))
async def show_unbought(
    callback: CallbackQuery,
    callback_data: ShopCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()
    items = await repo.get_list(db.conn)
    page = paginate([item for item in items if item.is_bought], callback_data.page)
    if page.total == 0:
        await _render_bought(callback, db, 0)
    else:
        await edit_callback_message(
            callback, texts.unbought_screen(page), keyboards.unbought_list(page)
        )
    await callback.answer()


# ---- Завершение -------------------------------------------------------------------


@router.callback_query(ShopCallback.filter(F.action == ShopAction.FINISH))
async def finish(callback: CallbackQuery, state: FSMContext, db: Database) -> None:
    await state.clear()
    items = await repo.get_list(db.conn)
    bought = sum(1 for item in items if item.is_bought)
    if bought == 0:
        await callback.answer(texts.NOTHING_BOUGHT, show_alert=True)
        return
    await edit_callback_message(
        callback, texts.finish_screen(bought, len(items)), keyboards.finish_choice()
    )
    await callback.answer()


async def _complete(bot: Bot, chat_id: int, message_id: int, db: Database) -> None:
    """Убирает купленное из списка и возвращает в меню раздела."""
    archived = await service.archive_bought(db)
    left = len(await repo.get_list(db.conn))
    await edit_prompt(
        bot, chat_id, message_id,
        texts.menu(texts.purchase_done(archived, left)),
        keyboards.shopping_menu(),
    )


@router.callback_query(ShopCallback.filter(F.action == ShopAction.CONTINUE))
async def continue_without_prices(
    callback: CallbackQuery, state: FSMContext, bot: Bot, db: Database
) -> None:
    await state.clear()
    if isinstance(callback.message, Message):
        await _complete(bot, callback.message.chat.id, callback.message.message_id, db)
    await callback.answer()


# ---- Цены -------------------------------------------------------------------------


async def _ask_next_price(
    bot: Bot,
    chat_id: int,
    state: FSMContext,
    db: Database,
    error: str | None = None,
) -> None:
    """Показывает запрос цены для очередного товара очереди, а когда очередь
    закончилась, оформляет покупку."""
    data = await state.get_data()
    queue: list[int] = data["queue"]
    prompt_id: int = data["prompt_message_id"]
    position: int = data["pos"]

    while position < len(queue):
        item = await repo.get_item(db.conn, queue[position])
        if item is None or item.price is not None:  # успел измениться
            position += 1
            continue

        await state.update_data(pos=position)
        text = texts.price_prompt(
            item, position + 1, len(queue),
            await service.single_known_price(db, item.product_id),
        )
        await edit_prompt(
            bot, chat_id, prompt_id,
            (error or "") + text,
            keyboards.skip_price(),
        )
        return

    await state.clear()
    await _complete(bot, chat_id, prompt_id, db)


@router.callback_query(ShopCallback.filter(F.action == ShopAction.PRICES))
async def start_prices(
    callback: CallbackQuery, state: FSMContext, bot: Bot, db: Database
) -> None:
    await state.clear()
    if not isinstance(callback.message, Message):
        await callback.answer()
        return

    # Спрашиваем цену только у купленных товаров, у которых её ещё нет.
    queue = [item.id for item in await repo.get_bought_without_price(db.conn)]
    chat_id, message_id = callback.message.chat.id, callback.message.message_id
    if not queue:
        await _complete(bot, chat_id, message_id, db)
        await callback.answer()
        return

    await state.set_state(ShoppingSetPrice.waiting_for_price)
    await state.set_data({"queue": queue, "pos": 0, "prompt_message_id": message_id})
    await _ask_next_price(bot, chat_id, state, db)
    await callback.answer()


@router.message(ShoppingSetPrice.waiting_for_price, F.text)
async def process_price(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)
    data = await state.get_data()

    try:
        price = service.parse_price(message.text)
    except ValueError:
        await _ask_next_price(bot, message.chat.id, state, db, texts.PRICE_ERROR)
        return

    await service.set_price(db, data["queue"][data["pos"]], price)
    await state.update_data(pos=data["pos"] + 1)
    await _ask_next_price(bot, message.chat.id, state, db)


@router.callback_query(
    ShopCallback.filter(F.action == ShopAction.SKIP),
    ShoppingSetPrice.waiting_for_price,
)
async def skip_price(
    callback: CallbackQuery, state: FSMContext, bot: Bot, db: Database
) -> None:
    if not isinstance(callback.message, Message):
        await callback.answer()
        return
    data = await state.get_data()

    # Если в базе у товара ровно одна цена, пропуск подставит её.
    item = await repo.get_item(db.conn, data["queue"][data["pos"]])
    if item is not None:
        await service.skip_price(db, item)

    await state.update_data(pos=data["pos"] + 1)
    await _ask_next_price(bot, callback.message.chat.id, state, db)
    await callback.answer()


@router.callback_query(ShopCallback.filter(F.action == ShopAction.SKIP))
async def skip_price_expired(callback: CallbackQuery, db: Database) -> None:
    """«Пропустить» под старым сообщением (например, после перезапуска бота)."""
    await edit_callback_message(callback, texts.menu(), keyboards.shopping_menu())
    await callback.answer("Ввод цен уже закончен.")
