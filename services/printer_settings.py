"""Настройки раздела «Принтер»: цена за лист и режим назначения цены работ."""

from database import Database
from database import printer_settings
from database.models import PriceMode, PrinterSettings


async def get_settings(db: Database) -> PrinterSettings:
    return await printer_settings.get(db.conn)


async def _toggle(db: Database, mode: PriceMode) -> PrinterSettings:
    """Включает режим mode, а если он уже включён, возвращает обычный (AUTO).

    Режим всегда один, поэтому включение одного «ручного» режима само
    выключает другой: обе галочки одновременно включить нельзя.
    """
    async with db.transaction() as conn:
        current = await printer_settings.get(conn)
        new_mode = PriceMode.AUTO if current.mode is mode else mode
        await printer_settings.set_mode(conn, new_mode)
        return await printer_settings.get(conn)


async def toggle_manual_work_price(db: Database) -> PrinterSettings:
    return await _toggle(db, PriceMode.MANUAL_WORK)


async def toggle_manual_sheet_price(db: Database) -> PrinterSettings:
    return await _toggle(db, PriceMode.MANUAL_SHEET)


async def set_price_per_page(db: Database, price: int) -> PrinterSettings:
    if price <= 0:
        raise ValueError("Цена за лист должна быть больше нуля.")
    async with db.transaction() as conn:
        await printer_settings.set_price_per_page(conn, price)
        return await printer_settings.get(conn)


def parse_price(text: str, *, allow_zero: bool) -> int:
    """«1 500» -> 1500. Целое число; 0 допустим только если allow_zero."""
    cleaned = text.strip().replace(" ", "").replace("\u00a0", "")
    if not cleaned.isdigit() or len(cleaned) > 9:
        raise ValueError("Введите целое неотрицательное число.")
    value = int(cleaned)
    if value == 0 and not allow_zero:
        raise ValueError("Цена должна быть больше нуля.")
    return value


def calculate_price(mode: PriceMode, pages: int, entered: int) -> int:
    """Итоговая цена работы.

    entered: для MANUAL_WORK это цена всей работы, для MANUAL_SHEET цена
    одного листа, для AUTO цена за лист из настроек.
    """
    if mode is PriceMode.MANUAL_WORK:
        return entered
    return pages * entered
