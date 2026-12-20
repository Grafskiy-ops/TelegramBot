from decimal import Decimal

import aiosqlite

from database.models import PriceMode, PrinterSettings
from database.money import to_cents


async def get(conn: aiosqlite.Connection) -> PrinterSettings:
    cursor = await conn.execute("SELECT * FROM printer_settings WHERE id = 1")
    row = await cursor.fetchone()
    return PrinterSettings.from_row(row)


async def set_price_per_page(
    conn: aiosqlite.Connection, price: Decimal | int
) -> None:
    await conn.execute(
        "UPDATE printer_settings SET price_per_page = ? WHERE id = 1",
        (to_cents(price),),
    )


async def set_mode(conn: aiosqlite.Connection, mode: PriceMode) -> None:
    """Выставляет режим цены. Режим один, поэтому обе «ручные» галочки
    задаются сразу и вместе: включить обе одновременно нельзя."""
    await conn.execute(
        "UPDATE printer_settings SET manual_work_price = ?, manual_sheet_price = ? WHERE id = 1",
        (int(mode is PriceMode.MANUAL_WORK), int(mode is PriceMode.MANUAL_SHEET)),
    )
