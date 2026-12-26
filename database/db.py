"""Подключение к SQLite и создание таблиц."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

import aiosqlite

from database.money import to_cents

# Версия схемы лежит в самой базе (PRAGMA user_version). Базу создаёт бот при первом
# запуске. Меняете схему - поднимите номер и либо пересоздайте файл storage/database.db,
# либо добавьте миграцию в MIGRATIONS (ключ - версия, С КОТОРОЙ она обновляет базу).
SCHEMA_VERSION = 19

# Миграции: версия N -> N + 1. Выполняются при запуске по цепочке, пока база не
# дойдёт до SCHEMA_VERSION, поэтому данные существующей базы сохраняются.
MIGRATIONS: dict[int, str] = {
    # v2: примечание к цене покупки («от 3-х штук») в истории цен.
    1: "ALTER TABLE shopping_prices ADD COLUMN note TEXT",
    # v3: раздел задач.
    2: """CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL CHECK (length(trim(title)) > 0),
        description TEXT NOT NULL DEFAULT '',
        due_date TEXT,
        priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low','normal','high')),
        category TEXT NOT NULL DEFAULT 'personal' CHECK (category IN ('study','personal')),
        is_done INTEGER NOT NULL DEFAULT 0 CHECK (is_done IN (0,1)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    # v4: рецепты и составные данные рецепта.
    3: """CREATE TABLE IF NOT EXISTS recipes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL CHECK(length(trim(name)) > 0),
        category TEXT NOT NULL DEFAULT 'Основные',
        minutes INTEGER NOT NULL DEFAULT 30 CHECK(minutes > 0),
        servings INTEGER NOT NULL DEFAULT 2 CHECK(servings > 0),
        description TEXT NOT NULL DEFAULT '',
        ingredients_json TEXT NOT NULL DEFAULT '[]',
        steps_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    # v5: опциональное фото рецепта из формы редактирования.
    4: "ALTER TABLE recipes ADD COLUMN photo_data TEXT",
    # v6: songs for the guitar section.
    5: """CREATE TABLE IF NOT EXISTS guitar_songs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL CHECK(length(trim(title)) > 0),
        artist TEXT NOT NULL DEFAULT '',
        chords_json TEXT NOT NULL DEFAULT '[]',
        lyrics TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        capo INTEGER NOT NULL DEFAULT 0 CHECK(capo BETWEEN 0 AND 12),
        transpose INTEGER NOT NULL DEFAULT 0 CHECK(transpose BETWEEN -24 AND 24),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    # v7: привычки и отметки выполнения.
    6: """CREATE TABLE IF NOT EXISTS habits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL CHECK(length(trim(name)) > 0),
        emoji TEXT NOT NULL DEFAULT '✨',
        days_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        checks_json TEXT NOT NULL DEFAULT '{}'
    )""",
    # v8: привычки с фиксацией длительности.
    7: "ALTER TABLE habits ADD COLUMN result_mode TEXT NOT NULL DEFAULT 'check'",
    # v9: минимальная длительность для полного выполнения.
    8: "ALTER TABLE habits ADD COLUMN min_minutes INTEGER NOT NULL DEFAULT 30",
    # v10: persistent training plans and completed session history.
    9: "SELECT 1",  # v10 tables are created by SCHEMA below after migrations.
    # v11: managed habit linked to the union of active training plan days.
    10: "ALTER TABLE habits ADD COLUMN system_key TEXT",
    # v12: свои категории финансов и настройки утренней сводки.
    11: "SELECT 1",  # v12 tables are created by SCHEMA below after migrations.
    # v13: своё время утренней сводки для каждого дня недели.
    12: "ALTER TABLE notify_settings ADD COLUMN times_json TEXT NOT NULL DEFAULT '{}'",
    # v14: балансы средств (наличные, карта, вклады).
    13: "SELECT 1",  # v14 tables are created by SCHEMA below after migrations.
    # v15: защита сумм финансов PIN-кодом (таблица finance_crypto).
    14: "SELECT 1",  # v15 tables are created by SCHEMA below after migrations.
    # v16: вечерняя сводка (таблица evening_summary).
    15: "SELECT 1",  # v16 tables are created by SCHEMA below after migrations.
    # v17: расписание вечернего отчёта по дням и движения денег (переводы, вклады).
    16: "ALTER TABLE evening_summary ADD COLUMN times_json TEXT",
    # v18: город для прогноза погоды в утренней сводке; таблица app_state (служебные даты).
    17: "ALTER TABLE notify_settings ADD COLUMN weather_city TEXT NOT NULL DEFAULT ''",
    # v19: координаты выбранного места для погоды («Грязи» бывает несколько).
    18: "ALTER TABLE notify_settings ADD COLUMN weather_coords TEXT NOT NULL DEFAULT ''",
}

