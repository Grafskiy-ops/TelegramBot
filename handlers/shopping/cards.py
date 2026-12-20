"""Карты магазина: список, добавление (картинка со штрихкодом + название),
показ штрихкода и удаление карты."""

import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from database import shopping as repo
from handlers.shopping import keyboards, texts
from handlers.shopping.callbacks import (
    CardAction,
    CardCallback,
    ShopAction,
    ShopCallback,
)
from handlers.shopping.states import ShoppingAddCard
from services import shopping as service
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

logger = logging.getLogger(__name__)

router = Router(name="shopping.cards")

PHOTO = "photo"
DOCUMENT = "document"


async def _cards_content(db: Database, notice: str | None = None):
    cards = await repo.get_cards(db.conn)
    return texts.cards_menu(cards, notice), keyboards.cards_menu(cards)


async def _render_cards(
    callback: CallbackQuery, db: Database, notice: str | None = None
) -> None:
    text, markup = await _cards_content(db, notice)
    await edit_callback_message(callback, text, markup)


@router.callback_query(ShopCallback.filter(F.action == ShopAction.CARDS))
async def show_cards(callback: CallbackQuery, state: FSMContext, db: Database) -> None:
    await state.clear()  # сюда же ведёт «Назад» из запроса картинки
    await _render_cards(callback, db)
    await callback.answer()


# ---- Добавление карты ------------------------------------------------------------


