import asyncio
import hashlib
import hmac
import json
import time
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI

from config import Settings
from database.db import Database
from mobile_api import create_app


def telegram_init_data(user_id: int, token: str) -> str:
    values = {"auth_date": str(int(time.time())), "query_id": "test-query", "user": json.dumps({"id": user_id, "first_name": "Owner"}, separators=(",", ":"))}
    check = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


async def main() -> None:
    with TemporaryDirectory() as temp:
        root = Path(temp)
        settings = Settings("123456:test-token", 77, None, "", "https://example.test", Decimal("4"), root, root, root / "db.sqlite", root / "backups", 3)
        db = await Database.connect(settings.db_path)
        app: FastAPI = create_app(db, settings)
        transport = httpx.ASGITransport(app=app)
        headers = {"X-Telegram-Init-Data": telegram_init_data(77, settings.bot_token)}
        async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as client:
            state = await client.get("/api/sync/state")
            assert state.status_code == 200 and state.json()["revision"] == 0
            stale = await client.post("/api/tasks", json={"title": "offline"}, headers={"X-Offline-Base-Revision": "0", "X-Idempotency-Key": "phone:op-1"})
            assert stale.status_code == 200, stale.text
            async with db.transaction() as conn:
                await conn.execute("INSERT INTO tasks(title,created_at,updated_at) VALUES('bot write','now','now')")
            state = await client.get("/api/sync/state")
            assert state.json()["revision"] == 2
            conflict = await client.post("/api/tasks", json={"title": "offline"}, headers={"X-Offline-Base-Revision": "0"})
            assert conflict.status_code == 409 and conflict.json()["conflict"] is True
            not_owner = await client.get("/api/sync/state", headers={"X-Telegram-Init-Data": telegram_init_data(88, settings.bot_token)})
            assert not_owner.status_code == 401
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
    print("offline sync auth/revision/conflict checks passed")
