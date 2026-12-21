# Должен быть первым импортом: экономит ~100 МБ ОЗУ (см. utils/lean_aiogram.py).
from utils import lean_aiogram

import asyncio
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import MenuButtonWebApp, WebAppInfo

from config import BASE_DIR, load_settings
from database import Database
from middlewares.access import AdminOnlyMiddleware
from services.backup import create_daily_backup
from utils.memory import release_memory
from mobile_api import create_app
import uvicorn
import welcome

logger = logging.getLogger(__name__)


def setup_logging() -> None:
    """Пишет лог в bot.log (рядом с проектом/exe) и в консоль, если она есть.

    Без файла в режиме «без окна» (pythonw / exe --noconsole) ошибок
    не было бы видно вообще.
    """
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            BASE_DIR / "bot.log",
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
    ]
    if sys.stderr is not None:  # при запуске без окна консоли нет
        handlers.append(logging.StreamHandler())

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=handlers,
    )


async def main() -> None:
    setup_logging()
    logger.info("Экономия памяти aiogram: %s", lean_aiogram.STATUS)

    settings = load_settings()
    settings.storage_dir.mkdir(parents=True, exist_ok=True)

    db = await Database.connect(
        settings.db_path, default_price_per_page=settings.price_per_page
    )

    # Резервная копия базы при каждом запуске (одна на день, хранится несколько дней).
    # Сбой копирования не должен мешать работе бота: только пишем в лог.
    try:
        backup = await create_daily_backup(db, settings.backups_dir, settings.backups_keep)
        logger.info("Резервная копия базы: %s", backup)
    except Exception:
        logger.exception("Не удалось создать резервную копию базы")

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    # Всё, что передано в Dispatcher(...), становится доступно хендлерам
    # как аргумент с тем же именем: async def handler(message, settings: Settings)
    dp = Dispatcher(db=db, settings=settings)
    dp.update.outer_middleware(AdminOnlyMiddleware(settings.admin_id))
    # В чате у бота нет ни кнопок, ни меню: только приветствие. Всё остальное - Mini App.
    dp.include_router(welcome.router)

    # Кнопка «Открыть» рядом с полем ввода запускает Mini App.
    if settings.miniapp_url:
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Открыть", web_app=WebAppInfo(url=settings.miniapp_url)
                )
            )
        except Exception:
            logger.exception("Не удалось установить кнопку Mini App")
    else:
        logger.warning(
            "MINIAPP_URL не задан: кнопку Mini App нужно настроить в @BotFather "
            "(Bot Settings -> Menu Button)."
        )

    release_memory()  # отдать ОС память, занятую при запуске
    logger.info("Бот запущен.")
    # The host provides the single public port through SERVER_PORT. The API shares
    # this process and the existing Database connection with Telegram handlers.
    port = int(os.getenv("SERVER_PORT", "8000"))
    api_config = uvicorn.Config(
        create_app(db, settings), host="0.0.0.0", port=port, log_level="warning"
    )
    api_server = uvicorn.Server(api_config)
    api_task = asyncio.create_task(api_server.serve(), name="mobile-api")
    try:
        await dp.start_polling(bot)
    finally:
        api_server.should_exit = True
        await api_task
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Бот остановлен.")
    except Exception:
        # Например, неверный токен или нет ADMIN_ID в .env: без этого
        # при запуске без окна причина осталась бы неизвестной.
        logger.exception("Бот аварийно завершился.")
        raise
