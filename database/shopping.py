"""Запросы раздела «Список покупок» (см. SHOPPING_TABLES в database/db.py).

Деньги в БД - целые копейки (database/money.py). Мин./макс. цены товара не хранятся:
их отдаёт представление shopping_products_view (по истории цен shopping_prices).
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

import aiosqlite

from database.money import from_cents, to_cents
from database.models import (
    ShoppingCard,
    ShoppingItem,
    ShoppingPrice,
    ShoppingProduct,
    unit_price,
)

# «Не менять»: отличает «примечание не передали» от «примечание очистили» (None).
_KEEP: Any = object()

# Товар + его мин./макс. цены: общая часть запросов по списку.
_ITEM_SELECT = """
SELECT i.id, i.product_id, p.name, p.min_price, p.max_price,
       i.added_at, i.bought_at, i.price, i.note, i.quantity
FROM shopping_items AS i
JOIN shopping_products_view AS p ON p.id = i.product_id
"""


def name_key(name: str) -> str:
    """Название для поиска дубликатов: без регистра и лишних пробелов.
    (Считается в Python: SQLite lower() не понимает кириллицу.)"""
    return " ".join(name.split()).casefold()


def _price_text(value: Decimal) -> str:
    """Каноничная запись количества: 1.50 -> '1.5', 80 -> '80'."""
    return format(value.normalize(), "f")


def _day(value: date) -> str:
    return value.isoformat()


# ---- Справочник товаров -------------------------------------------------------


async def get_or_create_product(
    conn: aiosqlite.Connection, name: str, now: datetime
) -> ShoppingProduct:
    """Находит товар по названию (без учёта регистра) или создаёт новый."""
    name = " ".join(name.split())
    key = name_key(name)
    cursor = await conn.execute(
        "SELECT * FROM shopping_products_view WHERE name_key = ?", (key,)
    )
    row = await cursor.fetchone()
    if row is not None:
        return ShoppingProduct.from_row(row)

    cursor = await conn.execute(
        "INSERT INTO shopping_products (name, name_key, created_at) VALUES (?, ?, ?)",
        (name, key, now.isoformat(timespec="seconds")),
    )
    return ShoppingProduct(
        id=cursor.lastrowid, name=name, min_price=None, max_price=None
    )


async def get_catalog_not_in_list(conn: aiosqlite.Connection) -> list[ShoppingProduct]:
    """Товары из базы, которых сейчас нет в списке (по алфавиту)."""
    cursor = await conn.execute(
        """
        SELECT * FROM shopping_products_view AS p
        WHERE NOT EXISTS (
            SELECT 1 FROM shopping_items AS i
            WHERE i.product_id = p.id AND i.is_archived = 0
        )
        ORDER BY p.name_key
        """
    )
    return [ShoppingProduct.from_row(row) for row in await cursor.fetchall()]


async def get_all_products(conn: aiosqlite.Connection) -> list[ShoppingProduct]:
    cursor = await conn.execute("SELECT * FROM shopping_products_view ORDER BY name_key")
    return [ShoppingProduct.from_row(row) for row in await cursor.fetchall()]


async def delete_product(conn: aiosqlite.Connection, product_id: int) -> bool:
    """Удаляет товар из базы целиком: историю цен, позиции списка и строки чеков.

    Благодаря этому товар пропадает и из «Базы», и из «Цен». Всё удаляется явно,
    а не только через ON DELETE CASCADE, чтобы не зависеть от настроек соединения.
    """
    cursor = await conn.execute(
        "SELECT 1 FROM shopping_products WHERE id = ?", (product_id,)
    )
    if await cursor.fetchone() is None:
        return False
    await conn.execute("DELETE FROM shopping_prices WHERE product_id = ?", (product_id,))
    await conn.execute("DELETE FROM shopping_items WHERE product_id = ?", (product_id,))
    await conn.execute("DELETE FROM shopping_products WHERE id = ?", (product_id,))
    return True


async def get_product(
    conn: aiosqlite.Connection, product_id: int
) -> ShoppingProduct | None:
    cursor = await conn.execute(
        "SELECT * FROM shopping_products_view WHERE id = ?", (product_id,)
    )
    row = await cursor.fetchone()
    return ShoppingProduct.from_row(row) if row else None


# ---- Список -------------------------------------------------------------------


async def add_item(
    conn: aiosqlite.Connection,
    product_id: int,
    now: datetime,
    note: str | None = None,
    quantity: Decimal = Decimal(1),
) -> int | None:
    """Кладёт товар в список. None, если он там уже есть (тогда новая пометка и
    количество, если пометка указана, заменяют прежние)."""
    cursor = await conn.execute(
        "SELECT id FROM shopping_items WHERE product_id = ? AND is_archived = 0",
        (product_id,),
    )
    existing = await cursor.fetchone()
    if existing is not None:
        if note is not None:
            await change_quantity(conn, existing["id"], quantity, note, now)
        return None
    cursor = await conn.execute(
        "INSERT INTO shopping_items (product_id, added_at, note, quantity) "
        "VALUES (?, ?, ?, ?)",
        (product_id, now.isoformat(timespec="seconds"), note, _price_text(quantity)),
    )
    return cursor.lastrowid


async def change_quantity(
    conn: aiosqlite.Connection,
    item_id: int,
    quantity: Decimal,
    note: str | None,
    now: datetime,
) -> bool:
    """Меняет количество (и подпись к нему) у позиции списка. False, если позиции нет.

    Если у позиции уже указана цена, цена в чеке (за всё количество) не меняется,
    а цена за единицу в истории пересчитывается под новое количество.
    """
    item = await get_item(conn, item_id)
    if item is None:
        return False
    await conn.execute(
        "UPDATE shopping_items SET quantity = ?, note = ? WHERE id = ?",
        (_price_text(quantity), note, item_id),
    )
    if item.price is not None:
        cursor = await conn.execute(
            "SELECT created_at, note FROM shopping_prices WHERE item_id = ? "
            "ORDER BY id DESC LIMIT 1",
            (item_id,),
        )
        row = await cursor.fetchone()
        created_at = row["created_at"] if row else now.isoformat(timespec="seconds")
        price_note = row["note"] if row else None
        await conn.execute("DELETE FROM shopping_prices WHERE item_id = ?", (item_id,))
        await conn.execute(
            "INSERT INTO shopping_prices (product_id, item_id, price, created_at, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                item.product_id,
                item_id,
                to_cents(unit_price(item.price, quantity)),
                created_at,
                price_note,
            ),
        )
    return True


async def get_list(conn: aiosqlite.Connection) -> list[ShoppingItem]:
    """Текущий список (в порядке добавления), включая отмеченные купленными."""
    cursor = await conn.execute(
        f"{_ITEM_SELECT} WHERE i.is_archived = 0 ORDER BY i.id"
    )
    return [ShoppingItem.from_row(row) for row in await cursor.fetchall()]


async def get_item(conn: aiosqlite.Connection, item_id: int) -> ShoppingItem | None:
    cursor = await conn.execute(
        f"{_ITEM_SELECT} WHERE i.id = ? AND i.is_archived = 0", (item_id,)
    )
    row = await cursor.fetchone()
    return ShoppingItem.from_row(row) if row else None


async def delete_item(conn: aiosqlite.Connection, item_id: int) -> bool:
    cursor = await conn.execute(
        "DELETE FROM shopping_items WHERE id = ? AND is_archived = 0", (item_id,)
    )
    return cursor.rowcount > 0


async def mark_bought(
    conn: aiosqlite.Connection, item_id: int, now: datetime
) -> bool:
    """Отмечает товар купленным и запоминает дату. False, если уже отмечен."""
    cursor = await conn.execute(
        """
        UPDATE shopping_items SET bought_at = ?
        WHERE id = ? AND is_archived = 0 AND bought_at IS NULL
        """,
        (now.isoformat(timespec="seconds"), item_id),
    )
    return cursor.rowcount > 0


async def unmark_bought(conn: aiosqlite.Connection, item_id: int) -> bool:
    """Снимает отметку «куплено» (и цену, если её уже успели указать: она
    пропадает и из истории, а мин./макс. цены товара пересчитываются).
    False, если товар в списке не найден или и так не был отмечен."""
    cursor = await conn.execute(
        "SELECT product_id FROM shopping_items "
        "WHERE id = ? AND is_archived = 0 AND bought_at IS NOT NULL",
        (item_id,),
    )
    row = await cursor.fetchone()
    if row is None:
        return False
    await conn.execute(
        "UPDATE shopping_items SET bought_at = NULL, price = NULL WHERE id = ?",
        (item_id,),
    )
    await conn.execute("DELETE FROM shopping_prices WHERE item_id = ?", (item_id,))
    return True


# ---- Цены ---------------------------------------------------------------------


async def get_bought_without_price(conn: aiosqlite.Connection) -> list[ShoppingItem]:
    cursor = await conn.execute(
        f"""
        {_ITEM_SELECT}
        WHERE i.is_archived = 0 AND i.bought_at IS NOT NULL AND i.price IS NULL
        ORDER BY i.id
        """
    )
    return [ShoppingItem.from_row(row) for row in await cursor.fetchall()]


async def get_distinct_prices(
    conn: aiosqlite.Connection, product_id: int
) -> list[Decimal]:
    """Все разные цены товара (за единицу) из базы, по возрастанию."""
    cursor = await conn.execute(
        "SELECT DISTINCT price FROM shopping_prices WHERE product_id = ?",
        (product_id,),
    )
    return sorted(from_cents(row["price"]) for row in await cursor.fetchall())


async def set_price(
    conn: aiosqlite.Connection,
    item_id: int,
    price: Decimal,
    now: datetime,
    unit: Decimal | None = None,
    note: str | None = None,
) -> None:
    """Записывает цену купленного товара.

    price - цена за ВСЁ количество: она идёт в чек. В историю цен и в мин./макс.
    цены товара попадает цена за одну единицу (unit; по умолчанию price / количество).
    note - примечание к цене («от 3-х штук»): хранится и показывается в истории цен.
    """
    cursor = await conn.execute(
        "SELECT product_id, quantity FROM shopping_items WHERE id = ?", (item_id,)
    )
    row = await cursor.fetchone()
    if row is None:
        return
    product_id = row["product_id"]
    if unit is None:
        unit = unit_price(price, Decimal(row["quantity"]))

    await conn.execute(
        "UPDATE shopping_items SET price = ? WHERE id = ?",
        (to_cents(price), item_id),
    )
    await conn.execute(
        """
        INSERT INTO shopping_prices (product_id, item_id, price, created_at, note)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            product_id,
            item_id,
            to_cents(unit),
            now.isoformat(timespec="seconds"),
            (note or "").strip() or None,
        ),
    )


