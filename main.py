"""Точка входа: FastAPI + webhook aiogram + раздача фронтенда из /static.

Запуск:  uvicorn main:app --host 0.0.0.0 --port $PORT
"""
import asyncio
import hmac
import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from aiogram.types import Update
from fastapi import FastAPI, Header, HTTPException, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pymongo.errors import PyMongoError
from starlette.exceptions import HTTPException as StarletteHTTPException

import cars_data
import cosmetics_data
import plate_notes_data
import config
import db
from services import car_items, race, realtime
from bot import create_bot, dp
from routes import (admin, blocks, bonus, car_market, cars, chat, cosmetics, dm, duels, friends, garage, history,
                    info, inventory, market, players, profile, reports, spin, tasks, top, trades,
                    upgrader, workshop)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("nomer-club")

STATIC_DIR = Path(__file__).parent / "static"
STATIC_DIR.mkdir(exist_ok=True)  # чтобы монтирование не падало, пока фронтенда нет
CARS_DIR = STATIC_DIR / "cars"
CARS_DIR.mkdir(exist_ok=True)    # картинки машин; их наличие проверяет cars_data.load()
COSMETICS_DIR = cosmetics_data.ASSETS_DIR   # шаг 22: static/cosmetics (темы и аватары)
COSMETICS_DIR.mkdir(exist_ok=True)
# WebP: на старом Python или сервере без записи в /etc/mime.types тип не угадывается, и браузер
# может не показать картинку (octet-stream). Шаг 22.
mimetypes.add_type("image/webp", ".webp")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Старт: проверка конфига, Mongo, бот и webhook. Остановка: аккуратно закрываем всё."""
    config.validate()
    cars_data.load()  # каталог машин: при ошибке сервис не стартует, причина в сообщении
    cosmetics_data.load()  # каталог косметики (шаг 20): то же правило
    plate_notes_data.load()  # описания номеров (шаг 18З): то же правило
    await db.connect()
    # Шаг 18А: старым записям гаража — uid. Ошибка не роняет запуск (функция логирует сама)
    try:
        await car_items.fill_missing_uids()
    except Exception:
        log.exception("Выдача uid машинам при запуске не удалась")

    # Прогрев модели заезда: калибровка k по всем машинам в фоне, чтобы первая дуэль не ждала.
    # Не блокирует старт; сбой не критичен (k тогда посчитается при первой дуэли).
    app.state.race_warmup = asyncio.create_task(asyncio.to_thread(race.calibrate_all))

    bot = create_bot()
    app.state.bot = bot
    # username бота нужен для реферальных ссылок; если не вышло, friends.py спросит позже
    app.state.bot_username = None
    try:
        app.state.bot_username = (await bot.get_me()).username
        log.info("Бот: @%s", app.state.bot_username)
    except Exception:
        log.exception("Не удалось получить username бота (повторим при запросе /api/friends)")
    try:
        await bot.set_webhook(
            url=f"{config.WEBHOOK_URL}{config.WEBHOOK_PATH}",
            secret_token=config.WEBHOOK_SECRET,
            allowed_updates=dp.resolve_used_update_types(),
        )
        log.info("Webhook установлен: %s%s", config.WEBHOOK_URL, config.WEBHOOK_PATH)
    except Exception:
        # Не роняем сервис: /health и API останутся доступны, а причину видно в логах
        log.exception("Не удалось установить webhook")

    yield

    # Webhook при остановке НЕ удаляем: на бесплатном Render сервис засыпает,
    # а Telegram сам разбудит его следующим обновлением.
    await realtime.shutdown()
    await bot.session.close()
    await db.close()


app = FastAPI(title="NOMER CLUB", lifespan=lifespan)
# Шаг 24: X-WS-Conn запроса — чтобы sync не возвращался на устройство, где сделано действие
app.add_middleware(realtime.OriginConnMiddleware)


@app.websocket("/ws")
async def realtime_websocket(websocket: WebSocket):
    await realtime.serve_websocket(websocket)


# ---------- Единый формат ошибок: {"error": "понятный текст"} ----------

STANDARD_MESSAGES = {
    "Not Found": "Не найдено.",
    "Method Not Allowed": "Метод не поддерживается.",
}


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    message = exc.detail if isinstance(exc.detail, str) else "Ошибка запроса."
    message = STANDARD_MESSAGES.get(message, message)
    body = {"error": message}
    if isinstance(getattr(exc, "code", None), str):   # машинный код ошибки (шаг 18Б, рынок машин)
        body["code"] = exc.code
        extra = getattr(exc, "extra", None)   # доп. поля к коду (шаг 21: until у dm_muted)
        if isinstance(extra, dict):
            body.update({k: v for k, v in extra.items() if k not in ("error", "code")})
    return JSONResponse(body, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    return JSONResponse({"error": "Некорректные данные запроса."}, status_code=422)


@app.exception_handler(PyMongoError)
async def mongo_error_handler(request: Request, exc: PyMongoError):
    log.error("Ошибка MongoDB: %s", exc)
    return JSONResponse(
        {"error": "База данных временно недоступна. Попробуйте чуть позже."},
        status_code=503,
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    log.exception("Необработанная ошибка: %s", exc)
    return JSONResponse(
        {"error": "Внутренняя ошибка сервера. Попробуйте позже."},
        status_code=500,
    )


# ---------- Маршруты ----------

@app.get("/health", include_in_schema=False)
async def health():
    """Проверка живости (для Render и внешних «будильников»)."""
    return {"status": "ok"}


@app.post(config.WEBHOOK_PATH, include_in_schema=False)
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
):
    """Принимаем обновления от Telegram. Подлинность — по секретному заголовку."""
    received = (x_telegram_bot_api_secret_token or "").encode()
    if not hmac.compare_digest(received, config.WEBHOOK_SECRET.encode()):
        raise HTTPException(status_code=403, detail="Доступ запрещён.")

    bot = request.app.state.bot
    try:
        update = Update.model_validate(await request.json(), context={"bot": bot})
        await dp.feed_update(bot, update)
    except Exception:
        # Всегда отвечаем 200, иначе Telegram будет бесконечно повторять тот же апдейт
        log.exception("Ошибка обработки обновления Telegram")
    return {"ok": True}


app.include_router(profile.router)
app.include_router(spin.router)
app.include_router(tasks.router)
app.include_router(bonus.router)
app.include_router(friends.router)
app.include_router(market.router)
app.include_router(workshop.router)
app.include_router(upgrader.router)
app.include_router(info.router)
app.include_router(top.router)
app.include_router(cars.router)
app.include_router(garage.router)
app.include_router(duels.router)
app.include_router(trades.router)
app.include_router(blocks.router)
app.include_router(dm.router)
app.include_router(reports.router)
app.include_router(history.router)   # журнал событий (шаг 13Б)
app.include_router(inventory.router)   # склад: закрепить и удалить номер (шаг 16)
app.include_router(players.router)   # профиль игрока: номера игрока и лайки (шаг 17)
app.include_router(car_market.router)   # рынок машин (шаг 18Б)
app.include_router(cosmetics.router)   # косметика (шаг 20)
app.include_router(reports.admin_router)
app.include_router(chat.router)   # общий чат (шаг 23)
app.include_router(chat.admin_router)
app.include_router(admin.router)   # тестовая админка: только для ADMIN_TG_IDS, остальным 404


@app.get("/", include_in_schema=False)
async def index():
    """Главная страница Mini App. no-cache, чтобы Telegram не держал старую версию."""
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Фронтенд не найден (static/index.html).")
    return FileResponse(index_file, headers={"Cache-Control": "no-cache"})


# Монтируем static ПОСЛЕ API-маршрутов: css/js доступны по /static/...
class NoCacheStatic(StaticFiles):
    """Файлы всегда сверяются с сервером (будет 304, если не менялись)."""
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


class CarImagesStatic(StaticFiles):
    """Картинки машин (~100 КБ каждая) и косметики (шаг 22: темы и аватары, WebP) кэшируются
    на сутки: меняются редко. Заменяя картинку, давай ей новое имя файла (и обнови каталог)."""
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp


# Картинки машин монтируем РАНЬШЕ общего /static: Starlette берёт первое совпадение
app.mount("/static/cars", CarImagesStatic(directory=CARS_DIR), name="car-images")
# Картинки косметики (шаг 22); их наличие проверяет cosmetics_data.load()
app.mount("/static/cosmetics", CarImagesStatic(directory=COSMETICS_DIR), name="cosmetic-images")

# Монтируем static ПОСЛЕ API-маршрутов: css/js доступны по /static/...
app.mount("/static", NoCacheStatic(directory=STATIC_DIR), name="static")
