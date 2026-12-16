"""Тексты сообщений раздела «Финансы»."""

from datetime import date
from decimal import Decimal

from database.models import Category, PaymentMethod, Transaction, TransactionKind
from handlers.finance.callbacks import RecordMode
from handlers.finance.catalog import CATEGORY_LABELS, METHOD_EMOJI, METHOD_LABELS
from services.finance import CategoryTotal, KindSummary, PeriodStats
from services.numbers import format_number
from services.pagination import Page
from utils.text import esc

FINANCE_MENU = "💼 Раздел 'Финансы'\n\nВыберите что хотите сделать."
STATS_MENU = "📊 Статистика\n\nВыберите период."

PERIOD_PROMPT = (
    "📆 Введите период в формате:\n"
    "дд:мм:гг - дд:мм:гг\n\n"
    "Или одну дату (дд:мм:гг): тогда будет показана статистика за этот день.\n\n"
    "Например: 01:12:26 - 08:12:26 или 05:12:26"
)
PERIOD_FORMAT_ERROR = (
    "❌ Неверный формат!\n\n"
    "Введите период в формате:\n"
    "дд:мм:гг - дд:мм:гг\n"
    "или одну дату: дд:мм:гг\n\n"
    "Например: 01:12:26 - 08:12:26 или 05:12:26"
)
PERIOD_INVALID_DATE = (
    "❌ Такой даты нет в календаре.\n\n"
    "Введите период в формате:\n"
    "дд:мм:гг - дд:мм:гг\n"
    "или одну дату: дд:мм:гг"
)
PERIOD_ORDER_ERROR = (
    "❌ Начало периода позже его конца.\n\n"
    "Введите период в формате:\n"
    "дд:мм:гг - дд:мм:гг"
)

DATE_PROMPT = "📅 Введите новую дату в формате:\nдд:мм:гг\n\nНапример: 08:12:26"
DATE_FORMAT_ERROR = (
    "❌ Неверный формат!\n\n"
    "Введите дату в формате:\n"
    "дд:мм:гг\n\n"
    "Например: 08:12:26"
)
DATE_INVALID_ERROR = "❌ Такой даты нет в календаре.\n\nВведите дату в формате:\nдд:мм:гг"
DATE_FUTURE_ERROR = "❌ Дата не может быть в будущем.\n\nВведите дату в формате:\nдд:мм:гг"
RECORD_NOT_FOUND = "❌ Запись не найдена."

AMOUNT_ERROR = (
    "❌ Сумма должна быть положительным числом "
    "(можно с запятой, до 2 знаков после неё).\n\n💰 Введите сумму:"
)
TITLE_EMPTY_ERROR = "❌ Название не может быть пустым.\n\n"
TITLE_TOO_LONG_ERROR = "❌ Слишком длинное название (не более {limit} символов).\n\n"

_KIND_TITLES = {
    TransactionKind.EXPENSE: "📉 Добавление расхода",
    TransactionKind.INCOME: "📈 Добавление дохода",
}
_KIND_DONE = {
    TransactionKind.EXPENSE: "✅ Расход добавлен!",
    TransactionKind.INCOME: "✅ Доход добавлен!",
}
_METHOD_QUESTION = {
    TransactionKind.EXPENSE: "Как вы заплатили?",
    TransactionKind.INCOME: "Как вы получили деньги?",
}


def category_text(category: Category, custom_title: str | None = None) -> str:
    """Название категории для показа (с экранированием названия из «Другое»)."""
    label = CATEGORY_LABELS[category]
    if category is Category.OTHER and custom_title:
        return f"{label}: {esc(custom_title)}"
    return label


def _selection(
    kind: TransactionKind,
    method: PaymentMethod | None = None,
    category: Category | None = None,
    custom_title: str | None = None,
) -> str:
    """Шапка с уже выбранными пунктами."""
    lines = [_KIND_TITLES[kind]]
    if method is not None:
        lines.append(f"Способ: {METHOD_LABELS[method]}")
    if category is not None:
        lines.append(f"Категория: {category_text(category, custom_title)}")
    return "\n".join(lines)


def choose_method(kind: TransactionKind) -> str:
    return f"{_selection(kind)}\n\n{_METHOD_QUESTION[kind]}"


def choose_category(kind: TransactionKind, method: PaymentMethod) -> str:
    return f"{_selection(kind, method)}\n\nВыберите категорию:"


def ask_title(kind: TransactionKind, method: PaymentMethod) -> str:
    return (
        f"{_selection(kind, method, Category.OTHER)}\n\n"
        "✏️ Введите название (например: Кофе):"
    )


def ask_amount(
    kind: TransactionKind,
    method: PaymentMethod,
    category: Category,
    custom_title: str | None = None,
) -> str:
    return (
        f"{_selection(kind, method, category, custom_title)}\n\n"
        "💰 Введите сумму (можно с запятой):"
    )