@router.callback_query(ShopCallback.filter(F.action == ShopAction.ADD_CARD))
async def ask_card_image(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    await state.clear()
    if len(await repo.get_cards(db.conn)) >= service.MAX_CARDS:
        await callback.answer(texts.CARDS_LIMIT, show_alert=True)
        return
    message = await edit_callback_message(
        callback, texts.CARD_IMAGE_PROMPT, keyboards.back_to_cards()
    )
    if message is not None:
        await state.set_state(ShoppingAddCard.waiting_for_image)
        await state.set_data({"prompt_message_id": message.message_id})
    await callback.answer()


async def _finish_card(
    bot: Bot,
    chat_id: int,
    prompt_id: int,
    state: FSMContext,
    db: Database,
    name: str,
    file_id: str,
    file_type: str,
) -> None:
    card = await service.add_card(db, name, file_id, file_type)
    await state.clear()
    notice = texts.card_added(card.name) if card else texts.CARDS_LIMIT
    text, markup = await _cards_content(db, notice)
    await edit_prompt(bot, chat_id, prompt_id, text, markup)


@router.message(ShoppingAddCard.waiting_for_image, F.photo | F.document)
async def process_card_image(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    data = await state.get_data()
    prompt_id: int = data["prompt_message_id"]
    chat_id = message.chat.id

    if message.photo:
        file_id, file_type = message.photo[-1].file_id, PHOTO
    elif message.document and (message.document.mime_type or "").startswith("image/"):
        file_id, file_type = message.document.file_id, DOCUMENT
    else:
        await safe_delete(message)
        await edit_prompt(
            bot, chat_id, prompt_id,
            texts.CARD_IMAGE_ERROR + texts.CARD_IMAGE_PROMPT,
            keyboards.back_to_cards(),
        )
        return

    # Название могло прийти сразу, в подписи к изображению.
    caption = message.caption
    await safe_delete(message)
    if caption:
        try:
            name = service.parse_card_name(caption)
        except ValueError:
            pass
        else:
            await _finish_card(
                bot, chat_id, prompt_id, state, db, name, file_id, file_type
            )
            return

    await state.set_state(ShoppingAddCard.waiting_for_name)
    await state.update_data(file_id=file_id, file_type=file_type)
    await edit_prompt(
        bot, chat_id, prompt_id,
        texts.card_name_prompt(texts.CARD_NAME_ERROR if caption else ""),
        keyboards.back_to_cards(),
    )


@router.message(ShoppingAddCard.waiting_for_image)
async def process_card_not_image(
    message: Message, state: FSMContext, bot: Bot
) -> None:
    """В ожидании картинки пришло что-то другое (текст, стикер...)."""
    await safe_delete(message)
    data = await state.get_data()
    await edit_prompt(
        bot, message.chat.id, data["prompt_message_id"],
        texts.CARD_IMAGE_ERROR + texts.CARD_IMAGE_PROMPT,
        keyboards.back_to_cards(),
    )


@router.message(ShoppingAddCard.waiting_for_name, F.text)
async def process_card_name(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)
    data = await state.get_data()
    prompt_id: int = data["prompt_message_id"]
    chat_id = message.chat.id

    try:
        name = service.parse_card_name(message.text)
    except ValueError:
        await edit_prompt(
            bot, chat_id, prompt_id,
            texts.card_name_prompt(texts.CARD_NAME_ERROR),
            keyboards.back_to_cards(),
        )
        return
    await _finish_card(
        bot, chat_id, prompt_id, state, db, name, data["file_id"], data["file_type"]
    )


# ---- Показ и удаление карты ---------------------------------------------------------


@router.callback_query(CardCallback.filter(F.action == CardAction.OPEN))
async def open_card(
    callback: CallbackQuery, callback_data: CardCallback, db: Database
) -> None:
    """Присылает картинку со штрихкодом (новым сообщением: текстовое меню нельзя
    превратить в фото). Эта же кнопка («Отмена» при удалении) возвращает
    подпись и кнопки под картинкой."""
    card = await repo.get_card(db.conn, callback_data.card_id)
    if card is None:
        await _render_cards(callback, db)
        await callback.answer(texts.CARD_GONE, show_alert=True)
        return
    if not isinstance(callback.message, Message):
        await callback.answer()
        return

    send = (
        callback.message.answer_photo
        if card.file_type == PHOTO
        else callback.message.answer_document
    )
    kwargs = {PHOTO if card.file_type == PHOTO else DOCUMENT: card.file_id}
    try:
        await send(
            caption=texts.card_caption(card),
            reply_markup=keyboards.card_actions(card.id),
            **kwargs,
        )
    except TelegramBadRequest:
        logger.exception("Не удалось отправить карту %s", card.id)
        await callback.answer(
            "Не удалось отправить изображение. Удалите карту и добавьте её заново.",
            show_alert=True,
        )
        return
    await callback.answer()


@router.callback_query(CardCallback.filter(F.action == CardAction.CLOSE))
async def close_card(callback: CallbackQuery) -> None:
    if isinstance(callback.message, Message):
        await safe_delete(callback.message)
    await callback.answer()


@router.callback_query(CardCallback.filter(F.action == CardAction.ASK_DELETE))
async def ask_delete_card(
    callback: CallbackQuery, callback_data: CardCallback, db: Database
) -> None:
    card = await repo.get_card(db.conn, callback_data.card_id)
    if not isinstance(callback.message, Message):
        await callback.answer()
        return
    if card is None:
        await safe_delete(callback.message)
        await callback.answer(texts.CARD_GONE, show_alert=True)
        return
    await callback.message.edit_caption(
        caption=texts.confirm_card_delete(card),
        reply_markup=keyboards.confirm_card_delete(card.id),
    )
    await callback.answer()


@router.callback_query(CardCallback.filter(F.action == CardAction.CANCEL))
async def cancel_delete_card(
    callback: CallbackQuery, callback_data: CardCallback, db: Database
) -> None:
    card = await repo.get_card(db.conn, callback_data.card_id)
    if not isinstance(callback.message, Message):
        await callback.answer()
        return
    if card is None:
        await safe_delete(callback.message)
        await callback.answer(texts.CARD_GONE, show_alert=True)
        return
    await callback.message.edit_caption(
        caption=texts.card_caption(card),
        reply_markup=keyboards.card_actions(card.id),
    )
    await callback.answer()


@router.callback_query(CardCallback.filter(F.action == CardAction.DELETE))
async def delete_card(
    callback: CallbackQuery, callback_data: CardCallback, db: Database
) -> None:
    card = await repo.get_card(db.conn, callback_data.card_id)
    if isinstance(callback.message, Message):
        await safe_delete(callback.message)
    if card is not None and await service.delete_card(db, card.id):
        await callback.answer(f"Карта «{card.name}» удалена.")
    else:
        await callback.answer(texts.CARD_GONE)
