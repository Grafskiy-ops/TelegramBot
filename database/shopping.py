"""Запросы раздела «Список покупок» (см. SHOPPING_TABLES в database/db.py)."""

from datetime import date, datetime
from decimal import Decimal

import aiosqlite

from database.models import ShoppingItem, ShoppingPrice, ShoppingProduct

# Товар + его мин./макс. цены: общая часть запросов по списку.
_ITEM_SELECT = """
SELECT i.id, i.product_id, p.name, p.min_price, p.max_price,
       i.added_at, i.bought_at, i.price
FROM shopping_items AS i
JOIN shopping_products AS p ON p.id = i.product_id
"""


def name_key(name: str) -> str:
    """Название для поиска дубликатов: без регистра и лишних пробелов.
    (Считается в Python: SQLite lower() не понимает кириллицу.)"""
    return " ".join(name.split()).casefold()


def _price_text(value: Decimal) -> str:
    """Каноничная запись цены: 12.50 -> '12.5', 80 -> '80'."""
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
        "SELECT * FROM shopping_products WHERE name_key = ?", (key,)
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
        SELECT * FROM shopping_products AS p
        WHERE NOT EXISTS (
            SELECT 1 FROM shopping_items AS i
            WHERE i.product_id = p.id AND i.is_archived = 0
        )
        ORDER BY p.name_key
        """
    )
    return [ShoppingProduct.from_row(row) for row in await cursor.fetchall()]


async def get_all_products(conn: aiosqlite.Connection) -> list[ShoppingProduct]:
    cursor = await conn.execute("SELECT * FROM shopping_products ORDER BY name_key")
    return [ShoppingProduct.from_row(row) for row in await cursor.fetchall()]


async def get_product(
    conn: aiosqlite.Connection, product_id: int
) -> ShoppingProduct | None:
    cursor = await conn.execute(
        "SELECT * FROM shopping_products WHERE id = ?", (product_id,)
    )
    row = await cursor.fetchone()
    return ShoppingProduct.from_row(row) if row else None


# ---- Список -------------------------------------------------------------------


async def add_item(
    conn: aiosqlite.Connection, product_id: int, now: datetime
) -> int | None:
    """Кладёт товар в список. None, если он там уже есть."""
    cursor = await conn.execute(
        "SELECT 1 FROM shopping_items WHERE product_id = ? AND is_archived = 0",
        (product_id,),
    )
    if await cursor.fetchone() is not None:
        return None
    cursor = await conn.execute(
        "INSERT INTO shopping_items (product_id, added_at) VALUES (?, ?)",
        (product_id, now.isoformat(timespec="seconds")),
    )
    return cursor.lastrowid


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
    """Все разные цены товара из базы (по возрастанию)."""
    cursor = await conn.execute(
        "SELECT DISTINCT price FROM shopping_prices WHERE product_id = ?",
        (product_id,),
    )
    return sorted(Decimal(row["price"]) for row in await cursor.fetchall())


async def set_price(
    conn: aiosqlite.Connection, item_id: int, price: Decimal, now: datetime
) -> None:
    """Записывает цену купленного товара: в чек, в историю и в мин./макс. цены."""
    cursor = await conn.execute(
        "SELECT product_id FROM shopping_items WHERE id = ?", (item_id,)
    )
    row = await cursor.fetchone()
    if row is None:
        return
    product_id = row["product_id"]

    await conn.execute(
        "UPDATE shopping_items SET price = ? WHERE id = ?",
        (_price_text(price), item_id),
    )
    await conn.execute(
        """
        INSERT INTO shopping_prices (product_id, item_id, price, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (product_id, item_id, _price_text(price), now.isoformat(timespec="seconds")),
    )

    product = await get_product(conn, product_id)
    assert product is not None
    low = price if product.min_price is None else min(product.min_price, price)
    high = price if product.max_price is None else max(product.max_price, price)
    await conn.execute(
        "UPDATE shopping_products SET min_price = ?, max_price = ? WHERE id = ?",
        (_price_text(low), _price_text(high), product_id),
    )


async def get_price_history(
    conn: aiosqlite.Connection,
) -> dict[int, list[ShoppingPrice]]:
    """История цен по всем товарам: product_id -> записи от старых к новым."""
    cursor = await conn.execute(
        "SELECT product_id, price, created_at FROM shopping_prices ORDER BY id"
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
