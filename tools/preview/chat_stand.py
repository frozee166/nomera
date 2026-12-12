"""Стенд: общий чат (шаг 23) — моки /api/chat*, /api/admin/chat/* и жалобы kind=chat в /api/reports.

Только стандартная библиотека и чистые модули проекта (chat_config, services.moderation): тексты
проверяются той же функцией text_problem, что и в боевом API (коды chat_*). Формат ответов и коды
ошибок — как в routes/chat.py (docs/api.md). Состояние живёт до перезапуска стенда, своё у сценария
и набора вариантов.

Сценарии: full — 60 сообщений за 2 часа от игроков топа стенда (длинный ник с тегом и VIP, сообщение
300 символов без пробелов, удалённый игрок с ником null, свои сообщения), 6 непрочитанных
(разделитель «Непрочитанные сообщения» на первой странице); long — 300 сообщений; empty — ни одного.
Варианты ?chat=… через запятую (CHAT_VARIANTS):
  muted — мут чата на 5 ч; lowlevel — 2 уровень; newacc — аккаунт моложе суток (ещё 19 ч);
  readonly — «только чтение» включено; slow — пауза 30 с; blocked — я заблокировал третьего игрока
  (его сообщений нет, blocked_ids); unread — 150 сообщений, из них 80 непрочитанных (открытие
  с первого непрочитанного, has_more_after);
  admin — я админ: «только чтение» меня не держит, работают /api/admin/chat/*.
Ошибка сети при отправке — &fail=chat/send; живые пачки — window.__nomeraWs.emit (docs/preview.md)."""
from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from threading import RLock

import chat_config as cc
from services.moderation import clean_text, text_problem

CHAT_VARIANTS = ("muted", "lowlevel", "newacc", "readonly", "slow", "blocked", "unread", "admin")
LONG_WORD = ("Номер" + "АВТО777" * 60)[:cc.CHAT_TEXT_MAX]   # 300 символов без пробелов
CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
CURSOR_RE = re.compile(r"^(\d{1,15})_([0-9a-f]{24})$")
GHOST_ID = 1_000_000_990   # удалённый игрок (ник null)
PHRASES = ("Всем привет!", "Кто выбил золотой номер сегодня?", "Продам А777АА на рынке, недорого",
           "Дуэль кто-нибудь? Моя машина разогнана", "Апгрейдер сегодня щедрый 🔥",
           "Где взять снежинку?", "Только что собрал серию 111", "ГГ, хорошая гонка",
           "Как поставить номер на машину?", "Вечером турнир в топе, готовьтесь",
           "Спасибо за обмен!", "Ещё 2 уровня до тега «Ветеран»")
ERRORS = {
    "chat_room": (400, "Такой комнаты нет."),
    "chat_cursor": (400, "Некорректная позиция в чате."),
    "chat_client_id": (400, "Некорректный идентификатор сообщения."),
    "chat_read_only": (403, "Чат временно только для чтения."),
    "chat_muted": (403, "Вы ограничены в чате."),
    "chat_level": (403, ""),
    "chat_new_account": (403, ""),
    "chat_slow": (429, ""),
    "chat_duplicate": (429, "Вы уже отправили это сообщение."),
    "chat_message_not_found": (404, "Сообщение не найдено."),
    "chat_slow_value": (400, f"Пауза — целое число секунд от {cc.CHAT_SLOW_MIN} до {cc.CHAT_SLOW_MAX}."),
    "chat_mute_hours": (400, "Срок мута должен быть от 0 до 720 часов."),
    "report": (400, "Некорректная жалоба."),
    "not_found": (404, "Не найдено."),
}
_LOCK = RLock()
_STATES: dict[str, dict] = {}


class StandError(Exception):
    def __init__(self, code: str, message: str | None = None, status: int | None = None, **extra):
        super().__init__(message or ERRORS[code][1])
        self.code, self.status, self.extra = code, status or ERRORS[code][0], extra

    def body(self) -> dict:
        return {"error": str(self), "code": self.code, **self.extra}


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


def _oid() -> str:
    return secrets.token_hex(12)


def _card(p: dict) -> dict:
    """Карточка автора, как cosmetics.player_card: id, ник, аватар, вид, уровень, VIP."""
    return {"id": p["id"], "nickname": p.get("nickname"), "avatar": p.get("avatar"), "look": p.get("look"),
            "level": p.get("level"), "vip": bool(p.get("is_vip") or p.get("vip"))}


