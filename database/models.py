"""Модели данных. Строки из БД превращаются в обычные dataclass-ы,
поэтому в коде можно писать person.name вместо person["name"]."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Self

from database.money import from_cents, from_cents_or_none


@dataclass(frozen=True, slots=True)
class Person:
    id: int
    name: str
    received: Decimal  # сколько человек уже заплатил
    debt: Decimal  # сколько он должен

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=row["id"],
            name=row["name"],
            received=from_cents(row["received"]),
            debt=from_cents(row["debt"]),
        )


@dataclass(frozen=True, slots=True)
class Work:
    id: int
    title: str
    person_id: int
    person_name: str
    file_path: str
    pages: int
    price: Decimal
    is_paid: bool
    is_printed: bool
    created_at: datetime
    # id дохода в «Финансах», созданного при оплате (None: у старых оплат или
    # если запись дохода удалили).
    paid_transaction_id: int | None = None
    # Сколько денег клиент отдал при оплате (None: оплата до появления этого поля).
    paid_amount: Decimal | None = None
    # file_id PDF в Telegram (None: у работ, добавленных до появления этого поля,
    # пока файл хотя бы раз не отправили с диска).
    telegram_file_id: str | None = None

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
            price=from_cents(row["price"]),
            is_paid=bool(row["is_paid"]),
            is_printed=bool(row["is_printed"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            paid_transaction_id=row["paid_transaction_id"],
            paid_amount=from_cents_or_none(row["paid_amount"]),
            telegram_file_id=row["telegram_file_id"],
        )


class PriceMode(StrEnum):
    """Как считается цена новой работы."""

    AUTO = "auto"  # страницы × цена за лист
    MANUAL_WORK = "work"  # цена всей работы вводится вручную
    MANUAL_SHEET = "sheet"  # цена листа вводится вручную для каждой работы


@dataclass(frozen=True, slots=True)
class PrinterSettings:
    price_per_page: Decimal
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
            price_per_page=from_cents(row["price_per_page"]),
            manual_work_price=bool(row["manual_work_price"]),
            manual_sheet_price=bool(row["manual_sheet_price"]),
        )


@dataclass(frozen=True, slots=True)
class Expense:
    id: int
    description: str
    amount: Decimal
    created_at: datetime
    # Парная запись расхода в «Финансах» (None: у старых расходов без пары).
    transaction_id: int | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=row["id"],
            description=row["description"],
            amount=from_cents(row["amount"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            transaction_id=row["transaction_id"],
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


@dataclass(frozen=True, slots=True)
class ShoppingProduct:
    """Товар из справочника «Списка покупок» (с известными ценами)."""

    id: int
    name: str
    min_price: Decimal | None
    max_price: Decimal | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=row["id"],
            name=row["name"],
            min_price=_optional_decimal(row["min_price"]),
            max_price=_optional_decimal(row["max_price"]),
        )


@dataclass(frozen=True, slots=True)
class ShoppingItem:
    """Строка списка покупок (или завершённой покупки, если товар в архиве)."""

    id: int
    product_id: int
    name: str
    min_price: Decimal | None  # минимальная цена товара за всё время
    max_price: Decimal | None  # максимальная цена товара за всё время
    added_at: datetime
    bought_at: datetime | None  # когда отмечен купленным
    price: Decimal | None  # цена в чеке (None - не указана)
    note: str | None = None  # подпись к количеству или пометка («2 шт», «3 кг»)
    # Сколько нужно купить. Цена price - за всё это количество, а в истории цен
    # хранится цена за одну единицу (unit_price).
    quantity: Decimal = Decimal(1)

    @property
    def label(self) -> str:
        """Название с пометкой для кнопок: «Молоко (2 шт)»."""
        return f"{self.name} ({self.note})" if self.note else self.name

    @property
    def unit_price(self) -> Decimal | None:
        """Цена за одну единицу товара (цена в чеке / количество)."""
        return None if self.price is None else unit_price(self.price, self.quantity)

    @property
    def is_bought(self) -> bool:
        return self.bought_at is not None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=row["id"],
            product_id=row["product_id"],
            name=row["name"],
            min_price=_optional_decimal(row["min_price"]),
            max_price=_optional_decimal(row["max_price"]),
            added_at=datetime.fromisoformat(row["added_at"]),
            bought_at=(
                datetime.fromisoformat(row["bought_at"]) if row["bought_at"] else None
            ),
            price=_optional_decimal(row["price"]),
            note=row["note"],
            quantity=Decimal(row["quantity"]),
        )


@dataclass(frozen=True, slots=True)
class ShoppingPrice:
    """Одна запись истории цен товара."""

    price: Decimal
    created_at: datetime

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            price=Decimal(row["price"]),
            created_at=datetime.fromisoformat(row["created_at"]),
        )


@dataclass(frozen=True, slots=True)
class ShoppingCard:
    """Карта магазина: название и картинка со штрихкодом (file_id в Telegram)."""

    id: int
    name: str
    file_id: str
    file_type: str  # "photo" или "document"
    created_at: datetime

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        return cls(
            id=row["id"],
            name=row["name"],
            file_id=row["file_id"],
            file_type=row["file_type"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )


def unit_price(total: Decimal, quantity: Decimal) -> Decimal:
    """Цена за одну единицу: 300 за 3 шт -> 100; округление до копеек."""
    return (total / quantity).quantize(Decimal("0.01"), ROUND_HALF_UP)


def _optional_decimal(value: str | None) -> Decimal | None:
    return Decimal(value) if value is not None else None
