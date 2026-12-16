"""Подключение к SQLite и создание таблиц."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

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
    paid_amount INTEGER
);

CREATE TABLE IF NOT EXISTS expenses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    description TEXT    NOT NULL,
    amount      INTEGER NOT NULL,
    created_at  TEXT    NOT NULL
);
"""

# Результаты трейдинга: запись за день, в ней четыре числа (утренняя, дневная
# и вечерняя торговые сессии, самостоятельная торговля). Числа хранятся
# текстом (Decimal), чтобы не терять точность при сложении дробных значений.
TRADING_TABLE = """
CREATE TABLE IF NOT EXISTS trading_results (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date TEXT NOT NULL,
    morning    TEXT NOT NULL DEFAULT '0',
    afternoon  TEXT NOT NULL DEFAULT '0',
    evening    TEXT NOT NULL DEFAULT '0',
    own        TEXT NOT NULL DEFAULT '0'
);
"""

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

SCHEMA = BASE_TABLES + TRANSACTIONS_TABLE + TRADING_TABLE + PRINTER_SETTINGS_TABLE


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
    async def connect(cls, path: Path, default_price_per_page: int = 4) -> "Database":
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

    async def _init_schema(self, default_price_per_page: int) -> None:
        await self._conn.executescript(SCHEMA)
        await self._drop_legacy_work_name_column()
        await self._rebuild_transactions_if_outdated()
        await self._add_work_payment_link_column()
        await self._split_trading_result_into_sessions()
        await self._conn.execute(
            "INSERT OR IGNORE INTO printer_settings (id, price_per_page) VALUES (1, ?)",
            (default_price_per_page,),
        )
        await self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_transactions_created_at "
            "ON transactions(created_at)"
        )
        await self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_trading_results_date "
            "ON trading_results(trade_date)"
        )
        await self._conn.commit()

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

    async def _add_work_payment_link_column(self) -> None:
        """Миграция: у works появились данные об оплате (ссылка на доход в
        «Финансах» и сумма, которую отдал клиент); они нужны для отмены оплаты."""
        cursor = await self._conn.execute("PRAGMA table_info(works)")
        columns = {row["name"] for row in await cursor.fetchall()}

        new_columns = {
            "paid_transaction_id": (
                "INTEGER REFERENCES transactions(id) ON DELETE SET NULL"
            ),
            "paid_amount": "INTEGER",
        }
        for name, definition in new_columns.items():
            if name not in columns:
                await self._conn.execute(f"ALTER TABLE works ADD COLUMN {name} {definition}")
                logger.info("Миграция: в works добавлена колонка %s.", name)
        await self._conn.commit()

    async def _split_trading_result_into_sessions(self) -> None:
        """Миграция: раньше в trading_results было одно число (колонка result),
        теперь четыре (утренняя, дневная, вечерняя ТС и самостоятельная торговля).

        Старое число нельзя разнести по сессиям (неизвестно, какая из них была
        какой), поэтому оно переносится в «самостоятельную торговлю»: итог каждого
        дня остаётся прежним, а при желании запись можно поправить через
        «Редактировать запись»."""
        cursor = await self._conn.execute("PRAGMA table_info(trading_results)")
        columns = {row["name"] for row in await cursor.fetchall()}
        if "result" not in columns:
            return

        try:
            # DDL в SQLite транзакционный: либо выполнится всё, либо ничего.
            await self._conn.executescript(
                """
                BEGIN;
                ALTER TABLE trading_results ADD COLUMN morning   TEXT NOT NULL DEFAULT '0';
                ALTER TABLE trading_results ADD COLUMN afternoon TEXT NOT NULL DEFAULT '0';
                ALTER TABLE trading_results ADD COLUMN evening   TEXT NOT NULL DEFAULT '0';
                ALTER TABLE trading_results ADD COLUMN own       TEXT NOT NULL DEFAULT '0';
                UPDATE trading_results SET own = result;
                ALTER TABLE trading_results DROP COLUMN result;
                COMMIT;
                """
            )
        except BaseException:
            await self._conn.rollback()
            raise
        logger.info("Миграция: результаты трейдинга разбиты на ТС и самостоятельную торговлю.")