async def get_price_history(
    conn: aiosqlite.Connection,
) -> dict[int, list[ShoppingPrice]]:
    """История цен по всем товарам: product_id -> записи от старых к новым."""
    cursor = await conn.execute(
        "SELECT product_id, price, created_at, note FROM shopping_prices ORDER BY id"
    )
    history: dict[int, list[ShoppingPrice]] = {}
    for row in await cursor.fetchall():
        history.setdefault(row["product_id"], []).append(ShoppingPrice.from_row(row))
    return history


# ---- Завершение покупки и чеки --------------------------------------------------


async def count_bought(conn: aiosqlite.Connection) -> int:
    cursor = await conn.execute(
        "SELECT COUNT(*) FROM shopping_items WHERE is_archived = 0 AND bought_at IS NOT NULL"
    )
    row = await cursor.fetchone()
    return row[0]


async def archive_bought(conn: aiosqlite.Connection) -> int:
    """Убирает купленные товары из списка (в базе они остаются для чеков)."""
    cursor = await conn.execute(
        """
        UPDATE shopping_items SET is_archived = 1
        WHERE is_archived = 0 AND bought_at IS NOT NULL
        """
    )
    return cursor.rowcount


async def get_receipt_dates(conn: aiosqlite.Connection) -> list[date]:
    """Даты, в которые были завершённые покупки (то есть чеки), от старых к новым."""
    cursor = await conn.execute(
        """
        SELECT DISTINCT substr(bought_at, 1, 10) AS day FROM shopping_items
        WHERE is_archived = 1 AND bought_at IS NOT NULL
        ORDER BY day
        """
    )
    return [date.fromisoformat(row["day"]) for row in await cursor.fetchall()]