def transaction_added(
    kind: TransactionKind,
    method: PaymentMethod,
    category: Category,
    custom_title: str | None,
    amount: Decimal,
) -> str:
    return (
        f"{_KIND_DONE[kind]}\n\n"
        f"💳 Способ: {METHOD_LABELS[method]}\n"
        f"🏷 Категория: {category_text(category, custom_title)}\n"
        f"💰 Сумма: {format_number(amount)}"
    )


# ---- Статистика -------------------------------------------------------------

# Сколько категорий показывать в каждом блоке: чтобы сообщение не превысило
# лимит Telegram (4096 символов), если пользователь заведёт много своих названий.
CATEGORIES_LIMIT = 10


def _category_lines(entries: list[CategoryTotal]) -> list[str]:
    lines = [
        f"• {category_text(entry.category, entry.custom_title)} — {format_number(entry.amount)}"
        for entry in entries[:CATEGORIES_LIMIT]
    ]
    if len(entries) > CATEGORIES_LIMIT:
        lines.append(f"…и ещё {len(entries) - CATEGORIES_LIMIT}")
    return lines


def _kind_block(title: str, summary: KindSummary) -> str:
    lines = [f"{title}: {format_number(summary.total)}"]
    if summary.total:
        for method, label in METHOD_LABELS.items():
            amount = summary.by_method[method]
            if method is PaymentMethod.UNSPECIFIED and not amount:
                continue
            lines.append(f"{label}: {format_number(amount)}")
        lines.extend(_category_lines(summary.by_category))
    return "\n".join(lines)


def _balance_block(stats: PeriodStats) -> str:
    lines = [f"💰 Баланс: {format_number(stats.balance, signed=True)}"]
    for method, label in METHOD_LABELS.items():
        used = stats.income.by_method[method] or stats.expense.by_method[method]
        if method is PaymentMethod.UNSPECIFIED and not used:
            continue
        lines.append(f"{label}: {format_number(stats.balance_by_method(method), signed=True)}")
    return "\n".join(lines)


def period_range(start: date, end: date) -> str:
    first = start.strftime("%d.%m.%Y")
    if start == end:
        return first
    return f"{first} — {end.strftime('%d.%m.%Y')}"


_KIND_MARK = {
    TransactionKind.INCOME: "📈",
    TransactionKind.EXPENSE: "📉",
}


def _excluded_line(excluded: tuple[CategoryTotal, ...]) -> str:
    names = [
        f"{_KIND_MARK[entry.kind]} {category_text(entry.category, entry.custom_title)}"
        for entry in excluded[:CATEGORIES_LIMIT]
    ]
    if len(excluded) > CATEGORIES_LIMIT:
        names.append(f"…и ещё {len(excluded) - CATEGORIES_LIMIT}")
    return f"🚫 Исключено: {', '.join(names)}"


def period_stats(title: str, stats: PeriodStats) -> str:
    """title: «за день», «за неделю», «за месяц», «за период»."""
    header = f"📊 Статистика {title}\n🗓 {period_range(stats.start, stats.end)}"
    if stats.excluded:
        header = f"{header}\n{_excluded_line(stats.excluded)}"

    what = "день" if stats.start == stats.end else "период"
    if not stats.has_operations:
        return f"{header}\n\nОпераций за этот {what} нет."
    if stats.operations_count == 0:
        return f"{header}\n\nВсе операции за этот {what} исключены."

    return "\n\n".join(
        [
            header,
            _kind_block("📈 Доходы", stats.income),
            _kind_block("📉 Расходы", stats.expense),
            _balance_block(stats),
        ]
    )


# ---- Исключение категорий из статистики -----------------------------------------

EXCLUDE_STALE = "Статистика устарела. Откройте её заново."
EXCLUDE_NOTHING = "За этот период нет категорий для исключения."
EXCLUDE_CATEGORY_GONE = "Список изменился, откройте его заново."


def exclude_list(
    start: date,
    end: date,
    page: Page[CategoryTotal],
    excluded_keys: frozenset[str],
) -> str:
    """Список категорий периода со сквозными номерами (доходы, затем расходы)."""
    header = (
        f"🚫 Исключение категорий\n🗓 {period_range(start, end)} · "
        f"страница {page.page + 1} из {page.pages}"
    )

    lines: list[str] = []
    current_kind: TransactionKind | None = None
    for offset, entry in enumerate(page.items):
        if entry.kind is not current_kind:
            current_kind = entry.kind
            if lines:
                lines.append("")
            lines.append("📈 Доходы" if current_kind is TransactionKind.INCOME else "📉 Расходы")
        mark = "🚫 " if entry.key in excluded_keys else ""
        lines.append(
            f"{page.first_number + offset}. {mark}"
            f"{category_text(entry.category, entry.custom_title)} — {format_number(entry.amount)}"
        )

    hint = (
        "Выберите номер категории, чтобы исключить её из статистики. "
        "Повторное нажатие вернёт категорию (🚫 — исключена)."
    )
    return f"{header}\n\n" + "\n".join(lines) + f"\n\n{hint}"


