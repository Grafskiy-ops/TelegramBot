from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.models import PaymentMethod, Transaction, TransactionKind
from handlers.finance.callbacks import (
    AddCallback,
    CategoryCallback,
    DeleteCallback,
    EditCallback,
    EditCategoryCallback,
    EditField,
    EditMethodCallback,
    FinanceAction,
    FinanceCallback,
    ListCallback,
    MethodCallback,
    RecordCallback,
    RecordMode,
    StatsAction,
    StatsCallback,
)
from handlers.finance.catalog import (
    CATEGORIES_BY_KIND,
    CATEGORY_LABELS,
    METHOD_LABELS,
    SELECTABLE_METHODS,
)
from services.pagination import Page
from utils.keyboards import numbered_list_keyboard

BACK_TEXT = "🔙 Назад"


def finance_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="➕ Добавить расход",
        callback_data=AddCallback(kind=TransactionKind.EXPENSE).pack(),
    )
    builder.button(
        text="➕ Добавить доход",
        callback_data=AddCallback(kind=TransactionKind.INCOME).pack(),
    )
    builder.button(
        text="📊 Статистика",
        callback_data=FinanceCallback(action=FinanceAction.STATS).pack(),
    )
    builder.button(
        text="🗑 Удалить запись",
        callback_data=FinanceCallback(action=FinanceAction.DELETE).pack(),
    )
    builder.button(
        text="✏️ Редактировать запись",
        callback_data=FinanceCallback(action=FinanceAction.EDIT).pack(),
    )
    builder.button(
        text=BACK_TEXT,
        callback_data=FinanceCallback(action=FinanceAction.CLOSE).pack(),
    )
    builder.adjust(1)
    return builder.as_markup()


def back_to_menu() -> InlineKeyboardMarkup:
    """Одна кнопка «Назад» -> меню раздела."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text=BACK_TEXT,
        callback_data=FinanceCallback(action=FinanceAction.MENU).pack(),
    )
    return builder.as_markup()


def method_picker(kind: TransactionKind) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for method in SELECTABLE_METHODS:
        builder.button(
            text=METHOD_LABELS[method],
            callback_data=MethodCallback(kind=kind, method=method).pack(),
        )
    builder.button(
        text=BACK_TEXT,
        callback_data=FinanceCallback(action=FinanceAction.MENU).pack(),
    )
    builder.adjust(2)
    return builder.as_markup()


def category_picker(kind: TransactionKind, method: PaymentMethod) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for category in CATEGORIES_BY_KIND[kind]:
        builder.button(
            text=CATEGORY_LABELS[category],
            callback_data=CategoryCallback(
                kind=kind, method=method, category=category
            ).pack(),
        )
    # «Назад» возвращает на шаг выбора способа.
    builder.button(text=BACK_TEXT, callback_data=AddCallback(kind=kind).pack())
    builder.adjust(2)
    return builder.as_markup()


def stats_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    buttons = (
        ("📅 Статистика за неделю", StatsAction.WEEK),
        ("🗓 Статистика за месяц", StatsAction.MONTH),
        ("📆 Статистика за выбранный период", StatsAction.CUSTOM),
    )
    for text, action in buttons:
        builder.button(text=text, callback_data=StatsCallback(action=action).pack())
    builder.button(
        text=BACK_TEXT,
        callback_data=FinanceCallback(action=FinanceAction.MENU).pack(),
    )
    builder.adjust(1)
    return builder.as_markup()


def back_to_stats() -> InlineKeyboardMarkup:
    """Одна кнопка «Назад» -> меню статистики."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text=BACK_TEXT,
        callback_data=FinanceCallback(action=FinanceAction.STATS).pack(),
    )
    return builder.as_markup()


# ---- Удаление и редактирование записей --------------------------------------

_KIND_BUTTONS = (
    ("📉 Расходы", TransactionKind.EXPENSE),
    ("📈 Доходы", TransactionKind.INCOME),
)


def kind_picker(mode: RecordMode) -> InlineKeyboardMarkup:
    """Выбор: расходы или доходы."""
    builder = InlineKeyboardBuilder()
    for text, kind in _KIND_BUTTONS:
        builder.button(
            text=text,
            callback_data=ListCallback(mode=mode, kind=kind, page=0).pack(),
        )
    builder.button(
        text=BACK_TEXT,
        callback_data=FinanceCallback(action=FinanceAction.MENU).pack(),
    )
    builder.adjust(2)
    return builder.as_markup()


def records_list(
    mode: RecordMode, kind: TransactionKind, page: Page[Transaction]
) -> InlineKeyboardMarkup:
    """Кнопки с порядковыми номерами записей, листание и «Назад» к выбору вида."""
    back_action = (
        FinanceAction.DELETE if mode is RecordMode.DELETE else FinanceAction.EDIT
    )
    has_prev = page.page > 0
    has_next = page.page < page.pages - 1
    return numbered_list_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            RecordCallback(mode=mode, record_id=item.id).pack() for item in page.items
        ],
        prev_callback=(
            ListCallback(mode=mode, kind=kind, page=page.page - 1).pack()
            if has_prev else None
        ),
        next_callback=(
            ListCallback(mode=mode, kind=kind, page=page.page + 1).pack()
            if has_next else None
        ),
        back_callback=FinanceCallback(action=back_action).pack(),
    )


def delete_confirm(record: Transaction, back_page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🗑 Да, удалить",
        callback_data=DeleteCallback(record_id=record.id).pack(),
    )
    builder.button(
        text="🔙 Отмена",
        callback_data=ListCallback(
            mode=RecordMode.DELETE, kind=record.kind, page=back_page
        ).pack(),
    )
    builder.adjust(1)
    return builder.as_markup()


def edit_card(record: Transaction, back_page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    fields = (
        ("💳 Способ", EditField.METHOD),
        ("🏷 Категория", EditField.CATEGORY),
        ("💰 Сумма", EditField.AMOUNT),
        ("📅 Дата", EditField.DATE),
    )
    for text, field in fields:
        builder.button(
            text=text,
            callback_data=EditCallback(field=field, record_id=record.id).pack(),
        )
    builder.button(
        text=BACK_TEXT,
        callback_data=ListCallback(
            mode=RecordMode.EDIT, kind=record.kind, page=back_page
        ).pack(),
    )
    builder.adjust(2, 2, 1)
    return builder.as_markup()


def back_to_card(record_id: int) -> InlineKeyboardMarkup:
    """Одна кнопка «Назад» -> карточка редактируемой записи."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text=BACK_TEXT,
        callback_data=RecordCallback(mode=RecordMode.EDIT, record_id=record_id).pack(),
    )
    return builder.as_markup()


def edit_method_picker(record: Transaction) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for method in SELECTABLE_METHODS:
        builder.button(
            text=METHOD_LABELS[method],
            callback_data=EditMethodCallback(
                record_id=record.id, method=method
            ).pack(),
        )
    builder.button(
        text=BACK_TEXT,
        callback_data=RecordCallback(mode=RecordMode.EDIT, record_id=record.id).pack(),
    )
    builder.adjust(2)
    return builder.as_markup()


def edit_category_picker(record: Transaction) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for category in CATEGORIES_BY_KIND[record.kind]:
        builder.button(
            text=CATEGORY_LABELS[category],
            callback_data=EditCategoryCallback(
                record_id=record.id, category=category
            ).pack(),
        )
    builder.button(
        text=BACK_TEXT,
        callback_data=RecordCallback(mode=RecordMode.EDIT, record_id=record.id).pack(),
    )
    builder.adjust(2)
    return builder.as_markup()