def _new_state(scenario: str, variants: frozenset, people: list[dict], me: dict, now: datetime) -> dict:
    st = {"me": me["id"], "people": {me["id"]: _card({**me, "level": 2 if "lowlevel" in variants else me.get("level", 12)})},
          "messages": [], "seen": None, "blocked": set(), "last_at": None, "last_text": None,
          "read_only": "readonly" in variants, "slow": 30 if "slow" in variants else cc.CHAT_SLOW_DEFAULT,
          "chat_muted_until": now + timedelta(hours=5) if "muted" in variants else None, "muted_until": None,
          "created_at": now - timedelta(hours=5) if "newacc" in variants else now - timedelta(days=30),
          "admin": "admin" in variants, "reports": set(), "admin_log": []}
    others = [p for p in people if p["id"] != me["id"]][:12]
    for p in others:
        st["people"][p["id"]] = _card(p)
    st["people"][GHOST_ID] = _card({"id": GHOST_ID})
    if "blocked" in variants and len(others) > 2:
        st["blocked"].add(others[2]["id"])
    count = {"empty": 0, "long": 300}.get(scenario, 60)
    if "unread" in variants and count:
        count = max(count, 150)   # 80 непрочитанных и ещё 70 прочитанных выше
    authors = [p["id"] for p in others] + [GHOST_ID]
    start = now - timedelta(hours=2 if count <= 60 else 24)
    step = (now - start) / max(count, 1)
    for i in range(count):
        if i % 9 == 4:
            author = me["id"]
        else:
            author = authors[(i * 7) % len(authors)]
        text = LONG_WORD if i == 17 else PHRASES[i % len(PHRASES)]
        st["messages"].append({"id": _oid(), "room": "global", "from_id": author, "text": text,
                               "created_at": start + step * i, "deleted": i == 25, "client_id": None})
    if count:
        unread = 80 if "unread" in variants else 6
        idx = max(0, count - 1 - unread)
        st["seen"] = _key(st["messages"][idx]) if count > unread else None
    return st


def state_for(key: str, scenario: str, variants: frozenset, people: list[dict], me: dict) -> dict:
    with _LOCK:
        if key not in _STATES:
            _STATES[key] = _new_state(scenario, variants, people, me, datetime.now(timezone.utc))
        return _STATES[key]


def set_block(user_id, on: bool) -> None:
    """Блок из /api/blocks (моки dm_stand) скрывает автора и в чате — во всех состояниях стенда."""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return
    with _LOCK:
        for st in _STATES.values():
            (st["blocked"].add if on else st["blocked"].discard)(uid)


def person(user_id) -> dict | None:
    """Автор чата стенда по id (для блока из меню сообщения: моки /api/blocks знают только людей DM)."""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    with _LOCK:
        for st in _STATES.values():
            if uid in st["people"]:
                return dict(st["people"][uid])
    return None


def _key(m: dict) -> tuple:
    return (int(m["created_at"].timestamp() * 1000), m["id"])


def _cursor(key: tuple | None) -> str | None:
    return f"{key[0]}_{key[1]}" if key else None


def _decode(cursor: str) -> tuple:
    match = CURSOR_RE.match(cursor or "")
    if not match:
        raise StandError("chat_cursor")
    return (int(match.group(1)), match.group(2))


def _public(st: dict, m: dict, me: int) -> dict:
    out = {"id": m["id"], "room": m["room"], "from_id": m["from_id"], "text": m["text"],
           "created_at": _iso(m["created_at"]), "cursor": _cursor(_key(m)),
           "user": dict(st["people"].get(m["from_id"]) or _card({"id": m["from_id"]}))}
    if m.get("client_id") and m["from_id"] == me:
        out["client_id"] = m["client_id"]
    return out


