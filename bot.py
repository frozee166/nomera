"""Telegram-бот: команда /start с кнопкой, открывающей Mini App."""
import html

from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

import config

router = Router()
dp = Dispatcher()
dp.include_router(router)


def create_bot() -> Bot:
    """Бот создаётся при старте сервиса (а не при импорте), чтобы токен брался из окружения."""
    return Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    # Кнопки web_app работают только в личке с ботом
    if message.chat.type != "private":
        await message.answer("Откройте личный чат со мной и нажмите /start 🎄")
        return

    name = html.escape(message.from_user.first_name) if message.from_user else "коллекционер"
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🚗 Открыть NOMER CLUB",
                    web_app=WebAppInfo(url=config.WEBAPP_URL),
                )
            ]
        ]
    )
    await message.answer(
        f"🎄 <b>NOMER CLUB</b>\n\n"
        f"Привет, {name}! Собирай коллекцию автономеров, "
        f"поднимайся в рейтинге и становись легендой гаража.\n\n"
        f"Нажми кнопку ниже, чтобы начать.",
        reply_markup=keyboard,
    )