# ----------------------------------------------------------------------------------
# Правила хранения данных (общие для всех таблиц)
#   * Деньги - ЦЕЛЫЕ КОПЕЙКИ (INTEGER): 1250 = 12,50 руб. Так SUM/MIN/MAX в SQL точные.
#     Перевод в рубли и обратно - только в database/money.py.
#   * Дата и время - TEXT в формате ISO 'ГГГГ-ММ-ДДTЧЧ:ММ:СС' (местное время бота,
#     без часового пояса), например '2025-03-01T14:30:00'. Формат проверяет CHECK.
#   * Флаги - INTEGER 0/1.
# ----------------------------------------------------------------------------------

# Шаблон проверки даты-времени для CHECK.
_DT = "'????-??-??T??:??:??'"

# Раздел «Принтер»: клиенты, работы, настройки. Расходы принтера лежат в transactions.
PRINTER_TABLES = f"""
-- Клиенты принтера.
-- received: сколько клиент заплатил за всё время (копейки).
-- debt: текущий долг (копейки) = стоимость неоплаченных работ + долг за уже удалённые
--       работы - предоплата. ОТРИЦАТЕЛЬНЫЙ долг = клиент заплатил вперёд (предоплата).
CREATE TABLE IF NOT EXISTS people (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT    NOT NULL CHECK (length(trim(name)) > 0),
    received INTEGER NOT NULL DEFAULT 0,
    debt     INTEGER NOT NULL DEFAULT 0
);

-- Работы (напечатать PDF). Удалить клиента, у которого есть работы, нельзя.
-- file_path: путь к PDF относительно папки бота ('storage/<uuid>.pdf'); '' - локального
--            файла нет (тогда обязателен telegram_file_id).
-- is_paid / paid_amount: оплачена ли работа и сколько денег РЕАЛЬНО принято при оплате
--            (может быть больше или меньше price: разницу берёт на себя предоплата).
--            Пока не оплачена - paid_amount = 0.
-- paid_transaction_id: доход в transactions, созданный при оплате (нужен для «Отменить
--            оплату»). NULL, если денег не принималось (закрыто предоплатой).
CREATE TABLE IF NOT EXISTS works (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    title               TEXT    NOT NULL CHECK (length(trim(title)) > 0),
    person_id           INTEGER NOT NULL REFERENCES people(id),
    file_path           TEXT    NOT NULL DEFAULT '',
    telegram_file_id    TEXT,
    pages               INTEGER NOT NULL CHECK (pages > 0),
    price               INTEGER NOT NULL CHECK (price >= 0),
    is_printed          INTEGER NOT NULL DEFAULT 0 CHECK (is_printed IN (0, 1)),
    is_paid             INTEGER NOT NULL DEFAULT 0 CHECK (is_paid IN (0, 1)),
    paid_amount         INTEGER NOT NULL DEFAULT 0 CHECK (paid_amount >= 0),
    paid_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    created_at          TEXT    NOT NULL CHECK (created_at GLOB {_DT}),
    CHECK (file_path <> '' OR telegram_file_id IS NOT NULL),
    CHECK (is_paid = 1 OR (paid_amount = 0 AND paid_transaction_id IS NULL))
);

-- Настройки принтера: всегда ровно одна строка (id = 1).
-- price_per_page: цена за лист (копейки).
-- manual_work_price / manual_sheet_price: режим цены новой работы. Оба 0 - авто
--   (страницы x цена за лист); включён может быть только один.
CREATE TABLE IF NOT EXISTS printer_settings (
    id                 INTEGER PRIMARY KEY CHECK (id = 1),
    price_per_page     INTEGER NOT NULL CHECK (price_per_page > 0),
    manual_work_price  INTEGER NOT NULL DEFAULT 0 CHECK (manual_work_price IN (0, 1)),
    manual_sheet_price INTEGER NOT NULL DEFAULT 0 CHECK (manual_sheet_price IN (0, 1)),
    CHECK (NOT (manual_work_price = 1 AND manual_sheet_price = 1))
);

CREATE INDEX IF NOT EXISTS idx_works_person ON works(person_id);
CREATE INDEX IF NOT EXISTS idx_works_is_paid ON works(is_paid);
CREATE INDEX IF NOT EXISTS idx_works_is_printed ON works(is_printed);
"""

