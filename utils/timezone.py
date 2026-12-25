"""Часовой пояс бота.

Все даты в проекте берутся из datetime.now() / date.today() — то есть из часового
пояса процесса. Если сервер работает в UTC, «08:00» в сводке означает 11:00 по Москве.
Поэтому пояс задаётся один раз при запуске (TIMEZONE в .env) и применяется ко всему процессу.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

logger = logging.getLogger(__name__)

ZONEINFO_DIR = Path("/usr/share/zoneinfo")

# Если в системе нет базы часовых поясов (минимальный Docker-образ),
# Москва = UTC+3 без перехода на летнее время (с 2014 года) — задаём это явно.
FALLBACK_POSIX = {"Europe/Moscow": "MSK-3"}


def apply_timezone(name: str) -> str:
    """Делает name часовым поясом процесса. Возвращает строку, которая реально применена."""
    name = (name or "").strip()
    if not name:
        return "системный"
    if not hasattr(time, "tzset"):
        logger.warning(
            "Часовой пояс %s не применён: в Windows нельзя менять пояс процесса. "
            "Используется системный пояс компьютера.", name,
        )
        return "системный"
    value = name
    if not (ZONEINFO_DIR / name).exists():
        if name in FALLBACK_POSIX:
            value = FALLBACK_POSIX[name]
            logger.warning("Нет базы часовых поясов, использую %s вместо %s", value, name)
        else:
            logger.warning("Часовой пояс %s не найден в системе — используется системный", name)
            return "системный"
    os.environ["TZ"] = value
    time.tzset()
    return value