async def get_receipt_items(
    conn: aiosqlite.Connection, day: date
) -> list[ShoppingItem]:
    cursor = await conn.execute(
        f"""
        {_ITEM_SELECT}
        WHERE i.is_archived = 1 AND substr(i.bought_at, 1, 10) = ?
        ORDER BY i.bought_at, i.id
        """,
        (_day(day),),
    )
    return [ShoppingItem.from_row(row) for row in await cursor.fetchall()]


# ---- Правка строк чека -----------------------------------------------------------


async def get_receipt_item(
    conn: aiosqlite.Connection, item_id: int
) -> ShoppingItem | None:
    """Строка завершённой покупки (чека)."""
    cursor = await conn.execute(
        f"{_ITEM_SELECT} WHERE i.id = ? AND i.is_archived = 1 AND i.bought_at IS NOT NULL",
        (item_id,),
    )
    row = await cursor.fetchone()
    return ShoppingItem.from_row(row) if row else None


async def change_receipt_price(
    conn: aiosqlite.Connection,
    item_id: int,
    price: Decimal | None,
    now: datetime,
    note: str | None = _KEEP,
) -> bool:
    """Меняет цену строки чека (None - убирает цену; цена - за всё количество строки)
    и обновляет историю цен (за единицу). False, если строки нет."""
    item = await get_receipt_item(conn, item_id)
    if item is None:
        return False

    # Примечание к цене переживает правку цены (если не передали новое).
    cursor = await conn.execute(
        "SELECT note FROM shopping_prices WHERE item_id = ? ORDER BY id DESC LIMIT 1",
        (item_id,),
    )
    old = await cursor.fetchone()
    if note is _KEEP:
        note = old["note"] if old else None
    note = (note or "").strip() or None

    await conn.execute("DELETE FROM shopping_prices WHERE item_id = ?", (item_id,))
    if price is None:
        await conn.execute(
            "UPDATE shopping_items SET price = NULL WHERE id = ?", (item_id,)
        )
    else:
        await conn.execute(
            "UPDATE shopping_items SET price = ? WHERE id = ?",
            (to_cents(price), item_id),
        )
        # Запись в истории цен ставим на дату покупки, а не на дату правки.
        await conn.execute(
            "INSERT INTO shopping_prices (product_id, item_id, price, created_at, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                item.product_id,
                item_id,
                to_cents(unit_price(price, item.quantity)),
                (item.bought_at or now).isoformat(timespec="seconds"),
                note,
            ),
        )
    return True


