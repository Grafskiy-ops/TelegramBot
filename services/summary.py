"""Утренняя сводка в Telegram: планы из трекера привычек и задачи на сегодня/завтра.

Бот отправляет одно сообщение со сводкой и дальше редактирует его же,
а не присылает новое каждый день (id сообщения хранится в notify_settings).
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
from datetime import date, datetime, timedelta

import aiosqlite
from aiogram import Bot

from config import Settings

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
        "SELECT enabled,time,days_json,times_json,message_id,message_date FROM notify_settings WHERE id=1"
    ) as c:
        row = await c.fetchone()
    if not row:
        return {"enabled": False, "time": DEFAULT_TIME, "days": [], "schedule": {},
                "message_id": None, "message_date": None}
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
            "message_id": row["message_id"], "message_date": row["message_date"]}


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


async def send_or_update_summary(bot: Bot, conn: aiosqlite.Connection, chat_id: int,
                                 today: date | None = None) -> int:
    """Отправляет сводку или редактирует прошлое сообщение. Возвращает id сообщения."""
    today = today or date.today()
    text = await build_summary_text(conn, today)
    async with conn.execute("SELECT message_id FROM notify_settings WHERE id=1") as c:
        row = await c.fetchone()
    message_id = row["message_id"] if row else None
    if message_id:
        try:
            await bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id)
            return message_id
        except Exception as exc:
            if "message is not modified" in str(exc):
                return message_id  # текст не изменился — это не ошибка
            logger.warning("Не удалось отредактировать сводку %s: %s — отправляю новое", message_id, exc)
    msg = await bot.send_message(chat_id, text)
    await conn.execute(
        "INSERT INTO notify_settings (id, updated_at) VALUES (1, '') ON CONFLICT(id) DO NOTHING"
    )
    await _save_message_state(conn, msg.message_id, today.isoformat())
    await conn.commit()
    return msg.message_id


async def maybe_send_summary(bot: Bot, db, settings: Settings, now: datetime | None = None) -> bool:
    """Отправляет сводку, если сегодня её ещё не было и наступило нужное время.

    Время у каждого дня своё (см. schedule); день без времени в расписании
    считается выходным — сводка в него не приходит.
    """
    now = now or datetime.now()
    cfg = await get_notify_settings(db.conn)
    if not cfg["enabled"] or not cfg["schedule"]:
        return False
    today = now.date()
    day_time = cfg["schedule"].get(str(today.weekday()))
    if not day_time:
        return False  # сегодня по расписанию выходной
    if cfg["message_date"] == today.isoformat():
        return False  # сегодня уже отправляли
    # «>=», а не «==»: если бот был выключен в назначенную минуту,
    # сводка придёт позже в тот же день, а не потеряется.
    if now.strftime("%H:%M") < day_time:
        return False
    message_id = await send_or_update_summary(bot, db.conn, settings.admin_id, today)
    await _save_message_state(db.conn, message_id, today.isoformat())
    await db.conn.commit()
    return True


async def morning_summary_loop(bot: Bot, db, settings: Settings, poll_seconds: int = 30) -> None:
    """Фоновый цикл бота: раз в poll_seconds проверяет, не пора ли отправить сводку."""
    while True:
        try:
            await maybe_send_summary(bot, db, settings)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Ошибка утренней сводки")
        await asyncio.sleep(poll_seconds)
