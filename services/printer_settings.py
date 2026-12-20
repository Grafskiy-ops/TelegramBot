"""Настройки раздела «Принтер»: цена за лист и режим назначения цены работ."""

from decimal import Decimal

from database import Database
from database import printer_settings
from database.models import PriceMode, PrinterSettings
from services.numbers import parse_money

MAX_PRICE = Decimal("999999999.99")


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


async def set_price_per_page(db: Database, price: Decimal) -> PrinterSettings:
    if price <= 0:
        raise ValueError("Цена за лист должна быть больше нуля.")
    async with db.transaction() as conn:
        await printer_settings.set_price_per_page(conn, price)
        return await printer_settings.get(conn)


def parse_price(text: str, *, allow_zero: bool) -> Decimal:
    """«1 500,50» -> Decimal('1500.5'). Можно с запятой, до двух знаков после неё;
    0 допустим только если allow_zero."""
    value = parse_money(text, allow_zero=allow_zero)
    if value > MAX_PRICE:
        raise ValueError("Слишком большая сумма.")
    return value


def calculate_price(mode: PriceMode, pages: int, entered: Decimal) -> Decimal:
    """Итоговая цена работы.

    entered: для MANUAL_WORK это цена всей работы, для MANUAL_SHEET цена
    одного листа, для AUTO цена за лист из настроек.
    """
    if mode is PriceMode.MANUAL_WORK:
        return entered
    return pages * entered
