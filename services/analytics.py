"""Аналитика трейдинга: доля прибыльных дней, средний результат, лучший и худший день.

Считается отдельно по каждой «серии» дневных значений: три торговые сессии,
их сумма, самостоятельная торговля и общий результат дня.

Учитываются только дни, в которые значение серии НЕ равно нулю. Ноль в
серии означает «не торговал или вышел в ноль»; если считать такие дни, нули за
дни без торговли размывали бы и долю прибыльных дней, и средний результат.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from services.trading import TradingStats


class AnalyticsSeries(StrEnum):
    """Значение совпадает с именем свойства в DayResult (см. services/trading.py)."""

    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"
    SESSIONS = "sessions"  # три ТС вместе
    OWN = "own"
    TOTAL = "total"  # всё вместе


@dataclass(frozen=True, slots=True)
class DayValue:
    day: date
    value: Decimal


@dataclass(frozen=True, slots=True)
class SeriesAnalytics:
    active_days: int  # дней, в которые значение не равно нулю
    profitable_days: int  # из них с плюсом
    total: Decimal  # сумма значений за все дни
    best: DayValue | None  # день с наибольшим значением
    worst: DayValue | None  # день с наименьшим значением

    @property
    def profitable_share(self) -> Decimal | None:
        """Доля прибыльных дней в процентах (с точностью до 0,1)."""
        if not self.active_days:
            return None
        share = Decimal(self.profitable_days) * 100 / Decimal(self.active_days)
        return share.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)

    @property
    def average(self) -> Decimal | None:
        """Средний результат за активный день (с точностью до 0,01)."""
        if not self.active_days:
            return None
        return (self.total / Decimal(self.active_days)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )


def analyze_series(values: Iterable[tuple[date, Decimal]]) -> SeriesAnalytics:
    """values: пары (день, значение за день) в порядке возрастания дат."""
    active = [DayValue(day, value) for day, value in values if value != 0]
    if not active:
        return SeriesAnalytics(0, 0, Decimal(0), None, None)

    # При равных значениях max/min берут первый встретившийся, то есть самый ранний день.
    return SeriesAnalytics(
        active_days=len(active),
        profitable_days=sum(1 for item in active if item.value > 0),
        total=sum((item.value for item in active), Decimal(0)),
        best=max(active, key=lambda item: item.value),
        worst=min(active, key=lambda item: item.value),
    )


@dataclass(frozen=True, slots=True)
class AnalyticsReport:
    start: date
    end: date
    days_with_records: int  # дней, в которые вообще есть записи
    series: dict[AnalyticsSeries, SeriesAnalytics]


def build_report(stats: TradingStats) -> AnalyticsReport:
    series = {
        kind: analyze_series((day.day, getattr(day, kind.value)) for day in stats.days)
        for kind in AnalyticsSeries
    }
    return AnalyticsReport(
        start=stats.start,
        end=stats.end,
        days_with_records=len(stats.days),
        series=series,
    )
