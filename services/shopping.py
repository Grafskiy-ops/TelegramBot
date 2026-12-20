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
MAX_NOTE_LENGTH = 32

# Товары разделяются переводом строки, «;» или запятой. Запятая между цифрами
# разделителем не считается: «Молоко 2,5%» остаётся одним товаром.
_NAME_SEPARATOR = re.compile(r"[\n;]|(?<!\d),|,(?!\d)")


# Пометка к товару отделяется от названия тире («Молоко — 2 шт», «Молоко - 2»),
# двоеточием («Молоко: 2 шт») или стоит в конце как количество с единицей
# измерения «шт/кг/уп/пач/пак» («Картошка 3 кг»). «Молоко 2,5%» и «Кола 0,5 л»
# пометкой не считаются (литры и граммы чаще часть названия); для них пишите через тире.
_NOTE_DASH = re.compile(r"\s+[—–-]\s+")
_NOTE_COLON = re.compile(r"\s*:\s*")
_NOTE_QUANTITY = re.compile(
    r"^(?P<name>.+?)\s+(?P<note>\d+(?:[.,]\d+)?\s*"
    r"(?:шт|штук[аи]?|кг|уп|упак|пач|пачк[аи]|пак)\.?)$",
    re.IGNORECASE,
)
_QUANTITY_ONLY = re.compile(r"^\d+(?:[.,]\d+)?$")


@dataclass(frozen=True, slots=True)
class ParsedItem:
    name: str
    note: str | None = None  # количество или пометка


@dataclass(frozen=True, slots=True)
class ParsedNames:
    items: list[ParsedItem]  # корректные позиции без повторов
    too_long: list[str]  # названия, которые не влезли в лимит

    @property
    def names(self) -> list[str]:
        return [item.name for item in self.items]


@dataclass(frozen=True, slots=True)
class AddResult:
    added: list[str]
    existing: list[str]  # уже были в списке


def split_note(part: str) -> tuple[str, str | None]:
    """«Молоко — 2 шт» -> («Молоко», «2 шт»); «Картошка 3 кг» -> («Картошка», «3 кг»).

    Если пометки нет, возвращается (название, None). Пустая пометка отбрасывается;
    слишком длинная считается частью названия (чтобы ничего не потерять).
    """
    text = " ".join(part.split())
    for separator in (_NOTE_DASH, _NOTE_COLON):
        pieces = separator.split(text, maxsplit=1)
        if len(pieces) == 2:
            name, note = pieces[0].strip(), pieces[1].strip()
            if name and len(note) <= MAX_NOTE_LENGTH:
                if _QUANTITY_ONLY.match(note):
                    note = f"{note} шт"
                return name, note or None
    match = _NOTE_QUANTITY.match(text)
    if match:
        return match["name"].strip(), " ".join(match["note"].split())
    return text, None


def parse_names(text: str) -> ParsedNames:
    """«Молоко — 2 шт; хлеб\nСыр» -> [Молоко (2 шт), хлеб, Сыр] (повторы отбрасываются)."""
    items: list[ParsedItem] = []
    too_long: list[str] = []
    seen: set[str] = set()
    for part in _NAME_SEPARATOR.split(text):
        if not part.strip():
            continue
        name, note = split_note(part)
        if not name:
            continue
        if len(name) > MAX_NAME_LENGTH:
            too_long.append(name[:MAX_NAME_LENGTH] + "…")
            continue
        key = repo.name_key(name)
        if key not in seen:
            seen.add(key)
            items.append(ParsedItem(name, note))
    return ParsedNames(items, too_long)


def parse_price(text: str) -> Decimal:
    """«89,9» -> Decimal('89.9'). Цена - положительное число, до двух знаков
    после запятой. Бросает ValueError, если ввод некорректен."""
    value = parse_decimal(text, max_decimals=2)
    if value <= 0:
        raise ValueError("price must be positive")
    return value


async def add_products(db: Database, items: list[ParsedItem]) -> AddResult:
    """Добавляет товары в список (новые попадают ещё и в базу товаров).

    Пометка (количество) хранится у строки списка, а не у товара: название в базе
    остаётся чистым, дубли не плодятся, история цен не ломается.
    """
    now = datetime.now()
    added: list[str] = []
    existing: list[str] = []
    async with db.transaction() as conn:
        for item in items:
            product = await repo.get_or_create_product(conn, item.name, now)
            item_id = await repo.add_item(conn, product.id, now, item.note)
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


async def unmark_bought(db: Database, item_id: int) -> bool:
    """Возвращает товар в «не купленные» (если отметили по ошибке)."""
    async with db.transaction() as conn:
        return await repo.unmark_bought(conn, item_id)


async def change_receipt_price(
    db: Database, item_id: int, price: Decimal | None
) -> bool:
    """Правит цену строки чека (None - убрать цену); мин./макс. пересчитываются."""
    async with db.transaction() as conn:
        return await repo.change_receipt_price(conn, item_id, price, datetime.now())


async def delete_receipt_item(db: Database, item_id: int) -> bool:
    async with db.transaction() as conn:
        return await repo.delete_receipt_item(conn, item_id)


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
