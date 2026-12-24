"""Разбор дат и периодов (дд:мм:гг), общий для «Финансов» и «Трейдинга»."""

import re
from datetime import date, timedelta


class DateParseError(ValueError):
    """Базовая ошибка разбора даты или периода."""


class DateFormatError(DateParseError):
    """Текст не похож на дату («дд:мм:гг») или период («дд:мм:гг - дд:мм:гг»)."""


class InvalidDateError(DateParseError):
    """Формат верный, но такой даты нет в календаре (например, 31:02:26)."""


class PeriodOrderError(DateParseError):
    """Начало периода позже его конца."""


class FutureDateError(DateParseError):
    """Дата записи не может быть в будущем."""


_DATE = r"(\d{1,2})[:./](\d{1,2})[:./](\d{4}|\d{2})"
_DATE_RE = re.compile(rf"^\s*{_DATE}\s*$")
_PERIOD_RE = re.compile(rf"^\s*{_DATE}\s*[-–—]\s*{_DATE}\s*$")


def week_period(today: date) -> tuple[date, date]:
    """Последние 7 дней, включая сегодняшний."""
    return today - timedelta(days=6), today


def month_period(today: date) -> tuple[date, date]:
    """Текущий календарный месяц: с 1-го числа по сегодня."""
    return today.replace(day=1), today


def parse_period(text: str) -> tuple[date, date]:
    """«01:12:26 - 08:12:26» -> (date(2026, 12, 1), date(2026, 12, 8)).

    Если введена только одна дата («05:12:26»), это период из одного дня:
    вернётся (date(2026, 12, 5), date(2026, 12, 5)). Показывать для него
    «статистику за день» решает вызывающий код (start == end).
    """
    match = _PERIOD_RE.match(text)
    if match is None:
        day = parse_date(text)  # одна дата; иначе бросит DateFormatError
        return day, day

    try:
        start = _build_date(*match.group(1, 2, 3))
        end = _build_date(*match.group(4, 5, 6))
    except ValueError:
        raise InvalidDateError from None

    if start > end:
        raise PeriodOrderError
    return start, end


def parse_date(text: str) -> date:
    """«08:12:26» -> date(2026, 12, 8)."""
    match = _DATE_RE.match(text)
    if match is None:
        raise DateFormatError
    try:
        return _build_date(*match.group(1, 2, 3))
    except ValueError:
        raise InvalidDateError from None


def _build_date(day: str, month: str, year: str) -> date:
    year_number = int(year)
    if len(year) == 2:
        year_number += 2000
    return date(year_number, int(month), int(day))


def ensure_not_future(value: date) -> None:
    """Дата записи не может быть в будущем: такая запись не попала бы ни в одну статистику."""
    if value > date.today():
        raise FutureDateError
