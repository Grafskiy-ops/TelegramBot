"""Аналитика: доля прибыльных дней, средний результат, лучший и худший день."""

from datetime import date

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from handlers.trading import keyboards, texts
from handlers.trading.callbacks import (
    AnalyticsAction,
    AnalyticsCallback,
    TradingAction,
    TradingCallback,
)
from handlers.trading.states import TradingAnalyticsPeriod
from services.analytics import build_report
from services.periods import (
    DateFormatError,
    DateParseError,
    InvalidDateError,
    PeriodOrderError,
    month_period,
    parse_period,
    week_period,
)
from services.trading import TradingStats, collect_all_stats, collect_stats
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="trading.analytics")

_PERIOD_ERROR_TEXTS: dict[type[DateParseError], str] = {
    DateFormatError: texts.PERIOD_FORMAT_ERROR,
    InvalidDateError: texts.PERIOD_INVALID_DATE,
    PeriodOrderError: texts.PERIOD_ORDER_ERROR,
}


@router.callback_query(TradingCallback.filter(F.action == TradingAction.ANALYTICS))
async def show_analytics_menu(callback: CallbackQuery, state: FSMContext) -> None:
    # Сюда же ведёт «Назад» из результата и из запроса периода.
    await state.clear()
    await edit_callback_message(
        callback, texts.ANALYTICS_MENU, keyboards.analytics_menu()
    )
    await callback.answer()


async def _show_from_button(
    callback: CallbackQuery, title: str, stats: TradingStats
) -> None:
    await edit_callback_message(
        callback,
        texts.analytics(title, build_report(stats)),
        keyboards.back_to_analytics(),
    )
    await callback.answer()


@router.callback_query(AnalyticsCallback.filter(F.action == AnalyticsAction.WEEK))
async def analytics_for_week(callback: CallbackQuery, db: Database) -> None:
    stats = await collect_stats(db, *week_period(date.today()))
    await _show_from_button(callback, "за неделю", stats)


@router.callback_query(AnalyticsCallback.filter(F.action == AnalyticsAction.MONTH))
async def analytics_for_month(callback: CallbackQuery, db: Database) -> None:
    stats = await collect_stats(db, *month_period(date.today()))
    await _show_from_button(callback, "за месяц", stats)


@router.callback_query(AnalyticsCallback.filter(F.action == AnalyticsAction.ALL))
async def analytics_for_all_time(callback: CallbackQuery, db: Database) -> None:
    await _show_from_button(callback, "за весь период", await collect_all_stats(db))


@router.callback_query(AnalyticsCallback.filter(F.action == AnalyticsAction.CUSTOM))
async def ask_period(callback: CallbackQuery, state: FSMContext) -> None:
    message = await edit_callback_message(
        callback, texts.PERIOD_PROMPT, keyboards.back_to_analytics()
    )
    if message is not None:
        await state.set_state(TradingAnalyticsPeriod.waiting_for_range)
        await state.update_data(prompt_message_id=message.message_id)
    await callback.answer()


@router.message(TradingAnalyticsPeriod.waiting_for_range, F.text)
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
            keyboards.back_to_analytics(),
        )
        return

    await state.clear()
    stats = await collect_stats(db, start, end)

    # Для одного дня аналитика бессмысленна (один «день» в каждой выборке),
    # поэтому показываем то же, что «Статистика за день».
    text = (
        texts.day_stats(stats)
        if start == end
        else texts.analytics("за период", build_report(stats))
    )
    await edit_prompt(
        bot, message.chat.id, prompt_id, text, keyboards.back_to_analytics()
    )
