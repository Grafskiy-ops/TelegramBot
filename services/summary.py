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
from database.crypto import ENC_PREFIX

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


SEPARATOR = "\n\n➖➖➖\n\n"


async def publish_report(bot: Bot, conn: aiosqlite.Connection, chat_id: int, text: str) -> tuple[int, str]:
    """Единое сообщение для утренней и вечерней сводок: редактирует его, а если его нет — шлёт новое.

    Возвращает (message_id, что сделано): «отредактировано», «без изменений» или «отправлено новое».
    """
    async with conn.execute("SELECT message_id FROM notify_settings WHERE id=1") as c:
        row = await c.fetchone()
    message_id = row["message_id"] if row else None
    if message_id:
        try:
            await bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id)
            return message_id, "отредактировано"
        except Exception as exc:
            if "message is not modified" in str(exc):
                return message_id, "без изменений (текст тот же)"
            logger.warning("Не удалось отредактировать сообщение %s (%s) — отправляю новое", message_id, exc)
    msg = await bot.send_message(chat_id, text)
    await conn.execute("INSERT INTO notify_settings (id, updated_at) VALUES (1, '') ON CONFLICT(id) DO NOTHING")
    await conn.execute("UPDATE notify_settings SET message_id=? WHERE id=1", (msg.message_id,))
    await conn.commit()
    return msg.message_id, "отправлено новое сообщение"


async def build_report(conn: aiosqlite.Connection, today: date, with_evening: bool) -> str:
    """Текст общего сообщения: утренняя сводка, а при with_evening — ещё и вечерний отчёт под ней."""
    text = await build_summary_text(conn, today)
    if with_evening:
        text += SEPARATOR + await build_evening_text(conn, today)
    return text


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
    text = await build_report(db.conn, today, with_evening=False)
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
        text = await build_report(db.conn, today, with_evening=True)
        label = "Вечерняя"
    else:
        ev = await get_evening_settings(db.conn)
        text = await build_report(db.conn, today, with_evening=ev["last_date"] == today.isoformat())
        label = "Утренняя"
    message_id, how = await publish_report(bot, db.conn, settings.admin_id, text)
    await db.conn.commit()
    logger.info("%s сводка, отправка вручную из приложения: %s (message_id=%s)", label, how, message_id)
    return message_id, how


# ── Вечерний отчёт ──────────────────────────────────────────────────────────

EVENING_DEFAULT_TIME = "23:00"


async def get_evening_settings(conn: aiosqlite.Connection) -> dict:
    async with conn.execute("SELECT enabled,time,last_date FROM evening_summary WHERE id=1") as c:
        row = await c.fetchone()
    if not row:
        return {"enabled": True, "time": EVENING_DEFAULT_TIME, "last_date": None}
    time_value = row["time"] if _valid_time(row["time"]) else EVENING_DEFAULT_TIME
    return {"enabled": bool(row["enabled"]), "time": time_value, "last_date": row["last_date"]}


async def save_evening_settings(conn: aiosqlite.Connection, *, enabled: bool, time_value: str) -> None:
    if not _valid_time(time_value):
        raise ValueError("Время вечерней сводки должно быть в формате ЧЧ:ММ")
    now = datetime.now().isoformat(timespec="seconds")
    await conn.execute(
        """
        INSERT INTO evening_summary (id, enabled, time, updated_at) VALUES (1, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled, time=excluded.time,
            updated_at=excluded.updated_at
        """,
        (int(enabled), time_value, now),
    )


def _rub(cents: int) -> str:
    """1234050 -> '12 340.50 ₽' (суммы в БД — целые копейки)."""
    value = abs(int(cents))
    rub, kop = divmod(value, 100)
    text = f"{rub:,}".replace(",", " ")
    if kop:
        text += f",{kop:02d}"
    return f"{'-' if cents < 0 else ''}{text} ₽"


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
        lines.append("<i>Нет выполненных задач</i>")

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
    lines.append(f"🎯 <b>Привычки: выполнено {len(done)}, не выполнено {len(missed)}</b>")
    lines.extend(f"✅ {x}" for x in done)
    lines.extend(f"❌ {x}" for x in missed)
    if not done and not missed:
        lines.append("<i>Сегодня привычек нет</i>")

    # Деньги за сегодня. При включённой защите PIN-кодом суммы в БД зашифрованы,
    # а ключа на сервере нет — честно сообщаем, а не выводим неверные цифры.
    async with conn.execute(
        "SELECT kind,amount FROM transactions WHERE substr(created_at,1,10)=?", (day,)
    ) as c:
        rows = await c.fetchall()
    lines.append("")
    lines.append("💰 <b>Деньги за день</b>")
    if any(isinstance(r["amount"], str) and r["amount"].startswith(ENC_PREFIX) for r in rows):
        lines.append("🔒 Суммы защищены PIN-кодом — в сводке не показываются")
    else:
        income = sum(int(r["amount"]) for r in rows if r["kind"] == "income")
        expense = sum(int(r["amount"]) for r in rows if r["kind"] == "expense")
        lines.append(f"Заработано: <b>{_rub(income)}</b>")
        lines.append(f"Потрачено: <b>{_rub(expense)}</b>")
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
    if now.strftime("%H:%M") < cfg["time"]:
        return False
    text = await build_report(db.conn, today, with_evening=True)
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


async def summary_loop(bot: Bot, db, settings: Settings, poll_seconds: int = 30) -> None:
    """Фоновый цикл бота: раз в poll_seconds проверяет утреннюю и вечернюю сводки."""
    morning = await get_notify_settings(db.conn)
    evening = await get_evening_settings(db.conn)
    logger.info(
        "Сводки запущены. Сейчас %s (пояс %s). Утро: %s. Вечер: %s",
        datetime.now().strftime("%d.%m %H:%M"), settings.timezone,
        ", ".join(f"{WEEKDAYS_RU[int(k)][:2]} {v}" for k, v in sorted(morning["schedule"].items()))
        if morning["enabled"] else "выключена",
        evening["time"] if evening["enabled"] else "выключена",
    )
    retry_at = {"утреннюю": 0.0, "вечернюю": 0.0}
    senders = (("утреннюю", maybe_send_summary), ("вечернюю", maybe_send_evening))
    while True:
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
