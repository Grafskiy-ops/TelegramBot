"""Разбор и вывод десятичных чисел (общие для «Финансов» и «Трейдинга»).

Числа хранятся как Decimal (точные десятичные): сумма дробных значений
получается без ошибок округления, свойственных float.
"""

import re
from decimal import Decimal

_MAX_INT_DIGITS = 15


def parse_decimal(text: str, *, max_decimals: int = 10) -> Decimal:
    """«-12,5» -> Decimal('-12.5'). Принимает +/-, запятую или точку и
    «настоящий» минус (−). Ноль в любом виде («0», «-0», «0,0») даёт 0.

    Бросает ValueError, если это не число или дробная часть длиннее max_decimals.
    """
    cleaned = text.strip().replace("−", "-")
    pattern = rf"^[+-]?\d{{1,{_MAX_INT_DIGITS}}}(?:[.,]\d{{1,{max_decimals}}})?$"
    if not re.match(pattern, cleaned):
        raise ValueError(f"not a number: {text!r}")

    value = Decimal(cleaned.replace(",", "."))
    return Decimal(0) if value == 0 else value  # «-0» превращаем в 0


def parse_money(text: str, *, allow_zero: bool = False) -> Decimal:
    """Денежная сумма: «1 250,75» -> Decimal('1250.75').

    Запятая или точка, не больше двух знаков после неё; пробелы внутри числа
    («1 500») допускаются. Отрицательных сумм не бывает; ноль допустим только
    при allow_zero. Бросает ValueError, если ввод некорректен.
    """
    cleaned = text.strip().replace(" ", "").replace("\u00a0", "")
    value = parse_decimal(cleaned, max_decimals=2)
    if value < 0 or (value == 0 and not allow_zero):
        raise ValueError(f"bad money amount: {text!r}")
    if cleaned.startswith(("+", "-", "−")):
        raise ValueError(f"bad money amount: {text!r}")
    return value


def format_number(value: Decimal | int, *, signed: bool = False) -> str:
    """Decimal('12.50') -> '12,5'; signed=True: '+12,5'; ноль всегда '0'."""
    value = Decimal(value)
    if value == 0:
        return "0"
    text = format(value.normalize(), "+f" if signed else "f")
    return text.replace(".", ",")