async def delete_receipt_item(conn: aiosqlite.Connection, item_id: int) -> bool:
    """Удаляет строку из чека вместе с её ценой в истории."""
    item = await get_receipt_item(conn, item_id)
    if item is None:
        return False
    await conn.execute("DELETE FROM shopping_prices WHERE item_id = ?", (item_id,))
    await conn.execute("DELETE FROM shopping_items WHERE id = ?", (item_id,))
    return True


# ---- Карты магазинов ---------------------------------------------------------------


async def add_card(
    conn: aiosqlite.Connection, name: str, file_id: str, file_type: str, now: datetime
) -> int:
    cursor = await conn.execute(
        "INSERT INTO shopping_cards (name, file_id, file_type, created_at) "
        "VALUES (?, ?, ?, ?)",
        (name, file_id, file_type, now.isoformat(timespec="seconds")),
    )
    return cursor.lastrowid


async def get_cards(conn: aiosqlite.Connection) -> list[ShoppingCard]:
    """Все карты в порядке добавления."""
    cursor = await conn.execute("SELECT * FROM shopping_cards ORDER BY id")
    return [ShoppingCard.from_row(row) for row in await cursor.fetchall()]


async def get_card(conn: aiosqlite.Connection, card_id: int) -> ShoppingCard | None:
    cursor = await conn.execute(
        "SELECT * FROM shopping_cards WHERE id = ?", (card_id,)
    )
    row = await cursor.fetchone()
    return ShoppingCard.from_row(row) if row else None


async def delete_card(conn: aiosqlite.Connection, card_id: int) -> bool:
    cursor = await conn.execute("DELETE FROM shopping_cards WHERE id = ?", (card_id,))
    return cursor.rowcount > 0
