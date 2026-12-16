from datetime import date

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from handlers.finance import keyboards, texts
from handlers.finance.callbacks import (
    FinanceAction,
    FinanceCallback,
    StatsAction,
    StatsCallback,
)
from handlers.finance.states import FinanceStatsPeriod
from services.finance import collect_period_stats
from services.periods import (
    DateFormatError,
    DateParseError,
    InvalidDateError,
    PeriodOrderError,
    month_period,
    parse_period,
    week_period,
)
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="finance.statistics")

_PERIOD_ERROR_TEXTS: dict[type[DateParseError], str] = {
    DateFormatError: texts.PERIOD_FORMAT_ERROR,
    InvalidDateError: texts.PERIOD_INVALID_DATE,
    PeriodOrderError: texts.PERIOD_ORDER_ERROR,
}


@router.callback_query(FinanceCallback.filter(F.action == FinanceAction.STATS))
async def show_stats_menu(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await edit_callback_message(callback, texts.STATS_MENU, keyboards.stats_menu())
    await callback.answer()


@router.callback_query(StatsCallback.filter(F.action == StatsAction.WEEK))
async def stats_for_week(callback: CallbackQuery, db: Database) -> None:
    start, end = week_period(date.today())
    stats = await collect_period_stats(db, start, end)
    await edit_callback_message(
        callback, texts.period_stats("за неделю", stats), keyboards.back_to_stats()
    )
    await callback.answer()


@router.callback_query(StatsCallback.filter(F.action == StatsAction.MONTH))
async def stats_for_month(callback: CallbackQuery, db: Database) -> None:
    start, end = month_period(date.today())
    stats = await collect_period_stats(db, start, end)
    await edit_callback_message(
        callback, texts.period_stats("за месяц", stats), keyboards.back_to_stats()
    )
    await callback.answer()


@router.callback_query(StatsCallback.filter(F.action == StatsAction.CUSTOM))
async def ask_period(callback: CallbackQuery, state: FSMContext) -> None:
    message = await edit_callback_message(
        callback, texts.PERIOD_PROMPT, keyboards.back_to_stats()
    )
    if message is not None:
        await state.set_state(FinanceStatsPeriod.waiting_for_range)
        await state.update_data(prompt_message_id=message.message_id)
    await callback.answer()


@router.message(FinanceStatsPeriod.waiting_for_range, F.text)
async def process_period(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    prompt_id: int = data["prompt_message_id"]

    try:
        start, end = parse_period(message.text)
    except DateParseError as error:
        await edit_prompt(
            bot, message.chat.id, prompt_id,
            _PERIOD_ERROR_TEXTS.get(type(error), texts.PERIOD_FORMAT_ERROR),
            keyboards.back_to_stats(),
        )
        return

    stats = await collect_period_stats(db, start, end)
    await state.clear()

    # Введена одна дата: это статистика за день (заголовок «за день» и одна дата).
    title = "за день" if start == end else "за период"
    await edit_prompt(
        bot, message.chat.id, prompt_id,
        texts.period_stats(title, stats),
        keyboards.back_to_stats(),
    )
