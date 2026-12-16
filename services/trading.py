"""Логика раздела «Трейдинг».

За день записываются четыре числа: утренняя, дневная и вечерняя торговые
сессии (ТС) и самостоятельная торговля. Любое из них может быть
положительным, отрицательным или нулём.

Числа хранятся как Decimal (точные десятичные): сумма дробных значений
получается без ошибок округления, свойственных float.

При вводе перед каждым числом можно поставить знак-действие (см. Operation):
«15» заменяет значение, «+15» прибавляет, «-15» отнимает, «--15» заменяет на -15.
"""

import re
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

import aiosqlite

from database import Database
from database import trading
from database.models import TradingField, TradingResult
from services.numbers import format_number, parse_decimal
from services.pagination import PAGE_SIZE, Page, clamp_page, page_count
from services.periods import ensure_not_future

# Порядок, в котором пользователь вводит числа через пробел.
INPUT_ORDER: tuple[TradingField, ...] = (
    TradingField.MORNING,
    TradingField.AFTERNOON,
    TradingField.EVENING,
    TradingField.OWN,
)

# ---- Ввод и вывод чисел ------------------------------------------------------

class ResultsParseError(ValueError):
    """Базовая ошибка разбора введённых чисел."""


class WrongCountError(ResultsParseError):
    """Введено не 4 числа."""

    def __init__(self, count: int) -> None:
        super().__init__(f"expected {len(INPUT_ORDER)} numbers, got {count}")
        self.count = count


class InvalidNumberError(ResultsParseError):
    """Одно из введённых «чисел» числом не является."""

    def __init__(self, position: int, token: str) -> None:
        super().__init__(f"invalid number #{position}: {token!r}")
        self.position = position  # номер числа в строке, с 1
        self.token = token


def parse_number(token: str) -> Decimal:
    """«-12,5» -> Decimal('-12.5') (до 10 знаков после запятой)."""
    return parse_decimal(token)


class Operation(StrEnum):
    """Что сделать с текущим значением (знак перед числом при вводе)."""

    SET = "set"  # «15»: заменить на 15
    ADD = "add"  # «+15»: прибавить 15
    SUBTRACT = "subtract"  # «-15»: отнять 15
    SET_NEGATIVE = "set_negative"  # «--15»: заменить на -15


@dataclass(frozen=True, slots=True)
class FieldOperation:
    """Одно из четырёх введённых чисел вместе со знаком-действием."""

    operation: Operation
    amount: Decimal  # число так, как написано после знака (не отрицательное)

    def apply(self, current: Decimal) -> Decimal:
        match self.operation:
            case Operation.SET:
                result = self.amount
            case Operation.ADD:
                result = current + self.amount
            case Operation.SUBTRACT:
                result = current - self.amount
            case Operation.SET_NEGATIVE:
                result = -self.amount
        return Decimal(0) if result == 0 else result  # «-0» превращаем в 0


# Знак-действие («--», «+» или «-», либо без знака) и число без знака.
_OPERATION_RE = re.compile(r"^(--|\+|-)?(\d{1,15}(?:[.,]\d{1,10})?)$")
_PREFIX_TO_OPERATION = {
    None: Operation.SET,
    "+": Operation.ADD,
    "-": Operation.SUBTRACT,
    "--": Operation.SET_NEGATIVE,
}


def parse_operation(token: str) -> FieldOperation:
    """«+15,5» -> прибавить 15,5; «--3» -> заменить на -3; «7» -> заменить на 7.

    Принимает запятую или точку и «настоящий» минус (−) вместо дефиса.
    Бросает ValueError, если это не число со знаком-действием.
    """
    match = _OPERATION_RE.match(token.strip().replace("−", "-"))
    if match is None:
        raise ValueError(f"not a number: {token!r}")

    prefix, number = match.groups()
    return FieldOperation(
        operation=_PREFIX_TO_OPERATION[prefix],
        amount=Decimal(number.replace(",", ".")),
    )


def parse_operations(
    text: str,
) -> tuple[FieldOperation, FieldOperation, FieldOperation, FieldOperation]:
    """«+10 0 --5 +0» -> четыре действия (утро, день, вечер, самостоятельная).

    Числа разделяются пробелами (или переводами строк): ровно четыре."""
    tokens = text.split()
    if len(tokens) != len(INPUT_ORDER):
        raise WrongCountError(len(tokens))

    operations: list[FieldOperation] = []
    for position, token in enumerate(tokens, start=1):
        try:
            operations.append(parse_operation(token))
        except ValueError:
            raise InvalidNumberError(position, token) from None
    return operations[0], operations[1], operations[2], operations[3]