# ---- Удаление и редактирование записей ----------------------------------------

_KIND_NAMES = {
    TransactionKind.EXPENSE: "📉 Расходы",
    TransactionKind.INCOME: "📈 Доходы",
}
_MODE_TITLES = {
    RecordMode.DELETE: "🗑 Удаление записи",
    RecordMode.EDIT: "✏️ Редактирование записи",
}
_KIND_QUESTION = {
    RecordMode.DELETE: "Какую запись удалить?",
    RecordMode.EDIT: "Какую запись редактировать?",
}
# Названия в списках обрезаем, чтобы строки не переносились.
_TITLE_IN_LIST_LIMIT = 25


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def choose_record_kind(mode: RecordMode) -> str:
    return f"{_MODE_TITLES[mode]}\n\n{_KIND_QUESTION[mode]}"


def record_category(record: Transaction, *, short: bool = False) -> str:
    """Категория записи; у записей с названием оно показывается после двоеточия
    («Другое: Кофе», «Принтер: Бумага 500 лист»)."""
    label = CATEGORY_LABELS[record.category]
    if not record.custom_title:
        return label
    title = _short(record.custom_title, _TITLE_IN_LIST_LIMIT) if short else record.custom_title
    return f"{label}: {esc(title)}"


def _record_line(number: int, record: Transaction) -> str:
    return (
        f"{number}. {record.created_at:%d.%m.%y} "
        f"{METHOD_EMOJI[record.method]} {record_category(record, short=True)} "
        f"— {format_number(record.amount)}"
    )


def records_list(
    mode: RecordMode,
    kind: TransactionKind,
    page: Page[Transaction],
    notice: str | None = None,
) -> str:
    parts = []
    if notice:
        parts.append(notice)

    header = f"{_MODE_TITLES[mode]}\n{_KIND_NAMES[kind]}"
    if page.total == 0:
        parts.append(f"{header}\n\nЗаписей пока нет.")
        return "\n\n".join(parts)

    header += f" · страница {page.page + 1} из {page.pages}"
    lines = "\n".join(
        _record_line(page.first_number + index, item)
        for index, item in enumerate(page.items)
    )
    parts.append(f"{header}\n\n{lines}\n\nВыберите номер записи:")
    return "\n\n".join(parts)


def record_details(record: Transaction) -> str:
    kind_line = (
        "📉 Расход" if record.kind is TransactionKind.EXPENSE else "📈 Доход"
    )
    return (
        f"{kind_line}\n"
        f"💳 Способ: {METHOD_LABELS[record.method]}\n"
        f"🏷 Категория: {record_category(record)}\n"
        f"💰 Сумма: {format_number(record.amount)}\n"
        f"📅 Дата: {record.created_at:%d.%m.%Y}"
    )


def delete_confirm(record: Transaction) -> str:
    return f"🗑 Удалить эту запись?\n\n{record_details(record)}"


def edit_card(record: Transaction, notice: str | None = None) -> str:
    text = f"✏️ Редактирование записи\n\n{record_details(record)}"
    if notice:
        text = f"{notice}\n\n{text}"
    return text


def edit_choose_method(record: Transaction) -> str:
    return "✏️ Редактирование записи\n\nВыберите новый способ:"


def edit_choose_category(record: Transaction) -> str:
    return "✏️ Редактирование записи\n\nВыберите новую категорию:"


def edit_ask_title(record: Transaction) -> str:
    return "✏️ Редактирование записи\n\n✏️ Введите название (например: Кофе):"


def edit_ask_amount(record: Transaction) -> str:
    return (
        "✏️ Редактирование записи\n"
        f"Сейчас: {format_number(record.amount)}\n\n"
        "💰 Введите новую сумму (можно с запятой):"
    )


def edit_ask_date(record: Transaction) -> str:
    return (
        "✏️ Редактирование записи\n"
        f"Сейчас: {record.created_at:%d.%m.%Y}\n\n"
        f"{DATE_PROMPT}"
    )


RECORD_DELETED = "✅ Запись удалена."


NOTICE_METHOD_CHANGED = "✅ Способ изменён."
NOTICE_CATEGORY_CHANGED = "✅ Категория изменена."
NOTICE_AMOUNT_CHANGED = "✅ Сумма изменена."
NOTICE_DATE_CHANGED = "✅ Дата изменена."
