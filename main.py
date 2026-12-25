# Должен быть первым импортом: экономит ~100 МБ ОЗУ (см. utils/lean_aiogram.py).
from utils import lean_aiogram  # isort: skip

import asyncio
import logging
import os
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import ErrorEvent, MenuButtonWebApp, WebAppInfo

import welcome
from config import BASE_DIR, Settings, load_settings
from database import Database
from middlewares.access import AdminOnlyMiddleware
from mobile_api import create_app
from services.backup import create_daily_backup
from services.notify import notify_error, notify_shutdown
from services.summary import summary_loop
from utils.memory import release_memory
from utils.timezone import apply_timezone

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


async def on_handler_error(event: ErrorEvent, bot: Bot, settings: Settings) -> bool:
    """Ошибка внутри обработчика сообщения: пишем в лог и сообщаем разработчику.

    Возвращаем True - ошибка считается обработанной, polling продолжает работать.
    """
    logger.error(
        "Ошибка при обработке обновления", exc_info=(
            type(event.exception), event.exception, event.exception.__traceback__
        )
    )
    await notify_error(bot, settings, "Ошибка при обработке сообщения", event.exception)
    return True


def _watch_api_task(task: asyncio.Task, bot: Bot, settings: Settings) -> None:
    """Если веб-сервер Mini App упал, пока бот работает, сообщаем разработчику."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is None:
        return
    logger.error(
        "Веб-сервер Mini App остановился с ошибкой",
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    asyncio.get_running_loop().create_task(
        notify_error(bot, settings, "Mini App (веб-сервер) упал", exc)
    )


async def run(bot: Bot, settings: Settings) -> None:
    """Основная работа бота: база, резервная копия, Mini App и polling."""
    logger.info("Экономия памяти aiogram: %s", lean_aiogram.STATUS)
    logger.info("Часовой пояс: %s, сейчас %s", settings.timezone,
                datetime.now().strftime("%d.%m.%Y %H:%M:%S"))

    settings.storage_dir.mkdir(parents=True, exist_ok=True)

    db = await Database.connect(
        settings.db_path, default_price_per_page=settings.price_per_page
    )

    # Резервная копия базы при каждом запуске (одна на день, хранится несколько дней).
    # Сбой копирования не должен мешать работе бота: только пишем в лог
    # и сообщаем разработчику.
    try:
        backup = await create_daily_backup(db, settings.backups_dir, settings.backups_keep)
        logger.info("Резервная копия базы: %s", backup)
    except Exception as exc:
        logger.exception("Не удалось создать резервную копию базы")
        await notify_error(bot, settings, "Не удалось создать резервную копию базы", exc)

    # Всё, что передано в Dispatcher(...), становится доступно хендлерам
    # как аргумент с тем же именем: async def handler(message, settings: Settings)
    dp = Dispatcher(db=db, settings=settings)
    dp.update.outer_middleware(AdminOnlyMiddleware(settings.admin_id))
    dp.errors.register(on_handler_error)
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
        except Exception as exc:
            logger.exception("Не удалось установить кнопку Mini App")
            await notify_error(bot, settings, "Не удалось установить кнопку Mini App", exc)
    else:
        logger.warning(
            "MINIAPP_URL не задан: кнопку Mini App нужно настроить в @BotFather "
            "(Bot Settings -> Menu Button)."
        )

    if settings.developer_id is None:
        logger.warning(
            "DEVELOPER_ID не задан: сообщения об ошибках и завершении работы "
            "в Telegram отправляться не будут."
        )

    # Приветствие - только при самом первом запуске (дальше - по команде /start).
    await welcome.send_first_launch_welcome(bot, settings)

    release_memory()  # отдать ОС память, занятую при запуске
    logger.info("Бот запущен.")
    # The host provides the single public port through SERVER_PORT. The API shares
    # this process and the existing Database connection with Telegram handlers.
    port = int(os.getenv("SERVER_PORT", "8000"))
    api_config = uvicorn.Config(
        create_app(db, settings, bot), host="0.0.0.0", port=port, log_level="warning"
    )
    api_server = uvicorn.Server(api_config)
    api_task = asyncio.create_task(api_server.serve(), name="mobile-api")
    api_task.add_done_callback(lambda t: _watch_api_task(t, bot, settings))
    # Сводки: утренняя (одно сообщение, которое редактируется) и вечерняя (новое
    # сообщение каждый день) — в назначенное время, решения пишутся в лог.
    summary_task = asyncio.create_task(
        summary_loop(bot, db, settings), name="summaries"
    )
    try:
        await dp.start_polling(bot)
    finally:
        api_server.should_exit = True
        summary_task.cancel()
        try:
            await summary_task
        except (asyncio.CancelledError, Exception):
            pass
        try:
            await api_task
        except Exception:
            pass  # причина уже записана и отправлена в _watch_api_task
        await db.close()


async def main() -> None:
    setup_logging()

    settings = load_settings()
    # Часовой пояс — до любых datetime.now(): иначе «08:00» считается по поясу сервера.
    apply_timezone(settings.timezone)
    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    # Сообщение о завершении уходит разработчику в любом случае: и при
    # нормальной остановке (Ctrl+C, SIGTERM), и при аварии (тогда с traceback).
    reason = "бот остановлен"
    crash: Exception | None = None
    try:
        await run(bot, settings)
    except asyncio.CancelledError:
        reason = "остановка по сигналу или Ctrl+C"
        raise
    except Exception as exc:
        reason = "аварийное завершение"
        crash = exc
        raise
    finally:
        try:
            await notify_shutdown(bot, settings, reason, crash)
        finally:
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
