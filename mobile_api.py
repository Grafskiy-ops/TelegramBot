"""Telegram Mini App API sharing the bot's database and business services."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import json
import os
import re
import time
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote

from aiogram import Bot
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from pypdf import PdfReader
from starlette.background import BackgroundTask

from config import Settings
from services import weather as weather_service
from database import people as people_db
from database import printer_settings as printer_settings_db
from database import shopping as shopping_db
from database import transactions as tx_db
from database import works as works_db
from database import crypto as fin_crypto
from database.models import Category, PaymentMethod, PriceMode, TransactionKind
from database.money import to_cents
from services import expenses as expense_service
from services import finance as finance_service
from services import people as people_service
from services import shopping as shop_service
from services import summary as summary_service

logger = logging.getLogger(__name__)
from services import works as work_service
from services.numbers import parse_money
from services.periods import ensure_not_future

MAX_UPLOAD = 25 * 1024 * 1024


def validate_init_data(init_data: str, bot_token: str, admin_id: int) -> dict[str, Any] | None:
    """Validate Telegram WebApp initData using Telegram's documented HMAC scheme."""
    if not init_data or len(init_data) > 8192:
        return None
    try:
        values = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
        supplied_hash = values.pop("hash")
        auth_date = int(values.get("auth_date", "0"))
        if abs(int(time.time()) - auth_date) > 86400:
            return None
        data_check = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
        secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, supplied_hash):
            return None
        user = json.loads(values.get("user", "{}"))
        if int(user.get("id", 0)) != admin_id:
            return None
        return user
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None


