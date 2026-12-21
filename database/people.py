import sqlite3
from decimal import Decimal

import aiosqlite

from database.models import Person
from database.money import to_cents


class PersonHasWorksError(Exception):
    """Нельзя удалить пользователя, у которого есть работы."""


async def add(conn: aiosqlite.Connection, name: str) -> int:
    cursor = await conn.execute("INSERT INTO people (name) VALUES (?)", (name,))
    return cursor.lastrowid


async def get(conn: aiosqlite.Connection, person_id: int) -> Person | None:
    cursor = await conn.execute("SELECT * FROM people WHERE id = ?", (person_id,))
    row = await cursor.fetchone()
    return Person.from_row(row) if row else None


async def get_all(conn: aiosqlite.Connection) -> list[Person]:
    cursor = await conn.execute("SELECT * FROM people ORDER BY id")
    return [Person.from_row(row) for row in await cursor.fetchall()]


async def delete(conn: aiosqlite.Connection, person_id: int) -> bool:
    try:
        cursor = await conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
    except sqlite3.IntegrityError:
        # Сработал FOREIGN KEY: на пользователя ссылаются работы.
        raise PersonHasWorksError from None
    return cursor.rowcount > 0


async def change_debt(
    conn: aiosqlite.Connection, person_id: int, delta: Decimal | int
) -> None:
    """Увеличивает (delta > 0) или уменьшает (delta < 0) долг пользователя."""
    await conn.execute(
        "UPDATE people SET debt = debt + ? WHERE id = ?",
        (to_cents(delta), person_id),
    )


async def set_debt(
    conn: aiosqlite.Connection, person_id: int, debt: Decimal | int
) -> bool:
    """Устанавливает долг пользователя ровно в debt (ручная правка)."""
    cursor = await conn.execute(
        "UPDATE people SET debt = ? WHERE id = ?", (to_cents(debt), person_id)
    )
    return cursor.rowcount > 0


async def register_payment(
    conn: aiosqlite.Connection, person_id: int, amount: Decimal | int
) -> None:
    """Пользователь заплатил amount: долг уменьшается, «получено» растёт."""
    await conn.execute(
        "UPDATE people SET received = received + ?, debt = debt - ? WHERE id = ?",
        (to_cents(amount), to_cents(amount), person_id),
    )


async def reverse_payment(
    conn: aiosqlite.Connection, person_id: int, amount: Decimal | int
) -> None:
    """Отмена оплаты: «получено» уменьшается, долг возвращается."""
    await conn.execute(
        "UPDATE people SET received = received - ?, debt = debt + ? WHERE id = ?",
        (to_cents(amount), to_cents(amount), person_id),
    )


async def rename(conn: aiosqlite.Connection, person_id: int, name: str) -> bool:
    cursor = await conn.execute(
        "UPDATE people SET name = ? WHERE id = ?", (name, person_id)
    )
    return cursor.rowcount > 0
