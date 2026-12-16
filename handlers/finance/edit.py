"""Редактирование записи: способ, категория, сумма, дата.

Путь: меню -> «Редактировать запись» -> Расходы/Доходы -> список с номерами
-> выбор номера -> карточка записи с кнопками полей -> изменение поля
-> обновлённая карточка.
"""

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from database import Database
from database.models import Category, Transaction
from handlers.finance import keyboards, texts
from handlers.finance.callbacks import (
    EditCallback,
    EditCategoryCallback,
    EditField,
    EditMethodCallback,
    RecordCallback,
    RecordMode,
)
from handlers.finance.catalog import CATEGORIES_BY_KIND, MAX_TITLE_LENGTH
from handlers.finance.states import EditTransaction
from services import finance as finance_service
from services.periods import (
    DateFormatError,
    DateParseError,
    FutureDateError,
    InvalidDateError,
    parse_date,
)
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="finance.edit")

_DATE_ERROR_TEXTS: dict[type[DateParseError], str] = {
    DateFormatError: texts.DATE_FORMAT_ERROR,
    InvalidDateError: texts.DATE_INVALID_ERROR,
    FutureDateError: texts.DATE_FUTURE_ERROR,
}


async def _card(
    db: Database, record: Transaction, notice: str | None = None
) -> tuple[str, InlineKeyboardMarkup]:
    """Текст и кнопки карточки записи."""
    back_page = await finance_service.page_of_record(db, record)
    return texts.edit_card(record, notice), keyboards.edit_card(record, back_page)


async def _show_card_in_callback(
    callback: CallbackQuery, db: Database, record: Transaction, notice: str | None = None
) -> None:
    text, markup = await _card(db, record, notice)
    await edit_callback_message(callback, text, markup)


async def _show_card_in_prompt(
    bot: Bot,
    chat_id: int,
    prompt_id: int,
    db: Database,
    record: Transaction,
    notice: str | None = None,
) -> None:
    text, markup = await _card(db, record, notice)
    await edit_prompt(bot, chat_id, prompt_id, text, markup)


async def _get_or_alert(
    callback: CallbackQuery, db: Database, record_id: int
) -> Transaction | None:
    record = await finance_service.get_record(db, record_id)
    if record is None:
        await callback.answer(texts.RECORD_NOT_FOUND, show_alert=True)
    return record


# ---- Карточка ----------------------------------------------------------------


@router.callback_query(RecordCallback.filter(F.mode == RecordMode.EDIT))
async def open_card(
    callback: CallbackQuery,
    callback_data: RecordCallback,
    state: FSMContext,
    db: Database,
) -> None:
    # Сюда же ведёт «Назад» из всех подменю: сбрасываем незаконченный ввод.
    await state.clear()
    record = await _get_or_alert(callback, db, callback_data.record_id)
    if record is None:
        return
    await _show_card_in_callback(callback, db, record)
    await callback.answer()


# ---- Выбор поля --------------------------------------------------------------


@router.callback_query(EditCallback.filter(F.field == EditField.METHOD))
async def edit_method(
    callback: CallbackQuery, callback_data: EditCallback, db: Database
) -> None:
    record = await _get_or_alert(callback, db, callback_data.record_id)
    if record is None:
        return
    await edit_callback_message(
        callback, texts.edit_choose_method(record), keyboards.edit_method_picker(record)
    )
    await callback.answer()


@router.callback_query(EditMethodCallback.filter())
async def method_chosen(
    callback: CallbackQuery, callback_data: EditMethodCallback, db: Database
) -> None:
    record = await finance_service.change_method(
        db, callback_data.record_id, callback_data.method
    )
    if record is None:
        await callback.answer(texts.RECORD_NOT_FOUND, show_alert=True)
        return
    await _show_card_in_callback(callback, db, record, texts.NOTICE_METHOD_CHANGED)
    await callback.answer()


@router.callback_query(EditCallback.filter(F.field == EditField.CATEGORY))
async def edit_category(
    callback: CallbackQuery, callback_data: EditCallback, db: Database
) -> None:
    record = await _get_or_alert(callback, db, callback_data.record_id)
    if record is None:
        return
    await edit_callback_message(
        callback,
        texts.edit_choose_category(record),
        keyboards.edit_category_picker(record),
    )
    await callback.answer()


@router.callback_query(EditCategoryCallback.filter())
async def category_chosen(
    callback: CallbackQuery,
    callback_data: EditCategoryCallback,
    state: FSMContext,
    db: Database,
) -> None:
    record = await _get_or_alert(callback, db, callback_data.record_id)
    if record is None:
        return

    category = callback_data.category
    if category not in CATEGORIES_BY_KIND[record.kind]:
        await callback.answer("❌ Неизвестная категория.", show_alert=True)
        return

    if category is Category.OTHER:
        # Для «Другое» нужно название: спрашиваем текстом.
        message = await edit_callback_message(
            callback, texts.edit_ask_title(record), keyboards.back_to_card(record.id)
        )
        if message is not None:
            await state.set_data(
                {"record_id": record.id, "prompt_message_id": message.message_id}
            )
            await state.set_state(EditTransaction.waiting_for_title)
        await callback.answer()
        return

    updated = await finance_service.change_category(db, record.id, category, None)
    if updated is None:
        await callback.answer(texts.RECORD_NOT_FOUND, show_alert=True)
        return
    await _show_card_in_callback(callback, db, updated, texts.NOTICE_CATEGORY_CHANGED)
    await callback.answer()