def _write_problem(st: dict, now: datetime) -> StandError | None:
    """Как chat_rules.write_problem: только чтение (кроме админа), мут, уровень, возраст аккаунта."""
    if st["read_only"] and not st["admin"]:
        return StandError("chat_read_only")
    mutes = [t for t in (st["muted_until"], st["chat_muted_until"]) if t and t > now]
    if mutes:
        until = max(mutes)
        return StandError("chat_muted", f"Вы ограничены до {until.strftime('%d.%m.%Y %H:%M UTC')}",
                          until=_iso(until))
    level = st["people"][st["me"]]["level"] or 1
    if level < cc.CHAT_MIN_LEVEL:
        return StandError("chat_level", f"Писать можно с {cc.CHAT_MIN_LEVEL} уровня · у вас {level}",
                          level=level, need_level=cc.CHAT_MIN_LEVEL)
    until = st["created_at"] + timedelta(hours=cc.CHAT_MIN_ACCOUNT_HOURS)
    if until > now:
        hours = max(1, -(-int((until - now).total_seconds()) // 3600))
        return StandError("chat_new_account", f"Писать можно через {hours} ч после регистрации",
                          until=_iso(until), hours_left=hours)
    return None


def _repeat_key(text: str) -> str:
    return " ".join(text.split()).casefold()


def _pace_problem(st: dict, now: datetime, text: str) -> StandError | None:
    last = st["last_at"]
    if last is None:
        return None
    passed = (now - last).total_seconds()
    if st["last_text"] == _repeat_key(text) and passed < cc.CHAT_REPEAT_SECONDS:
        return StandError("chat_duplicate", retry_after=max(1, int(cc.CHAT_REPEAT_SECONDS - passed + 0.999)))
    if passed < st["slow"]:
        wait = max(1, int(st["slow"] - passed + 0.999))
        return StandError("chat_slow", f"Слишком часто. Подождите {wait} с.", retry_after=wait)
    return None


def _state(st: dict, now: datetime) -> dict:
    problem = _write_problem(st, now)
    mutes = [t for t in (st["muted_until"], st["chat_muted_until"]) if t and t > now]
    until = st["created_at"] + timedelta(hours=cc.CHAT_MIN_ACCOUNT_HOURS)
    return {"can_send": problem is None, "reason": problem.code if problem else None,
            "message": str(problem) if problem else None, "read_only": st["read_only"],
            "muted_until": _iso(max(mutes)) if mutes else None,
            "level": st["people"][st["me"]]["level"], "need_level": cc.CHAT_MIN_LEVEL,
            "new_account_until": _iso(until) if until > now else None, "slow_seconds": st["slow"],
            "text_max": cc.CHAT_TEXT_MAX, "ttl_days": cc.CHAT_TTL_DAYS, "is_admin": st["admin"]}


def _int(value, default: int, lo: int, hi: int) -> int:
    try:
        return min(hi, max(lo, int(value)))
    except (TypeError, ValueError):
        return default


def _room(value) -> str:
    room = value or cc.CHAT_DEFAULT_ROOM
    if room not in cc.CHAT_ROOMS:
        raise StandError("chat_room")
    return room


def handle(method: str, path: str, q: dict, body: dict, st: dict, me: dict) -> tuple[int, dict]:
    """Ответ стенда (статус, JSON) для пути после /api/."""
    try:
        with _LOCK:
            return 200, _route(method, path, q, body or {}, st, me["id"])
    except StandError as exc:
        return exc.status, exc.body()


def is_chat_path(path: str, body: dict | None) -> bool:
    return (path == "chat" or path.startswith("chat/") or path.startswith("admin/chat/")
            or (path == "reports" and (body or {}).get("kind") == "chat"))


def _visible(st: dict, room: str) -> list[dict]:
    return [m for m in st["messages"] if m["room"] == room and not m["deleted"] and m["from_id"] not in st["blocked"]]


def _route(method: str, path: str, q: dict, body: dict, st: dict, uid: int) -> dict:
    now = datetime.now(timezone.utc)
    if path == "chat" and method == "GET":
        room = _room(q.get("room"))
        before, after = q.get("before"), q.get("after")
        if before and after:
            raise StandError("chat_cursor", "Укажите только один курсор: before или after.")
        limit = _int(q.get("limit"), cc.CHAT_PAGE_DEFAULT, 1, cc.CHAT_PAGE_MAX)
        rows = _visible(st, room)
        unread_more = False
        if before:
            key = _decode(before)
            page = [m for m in rows if _key(m) < key][-limit:][::-1]
        elif after:
            key = _decode(after)
            page = [m for m in rows if _key(m) > key][:limit][::-1]
        else:
            page = None
            if st["seen"]:
                newer = [m for m in rows if _key(m) > st["seen"]]
                if len([m for m in newer if m["from_id"] != uid]) > limit:
                    page, unread_more = newer[:limit][::-1], True
            if page is None:
                page = rows[-limit:][::-1]
        items = [_public(st, m, uid) for m in page]
        return {"room": room, "items": items,
                "next_before": items[-1]["cursor"] if items and (unread_more or (not after and len(page) == limit)) else None,
                "has_more_after": unread_more or (bool(after) and len(page) == limit),
                "read_cursor": _cursor(st["seen"]), "state": _state(st, now), "blocked_ids": sorted(st["blocked"])}
    if path == "chat/send" and method == "POST":
        room = _room(body.get("room"))
        text = clean_text(body.get("text"))
        problem = text_problem(text, cc.CHAT_TEXT_MAX, "chat")
        if problem:
            raise StandError(problem[0], problem[1], 400)
        client_id = body.get("client_id")
        if client_id is not None and not (isinstance(client_id, str) and CLIENT_ID_RE.match(client_id)):
            raise StandError("chat_client_id")
        if client_id:
            existing = next((m for m in st["messages"] if m["from_id"] == uid and m["client_id"] == client_id), None)
            if existing:
                return {"ok": True, "duplicate": True, "message": _public(st, existing, uid)}
        problem = _write_problem(st, now) or _pace_problem(st, now, text)
        if problem:
            raise problem
        msg = {"id": _oid(), "room": room, "from_id": uid, "text": text, "created_at": now,
               "deleted": False, "client_id": client_id}
        st["messages"].append(msg)
        st["last_at"], st["last_text"], st["seen"] = now, _repeat_key(text), _key(msg)
        return {"ok": True, "duplicate": False, "message": _public(st, msg, uid)}
    if path == "chat/read" and method == "POST":
        key = _decode(body.get("cursor"))
        if key[0] > (now + timedelta(minutes=1)).timestamp() * 1000:
            raise StandError("chat_cursor")
        if st["seen"] is None or key > st["seen"]:
            st["seen"] = key
        return {"ok": True, "read_cursor": _cursor(st["seen"])}
    if path == "reports" and method == "POST":
        msg = next((m for m in st["messages"] if m["id"] == body.get("message_id")), None)
        if msg is None:
            raise StandError("chat_message_not_found", "Сообщение не найдено.", 404)
        if body.get("reason") not in ("spam", "abuse", "scam", "other"):
            raise StandError("report", status=422)
        if msg["from_id"] == uid:
            raise StandError("report", "Нельзя пожаловаться на себя.")
        if msg["deleted"]:
            return {"ok": True, "ignored": True}
        ignored = msg["id"] in st["reports"]
        st["reports"].add(msg["id"])
        return {"ok": True, "ignored": ignored}
    if path.startswith("admin/chat/"):
        return _admin(method, path[len("admin/chat/"):], q, body, st, uid, now)
    raise StandError("not_found", "Не найдено (стенд).")


def _admin(method: str, sub: str, q: dict, body: dict, st: dict, uid: int, now: datetime) -> dict:
    if not st["admin"]:
        raise StandError("not_found")
    if sub == "settings" and method == "GET":
        return {"ok": True, "read_only": st["read_only"], "slow_seconds": st["slow"]}
    if sub == "settings" and method == "POST":
        changes = {}
        if body.get("read_only") is not None:
            changes["read_only"] = bool(body["read_only"])
        if body.get("slow_seconds") is not None:
            slow = body["slow_seconds"]
            if isinstance(slow, bool) or not isinstance(slow, int) or not cc.CHAT_SLOW_MIN <= slow <= cc.CHAT_SLOW_MAX:
                raise StandError("chat_slow_value")
            changes["slow_seconds"] = slow
        if not changes:
            raise StandError("chat_slow_value", "Нет изменений.")
        st["read_only"] = changes.get("read_only", st["read_only"])
        st["slow"] = changes.get("slow_seconds", st["slow"])
        st["admin_log"].append(("chat_settings", changes))
        return {"ok": True, "read_only": st["read_only"], "slow_seconds": st["slow"]}
    if sub == "delete" and method == "POST":
        msg = next((m for m in st["messages"] if m["id"] == body.get("message_id")), None)
        if msg is None:
            raise StandError("chat_message_not_found")
        already = msg["deleted"]
        msg["deleted"] = True
        if not already:
            st["admin_log"].append(("chat_delete", msg["id"]))
        return {"ok": True, "already": already}
    if sub == "mute" and method == "POST":
        hours, scope, target = body.get("hours"), body.get("scope", "chat"), body.get("user_id")
        if isinstance(hours, bool) or not isinstance(hours, int) or not 0 <= hours <= 720:
            raise StandError("chat_mute_hours")
        if target not in st["people"] or scope not in ("chat", "all"):
            raise StandError("not_found", "Игрок не найден.")
        until = now + timedelta(hours=hours) if hours else None
        if target == uid:
            st["chat_muted_until" if scope == "chat" else "muted_until"] = until
        st["admin_log"].append(("chat_mute", target, scope, hours))
        return {"ok": True, "user_id": target, "scope": scope, "until": _iso(until)}
    if sub.startswith("user/") and method == "GET":
        target = _int(sub[len("user/"):], 0, 0, 10 ** 15)
        rows = [m for m in st["messages"] if m["from_id"] == target]
        if q.get("before"):
            key = _decode(q["before"])
            rows = [m for m in rows if _key(m) < key]
        page = rows[-cc.CHAT_ADMIN_PAGE:][::-1]
        items = []
        for m in page:
            it = _public(st, m, -1)
            it.pop("user", None)
            it.update(deleted=m["deleted"], deleted_at=None, deleted_by=None, delete_reason=None)
            items.append(it)
        return {"user": dict(st["people"].get(target) or _card({"id": target})),
                "muted_until": _iso(st["muted_until"]) if target == uid else None,
                "chat_muted_until": _iso(st["chat_muted_until"]) if target == uid else None,
                "items": items, "next_before": items[-1]["cursor"] if len(page) == cc.CHAT_ADMIN_PAGE else None}
    raise StandError("not_found", "Не найдено (стенд).")
