"""Бизнес-логика раздела «Список покупок»."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from database import Database
from database import shopping as repo
from database.models import ShoppingItem
from services.numbers import parse_decimal

MAX_NAME_LENGTH = 64

# Товары разделяются переводом строки, «;» или запятой. Запятая между цифрами
# разделителем не считается: «Молоко 2,5%» остаётся одним товаром.
_NAME_SEPARATOR = re.compile(r"[\n;]|(?<!\d),|,(?!\d)")


@dataclass(frozen=True, slots=True)
class ParsedNames:
    names: list[str]  # корректные названия без повторов
    too_long: list[str]  # названия, которые не влезли в лимит


@dataclass(frozen=True, slots=True)
class AddResult:
    added: list[str]
    existing: list[str]  # уже были в списке


def parse_names(text: str) -> ParsedNames:
    """«Молоко; хлеб\nСыр» -> ['Молоко', 'хлеб', 'Сыр'] (повторы отбрасываются)."""
    names: list[str] = []
    too_long: list[str] = []
    seen: set[str] = set()
    for part in _NAME_SEPARATOR.split(text):
        name = " ".join(part.split())
        if not name:
            continue
        if len(name) > MAX_NAME_LENGTH:
            too_long.append(name[:MAX_NAME_LENGTH] + "…")
            continue
        key = repo.name_key(name)
        if key not in seen:
            seen.add(key)
            names.append(name)
    return ParsedNames(names, too_long)


def parse_price(text: str) -> Decimal:
    """«89,9» -> Decimal('89.9'). Цена - положительное число, до двух знаков
    после запятой. Бросает ValueError, если ввод некорректен."""
    value = parse_decimal(text, max_decimals=2)
    if value <= 0:
        raise ValueError("price must be positive")
    return value


async def add_products(db: Database, names: list[str]) -> AddResult:
    """Добавляет товары в список (новые попадают ещё и в базу товаров)."""
    now = datetime.now()
    added: list[str] = []
    existing: list[str] = []
    async with db.transaction() as conn:
        for name in names:
            product = await repo.get_or_create_product(conn, name, now)
            item_id = await repo.add_item(conn, product.id, now)
            (added if item_id is not None else existing).append(product.name)
    return AddResult(added, existing)


async def add_known_product(db: Database, product_id: int) -> str | None:
    """Добавляет в список товар из базы. Возвращает его название
    (None, если такого товара уже нет)."""
    async with db.transaction() as conn:
        product = await repo.get_product(conn, product_id)
        if product is None:
            return None
        await repo.add_item(conn, product.id, datetime.now())
        return product.name


async def delete_item(db: Database, item_id: int) -> bool:
    async with db.transaction() as conn:
        return await repo.delete_item(conn, item_id)


async def mark_bought(db: Database, item_id: int) -> bool:
    async with db.transaction() as conn:
        return await repo.mark_bought(conn, item_id, datetime.now())


async def set_price(db: Database, item_id: int, price: Decimal) -> None:
    async with db.transaction() as conn:
        await repo.set_price(conn, item_id, price, datetime.now())


async def skip_price(db: Database, item: ShoppingItem) -> Decimal | None:
    """Обработка «Пропустить». Если в базе у товара ровно одна цена, она
    становится ценой этой покупки и возвращается; иначе цена остаётся пустой."""
    async with db.transaction() as conn:
        prices = await repo.get_distinct_prices(conn, item.product_id)
        if len(prices) != 1:
            return None
        await repo.set_price(conn, item.id, prices[0], datetime.now())
        return prices[0]


async def single_known_price(db: Database, product_id: int) -> Decimal | None:
    prices = await repo.get_distinct_prices(db.conn, product_id)
    return prices[0] if len(prices) == 1 else None


async def archive_bought(db: Database) -> int:
    """Убирает купленные товары из списка; возвращает, сколько убрано."""
    async with db.transaction() as conn:
        return await repo.archive_bought(conn)


@dataclass(frozen=True, slots=True)
class Receipt:
    day: date
    items: list[ShoppingItem]

    @property
    def total(self) -> Decimal:
        return sum((i.price for i in self.items if i.price is not None), Decimal(0))

    @property
    def has_missing_prices(self) -> bool:
        return any(i.price is None for i in self.items)


async def get_receipt(db: Database, day: date) -> Receipt:
    return Receipt(day, await repo.get_receipt_items(db.conn, day))
