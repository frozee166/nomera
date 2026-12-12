"""Общая обвязка интеграционных тестов: временная база, приложение из боевых routers, клиенты игроков.

URI берётся только из NOMERA_TEST_MONGO_URI и нигде не печатается. Боевые MONGO_URI/DB_NAME
не читаются: на время теста config.MONGO_URI и config.DB_NAME подменяются и затем восстанавливаются.
"""
import asyncio
import os
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Header, HTTPException

import config
import db
from auth import get_current_user

DB_PREFIX = "nomera_it_"
URI_ENV = "NOMERA_TEST_MONGO_URI"


def check_db_name(name: str) -> str:
    """Тест отказывается работать с базой, имя которой не начинается с nomera_it_."""
    if not isinstance(name, str) or not name.startswith(DB_PREFIX) or len(name) <= len(DB_PREFIX):
        raise RuntimeError(f"Отказ: интеграционный тест работает только с базой {DB_PREFIX}*, а не с «{name}».")
    return name


def new_db_name() -> str:
    return check_db_name(f"{DB_PREFIX}{uuid.uuid4().hex[:16]}")


async def drop_test_db(client, name: str) -> None:
    """Удаляет только временную базу nomera_it_*; для любого другого имени — исключение, без удаления."""
    check_db_name(name)
    await client.drop_database(name)


def build_app() -> FastAPI:
    """Приложение из боевых routers без lifespan, webhook и статики. Пользователь — заголовок X-IT-User
    (вместо подписи Telegram initData; сама проверка initData покрыта обычными тестами auth)."""
    import cars_data
    import cosmetics_data
    from starlette.exceptions import HTTPException as StarletteHTTPException

    import main
    from routes import (admin, blocks, car_market, cars, chat, cosmetics, dm, garage, market, profile, reports,
                        trades)

    if not cars_data._loaded:
        cars_data.load()   # каталог машин, как при старте main.py
    if not cosmetics_data._loaded:
        cosmetics_data.load()   # каталог косметики (шаг 20); тест может подменить его своим файлом
    app = FastAPI()
    for r in (profile, cars, garage, car_market, market, trades, cosmetics, admin, dm, blocks, reports, chat):
        app.include_router(r.router)
    app.include_router(reports.admin_router)
    app.include_router(chat.admin_router)   # шаг 23: модерация чата
    # Формат ошибок как в main.py: {"error", "code", ...} (шаг 21 проверяет машинные коды DM)
    app.add_exception_handler(StarletteHTTPException, main.http_error_handler)
    app.state.bot = None   # без Telegram-уведомлений; тест DM подставляет свой поддельный бот

    async def fake_user(x_it_user: str | None = Header(default=None)) -> dict:
        if not x_it_user:
            raise HTTPException(401, "нет X-IT-User")
        return {"id": int(x_it_user), "username": None}

    app.dependency_overrides[get_current_user] = fake_user
    return app


@asynccontextmanager
async def temp_env():
    """Временная база + приложение. Отдаёт (app, name). База удаляется в конце при любом исходе."""
    uri = os.environ.get(URI_ENV)
    if not uri:
        raise RuntimeError(f"Не задан {URI_ENV}")
    name = new_db_name()
    saved = (config.MONGO_URI, config.DB_NAME)
    config.MONGO_URI, config.DB_NAME = uri, name
    try:
        await db.connect()   # индексы создаются как на проде
        assert db.get_users().database.name == name   # страховка: работаем именно во временной базе
        yield build_app(), name
    finally:
        client = db._client
        try:
            if client is not None:
                await drop_test_db(client, name)
                client.close()
        finally:
            db._client, db._db = None, None
            config.MONGO_URI, config.DB_NAME = saved


class Player:
    """HTTP-клиент одного игрока поверх ASGI (без сети)."""

    def __init__(self, app: FastAPI, tg_id: int):
        self.id = tg_id
        self.app = app   # тесту DM — подставить поддельный бот в app.state
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://it",
                                      headers={"X-IT-User": str(tg_id)})

    async def call(self, method: str, path: str, body: dict | None = None, expect: int = 200) -> dict:
        r = await self.http.request(method, path, json=body)
        assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text}"
        return r.json()

    async def register(self, nickname: str, laurels: int) -> None:
        await self.call("POST", "/api/register", {"nickname": nickname, "avatar": "car"})
        await db.get_users().update_one({"telegram_id": self.id}, {"$set": {"laurels": laurels}})

    async def laurels(self) -> int:
        return (await db.get_users().find_one({"telegram_id": self.id}, {"laurels": 1}))["laurels"]

    async def close(self) -> None:
        await self.http.aclose()


def run(coro_fn):
    """Обёртка: каждый тест в своём цикле asyncio и своей временной базе."""
    async def main():
        async with temp_env() as (app, name):
            players = []

            def player(tg_id: int) -> Player:
                p = Player(app, tg_id)
                players.append(p)
                return p
            try:
                await coro_fn(player)
            finally:
                for p in players:
                    await p.close()
    asyncio.run(main())
