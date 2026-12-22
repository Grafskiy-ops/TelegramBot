"""Бизнес-логика раздела «Список покупок»."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from database import Database
from database import shopping as repo
from database.models import ShoppingCard, ShoppingItem
from services.numbers import format_number, parse_decimal, parse_money

MAX_NAME_LENGTH = 64
MAX_NOTE_LENGTH = 32
MAX_QUANTITY = Decimal(100_000)
MAX_CARD_NAME_LENGTH = 32
MAX_CARDS = 40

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

# Количество с необязательной единицей: «3», «1,5 кг», «2 уп». Единицы объёма и
# веса в маленьких величинах («0,5 л», «200 г») - свойство товара, а не количество
# штук, поэтому в пометке «Кола — 0,5 л» количество остаётся равным 1.
_QUANTITY_INPUT = re.compile(r"^(?P<number>\d+(?:[.,]\d+)?)\s*(?P<unit>[^\d\s].*)?$")
_MEASURE_UNITS = frozenset(
    {"л", "мл", "литр", "литра", "литров", "г", "гр", "грамм", "см", "мм", "м"}
)


@dataclass(frozen=True, slots=True)
class ParsedItem:
    name: str
    note: str | None = None  # подпись к количеству или пометка
    quantity: Decimal = Decimal(1)  # сколько штук нужно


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


def _to_quantity(number: str) -> Decimal:
    """«1,5» -> Decimal('1.5'). Количество - положительное число, до трёх знаков
    после запятой. Бросает ValueError, если ввод некорректен."""
    value = parse_decimal(number, max_decimals=3)
    if value <= 0 or value > MAX_QUANTITY:
        raise ValueError(f"bad quantity: {number!r}")
    return value


def _normalize_unit(unit: str | None) -> str:
    return (unit or "").strip().rstrip(".").casefold()


def quantity_from_note(note: str | None) -> Decimal:
    """Количество, заложенное в пометке: «3 кг» -> 3, «2 шт» -> 2; «большое»
    и «0,5 л» -> 1 (в них нет количества штук)."""
    if not note:
        return Decimal(1)
    match = _QUANTITY_INPUT.match(note.strip())
    if match is None or _normalize_unit(match["unit"]) in _MEASURE_UNITS:
        return Decimal(1)
    try:
        return _to_quantity(match["number"])
    except ValueError:
        return Decimal(1)


def parse_quantity(
    text: str, current_note: str | None = None
) -> tuple[Decimal, str | None]:
    """Разбор введённого количества: «3», «1,5 кг», «2 уп» -> (количество, пометка).

    Если единица не указана, берётся прежняя из пометки позиции (кроме литров и
    граммов), а иначе «шт». Количество 1 без единицы - обычная позиция без пометки (None).
    Бросает ValueError, если ввод некорректен.
    """
    match = _QUANTITY_INPUT.match(" ".join(text.split()))
    if match is None:
        raise ValueError("not a quantity")
    quantity = _to_quantity(match["number"])
    unit = (match["unit"] or "").strip()
    if not unit and current_note:
        previous = _QUANTITY_INPUT.match(current_note.strip())
        previous_unit = (previous["unit"] or "").strip() if previous else ""
        if _normalize_unit(previous_unit) not in _MEASURE_UNITS:
            unit = previous_unit
    if not unit and quantity != 1:
        unit = "шт"
    note = f"{format_number(quantity)} {unit}".strip() if unit else None
    if note is not None and len(note) > MAX_NOTE_LENGTH:
        raise ValueError("note is too long")
    return quantity, note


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
            items.append(ParsedItem(name, note, quantity_from_note(note)))
    return ParsedNames(items, too_long)


def parse_price(text: str) -> Decimal:
    """«89,9» -> Decimal('89.9'). Цена - положительное число, до двух знаков
    после запятой. Бросает ValueError, если ввод некорректен."""
    return parse_money(text)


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
            item_id = await repo.add_item(
                conn, product.id, now, item.note, item.quantity
            )
            (added if item_id is not None else existing).append(product.name)
    return AddResult(added, existing)


async def add_known_product(
    db: Database,
    product_id: int,
    quantity: Decimal = Decimal(1),
    note: str | None = None,
) -> str | None:
    """Добавляет в список товар из базы в нужном количестве. Возвращает его название
    (None, если такого товара уже нет)."""
    async with db.transaction() as conn:
        product = await repo.get_product(conn, product_id)
        if product is None:
            return None
        await repo.add_item(conn, product.id, datetime.now(), note, quantity)
        return product.name


async def change_quantity(
    db: Database, item_id: int, quantity: Decimal, note: str | None
) -> bool:
    """Меняет количество позиции списка. False, если позиции уже нет."""
    async with db.transaction() as conn:
        return await repo.change_quantity(conn, item_id, quantity, note, datetime.now())


async def delete_product(db: Database, product_id: int) -> bool:
    """Удаляет товар из базы вместе с историей цен (пропадает из «Базы» и «Цен»)."""
    async with db.transaction() as conn:
        return await repo.delete_product(conn, product_id)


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


async def set_price(
    db: Database, item_id: int, price: Decimal, note: str | None = None
) -> None:
    """Записывает цену покупки; note - примечание к цене («от 3-х штук»)."""
    async with db.transaction() as conn:
        await repo.set_price(conn, item_id, price, datetime.now(), note=note)


async def skip_price(db: Database, item: ShoppingItem) -> Decimal | None:
    """Обработка «Пропустить». Если в базе у товара ровно одна цена (за единицу),
    цена этой покупки считается по ней (с учётом количества) и возвращается; иначе
    цена остаётся пустой."""
    async with db.transaction() as conn:
        prices = await repo.get_distinct_prices(conn, item.product_id)
        if len(prices) != 1:
            return None
        # Известная цена - за единицу; в чек идёт цена за всё количество.
        unit = prices[0]
        total = (unit * item.quantity).quantize(Decimal("0.01"), ROUND_HALF_UP)
        await repo.set_price(conn, item.id, total, datetime.now(), unit)
        return total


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


# ---- Карты магазинов ---------------------------------------------------------------


def parse_card_name(text: str) -> str:
    """Название карты без лишних пробелов. Бросает ValueError, если оно пустое
    или длиннее MAX_CARD_NAME_LENGTH."""
    name = " ".join(text.split())
    if not name or len(name) > MAX_CARD_NAME_LENGTH:
        raise ValueError("bad card name")
    return name


async def add_card(
    db: Database, name: str, file_id: str, file_type: str
) -> ShoppingCard | None:
    """Сохраняет карту. None, если карт уже слишком много (MAX_CARDS)."""
    async with db.transaction() as conn:
        if len(await repo.get_cards(conn)) >= MAX_CARDS:
            return None
        card_id = await repo.add_card(conn, name, file_id, file_type, datetime.now())
        return await repo.get_card(conn, card_id)


async def delete_card(db: Database, card_id: int) -> bool:
    async with db.transaction() as conn:
        return await repo.delete_card(conn, card_id)