def make_download_token(secret: bytes, kind: str, ident: int, ttl: int = 600) -> str:
    """Короткоживущий подписанный токен для прямой ссылки на скачивание.

    Telegram WebView не умеет сохранять файлы из blob:-ссылок (то есть `a[download]` + fetch
    с заголовком авторизации «молча» ничего не делает), а `tg.downloadFile` / `tg.openLink`
    принимают только обычный URL без заголовков. Поэтому Mini App запрашивает такую ссылку
    через обычное авторизованное API, а сам файл отдаётся по /dl/<токен>.
    """
    payload = base64.urlsafe_b64encode(
        json.dumps({"k": kind, "i": ident, "e": int(time.time()) + ttl}, separators=(",", ":")).encode()
    ).decode().rstrip("=")
    sig = hmac.new(secret, payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def parse_download_token(secret: bytes, token: str) -> dict[str, Any] | None:
    try:
        payload, sig = token.split(".", 1)
        expected = hmac.new(secret, payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            return None
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if int(data["e"]) < time.time():
            return None
        return data
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None


def _safe_filename(name: str, ext: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name or "").strip(" .") or "work"
    name = " ".join(name.split())[:80].strip(" .") or "work"
    return name if name.lower().endswith(ext) else name + ext


def _attachment(name: str) -> dict[str, str]:
    stem, ext = os.path.splitext(name)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem.encode("ascii", "ignore").decode()).strip("_.")
    ascii_name = (stem or "download") + re.sub(r"[^A-Za-z0-9.]", "", ext)
    return {
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
        "Cache-Control": "no-store",
    }


def _cents(value: Any, *, allow_zero: bool = True) -> Decimal:
    try:
        val = parse_money(str(value), allow_zero=True)
    except (ValueError, InvalidOperation):
        raise HTTPException(422, "Некорректная сумма")
    if val < 0 or (not allow_zero and val == 0):
        raise HTTPException(422, "Некорректная сумма")
    return val


def _row(row):
    return dict(row) if row is not None else None


def create_app(db, settings: Settings, bot: Bot | None = None) -> FastAPI:
    app = FastAPI(title="GhostAssistant Mini App", docs_url=None, redoc_url=None)
    dl_secret = hmac.new(b"GhostAssistant-download", settings.bot_token.encode(), hashlib.sha256).digest()

    # Выполненные задачи старше этого срока удаляются автоматически при чтении списка.
    TASK_DONE_TTL_DAYS = 10

    async def cleanup_done_tasks():
        """Удаляет задачи, выполненные больше TASK_DONE_TTL_DAYS дней назад."""
        cutoff = (datetime.now() - timedelta(days=TASK_DONE_TTL_DAYS)).isoformat(timespec="seconds")
        async with db.transaction() as c:
            await c.execute("DELETE FROM tasks WHERE is_done=1 AND updated_at<?", (cutoff,))

    # ── Защита сумм финансов PIN-кодом ────────────────────────────────────────
    # Если в finance_crypto есть строка, суммы операций и балансов хранятся
    # зашифрованными (см. database/crypto.py). Ключ расшифровки (MK) сервер
    # получает от клиента только в заголовке X-Finance-Key на время запроса
    # и нигде не сохраняет. Без корректного ключа «финансовые» эндпоинты
    # отвечают 423 finance_locked, а /api/overview отдаёт суммы как null.
    async def crypto_row():
        async with db.conn.execute(
            "SELECT salt,iterations,wrapped_key,verifier,created_at FROM finance_crypto WHERE id=1"
        ) as c:
            return await c.fetchone()

    async def fin_key_from_request(request: Request) -> bytes | None:
        """Ключ из заголовка X-Finance-Key, проверенный по verifier из БД.

        None — заголовка нет, ключ испорчен/неверен или защита не включена."""
        header = request.headers.get("X-Finance-Key", "")
        if not header:
            return None
        try:
            key = base64.b64decode(header, validate=True)
        except (ValueError, TypeError):
            return None
        if len(key) != 32:
            return None
        row = await crypto_row()
        if row is None:
            return None
        return key if fin_crypto.verify_key(row["verifier"], key) else None

    async def fin_key(request: Request) -> bytes | None:
        """Ключ для работы с суммами.

        None — защита не включена (суммы открыты, всё работает как раньше);
        bytes — защита включена и ключ корректен;
        HTTPException 423 — защита включена, но ключа нет или он неверен."""
        if await crypto_row() is None:
            return None
        key = await fin_key_from_request(request)
        if key is None:
            raise HTTPException(423, "finance_locked")
        return key

    def dec_amount(key: bytes | None, value):
        """Значение колонки amount -> копейки (int | None). См. database/crypto.py."""
        return fin_crypto.decrypt_amount(key, value)

    async def tx_sum(key: bytes | None, where: str, args: list) -> int:
        """Сумма amount по условию where: складываем в Python, потому что
        суммы могут быть зашифрованы (в SQL их не просуммировать)."""
        total = 0
        async with db.conn.execute(f"SELECT amount FROM transactions WHERE {where}", args) as c:
            for r in await c.fetchall():
                value = dec_amount(key, r["amount"])
                if value is not None:
                    total += value
        return total

    @app.middleware("http")
    async def telegram_auth(request: Request, call_next):
        if request.url.path in ("/", "/health") or request.url.path.startswith("/dl/"):
            return await call_next(request)
        init_data = request.headers.get("X-Telegram-Init-Data", "")
        user = validate_init_data(init_data, settings.bot_token, settings.admin_id)
        if user is None:
            from starlette.responses import JSONResponse
            return JSONResponse({"detail": "Откройте приложение из Telegram"}, status_code=401)
        request.state.telegram_user = user
        return await call_next(request)

    @app.get("/health")
    async def health():
        return {"ok": True}

    async def _backup_response() -> FileResponse:
        settings.backups_dir.mkdir(parents=True, exist_ok=True)
        path = settings.backups_dir / f"miniapp-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
        path.unlink(missing_ok=True)
        await db.backup_to(path)  # VACUUM INTO: целостная копия, даже если база сейчас используется
        name = f"GhostAssistant-{datetime.now().strftime('%Y-%m-%d')}.db"
        return FileResponse(path, media_type="application/octet-stream", headers=_attachment(name),
                            background=BackgroundTask(path.unlink, missing_ok=True))

    async def _pdf_response(wid: int):
        w = await works_db.get(db.conn, wid)
        if w is None: raise HTTPException(404, "Работа не найдена")
        name = _safe_filename(w.title, ".pdf")
        path = settings.resolve_path(w.file_path) if w.file_path else None
        if path and path.is_file():
            return FileResponse(path, media_type="application/pdf", headers=_attachment(name))
        if w.telegram_file_id:
            bot = Bot(settings.bot_token); buff = BytesIO()
            try:
                f = await bot.get_file(w.telegram_file_id); await bot.download_file(f.file_path, destination=buff)
                return Response(buff.getvalue(), media_type="application/pdf", headers=_attachment(name))
            finally: await bot.session.close()
        raise HTTPException(404, "PDF недоступен")

    @app.get("/api/backup")
    async def download_backup():
        return await _backup_response()

    @app.get("/api/backup-link")
    async def backup_link():
        return {"url": "/dl/" + make_download_token(dl_secret, "backup", 0),
                "name": f"GhostAssistant-{datetime.now().strftime('%Y-%m-%d')}.db"}

    @app.get("/dl/{token}")
    async def download_by_token(token: str):
        data = parse_download_token(dl_secret, token)
        if data is None:
            raise HTTPException(403, "Ссылка устарела. Вернитесь в приложение и повторите скачивание.")
        if data["k"] == "backup": return await _backup_response()
        if data["k"] == "pdf": return await _pdf_response(int(data["i"]))
        raise HTTPException(404, "Файл не найден")

    @app.get("/api/me")
    async def me(request: Request):
        return {"id": request.state.telegram_user["id"], "name": request.state.telegram_user.get("first_name", "")}

    @app.get("/api/overview")
    async def overview(request: Request):
        await cleanup_done_tasks()
        async with db.conn.execute("SELECT COUNT(*) n,COALESCE(SUM(debt),0) debt FROM people") as c: p=_row(await c.fetchone())
        async with db.conn.execute("SELECT COUNT(*) n,COALESCE(SUM(price),0) amount FROM works WHERE is_paid=0") as c: w=_row(await c.fetchone())
        month=datetime.now().strftime("%Y-%m")
        # Суммы финансисов могут быть зашифрованы: без ключа отдаём их как null
        # и finance_locked=true — главная покажет «🔒 Суммы скрыты» вместо чисел.
        crypto_on=await crypto_row() is not None
        key=await fin_key_from_request(request) if crypto_on else None
        fin_locked=crypto_on and key is None
        if fin_locked:
            income=expense=p_expense=None
        else:
            income=await tx_sum(key,"kind='income' AND substr(created_at,1,7)=?",[month])
            expense=await tx_sum(key,"kind='expense' AND substr(created_at,1,7)=?",[month])
        async with db.conn.execute("SELECT COUNT(*) n FROM works WHERE is_printed=0") as c: up=_row(await c.fetchone())
        # Принтер за всё время: доход = сумма received у всех клиентов, расходы = журнал (категория «Принтер», расход).
        async with db.conn.execute("SELECT COALESCE(SUM(received),0) amount FROM people") as c: p_income=_row(await c.fetchone())["amount"]
        if not fin_locked:
            p_expense=await tx_sum(key,"category='printer' AND kind='expense'",[])
        today=date.today();tomorrow=(today+timedelta(days=1)).isoformat();week_end=(today+timedelta(days=6)).isoformat()
        async with db.conn.execute("SELECT COUNT(*) total,COALESCE(SUM(is_done),0) done,SUM(CASE WHEN is_done=0 THEN 1 ELSE 0 END) active,SUM(CASE WHEN is_done=0 AND due_date=? THEN 1 ELSE 0 END) today,SUM(CASE WHEN is_done=0 AND due_date=? THEN 1 ELSE 0 END) tomorrow,SUM(CASE WHEN is_done=0 AND due_date BETWEEN ? AND ? THEN 1 ELSE 0 END) week,SUM(CASE WHEN is_done=0 AND category='study' THEN 1 ELSE 0 END) study,SUM(CASE WHEN is_done=0 AND category!='study' THEN 1 ELSE 0 END) other,SUM(CASE WHEN is_done=0 AND due_date IS NOT NULL AND due_date<? THEN 1 ELSE 0 END) overdue FROM tasks",(today.isoformat(),tomorrow,today.isoformat(),week_end,today.isoformat())) as c: task_stats=_row(await c.fetchone())
        return {"clients":p["n"],"debt":p["debt"],"unpaid_works":w["n"],"unpaid":w["amount"],"income":income,"expense":expense,
                "unprinted_works":up["n"],"printer_income":p_income,"printer_expense":p_expense,
                "printer_profit":None if fin_locked else p_income-p_expense,"finance_locked":fin_locked,
                "tasks_total":task_stats["total"] or 0,"tasks_done":task_stats["done"] or 0,"tasks_active":task_stats["active"] or 0,"tasks_today":task_stats["today"] or 0,"tasks_tomorrow":task_stats["tomorrow"] or 0,"tasks_week":task_stats["week"] or 0,"tasks_study":task_stats["study"] or 0,"tasks_other":task_stats["other"] or 0,"tasks_overdue":task_stats["overdue"] or 0}

    @app.get("/api/tasks")
    async def list_tasks(status:str="all", due_date:str|None=None, q:str|None=None):
        if status not in {"all","today","tomorrow","week","active","overdue","done"}: raise HTTPException(422,"Неизвестный фильтр задач")
        await cleanup_done_tasks()
        where=[];args=[];today=date.today().isoformat()
        if status=="today": where.append("is_done=0 AND due_date=?");args.append(today)
        elif status=="tomorrow": where.append("is_done=0 AND due_date=?");args.append((date.today()+timedelta(days=1)).isoformat())
        elif status=="week": where.append("is_done=0 AND due_date BETWEEN ? AND ?");args.extend([date.today().isoformat(),(date.today()+timedelta(days=6)).isoformat()])
        elif status=="active": where.append("is_done=0")
        elif status=="overdue": where.append("is_done=0 AND due_date IS NOT NULL AND due_date<?");args.append(today)
        elif status=="done": where.append("is_done=1")
        if due_date:
            try: date.fromisoformat(due_date)
            except ValueError: raise HTTPException(422,"Неверная дата")
            where.append("due_date=?");args.append(due_date)
        if q:
            where.append("(lower(title) LIKE ? OR lower(description) LIKE ?)");needle=f"%{q.strip().lower()}%";args.extend([needle,needle])
        sql="SELECT id,title,description,due_date,priority,category,is_done,created_at,updated_at FROM tasks"
        if where: sql+=" WHERE "+" AND ".join(where)
        sql+=" ORDER BY is_done ASC, CASE WHEN due_date IS NULL THEN 1 ELSE 0 END, due_date ASC, CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id DESC LIMIT 1000"
        async with db.conn.execute(sql,args) as c: return [dict(r) for r in await c.fetchall()]

    @app.post("/api/tasks")
    async def create_task(request:Request):
        b=await request.json(); title=" ".join(str(b.get("title","")).split()); description=str(b.get("description","")).strip(); due=b.get("due_date") or None
        if not title or len(title)>160: raise HTTPException(422,"Введите название (до 160 символов)")
        if len(description)>2000: raise HTTPException(422,"Описание не должно превышать 2000 символов")
        if due:
            try: date.fromisoformat(str(due))
            except ValueError: raise HTTPException(422,"Неверная дата")
        priority=str(b.get("priority","normal"));category=str(b.get("category","personal"))
        if priority not in {"low","normal","high"}: raise HTTPException(422,"Неверный приоритет")
        if category not in {"study","personal"}: raise HTTPException(422,"Категория: study или personal")
        now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            cur=await c.execute("INSERT INTO tasks(title,description,due_date,priority,category,is_done,created_at,updated_at) VALUES(?,?,?,?,?,0,?,?)",(title,description,due,priority,category,now,now))
            tid=cur.lastrowid
        async with db.conn.execute("SELECT id,title,description,due_date,priority,category,is_done,created_at,updated_at FROM tasks WHERE id=?",(tid,)) as c: return dict(await c.fetchone())

    @app.patch("/api/tasks/{task_id}")
    async def update_task(task_id:int,request:Request):
        b=await request.json()
        async with db.conn.execute("SELECT id,title,description,due_date,priority,category,is_done FROM tasks WHERE id=?",(task_id,)) as c: old=_row(await c.fetchone())
        if not old: raise HTTPException(404,"Задача не найдена")
        title=" ".join(str(b.get("title",old["title"])).split());description=str(b.get("description",old["description"])).strip();due=b.get("due_date",old["due_date"]) or None
        priority=str(b.get("priority",old["priority"]));category=str(b.get("category",old["category"]));done=int(bool(b.get("is_done",old["is_done"])))
        if not title or len(title)>160: raise HTTPException(422,"Введите название (до 160 символов)")
        if len(description)>2000: raise HTTPException(422,"Описание не должно превышать 2000 символов")
        if due:
            try: date.fromisoformat(str(due))
            except ValueError: raise HTTPException(422,"Неверная дата")
        if priority not in {"low","normal","high"} or category not in {"study","personal"}: raise HTTPException(422,"Проверьте приоритет и категорию")
        async with db.transaction() as c: await c.execute("UPDATE tasks SET title=?,description=?,due_date=?,priority=?,category=?,is_done=?,updated_at=? WHERE id=?",(title,description,due,priority,category,done,datetime.now().isoformat(timespec="seconds"),task_id))
        return {"ok":True}

    @app.delete("/api/tasks/{task_id}")
    async def delete_task(task_id:int):
        async with db.transaction() as c: cur=await c.execute("DELETE FROM tasks WHERE id=?",(task_id,))
        if not cur.rowcount: raise HTTPException(404,"Задача не найдена")
        return {"ok":True}

    async def sync_training_tracker(conn):
        """Keep one managed habit whose required days are the union of active plans."""
        async with conn.execute("SELECT days_json FROM training_plans WHERE active=1") as c:
            rows = await c.fetchall()
        days = sorted({int(d) for row in rows for d in json.loads(row["days_json"] or "[]") if 0 <= int(d) <= 6})
        schedule = {str(d): "required" for d in days}
        async with conn.execute("SELECT id FROM habits WHERE system_key='training' LIMIT 1") as c:
            tracker = await c.fetchone()
        now = datetime.now().isoformat(timespec="seconds")
        if tracker:
            await conn.execute("UPDATE habits SET days_json=?,updated_at=? WHERE id=?", (json.dumps(schedule), now, tracker["id"]))
        else:
            await conn.execute("INSERT INTO habits(name,emoji,days_json,created_at,updated_at,checks_json,result_mode,min_minutes,system_key) VALUES(?,?,?,?,?,?,?,?,?)", ("Тренировка", "🏋️", json.dumps(schedule), now, now, "{}", "check", 30, "training"))

    def training_plan_payload(row):
        d=dict(row); d["days"]=json.loads(d.pop("days_json") or "[]"); d["exercises"]=json.loads(d.pop("exercises_json") or "[]"); d["active"]=bool(d["active"]); return d

    def validate_training_plan(b):
        name=" ".join(str(b.get("name", "")).split()); emoji=str(b.get("emoji", "🏋️"))[:16]
        days=b.get("days", []); exercises=b.get("exercises", [])
        if not name or len(name)>60: raise HTTPException(422,"Название плана: от 1 до 60 символов")
        if not isinstance(days,list) or any(type(x) is not int or x<0 or x>6 for x in days): raise HTTPException(422,"Дни недели должны быть числами от 0 до 6")
        if not isinstance(exercises,list) or not exercises or len(exercises)>100: raise HTTPException(422,"Добавьте от 1 до 100 упражнений")
        clean=[]
        for e in exercises:
            if not isinstance(e,dict): raise HTTPException(422,"Некорректное упражнение")
            ename=" ".join(str(e.get("name","")).split()); reps=" ".join(str(e.get("reps","")).split())
            try: sets=int(e.get("sets",1)); rest=int(e.get("restSec",0))
            except (TypeError,ValueError): raise HTTPException(422,"Подходы и отдых должны быть числами")
            if not ename or len(ename)>100 or not reps or len(reps)>40 or sets<1 or sets>100 or rest<0 or rest>86400: raise HTTPException(422,"Проверьте название упражнения, подходы, повторы и отдых")
            raw_w=e.get("weight",None)
            if raw_w in (None,"",0): w=0.0
            else:
                try: w=float(str(raw_w).replace(",","."))
                except (TypeError,ValueError): raise HTTPException(422,"Вес должен быть числом")
                if w<0 or w>2000: raise HTTPException(422,"Укажите вес от 0 до 2000 кг")
            clean.append({"name":ename,"sets":sets,"reps":reps,"restSec":rest,"weight":w})
        return name,emoji,list(dict.fromkeys(days)),clean

    @app.get("/api/training/plans")
    async def list_training_plans():
        async with db.conn.execute("SELECT * FROM training_plans ORDER BY id DESC") as c: return [training_plan_payload(r) for r in await c.fetchall()]

    @app.post("/api/training/plans")
    async def create_training_plan(request:Request):
        b=await request.json(); name,emoji,days,exercises=validate_training_plan(b); now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            cur=await c.execute("INSERT INTO training_plans(name,emoji,days_json,active,exercises_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",(name,emoji,json.dumps(days,ensure_ascii=False),1,json.dumps(exercises,ensure_ascii=False),now,now)); pid=cur.lastrowid
            await sync_training_tracker(c)
        async with db.conn.execute("SELECT * FROM training_plans WHERE id=?",(pid,)) as c: return training_plan_payload(await c.fetchone())

    @app.patch("/api/training/plans/{plan_id}")
    async def update_training_plan(plan_id:int,request:Request):
        async with db.conn.execute("SELECT * FROM training_plans WHERE id=?",(plan_id,)) as c: old=await c.fetchone()
        if not old: raise HTTPException(404,"План не найден")
        previous=training_plan_payload(old); b=await request.json(); merged={**previous,**b}; name,emoji,days,exercises=validate_training_plan(merged); active=int(bool(merged.get("active",True))); now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            await c.execute("UPDATE training_plans SET name=?,emoji=?,days_json=?,active=?,exercises_json=?,updated_at=? WHERE id=?",(name,emoji,json.dumps(days,ensure_ascii=False),active,json.dumps(exercises,ensure_ascii=False),now,plan_id))
            await sync_training_tracker(c)
        return {"ok":True}

    @app.delete("/api/training/plans/{plan_id}")
    async def delete_training_plan(plan_id:int):
        async with db.transaction() as c:
            cur=await c.execute("DELETE FROM training_plans WHERE id=?",(plan_id,))
            if cur.rowcount: await sync_training_tracker(c)
        if not cur.rowcount: raise HTTPException(404,"План не найден")
        return {"ok":True}

    @app.get("/api/training/history")
    async def list_training_history():
        async with db.conn.execute("SELECT id,plan_name AS name,emoji,date,minutes,done,total FROM training_history ORDER BY id DESC LIMIT 500") as c: return [dict(r) for r in await c.fetchall()]

    @app.post("/api/training/history")
    async def add_training_history(request:Request):
        b=await request.json(); name=" ".join(str(b.get("name","")).split()); date_value=str(b.get("date") or date.today().isoformat())
        try: date.fromisoformat(date_value)
        except ValueError: raise HTTPException(422,"Неверная дата занятия")
        try: minutes=int(b.get("minutes",0)); done=int(b.get("done",0)); total=int(b.get("total",0))
        except (TypeError,ValueError): raise HTTPException(422,"Проверьте длительность и подходы")
        if not name or len(name)>100 or min(minutes,done,total)<0 or minutes>1440 or done>10000 or total>10000: raise HTTPException(422,"Некорректные данные занятия")
        now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            cur=await c.execute("INSERT INTO training_history(plan_name,emoji,date,minutes,done,total,created_at) VALUES(?,?,?,?,?,?,?)",(name,str(b.get("emoji","🏋️"))[:16],date_value,minutes,done,total,now))
            async with c.execute("SELECT id,checks_json FROM habits WHERE system_key='training' LIMIT 1") as q: tracker=await q.fetchone()
            if not tracker:
                await sync_training_tracker(c)
                async with c.execute("SELECT id,checks_json FROM habits WHERE system_key='training' LIMIT 1") as q: tracker=await q.fetchone()
            checks=json.loads(tracker["checks_json"] or "{}")
            checks[date_value]=True
            await c.execute("UPDATE habits SET checks_json=?,updated_at=? WHERE id=?",(json.dumps(checks),now,tracker["id"]))
        return {"id":cur.lastrowid,"name":name,"emoji":str(b.get("emoji","🏋️"))[:16],"date":date_value,"minutes":minutes,"done":done,"total":total}

    def recipe_payload(row):
        d=dict(row);d["ingredients"]=json.loads(d.pop("ingredients_json") or "[]");d["steps"]=json.loads(d.pop("steps_json") or "[]");return d

    def validate_recipe(body):
        name=" ".join(str(body.get("name","")).split());category=str(body.get("category","Основные"));description=str(body.get("description","")).strip()
        try: minutes=int(body.get("minutes",30));servings=int(body.get("servings",2))
        except (TypeError,ValueError): raise HTTPException(422,"Время и число порций должны быть числами")
        if not name or len(name)>120: raise HTTPException(422,"Введите название рецепта (до 120 символов)")
        if category not in {"Завтраки","Супы","Основные","Салаты","Выпечка"}: raise HTTPException(422,"Неизвестная категория рецепта")
        if not 1<=minutes<=1440 or not 1<=servings<=100: raise HTTPException(422,"Проверьте время приготовления и число порций")
        if len(description)>2000: raise HTTPException(422,"Заметка слишком длинная")
        ingredients=body.get("ingredients",[]);steps=body.get("steps",[])
        if not isinstance(ingredients,list) or len(ingredients)>100: raise HTTPException(422,"Некорректный список ингредиентов")
        if not isinstance(steps,list) or len(steps)>100: raise HTTPException(422,"Некорректный список шагов")
        clean_i=[]
        for item in ingredients:
            if not isinstance(item,(list,tuple)) or len(item)<2: continue
            title=" ".join(str(item[0]).split());unit=str(item[2] if len(item)>2 else "")[:30]
            if title: clean_i.append([title,item[1],unit])
        clean_s=[]
        for item in steps:
            if not isinstance(item,(list,tuple)) or not item: continue
            text=" ".join(str(item[0]).split())
            try: timer=int(item[1] or 0) if len(item)>1 else 0
            except (TypeError,ValueError): raise HTTPException(422,"Таймер шага должен быть числом минут")
            if text: clean_s.append([text,max(0,min(timer,1440))])
        if not clean_i: raise HTTPException(422,"Добавьте хотя бы один ингредиент")
        if not clean_s: raise HTTPException(422,"Добавьте хотя бы один шаг")
        photo=str(body.get("photo_data") or "") or None
        if photo and (not photo.startswith("data:image/") or len(photo)>4_300_000): raise HTTPException(422,"Фото должно быть изображением не больше 3 МБ")
        return name,category,minutes,servings,description,clean_i,clean_s,photo

    @app.get("/api/habits")
    async def list_habits():
        async with db.conn.execute("SELECT id,name,emoji,days_json,checks_json,result_mode,min_minutes,created_at,system_key FROM habits ORDER BY id") as c:
            rows = await c.fetchall()
        return [{"id": r["id"], "name": r["name"], "emoji": r["emoji"],
                 "days": json.loads(r["days_json"] or "{}"), "checks": json.loads(r["checks_json"] or "{}"),
                 "result_mode": r["result_mode"], "min_minutes": r["min_minutes"], "created_at": r["created_at"], "system_key": r["system_key"]} for r in rows]

    def validate_habit(body):
        name = str(body.get("name", "")).strip()
        emoji = str(body.get("emoji", "✨"))[:8]
        days = body.get("days", {})
        if not name or len(name) > 80: raise HTTPException(400, "Укажите название привычки (до 80 символов)")
        if not isinstance(days, dict) or not days or any(str(k) not in {str(i) for i in range(7)} or v not in ("required", "optional") for k,v in days.items()):
            raise HTTPException(400, "Выберите дни и их тип")
        result_mode = body.get("result_mode", "check")
        try: min_minutes = int(body.get("min_minutes", 30))
        except (TypeError, ValueError): raise HTTPException(400, "Минимальное время должно быть числом минут")
        if result_mode not in ("check", "time"): raise HTTPException(400, "Неизвестный способ отметки")
        if not 1 <= min_minutes <= 1440: raise HTTPException(400, "Минимальное время должно быть от 1 до 1440 минут")
        return name, emoji, days, result_mode, min_minutes

    @app.post("/api/habits")
    async def create_habit(request: Request):
        name, emoji, days, result_mode, min_minutes = validate_habit(await request.json()); now = datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            cur = await c.execute("INSERT INTO habits(name,emoji,days_json,created_at,updated_at,result_mode,min_minutes) VALUES(?,?,?,?,?,?,?)", (name,emoji,json.dumps(days,ensure_ascii=False),now,now,result_mode,min_minutes))
            hid = cur.lastrowid
        return {"id": hid, "name": name, "emoji": emoji, "days": days, "checks": {}, "result_mode": result_mode, "min_minutes": min_minutes}

    @app.patch("/api/habits/{habit_id}")
    async def update_habit(habit_id: int, request: Request):
        async with db.conn.execute("SELECT system_key FROM habits WHERE id=?",(habit_id,)) as c: existing=await c.fetchone()
        if existing and existing["system_key"]: raise HTTPException(403,"Системный трекер тренировок управляется планами")
        name, emoji, days, result_mode, min_minutes = validate_habit(await request.json()); now = datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c: cur = await c.execute("UPDATE habits SET name=?,emoji=?,days_json=?,result_mode=?,min_minutes=?,updated_at=? WHERE id=?",(name,emoji,json.dumps(days,ensure_ascii=False),result_mode,min_minutes,now,habit_id))
        if not cur.rowcount: raise HTTPException(404,"Привычка не найдена")
        return {"ok": True}

    @app.delete("/api/habits/{habit_id}")
    async def delete_habit(habit_id: int):
        async with db.conn.execute("SELECT system_key FROM habits WHERE id=?",(habit_id,)) as c: existing=await c.fetchone()
        if existing and existing["system_key"]: raise HTTPException(403,"Системный трекер тренировок управляется планами")
        async with db.transaction() as c: cur = await c.execute("DELETE FROM habits WHERE id=?",(habit_id,))
        if not cur.rowcount: raise HTTPException(404,"Привычка не найдена")
        return {"ok": True}

    @app.put("/api/habits/{habit_id}/checks/{day}")
    async def set_habit_check(habit_id: int, day: str, request: Request):
        try: date.fromisoformat(day)
        except ValueError: raise HTTPException(400,"Некорректная дата")
        body = await request.json()
        async with db.conn.execute("SELECT checks_json,result_mode,min_minutes FROM habits WHERE id=?",(habit_id,)) as c: row = await c.fetchone()
        if not row: raise HTTPException(404,"Привычка не найдена")
        checks = json.loads(row["checks_json"] or "{}")
        minutes = body.get("minutes")
        if row["result_mode"] == "time" and minutes is not None:
            try: minutes = int(minutes)
            except (TypeError, ValueError): raise HTTPException(400,"Введите целое количество минут")
            if minutes < 0 or minutes > 1440: raise HTTPException(400,"Время должно быть от 0 до 1440 минут")
            if minutes == 0: checks.pop(day, None); outcome = None
            else:
                outcome = "done" if minutes >= row["min_minutes"] else "partial"
                checks[day] = {"minutes": minutes, "result": outcome}
        elif bool(body.get("done")):
            checks[day] = True; outcome = "done"
        else:
            checks.pop(day, None); outcome = None
        async with db.transaction() as c: await c.execute("UPDATE habits SET checks_json=?,updated_at=? WHERE id=?",(json.dumps(checks),datetime.now().isoformat(timespec="seconds"),habit_id))
        return {"ok": True, "result": outcome, "minutes": minutes}

    # ── Утренняя сводка в Telegram ───────────────────────────────────────────
    @app.get("/api/notify/summary")
    async def get_summary_settings():
        cfg = await summary_service.get_notify_settings(db.conn)
        evening = await summary_service.get_evening_settings(db.conn)
        cfg["bot_available"] = bot is not None
        cfg["evening_enabled"] = evening["enabled"]
        cfg["evening_time"] = evening["time"]
        cfg["evening_schedule"] = evening["schedule"]
        return cfg

    @app.get("/api/notify/weather/search")
    async def search_weather_places(city: str = ""):
        query = " ".join(str(city or "").split())
        if len(query) > 80: raise HTTPException(422, "Название города слишком длинное (до 80 символов)")
        return {"results": await weather_service.search(query)}

    @app.patch("/api/notify/summary")
    async def update_summary_settings(request: Request):
        b = await request.json()
        cfg = await summary_service.get_notify_settings(db.conn)
        enabled = bool(b.get("enabled", cfg["enabled"]))
        schedule = dict(cfg["schedule"])
        if "schedule" in b:
            # Новый формат: {"0": "08:00", "6": "10:30", ...} — свой время для каждого дня.
            raw = b["schedule"]
            if not isinstance(raw, dict): raise HTTPException(422, "Расписание должно быть объектом «день: время»")
            schedule = {}
            for k, v in raw.items():
                if str(k) not in {"0","1","2","3","4","5","6"}: raise HTTPException(422, "Дни недели должны быть числами от 0 до 6")
                v = str(v).strip()
                if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v): raise HTTPException(422, "Время укажите в формате ЧЧ:ММ")
                schedule[str(k)] = v
        else:
            # Старый формат (совместимость): days + одно время на все дни.
            if "days" in b:
                days = b["days"]
                if not isinstance(days, list) or any(type(x) is not int or x < 0 or x > 6 for x in days): raise HTTPException(422, "Дни недели должны быть числами от 0 до 6")
                schedule = {str(d): schedule.get(str(d), cfg["time"]) for d in sorted(set(days))}
            if "time" in b:
                time_value = str(b["time"]).strip()
                if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time_value): raise HTTPException(422, "Время укажите в формате ЧЧ:ММ")
                schedule = {k: time_value for k in schedule}
        evening = await summary_service.get_evening_settings(db.conn)
        evening_enabled = bool(b.get("evening_enabled", evening["enabled"]))
        evening_schedule = dict(evening["schedule"])
        if "evening_schedule" in b:
            # Вечерний отчёт: своё время для каждого дня недели; дня нет — отчёта в этот день нет.
            raw = b["evening_schedule"]
            if not isinstance(raw, dict): raise HTTPException(422, "Расписание вечернего отчёта должно быть объектом «день: время»")
            evening_schedule = {}
            for k, v in raw.items():
                if str(k) not in {"0","1","2","3","4","5","6"}: raise HTTPException(422, "Дни недели должны быть числами от 0 до 6")
                v = str(v).strip()
                if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v): raise HTTPException(422, "Время вечернего отчёта укажите в формате ЧЧ:ММ")
                evening_schedule[str(k)] = v
        elif "evening_time" in b:
            evening_time = str(b["evening_time"]).strip()
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", evening_time): raise HTTPException(422, "Время вечерней сводки укажите в формате ЧЧ:ММ")
            evening_schedule = {str(d): evening_time for d in range(7)}  # старый формат: одно время для всех дней
        if evening_enabled and not evening_schedule: raise HTTPException(422, "Выберите хотя бы один день для вечернего отчёта")
        # Город для погоды: пустая строка — погоды в сводке нет. Непустой проверяем геокодером,
        # чтобы сразу сказать, что город не найден, а не получать ошибку каждое утро.
        weather_city, weather_coords = cfg["weather_city"], cfg["weather_coords"]
        if "weather_city" in b:
            query = " ".join(str(b["weather_city"] or "").split())
            if len(query) > 80: raise HTTPException(422, "Название города слишком длинное (до 80 символов)")
            if not query:
                weather_city, weather_coords = "", ""
            elif "weather_lat" in b and "weather_lon" in b:
                # Место уже выбрано из списка: сохраняем его координаты.
                point = weather_service.parse_coords(f"{b['weather_lat']},{b['weather_lon']}") if b["weather_lat"] is not None and b["weather_lon"] is not None else None
                if point is None: raise HTTPException(422, "Не удалось определить координаты места")
                weather_city, weather_coords = query, f"{point[0]:.5f},{point[1]:.5f}"
            else:
                found = await weather_service.search(query)
                if not found:
                    raise HTTPException(422, "Город не найден. Например: Липецк или Грязи, Липецкая область")
                if len(found) > 1:
                    raise HTTPException(409, "Найдено несколько городов с таким названием. Выберите нужный в списке.")
                weather_city = found[0]["label"]
                weather_coords = f"{found[0]['lat']:.5f},{found[0]['lon']:.5f}"
        async with db.transaction() as c:
            await summary_service.save_notify_settings(c, enabled=enabled, schedule=schedule)
            await summary_service.save_evening_settings(c, enabled=evening_enabled, schedule=evening_schedule)
            await summary_service.save_weather(c, weather_city, weather_coords)
        return {"ok": True}

    async def _send_now_api(kind: str):
        if bot is None: raise HTTPException(503, "Бот сейчас недоступен — сводка отправится по расписанию, когда он будет запущен")
        try:
            message_id, how = await summary_service.send_now(bot, db, settings, kind)
        except Exception as exc:
            logger.exception("Не удалось отправить сводку вручную (%s)", kind)
            raise HTTPException(502, f"Telegram не принял сообщение: {exc}")
        return {"ok": True, "result": how, "message_id": message_id}

    @app.post("/api/notify/summary/test")
    async def test_morning_summary():
        """Утренняя сводка прямо сейчас: присылает новое сообщение, старое удаляет."""
        return await _send_now_api("morning")

    @app.post("/api/notify/summary/evening/test")
    async def test_evening_summary():
        """Вечерний отчёт прямо сейчас: присылает новое сообщение, старое удаляет."""
        return await _send_now_api("evening")

    @app.get("/api/recipes")
    async def list_recipes():
        async with db.conn.execute("SELECT id,name,category,minutes,servings,description,ingredients_json,steps_json,created_at,updated_at FROM recipes ORDER BY name COLLATE NOCASE,id DESC") as c: return [recipe_payload(r) for r in await c.fetchall()]

    @app.post("/api/recipes")
    async def create_recipe(request:Request):
        body=await request.json();name,category,minutes,servings,description,ingredients,steps,photo=validate_recipe(body);now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            cur=await c.execute("INSERT INTO recipes(name,category,minutes,servings,description,ingredients_json,steps_json,photo_data,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",(name,category,minutes,servings,description,json.dumps(ingredients,ensure_ascii=False),json.dumps(steps,ensure_ascii=False),photo,now,now));rid=cur.lastrowid
        async with db.conn.execute("SELECT * FROM recipes WHERE id=?",(rid,)) as c: return recipe_payload(await c.fetchone())

    @app.get("/api/recipes/{recipe_id}")
    async def get_recipe(recipe_id:int):
        async with db.conn.execute("SELECT * FROM recipes WHERE id=?",(recipe_id,)) as c: row=await c.fetchone()
        if not row: raise HTTPException(404,"Рецепт не найден")
        return recipe_payload(row)

    @app.patch("/api/recipes/{recipe_id}")
    async def update_recipe(recipe_id:int,request:Request):
        body=await request.json();name,category,minutes,servings,description,ingredients,steps,photo=validate_recipe(body);now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c: cur=await c.execute("UPDATE recipes SET name=?,category=?,minutes=?,servings=?,description=?,ingredients_json=?,steps_json=?,photo_data=?,updated_at=? WHERE id=?",(name,category,minutes,servings,description,json.dumps(ingredients,ensure_ascii=False),json.dumps(steps,ensure_ascii=False),photo,now,recipe_id))
        if not cur.rowcount: raise HTTPException(404,"Рецепт не найден")
        return {"ok":True}

    @app.delete("/api/recipes/{recipe_id}")
    async def delete_recipe(recipe_id:int):
        async with db.transaction() as c: cur=await c.execute("DELETE FROM recipes WHERE id=?",(recipe_id,))
        if not cur.rowcount: raise HTTPException(404,"Рецепт не найден")
        return {"ok":True}

    def guitar_song_payload(row):
        item = dict(row)
        item["chords"] = json.loads(item.pop("chords_json") or "[]")
        return item

    def validate_guitar_song(body, old=None):
        old = old or {}
        title = " ".join(str(body.get("title", old.get("title", ""))).split())
        artist = " ".join(str(body.get("artist", old.get("artist", ""))).split())
        lyrics = str(body.get("lyrics", old.get("lyrics", ""))).strip()
        notes = str(body.get("notes", old.get("notes", ""))).strip()
        raw_chords = body.get("chords", old.get("chords", []))
        if isinstance(raw_chords, str):
            raw_chords = [part.strip() for part in raw_chords.split(",")]
        if not isinstance(raw_chords, list) or len(raw_chords) > 80:
            raise HTTPException(422, "Добавьте не больше 80 аккордов")
        chords = []
        for chord in raw_chords:
            name = " ".join(str(chord).split())
            if name and len(name) > 16:
                raise HTTPException(422, "Название аккорда слишком длинное")
            if name:
                chords.append(name)
        try:
            capo = int(body.get("capo", old.get("capo", 0)))
            transpose = int(body.get("transpose", old.get("transpose", 0)))
        except (TypeError, ValueError):
            raise HTTPException(422, "Capo и транспонирование должны быть числами")
        if not title or len(title) > 160:
            raise HTTPException(422, "Введите название песни (до 160 символов)")
        if len(artist) > 160:
            raise HTTPException(422, "Имя исполнителя не должно превышать 160 символов")
        if len(lyrics) > 30000:
            raise HTTPException(422, "Текст песни слишком длинный (максимум 30000 символов)")
        if len(notes) > 3000:
            raise HTTPException(422, "Примечание слишком длинное (максимум 3000 символов)")
        if not 0 <= capo <= 12 or not -24 <= transpose <= 24:
            raise HTTPException(422, "Capo должен быть от 0 до 12, транспонирование от −24 до +24")
        return title, artist, chords, lyrics, notes, capo, transpose

    @app.get("/api/guitar/songs")
    async def list_guitar_songs():
        async with db.conn.execute(
            "SELECT * FROM guitar_songs ORDER BY title COLLATE NOCASE, id DESC"
        ) as c:
            return [guitar_song_payload(row) for row in await c.fetchall()]

    @app.post("/api/guitar/songs")
    async def create_guitar_song(request: Request):
        body = await request.json()
        title, artist, chords, lyrics, notes, capo, transpose = validate_guitar_song(body)
        now = datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            cur = await c.execute(
                "INSERT INTO guitar_songs(title,artist,chords_json,lyrics,notes,capo,transpose,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (title, artist, json.dumps(chords, ensure_ascii=False), lyrics, notes, capo, transpose, now, now),
            )
            song_id = cur.lastrowid
        async with db.conn.execute("SELECT * FROM guitar_songs WHERE id=?", (song_id,)) as c:
            return guitar_song_payload(await c.fetchone())

    @app.patch("/api/guitar/songs/{song_id}")
    async def update_guitar_song(song_id: int, request: Request):
        async with db.conn.execute("SELECT * FROM guitar_songs WHERE id=?", (song_id,)) as c:
            row = await c.fetchone()
        if not row:
            raise HTTPException(404, "Песня не найдена")
        old = guitar_song_payload(row)
        body = await request.json()
        title, artist, chords, lyrics, notes, capo, transpose = validate_guitar_song(body, old)
        now = datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            await c.execute(
                "UPDATE guitar_songs SET title=?,artist=?,chords_json=?,lyrics=?,notes=?,capo=?,transpose=?,updated_at=? WHERE id=?",
                (title, artist, json.dumps(chords, ensure_ascii=False), lyrics, notes, capo, transpose, now, song_id),
            )
        # Возвращаем полную запись, как POST: фронтенд кладёт ответ прямо в список песен.
        async with db.conn.execute("SELECT * FROM guitar_songs WHERE id=?", (song_id,)) as c:
            return guitar_song_payload(await c.fetchone())

    @app.delete("/api/guitar/songs/{song_id}")
    async def delete_guitar_song(song_id: int):
        async with db.transaction() as c:
            cur = await c.execute("DELETE FROM guitar_songs WHERE id=?", (song_id,))
        if not cur.rowcount:
            raise HTTPException(404, "Песня не найдена")
        return {"ok": True}

    @app.get("/api/people")
    async def get_people():
        async with db.conn.execute("SELECT id,name,received,debt FROM people ORDER BY name COLLATE NOCASE") as c: return [dict(r) for r in await c.fetchall()]

    @app.post("/api/people")
    async def add_person(request: Request):
        b=await request.json(); name=" ".join(str(b.get("name","")).split())
        if not name or len(name)>120: raise HTTPException(422,"Введите имя клиента")
        async with db.transaction() as c: pid=await people_db.add(c,name)
        return {"id":pid,"name":name}

    @app.patch("/api/people/{pid}")
    async def rename_person(pid:int, request:Request):
        b=await request.json(); name=" ".join(str(b.get("name","")).split())
        if not name or len(name)>120: raise HTTPException(422,"Введите имя клиента")
        async with db.transaction() as c:
            old=await people_db.get(c,pid)
            ok=await people_db.rename(c,pid,name)
            # оплаты клиента в «Финансах» названы «… — Имя»: переименовываем и их, чтобы связь с клиентом не пропала
            if ok and old and old.name!=name: await tx_db.rename_person_titles(c,old.name,name)
        if not ok: raise HTTPException(404,"Клиент не найден")
        return {"ok":True}

    @app.delete("/api/people/{pid}")
    async def delete_person(pid:int):
        try:
            async with db.transaction() as c: ok=await people_db.delete(c,pid)
        except Exception as e:
            if e.__class__.__name__ == "PersonHasWorksError": raise HTTPException(409,"Нельзя удалить клиента, пока у него есть работы")
            raise
        if not ok: raise HTTPException(404,"Клиент не найден")
        return {"ok":True}

    @app.patch("/api/people/{pid}/debt")
    async def edit_debt(pid:int,request:Request):
        b=await request.json()
        debt=_cents(b.get("debt"))
        if not await people_service.set_debt(db,pid,debt): raise HTTPException(404,"Клиент не найден")
        return {"ok":True,"debt":str(debt)}

    @app.post("/api/people/{pid}/pay-debt")
    async def pay_debt(pid:int,request:Request):
        b=await request.json()
        try:
            method=PaymentMethod(b.get("method","cash")); amount=None if b.get("amount") in (None,"") else _cents(b["amount"],allow_zero=False)
            key=await fin_key(request)
            result=await people_service.pay_debt(db,pid,method,amount,finance_key=key)
        except (ValueError,KeyError) as e: raise HTTPException(422,str(e))
        return {"received":str(result.received),"debt":str(result.debt_after)}

    @app.post("/api/people/{pid}/pay-all")
    async def pay_all(pid:int,request:Request):
        b=await request.json(); method=PaymentMethod(b.get("method","cash"))
        key=await fin_key(request)
        try: result=await people_service.mark_all_paid(db,pid,method,finance_key=key)
        except ValueError as e: raise HTTPException(409,str(e))
        return {"count":result.paid_works,"received":str(result.received)}

    @app.post("/api/people/{pid}/delete-finished-works")
    async def delete_finished_works(pid:int):
        try: removed=await people_service.delete_all_works(db,pid)
        except ValueError as e: raise HTTPException(409,str(e))
        for w in removed:
            if w.file_path: settings.resolve_path(w.file_path).unlink(missing_ok=True)
        return {"deleted":len(removed)}

    @app.get("/api/printer/settings")
    async def get_printer_settings():
        s=await printer_settings_db.get(db.conn)
        return {"price_per_page":str(s.price_per_page),"mode":s.mode.value}

    @app.patch("/api/printer/settings")
    async def set_printer_settings(request:Request):
        b=await request.json()
        try: mode=PriceMode(b.get("mode","auto")); price=_cents(b.get("price_per_page"),allow_zero=False)
        except (ValueError,TypeError): raise HTTPException(422,"Проверьте цену и режим")
        async with db.transaction() as c:
            await printer_settings_db.set_price_per_page(c,price)
            await printer_settings_db.set_mode(c,mode)
        return {"ok":True}

    @app.get("/api/works")
    async def get_works(person_id:int|None=None, status:str="all"):
        where=[]; args=[]
        if person_id is not None: where.append("w.person_id=?");args.append(person_id)
        if status=="unpaid":where.append("w.is_paid=0")
        elif status=="unprinted":where.append("w.is_printed=0")
        sql="SELECT w.id,w.title,w.person_id,p.name person,w.pages,w.price,w.is_printed,w.is_paid,w.paid_amount,w.created_at FROM works w JOIN people p ON p.id=w.person_id"
        if where:sql+=" WHERE "+" AND ".join(where)
        sql+=" ORDER BY w.id DESC LIMIT 500"
        async with db.conn.execute(sql,args) as c:return [dict(r) for r in await c.fetchall()]

    @app.post("/api/works")
    async def add_work(person_id:int=Form(...), title:str=Form(""), price:str=Form(""), pdf:UploadFile=File(...)):
        filename=Path(pdf.filename or "work.pdf").name
        name=(title or filename).strip()[:200]
        if not filename.lower().endswith(".pdf"):raise HTTPException(422,"Загрузите PDF")
        data=await pdf.read(MAX_UPLOAD+1)
        if len(data)>MAX_UPLOAD:raise HTTPException(413,"PDF больше 25 МБ")
        try: pages=len(PdfReader(__import__('io').BytesIO(data)).pages)
        except Exception:raise HTTPException(422,"Файл не является корректным PDF")
        p=await people_db.get(db.conn,person_id)
        if p is None:raise HTTPException(404,"Клиент не найден")
        dest=settings.storage_dir/f"{uuid.uuid4().hex}.pdf";dest.write_bytes(data)
        ps=await printer_settings_db.get(db.conn)
        if ps.mode is PriceMode.AUTO: total=ps.price_per_page*pages
        elif not price.strip(): dest.unlink(missing_ok=True); raise HTTPException(422,"Для ручного режима укажите цену")
        elif ps.mode is PriceMode.MANUAL_SHEET: total=_cents(price)*pages
        else: total=_cents(price)
        try:wid=await work_service.add_work(db,person_id=person_id,title=name,file_path=str(dest.relative_to(settings.base_dir)),pages=pages,price=total)
        except Exception:
            dest.unlink(missing_ok=True);raise
        return {"id":wid,"pages":pages}

    @app.post("/api/works/{wid}/printed")
    async def printed(wid:int,request:Request):
        b=await request.json(); result=await (work_service.mark_printed(db,wid) if b.get("printed") else work_service.mark_unprinted(db,wid))
        if result is None:raise HTTPException(404,"Работа не найдена")
        return {"ok":True}

    @app.post("/api/works/{wid}/paid")
    async def paid(wid:int,request:Request):
        b=await request.json(); amount=None if b.get("amount") in (None,"") else _cents(b["amount"])
        method=None if b.get("method") in (None,"") else PaymentMethod(b["method"])
        key=await fin_key(request)
        try:r=await work_service.mark_paid(db,wid,method,amount,finance_key=key)
        except (ValueError,KeyError) as e:raise HTTPException(422,str(e))
        if r is None:raise HTTPException(404,"Работа не найдена")
        return {"ok":True,"received":str(r.received),"already_paid":r.already_paid}

    @app.delete("/api/works/{wid}/paid")
    async def unpay(wid:int):
        r=await work_service.unmark_paid(db,wid)
        if r is None:raise HTTPException(404,"Работа не найдена")
        return {"ok":True}

    @app.delete("/api/works/{wid}")
    async def delete_work(wid:int):
        w=await work_service.delete_work(db,wid)
        if w is None:raise HTTPException(404,"Работа не найдена")
        if w.file_path:settings.resolve_path(w.file_path).unlink(missing_ok=True)
        return {"ok":True}

    @app.get("/api/works/{wid}/pdf")
    async def get_pdf(wid:int):
        return await _pdf_response(wid)

    @app.get("/api/works/{wid}/pdf-link")
    async def get_pdf_link(wid:int):
        w=await works_db.get(db.conn,wid)
        if w is None:raise HTTPException(404,"Работа не найдена")
        return {"url":"/dl/"+make_download_token(dl_secret,"pdf",wid),"name":_safe_filename(w.title,".pdf")}

    @app.get("/api/printer/expenses")
    async def printer_expenses(request:Request):
        key=await fin_key(request)
        async with db.conn.execute("SELECT id,custom_title description,amount,method,created_at FROM transactions WHERE kind='expense' AND category='printer' ORDER BY created_at DESC,id DESC LIMIT 300") as c: rows=[dict(r) for r in await c.fetchall()]
        for r in rows: r["amount"]=dec_amount(key,r["amount"])
        return rows

    @app.post("/api/printer/expenses")
    async def add_printer_expense(request:Request):
        b=await request.json(); title=" ".join(str(b.get("description","")).split())
        if not title: raise HTTPException(422,"Введите описание расхода")
        try: amount=_cents(b.get("amount"),allow_zero=False); method=PaymentMethod(b.get("method","cash"))
        except ValueError as e: raise HTTPException(422,"Проверьте сумму и способ оплаты") from e
        key=await fin_key(request)
        eid=await expense_service.add_printer_expense(db,title,amount,method,finance_key=key)
        return {"id":eid}

    @app.patch("/api/printer/expenses/{eid}")
    async def edit_printer_expense(eid:int,request:Request):
        b=await request.json()
        try: amount=_cents(b.get("amount"),allow_zero=False)
        except ValueError as e: raise HTTPException(422,"Некорректная сумма") from e
        key=await fin_key(request)
        ok=await expense_service.update_printer_expense(db,eid,str(b.get("description","")).strip(),amount,finance_key=key)
        if not ok: raise HTTPException(404,"Расход не найден")
        return {"ok":True}

    @app.delete("/api/printer/expenses/{eid}")
    async def delete_printer_expense(eid:int,request:Request):
        await fin_key(request)
        async with db.transaction() as c:
            cur=await c.execute("DELETE FROM transactions WHERE id=? AND kind='expense' AND category='printer'",(eid,))
        if not cur.rowcount: raise HTTPException(404,"Расход не найден")
        return {"ok":True}

    async def _people_skip_sql(excluded_people:str)->tuple[str,list]:
        """SQL-условие «не учитывать доходы выбранных клиентов принтера».

        Оплата работы, погашение долга и аванс пишутся в «Финансы» с названием «… — Имя клиента»,
        поэтому клиент определяется по этому окончанию. Расходы принтера и операции других
        категорий к клиентам не относятся и не отфильтровываются."""
        ids=[int(x) for x in excluded_people.split(",") if x.strip().isdigit()]
        if not ids: return "",[]
        async with db.conn.execute("SELECT name FROM people WHERE id IN ("+",".join("?"*len(ids))+")",ids) as c: names=[r["name"] for r in await c.fetchall()]
        sql="";args=[]
        for name in names:
            suffix=" — "+name
            sql+=" AND NOT (kind='income' AND category='printer' AND length(COALESCE(custom_title,''))>=? AND substr(custom_title,-?)=?)"
            args+=[len(suffix),len(suffix),suffix]
        return sql,args

    async def _movement_rows(start, end, month, key):
        """Пополнения вкладов (операция «Вклад») — как доход отдельной категорией deposit_topup.
        Переводы в ленту операций не попадают. Строки только для чтения и удаления."""
        sql="SELECT id,kind,src,dst,amount,created_at FROM finance_movements WHERE kind='deposit'";args=[]
        if start: sql+=" AND substr(created_at,1,10)>=?";args.append(start)
        if end: sql+=" AND substr(created_at,1,10)<=?";args.append(end)
        if not start and not end and month: sql+=" AND substr(created_at,1,7)=?";args.append(month)
        async with db.conn.execute("SELECT id,name FROM finance_accounts WHERE kind='deposit'") as c:
            deposit_names={str(r["id"]):r["name"] for r in await c.fetchall()}
        out=[]
        async with db.conn.execute(sql,args) as c: rows=await c.fetchall()
        for r in rows:
            ref=r["dst"] or ""
            name=deposit_names.get(ref[8:], "?") if ref.startswith("deposit:") else "?"
            out.append({"id":f"m{r['id']}","kind":"income","method":None,"category":"deposit_topup",
                        "custom_title":f"Пополнение вклада «{name}»","amount":dec_amount(key,r["amount"]),
                        "created_at":r["created_at"],"source":"movement"})
        return out

    @app.get("/api/transactions")
    async def get_transactions(request:Request, month:str|None=None, kind:str|None=None, start:str|None=None, end:str|None=None,
                               category:str|None=None, title:str|None=None, excluded:str="", excluded_people:str=""):
        """Операции за месяц (month) или за период (start/end включительно, можно только одну границу).
        category — одна категория, title — название «Другого» (как в статистике), excluded — отключённые категории,
        excluded_people — id клиентов принтера, чьи оплаты не учитываются."""
        sql="SELECT id,kind,method,category,custom_title,amount,created_at FROM transactions WHERE 1=1";args=[]
        if start or end:
            try:
                if start:date.fromisoformat(start)
                if end:date.fromisoformat(end)
            except ValueError:raise HTTPException(422,"Неверный формат периода")
            if start:sql+=" AND substr(created_at,1,10)>=?";args.append(start)
            if end:sql+=" AND substr(created_at,1,10)<=?";args.append(end)
        elif month:sql+=" AND substr(created_at,1,7)=?";args.append(month)
        if kind in ("income","expense"):sql+=" AND kind=?";args.append(kind)
        if category:sql+=" AND category=?";args.append(category)
        if title is not None:sql+=" AND (CASE WHEN category='printer' THEN '' ELSE COALESCE(custom_title,'') END)=?";args.append(title)
        known={c.value for c in Category}
        skip=[x for x in excluded.split(",") if x in known]
        if skip:sql+=" AND category NOT IN ("+",".join("?"*len(skip))+")";args+=skip
        psql,pargs=await _people_skip_sql(excluded_people);sql+=psql;args+=pargs
        sql+=" ORDER BY created_at DESC,id DESC LIMIT 500"
        key=await fin_key(request)
        async with db.conn.execute(sql,args) as c: rows=[dict(r) for r in await c.fetchall()]
        for r in rows: r["amount"]=dec_amount(key,r["amount"])
        # Пополнения вкладов — это доход категории deposit_topup: видны во «Все» и в «Доходы»,
        # скрываются фильтром категории, «Расходы», категорией принтера и своим исключением.
        excluded_set={x for x in excluded.split(",") if x}
        if kind!="expense" and (not category or category=="deposit_topup") and title in (None,"") and "deposit_topup" not in excluded_set:
            rows=rows+await _movement_rows(start,end,month,key)
            rows.sort(key=lambda r:r["created_at"],reverse=True)
            rows=rows[:500]
        return rows

    @app.post("/api/transactions")
    async def add_transaction(request:Request):
        b=await request.json()
        try:
            kind=TransactionKind(b["kind"]);method=PaymentMethod(b["method"]);category=Category(b["category"])
            amount=_cents(b["amount"],allow_zero=False)
            title=str(b.get("title","")).strip() or None
            if category is Category.OTHER and not title: raise HTTPException(422,"Укажите название для категории «Другое»")
            if category is not Category.OTHER: title=None
            key=await fin_key(request)
            tid=await finance_service.add_transaction(db,kind=kind,method=method,category=category,custom_title=title,amount=amount,finance_key=key)
        except (KeyError,ValueError) as e:raise HTTPException(422,str(e))
        return {"id":tid}

    @app.patch("/api/transactions/{tid}")
    async def edit_transaction(tid:int,request:Request):
        b=await request.json()
        key=await fin_key(request)
        async with db.conn.execute("SELECT category,custom_title,created_at FROM transactions WHERE id=?",(tid,)) as c: current=await c.fetchone()
        if current is None: raise HTTPException(404,"Операция не найдена")
        try:
            if "amount" in b:
                async with db.transaction() as c: await tx_db.set_amount(c,tid,_cents(b["amount"],allow_zero=False),finance_key=key)
            if "method" in b:
                method=PaymentMethod(b["method"])
                async with db.transaction() as c: await tx_db.set_method(c,tid,method)
            if "category" in b:
                # Название хранится только у «Другое»; при смене на другую категорию
                # оно сбрасывается, а у неизменной категории остаётся прежним.
                category=Category(b["category"]);title=str(b.get("title","")).strip() or None
                if not (category is not Category.OTHER and category.value==current["category"]):
                    title=title if category is Category.OTHER else None
                    async with db.transaction() as c: await tx_db.set_category(c,tid,category,title)
            if "date" in b:
                new_date=date.fromisoformat(b["date"])
                ensure_not_future(new_date)
                old_time=datetime.fromisoformat(current["created_at"]).time()
                async with db.transaction() as c: await tx_db.set_created_at(c,tid,datetime.combine(new_date,old_time))
        except (ValueError,KeyError) as e: raise HTTPException(422,str(e))
        return {"ok":True}

    @app.delete("/api/transactions/{tid}")
    async def delete_transaction(tid:int,request:Request):
        await fin_key(request)
        async with db.transaction() as c: cur=await c.execute("DELETE FROM transactions WHERE id=?",(tid,))
        if not cur.rowcount:raise HTTPException(404,"Операция не найдена")
        return {"ok":True}

    # ── Свои категории финансов ──────────────────────────────────────────────
    # Операция с своей категорией хранится как category='other' и custom_title=<название
    # категории>: так не нужно менять жёсткое CHECK-ограничение в таблице transactions,
    # а статистика уже умеет различать «Другое» по названию.
    BUILTIN_CATEGORY_NAMES={"Магазины","Квартира","Подписки","Стипендия","Пенсия","Ozon папа","Ozon мама","Принтер","Другое"}

    def finance_category_payload(row):
        return {"id":row["id"],"name":row["name"],"emoji":row["emoji"],"kind":row["kind"]}

    def validate_finance_category(b):
        name=" ".join(str(b.get("name","")).split()); emoji=str(b.get("emoji","🏷️")).strip()[:8] or "🏷️"; kind=str(b.get("kind","both"))
        if not name or len(name)>30: raise HTTPException(422,"Название категории: от 1 до 30 символов")
        if kind not in {"expense","income","both"}: raise HTTPException(422,"Тип категории: expense, income или both")
        return name,emoji,kind

    async def ensure_category_name_free(name, exclude_id=None):
        # SQLite NOCASE складывает только латиницу, поэтому сравниваем регистр сами.
        lowered=name.lower()
        if lowered in {n.lower() for n in BUILTIN_CATEGORY_NAMES}: raise HTTPException(422,"Такая категория уже есть среди встроенных")
        async with db.conn.execute("SELECT id,name FROM finance_categories") as c: rows=await c.fetchall()
        if any(r["name"].lower()==lowered and r["id"]!=exclude_id for r in rows): raise HTTPException(422,"Категория с таким названием уже существует")

    @app.get("/api/finance/categories")
    async def list_finance_categories():
        async with db.conn.execute("SELECT id,name,emoji,kind FROM finance_categories ORDER BY id") as c: return [finance_category_payload(r) for r in await c.fetchall()]

    @app.post("/api/finance/categories")
    async def create_finance_category(request:Request):
        b=await request.json(); name,emoji,kind=validate_finance_category(b)
        await ensure_category_name_free(name)
        now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            cur=await c.execute("INSERT INTO finance_categories(name,emoji,kind,created_at) VALUES(?,?,?,?)",(name,emoji,kind,now)); cid=cur.lastrowid
        async with db.conn.execute("SELECT id,name,emoji,kind FROM finance_categories WHERE id=?",(cid,)) as c: return finance_category_payload(await c.fetchone())

    @app.patch("/api/finance/categories/{cid}")
    async def update_finance_category(cid:int,request:Request):
        async with db.conn.execute("SELECT id,name,emoji,kind FROM finance_categories WHERE id=?",(cid,)) as c: old=await c.fetchone()
        if not old: raise HTTPException(404,"Категория не найдена")
        b=await request.json(); merged={**finance_category_payload(old),**b}; name,emoji,kind=validate_finance_category(merged)
        await ensure_category_name_free(name,exclude_id=cid)
        async with db.transaction() as c:
            await c.execute("UPDATE finance_categories SET name=?,emoji=?,kind=? WHERE id=?",(name,emoji,kind,cid))
            # Переименование категории обновляет и названия уже записанных операций.
            if name!=old["name"]: await c.execute("UPDATE transactions SET custom_title=? WHERE category='other' AND custom_title=?",(name,old["name"]))
        return {"ok":True}

    @app.delete("/api/finance/categories/{cid}")
    async def delete_finance_category(cid:int):
        # Операции не удаляются: они остаются как «Другое» с прежним названием.
        async with db.transaction() as c: cur=await c.execute("DELETE FROM finance_categories WHERE id=?",(cid,))
        if not cur.rowcount: raise HTTPException(404,"Категория не найдена")
        return {"ok":True}

    # ── Защита сумм PIN-кодом: включение, параметры, смена PIN, сброс ────────
    # PIN знает только пользователь. Браузер выводит из PIN ключ KEK (PBKDF2),
    # им расшифровывает MK (wrapped_key из БД) и шлёт MK в заголовке
    # X-Finance-Key. Сервер MK не хранит: в БД лежат соль, обёрнутый ключ
    # и verifier. При включении защиты существующие открытые суммы перешифровываются.
    @app.get("/api/finance/crypto/status")
    async def crypto_status(request:Request):
        row=await crypto_row()
        if row is None: return {"setup":False,"unlocked":False}
        return {"setup":True,"unlocked":await fin_key_from_request(request) is not None}

    @app.get("/api/finance/crypto/params")
    async def crypto_params():
        row=await crypto_row()
        if row is None: raise HTTPException(404,"Защита сумм не включена")
        return {"salt":row["salt"],"iterations":row["iterations"],"wrapped_key":row["wrapped_key"],"verifier":row["verifier"]}

    @app.post("/api/finance/crypto/setup")
    async def crypto_setup(request:Request):
        if await crypto_row() is not None: raise HTTPException(409,"Защита уже включена")
        b=await request.json()
        try: key=base64.b64decode(str(b.get("key","")),validate=True)
        except (ValueError,TypeError): raise HTTPException(422,"Некорректный ключ")
        if len(key)!=32: raise HTTPException(422,"Некорректный ключ")
        salt=str(b.get("salt",""));wrapped=str(b.get("wrapped_key",""));verifier=str(b.get("verifier",""))
        iterations=b.get("iterations")
        if not fin_crypto.is_valid_salt(salt) or not fin_crypto.is_valid_blob(wrapped) or not fin_crypto.is_valid_blob(verifier): raise HTTPException(422,"Некорректные параметры защиты")
        if not isinstance(iterations,int) or not (100000<=iterations<=5000000): raise HTTPException(422,"Некорректные параметры защиты")
        if not fin_crypto.verify_key(verifier,key): raise HTTPException(422,"Ключ не проходит проверку")
        now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            # Перешифровываем существующие открытые суммы; «lost» не трогаем.
            for table in ("transactions","finance_accounts","finance_movements"):
                async with c.execute(f"SELECT id,amount FROM {table}") as q: rows=await q.fetchall()
                for r in rows:
                    if isinstance(r["amount"],int):
                        await c.execute(f"UPDATE {table} SET amount=? WHERE id=?",(fin_crypto.encrypt_amount(key,r["amount"]),r["id"]))
            await c.execute("INSERT INTO finance_crypto(id,salt,iterations,wrapped_key,verifier,created_at) VALUES(1,?,?,?,?,?)",(salt,iterations,wrapped,verifier,now))
        # В старых страницах файла могли остаться открытые суммы — сжимаем базу.
        await db.vacuum()
        return {"ok":True}

    @app.post("/api/finance/crypto/change-pin")
    async def crypto_change_pin(request:Request):
        key=await fin_key(request)
        if key is None: raise HTTPException(409,"Защита не включена")
        b=await request.json()
        salt=str(b.get("salt",""));wrapped=str(b.get("wrapped_key",""));verifier=str(b.get("verifier",""))
        iterations=b.get("iterations")
        if not fin_crypto.is_valid_salt(salt) or not fin_crypto.is_valid_blob(wrapped) or not fin_crypto.is_valid_blob(verifier): raise HTTPException(422,"Некорректные параметры защиты")
        if not isinstance(iterations,int) or not (100000<=iterations<=5000000): raise HTTPException(422,"Некорректные параметры защиты")
        # MK прежний — новый verifier обязан расшифровываться тем же ключом.
        if not fin_crypto.verify_key(verifier,key): raise HTTPException(422,"Ключ не проходит проверку")
        async with db.transaction() as c:
            await c.execute("UPDATE finance_crypto SET salt=?,iterations=?,wrapped_key=?,verifier=? WHERE id=1",(salt,iterations,wrapped,verifier))
        return {"ok":True}

    @app.post("/api/finance/crypto/reset")
    async def crypto_reset(request:Request):
        # Сброс — для случая «забыли PIN и ключ восстановления»: работает без
        # ключа (аутентификация — тот же Telegram admin, что и всегда),
        # но требует явного подтверждения. Все зашифрованные суммы теряются.
        b=await request.json()
        if b.get("confirm")!="reset": raise HTTPException(422,"Подтвердите сброс")
        if await crypto_row() is None: raise HTTPException(409,"Защита не включена")
        async with db.transaction() as c:
            await c.execute("DELETE FROM finance_crypto WHERE id=1")
            await c.execute("UPDATE transactions SET amount=? WHERE amount LIKE 'enc:v1:%'",(fin_crypto.LOST_MARK,))
            await c.execute("UPDATE finance_accounts SET amount=? WHERE amount LIKE 'enc:v1:%'",(fin_crypto.LOST_MARK,))
            await c.execute("UPDATE finance_movements SET amount=? WHERE amount LIKE 'enc:v1:%'",(fin_crypto.LOST_MARK,))
        await db.vacuum()
        return {"ok":True}

    # ── Балансы: наличные, карта и вклады ────────────────────────────────────
    # Пользователь задаёт текущий баланс в момент времени T (updated_at). Дальше
    # текущий баланс = заданная сумма + доходы − расходы, записанные ПОСЛЕ T:
    # наличные меняются от операций 'cash', карта — от операций 'cashless'.
    # Вклады ведутся вручную и операциями не меняются. Суммы хранятся в копейках.
    async def balance_current(method, row, key, ref):
        """Текущий баланс = заданная сумма + доходы − расходы + переводы/пополнения после updated_at.

        method — способ оплаты операций (None для вкладов); ref — счёт в движениях:
        'cash', 'card' или 'deposit:<id>'."""
        if row is None: return None
        base=dec_amount(key,row["amount"])
        if base is None: return None
        delta=0
        if method is not None:
            async with db.conn.execute("SELECT kind,amount FROM transactions WHERE method=? AND created_at>?",(method,row["updated_at"])) as c:
                for r in await c.fetchall():
                    value=dec_amount(key,r["amount"])
                    if value is None: continue
                    delta+=value if r["kind"]=="income" else -value
        async with db.conn.execute("SELECT src,dst,amount FROM finance_movements WHERE (src=? OR dst=?) AND created_at>?",(ref,ref,row["updated_at"])) as c:
            for r in await c.fetchall():
                value=dec_amount(key,r["amount"])
                if value is None: continue
                if r["dst"]==ref: delta+=value
                if r["src"]==ref: delta-=value
        return base+delta

    @app.get("/api/finance/balances")
    async def get_balances(request:Request):
        key=await fin_key(request)
        async with db.conn.execute("SELECT id,kind,name,amount,updated_at FROM finance_accounts ORDER BY id") as c: rows=await c.fetchall()
        cash=next((r for r in rows if r["kind"]=="cash"),None)
        card=next((r for r in rows if r["kind"]=="card"),None)
        deposits=[r for r in rows if r["kind"]=="deposit"]
        cash_cur=await balance_current("cash",cash,key,"cash")
        card_cur=await balance_current("cashless",card,key,"card")
        dep_list=[{"id":r["id"],"name":r["name"],"amount":await balance_current(None,r,key,f"deposit:{r['id']}")} for r in deposits]
        dep_sum=sum(d["amount"] or 0 for d in dep_list)
        card_total=None if card_cur is None and not deposits else (card_cur or 0)+dep_sum
        return {
            "cash":{"set":cash is not None,"amount":dec_amount(key,cash["amount"]) if cash else None,"current":cash_cur,"updated_at":cash["updated_at"] if cash else None},
            "card":{"set":card is not None,"amount":dec_amount(key,card["amount"]) if card else None,"current":card_cur,"updated_at":card["updated_at"] if card else None},
            "deposits":dep_list,
            "totals":{"cash":cash_cur,"card":card_cur,"card_total":card_total,"deposits":dep_sum,
                      "total":(cash_cur or 0)+(card_total or 0),
                      "configured":cash is not None or card is not None or bool(deposits)},
        }

    @app.put("/api/finance/balances")
    async def set_balances(request:Request):
        b=await request.json(); now=datetime.now().isoformat(timespec="seconds"); updates={}
        for key,kind in (("cash","cash"),("card","card")):
            if key in b:
                if b[key] in (None,""): raise HTTPException(422,"Введите сумму баланса")
                updates[kind]=to_cents(_cents(b[key]))
        if not updates: raise HTTPException(422,"Укажите баланс наличных или карты")
        key=await fin_key(request)
        async with db.transaction() as c:
            for kind,amount in updates.items():
                stored=fin_crypto.encrypt_amount(key,amount)
                async with c.execute("SELECT id FROM finance_accounts WHERE kind=?",(kind,)) as q: row=await q.fetchone()
                if row: await c.execute("UPDATE finance_accounts SET amount=?,updated_at=? WHERE id=?",(stored,now,row["id"]))
                else: await c.execute("INSERT INTO finance_accounts(kind,name,amount,updated_at) VALUES(?,?,?,?)",(kind,"",stored,now))
        return {"ok":True}

    @app.post("/api/finance/deposits")
    async def add_deposit(request:Request):
        b=await request.json(); name=" ".join(str(b.get("name","")).split())
        if not name or len(name)>40: raise HTTPException(422,"Название вклада: от 1 до 40 символов")
        amount=to_cents(_cents(b.get("amount",0)))
        if amount<0: raise HTTPException(422,"Сумма вклада не может быть отрицательной")
        key=await fin_key(request)
        now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            cur=await c.execute("INSERT INTO finance_accounts(kind,name,amount,updated_at) VALUES('deposit',?,?,?)",(name,fin_crypto.encrypt_amount(key,amount),now)); did=cur.lastrowid
        return {"id":did,"name":name,"amount":amount}

    @app.patch("/api/finance/deposits/{did}")
    async def update_deposit(did:int,request:Request):
        key=await fin_key(request)
        async with db.conn.execute("SELECT id,kind,name,amount FROM finance_accounts WHERE id=?",(did,)) as c: old=await c.fetchone()
        if not old or old["kind"]!="deposit": raise HTTPException(404,"Вклад не найден")
        b=await request.json(); name=" ".join(str(b.get("name",old["name"])).split())
        if not name or len(name)>40: raise HTTPException(422,"Название вклада: от 1 до 40 символов")
        # Новая сумма шифруется; без суммы в запросе остаётся прежнее значение колонки.
        stored=old["amount"] if "amount" not in b else fin_crypto.encrypt_amount(key,to_cents(_cents(b["amount"])))
        if "amount" in b and to_cents(_cents(b["amount"]))<0: raise HTTPException(422,"Сумма вклада не может быть отрицательной")
        now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c: await c.execute("UPDATE finance_accounts SET name=?,amount=?,updated_at=? WHERE id=?",(name,stored,now,did))
        return {"ok":True}

    @app.delete("/api/finance/deposits/{did}")
    async def delete_deposit(did:int,request:Request):
        await fin_key(request)
        async with db.transaction() as c:
            cur=await c.execute("DELETE FROM finance_accounts WHERE id=? AND kind='deposit'",(did,))
            if not cur.rowcount: raise HTTPException(404,"Вклад не найден")
            await c.execute("DELETE FROM finance_movements WHERE src=? OR dst=?",(f"deposit:{did}",f"deposit:{did}"))
        return {"ok":True}

    # ── Переводы между картой, наличными и вкладами ──────────────────────────
    # Допустимые направления: карта→вклад, карта→наличные, наличные→карта, вклад→карта.
    # Счёт задаётся строкой: 'cash', 'card' или 'deposit:<id>'.
    async def _account_exists(ref: str) -> bool:
        if ref in ("cash","card"):
            kind = ref
            async with db.conn.execute("SELECT 1 FROM finance_accounts WHERE kind=?",(kind,)) as c: return await c.fetchone() is not None
        if ref.startswith("deposit:") and ref[8:].isdigit():
            async with db.conn.execute("SELECT 1 FROM finance_accounts WHERE kind='deposit' AND id=?",(int(ref[8:]),)) as c: return await c.fetchone() is not None
        return False

    def _is_deposit_ref(ref: str) -> bool:
        return ref.startswith("deposit:")

    @app.get("/api/finance/movements")
    async def list_movements(request:Request):
        key=await fin_key(request)
        async with db.conn.execute("SELECT id,kind,src,dst,amount,created_at FROM finance_movements ORDER BY created_at DESC,id DESC LIMIT 60") as c: rows=await c.fetchall()
        return {"items":[{"id":r["id"],"kind":r["kind"],"src":r["src"],"dst":r["dst"],"amount":dec_amount(key,r["amount"]),"created_at":r["created_at"]} for r in rows]}

    @app.post("/api/finance/transfers")
    async def add_transfer(request:Request):
        b=await request.json()
        src=str(b.get("src","")); dst=str(b.get("dst",""))
        allowed=(src=="card" and (dst=="cash" or _is_deposit_ref(dst))) or (src=="cash" and dst=="card") or (_is_deposit_ref(src) and dst=="card")
        if not allowed: raise HTTPException(422,"Такой перевод не поддерживается")
        amount=_cents(b.get("amount",0),allow_zero=False)
        if amount<=0: raise HTTPException(422,"Сумма перевода должна быть больше нуля")
        for ref in (src,dst):
            if not await _account_exists(ref): raise HTTPException(422,"Сначала задайте баланс счёта или выберите вклад")
        key=await fin_key(request)
        now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            cur=await c.execute("INSERT INTO finance_movements(kind,src,dst,amount,created_at) VALUES('transfer',?,?,?,?)",(src,dst,fin_crypto.encrypt_amount(key,to_cents(amount)),now))
        return {"id":cur.lastrowid}

    @app.post("/api/finance/deposit-topups")
    async def add_deposit_topup(request:Request):
        # Операция «Вклад»: сумма всегда прибавляется к выбранному вкладу; карта и наличные не меняются.
        b=await request.json()
        dst=f"deposit:{b.get('deposit_id')}" if str(b.get("deposit_id","")).isdigit() else ""
        if not await _account_exists(dst): raise HTTPException(422,"Выберите вклад")
        amount=_cents(b.get("amount",0),allow_zero=False)
        if amount<=0: raise HTTPException(422,"Сумма должна быть больше нуля")
        key=await fin_key(request)
        now=datetime.now().isoformat(timespec="seconds")
        async with db.transaction() as c:
            cur=await c.execute("INSERT INTO finance_movements(kind,src,dst,amount,created_at) VALUES('deposit',NULL,?,?,?)",(dst,fin_crypto.encrypt_amount(key,to_cents(amount)),now))
        return {"id":cur.lastrowid}

    @app.delete("/api/finance/movements/{mid}")
    async def delete_movement(mid:int,request:Request):
        await fin_key(request)
        async with db.transaction() as c: cur=await c.execute("DELETE FROM finance_movements WHERE id=?",(mid,))
        if not cur.rowcount: raise HTTPException(404,"Операция не найдена")
        return {"ok":True}


    @app.get("/api/finance/stats")
    async def finance_stats(request:Request, month:str|None=None, start:str|None=None, end:str|None=None, excluded:str="", category:str|None=None, excluded_people:str=""):
        """category — считать только одну категорию (например, printer для «Принтер → Статистика»),
        excluded_people — id клиентов принтера, чьи оплаты не учитываются."""
        month=month or datetime.now().strftime("%Y-%m")
        custom=bool(start or end)
        if not custom:
            start=f"{month}-01"; end=(date.fromisoformat(start).replace(day=28)+timedelta(days=4)).replace(day=1).isoformat()
        try:
            start=start or "0001-01-01"; end=end or "9999-12-31"
            date.fromisoformat(start); end_date=date.fromisoformat(end)
            if custom and end_date<date.max: end=(end_date+timedelta(days=1)).isoformat()
        except ValueError: raise HTTPException(422,"Неверный формат периода")
        sql="SELECT kind,category,CASE WHEN category='printer' THEN '' ELSE COALESCE(custom_title,'') END title,amount FROM transactions WHERE substr(created_at,1,10)>=? AND substr(created_at,1,10)<?"
        args=[start,end]
        if category: sql+=" AND category=?"; args.append(category)
        psql,pargs=await _people_skip_sql(excluded_people); sql+=psql; args+=pargs
        key=await fin_key(request)
        # Группируем в Python: суммы могут быть зашифрованы, SQL SUM по ним не работает.
        groups={}
        async with db.conn.execute(sql,args) as c:
            for r in await c.fetchall():
                g=groups.setdefault((r["kind"],r["category"],r["title"]),{"amount":0,"n":0})
                value=dec_amount(key,r["amount"])
                g["amount"]+=value or 0
                g["n"]+=1
        if not category or category=="deposit_topup":
            async with db.conn.execute("SELECT amount FROM finance_movements WHERE kind='deposit' AND substr(created_at,1,10)>=? AND substr(created_at,1,10)<?",(start,end)) as c:
                for r in await c.fetchall():
                    value=dec_amount(key,r["amount"])
                    g=groups.setdefault(("income","deposit_topup",""),{"amount":0,"n":0})
                    g["amount"]+=value or 0; g["n"]+=1
        raw=[{"kind":k[0],"category":k[1],"title":k[2],"amount":v["amount"],"n":v["n"]} for k,v in groups.items()]
        raw.sort(key=lambda r:(r["kind"],-r["amount"]))
        excluded_set={x for x in excluded.split(",") if x}
        rows=[r for r in raw if f"{r['kind']}:{r['category']}:{r['title']}" not in excluded_set and r['category'] not in excluded_set]
        totals={k:sum(r['amount'] for r in rows if r['kind']==k) for k in ('income','expense')}
        return {"month":month,"start":start,"end":end,"rows":rows,"income":totals['income'],"expense":totals['expense'],"balance":totals['income']-totals['expense'],"excluded":list(excluded_set)}

    @app.get("/api/shopping/catalog")
    async def shopping_catalog():
        async with db.conn.execute("SELECT p.id,p.name,p.min_price,p.max_price FROM shopping_products_view p WHERE NOT EXISTS(SELECT 1 FROM shopping_items i WHERE i.product_id=p.id AND i.is_archived=0) ORDER BY p.name_key") as c:
            return [dict(r) for r in await c.fetchall()]

    @app.delete("/api/shopping/products/{pid}")
    async def delete_shopping_product(pid:int):
        if not await shop_service.delete_product(db,pid): raise HTTPException(404,"Товар не найден")
        return {"ok":True}

    @app.get("/api/shopping/history")
    async def shopping_history():
        async with db.conn.execute("SELECT p.id,p.name,COUNT(s.id) count,MIN(s.price) min_price,MAX(s.price) max_price FROM shopping_products p LEFT JOIN shopping_prices s ON s.product_id=p.id GROUP BY p.id ORDER BY p.name_key") as c: products=[dict(r) for r in await c.fetchall()]
        async with db.conn.execute("SELECT product_id,price,created_at,note FROM shopping_prices ORDER BY created_at,id") as c: prices=[dict(r) for r in await c.fetchall()]
        by_product={}
        for item in prices: by_product.setdefault(item["product_id"],[]).append(item)
        for p in products:p["history"]=by_product.get(p["id"],[])
        return products

    @app.get("/api/shopping")
    async def get_shopping(archived:bool=False):
        sql="SELECT i.id,i.product_id,p.name,i.quantity,i.note,i.bought_at,i.price,i.is_archived,v.min_price,v.max_price FROM shopping_items i JOIN shopping_products p ON p.id=i.product_id LEFT JOIN shopping_products_view v ON v.id=p.id WHERE i.is_archived=? ORDER BY i.id DESC LIMIT 500"
        async with db.conn.execute(sql,(int(archived),)) as c:return [dict(r) for r in await c.fetchall()]

    @app.post("/api/shopping")
    async def add_shopping(request:Request):
        b=await request.json()
        text=str(b.get("text") or b.get("name", "")).strip()
        if b.get("quantity") and b.get("name") and not b.get("text") and (str(b.get("quantity")) not in ("1","1.0","1,0") or b.get("note")):
            text += " — " + str(b["quantity"]) + (" " + str(b["note"]).strip() if b.get("note") else " шт")
        parsed=shop_service.parse_names(text)
        if not parsed.items: raise HTTPException(422,"Введите товары в одну или несколько строк")
        result=await shop_service.add_products(db,parsed.items)
        return {"added":result.added,"existing":result.existing,"too_long":parsed.too_long}

    @app.patch("/api/shopping/{iid}")
    async def update_shopping(iid:int,request:Request):
        b=await request.json(); item=await shopping_db.get_item(db.conn,iid)
        if not item:raise HTTPException(404,"Товар не найден")
        if "bought" in b:
            ok=await (shop_service.mark_bought(db,iid) if b["bought"] else shop_service.unmark_bought(db,iid))
        else:
            try: qty=Decimal(str(b.get("quantity",item.quantity)).replace(",","."))
            except InvalidOperation: raise HTTPException(422,"Введите количество числом")
            if not qty.is_finite() or qty<=0: raise HTTPException(422,"Количество должно быть больше нуля")
            ok=await shop_service.change_quantity(db,iid,qty,b.get("note",item.note))
        if not ok:raise HTTPException(404,"Товар не найден")
        return {"ok":True}

    @app.delete("/api/shopping/{iid}")
    async def delete_shopping(iid:int):
        if not await shop_service.delete_item(db,iid):raise HTTPException(404,"Товар не найден")
        return {"ok":True}

    @app.post("/api/shopping/archive")
    async def archive_shopping(request:Request):
        try: body=await request.json()
        except Exception: body={}
        raw_method=body.get("method") if isinstance(body,dict) else None
        method=None
        if raw_method:
            try: method=PaymentMethod(raw_method)
            except ValueError: raise HTTPException(422,"Выберите способ оплаты")
            if method not in (PaymentMethod.CASH,PaymentMethod.CASHLESS):
                raise HTTPException(422,"Выберите способ оплаты")
        async with db.transaction() as conn:
            async with conn.execute(
                "SELECT COUNT(*) total,COALESCE(SUM(CASE WHEN price IS NULL THEN 1 ELSE 0 END),0) missing,COALESCE(SUM(price),0) amount_cents FROM shopping_items WHERE is_archived=0 AND bought_at IS NOT NULL"
            ) as cursor:
                row=await cursor.fetchone()
            total=int(row["total"] or 0);missing=int(row["missing"] or 0);amount_cents=int(row["amount_cents"] or 0)
            all_prices_present=total>0 and missing==0
            if all_prices_present and amount_cents>0 and method is None:
                return {"requires_method":True,"archived":0,"missing_prices":0,"all_prices_present":True,"expense_recorded":False,"expense_amount":0}
            archived=await shopping_db.archive_bought(conn)
            expense_recorded=False
            if all_prices_present and amount_cents>0 and method is not None:
                key=await fin_key(request)
                await tx_db.add(
                    conn,kind=TransactionKind.EXPENSE,method=method,
                    category=Category.STORE,custom_title=None,
                    amount=Decimal(amount_cents)/Decimal(100),created_at=datetime.now(),
                    finance_key=key,
                )
                expense_recorded=True
        return {"archived":archived,"missing_prices":missing,"all_prices_present":all_prices_present,"expense_recorded":expense_recorded,"expense_amount":amount_cents if expense_recorded else 0}

    @app.post("/api/shopping/{iid}/price")
    async def shopping_price(iid:int,request:Request):
        b=await request.json();price=_cents(b.get("price"))
        note=" ".join(str(b.get("note") or "").split())
        if len(note)>200: raise HTTPException(422,"Примечание слишком длинное (до 200 символов)")
        await shop_service.set_price(db,iid,price,note or None)
        return {"ok":True}

    @app.get("/api/shopping/cards")
    async def cards():
        async with db.conn.execute("SELECT id,name,file_type FROM shopping_cards ORDER BY id") as c: return [dict(r) for r in await c.fetchall()]

    @app.post("/api/shopping/cards")
    async def add_card(name:str=Form(...), image:UploadFile=File(...)):
        title=" ".join(name.split())
        if not title or len(title)>80: raise HTTPException(422,"Укажите название карты (до 80 символов)")
        data=await image.read(8*1024*1024+1)
        if len(data)>8*1024*1024: raise HTTPException(413,"Изображение больше 8 МБ")
        if not (image.content_type or "").startswith("image/"): raise HTTPException(422,"Выберите изображение")
        bot=Bot(settings.bot_token)
        try:
            sent=await bot.send_photo(settings.admin_id,photo=BytesIO(data),caption=f"Карта магазина: {title}")
            file_id=sent.photo[-1].file_id
            saved=await shop_service.add_card(db,title,file_id,"photo")
            if saved is None: raise HTTPException(409,"Достигнут лимит карт магазина")
            try: await bot.delete_message(settings.admin_id,sent.message_id)
            except Exception: pass
            return {"id":saved.id,"name":saved.name}
        except HTTPException: raise
        except Exception as e: raise HTTPException(502,"Не удалось сохранить изображение через Telegram") from e
        finally: await bot.session.close()

    @app.get("/api/shopping/cards/{cid}/image")
    async def card_image(cid:int):
        card=await shopping_db.get_card(db.conn,cid)
        if not card: raise HTTPException(404,"Карта не найдена")
        bot=Bot(settings.bot_token); buff=BytesIO()
        try:
            f=await bot.get_file(card.file_id)
            await bot.download_file(f.file_path,destination=buff)
            return Response(buff.getvalue(),media_type="image/jpeg",headers={"Cache-Control":"private, max-age=300"})
        finally: await bot.session.close()

    @app.delete("/api/shopping/cards/{cid}")
    async def remove_card(cid:int):
        if not await shop_service.delete_card(db,cid): raise HTTPException(404,"Карта не найдена")
        return {"ok":True}

    @app.get("/api/receipts")
    async def receipts():
        async with db.conn.execute("SELECT DISTINCT substr(bought_at,1,10) day FROM shopping_items WHERE is_archived=1 AND bought_at IS NOT NULL ORDER BY day DESC LIMIT 100") as c:return [r["day"] for r in await c.fetchall()]

    @app.get("/api/receipts/{day}")
    async def receipt(day:str):
        try:d=date.fromisoformat(day)
        except ValueError:raise HTTPException(422,"Некорректная дата")
        r=await shop_service.get_receipt(db,d)
        return {"day":day,"total":str(r.total),"items":[{"id":i.id,"name":i.name,"quantity":str(i.quantity),"price":str(i.price) if i.price is not None else None} for i in r.items]}

    @app.patch("/api/receipts/{day}/items/{iid}")
    async def change_receipt_item(day:str,iid:int,request:Request):
        b=await request.json()
        try: price=None if b.get("price") in (None,"") else _cents(b["price"])
        except ValueError as e: raise HTTPException(422,str(e))
        async with db.transaction() as c:
            ok=await shopping_db.change_receipt_price(c,iid,price,datetime.now())
        if not ok: raise HTTPException(404,"Строка чека не найдена")
        return {"ok":True}

    @app.delete("/api/receipts/{day}/items/{iid}")
    async def remove_receipt_item(day:str,iid:int):
        async with db.transaction() as c: ok=await shopping_db.delete_receipt_item(c,iid)
        if not ok: raise HTTPException(404,"Строка чека не найдена")
        return {"ok":True}

    @app.get("/",response_class=HTMLResponse)
    async def index():
        return HTMLResponse(Path(__file__).with_name("mobile_app.html").read_text(encoding="utf-8"))
    return app
