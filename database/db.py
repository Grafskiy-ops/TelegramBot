"""Подключение к SQLite и создание таблиц."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

import aiosqlite

from database.money import to_cents

logger = logging.getLogger(__name__)

def _transactions_ddl(name: str = "transactions") -> str:
    """Таблица личных доходов и расходов (раздел «Финансы»).

    Сумма хранится текстом (Decimal): так можно вводить копейки и складывать
    дробные суммы без ошибок округления, как у float.
    """
    return f"""
CREATE TABLE IF NOT EXISTS {name} (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL CHECK (kind IN ('expense', 'income')),
    method       TEXT NOT NULL CHECK (method IN ('cash', 'cashless', 'unspecified')),
    category     TEXT NOT NULL,
    custom_title TEXT,
    amount       TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
"""


TRANSACTIONS_TABLE = _transactions_ddl()

BASE_TABLES = """
CREATE TABLE IF NOT EXISTS people (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT    NOT NULL,
    received INTEGER NOT NULL DEFAULT 0,
    debt     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS works (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT    NOT NULL,
    person_id  INTEGER NOT NULL REFERENCES people(id),
    file_path  TEXT    NOT NULL,
    pages      INTEGER NOT NULL,
    price      INTEGER NOT NULL,
    is_paid    INTEGER NOT NULL DEFAULT 0,
    is_printed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL,
    -- Доход в «Финансах», созданный при оплате этой работы (нужен для отмены оплаты).
    -- Если запись дохода удалить, ссылка сама обнулится.
    paid_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    -- Сколько денег клиент отдал при оплате этой работы (может быть больше или
    -- меньше цены: излишек уходит в предоплату, нехватку покрывает предоплата).
    -- NULL у оплат, сделанных до появления этой колонки: считаем, что платили цену.
    paid_amount INTEGER,
    -- file_id PDF в Telegram: по нему файл можно отправить заново, даже если
    -- папка storage/ потерялась (локальный файл - лишь необязательный кэш).
    telegram_file_id TEXT
);

CREATE TABLE IF NOT EXISTS expenses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    description TEXT    NOT NULL,
    amount      INTEGER NOT NULL,
    created_at  TEXT    NOT NULL,
    -- Расход в «Финансах», который создан вместе с этим расходом. Удалили запись
    -- в «Финансах» - расход принтера исчезает вместе с ней (и наоборот).
    -- NULL у старых расходов, для которых парную запись найти не удалось.
    transaction_id INTEGER REFERENCES transactions(id) ON DELETE CASCADE
);
"""

# Деньги «Принтера» (people.received/debt, works.price/paid_amount, expenses.amount,
# printer_settings.price_per_page) лежат целыми копейками, см. database/money.py и
# миграцию _migrate_printer_money_to_cents.
# Настройки раздела «Принтер»: всегда одна строка (id = 1). Режим цены один:
# обе «ручные» галочки одновременно включить нельзя (это проверяет и сама БД).
PRINTER_SETTINGS_TABLE = """
CREATE TABLE IF NOT EXISTS printer_settings (
    id                 INTEGER PRIMARY KEY CHECK (id = 1),
    price_per_page     INTEGER NOT NULL,
    manual_work_price  INTEGER NOT NULL DEFAULT 0 CHECK (manual_work_price IN (0, 1)),
    manual_sheet_price INTEGER NOT NULL DEFAULT 0 CHECK (manual_sheet_price IN (0, 1)),
    CHECK (NOT (manual_work_price = 1 AND manual_sheet_price = 1))
);
"""

# Раздел «Список покупок».
# shopping_products: справочник товаров (название хранится один раз; name_key -
#   название без регистра и лишних пробелов, по нему ищем дубликаты). В min_price /
#   max_price лежат минимальная и максимальная известные цены товара.
# shopping_items: сам список. bought_at - когда товар отметили купленным;
#   price - цена в чеке за ВСЁ количество (NULL = не указана); quantity - сколько штук
#   нужно купить (может быть дробным: 1,5 кг); note - подпись к количеству/пометка
#   («2 шт», «3 кг»); is_archived = 1 - покупка завершена, товар убран из списка,
#   но остаётся в базе для «Чеков».
# shopping_prices: история цен товара (по записи на каждую указанную цену). Цена здесь
#   всегда за ОДНУ единицу товара: цена в чеке / количество.
# shopping_cards: карты магазинов (картинка со штрихкодом хранится как file_id Telegram).
SHOPPING_TABLES = """
CREATE TABLE IF NOT EXISTS shopping_products (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    name_key   TEXT NOT NULL UNIQUE,
    min_price  TEXT,
    max_price  TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shopping_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id  INTEGER NOT NULL REFERENCES shopping_products(id) ON DELETE CASCADE,
    added_at    TEXT NOT NULL,
    bought_at   TEXT,
    price       TEXT,
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    -- Подпись к количеству или пометка к позиции («2 шт», «3 кг»); название товара остаётся чистым.
    note        TEXT,
    -- Количество (Decimal текстом); price в чеке - цена за всё это количество.
    quantity    TEXT NOT NULL DEFAULT '1'
);

CREATE TABLE IF NOT EXISTS shopping_prices (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES shopping_products(id) ON DELETE CASCADE,
    item_id    INTEGER REFERENCES shopping_items(id) ON DELETE SET NULL,
    price      TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shopping_cards (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    file_id    TEXT NOT NULL,
    file_type  TEXT NOT NULL DEFAULT 'photo' CHECK (file_type IN ('photo', 'document')),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_shopping_items_archive ON shopping_items(is_archived, bought_at);
CREATE INDEX IF NOT EXISTS idx_shopping_prices_product ON shopping_prices(product_id, id);
"""

SCHEMA = BASE_TABLES + TRANSACTIONS_TABLE + PRINTER_SETTINGS_TABLE + SHOPPING_TABLES


class Database:
    """Одно общее подключение к БД на всё время работы бота.

    Чтение: await people.get_all(db.conn)
    Запись: async with db.transaction() as conn: ...
            Все изменения внутри блока применяются вместе (или откатываются,
            если внутри случилась ошибка).
    """

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._write_lock = asyncio.Lock()

    @classmethod
    async def connect(
        cls, path: Path, default_price_per_page: Decimal | int = 4
    ) -> "Database":
        """default_price_per_page - цена за лист для новой базы (потом её можно
        изменить в «Принтер» -> «Настройки»; на уже созданную базу не влияет)."""
        conn = await aiosqlite.connect(path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA foreign_keys = ON")

        db = cls(conn)
        await db._init_schema(default_price_per_page)
        return db

    @property
    def conn(self) -> aiosqlite.Connection:
        return self._conn

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        # Блокировка нужна, потому что подключение общее: без неё две
        # одновременные операции могли бы смешать свои изменения.
        async with self._write_lock:
            try:
                yield self._conn
            except BaseException:
                # BaseException, а не Exception: если задачу отменили
                # посреди транзакции, недописанные изменения всё равно
                # нужно откатить.
                await self._conn.rollback()
                raise
            else:
                await self._conn.commit()

    async def close(self) -> None:
        await self._conn.close()

    async def backup_to(self, path: Path) -> None:
        """Сохраняет согласованную копию всей базы в новый файл path.

        Используется VACUUM INTO: копия целостная даже если в этот момент
        идёт работа с базой, а файл получается компактным. Файла path ещё не
        должно существовать.
        """
        quoted = str(path).replace("'", "''")
        async with self._write_lock:  # пока копируем, записи в базу ждут
            await self._conn.commit()  # VACUUM нельзя выполнять внутри транзакции
            await self._conn.execute(f"VACUUM INTO '{quoted}'")

    async def _init_schema(self, default_price_per_page: Decimal | int) -> None:
        await self._conn.executescript(SCHEMA)
        await self._drop_legacy_work_name_column()
        await self._rebuild_transactions_if_outdated()
        await self._add_missing_columns()
        await self._migrate_printer_money_to_cents()
        await self._conn.execute(
            "INSERT OR IGNORE INTO printer_settings (id, price_per_page) VALUES (1, ?)",
            (to_cents(default_price_per_page),),
        )
        await self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_transactions_created_at "
            "ON transactions(created_at)"
        )
        await self._conn.commit()

    async def _migrate_printer_money_to_cents(self) -> None:
        """Миграция (PRAGMA user_version 0 -> 1): деньги «Принтера» были целыми
        рублями, теперь это целые копейки (чтобы можно было вводить копейки).

        Все старые суммы умножаются на 100 один раз; номер версии схемы запоминается
        в самой базе, поэтому повторный запуск ничего не меняет. В новой (пустой)
        базе умножать нечего, версия просто выставляется.
        """
        cursor = await self._conn.execute("PRAGMA user_version")
        row = await cursor.fetchone()
        if row[0] >= 1:
            return
        await self._conn.execute("UPDATE people SET received = received * 100, debt = debt * 100")
        await self._conn.execute(
            "UPDATE works SET price = price * 100, paid_amount = paid_amount * 100"
        )
        await self._conn.execute("UPDATE expenses SET amount = amount * 100")
        await self._conn.execute("UPDATE printer_settings SET price_per_page = price_per_page * 100")
        await self._conn.execute("PRAGMA user_version = 1")
        await self._conn.commit()
        logger.info("Миграция: суммы «Принтера» переведены в копейки.")

    async def _drop_legacy_work_name_column(self) -> None:
        """Миграция: раньше в works хранилась колонка name («#Имя Название
        Не оплачена ...»), которая дублировала данные. Теперь её нет."""
        cursor = await self._conn.execute("PRAGMA table_info(works)")
        columns = {row["name"] for row in await cursor.fetchall()}

        if "name" in columns:
            await self._conn.execute("ALTER TABLE works DROP COLUMN name")
            await self._conn.commit()
            logger.info("Миграция: из таблицы works удалена колонка name.")

    async def _rebuild_transactions_if_outdated(self) -> None:
        """Миграция таблицы transactions до актуального вида.

        Что менялось с первой версии раздела «Финансы»:
        * способ оплаты 'unspecified' (автозаписи из «Принтера»);
        * сумма стала текстом (Decimal), чтобы можно было вводить копейки.
        SQLite не умеет менять такие ограничения на месте, поэтому таблицу
        пересоздаём, сохранив все записи. Делается по рекомендованной SQLite
        схеме: при выключенных внешних ключах (на transactions ссылаются работы).
        """
        cursor = await self._conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'transactions'"
        )
        row = await cursor.fetchone()
        if row is None:
            return

        cursor = await self._conn.execute("PRAGMA table_info(transactions)")
        columns = {r["name"]: (r["type"] or "").upper() for r in await cursor.fetchall()}
        if "unspecified" in row["sql"] and columns.get("amount") == "TEXT":
            return

        try:
            await self._conn.executescript(
                f"""
                PRAGMA foreign_keys = OFF;
                BEGIN;
                {_transactions_ddl("transactions_new")}
                INSERT INTO transactions_new
                    (id, kind, method, category, custom_title, amount, created_at)
                SELECT id, kind, method, category, custom_title,
                       CAST(amount AS TEXT), created_at
                FROM transactions;
                DROP TABLE transactions;
                ALTER TABLE transactions_new RENAME TO transactions;
                COMMIT;
                PRAGMA foreign_keys = ON;
                """
            )
        except BaseException:
            await self._conn.rollback()
            await self._conn.execute("PRAGMA foreign_keys = ON")
            raise
        logger.info("Миграция: таблица transactions обновлена (способ 'unspecified', сумма-текст).")

    async def _add_missing_columns(self) -> None:
        """Миграция: колонки, появившиеся позже первой версии таблиц.

        * works.paid_transaction_id / paid_amount - данные об оплате (отмена оплаты);
        * works.telegram_file_id - file_id PDF в Telegram;
        * expenses.transaction_id - парная запись расхода в «Финансах»;
        * shopping_items.note - подпись к количеству или пометка к позиции списка покупок;
        * shopping_items.quantity - количество товара (цена в чеке указывается за всё количество).
        """
        new_columns: dict[str, dict[str, str]] = {
            "works": {
                "paid_transaction_id": (
                    "INTEGER REFERENCES transactions(id) ON DELETE SET NULL"
                ),
                "paid_amount": "INTEGER",
                "telegram_file_id": "TEXT",
            },
            "expenses": {
                "transaction_id": (
                    "INTEGER REFERENCES transactions(id) ON DELETE CASCADE"
                ),
            },
            "shopping_items": {
                "note": "TEXT",
                "quantity": "TEXT NOT NULL DEFAULT '1'",
            },
        }
        added: set[tuple[str, str]] = set()
        for table, columns_to_add in new_columns.items():
            cursor = await self._conn.execute(f"PRAGMA table_info({table})")
            existing = {row["name"] for row in await cursor.fetchall()}
            for name, definition in columns_to_add.items():
                if name not in existing:
                    await self._conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} {definition}"
                    )
                    added.add((table, name))
                    logger.info("Миграция: в %s добавлена колонка %s.", table, name)
        await self._conn.commit()

        if ("expenses", "transaction_id") in added:
            await self._link_legacy_expenses()

    async def _link_legacy_expenses(self) -> None:
        """Связывает старые расходы принтера с их записями в «Финансах».

        Раньше связи не было, поэтому парную запись ищем по описанию, сумме и
        времени (категория «Принтер», расход). Одна запись «Финансов» достаётся
        только одному расходу. Если пару не нашли (запись в «Финансах» уже
        удалили), расход остаётся без связи.
        """
        cursor = await self._conn.execute(
            "SELECT id, description, amount, created_at FROM expenses "
            "WHERE transaction_id IS NULL ORDER BY id"
        )
        linked = 0
        for expense in await cursor.fetchall():
            found = await self._conn.execute(
                """
                SELECT t.id FROM transactions AS t
                WHERE t.kind = 'expense' AND t.category = 'printer'
                  AND t.custom_title = ? AND t.amount = ? AND t.created_at = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM expenses AS e WHERE e.transaction_id = t.id
                  )
                ORDER BY t.id LIMIT 1
                """,
                (expense["description"], str(expense["amount"]), expense["created_at"]),
            )
            row = await found.fetchone()
            if row is not None:
                await self._conn.execute(
                    "UPDATE expenses SET transaction_id = ? WHERE id = ?",
                    (row["id"], expense["id"]),
                )
                linked += 1
        await self._conn.commit()
        logger.info("Миграция: расходов принтера связано с «Финансами»: %d.", linked)
