"""Логика раздела «Финансы»: запись операций, периоды, подсчёт статистики.

Здесь нет ничего про Telegram: только данные и расчёты, поэтому всё легко
проверять отдельно от бота.
"""

from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from datetime import date, datetime, time, timedelta

import aiosqlite

from database import Database
from database import expenses, transactions
from database.models import Category, PaymentMethod, Transaction, TransactionKind
from services.numbers import parse_decimal
from services.pagination import PAGE_SIZE, Page, clamp_page, page_count
from services.periods import ensure_not_future


# ---- Ввод суммы --------------------------------------------------------------


def parse_amount(text: str) -> Decimal:
    """«1 250,5» -> Decimal('1250.5'). Положительное число, можно с запятой
    или точкой (не больше двух знаков после запятой); пробелы внутри
    числа («1 500») допускаются."""
    cleaned = text.strip().replace(" ", "").replace("\u00a0", "")
    value = parse_decimal(cleaned, max_decimals=2)  # ValueError, если не число
    if value <= 0:
        raise ValueError("Сумма должна быть больше нуля.")
    return value


# ---- Запись операции ---------------------------------------------------------


async def add_transaction(
    db: Database,
    *,
    kind: TransactionKind,
    method: PaymentMethod,
    category: Category,
    custom_title: str | None,
    amount: Decimal,
) -> int:
    async with db.transaction() as conn:
        return await transactions.add(
            conn,
            kind=kind,
            method=method,
            category=category,
            custom_title=custom_title,
            amount=amount,
            created_at=datetime.now(),
        )


# ---- Статистика --------------------------------------------------------------


def category_key(kind: TransactionKind, category: Category, title: str | None) -> str:
    """Стабильный ключ строки статистики: «вид:категория:название».

    Название различает строки только в «Другое» (как и в самой статистике).
    По ключу категория исключается из статистики; ключи хранятся в FSM-данных.
    """
    return f"{kind.value}:{category.value}:{title or ''}"


def transaction_key(item: Transaction) -> str:
    title = item.custom_title if item.category is Category.OTHER else None
    return category_key(item.kind, item.category, title)


@dataclass(frozen=True, slots=True)
class CategoryTotal:
    kind: TransactionKind
    category: Category
    custom_title: str | None
    amount: Decimal

    @property
    def key(self) -> str:
        return category_key(self.kind, self.category, self.custom_title)


@dataclass(frozen=True, slots=True)
class KindSummary:
    """Итоги по одному виду операций (все доходы или все расходы)."""

    total: Decimal
    by_method: dict[PaymentMethod, Decimal]
    by_category: list[CategoryTotal]  # от большей суммы к меньшей


@dataclass(frozen=True, slots=True)
class PeriodStats:
    start: date  # первый день периода (включительно)
    end: date  # последний день периода (включительно)
    income: KindSummary
    expense: KindSummary
    operations_count: int  # операции, попавшие в статистику (без исключённых)
    excluded: tuple[CategoryTotal, ...] = ()  # исключённые категории периода
    excluded_count: int = 0  # сколько операций скрыто исключением

    @property
    def balance(self) -> Decimal:
        return self.income.total - self.expense.total

    def balance_by_method(self, method: PaymentMethod) -> Decimal:
        return self.income.by_method[method] - self.expense.by_method[method]

    @property
    def has_operations(self) -> bool:
        """Есть ли за период хоть одна операция (в том числе исключённая)."""
        return self.operations_count + self.excluded_count > 0


def _summarize(kind: TransactionKind, items: list[Transaction]) -> KindSummary:
    by_method = dict.fromkeys(PaymentMethod, Decimal(0))
    by_category: dict[tuple[Category, str | None], Decimal] = defaultdict(Decimal)

    for item in items:
        by_method[item.method] += item.amount
        # Название различает записи только в «Другое». У остальных категорий
        # (например, автозаписей «Принтера») оно описывает одну операцию,
        # а в статистике они должны складываться в одну строку категории.
        title = item.custom_title if item.category is Category.OTHER else None
        by_category[(item.category, title)] += item.amount

    categories = [
        CategoryTotal(kind, category, title, amount)
        for (category, title), amount in by_category.items()
    ]
    # Одинаковые суммы упорядочиваем по ключу: нумерация в списке исключения
    # не должна «прыгать» между запросами.
    categories.sort(key=lambda entry: (-entry.amount, entry.key))

    return KindSummary(
        total=sum(by_method.values(), Decimal(0)),
        by_method=by_method,
        by_category=categories,
    )


def build_stats(
    start: date,
    end: date,
    items: list[Transaction],
    excluded: frozenset[str] = frozenset(),
) -> PeriodStats:
    """Статистика по операциям; категории с ключами из excluded не учитываются."""
    kept = [item for item in items if transaction_key(item) not in excluded]
    hidden = [item for item in items if transaction_key(item) in excluded]

    hidden_entries = [
        entry
        for kind in (TransactionKind.INCOME, TransactionKind.EXPENSE)
        for entry in _summarize(kind, [i for i in hidden if i.kind is kind]).by_category
    ]
    return PeriodStats(
        start=start,
        end=end,
        income=_summarize(
            TransactionKind.INCOME, [i for i in kept if i.kind is TransactionKind.INCOME]
        ),
        expense=_summarize(
            TransactionKind.EXPENSE, [i for i in kept if i.kind is TransactionKind.EXPENSE]
        ),
        operations_count=len(kept),
        excluded=tuple(hidden_entries),
        excluded_count=len(hidden),
    )


