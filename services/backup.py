"""Резервные копии базы данных."""

import logging
import os
from datetime import date
from pathlib import Path

from database import Database

logger = logging.getLogger(__name__)

BACKUP_PATTERN = "database_*.db"


async def create_daily_backup(db: Database, backups_dir: Path, keep: int) -> Path:
    """Делает копию базы за сегодня и удаляет самые старые, оставляя `keep` штук.

    Файл один на день (database_ГГГГ-ММ-ДД.db): если бот запускают несколько раз
    за день, копия просто обновляется свежим состоянием, а не плодит файлы.
    Сначала копия пишется во временный файл и подменяет прежнюю только когда
    готова, поэтому даже сбой посреди копирования не испортит рабочую копию.
    """
    backups_dir.mkdir(parents=True, exist_ok=True)

    target = backups_dir / f"database_{date.today():%Y-%m-%d}.db"
    temp = target.with_name(target.name + ".tmp")
    temp.unlink(missing_ok=True)

    await db.backup_to(temp)
    os.replace(temp, target)

    prune_backups(backups_dir, keep)
    return target


def prune_backups(backups_dir: Path, keep: int) -> list[Path]:
    """Удаляет старые копии, оставляя `keep` самых свежих (по дате в имени)."""
    backups = sorted(backups_dir.glob(BACKUP_PATTERN), reverse=True)
    removed = backups[max(keep, 1):]
    for path in removed:
        path.unlink(missing_ok=True)
        logger.info("Удалена старая резервная копия: %s", path.name)
    return removed