def format_result(value: Decimal, *, signed: bool = True) -> str:
    """Decimal('12.50') -> '+12,5'; Decimal('-3') -> '-3'; 0 -> '0'."""
    return format_number(value, signed=signed)


# ---- Запись ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SaveOutcome:
    """Итог сохранения результата за сегодня."""

    record: TradingResult  # значения за сегодня после изменения
    previous: TradingResult | None  # значения до изменения (None: сегодня записей не было)
    merged: int  # сколько лишних записей за сегодня было объединено в одну


def _sum_records(records: list[TradingResult]) -> dict[TradingField, Decimal]:
    return {
        field: sum((record.value(field) for record in records), Decimal(0))
        for field in INPUT_ORDER
    }


async def get_today(db: Database) -> TradingResult | None:
    """Текущие значения за сегодня (если записей несколько, они складываются)."""
    today = date.today()
    records = await trading.get_between(db.conn, today, today)
    if not records:
        return None
    totals = _sum_records(records)
    return TradingResult(
        id=records[0].id,
        trade_date=today,
        morning=totals[TradingField.MORNING],
        afternoon=totals[TradingField.AFTERNOON],
        evening=totals[TradingField.EVENING],
        own=totals[TradingField.OWN],
    )


async def save_today(
    db: Database, operations: tuple[FieldOperation, ...]
) -> SaveOutcome:
    """Применяет введённые действия к сегодняшним значениям и сохраняет.

    Если за сегодня записи ещё нет, текущие значения считаются нулевыми: поэтому
    для первого ввода за день «15» и «+15» дают 15, а «-15» и «--15» дают -15.
    Если записей за сегодня уже несколько (так бывало раньше), их значения
    складываются и они объединяются в одну запись: итог за день не меняется.
    """
    today = date.today()
    async with db.transaction() as conn:
        existing = await trading.get_between(conn, today, today)
        current = _sum_records(existing)
        new = {
            field: operation.apply(current[field])
            for field, operation in zip(INPUT_ORDER, operations, strict=True)
        }

        if not existing:
            result_id = await trading.add(
                conn,
                trade_date=today,
                morning=new[TradingField.MORNING],
                afternoon=new[TradingField.AFTERNOON],
                evening=new[TradingField.EVENING],
                own=new[TradingField.OWN],
            )
            previous = None
        else:
            result_id = existing[0].id
            await trading.set_values(
                conn,
                result_id,
                morning=new[TradingField.MORNING],
                afternoon=new[TradingField.AFTERNOON],
                evening=new[TradingField.EVENING],
                own=new[TradingField.OWN],
            )
            for extra in existing[1:]:
                await trading.delete(conn, extra.id)
            previous = TradingResult(
                id=result_id,
                trade_date=today,
                morning=current[TradingField.MORNING],
                afternoon=current[TradingField.AFTERNOON],
                evening=current[TradingField.EVENING],
                own=current[TradingField.OWN],
            )

    record = TradingResult(
        id=result_id,
        trade_date=today,
        morning=new[TradingField.MORNING],
        afternoon=new[TradingField.AFTERNOON],
        evening=new[TradingField.EVENING],
        own=new[TradingField.OWN],
    )
    return SaveOutcome(record=record, previous=previous, merged=max(len(existing) - 1, 0))


# ---- Статистика --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DayResult:
    """Итоги одного дня (если за день было несколько записей, они складываются)."""

    day: date
    morning: Decimal
    afternoon: Decimal
    evening: Decimal
    own: Decimal
    count: int  # сколько записей было в этот день

    @property
    def sessions(self) -> Decimal:
        return self.morning + self.afternoon + self.evening

    @property
    def total(self) -> Decimal:
        """Результат дня: ТС и самостоятельная торговля вместе."""
        return self.sessions + self.own


