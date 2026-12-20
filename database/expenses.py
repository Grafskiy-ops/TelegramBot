from datetime import datetime
from decimal import Decimal

import aiosqlite

from database.models import Expense
from database.money import from_cents, to_cents


async def add(
    conn: aiosqlite.Connection,
    description: str,
    amount: Decimal | int,
    created_at: datetime,
    transaction_id: int | None = None,
) -> int:
    cursor = await conn.execute(
        "INSERT INTO expenses (description, amount, created_at, transaction_id) "
        "VALUES (?, ?, ?, ?)",
        (
            description,
            to_cents(amount),
            created_at.isoformat(timespec="seconds"),
            transaction_id,
        ),
    )
    return cursor.lastrowid


async def get(conn: aiosqlite.Connection, expense_id: int) -> Expense | None:
    cursor = await conn.execute("SELECT * FROM expenses WHERE id = ?", (expense_id,))
    row = await cursor.fetchone()
    return Expense.from_row(row) if row else None


async def get_recent(conn: aiosqlite.Connection, limit: int) -> list[Expense]:
    """Последние `limit` расходов в хронологическом порядке (старые сверху)."""
    cursor = await conn.execute(
        "SELECT * FROM expenses ORDER BY id DESC LIMIT ?", (limit,)
    )
    rows = await cursor.fetchall()
    return [Expense.from_row(row) for row in reversed(rows)]


async def get_page(
    conn: aiosqlite.Connection, limit: int, offset: int
) -> list[Expense]:
    """Расходы от новых к старым (для постраничного списка)."""
    cursor = await conn.execute(
        "SELECT * FROM expenses ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
    )
    return [Expense.from_row(row) for row in await cursor.fetchall()]


async def position(conn: aiosqlite.Connection, expense_id: int) -> int:
    """Сколько расходов стоят в списке (новые сверху) выше этого."""
    cursor = await conn.execute(
        "SELECT COUNT(*) FROM expenses WHERE id > ?", (expense_id,)
    )
    row = await cursor.fetchone()
    return row[0]


async def count(conn: aiosqlite.Connection) -> int:
    cursor = await conn.execute("SELECT COUNT(*) FROM expenses")
    row = await cursor.fetchone()
    return row[0]


async def total_amount(conn: aiosqlite.Connection) -> Decimal:
    cursor = await conn.execute("SELECT COALESCE(SUM(amount), 0) FROM expenses")
    row = await cursor.fetchone()
    return from_cents(row[0])


async def update(
    conn: aiosqlite.Connection, expense_id: int, description: str, amount: Decimal | int
) -> None:
    await conn.execute(
        "UPDATE expenses SET description = ?, amount = ? WHERE id = ?",
        (description, to_cents(amount), expense_id),
    )


async def delete(conn: aiosqlite.Connection, expense_id: int) -> bool:
    cursor = await conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
    return cursor.rowcount > 0


# ---- Синхронизация с записью в «Финансах» ------------------------------------------


async def get_by_transaction(
    conn: aiosqlite.Connection, transaction_id: int
) -> Expense | None:
    cursor = await conn.execute(
        "SELECT * FROM expenses WHERE transaction_id = ?", (transaction_id,)
    )
    row = await cursor.fetchone()
    return Expense.from_row(row) if row else None


async def set_amount_by_transaction(
    conn: aiosqlite.Connection, transaction_id: int, amount: Decimal | int
) -> None:
    await conn.execute(
        "UPDATE expenses SET amount = ? WHERE transaction_id = ?",
        (to_cents(amount), transaction_id),
    )


async def set_created_at_by_transaction(
    conn: aiosqlite.Connection, transaction_id: int, created_at: datetime
) -> None:
    await conn.execute(
        "UPDATE expenses SET created_at = ? WHERE transaction_id = ?",
        (created_at.isoformat(timespec="seconds"), transaction_id),
    )


async def delete_by_transaction(
    conn: aiosqlite.Connection, transaction_id: int
) -> None:
    await conn.execute(
        "DELETE FROM expenses WHERE transaction_id = ?", (transaction_id,)
    )
