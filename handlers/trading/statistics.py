import logging
from datetime import date

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from handlers.trading import keyboards, texts
from handlers.trading.callbacks import (
    StatsAction,
    StatsCallback,
    TradingAction,
    TradingCallback,
)
from handlers.trading.states import TradingStatsPeriod
from services.charts import build_chart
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
from utils.menu_tracker import MenuTracker
from utils.telegram import (
    delete_by_id,
    edit_callback_message,
    edit_prompt,
    safe_delete,
)

logger = logging.getLogger(__name__)

router = Router(name="trading.statistics")

_PERIOD_ERROR_TEXTS: dict[type[DateParseError], str] = {
    DateFormatError: texts.PERIOD_FORMAT_ERROR,
    InvalidDateError: texts.PERIOD_INVALID_DATE,
    PeriodOrderError: texts.PERIOD_ORDER_ERROR,
}


async def _deliver_stats(
    bot: Bot,
    menu: MenuTracker,
    chat_id: int,
    message_id: int,
    title: str,
    stats: TradingStats,
) -> None:
    """Показывает статистику, заменяя сообщение message_id.

    Если есть что рисовать, это одно сообщение: график с подписью (результаты по
    дням и итог). Если график не получился или не нужен (меньше двух дней с
    результатами), показывается обычный текст.
    """
    chart: bytes | None = None
    try:
        chart = await build_chart(stats)
    except Exception:
        # Статистика важнее картинки: при любой проблеме с графиком (например,
        # не установлен matplotlib) просто показываем текст.
        logger.exception("Не удалось построить график")

    if chart is not None:
        try:
            await menu.send_photo(
                bot, chat_id, chart,
                texts.period_stats(title, stats, texts.CAPTION_LIMIT),
                keyboards.back_to_stats(),
            )
        except TelegramAPIError:
            logger.exception("Не удалось отправить график")
        else:
            # Меню-текст, из которого пришли, больше не нужно.
            await delete_by_id(bot, chat_id, message_id)
            return

    await edit_prompt(
        bot, chat_id, message_id,
        texts.period_stats(title, stats, texts.MESSAGE_LIMIT),
        keyboards.back_to_stats(),
    )


@router.callback_query(TradingCallback.filter(F.action == TradingAction.STATS))
async def show_stats_menu(
    callback: CallbackQuery, state: FSMContext, bot: Bot, menu: MenuTracker
) -> None:
    await state.clear()

    message = callback.message
    if isinstance(message, Message) and message.photo:
        # Кнопку нажали под графиком: фото нельзя превратить в текст, поэтому
        # отправляем меню статистики новым сообщением, а фото убираем.
        await menu.send(bot, message.chat.id, texts.STATS_MENU, keyboards.stats_menu())
        await safe_delete(message)
    else:
        await edit_callback_message(callback, texts.STATS_MENU, keyboards.stats_menu())
    await callback.answer()


@router.callback_query(StatsCallback.filter(F.action == StatsAction.DAY))
async def stats_for_day(callback: CallbackQuery, db: Database) -> None:
    """Статистика за сегодня: обычный текст, без графика."""
    today = date.today()
    stats = await collect_stats(db, today, today)
    await edit_callback_message(
        callback, texts.day_stats(stats), keyboards.back_to_stats()
    )
    await callback.answer()


@router.callback_query(StatsCallback.filter(F.action == StatsAction.ALL))
async def stats_for_all_time(callback: CallbackQuery, db: Database) -> None:
    """Статистика за всё время: только общие итоги, текстом (без списка по дням и графика)."""
    stats = await collect_all_stats(db)
    await edit_callback_message(
        callback, texts.all_time_stats(stats), keyboards.back_to_stats()
    )
    await callback.answer()


async def _period_from_button(
    callback: CallbackQuery,
    bot: Bot,
    menu: MenuTracker,
    db: Database,
    title: str,
    period: tuple[date, date],
) -> None:
    if isinstance(callback.message, Message):
        stats = await collect_stats(db, *period)
        await _deliver_stats(
            bot, menu, callback.message.chat.id, callback.message.message_id, title, stats
        )
    await callback.answer()


@router.callback_query(StatsCallback.filter(F.action == StatsAction.WEEK))
async def stats_for_week(
    callback: CallbackQuery, bot: Bot, menu: MenuTracker, db: Database
) -> None:
    await _period_from_button(
        callback, bot, menu, db, "за неделю", week_period(date.today())
    )


@router.callback_query(StatsCallback.filter(F.action == StatsAction.MONTH))
async def stats_for_month(
    callback: CallbackQuery, bot: Bot, menu: MenuTracker, db: Database
) -> None:
    await _period_from_button(
        callback, bot, menu, db, "за месяц", month_period(date.today())
    )


@router.callback_query(StatsCallback.filter(F.action == StatsAction.CUSTOM))
async def ask_period(callback: CallbackQuery, state: FSMContext) -> None:
    message = await edit_callback_message(
        callback, texts.PERIOD_PROMPT, keyboards.back_to_stats()
    )
    if message is not None:
        await state.set_state(TradingStatsPeriod.waiting_for_range)
        await state.update_data(prompt_message_id=message.message_id)
    await callback.answer()


@router.message(TradingStatsPeriod.waiting_for_range, F.text)
async def process_period(
    message: Message, state: FSMContext, bot: Bot, menu: MenuTracker, db: Database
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

    await state.clear()
    stats = await collect_stats(db, start, end)

    if start == end:
        # Введена одна дата: показываем то же, что «Статистика за день» (без графика).
        await edit_prompt(
            bot, message.chat.id, prompt_id,
            texts.day_stats(stats), keyboards.back_to_stats(),
        )
        return

    await _deliver_stats(bot, menu, message.chat.id, prompt_id, "за период", stats)