@router.callback_query(EditCallback.filter(F.field == EditField.AMOUNT))
async def edit_amount(
    callback: CallbackQuery, callback_data: EditCallback, state: FSMContext, db: Database
) -> None:
    record = await _get_or_alert(callback, db, callback_data.record_id)
    if record is None:
        return
    message = await edit_callback_message(
        callback, texts.edit_ask_amount(record), keyboards.back_to_card(record.id)
    )
    if message is not None:
        await state.set_data(
            {"record_id": record.id, "prompt_message_id": message.message_id}
        )
        await state.set_state(EditTransaction.waiting_for_amount)
    await callback.answer()


@router.callback_query(EditCallback.filter(F.field == EditField.DATE))
async def edit_date(
    callback: CallbackQuery, callback_data: EditCallback, state: FSMContext, db: Database
) -> None:
    record = await _get_or_alert(callback, db, callback_data.record_id)
    if record is None:
        return
    message = await edit_callback_message(
        callback, texts.edit_ask_date(record), keyboards.back_to_card(record.id)
    )
    if message is not None:
        await state.set_data(
            {"record_id": record.id, "prompt_message_id": message.message_id}
        )
        await state.set_state(EditTransaction.waiting_for_date)
    await callback.answer()


# ---- Ввод текста -------------------------------------------------------------


async def _record_missing(bot: Bot, chat_id: int, prompt_id: int, state: FSMContext) -> None:
    """Запись удалили, пока бот ждал ввод."""
    await state.clear()
    await edit_prompt(bot, chat_id, prompt_id, texts.RECORD_NOT_FOUND, keyboards.back_to_menu())


@router.message(EditTransaction.waiting_for_title, F.text)
async def process_title(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    record_id: int = data["record_id"]
    prompt_id: int = data["prompt_message_id"]
    title = message.text.strip()

    record = await finance_service.get_record(db, record_id)
    if record is None:
        await _record_missing(bot, message.chat.id, prompt_id, state)
        return

    error = None
    if not title:
        error = texts.TITLE_EMPTY_ERROR
    elif len(title) > MAX_TITLE_LENGTH:
        error = texts.TITLE_TOO_LONG_ERROR.format(limit=MAX_TITLE_LENGTH)
    if error is not None:
        await edit_prompt(
            bot, message.chat.id, prompt_id,
            error + texts.edit_ask_title(record),
            keyboards.back_to_card(record_id),
        )
        return

    updated = await finance_service.change_category(db, record_id, Category.OTHER, title)
    await state.clear()
    await _show_card_in_prompt(
        bot, message.chat.id, prompt_id, db, updated, texts.NOTICE_CATEGORY_CHANGED
    )


@router.message(EditTransaction.waiting_for_amount, F.text)
async def process_amount(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    record_id: int = data["record_id"]
    prompt_id: int = data["prompt_message_id"]

    record = await finance_service.get_record(db, record_id)
    if record is None:
        await _record_missing(bot, message.chat.id, prompt_id, state)
        return

    try:
        amount = finance_service.parse_amount(message.text)
    except ValueError:
        await edit_prompt(
            bot, message.chat.id, prompt_id,
            f"{texts.edit_ask_amount(record)}\n\n{texts.AMOUNT_ERROR}",
            keyboards.back_to_card(record_id),
        )
        return

    updated = await finance_service.change_amount(db, record_id, amount)
    await state.clear()
    await _show_card_in_prompt(
        bot, message.chat.id, prompt_id, db, updated, texts.NOTICE_AMOUNT_CHANGED
    )


@router.message(EditTransaction.waiting_for_date, F.text)
async def process_date(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    record_id: int = data["record_id"]
    prompt_id: int = data["prompt_message_id"]

    try:
        new_date = parse_date(message.text)
        updated = await finance_service.change_date(db, record_id, new_date)
    except DateParseError as error:
        await edit_prompt(
            bot, message.chat.id, prompt_id,
            _DATE_ERROR_TEXTS.get(type(error), texts.DATE_FORMAT_ERROR),
            keyboards.back_to_card(record_id),
        )
        return

    if updated is None:
        await _record_missing(bot, message.chat.id, prompt_id, state)
        return

    await state.clear()
    await _show_card_in_prompt(
        bot, message.chat.id, prompt_id, db, updated, texts.NOTICE_DATE_CHANGED
    )
