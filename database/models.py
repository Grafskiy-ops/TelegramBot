"""Модели данных. Строки из БД превращаются в обычные dataclass-ы,
поэтому в коде можно писать person.name вместо person["name"]."""

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Self


@dataclass(frozen=True, slots=True)
class Person:
    id: int
    name: str
    received: int  # сколько человек уже заплатил
    debt: int  # сколько он должен

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=row["id"],
            name=row["name"],
            received=row["received"],
            debt=row["debt"],
        )


@dataclass(frozen=True, slots=True)
class Work:
    id: int
    title: str
    person_id: int
    person_name: str
    file_path: str
    pages: int
    price: int
    is_paid: bool
    is_printed: bool
    created_at: datetime
    # id дохода в «Финансах», созданного при оплате (None: у старых оплат или
    # если запись дохода удалили).
    paid_transaction_id: int | None = None
    # Сколько денег клиент отдал при оплате (None: оплата до появления этого поля).
    paid_amount: int | None = None

    @property
    def display_name(self) -> str:
        """Название для кнопки: «#Имя Название Не оплачена Не распечатана».

        Раньше эта строка хранилась в БД и пересобиралась при каждой смене
        статуса. Теперь она вычисляется на лету из актуальных данных.
        """
        parts = [f"#{self.person_name}", self.title]
        if not self.is_paid:
            parts.append("Не оплачена")
        if not self.is_printed:
            parts.append("Не распечатана")
        return " ".join(parts)

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=row["id"],
            title=row["title"],
            person_id=row["person_id"],
            person_name=row["person_name"],
            file_path=row["file_path"],
            pages=row["pages"],
            price=row["price"],
            is_paid=bool(row["is_paid"]),
            is_printed=bool(row["is_printed"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            paid_transaction_id=row["paid_transaction_id"],
            paid_amount=row["paid_amount"],
        )


class PriceMode(StrEnum):
    """Как считается цена новой работы."""

    AUTO = "auto"  # страницы × цена за лист
    MANUAL_WORK = "work"  # цена всей работы вводится вручную
    MANUAL_SHEET = "sheet"  # цена листа вводится вручную для каждой работы


@dataclass(frozen=True, slots=True)
class PrinterSettings:
    price_per_page: int
    manual_work_price: bool
    manual_sheet_price: bool

    @property
    def mode(self) -> PriceMode:
        if self.manual_work_price:
            return PriceMode.MANUAL_WORK
        if self.manual_sheet_price:
            return PriceMode.MANUAL_SHEET
        return PriceMode.AUTO

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            price_per_page=row["price_per_page"],
            manual_work_price=bool(row["manual_work_price"]),
            manual_sheet_price=bool(row["manual_sheet_price"]),
        )


@dataclass(frozen=True, slots=True)
class Expense:
    id: int
    description: str
    amount: int
    created_at: datetime

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=row["id"],
            description=row["description"],
            amount=row["amount"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )


class TransactionKind(StrEnum):
    EXPENSE = "expense"
    INCOME = "income"


class PaymentMethod(StrEnum):
    CASH = "cash"
    CASHLESS = "cashless"  # карта, переводы, любые электронные платежи
    UNSPECIFIED = "unspecified"  # автозаписи из «Принтера»: как платили, неизвестно


class Category(StrEnum):
    # Расходы
    STORE = "store"
    FLAT = "flat"
    SUBSCRIPTIONS = "subscriptions"
    # Доходы
    SCHOLARSHIP = "scholarship"
    PENSION = "pension"
    # И доходы, и расходы
    OZON_DAD = "ozon_dad"
    OZON_MOM = "ozon_mom"
    # Общие
    PRINTER = "printer"
    OTHER = "other"  # название вводит пользователь, оно хранится в custom_title


@dataclass(frozen=True, slots=True)
class Transaction:
    id: int
    kind: TransactionKind
    method: PaymentMethod
    category: Category
    # Название: обязательно для «Другое»; у автозаписей принтера хранит
    # описание расхода или название оплаченной работы.
    custom_title: str | None
    amount: Decimal
    created_at: datetime

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=row["id"],
            kind=TransactionKind(row["kind"]),
            method=PaymentMethod(row["method"]),
            category=Category(row["category"]),
            custom_title=row["custom_title"],
            amount=Decimal(str(row["amount"])),
            created_at=datetime.fromisoformat(row["created_at"]),
        )


class TradingField(StrEnum):
    """Четыре числа результата дня. Значение = название колонки в БД."""

    MORNING = "morning"  # утренняя торговая сессия (ТС)
    AFTERNOON = "afternoon"  # дневная ТС
    EVENING = "evening"  # вечерняя ТС
    OWN = "own"  # самостоятельная торговля


@dataclass(frozen=True, slots=True)
class TradingResult:
    """Запись результата за день. Каждое число может быть положительным,
    отрицательным или нулём."""

    id: int
    trade_date: date
    morning: Decimal
    afternoon: Decimal
    evening: Decimal
    own: Decimal

    @property
    def sessions(self) -> Decimal:
        """Сумма трёх торговых сессий (без самостоятельной торговли)."""
        return self.morning + self.afternoon + self.evening

    @property
    def total(self) -> Decimal:
        """Общий результат: три ТС плюс самостоятельная торговля."""
        return self.sessions + self.own

    def value(self, field: TradingField) -> Decimal:
        return getattr(self, field.value)

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=row["id"],
            trade_date=date.fromisoformat(row["trade_date"]),
            morning=Decimal(row["morning"]),
            afternoon=Decimal(row["afternoon"]),
            evening=Decimal(row["evening"]),
            own=Decimal(row["own"]),
        )
