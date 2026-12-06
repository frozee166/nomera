"""Конфигурация сервиса. Все секреты берутся ТОЛЬКО из переменных окружения."""
import hashlib
import os

# Токен бота от @BotFather
BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")
# Строка подключения MongoDB Atlas (mongodb+srv://...)
MONGO_URI: str = os.getenv("MONGO_URI", "")
# Публичный https-адрес сервиса на Render, без слеша в конце:
# например https://nomer-club.onrender.com
WEBHOOK_URL: str = os.getenv("WEBHOOK_URL", "").rstrip("/")
# Адрес Mini App. Фронтенд раздаёт сам FastAPI, поэтому обычно он равен WEBHOOK_URL
WEBAPP_URL: str = os.getenv("WEBAPP_URL", "").rstrip("/")

# Имя базы данных (необязательная переменная)
DB_NAME: str = os.getenv("DB_NAME", "nomer_club")

# Настройки проверки текста. Список стоп-слов задаётся через запятую; по умолчанию пуст.
ALLOW_LINKS: bool = os.getenv("ALLOW_LINKS", "false").strip().lower() in {"1", "true", "yes"}
STOP_WORDS: tuple[str, ...] = tuple(
    word.strip().casefold() for word in os.getenv("STOP_WORDS", "").split(",") if word.strip()
)

# Антискип: игрок может закрепить не более трёх редкостей/номеров.
ANTISKIP_MAX_ENTRIES = 3
ANTISKIP_LOCK_SECONDS = 5
ANTISKIP_SELECTABLE_RARITIES = ("rare", "epic")
AUTO_PROTECTED_RARITIES = ("legendary", "mythic")

# Путь, на который Telegram присылает обновления
WEBHOOK_PATH: str = "/webhook"
# Секрет для заголовка X-Telegram-Bot-Api-Secret-Token. Выводим из токена бота,
# чтобы не заводить ещё одну переменную (допустимы символы A-Z a-z 0-9 _ -).
WEBHOOK_SECRET: str = hashlib.sha256(("webhook:" + BOT_TOKEN).encode()).hexdigest()[:32]


def validate() -> None:
    """Проверяем, что все нужные переменные заданы. Иначе падаем с понятным текстом."""
    values = {
        "BOT_TOKEN": BOT_TOKEN,
        "MONGO_URI": MONGO_URI,
        "WEBHOOK_URL": WEBHOOK_URL,
        "WEBAPP_URL": WEBAPP_URL,
    }
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise RuntimeError("Не заданы переменные окружения: " + ", ".join(missing))

    # Telegram принимает только https для вебхука и Mini App
    for name in ("WEBHOOK_URL", "WEBAPP_URL"):
        if not values[name].startswith("https://"):
            raise RuntimeError(f"{name} должен начинаться с https://")
