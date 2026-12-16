"""Редактирование записи: любое из четырёх чисел и дата.

Путь: меню -> «Редактировать запись» -> список с номерами -> выбор номера
-> карточка записи -> изменение поля -> обновлённая карточка.
"""

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from database import Database
from database.models import TradingField, TradingResult
from handlers.trading import keyboards, texts
from handlers.trading.callbacks import (
    EditCallback,
    EditField,
    RecordCallback,
    RecordMode,
)
from handlers.trading.states import EditResult
from services import trading as trading_service
from services.periods import (
    DateFormatError,
    DateParseError,
    FutureDateError,
    InvalidDateError,
    parse_date,
)
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="trading.edit")

_DATE_ERROR_TEXTS: dict[type[DateParseError], str] = {
    DateFormatError: texts.DATE_FORMAT_ERROR,
    InvalidDateError: texts.DATE_INVALID_ERROR,
    FutureDateError: texts.DATE_FUTURE_ERROR,
}


async def _card(
    db: Database, record: TradingResult, notice: str | None = None
) -> tuple[str, InlineKeyboardMarkup]:
    back_page = await trading_service.page_of_result(db, record)
    return texts.edit_card(record, notice), keyboards.edit_card(record, back_page)


async def _get_or_alert(
    callback: CallbackQuery, db: Database, record_id: int
) -> TradingResult | None:
    record = await trading_service.get_result(db, record_id)
    if record is None:
        await callback.answer(texts.RECORD_NOT_FOUND, show_alert=True)
    return record


async def _record_missing(
    bot: Bot, chat_id: int, prompt_id: int, state: FSMContext
) -> None:
    """Запись удалили, пока бот ждал ввод."""
    await state.clear()
    await edit_prompt(
        bot, chat_id, prompt_id, texts.RECORD_NOT_FOUND, keyboards.back_to_menu()
    )


@router.callback_query(RecordCallback.filter(F.mode == RecordMode.EDIT))
async def open_card(
    callback: CallbackQuery,
    callback_data: RecordCallback,
    state: FSMContext,
    db: Database,
) -> None:
    # Сюда же ведёт «Назад» из запросов ввода: сбрасываем незаконченный ввод.
    await state.clear()
    record = await _get_or_alert(callback, db, callback_data.record_id)
    if record is None:
        return
    text, markup = await _card(db, record)
    await edit_callback_message(callback, text, markup)
    await callback.answer()


async def _prepare_input(
    callback: CallbackQuery,
    state: FSMContext,
    record: TradingResult,
    text: str,
    new_state,
    **extra,
) -> None:
    """Показывает запрос ввода и запоминает, какую запись и поле меняем."""
    message = await edit_callback_message(
        callback, text, keyboards.back_to_card(record.id)
    )
    if message is not None:
        await state.set_data(
            {"record_id": record.id, "prompt_message_id": message.message_id, **extra}
        )
        await state.set_state(new_state)
    await callback.answer()


@router.callback_query(EditCallback.filter(F.field != EditField.DATE))
async def edit_number(
    callback: CallbackQuery,
    callback_data: EditCallback,
    state: FSMContext,
    db: Database,
) -> None:
    record = await _get_or_alert(callback, db, callback_data.record_id)
    if record is None:
        return
    # Значения EditField для чисел совпадают со значениями TradingField.
    field = TradingField(callback_data.field.value)
    await _prepare_input(
        callback, state, record, texts.edit_ask_value(record, field),
        EditResult.waiting_for_value, field=field.value,
    )


@router.callback_query(EditCallback.filter(F.field == EditField.DATE))
async def edit_date(
    callback: CallbackQuery,
    callback_data: EditCallback,
    state: FSMContext,
    db: Database,
) -> None:
    record = await _get_or_alert(callback, db, callback_data.record_id)
    if record is None:
        return
    await _prepare_input(
        callback, state, record, texts.edit_ask_date(record),
        EditResult.waiting_for_date,
    )


@router.message(EditResult.waiting_for_value, F.text)
async def process_value(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    record_id: int = data["record_id"]
    prompt_id: int = data["prompt_message_id"]
    field = TradingField(data["field"])

    record = await trading_service.get_result(db, record_id)
    if record is None:
        await _record_missing(bot, message.chat.id, prompt_id, state)
        return

    try:
        operation = trading_service.parse_operation(message.text)
    except ValueError:
        await edit_prompt(
            bot, message.chat.id, prompt_id,
            texts.VALUE_ERROR + texts.edit_ask_value(record, field),
            keyboards.back_to_card(record_id),
        )
        return

    change = await trading_service.apply_to_field(db, record_id, field, operation)
    if change is None:
        await _record_missing(bot, message.chat.id, prompt_id, state)
        return

    await state.clear()
    text, markup = await _card(db, change.record, texts.value_changed(change.old, change.new))
    await edit_prompt(bot, message.chat.id, prompt_id, text, markup)


@router.message(EditResult.waiting_for_date, F.text)
async def process_date(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    record_id: int = data["record_id"]
    prompt_id: int = data["prompt_message_id"]

    try:
        new_date = parse_date(message.text)
        updated = await trading_service.change_date(db, record_id, new_date)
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
    text, markup = await _card(db, updated, texts.NOTICE_DATE_CHANGED)
    await edit_prompt(bot, message.chat.id, prompt_id, text, markup)
