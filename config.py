"""Настройки приложения: читаются из переменных окружения (файл .env)."""

import os
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv

from services.numbers import parse_money

# Папка, где лежат .env, storage/ и лог. Обычный запуск: папка проекта.
# Собранный PyInstaller-ом exe: папка с самим exe (а не временная папка,
# в которую PyInstaller распаковывает программу и которую стирает при выходе).
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True, slots=True)
class Settings:
    bot_token: str
    admin_id: int
    developer_id: int | None
    developer_name: str
    miniapp_url: str
    price_per_page: Decimal
    base_dir: Path
    storage_dir: Path
    db_path: Path
    backups_dir: Path
    backups_keep: int
    timezone: str

    def resolve_path(self, relative_path: str) -> Path:
        """Превращает путь из БД (относительный) в абсолютный путь к файлу."""
        return self.base_dir / relative_path


def load_settings() -> Settings:
    load_dotenv(BASE_DIR / ".env")

    bot_token = os.getenv("BOT_TOKEN")
    if not bot_token:
        raise ValueError(
            "BOT_TOKEN не найден. Проверьте, что файл .env существует "
            "и содержит строку BOT_TOKEN=ваш_токен"
        )

    raw_admin_id = os.getenv("ADMIN_ID", "").strip()
    try:
        admin_id = int(raw_admin_id)
    except ValueError:
        raise ValueError(
            "ADMIN_ID не найден или не является числом. Добавьте в .env строку "
            "ADMIN_ID=ваш_telegram_id (узнать id можно у бота @userinfobot)"
        ) from None

    # DEVELOPER_ID необязателен: если задан, туда уходят сообщения об ошибках
    # и о завершении работы бота. Пусто - уведомления отключены.
    raw_developer_id = os.getenv("DEVELOPER_ID", "").strip()
    developer_id: int | None = None
    if raw_developer_id:
        try:
            developer_id = int(raw_developer_id)
        except ValueError:
            raise ValueError(
                "DEVELOPER_ID должен быть числом (Telegram id получателя "
                "уведомлений об ошибках) или быть пустым"
            ) from None

    try:
        # Цена за лист: можно с запятой, до двух знаков («4,50»).
        price_per_page = parse_money(os.getenv("PRICE_PER_PAGE", "4"))
    except ValueError:
        raise ValueError(
            "PRICE_PER_PAGE должен быть положительным числом, "
            "до двух знаков после запятой (например, 4 или 4,50)"
        ) from None

    storage_dir = BASE_DIR / "storage"

    return Settings(
        bot_token=bot_token,
        admin_id=admin_id,
        developer_id=developer_id,
        developer_name=os.getenv("DEVELOPER_NAME", "").strip(),
        miniapp_url=os.getenv("MINIAPP_URL", "").strip(),
        price_per_page=price_per_page,
        base_dir=BASE_DIR,
        storage_dir=storage_dir,
        db_path=storage_dir / "database.db",
        backups_dir=BASE_DIR / "backups",
        backups_keep=int(os.getenv("BACKUPS_KEEP", "14")),
        timezone=os.getenv("TIMEZONE", "Europe/Moscow").strip() or "Europe/Moscow",
    )
