"""Деньги в базе: целые копейки.

Суммы «Принтера» (долги, цены работ, расходы) хранятся в БД целым числом копеек:
SQL-сложение и SUM остаются точными, а в коде и на экране это обычный Decimal
в рублях. Перевод в обе стороны делают только эти две функции.
"""

from decimal import ROUND_HALF_UP, Decimal


def to_cents(value: Decimal | int) -> int:
    """Decimal('12.5') -> 1250 (в копейках; лишние знаки округляются)."""
    return int((Decimal(value) * 100).to_integral_value(ROUND_HALF_UP))


def from_cents(value: int) -> Decimal:
    """1250 -> Decimal('12.5')."""
    return Decimal(int(value)) / 100


def from_cents_or_none(value: int | None) -> Decimal | None:
    return None if value is None else from_cents(value)
