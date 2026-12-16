from dataclasses import dataclass
from datetime import date

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from database import Database
from handlers.finance import keyboards, texts
from handlers.finance.callbacks import (
    ExcludeListCallback,
    ExcludeToggleCallback,
    FinanceAction,
    FinanceCallback,
    StatsAction,
    StatsCallback,
)
from handlers.finance.states import FinanceStatsPeriod
from services.finance import collect_period_categories, collect_period_stats
from services.pagination import paginate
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


# ---- Выбранный период и исключённые категории --------------------------------
#
# Период, заголовок и исключённые категории хранятся в FSM-данных (по ним
# статистику можно пересобрать после «Исключить»/«Назад»). Это просто данные,
# состояния у диалога при этом нет. Выход в меню статистики их очищает.

_TITLE = "stats_title"
_START = "stats_start"
_END = "stats_end"
_EXCLUDED = "stats_excluded"


@dataclass(frozen=True, slots=True)
class _StatsContext:
    title: str
    start: date
    end: date
    excluded: frozenset[str]


async def _remember_period(
    state: FSMContext, title: str, start: date, end: date
) -> None:
    """Запоминает период; исключений у только что выбранного периода нет."""
    await state.set_data(
        {
            _TITLE: title,
            _START: start.isoformat(),
            _END: end.isoformat(),
            _EXCLUDED: [],
        }
    )


async def _load_context(state: FSMContext) -> _StatsContext | None:
    data = await state.get_data()
    if _START not in data or _END not in data:
        return None  # например, бот перезапускался после показа статистики
    return _StatsContext(
        title=data.get(_TITLE, "за период"),
        start=date.fromisoformat(data[_START]),
        end=date.fromisoformat(data[_END]),
        excluded=frozenset(data.get(_EXCLUDED, [])),
    )


async def _save_excluded(state: FSMContext, excluded: frozenset[str]) -> None:
    await state.update_data({_EXCLUDED: sorted(excluded)})


async def _stats_view(
    db: Database, context: _StatsContext
) -> tuple[str, InlineKeyboardMarkup]:
    stats = await collect_period_stats(
        db, context.start, context.end, context.excluded
    )
    return (
        texts.period_stats(context.title, stats),
        keyboards.stats_result(show_exclude=stats.has_operations),
    )


async def _show_stats(
    callback: CallbackQuery, db: Database, context: _StatsContext
) -> None:
    text, markup = await _stats_view(db, context)
    await edit_callback_message(callback, text, markup)


async def _stale(callback: CallbackQuery) -> None:
    """Данные периода потеряны: возвращаем в меню статистики."""
    await edit_callback_message(callback, texts.STATS_MENU, keyboards.stats_menu())
    await callback.answer(texts.EXCLUDE_STALE, show_alert=True)


async def _period_stats(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    title: str,
    start: date,
    end: date,
) -> None:
    await _remember_period(state, title, start, end)
    await _show_stats(callback, db, _StatsContext(title, start, end, frozenset()))
    await callback.answer()


@router.callback_query(StatsCallback.filter(F.action == StatsAction.WEEK))
async def stats_for_week(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    start, end = week_period(date.today())
    await _period_stats(callback, state, db, "за неделю", start, end)


@router.callback_query(StatsCallback.filter(F.action == StatsAction.MONTH))
async def stats_for_month(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    start, end = month_period(date.today())
    await _period_stats(callback, state, db, "за месяц", start, end)


@router.callback_query(StatsCallback.filter(F.action == StatsAction.SHOW))
async def show_stats_again(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    """«Назад» из списка исключения: статистика с учётом исключённых категорий."""
    context = await _load_context(state)
    if context is None:
        await _stale(callback)
        return
    await _show_stats(callback, db, context)
    await callback.answer()


# ---- Исключение категорий -----------------------------------------------------


async def _render_exclude_list(
    callback: CallbackQuery,
    db: Database,
    context: _StatsContext,
    page_number: int,
) -> bool:
    """Показывает страницу списка категорий. False, если категорий нет."""
    entries = await collect_period_categories(db, context.start, context.end)
    if not entries:
        return False

    page = paginate(entries, page_number)
    await edit_callback_message(
        callback,
        texts.exclude_list(context.start, context.end, page, context.excluded),
        keyboards.exclude_list(page, has_excluded=bool(context.excluded)),
    )
    return True


async def _open_exclude_list(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    page_number: int,
) -> None:
    context = await _load_context(state)
    if context is None:
        await _stale(callback)
        return
    if not await _render_exclude_list(callback, db, context, page_number):
        await callback.answer(texts.EXCLUDE_NOTHING, show_alert=True)
        return
    await callback.answer()


@router.callback_query(ExcludeListCallback.filter())
async def show_exclude_list(
    callback: CallbackQuery,
    callback_data: ExcludeListCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await _open_exclude_list(callback, state, db, callback_data.page)


@router.callback_query(StatsCallback.filter(F.action == StatsAction.RESET))
async def reset_excluded(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    context = await _load_context(state)
    if context is None:
        await _stale(callback)
        return
    await _save_excluded(state, frozenset())
    await _open_exclude_list(callback, state, db, 0)


@router.callback_query(ExcludeToggleCallback.filter())
async def toggle_excluded(
    callback: CallbackQuery,
    callback_data: ExcludeToggleCallback,
    state: FSMContext,
    db: Database,
) -> None:
    context = await _load_context(state)
    if context is None:
        await _stale(callback)
        return

    entries = await collect_period_categories(db, context.start, context.end)
    index = callback_data.number - 1
    if not 0 <= index < len(entries):
        # Записи успели измениться: перерисуем актуальный список.
        if await _render_exclude_list(callback, db, context, callback_data.page):
            await callback.answer(texts.EXCLUDE_CATEGORY_GONE, show_alert=True)
        else:
            await callback.answer(texts.EXCLUDE_NOTHING, show_alert=True)
        return

    key = entries[index].key
    excluded = set(context.excluded)
    excluded.symmetric_difference_update({key})  # было — вернуть, не было — исключить
    await _save_excluded(state, frozenset(excluded))

    await _render_exclude_list(
        callback,
        db,
        _StatsContext(context.title, context.start, context.end, frozenset(excluded)),
        callback_data.page,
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

    await state.clear()

    # Введена одна дата: это статистика за день (заголовок «за день» и одна дата).
    title = "за день" if start == end else "за период"
    await _remember_period(state, title, start, end)
    text, markup = await _stats_view(db, _StatsContext(title, start, end, frozenset()))
    await edit_prompt(bot, message.chat.id, prompt_id, text, markup)