# Раздел «Финансы» - единый журнал личных доходов и расходов. Всё, что происходит в
# «Принтере» с деньгами, тоже записывается сюда:
#   * оплата работы  -> доход, категория 'printer' (works.paid_transaction_id);
#   * расход принтера -> расход, категория 'printer'.
# printer_expenses - ПРЕДСТАВЛЕНИЕ (не таблица): расходы принтера = записи журнала с
#   kind = 'expense' и category = 'printer'. Отдельной копии данных нет, поэтому
#   расходы принтера и финансы не могут разойтись. Записывать нужно в transactions.
FINANCE_TABLES = f"""
-- category: 'store' магазины, 'flat' квартира, 'subscriptions' подписки (расходы);
--   'scholarship' стипендия, 'pension' пенсия (доходы); 'ozon_dad', 'ozon_mom' (и то,
--   и другое); 'printer' принтер; 'other' - своя категория, название в custom_title.
-- method: 'cash' наличные или 'cashless' безнал (карта, переводы).
-- custom_title: название для 'other' (обязательно); у 'printer' - описание расхода
--   или «<работа> — <клиент>» для дохода; у остальных категорий NULL.
CREATE TABLE IF NOT EXISTS transactions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT    NOT NULL CHECK (kind IN ('expense', 'income')),
    method       TEXT    NOT NULL CHECK (method IN ('cash', 'cashless')),
    category     TEXT    NOT NULL CHECK (category IN (
                     'store', 'flat', 'subscriptions', 'scholarship', 'pension',
                     'ozon_dad', 'ozon_mom', 'printer', 'other')),
    custom_title TEXT,
    amount       INTEGER NOT NULL CHECK (amount > 0),
    created_at   TEXT    NOT NULL CHECK (created_at GLOB {_DT}),
    CHECK (category <> 'other' OR length(trim(COALESCE(custom_title, ''))) > 0)
);

CREATE INDEX IF NOT EXISTS idx_transactions_created_at ON transactions(created_at);
CREATE INDEX IF NOT EXISTS idx_transactions_kind_category ON transactions(kind, category);

CREATE VIEW IF NOT EXISTS printer_expenses AS
SELECT id,
       COALESCE(custom_title, 'Без названия') AS description,
       amount,
       created_at
FROM transactions
WHERE kind = 'expense' AND category = 'printer';
"""

# Раздел «Список покупок».
# shopping_products - справочник товаров: название хранится один раз.
# shopping_items    - позиции списка (и завершённых покупок = чеков).
# shopping_prices   - история цен товара (цена за ОДНУ единицу).
# shopping_cards    - карты магазинов.
# shopping_products_view - товар + минимальная/максимальная цена из истории цен
#   (считается на лету, хранить её отдельно не нужно).
SHOPPING_TABLES = f"""
-- name: как показывать; name_key: то же без регистра и лишних пробелов (по нему ищутся
--   дубликаты): name_key = нижний регистр (casefold) от name, пробелы схлопнуты.
CREATE TABLE IF NOT EXISTS shopping_products (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL CHECK (length(trim(name)) > 0),
    name_key   TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL CHECK (created_at GLOB {_DT})
);

-- Пока is_archived = 0 - товар в текущем списке (на каждый товар не больше одной такой
-- позиции). Отметили купленным - заполняется bought_at. «Завершить покупку» ставит
-- is_archived = 1: позиция уходит из списка и остаётся как строка чека за день bought_at.
-- quantity: сколько купить (десятичное число текстом, можно 1.5); note: подпись («2 шт»);
-- price: цена в чеке за ВСЁ количество (копейки), NULL - цена не указана.
CREATE TABLE IF NOT EXISTS shopping_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id  INTEGER NOT NULL REFERENCES shopping_products(id) ON DELETE CASCADE,
    added_at    TEXT    NOT NULL CHECK (added_at GLOB {_DT}),
    bought_at   TEXT    CHECK (bought_at IS NULL OR bought_at GLOB {_DT}),
    price       INTEGER CHECK (price IS NULL OR price >= 0),
    quantity    TEXT    NOT NULL DEFAULT '1' CHECK (CAST(quantity AS REAL) > 0),
    note        TEXT,
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    CHECK (is_archived = 0 OR bought_at IS NOT NULL),
    CHECK (price IS NULL OR bought_at IS NOT NULL)
);

-- price здесь - цена за ОДНУ единицу (цена в чеке / количество), копейки.
-- item_id - из какой позиции пришла цена (NULL, если позицию удалили).
-- note - примечание к цене («от 3-х штук»), показывается в истории цен; NULL - нет.
CREATE TABLE IF NOT EXISTS shopping_prices (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES shopping_products(id) ON DELETE CASCADE,
    item_id    INTEGER REFERENCES shopping_items(id) ON DELETE SET NULL,
    price      INTEGER NOT NULL CHECK (price >= 0),
    created_at TEXT    NOT NULL CHECK (created_at GLOB {_DT}),
    note       TEXT
);

-- Карта магазина: file_id картинки со штрихкодом в Telegram.
CREATE TABLE IF NOT EXISTS shopping_cards (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL CHECK (length(trim(name)) > 0),
    file_id    TEXT NOT NULL,
    file_type  TEXT NOT NULL DEFAULT 'photo' CHECK (file_type IN ('photo', 'document')),
    created_at TEXT NOT NULL CHECK (created_at GLOB {_DT})
);

CREATE INDEX IF NOT EXISTS idx_shopping_items_archive ON shopping_items(is_archived, bought_at);
CREATE INDEX IF NOT EXISTS idx_shopping_items_product ON shopping_items(product_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_shopping_items_one_active
    ON shopping_items(product_id) WHERE is_archived = 0;
CREATE INDEX IF NOT EXISTS idx_shopping_prices_product ON shopping_prices(product_id, id);
CREATE INDEX IF NOT EXISTS idx_shopping_prices_item ON shopping_prices(item_id);

CREATE VIEW IF NOT EXISTS shopping_products_view AS
SELECT p.id, p.name, p.name_key, p.created_at,
       (SELECT MIN(price) FROM shopping_prices WHERE product_id = p.id) AS min_price,
       (SELECT MAX(price) FROM shopping_prices WHERE product_id = p.id) AS max_price
FROM shopping_products AS p;
"""

