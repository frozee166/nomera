"""Telegram-бот: команда /start с кнопкой, открывающей Mini App.
Понимает реферальную ссылку: /start ref_<telegram_id>."""
import html
import logging

from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

import config
import referral
import trade_config as tc

log = logging.getLogger("nomer-club.bot")

router = Router()
dp = Dispatcher()
dp.include_router(router)


def create_bot() -> Bot:
    """Бот создаётся при старте сервиса (а не при импорте), чтобы токен брался из окружения."""
    return Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def _names(items: list[str]) -> str:
    """«A777AA77, B111BB77 и ещё 2» (в сообщении не больше NOTICE_MAX_PLATES номеров)."""
    shown = [html.escape(x) for x in items[:tc.NOTICE_MAX_PLATES]]
    text = ", ".join(shown) if shown else "ничего"
    if len(items) > tc.NOTICE_MAX_PLATES:
        text += f" и ещё {len(items) - tc.NOTICE_MAX_PLATES}"
    return text


def is_gift(give: list, want: list, give_laurels: int, want_laurels: int) -> bool:
    """Подарок = номер(а) отдают, взамен ни номеров, ни лавров; лавры тоже не добавляют."""
    return bool(give) and not want and not give_laurels and not want_laurels


async def notify_trade_offer(bot: Bot, to_id: int, from_nick: str, give: list[str], want: list[str],
                             give_laurels: int, want_laurels: int) -> None:
    """Сообщение получателю о новом предложении обмена, с кнопкой открытия Mini App.
    Подарок (шаг 16: номер отдают, взамен ничего) — отдельным текстом «дарит вам номер».
    Best effort: ошибка отправки (игрок не запускал бота или заблокировал его) только пишется в лог
    и никогда не ломает создание предложения."""
    try:
        gift = is_gift(give, want, give_laurels, want_laurels)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🎁 Открыть подарок" if gift else "🔄 Открыть предложение",
                                 web_app=WebAppInfo(url=config.WEBAPP_URL))]])
        if gift:
            word = "номер" if len(give) == 1 else "номера"
            text = (f"🎁 <b>{html.escape(from_nick)}</b> дарит вам {word} {_names(give)}.\n\n"
                    f"Примите подарок в течение {tc.TRADE_TTL_HOURS} ч.")
        else:
            gives = _names(give) + (f" + {give_laurels} лавров" if give_laurels else "")
            wants = _names(want) + (f" + {want_laurels} лавров" if want_laurels else "")
            text = (f"🔄 <b>{html.escape(from_nick)}</b> предлагает вам обмен номерами.\n\n"
                    f"Вы получите: {gives}\nВы отдадите: {wants}\n\n"
                    f"Предложение действует {tc.TRADE_TTL_HOURS} ч.")
        await bot.send_message(to_id, text, reply_markup=keyboard)
    except Exception as exc:
        log.warning("Не удалось уведомить игрока %s об обмене: %s", to_id, exc)


def dm_notice_text(from_nick: str) -> str:
    """Текст уведомления о личном сообщении (шаг 21): только ник отправителя, без текста сообщения."""
    return f"💬 Новое сообщение от <b>{html.escape(from_nick or 'игрок')}</b>."


async def notify_dm(bot: Bot, to_id: int, from_nick: str) -> None:
    """Уведомление о личном сообщении с кнопкой «Открыть». Когда слать, решает routes/dm.py
    (notify_dm, нет живого /ws, не чаще раза в DM_NOTIFY_INTERVAL_SECONDS на получателя).
    Best effort: ошибка отправки только пишется в лог."""
    try:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Открыть", web_app=WebAppInfo(url=config.WEBAPP_URL))]])
        await bot.send_message(to_id, dm_notice_text(from_nick), reply_markup=keyboard)
    except Exception as exc:
        log.warning("Не удалось уведомить игрока %s о личном сообщении: %s", to_id, exc)


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    # Кнопки web_app работают только в личке с ботом
    if message.chat.type != "private":
        await message.answer("Откройте личный чат со мной и нажмите /start 🎄")
        return

    # Реферальная ссылка: запоминаем пригласившего до регистрации.
    # Сбой здесь не должен мешать приветствию.
    ref_id = referral.parse_ref_arg(command.args)
    if ref_id is not None and message.from_user:
        try:
            await referral.save_pending_ref(message.from_user.id, ref_id)
        except Exception:
            log.exception("Не удалось сохранить приглашение %s -> %s",
                          ref_id, message.from_user.id)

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
