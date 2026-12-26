"""Утренняя сводка в Telegram: планы из трекера привычек и задачи на сегодня/завтра.

Бот отправляет одно сообщение со сводкой и дальше редактирует его же,
а не присылает новое каждый день (id сообщения хранится в notify_settings).
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import time
from datetime import date, datetime, timedelta

import aiosqlite
from aiogram import Bot

from config import Settings
from services import weather

logger = logging.getLogger(__name__)

WEEKDAYS_RU = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня",
             "июля", "августа", "сентября", "октября", "ноября", "декабря"]


def _esc(value) -> str:
    return html.escape(str(value), quote=False)


def format_date_ru(d: date) -> str:
    return f"{d.day} {MONTHS_RU[d.month - 1]}, {WEEKDAYS_RU[d.weekday()]}"


DEFAULT_TIME = "08:00"


def _valid_time(value) -> bool:
    import re
    return bool(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(value or "")))


async def get_notify_settings(conn: aiosqlite.Connection) -> dict:
    """Настройки сводки; если строки ещё нет — значения по умолчанию.

    schedule — расписание вида {"0": "08:00", "2": "07:30", ...}: ключ — день недели
    (0 — понедельник), значение — своё время отправки в этот день. Дня нет в
    расписании — сводка в этот день не приходит.
    """
    async with conn.execute(
        "SELECT enabled,time,days_json,times_json,message_id,message_date,weather_city,weather_coords FROM notify_settings WHERE id=1"
    ) as c:
        row = await c.fetchone()
    if not row:
        return {"enabled": False, "time": DEFAULT_TIME, "days": [], "schedule": {},
                "message_id": None, "message_date": None, "weather_city": "", "weather_coords": ""}
    default_time = row["time"] if _valid_time(row["time"]) else DEFAULT_TIME
    schedule: dict[str, str] = {}
    # Основной формат (v13): своё время для каждого дня.
    try:
        raw = json.loads(row["times_json"] or "{}")
        if isinstance(raw, dict):
            for k, v in raw.items():
                if str(k) in {"0", "1", "2", "3", "4", "5", "6"} and _valid_time(v):
                    schedule[str(k)] = str(v)
    except (ValueError, TypeError):
        schedule = {}
    # Совместимость со старым форматом (v12): list дней + одно общее время.
    if not schedule:
        try:
            days = sorted({int(d) for d in json.loads(row["days_json"] or "[]") if 0 <= int(d) <= 6})
        except (ValueError, TypeError):
            days = list(range(7))
        schedule = {str(d): default_time for d in days}
    return {"enabled": bool(row["enabled"]), "time": default_time,
            "days": sorted(int(k) for k in schedule), "schedule": schedule,
            "message_id": row["message_id"], "message_date": row["message_date"],
            "weather_city": row["weather_city"] or "", "weather_coords": row["weather_coords"] or ""}


async def save_weather(conn: aiosqlite.Connection, city: str, coords: str) -> None:
    """Место для прогноза погоды в утренней сводке: название и координаты «lat,lon».
    Пустая строка — погоды в сводке нет."""
    now = datetime.now().isoformat(timespec="seconds")
    await conn.execute(
        "INSERT INTO notify_settings (id, weather_city, weather_coords, updated_at) VALUES (1, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET weather_city=excluded.weather_city, "
        "weather_coords=excluded.weather_coords, updated_at=excluded.updated_at",
        (city, coords, now),
    )


async def save_notify_settings(conn: aiosqlite.Connection, *, enabled: bool, schedule: dict[str, str]) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    clean = {str(k): str(v) for k, v in schedule.items()
             if str(k) in {"0", "1", "2", "3", "4", "5", "6"} and _valid_time(v)}
    days = sorted(int(k) for k in clean)
    # time и days_json продолжаем заполнять для совместимости со старыми версиями.
    default_time = clean[str(days[0])] if days else DEFAULT_TIME
    await conn.execute(
        """
        INSERT INTO notify_settings (id, enabled, time, days_json, times_json, updated_at)
        VALUES (1, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled, time=excluded.time,
            days_json=excluded.days_json, times_json=excluded.times_json, updated_at=excluded.updated_at
        """,
        (int(enabled), default_time, json.dumps(days), json.dumps(clean, ensure_ascii=False), now),
    )


async def _save_message_state(conn: aiosqlite.Connection, message_id: int | None, message_date: str | None) -> None:
    await conn.execute(
        "UPDATE notify_settings SET message_id=?, message_date=? WHERE id=1",
        (message_id, message_date),
    )


def _habit_done_today(habit, day: date) -> bool:
    try:
        checks = json.loads(habit["checks_json"] or "{}")
    except ValueError:
        checks = {}
    value = checks.get(day.isoformat())
    return value is True or (isinstance(value, dict) and value.get("result") == "done")


async def build_summary_text(conn: aiosqlite.Connection, today: date) -> str:
    """Текст сводки (HTML): привычки, запланированные на сегодня, и задачи на сегодня/завтра."""
    tomorrow = today + timedelta(days=1)
    dow = str(today.weekday())

    lines = [f"🌅 <b>Доброе утро! Сводка на {format_date_ru(today)}</b>"]

    # Погода на сегодня — только если город задан в настройках уведомлений.
    cfg = await get_notify_settings(conn)
    if cfg["weather_city"]:
        fc = await weather.today_forecast(cfg["weather_city"], cfg["weather_coords"])
        if fc:
            lines.append(f"🌤 <b>Погода — {_esc(fc['city'])}</b>")
            lines.extend(_esc(x) for x in weather.format_forecast_lines(fc))
        else:
            lines.append(f"🌤 <i>Погода для «{_esc(cfg['weather_city'])}» сейчас недоступна</i>")

    # Планы на сегодня — из трекера привычек (обязательные и «по желанию»).
    async with conn.execute(
        "SELECT name,emoji,days_json,checks_json FROM habits ORDER BY id"
    ) as c:
        habits = await c.fetchall()
    planned = []
    for h in habits:
        try:
            days = json.loads(h["days_json"] or "{}")
        except ValueError:
            days = {}
        kind = days.get(dow)
        if kind in ("required", "optional"):
            mark = "✅" if _habit_done_today(h, today) else "▫️"
            note = " <i>(по желанию)</i>" if kind == "optional" else ""
            planned.append(f"{mark} {_esc(h['emoji'])} {_esc(h['name'])}{note}")
    lines.append("")
    lines.append("🎯 <b>Планы на сегодня</b>")
    lines.extend(planned or ["<i>Ничего не запланировано</i>"])

    # Задачи на сегодня и на завтра.
    async with conn.execute(
        """
        SELECT title,due_date,priority FROM tasks
        WHERE is_done=0 AND due_date IN (?,?)
        ORDER BY due_date, CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id
        """,
        (today.isoformat(), tomorrow.isoformat()),
    ) as c:
        tasks = await c.fetchall()
    pri_mark = {"high": "‼️ ", "normal": "", "low": ""}
    for header, key in (("📋 <b>Задачи на сегодня</b>", today.isoformat()),
                        ("🌙 <b>Задачи на завтра</b>", tomorrow.isoformat())):
        lines.append("")
        lines.append(header)
        day_tasks = [t for t in tasks if t["due_date"] == key]
        if day_tasks:
            lines.extend(f"• {pri_mark.get(t['priority'], '')}{_esc(t['title'])}" for t in day_tasks)
        else:
            lines.append("<i>Нет задач</i>")
    return "\n".join(lines)


async def publish_report(bot: Bot, conn: aiosqlite.Connection, chat_id: int, text: str) -> tuple[int, str]:
    """Каждый раз отправляет сводку новым сообщением (с уведомлением) и удаляет предыдущее.

    Сначала отправка нового, потом удаление старого: если Telegram не принял новое,
    старая сводка остаётся на месте. Возвращает (message_id нового, что сделано).
    """
    async with conn.execute("SELECT message_id FROM notify_settings WHERE id=1") as c:
        row = await c.fetchone()
    old_id = row["message_id"] if row else None
    msg = await bot.send_message(chat_id, text)
    await conn.execute("INSERT INTO notify_settings (id, updated_at) VALUES (1, '') ON CONFLICT(id) DO NOTHING")
    await conn.execute("UPDATE notify_settings SET message_id=? WHERE id=1", (msg.message_id,))
    await conn.commit()
    how = "отправлено новое сообщение"
    if old_id:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=old_id)
            how += ", старое удалено"
        except Exception as exc:
            logger.warning("Старую сводку %s не удалось удалить (%s) — оставлена в чате", old_id, exc)
            how += ", старое не удалось удалить"
    return msg.message_id, how


async def maybe_send_summary(bot: Bot, db, settings: Settings, now: datetime | None = None) -> bool:
    """Утренняя сводка по расписанию: раз в день, в назначенное время своего дня недели.

    День без времени в расписании считается выходным. «>=» вместо «==»: если бот был
    выключен в назначенную минуту, сводка придёт позже в тот же день, а не потеряется.
    """
    now = now or datetime.now()
    cfg = await get_notify_settings(db.conn)
    today = now.date()
    if not cfg["enabled"] or not cfg["schedule"]:
        return False
    day_time = cfg["schedule"].get(str(today.weekday()))
    if not day_time:
        return False
    if cfg["message_date"] == today.isoformat():
        return False
    if now.strftime("%H:%M") < day_time:
        return False
    text = await build_summary_text(db.conn, today)
    message_id, how = await publish_report(bot, db.conn, settings.admin_id, text)
    logger.info("Утренняя сводка по расписанию: %s (message_id=%s, сейчас %s)",
                how, message_id, now.strftime("%H:%M"))
    await _save_message_state(db.conn, message_id, today.isoformat())
    await db.conn.commit()
    return True


async def send_now(bot: Bot, db, settings: Settings, kind: str) -> tuple[int, str]:
    """Кнопки «Отправить сейчас» в приложении. kind: 'morning' или 'evening'."""
    today = datetime.now().date()
    if kind == "evening":
        text = await build_evening_text(db.conn, today)
        label = "Вечерняя"
    else:
        text = await build_summary_text(db.conn, today)
        label = "Утренняя"
    message_id, how = await publish_report(bot, db.conn, settings.admin_id, text)
    logger.info("%s сводка, отправка вручную из приложения: %s (message_id=%s)", label, how, message_id)
    return message_id, how


EVENING_DEFAULT_TIME = "23:00"
WEEK_KEYS = [str(d) for d in range(7)]


def _evening_schedule_from(raw_json, fallback_time: str) -> dict[str, str]:
    """times_json -> {день: время}.

    NULL (строка из v16, где было одно время) — одно время на все дни.
    Пустой объект {} — отчёт не запланирован ни в один день."""
    if raw_json is None:
        return {k: fallback_time for k in WEEK_KEYS}
    schedule: dict[str, str] = {}
    try:
        raw = json.loads(raw_json)
        if isinstance(raw, dict):
            for k, v in raw.items():
                if str(k) in WEEK_KEYS and _valid_time(v):
                    schedule[str(k)] = str(v)
    except (ValueError, TypeError):
        return {k: fallback_time for k in WEEK_KEYS}
    return schedule


async def get_evening_settings(conn: aiosqlite.Connection) -> dict:
    """Настройки вечернего отчёта.

    schedule — {день недели: время}; дня нет в расписании — отчёта в этот день нет.
    time — общее время (первое из расписания), оставлено для совместимости."""
    async with conn.execute(
        "SELECT enabled,time,times_json,last_date FROM evening_summary WHERE id=1"
    ) as c:
        row = await c.fetchone()
    if not row:
        schedule = {k: EVENING_DEFAULT_TIME for k in WEEK_KEYS}
        return {"enabled": True, "time": EVENING_DEFAULT_TIME, "schedule": schedule, "last_date": None}
    fallback = row["time"] if _valid_time(row["time"]) else EVENING_DEFAULT_TIME
    schedule = _evening_schedule_from(row["times_json"], fallback)
    return {
        "enabled": bool(row["enabled"]),
        "time": schedule[min(schedule, key=int)] if schedule else fallback,
        "schedule": schedule,
        "last_date": row["last_date"],
    }


async def save_evening_settings(conn: aiosqlite.Connection, *, enabled: bool, schedule: dict[str, str]) -> None:
    clean = {str(k): str(v) for k, v in schedule.items() if str(k) in WEEK_KEYS and _valid_time(v)}
    if enabled and not clean:
        raise ValueError("Выберите хотя бы один день для вечернего отчёта")
    now = datetime.now().isoformat(timespec="seconds")
    first_time = clean[min(clean, key=int)] if clean else EVENING_DEFAULT_TIME
    await conn.execute(
        """
        INSERT INTO evening_summary (id, enabled, time, times_json, updated_at) VALUES (1, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled, time=excluded.time,
            times_json=excluded.times_json, updated_at=excluded.updated_at
        """,
        (int(enabled), first_time, json.dumps(clean, ensure_ascii=False), now),
    )


async def build_evening_text(conn: aiosqlite.Connection, today: date) -> str:
    """Текст вечернего отчёта (HTML): задачи, привычки и деньги за сегодня."""
    day = today.isoformat()
    dow = str(today.weekday())
    lines = [f"🌙 <b>Итоги дня — {format_date_ru(today)}</b>"]

    # Задачи, отмеченные выполненными сегодня (по дате последнего изменения).
    async with conn.execute(
        "SELECT title FROM tasks WHERE is_done=1 AND substr(updated_at,1,10)=? ORDER BY updated_at, id",
        (day,),
    ) as c:
        done_tasks = await c.fetchall()
    lines.append("")
    lines.append(f"✅ <b>Задачи выполнены ({len(done_tasks)})</b>")
    if done_tasks:
        lines.extend(f"• {_esc(t['title'])}" for t in done_tasks)
    else:
        lines.append("<i>Задач не было</i>")

    # Задачи, запланированные на сегодня (срок — сегодня), но не выполненные.
    async with conn.execute(
        "SELECT title,priority FROM tasks WHERE is_done=0 AND due_date=? "
        "ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id",
        (day,),
    ) as c:
        undone_tasks = await c.fetchall()
    lines.append("")
    lines.append(f"📋 <b>Задачи не выполнены ({len(undone_tasks)})</b>")
    if undone_tasks:
        lines.extend(f"• {_esc(t['title'])}" for t in undone_tasks)
    else:
        lines.append("<i>Задач не было</i>")

    # Привычки, запланированные на сегодня.
    async with conn.execute("SELECT name,emoji,days_json,checks_json FROM habits ORDER BY id") as c:
        habits = await c.fetchall()
    done, missed = [], []
    for h in habits:
        try:
            kinds = json.loads(h["days_json"] or "{}")
        except ValueError:
            kinds = {}
        if kinds.get(dow) not in ("required", "optional"):
            continue
        label = f"{_esc(h['emoji'])} {_esc(h['name'])}"
        (done if _habit_done_today(h, today) else missed).append(label)
    lines.append("")
    lines.append("🎯 <b>Планы на сегодня</b>")
    lines.extend(f"✅ {x}" for x in done)
    lines.extend(f"❌ {x}" for x in missed)
    if not done and not missed:
        lines.append("<i>Ничего не было запланировано</i>")

    return "\n".join(lines)


async def maybe_send_evening(bot: Bot, db, settings: Settings, now: datetime | None = None) -> bool:
    """Вечерний отчёт: раз в день, в назначенное время. Пишется в то же сообщение, что и утренняя сводка."""
    now = now or datetime.now()
    cfg = await get_evening_settings(db.conn)
    today = now.date()
    if not cfg["enabled"]:
        return False
    if cfg["last_date"] == today.isoformat():
        return False
    day_time = cfg["schedule"].get(str(today.weekday()))
    if day_time is None:  # в этот день недели отчёт не запланирован
        return False
    if now.strftime("%H:%M") < day_time:
        return False
    text = await build_evening_text(db.conn, today)
    message_id, how = await publish_report(bot, db.conn, settings.admin_id, text)
    logger.info("Вечерняя сводка по расписанию: %s (message_id=%s, сейчас %s)",
                how, message_id, now.strftime("%H:%M"))
    async with db.transaction() as c:
        cur = await c.execute("UPDATE evening_summary SET last_date=? WHERE id=1", (today.isoformat(),))
        if cur.rowcount == 0:  # строки ещё нет — создаём её со значениями по умолчанию
            await c.execute(
                "INSERT INTO evening_summary (id, enabled, time, last_date, updated_at) VALUES (1,1,?,?,?)",
                (EVENING_DEFAULT_TIME, today.isoformat(), datetime.now().isoformat(timespec="seconds")),
            )
    return True


# ── Цикл бота ───────────────────────────────────────────────────────────────

RETRY_SECONDS = 300  # после ошибки отправки ждём 5 минут, а не пытаемся каждые 30 секунд


ROLLOVER_KEY = "tasks_rollover_date"


async def roll_over_tasks_if_new_day(db, now: datetime | None = None) -> int:
    """В 00:00 (первая проверка после полуночи) переносит невыполненные задачи,
    у которых срок — вчера, на сегодня. Возвращает число перенесённых задач.

    Дата последнего переноса хранится в app_state, поэтому за один день перенос
    выполняется один раз, даже если бот перезапускали. Задачи со сроком раньше
    вчера не трогаются.
    """
    now = now or datetime.now()
    today = now.date()
    yesterday = today - timedelta(days=1)
    async with db.conn.execute("SELECT value FROM app_state WHERE key=?", (ROLLOVER_KEY,)) as c:
        row = await c.fetchone()
    if row and row["value"] == today.isoformat():
        return 0
    stamp = now.isoformat(timespec="seconds")
    async with db.transaction() as c:
        cur = await c.execute(
            "UPDATE tasks SET due_date=?, updated_at=? WHERE is_done=0 AND due_date=?",
            (today.isoformat(), stamp, yesterday.isoformat()),
        )
        moved = cur.rowcount
        await c.execute(
            "INSERT INTO app_state (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (ROLLOVER_KEY, today.isoformat()),
        )
    if moved:
        logger.info("Перенос задач на %s: перенесено %d", today.isoformat(), moved)
    return moved


async def summary_loop(bot: Bot, db, settings: Settings, poll_seconds: int = 30) -> None:
    """Фоновый цикл бота: раз в poll_seconds проверяет утреннюю и вечернюю сводки."""
    morning = await get_notify_settings(db.conn)
    evening = await get_evening_settings(db.conn)
    logger.info(
        "Сводки запущены. Сейчас %s (пояс %s). Утро: %s. Вечер: %s",
        datetime.now().strftime("%d.%m %H:%M"), settings.timezone,
        ", ".join(f"{WEEKDAYS_RU[int(k)][:2]} {v}" for k, v in sorted(morning["schedule"].items()))
        if morning["enabled"] else "выключена",
        ", ".join(f"{WEEKDAYS_RU[int(k)][:2]} {v}" for k, v in sorted(evening["schedule"].items(), key=lambda kv: int(kv[0])))
        if evening["enabled"] else "выключен",
    )
    retry_at = {"утреннюю": 0.0, "вечернюю": 0.0}
    senders = (("утреннюю", maybe_send_summary), ("вечернюю", maybe_send_evening))
    while True:
        try:
            await roll_over_tasks_if_new_day(db)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Не удалось перенести задачи на новый день — повтор при следующей проверке")
        for name, send in senders:
            if time.monotonic() < retry_at[name]:
                continue
            try:
                await send(bot, db, settings)
            except asyncio.CancelledError:
                raise
            except Exception:
                retry_at[name] = time.monotonic() + RETRY_SECONDS
                logger.exception("Не удалось отправить %s сводку — повтор через %d мин",
                                 name, RETRY_SECONDS // 60)
        await asyncio.sleep(poll_seconds)