def period_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """Дни с start по end включительно -> [начало, конец) для запроса в БД.

    Конец берём как начало следующего дня: так целиком входит последний день.
    """
    return datetime.combine(start, time.min), datetime.combine(
        end + timedelta(days=1), time.min
    )


async def collect_period_stats(
    db: Database,
    start: date,
    end: date,
    excluded: frozenset[str] = frozenset(),
) -> PeriodStats:
    """Статистика за дни с start по end включительно (без исключённых категорий)."""
    period_start, period_end = period_bounds(start, end)
    items = await transactions.get_between(db.conn, period_start, period_end)
    return build_stats(start, end, items, excluded)


async def collect_period_categories(
    db: Database, start: date, end: date
) -> list[CategoryTotal]:
    """Все категории периода для списка исключения (без учёта исключений):
    сначала доходы, затем расходы, внутри вида от большей суммы к меньшей.
    Порядок = сквозная нумерация в списке (1, 2, 3, ...)."""
    stats = await collect_period_stats(db, start, end)
    return [*stats.income.by_category, *stats.expense.by_category]


# ---- Просмотр, удаление и изменение записей ------------------------------------

async def get_records_page(
    db: Database, kind: TransactionKind, page: int
) -> Page[Transaction]:
    """Страница записей одного вида, от новых к старым."""
    total = await transactions.count(db.conn, kind)
    page = clamp_page(page, total)
    items = await transactions.get_page(db.conn, kind, PAGE_SIZE, page * PAGE_SIZE)
    return Page(items=items, page=page, pages=page_count(total), total=total)


async def get_record(db: Database, transaction_id: int) -> Transaction | None:
    return await transactions.get(db.conn, transaction_id)


async def page_of_record(db: Database, record: Transaction) -> int:
    """На какой странице списка (с нуля) находится запись."""
    return await transactions.position(db.conn, record) // PAGE_SIZE


async def delete_record(db: Database, transaction_id: int) -> Transaction | None:
    """Удаляет запись. Возвращает удалённую или None, если её уже нет."""
    async with db.transaction() as conn:
        record = await transactions.get(conn, transaction_id)
        if record is None:
            return None
        await transactions.delete(conn, transaction_id)
        return record


async def _update_record(
    db: Database,
    transaction_id: int,
    apply: Callable[[aiosqlite.Connection, Transaction], Awaitable[None]],
) -> Transaction | None:
    async with db.transaction() as conn:
        record = await transactions.get(conn, transaction_id)
        if record is None:
            return None
        await apply(conn, record)
        return await transactions.get(conn, transaction_id)


async def change_method(
    db: Database, transaction_id: int, method: PaymentMethod
) -> Transaction | None:
    return await _update_record(
        db, transaction_id,
        lambda conn, _: transactions.set_method(conn, transaction_id, method),
    )


async def change_category(
    db: Database, transaction_id: int, category: Category, custom_title: str | None
) -> Transaction | None:
    """Меняет категорию. Название хранится только у «Другое»; при смене на
    любую другую категорию оно сбрасывается. Если категория не меняется,
    название (например, описание автозаписи принтера) остаётся."""

    async def apply(conn: aiosqlite.Connection, record: Transaction) -> None:
        if category is not Category.OTHER and category is record.category:
            return
        title = custom_title if category is Category.OTHER else None
        await transactions.set_category(conn, transaction_id, category, title)
        if category is not Category.PRINTER:
            # Запись больше не «Принтер»: её расход не должен оставаться
            # в статистике принтера.
            await expenses.delete_by_transaction(conn, transaction_id)

    return await _update_record(db, transaction_id, apply)


async def change_amount(
    db: Database, transaction_id: int, amount: Decimal
) -> Transaction | None:

    async def apply(conn: aiosqlite.Connection, record: Transaction) -> None:
        await transactions.set_amount(conn, transaction_id, amount)
        # Расход принтера хранит целые суммы: копейки округляются.
        await expenses.set_amount_by_transaction(
            conn, transaction_id, int(amount.quantize(Decimal(1), ROUND_HALF_UP))
        )

    return await _update_record(db, transaction_id, apply)


async def change_date(
    db: Database, transaction_id: int, new_date: date
) -> Transaction | None:
    """Меняет дату записи, время суток остаётся прежним."""
    ensure_not_future(new_date)

    async def apply(conn: aiosqlite.Connection, record: Transaction) -> None:
        new_moment = datetime.combine(new_date, record.created_at.time())
        await transactions.set_created_at(conn, transaction_id, new_moment)
        await expenses.set_created_at_by_transaction(conn, transaction_id, new_moment)

    return await _update_record(db, transaction_id, apply)
