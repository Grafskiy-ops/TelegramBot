from datetime import datetime
from decimal import Decimal

import aiosqlite

from database.models import Work
from database.money import from_cents, to_cents

_SELECT = """
    SELECT w.id, w.title, w.person_id, p.name AS person_name, w.file_path,
           w.pages, w.price, w.is_paid, w.is_printed, w.created_at,
           w.paid_transaction_id, w.paid_amount, w.telegram_file_id
    FROM works AS w
    JOIN people AS p ON p.id = w.person_id
"""


async def get(conn: aiosqlite.Connection, work_id: int) -> Work | None:
    cursor = await conn.execute(f"{_SELECT} WHERE w.id = ?", (work_id,))
    row = await cursor.fetchone()
    return Work.from_row(row) if row else None


async def get_all(conn: aiosqlite.Connection) -> list[Work]:
    """Все работы, новые сверху."""
    cursor = await conn.execute(f"{_SELECT} ORDER BY w.id DESC")
    return [Work.from_row(row) for row in await cursor.fetchall()]


async def get_by_person(conn: aiosqlite.Connection, person_id: int) -> list[Work]:
    """Работы одного пользователя, новые сверху."""
    cursor = await conn.execute(
        f"{_SELECT} WHERE w.person_id = ? ORDER BY w.id DESC", (person_id,)
    )
    return [Work.from_row(row) for row in await cursor.fetchall()]


async def insert(
    conn: aiosqlite.Connection,
    *,
    person_id: int,
    title: str,
    file_path: str,
    pages: int,
    price: Decimal | int,
    created_at: datetime,
    telegram_file_id: str | None = None,
) -> int:
    cursor = await conn.execute(
        """
        INSERT INTO works
            (title, person_id, file_path, pages, price, created_at, telegram_file_id)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (title, person_id, file_path, pages, to_cents(price),
         created_at.isoformat(timespec="seconds"), telegram_file_id),
    )
    return cursor.lastrowid


async def set_paid(
    conn: aiosqlite.Connection,
    work_id: int,
    transaction_id: int | None,
    paid_amount: Decimal | int,
) -> None:
    """Отмечает работу оплаченной, запоминая связанный доход в «Финансах»
    и сумму, которую клиент отдал при оплате."""
    await conn.execute(
        "UPDATE works SET is_paid = 1, paid_transaction_id = ?, paid_amount = ? WHERE id = ?",
        (transaction_id, to_cents(paid_amount), work_id),
    )


async def set_unpaid(conn: aiosqlite.Connection, work_id: int) -> None:
    await conn.execute(
        "UPDATE works SET is_paid = 0, paid_transaction_id = NULL, paid_amount = NULL "
        "WHERE id = ?",
        (work_id,),
    )


async def sum_unpaid_prices(conn: aiosqlite.Connection, person_id: int) -> Decimal:
    """Сколько стоят все неоплаченные работы пользователя."""
    cursor = await conn.execute(
        "SELECT COALESCE(SUM(price), 0) FROM works WHERE person_id = ? AND is_paid = 0",
        (person_id,),
    )
    row = await cursor.fetchone()
    return from_cents(row[0])


async def set_printed(conn: aiosqlite.Connection, work_id: int) -> None:
    await conn.execute("UPDATE works SET is_printed = 1 WHERE id = ?", (work_id,))


async def set_unprinted(conn: aiosqlite.Connection, work_id: int) -> None:
    await conn.execute("UPDATE works SET is_printed = 0 WHERE id = ?", (work_id,))


async def set_telegram_file_id(
    conn: aiosqlite.Connection, work_id: int, file_id: str
) -> None:
    await conn.execute(
        "UPDATE works SET telegram_file_id = ? WHERE id = ?", (file_id, work_id)
    )


async def delete(conn: aiosqlite.Connection, work_id: int) -> None:
    await conn.execute("DELETE FROM works WHERE id = ?", (work_id,))


async def get_unprinted(conn: aiosqlite.Connection) -> list[Work]:
    cursor = await conn.execute(f"{_SELECT} WHERE w.is_printed = 0 ORDER BY w.id")
    return [Work.from_row(row) for row in await cursor.fetchall()]


async def get_unpaid(conn: aiosqlite.Connection) -> list[Work]:
    cursor = await conn.execute(f"{_SELECT} WHERE w.is_paid = 0 ORDER BY w.id")
    return [Work.from_row(row) for row in await cursor.fetchall()]
