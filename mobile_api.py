"""Telegram Mini App API sharing the bot's database and business services."""
from __future__ import annotations
import hashlib, hmac, json, os, time, uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl
from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse, FileResponse, Response
from aiogram import Bot
from io import BytesIO
from database import people as people_db, works as works_db, transactions as tx_db, shopping as shopping_db, printer_settings as printer_settings_db
from database.models import Category, PaymentMethod, TransactionKind, PriceMode
from services import works as work_service, finance as finance_service, shopping as shop_service, people as people_service
from services.numbers import parse_money
from pypdf import PdfReader
from config import Settings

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


def create_app(db, settings: Settings) -> FastAPI:
    app = FastAPI(title="GhostAssistant Mini App", docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def telegram_auth(request: Request, call_next):
        if request.url.path in ("/", "/health"):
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

    @app.get("/api/me")
    async def me(request: Request):
        return {"id": request.state.telegram_user["id"], "name": request.state.telegram_user.get("first_name", "")}

    @app.get("/api/overview")
    async def overview():
        async with db.conn.execute("SELECT COUNT(*) n,COALESCE(SUM(debt),0) debt FROM people") as c: p=_row(await c.fetchone())
        async with db.conn.execute("SELECT COUNT(*) n,COALESCE(SUM(price),0) amount FROM works WHERE is_paid=0") as c: w=_row(await c.fetchone())
        month=datetime.now().strftime("%Y-%m")
        async with db.conn.execute("SELECT kind,COALESCE(SUM(amount),0) amount FROM transactions WHERE substr(created_at,1,7)=? GROUP BY kind",(month,)) as c: sums={r["kind"]:r["amount"] for r in await c.fetchall()}
        return {"clients":p["n"],"debt":p["debt"],"unpaid_works":w["n"],"unpaid":w["amount"],"income":sums.get("income",0),"expense":sums.get("expense",0)}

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
        async with db.transaction() as c: ok=await people_db.rename(c,pid,name)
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

    @app.post("/api/people/{pid}/pay-debt")
    async def pay_debt(pid:int,request:Request):
        b=await request.json()
        try:
            method=PaymentMethod(b.get("method","cash")); amount=None if b.get("amount") in (None,"") else _cents(b["amount"],allow_zero=False)
            result=await people_service.pay_debt(db,pid,method,amount)
        except (ValueError,KeyError) as e: raise HTTPException(422,str(e))
        return {"received":str(result.received),"debt":str(result.debt_after)}

    @app.post("/api/people/{pid}/pay-all")
    async def pay_all(pid:int,request:Request):
        b=await request.json(); method=PaymentMethod(b.get("method","cash"))
        try: result=await people_service.mark_all_paid(db,pid,method)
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
        except (ValueError,TypeError) as e: raise HTTPException(422,"Проверьте цену и режим")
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
        try:r=await work_service.mark_paid(db,wid,method,amount)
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
        w=await works_db.get(db.conn,wid)
        if w is None:raise HTTPException(404,"Работа не найдена")
        path=settings.resolve_path(w.file_path) if w.file_path else None
        if path and path.is_file():return FileResponse(path,media_type="application/pdf",filename=path.name)
        raise HTTPException(404,"Локальный PDF не найден")

    @app.get("/api/transactions")
    async def get_transactions(month:str|None=None, kind:str|None=None):
        sql="SELECT id,kind,method,category,custom_title,amount,created_at FROM transactions WHERE 1=1";args=[]
        if month:sql+=" AND substr(created_at,1,7)=?";args.append(month)
        if kind in ("income","expense"):sql+=" AND kind=?";args.append(kind)
        sql+=" ORDER BY created_at DESC,id DESC LIMIT 500"
        async with db.conn.execute(sql,args) as c:return [dict(r) for r in await c.fetchall()]

    @app.post("/api/transactions")
    async def add_transaction(request:Request):
        b=await request.json()
        try:
            kind=TransactionKind(b["kind"]);method=PaymentMethod(b["method"]);category=Category(b["category"])
            amount=_cents(b["amount"],allow_zero=False)
            title=str(b.get("title","")).strip() or None
            tid=await finance_service.add_transaction(db,kind=kind,method=method,category=category,custom_title=title,amount=amount)
        except (KeyError,ValueError) as e:raise HTTPException(422,str(e))
        return {"id":tid}

    @app.patch("/api/transactions/{tid}")
    async def edit_transaction(tid:int,request:Request):
        b=await request.json()
        current=await finance_service.get_record(db,tid)
        if current is None: raise HTTPException(404,"Операция не найдена")
        try:
            if "amount" in b: await finance_service.change_amount(db,tid,_cents(b["amount"],allow_zero=False))
            if "method" in b: await finance_service.change_method(db,tid,PaymentMethod(b["method"]))
            if "category" in b: await finance_service.change_category(db,tid,Category(b["category"]),str(b.get("title","")).strip() or None)
            if "date" in b: await finance_service.change_date(db,tid,date.fromisoformat(b["date"]))
        except (ValueError,KeyError) as e: raise HTTPException(422,str(e))
        return {"ok":True}

    @app.delete("/api/transactions/{tid}")
    async def delete_transaction(tid:int):
        r=await finance_service.delete_record(db,tid)
        if r is None:raise HTTPException(404,"Операция не найдена")
        return {"ok":True}

    @app.get("/api/finance/stats")
    async def finance_stats(month:str|None=None):
        month=month or datetime.now().strftime("%Y-%m")
        async with db.conn.execute("SELECT kind,category,COALESCE(custom_title,'' ) title,SUM(amount) amount,COUNT(*) n FROM transactions WHERE substr(created_at,1,7)=? GROUP BY kind,category,title ORDER BY kind,amount DESC",(month,)) as c:rows=[dict(r) for r in await c.fetchall()]
        return {"month":month,"rows":rows}

    @app.get("/api/shopping/catalog")
    async def shopping_catalog():
        async with db.conn.execute("SELECT p.id,p.name,p.min_price,p.max_price FROM shopping_products_view p WHERE NOT EXISTS(SELECT 1 FROM shopping_items i WHERE i.product_id=p.id AND i.is_archived=0) ORDER BY p.name_key") as c:
            return [dict(r) for r in await c.fetchall()]

    @app.get("/api/shopping/history")
    async def shopping_history():
        async with db.conn.execute("SELECT p.id,p.name,COUNT(s.id) count,MIN(s.price) min_price,MAX(s.price) max_price FROM shopping_products p LEFT JOIN shopping_prices s ON s.product_id=p.id GROUP BY p.id ORDER BY p.name_key") as c:
            return [dict(r) for r in await c.fetchall()]

    @app.get("/api/shopping")
    async def get_shopping(archived:bool=False):
        sql="SELECT i.id,i.product_id,p.name,i.quantity,i.note,i.bought_at,i.price,i.is_archived,v.min_price,v.max_price FROM shopping_items i JOIN shopping_products p ON p.id=i.product_id LEFT JOIN shopping_products_view v ON v.id=p.id WHERE i.is_archived=? ORDER BY i.id DESC LIMIT 500"
        async with db.conn.execute(sql,(int(archived),)) as c:return [dict(r) for r in await c.fetchall()]

    @app.post("/api/shopping")
    async def add_shopping(request:Request):
        b=await request.json(); name=" ".join(str(b.get("name","")).split()); qty=str(b.get("quantity","1"));note=str(b.get("note","")).strip() or None
        if not name:raise HTTPException(422,"Введите товар")
        try:q=Decimal(qty.replace(',','.'))
        except InvalidOperation:raise HTTPException(422,"Некорректное количество")
        if q<=0:raise HTTPException(422,"Количество должно быть больше нуля")
        now=datetime.now()
        async with db.transaction() as c:
            product=await shopping_db.get_or_create_product(c,name,now)
            item=await shopping_db.add_item(c,product.id,now,note,q)
        return {"id":item}

    @app.patch("/api/shopping/{iid}")
    async def update_shopping(iid:int,request:Request):
        b=await request.json(); item=await shopping_db.get_item(db.conn,iid)
        if not item:raise HTTPException(404,"Товар не найден")
        if "bought" in b:
            ok=await (shop_service.mark_bought(db,iid) if b["bought"] else shop_service.unmark_bought(db,iid))
        else:
            ok=await shop_service.change_quantity(db,iid,Decimal(str(b.get("quantity",item.quantity))),b.get("note",item.note))
        if not ok:raise HTTPException(404,"Товар не найден")
        return {"ok":True}

    @app.delete("/api/shopping/{iid}")
    async def delete_shopping(iid:int):
        if not await shop_service.delete_item(db,iid):raise HTTPException(404,"Товар не найден")
        return {"ok":True}

    @app.post("/api/shopping/archive")
    async def archive_shopping():
        return {"archived":await shop_service.archive_bought(db)}

    @app.post("/api/shopping/{iid}/price")
    async def shopping_price(iid:int,request:Request):
        b=await request.json();price=_cents(b.get("price"))
        await shop_service.set_price(db,iid,price)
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
