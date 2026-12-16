from datetime import date
from decimal import Decimal

import aiosqlite

from database.models import TradingField, TradingResult


def _to_text(value: Decimal) -> str:
    """Каноничная запись числа: 12.50 -> '12.5', 100 -> '100', -0 -> '0'."""
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


async def add(
    conn: aiosqlite.Connection,
    *,
    trade_date: date,
    morning: Decimal,
    afternoon: Decimal,
    evening: Decimal,
    own: Decimal,
) -> int:
    cursor = await conn.execute(
        """
        INSERT INTO trading_results (trade_date, morning, afternoon, evening, own)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            trade_date.isoformat(),
            _to_text(morning),
            _to_text(afternoon),
            _to_text(evening),
            _to_text(own),
        ),
    )
    return cursor.lastrowid


async def get(conn: aiosqlite.Connection, result_id: int) -> TradingResult | None:
    cursor = await conn.execute(
        "SELECT * FROM trading_results WHERE id = ?", (result_id,)
    )
    row = await cursor.fetchone()
    return TradingResult.from_row(row) if row else None


async def count(conn: aiosqlite.Connection) -> int:
    cursor = await conn.execute("SELECT COUNT(*) FROM trading_results")
    row = await cursor.fetchone()
    return row[0]


async def get_page(
    conn: aiosqlite.Connection, limit: int, offset: int
) -> list[TradingResult]:
    """Записи от новых к старым."""
    cursor = await conn.execute(
        """
        SELECT * FROM trading_results
        ORDER BY trade_date DESC, id DESC
        LIMIT ? OFFSET ?
        """,
        (limit, offset),
    )
    return [TradingResult.from_row(row) for row in await cursor.fetchall()]


async def position(conn: aiosqlite.Connection, record: TradingResult) -> int:
    """Сколько записей стоят в списке (новые сверху) выше этой."""
    day = record.trade_date.isoformat()
    cursor = await conn.execute(
        """
        SELECT COUNT(*) FROM trading_results
        WHERE trade_date > ? OR (trade_date = ? AND id > ?)
        """,
        (day, day, record.id),
    )
    row = await cursor.fetchone()
    return row[0]


async def get_between(
    conn: aiosqlite.Connection, start: date, end: date
) -> list[TradingResult]:
    """Записи за дни с start по end включительно, от старых к новым."""
    cursor = await conn.execute(
        """
        SELECT * FROM trading_results
        WHERE trade_date >= ? AND trade_date <= ?
        ORDER BY trade_date, id
        """,
        (start.isoformat(), end.isoformat()),
    )
    return [TradingResult.from_row(row) for row in await cursor.fetchall()]


async def delete(conn: aiosqlite.Connection, result_id: int) -> bool:
    cursor = await conn.execute(
        "DELETE FROM trading_results WHERE id = ?", (result_id,)
    )
    return cursor.rowcount > 0


async def set_values(
    conn: aiosqlite.Connection,
    result_id: int,
    *,
    morning: Decimal,
    afternoon: Decimal,
    evening: Decimal,
    own: Decimal,
) -> None:
    """Записывает сразу все четыре числа."""
    await conn.execute(
        """
        UPDATE trading_results
        SET morning = ?, afternoon = ?, evening = ?, own = ?
        WHERE id = ?
        """,
        (
            _to_text(morning),
            _to_text(afternoon),
            _to_text(evening),
            _to_text(own),
            result_id,
        ),
    )


async def set_value(
    conn: aiosqlite.Connection,
    result_id: int,
    field: TradingField,
    value: Decimal,
) -> None:
    # Имя колонки берётся из enum TradingField (не из пользовательского ввода),
    # поэтому подстановка в SQL безопасна: значения подставляются только из
    # фиксированного набора.
    await conn.execute(
        f"UPDATE trading_results SET {field.value} = ? WHERE id = ?",
        (_to_text(value), result_id),
    )


async def set_date(
    conn: aiosqlite.Connection, result_id: int, trade_date: date
) -> None:
    await conn.execute(
        "UPDATE trading_results SET trade_date = ? WHERE id = ?",
        (trade_date.isoformat(), result_id),
    )