TASKS_TABLES = """
-- Список задач для Mini App. Задачи принадлежат единственному администратору бота.
CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT    NOT NULL CHECK (length(trim(title)) > 0),
    description TEXT    NOT NULL DEFAULT '',
    due_date    TEXT,
    priority    TEXT    NOT NULL DEFAULT 'normal' CHECK (priority IN ('low','normal','high')),
    category    TEXT    NOT NULL DEFAULT 'personal' CHECK (category IN ('study','personal')),
    is_done     INTEGER NOT NULL DEFAULT 0 CHECK (is_done IN (0,1)),
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_due_date ON tasks(due_date, is_done);
CREATE INDEX IF NOT EXISTS idx_tasks_done ON tasks(is_done, updated_at);
"""

RECIPES_TABLES = """
CREATE TABLE IF NOT EXISTS recipes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    category TEXT NOT NULL DEFAULT 'Основные',
    minutes INTEGER NOT NULL DEFAULT 30 CHECK(minutes > 0),
    servings INTEGER NOT NULL DEFAULT 2 CHECK(servings > 0),
    description TEXT NOT NULL DEFAULT '',
    ingredients_json TEXT NOT NULL DEFAULT '[]',
    steps_json TEXT NOT NULL DEFAULT '[]',
    photo_data TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recipes_category ON recipes(category, name COLLATE NOCASE);
"""

GUITAR_TABLES = """
CREATE TABLE IF NOT EXISTS guitar_songs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
    artist TEXT NOT NULL DEFAULT '',
    chords_json TEXT NOT NULL DEFAULT '[]',
    lyrics TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    capo INTEGER NOT NULL DEFAULT 0 CHECK(capo BETWEEN 0 AND 12),
    transpose INTEGER NOT NULL DEFAULT 0 CHECK(transpose BETWEEN -24 AND 24),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_guitar_songs_title ON guitar_songs(title COLLATE NOCASE);
"""

TRAINING_TABLES = """
CREATE TABLE IF NOT EXISTS training_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    emoji TEXT NOT NULL DEFAULT '🏋️',
    days_json TEXT NOT NULL DEFAULT '[]',
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    exercises_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS training_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_name TEXT NOT NULL,
    emoji TEXT NOT NULL DEFAULT '🏋️',
    date TEXT NOT NULL,
    minutes INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_training_history_date ON training_history(date, id);
"""

HABITS_TABLES = """
CREATE TABLE IF NOT EXISTS habits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    emoji TEXT NOT NULL DEFAULT '✨',
    days_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    checks_json TEXT NOT NULL DEFAULT '{}',
    result_mode TEXT NOT NULL DEFAULT 'check',
    min_minutes INTEGER NOT NULL DEFAULT 30,
    system_key TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_habits_system_key ON habits(system_key) WHERE system_key IS NOT NULL;
"""

FINANCE_CATEGORY_TABLES = """
CREATE TABLE IF NOT EXISTS finance_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    emoji TEXT NOT NULL DEFAULT '🏷️',
    kind TEXT NOT NULL DEFAULT 'both' CHECK(kind IN ('expense','income','both')),
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_finance_categories_name ON finance_categories(name COLLATE NOCASE);
"""

