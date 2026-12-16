from datetime import datetime

import aiosqlite

from database.models import Expense


async def add(
    conn: aiosqlite.Connection,
    description: str,
    amount: int,
    created_at: datetime,
) -> int:
    cursor = await conn.execute(
        "INSERT INTO expenses (description, amount, created_at) VALUES (?, ?, ?)",
        (description, amount, created_at.isoformat(timespec="seconds")),
    )
    return cursor.lastrowid


async def get_recent(conn: aiosqlite.Connection, limit: int) -> list[Expense]:
    """Последние `limit` расходов в хронологическом порядке (старые сверху)."""
    cursor = await conn.execute(
        "SELECT * FROM expenses ORDER BY id DESC LIMIT ?", (limit,)
    )
    rows = await cursor.fetchall()
    return [Expense.from_row(row) for row in reversed(rows)]


async def count(conn: aiosqlite.Connection) -> int:
    cursor = await conn.execute("SELECT COUNT(*) FROM expenses")
    row = await cursor.fetchone()
    return row[0]


async def total_amount(conn: aiosqlite.Connection) -> int:
    cursor = await conn.execute("SELECT COALESCE(SUM(amount), 0) FROM expenses")
    row = await cursor.fetchone()
    return row[0]