@dataclass(frozen=True, slots=True)
class TradingStats:
    start: date  # первый день периода (включительно)
    end: date  # последний день периода (включительно)
    days: list[DayResult]  # только дни, в которые есть результаты; от старых к новым

    @property
    def morning(self) -> Decimal:
        return sum((day.morning for day in self.days), Decimal(0))

    @property
    def afternoon(self) -> Decimal:
        return sum((day.afternoon for day in self.days), Decimal(0))

    @property
    def evening(self) -> Decimal:
        return sum((day.evening for day in self.days), Decimal(0))

    @property
    def sessions(self) -> Decimal:
        """Сумма всех трёх ТС за период."""
        return self.morning + self.afternoon + self.evening

    @property
    def own(self) -> Decimal:
        """Самостоятельная торговля за период."""
        return sum((day.own for day in self.days), Decimal(0))

    @property
    def total(self) -> Decimal:
        """Общий результат за период: все ТС и самостоятельная торговля."""
        return self.sessions + self.own

    @property
    def records_count(self) -> int:
        return sum(day.count for day in self.days)


def build_stats(start: date, end: date, items: list[TradingResult]) -> TradingStats:
    by_day: dict[date, list[TradingResult]] = defaultdict(list)
    for item in items:
        by_day[item.trade_date].append(item)

    def total_of(records: list[TradingResult], field: TradingField) -> Decimal:
        return sum((record.value(field) for record in records), Decimal(0))

    days = [
        DayResult(
            day=day,
            morning=total_of(records, TradingField.MORNING),
            afternoon=total_of(records, TradingField.AFTERNOON),
            evening=total_of(records, TradingField.EVENING),
            own=total_of(records, TradingField.OWN),
            count=len(records),
        )
        for day, records in sorted(by_day.items())
    ]
    return TradingStats(start=start, end=end, days=days)


async def collect_stats(db: Database, start: date, end: date) -> TradingStats:
    items = await trading.get_between(db.conn, start, end)
    return build_stats(start, end, items)


async def collect_all_stats(db: Database) -> TradingStats:
    """Статистика за всё время: от первой записи до сегодняшнего дня."""
    items = await trading.get_between(db.conn, date.min, date.max)
    today = date.today()
    start = items[0].trade_date if items else today
    return build_stats(start, today, items)


# ---- Просмотр, удаление и изменение записей ------------------------------------


async def get_results_page(db: Database, page: int) -> Page[TradingResult]:
    """Страница записей, от новых к старым."""
    total = await trading.count(db.conn)
    page = clamp_page(page, total)
    items = await trading.get_page(db.conn, PAGE_SIZE, page * PAGE_SIZE)
    return Page(items=items, page=page, pages=page_count(total), total=total)


async def get_result(db: Database, result_id: int) -> TradingResult | None:
    return await trading.get(db.conn, result_id)


async def page_of_result(db: Database, record: TradingResult) -> int:
    """На какой странице списка (с нуля) находится запись."""
    return await trading.position(db.conn, record) // PAGE_SIZE


async def delete_result(db: Database, result_id: int) -> TradingResult | None:
    """Удаляет запись. Возвращает удалённую или None, если её уже нет."""
    async with db.transaction() as conn:
        record = await trading.get(conn, result_id)
        if record is None:
            return None
        await trading.delete(conn, result_id)
        return record


async def _update(
    db: Database,
    result_id: int,
    apply: Callable[[aiosqlite.Connection], Awaitable[None]],
) -> TradingResult | None:
    async with db.transaction() as conn:
        if await trading.get(conn, result_id) is None:
            return None
        await apply(conn)
        return await trading.get(conn, result_id)


@dataclass(frozen=True, slots=True)
class ValueChange:
    record: TradingResult  # запись после изменения
    old: Decimal
    new: Decimal


async def apply_to_field(
    db: Database, result_id: int, field: TradingField, operation: FieldOperation
) -> ValueChange | None:
    """Применяет действие со знаком («15», «+15», «-15», «--15») к одному числу записи.

    Текущее значение читается и меняется в одной транзакции, поэтому «+15»
    всегда прибавляется к актуальному значению. None: записи уже нет.
    """
    async with db.transaction() as conn:
        record = await trading.get(conn, result_id)
        if record is None:
            return None
        old = record.value(field)
        new = operation.apply(old)
        await trading.set_value(conn, result_id, field, new)
        return ValueChange(record=await trading.get(conn, result_id), old=old, new=new)


async def change_date(
    db: Database, result_id: int, new_date: date
) -> TradingResult | None:
    ensure_not_future(new_date)
    return await _update(
        db, result_id, lambda conn: trading.set_date(conn, result_id, new_date)
    )
