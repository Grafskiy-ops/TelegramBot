from datetime import datetime
from decimal import Decimal

import aiosqlite

from database.models import Category, PaymentMethod, Transaction, TransactionKind
from database.money import to_cents
from database.crypto import encrypt_amount


async def add(
    conn: aiosqlite.Connection,
    *,
    kind: TransactionKind,
    method: PaymentMethod,
    category: Category,
    custom_title: str | None,
    amount: Decimal,
    created_at: datetime,
    finance_key: bytes | None = None,
) -> int:
    cursor = await conn.execute(
        """
        INSERT INTO transactions (kind, method, category, custom_title, amount, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            kind.value,
            method.value,
            category.value,
            custom_title,
            encrypt_amount(finance_key, to_cents(amount)),
            created_at.isoformat(timespec="seconds"),
        ),
    )
    return cursor.lastrowid


async def get_between(
    conn: aiosqlite.Connection, start: datetime, end: datetime
) -> list[Transaction]:
    """Операции с start (включительно) до end (не включая), от старых к новым."""
    cursor = await conn.execute(
        """
        SELECT * FROM transactions
        WHERE created_at >= ? AND created_at < ?
        ORDER BY created_at, id
        """,
        (
            start.isoformat(timespec="seconds"),
            end.isoformat(timespec="seconds"),
        ),
    )
    return [Transaction.from_row(row) for row in await cursor.fetchall()]


async def get(conn: aiosqlite.Connection, transaction_id: int) -> Transaction | None:
    cursor = await conn.execute(
        "SELECT * FROM transactions WHERE id = ?", (transaction_id,)
    )
    row = await cursor.fetchone()
    return Transaction.from_row(row) if row else None


async def count(conn: aiosqlite.Connection, kind: TransactionKind) -> int:
    cursor = await conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE kind = ?", (kind.value,)
    )
    row = await cursor.fetchone()
    return row[0]


async def get_page(
    conn: aiosqlite.Connection, kind: TransactionKind, limit: int, offset: int
) -> list[Transaction]:
    """Операции одного вида, от новых к старым."""
    cursor = await conn.execute(
        """
        SELECT * FROM transactions
        WHERE kind = ?
        ORDER BY created_at DESC, id DESC
        LIMIT ? OFFSET ?
        """,
        (kind.value, limit, offset),
    )
    return [Transaction.from_row(row) for row in await cursor.fetchall()]


async def position(conn: aiosqlite.Connection, transaction: Transaction) -> int:
    """Сколько операций того же вида стоят в списке (новые сверху) выше этой."""
    created_at = transaction.created_at.isoformat(timespec="seconds")
    cursor = await conn.execute(
        """
        SELECT COUNT(*) FROM transactions
        WHERE kind = ? AND (created_at > ? OR (created_at = ? AND id > ?))
        """,
        (transaction.kind.value, created_at, created_at, transaction.id),
    )
    row = await cursor.fetchone()
    return row[0]


async def delete(conn: aiosqlite.Connection, transaction_id: int) -> bool:
    cursor = await conn.execute(
        "DELETE FROM transactions WHERE id = ?", (transaction_id,)
    )
    return cursor.rowcount > 0


async def set_method(
    conn: aiosqlite.Connection, transaction_id: int, method: PaymentMethod
) -> None:
    await conn.execute(
        "UPDATE transactions SET method = ? WHERE id = ?",
        (method.value, transaction_id),
    )


async def set_category(
    conn: aiosqlite.Connection,
    transaction_id: int,
    category: Category,
    custom_title: str | None,
) -> None:
    await conn.execute(
        "UPDATE transactions SET category = ?, custom_title = ? WHERE id = ?",
        (category.value, custom_title, transaction_id),
    )


async def set_title(
    conn: aiosqlite.Connection, transaction_id: int, custom_title: str | None
) -> None:
    await conn.execute(
        "UPDATE transactions SET custom_title = ? WHERE id = ?",
        (custom_title, transaction_id),
    )


async def set_amount(
    conn: aiosqlite.Connection,
    transaction_id: int,
    amount: Decimal,
    finance_key: bytes | None = None,
) -> None:
    await conn.execute(
        "UPDATE transactions SET amount = ? WHERE id = ?",
        (encrypt_amount(finance_key, to_cents(amount)), transaction_id),
    )


async def set_created_at(
    conn: aiosqlite.Connection, transaction_id: int, created_at: datetime
) -> None:
    await conn.execute(
        "UPDATE transactions SET created_at = ? WHERE id = ?",
        (created_at.isoformat(timespec="seconds"), transaction_id),
    )


async def rename_person_titles(
    conn: aiosqlite.Connection, old_name: str, new_name: str
) -> int:
    """Переименовывает клиента в названиях его оплат («Работа — Имя», «Аванс — Имя»,
    «Погашение долга — Имя»): по окончанию « — Имя» оплаты привязаны к клиенту
    (фильтр по клиентам в «Принтер → Статистика»). Возвращает число изменённых записей."""
    old_suffix = f" — {old_name}"
    new_suffix = f" — {new_name}"
    cursor = await conn.execute(
        """
        UPDATE transactions
        SET custom_title = substr(custom_title, 1, length(custom_title) - ?) || ?
        WHERE kind = 'income' AND category = 'printer'
          AND length(COALESCE(custom_title, '')) >= ?
          AND substr(custom_title, -?) = ?
        """,
        (len(old_suffix), new_suffix, len(old_suffix), len(old_suffix), old_suffix),
    )
    return cursor.rowcount
