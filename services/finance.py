"""Логика раздела «Финансы»: запись операций, периоды, подсчёт статистики.

Здесь нет ничего про Telegram: только данные и расчёты, поэтому всё легко
проверять отдельно от бота.
"""

from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from datetime import date, datetime, time, timedelta

import aiosqlite

from database import Database
from database import transactions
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


@dataclass(frozen=True, slots=True)
class CategoryTotal:
    category: Category
    custom_title: str | None
    amount: Decimal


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
    operations_count: int

    @property
    def balance(self) -> Decimal:
        return self.income.total - self.expense.total

    def balance_by_method(self, method: PaymentMethod) -> Decimal:
        return self.income.by_method[method] - self.expense.by_method[method]


def _summarize(items: list[Transaction]) -> KindSummary:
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
        CategoryTotal(category, title, amount)
        for (category, title), amount in by_category.items()
    ]
    categories.sort(key=lambda entry: entry.amount, reverse=True)

    return KindSummary(
        total=sum(by_method.values(), Decimal(0)),
        by_method=by_method,
        by_category=categories,
    )


def build_stats(start: date, end: date, items: list[Transaction]) -> PeriodStats:
    return PeriodStats(
        start=start,
        end=end,
        income=_summarize([i for i in items if i.kind is TransactionKind.INCOME]),
        expense=_summarize([i for i in items if i.kind is TransactionKind.EXPENSE]),
        operations_count=len(items),
    )


async def collect_period_stats(db: Database, start: date, end: date) -> PeriodStats:
    """Статистика за дни с start по end включительно."""
    period_start = datetime.combine(start, time.min)
    # Конец берём как начало следующего дня: так целиком входит последний день.
    period_end = datetime.combine(end + timedelta(days=1), time.min)

    items = await transactions.get_between(db.conn, period_start, period_end)
    return build_stats(start, end, items)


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

    return await _update_record(db, transaction_id, apply)


async def change_amount(
    db: Database, transaction_id: int, amount: Decimal
) -> Transaction | None:
    return await _update_record(
        db, transaction_id,
        lambda conn, _: transactions.set_amount(conn, transaction_id, amount),
    )


async def change_date(
    db: Database, transaction_id: int, new_date: date
) -> Transaction | None:
    """Меняет дату записи, время суток остаётся прежним."""
    ensure_not_future(new_date)

    async def apply(conn: aiosqlite.Connection, record: Transaction) -> None:
        new_moment = datetime.combine(new_date, record.created_at.time())
        await transactions.set_created_at(conn, transaction_id, new_moment)

    return await _update_record(db, transaction_id, apply)
