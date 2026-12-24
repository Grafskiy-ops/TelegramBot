"""Расходы раздела «Принтер».

Отдельной таблицы нет: расход принтера - это запись журнала `transactions` с
kind = 'expense' и category = 'printer'. Читаем через представление `printer_expenses`
(id совпадает с id записи в `transactions`), а добавляем, меняем и удаляем прямо в
`transactions`. Поэтому «Принтер» и «Финансы» всегда показывают одни и те же данные.
"""

from datetime import datetime
from decimal import Decimal

import aiosqlite

from database import transactions
from database.models import Category, Expense, PaymentMethod, TransactionKind
from database.money import from_cents, to_cents
from database.crypto import encrypt_amount


async def add(
    conn: aiosqlite.Connection,
    description: str,
    amount: Decimal | int,
    method: PaymentMethod,
    created_at: datetime,
    finance_key: bytes | None = None,
) -> int:
    return await transactions.add(
        conn,
        kind=TransactionKind.EXPENSE,
        method=method,
        category=Category.PRINTER,
        custom_title=description,
        amount=Decimal(amount),
        created_at=created_at,
        finance_key=finance_key,
    )


async def get(conn: aiosqlite.Connection, expense_id: int) -> Expense | None:
    cursor = await conn.execute(
        "SELECT * FROM printer_expenses WHERE id = ?", (expense_id,)
    )
    row = await cursor.fetchone()
    return Expense.from_row(row) if row else None


async def get_recent(conn: aiosqlite.Connection, limit: int) -> list[Expense]:
    """Последние `limit` расходов в хронологическом порядке (старые сверху)."""
    cursor = await conn.execute(
        "SELECT * FROM printer_expenses ORDER BY id DESC LIMIT ?", (limit,)
    )
    rows = await cursor.fetchall()
    return [Expense.from_row(row) for row in reversed(rows)]


async def get_page(
    conn: aiosqlite.Connection, limit: int, offset: int
) -> list[Expense]:
    """Расходы от новых к старым (для постраничного списка)."""
    cursor = await conn.execute(
        "SELECT * FROM printer_expenses ORDER BY id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    )
    return [Expense.from_row(row) for row in await cursor.fetchall()]


async def position(conn: aiosqlite.Connection, expense_id: int) -> int:
    """Сколько расходов стоят в списке (новые сверху) выше этого."""
    cursor = await conn.execute(
        "SELECT COUNT(*) FROM printer_expenses WHERE id > ?", (expense_id,)
    )
    row = await cursor.fetchone()
    return row[0]


async def count(conn: aiosqlite.Connection) -> int:
    cursor = await conn.execute("SELECT COUNT(*) FROM printer_expenses")
    row = await cursor.fetchone()
    return row[0]


async def total_amount(conn: aiosqlite.Connection) -> Decimal:
    cursor = await conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM printer_expenses"
    )
    row = await cursor.fetchone()
    return from_cents(row[0])


async def update(
    conn: aiosqlite.Connection,
    expense_id: int,
    description: str,
    amount: Decimal | int,
    finance_key: bytes | None = None,
) -> None:
    await conn.execute(
        "UPDATE transactions SET custom_title = ?, amount = ? "
        "WHERE id = ? AND kind = 'expense' AND category = 'printer'",
        (description, encrypt_amount(finance_key, to_cents(amount)), expense_id),
    )


async def delete(conn: aiosqlite.Connection, expense_id: int) -> bool:
    cursor = await conn.execute(
        "DELETE FROM transactions "
        "WHERE id = ? AND kind = 'expense' AND category = 'printer'",
        (expense_id,),
    )
    return cursor.rowcount > 0
