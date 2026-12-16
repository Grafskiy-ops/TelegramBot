from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.models import TradingResult
from handlers.trading.catalog import FIELD_BUTTONS
from handlers.trading.callbacks import (
    AnalyticsAction,
    AnalyticsCallback,
    DeleteCallback,
    EditCallback,
    EditField,
    ListCallback,
    RecordCallback,
    RecordMode,
    StatsAction,
    StatsCallback,
    TradingAction,
    TradingCallback,
)
from services.pagination import Page
from utils.keyboards import BACK_TEXT, numbered_list_keyboard


def _back(builder: InlineKeyboardBuilder, action: TradingAction) -> None:
    builder.button(text=BACK_TEXT, callback_data=TradingCallback(action=action).pack())


def trading_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    buttons = (
        ("➕ Добавить результат", TradingAction.ADD),
        ("📊 Статистика", TradingAction.STATS),
        ("🔬 Аналитика", TradingAction.ANALYTICS),
        ("🗑 Удалить запись", TradingAction.DELETE),
        ("✏️ Редактировать запись", TradingAction.EDIT),
        (BACK_TEXT, TradingAction.CLOSE),
    )
    for text, action in buttons:
        builder.button(text=text, callback_data=TradingCallback(action=action).pack())
    builder.adjust(1)
    return builder.as_markup()


def back_to_menu() -> InlineKeyboardMarkup:
    """Одна кнопка «Назад» -> меню раздела."""
    builder = InlineKeyboardBuilder()
    _back(builder, TradingAction.MENU)
    return builder.as_markup()


def stats_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    buttons = (
        ("📆 Статистика за день", StatsAction.DAY),
        ("📅 Статистика за неделю", StatsAction.WEEK),
        ("📊 Статистика за месяц", StatsAction.MONTH),
        ("♾ Статистика за всё время", StatsAction.ALL),
        ("🗓 Статистика за выбранный период", StatsAction.CUSTOM),
    )
    for text, action in buttons:
        builder.button(text=text, callback_data=StatsCallback(action=action).pack())
    _back(builder, TradingAction.MENU)
    builder.adjust(1)
    return builder.as_markup()


def back_to_stats() -> InlineKeyboardMarkup:
    """Одна кнопка «Назад» -> меню статистики."""
    builder = InlineKeyboardBuilder()
    _back(builder, TradingAction.STATS)
    return builder.as_markup()


def analytics_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    buttons = (
        ("📅 За неделю", AnalyticsAction.WEEK),
        ("📊 За месяц", AnalyticsAction.MONTH),
        ("♾ За весь период", AnalyticsAction.ALL),
        ("🗓 За выбранный период", AnalyticsAction.CUSTOM),
    )
    for text, action in buttons:
        builder.button(text=text, callback_data=AnalyticsCallback(action=action).pack())
    _back(builder, TradingAction.MENU)
    builder.adjust(1)
    return builder.as_markup()


def back_to_analytics() -> InlineKeyboardMarkup:
    """Одна кнопка «Назад» -> меню аналитики."""
    builder = InlineKeyboardBuilder()
    _back(builder, TradingAction.ANALYTICS)
    return builder.as_markup()


def records_list(mode: RecordMode, page: Page[TradingResult]) -> InlineKeyboardMarkup:
    """Кнопки с порядковыми номерами записей, листание и «Назад» в меню раздела."""
    has_prev = page.page > 0
    has_next = page.page < page.pages - 1
    return numbered_list_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            RecordCallback(mode=mode, record_id=item.id).pack() for item in page.items
        ],
        prev_callback=(
            ListCallback(mode=mode, page=page.page - 1).pack() if has_prev else None
        ),
        next_callback=(
            ListCallback(mode=mode, page=page.page + 1).pack() if has_next else None
        ),
        back_callback=TradingCallback(action=TradingAction.MENU).pack(),
    )


def delete_confirm(record: TradingResult, back_page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🗑 Да, удалить",
        callback_data=DeleteCallback(record_id=record.id).pack(),
    )
    builder.button(
        text="🔙 Отмена",
        callback_data=ListCallback(mode=RecordMode.DELETE, page=back_page).pack(),
    )
    builder.adjust(1)
    return builder.as_markup()


def edit_card(record: TradingResult, back_page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for field, text in FIELD_BUTTONS.items():
        builder.button(
            text=text,
            callback_data=EditCallback(
                field=EditField(field.value), record_id=record.id
            ).pack(),
        )
    builder.button(
        text="📅 Дата",
        callback_data=EditCallback(field=EditField.DATE, record_id=record.id).pack(),
    )
    builder.button(
        text=BACK_TEXT,
        callback_data=ListCallback(mode=RecordMode.EDIT, page=back_page).pack(),
    )
    builder.adjust(2)
    return builder.as_markup()


def back_to_card(record_id: int) -> InlineKeyboardMarkup:
    """Одна кнопка «Назад» -> карточка редактируемой записи."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text=BACK_TEXT,
        callback_data=RecordCallback(mode=RecordMode.EDIT, record_id=record_id).pack(),
    )
    return builder.as_markup()
