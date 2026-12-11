"""Стенд: личные сообщения, блокировки и жалобы (шаг 21) — моки /api/dm/*, /api/blocks, /api/reports.

Только стандартная библиотека и чистые модули проекта (dm_config, services.moderation): тексты
проверяются той же функцией text_problem, что и в боевом API. Формат ответов и коды ошибок —
как в routes/dm.py (docs/api.md). Состояние живёт до перезапуска стенда, своё у каждого сценария.

Собеседники сценария full (id = DM_BASE + n):
  1 GoldDriver — 2 непрочитанных, короткий диалог;
  2 длинный ник с тегом и VIP — длинный диалог (75 сообщений, страницы по 30) и сообщение 500 символов без пробелов;
  3 NightRoad — заблокирован мной («Вы заблокировали игрока», «Разблокировать»);
  4 AutoFan — заблокировал меня («Нельзя написать этому игроку»);
  5 удалённый игрок (ник null);
  6 RoadStar — последнее сообщение старше срока хранения (превью «Сообщения удалены»);
  7 PlateHunter — 5 моих сообщений без ответа (лимит);
long — ещё 40 диалогов (вторая страница списка), empty — ни одного. ?dm=muted — я в муте.
Ошибка сети при отправке — &fail=dm/send; входящее — window.__nomeraWs.emit (docs/preview.md)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from threading import RLock

import dm_config as dc
from services.moderation import clean_text, text_problem

DM_BASE = 1_000_000_500
DM_VARIANTS = ("muted",)
LONG_WORD = ("Номер" + "АВТО777" * 80)[:dc.DM_TEXT_MAX]   # 500 символов без пробелов
CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
CURSOR_RE = re.compile(r"^(\d{1,15})_([0-9a-f]{24})$")
ERRORS = {
    "dm_self": (400, "Нельзя написать самому себе."),
    "dm_player": (400, "Некорректный игрок."),
    "player_not_found": (404, "Игрок не найден."),
    "dm_cursor": (400, "Некорректная позиция в диалоге."),
    "dm_client_id": (400, "Некорректный client_id."),
    "dm_thread_not_found": (404, "Диалог не найден."),
    "dm_blocked": (403, "Нельзя написать этому игроку."),
    "dm_muted": (403, "Вы временно не можете писать сообщения."),
    "dm_rate": (429, "Слишком много сообщений. Подождите минуту."),
    "dm_unanswered": (429, f"Нельзя отправить больше {dc.DM_MAX_UNANSWERED} сообщений подряд без ответа."),
}
_LOCK = RLock()
_STATES: dict[str, dict] = {}


class StandError(Exception):
    def __init__(self, code: str, message: str | None = None, status: int | None = None, **extra):
        super().__init__(message or ERRORS[code][1])
        self.code, self.status, self.extra = code, status or ERRORS[code][0], extra

    def body(self) -> dict:
        return {"error": str(self), "code": self.code, **self.extra}


def _iso(at: datetime) -> str:
    return at.isoformat()


def _person(n: int, nickname, avatar="car", tag=None, vip=False, level=10, look_of=None) -> dict:
    look = look_of(avatar, tag) if look_of else None
    return {"id": DM_BASE + n, "nickname": nickname, "avatar": avatar if nickname else None,
            "look": look if nickname else None, "level": level if nickname else None, "vip": bool(vip and nickname)}


def add_person(st: dict, p: dict) -> None:
    """Игрок стенда вне готовых диалогов (например, из топа): для кнопки «Написать» в профиле (шаг 21, фаза 3)."""
    with _LOCK:
        if p["id"] not in st["people"]:
            st["people"][p["id"]] = {"id": p["id"], "nickname": p["nickname"], "avatar": p["avatar"],
                                     "look": p.get("look"), "level": p.get("level"), "vip": bool(p.get("is_vip"))}


def _new_state(scenario: str, now: datetime, look_of) -> dict:
    st = {"people": {}, "threads": {}, "messages": {}, "blocked_by_me": set(), "blocked_by_them": set(),
          "hidden": set(), "seq": 0, "notify_dm": True, "reports": []}

    def msg(other: int, from_id: int, text: str, at: datetime) -> None:
        st["seq"] += 1
        st["messages"].setdefault(other, []).append(
            {"id": f"{st['seq']:024x}", "from_id": from_id, "text": text, "created_at": at})

    if scenario == "empty":
        return st
    people = [
        _person(1, "GoldDriver", "gentleman", level=15, look_of=look_of),
        _person(2, "ОченьДлинныйНик7", "crown", tag="tag_collector", vip=True, level=34, look_of=look_of),
        _person(3, "NightRoad", "helmet", level=8, look_of=look_of),
        _person(4, "AutoFan", "car", level=21, look_of=look_of),
        _person(5, None),
        _person(6, "RoadStar", "car", level=5, look_of=look_of),
        _person(7, "PlateHunter", "helmet", tag="tag_rookie", level=12, look_of=look_of),
    ]
    if scenario == "long":
        people += [_person(10 + i, f"Driver_{i:03d}", ("car", "gentleman", "helmet")[i % 3],
                           vip=i % 5 == 0, level=3 + i, look_of=look_of) for i in range(40)]
    me = "me"
    for p in people:
        st["people"][p["id"]] = p
    o = {n: DM_BASE + n for n in range(60)}
    msg(o[1], me, "Привет! Есть обмен на твой эпический номер?", now - timedelta(hours=3))
    msg(o[1], o[1], "Привет, давай посмотрим", now - timedelta(minutes=40))
    msg(o[1], o[1], "Кинул предложение в обменах", now - timedelta(minutes=12))
    start = now - timedelta(days=2)
    for i in range(75):
        msg(o[2], me if i % 3 == 0 else o[2], f"Сообщение номер {i + 1} в длинном диалоге", start + timedelta(minutes=20 * i))
    msg(o[2], o[2], LONG_WORD, now - timedelta(minutes=5))
    msg(o[3], o[3], "Продам машину дёшево", now - timedelta(days=1))
    msg(o[4], me, "Как дела с гаражом?", now - timedelta(days=3))
    msg(o[5], o[5], "Привет от удалённого игрока", now - timedelta(days=4))
    msg(o[6], o[6], "Старое сообщение", now - timedelta(days=dc.DM_TTL_DAYS + 2))
    for i in range(dc.DM_MAX_UNANSWERED):
        msg(o[7], me, f"Ответь, пожалуйста ({i + 1})", now - timedelta(hours=5 - i))
    for i in range(40 if scenario == "long" else 0):
        msg(o[10 + i], o[10 + i] if i % 2 else me, f"Диалог {i + 1}", now - timedelta(days=5, minutes=i))
    st["blocked_by_me"].add(o[3])
    st["blocked_by_them"].add(o[4])
    for other, items in st["messages"].items():
        # Непрочитанные: входящие после моего последнего сообщения (у GoldDriver — 2, у длинного — 1)
        unread = 0
        for m in reversed(items):
            if m["from_id"] == me:
                break
            unread += 1
        st["threads"][other] = {"unread": unread if other in (o[1], o[2]) else 0}
        for m in items:
            if m["from_id"] == me:
                m["from_id"] = None   # проставляется при выдаче (мой id приходит из профиля)
    return st


def state_for(key: str, scenario: str, look_of=None) -> dict:
    with _LOCK:
        if key not in _STATES:
            _STATES[key] = _new_state(scenario, datetime.now(timezone.utc), look_of)
        return _STATES[key]


def _cursor(m: dict) -> str:
    return f"{int(m['created_at'].timestamp() * 1000)}_{m['id']}"


def _key(m: dict) -> tuple:
    return (int(m["created_at"].timestamp() * 1000), m["id"])


def _decode(cursor: str) -> tuple:
    match = CURSOR_RE.match(cursor or "")
    if not match:
        raise StandError("dm_cursor")
    return (int(match.group(1)), match.group(2))


def _public(m: dict, me: int) -> dict:
    out = {"id": m["id"], "from_id": me if m["from_id"] is None else m["from_id"], "text": m["text"],
           "created_at": _iso(m["created_at"]), "cursor": _cursor(m)}
    if m.get("client_id") and out["from_id"] == me:
        out["client_id"] = m["client_id"]
    return out


def _unanswered(st: dict, other: int) -> int:
    count = 0
    for m in reversed(st["messages"].get(other, [])):
        if m["from_id"] is not None:
            break
        count += 1
    return count


def _counts(st: dict) -> dict:
    rows = [t["unread"] for other, t in st["threads"].items() if t["unread"] and other not in st["hidden"]]
    return {"unread_threads": len(rows), "unread_messages": sum(rows)}


def _state(st: dict, other: int, muted_until: datetime | None, now: datetime) -> dict:
    unanswered = _unanswered(st, other)
    by_me, by_them = other in st["blocked_by_me"], other in st["blocked_by_them"]
    muted = muted_until is not None and muted_until > now
    reason = ("blocked_by_me" if by_me else "dm_blocked" if by_them else "dm_muted" if muted
              else "dm_unanswered" if unanswered >= dc.DM_MAX_UNANSWERED else None)
    return {"can_send": reason is None, "reason": reason, "blocked_by_me": by_me, "blocked_by_them": by_them,
            "muted_until": _iso(muted_until) if muted else None,
            "unanswered_left": max(0, dc.DM_MAX_UNANSWERED - unanswered),
            "text_max": dc.DM_TEXT_MAX, "ttl_days": dc.DM_TTL_DAYS}


def _int(value, default: int, lo: int, hi: int) -> int:
    try:
        return min(hi, max(lo, int(value)))
    except (TypeError, ValueError):
        return default


def _other(st: dict, raw, me: int) -> int:
    try:
        other = int(raw)
    except (TypeError, ValueError):
        raise StandError("dm_player")
    if other == me:
        raise StandError("dm_self")
    if other <= 0:
        raise StandError("dm_player")
    if other not in st["people"]:
        raise StandError("player_not_found")
    return other


def handle(method: str, path: str, q: dict, body: dict, st: dict, me: dict,
           muted: bool = False) -> tuple[int, dict]:
    """Ответ стенда (статус, JSON) для пути после /api/ или (404, …), если путь не про DM."""
    try:
        with _LOCK:
            return 200, _route(method, path, q, body or {}, st, me, muted)
    except StandError as exc:
        return exc.status, exc.body()


def _route(method: str, path: str, q: dict, body: dict, st: dict, me: dict, muted: bool) -> dict:
    uid = me["id"]
    now = datetime.now(timezone.utc)
    muted_until = now + timedelta(hours=5) if muted else None
    if path == "dm/threads" and method == "GET":
        per = _int(q.get("per_page"), dc.DM_PAGE_DEFAULT, 1, dc.DM_PAGE_MAX)
        page = _int(q.get("page"), 1, 1, 10_000)
        rows = sorted(((other, msgs[-1]) for other, msgs in st["messages"].items()
                       if msgs and other not in st["hidden"]), key=lambda r: _key(r[1]), reverse=True)
        items = []
        for other, last in rows[(page - 1) * per:page * per]:
            expired = last["created_at"] <= now - timedelta(days=dc.DM_TTL_DAYS)
            items.append({"user": dict(st["people"][other]), "last_text": None if expired else last["text"],
                          "expired": expired, "last_from": uid if last["from_id"] is None else last["from_id"],
                          "last_at": _iso(last["created_at"]), "unread": st["threads"][other]["unread"]})
        return {"items": items, "page": page, "per_page": per, "total": len(rows),
                "pages": max(1, -(-len(rows) // per))}
    if path.startswith("dm/with/") and method == "GET":
        other = _other(st, path.rsplit("/", 1)[1], uid)
        before, after = q.get("before"), q.get("after")
        if before and after:
            raise StandError("dm_cursor")
        limit = _int(q.get("limit"), dc.DM_PAGE_DEFAULT, 1, dc.DM_PAGE_MAX)
        msgs = sorted(st["messages"].get(other, []), key=_key, reverse=True)
        msgs = [m for m in msgs if m["created_at"] > now - timedelta(days=dc.DM_TTL_DAYS)]   # «TTL»
        if before:
            edge = _decode(before)
            msgs = [m for m in msgs if _key(m) < edge]
        has_more_after = False
        if after:
            edge = _decode(after)
            newer = [m for m in msgs if _key(m) > edge]
            has_more_after = len(newer) > limit
            msgs = newer[-limit:]
        page = msgs[:limit]
        if not before and other in st["threads"] and st["threads"][other]["unread"]:
            st["threads"][other]["unread"] = 0
        items = [_public(m, uid) for m in page]
        return {"user": dict(st["people"][other]), "state": _state(st, other, muted_until, now), "items": items,
                "next_before": items[-1]["cursor"] if not after and len(page) == limit else None,   # как в API
                "has_more_after": has_more_after}
    if path == "dm/read" and method == "POST":
        other = _other(st, body.get("user_id"), uid)
        if other in st["threads"]:
            st["threads"][other]["unread"] = 0
        return {"ok": True, **_counts(st)}
    if path == "dm/send" and method == "POST":
        problem = text_problem(body.get("text"))
        if problem:
            raise StandError(problem[0], problem[1], 400)
        cid = body.get("client_id")
        if cid is not None and not (isinstance(cid, str) and CLIENT_ID_RE.match(cid)):
            raise StandError("dm_client_id")
        other = _other(st, body.get("to_id"), uid)
        if cid:
            for m in st["messages"].get(other, []):
                if m.get("client_id") == cid:
                    return {"ok": True, "duplicate": True, "message": _public(m, uid)}
        state = _state(st, other, muted_until, now)
        recent = sum(1 for msgs in st["messages"].values() for m in msgs
                     if m["from_id"] is None and m["created_at"] > now - timedelta(minutes=1))
        if state["can_send"] and recent >= dc.DM_RATE_PER_MIN:
            raise StandError("dm_rate")
        if not state["can_send"]:
            code = "dm_blocked" if state["reason"] in ("blocked_by_me", "dm_blocked") else state["reason"]
            raise StandError(code, until=state["muted_until"]) if code == "dm_muted" else StandError(code)
        st["seq"] += 1
        m = {"id": f"{st['seq']:024x}", "from_id": None, "text": clean_text(body["text"]),
             "created_at": now, "client_id": cid}
        st["messages"].setdefault(other, []).append(m)
        st["threads"].setdefault(other, {"unread": 0})
        st["hidden"].discard(other)
        return {"ok": True, "duplicate": False, "message": _public(m, uid)}
    if path == "dm/hide" and method == "POST":
        other = _other(st, body.get("user_id"), uid)
        if other not in st["messages"]:
            raise StandError("dm_thread_not_found")
        st["hidden"].add(other)
        return {"ok": True}
    if path == "dm/summary" and method == "GET":
        return {**_counts(st), "notify_dm": st["notify_dm"]}
    if path == "dm/notify" and method == "POST":
        st["notify_dm"] = bool(body.get("enabled", True))
        return {"ok": True, "notify_dm": st["notify_dm"]}
    if path == "blocks" and method == "GET":
        return {"items": [{"id": i, "nickname": st["people"][i]["nickname"], "avatar": st["people"][i]["avatar"],
                           "look": st["people"][i]["look"]} for i in sorted(st["blocked_by_me"]) if i in st["people"]]}
    if path == "blocks" and method == "POST":
        other = _other(st, body.get("user_id"), uid)
        st["blocked_by_me"].add(other)
        return {"ok": True, "user_id": other}
    if path.startswith("blocks/") and method == "DELETE":
        other = _int(path.rsplit("/", 1)[1], 0, 0, 10 ** 15)
        st["blocked_by_me"].discard(other)
        return {"ok": True, "user_id": other}
    if path == "reports" and method == "POST":
        other = _other(st, body.get("user_id"), uid)
        if body.get("kind") not in ("dm", "user") or body.get("reason") not in ("spam", "abuse", "scam", "other"):
            raise StandError("dm_player", "Некорректная жалоба.", 422)
        if len(str(body.get("comment") or "")) > dc.REPORT_COMMENT_MAX:
            raise StandError("dm_player", f"Комментарий должен быть не длиннее {dc.REPORT_COMMENT_MAX} символов.", 400)
        ignored = any(r == (other, body["kind"]) for r in st["reports"])
        st["reports"].append((other, body["kind"]))
        return {"ok": True, "ignored": ignored}
    raise StandError("dm_player", "Не найдено (стенд)", 404)