EVENING_TABLES = """
-- Вечерняя сводка: одно время для всех дней, last_date — за какой день уже отправлена.
CREATE TABLE IF NOT EXISTS evening_summary (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
    time TEXT NOT NULL DEFAULT '23:00',
    last_date TEXT,
    times_json TEXT,
    updated_at TEXT NOT NULL DEFAULT ''
);
"""

NOTIFY_TABLES = """
CREATE TABLE IF NOT EXISTS notify_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
    time TEXT NOT NULL DEFAULT '08:00',
    days_json TEXT NOT NULL DEFAULT '[0,1,2,3,4,5,6]',
    times_json TEXT NOT NULL DEFAULT '{}',
    message_id INTEGER,
    message_date TEXT,
    weather_city TEXT NOT NULL DEFAULT '',
    weather_coords TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
-- Служебные значения (например, дата последнего переноса задач на новый день).
CREATE TABLE IF NOT EXISTS app_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""

MOVEMENT_TABLES = """
-- Движения денег между счетами: переводы (карта/наличные/вклад) и пополнения вкладов.
-- src/dst: 'cash', 'card', 'deposit:<id>'; src пустой у пополнения вклада.
-- amount — копейки или зашифрованное значение (enc:v1:...), поэтому без типа колонки.
CREATE TABLE IF NOT EXISTS finance_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('transfer', 'deposit')),
    src TEXT,
    dst TEXT NOT NULL,
    amount NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_finance_movements_created ON finance_movements(created_at);
"""

BALANCE_TABLES = """
CREATE TABLE IF NOT EXISTS finance_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK(kind IN ('cash','card','deposit')),
    name TEXT NOT NULL DEFAULT '',
    amount INTEGER NOT NULL DEFAULT 0 CHECK(amount >= 0),
    updated_at TEXT NOT NULL
);
"""

# Защита сумм финансов PIN-кодом (см. database/crypto.py). Строка одна (id=1).
# salt/iterations — параметры вывода ключа из PIN (PBKDF2-SHA512) в браузере;
# wrapped_key — ключ MK, зашифрованный ключом из PIN (без PIN бесполезен);
# verifier — известный текст, зашифрованный MK (проверка ключа).
# Пока строки нет — суммы хранятся открыто, как раньше.
FINANCE_CRYPTO_TABLES = """
CREATE TABLE IF NOT EXISTS finance_crypto (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    salt        TEXT NOT NULL,
    iterations  INTEGER NOT NULL CHECK (iterations > 0),
    wrapped_key TEXT NOT NULL,
    verifier    TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
"""

SCHEMA = FINANCE_TABLES + PRINTER_TABLES + SHOPPING_TABLES + TASKS_TABLES + RECIPES_TABLES + GUITAR_TABLES + TRAINING_TABLES + HABITS_TABLES + FINANCE_CATEGORY_TABLES + NOTIFY_TABLES + EVENING_TABLES + MOVEMENT_TABLES + BALANCE_TABLES + FINANCE_CRYPTO_TABLES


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
        try:
            await db._init_schema(default_price_per_page)
        except BaseException:
            await conn.close()
            raise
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

    async def vacuum(self) -> None:
        """Сжимает файл базы и затирает остатки старых данных в свободных страницах.

        Нужно после включения защиты сумм (чтобы открытые суммы не остались
        в старых страницах файла) и после её сброса."""
        async with self._write_lock:
            await self._conn.commit()
            await self._conn.execute("VACUUM")

    async def _init_schema(self, default_price_per_page: Decimal | int) -> None:
        cursor = await self._conn.execute("PRAGMA user_version")
        version = (await cursor.fetchone())[0]
        cursor = await self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'people'"
        )
        has_tables = await cursor.fetchone() is not None
        if has_tables:
            while version in MIGRATIONS and version < SCHEMA_VERSION:
                await self._conn.execute(MIGRATIONS[version])
                version += 1
                await self._conn.execute(f"PRAGMA user_version = {version}")
            await self._conn.commit()
        if has_tables and version != SCHEMA_VERSION:
            raise RuntimeError(
                f"База данных создана по другой схеме (версия {version}, "
                f"нужна {SCHEMA_VERSION}). Автоматической миграции нет: "
                "удалите файл базы, бот создаст новую."
            )

        await self._conn.executescript(SCHEMA)
        await self._conn.execute(
            "INSERT OR IGNORE INTO printer_settings (id, price_per_page) VALUES (1, ?)",
            (to_cents(default_price_per_page),),
        )
        await self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        await self._conn.commit()
