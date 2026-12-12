"""Шаг 23: API общего чата на базе в памяти (tests/history_fakes.py).

Отправка и client_id, темп (пауза админа и повтор текста) с откатом отметки при отказе, кто может
писать (уровень, возраст аккаунта, мут с охватом, «только чтение» кроме админов), лента (блокировки
на сервере, удалённые скрыты, курсоры before/after, открытие с непрочитанными), прочитанное, админ
(настройки, мягкое удаление, мут, сообщения игрока, журнал админки), жалоба kind=chat со снимком."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId
from fastapi import HTTPException

import chat_config as cc
import issuing as iss
from history_fakes import FakeDB
from routes import admin as admin_route, chat, reports
from services import chat_settings, msg_cursor, realtime

ME, OTHER, THIRD, ADMIN = 101, 102, 103, 900
NOW = datetime.now(timezone.utc).replace(microsecond=0)   # как в MongoDB: время с точностью до мс


def _user(uid, nick, xp=300, age_days=3, **kw):
    return {"telegram_id": uid, "nickname": nick, "xp": xp, "laurels": 50,
            "created_at": NOW - timedelta(days=age_days), **kw}


@pytest.fixture
def env(monkeypatch):
    db = FakeDB()
    db.patch(monkeypatch, chat, reports, admin_route, chat_settings, iss)
    db.users.docs += [_user(ME, "Me"), _user(OTHER, "Other"), _user(THIRD, "Third"), _user(ADMIN, "Admin")]
    monkeypatch.setenv("ADMIN_TG_IDS", str(ADMIN))
    chat_settings.reset_cache()
    published = {"messages": [], "deleted": [], "settings": []}
    monkeypatch.setattr(realtime, "publish_chat_message", lambda room, m: published["messages"].append((room, m)))
    monkeypatch.setattr(realtime, "publish_chat_deleted", lambda room, i: published["deleted"].append((room, i)))

    async def fake_settings(value):
        published["settings"].append(value)
    monkeypatch.setattr(realtime, "publish_chat_settings", fake_settings)
    yield db, published
    chat_settings.reset_cache()


def run(coro):
    return asyncio.run(coro)


def tg(uid):
    return {"id": uid}


def send(uid, text, client_id=None, room="global"):
    return run(chat.send_message(chat.SendIn(room=room, text=text, client_id=client_id), tg(uid)))


def feed(uid, **kw):
    return run(chat.get_feed(room=kw.pop("room", "global"), before=kw.pop("before", None),
                             after=kw.pop("after", None), limit=kw.pop("limit", cc.CHAT_PAGE_DEFAULT), tg=tg(uid)))


def err(fn, *args, **kw):
    with pytest.raises(HTTPException) as info:
        fn(*args, **kw)
    return info.value


def _rewind(db, uid, seconds):
    """Сдвинуть отметку темпа игрока в прошлое (вместо ожидания паузы)."""
    u = next(d for d in db.users.docs if d["telegram_id"] == uid)
    u["chat_last_at"] = u["chat_last_at"] - timedelta(seconds=seconds)


def _put(db, uid, text, at, room="global", **kw):
    doc = {"_id": ObjectId(), "room": room, "from_id": uid, "text": text, "created_at": at, **kw}
    db.chat_messages.docs.append(doc)
    return doc


def test_send_client_id_and_live_event(env):
    db, published = env
    cid = "c1d2e3f4-0000-4000-8000-000000000001"
    out = send(ME, "  Привет всем ", cid)
    assert out["duplicate"] is False and out["message"]["text"] == "Привет всем"
    assert out["message"]["client_id"] == cid and out["message"]["user"]["nickname"] == "Me"
    again = send(ME, "Привет всем", cid)
    assert again["duplicate"] is True and again["message"]["id"] == out["message"]["id"]
    assert len(db.chat_messages.docs) == 1
    assert len(published["messages"]) == 1
    room, live = published["messages"][0]
    assert room == "global" and "client_id" not in live and live["id"] == out["message"]["id"]
    me = next(d for d in db.users.docs if d["telegram_id"] == ME)
    assert me["chat_seen"]["global"]["id"] == db.chat_messages.docs[0]["_id"]   # своё — прочитано


def test_pace_rejections_roll_back_the_mark(env):
    db, _ = env
    send(ME, "Первое")
    mark = next(d for d in db.users.docs if d["telegram_id"] == ME)["chat_last_at"]
    e = err(send, ME, "Второе")
    assert e.status_code == 429 and e.code == "chat_slow" and e.extra["retry_after"] >= 1
    e = err(send, ME, "первое")
    assert e.code == "chat_duplicate"
    assert next(d for d in db.users.docs if d["telegram_id"] == ME)["chat_last_at"] == mark
    _rewind(db, ME, cc.CHAT_SLOW_DEFAULT + 1)
    send(ME, "Второе")
    _rewind(db, ME, cc.CHAT_SLOW_DEFAULT + 1)
    assert err(send, ME, "второе").code == "chat_duplicate"   # повтор за 2 минуты — даже после паузы
    _rewind(db, ME, cc.CHAT_REPEAT_SECONDS)
    send(ME, "второе")
    assert len(db.chat_messages.docs) == 3


def test_who_can_write(env):
    db, _ = env
    db.users.docs += [_user(201, "Newbie", xp=0), _user(202, "Fresh", age_days=0.5),
                      _user(203, "Muted", chat_muted_until=NOW + timedelta(hours=2)),
                      _user(204, "FullMute", muted_until=NOW + timedelta(hours=1))]
    e = err(send, 201, "Привет")
    assert e.status_code == 403 and e.code == "chat_level" and str(e.detail) == "Писать можно с 3 уровня · у вас 1"
    e = err(send, 202, "Привет")
    assert e.code == "chat_new_account" and e.extra["hours_left"] == 12
    assert err(send, 203, "Привет").code == "chat_muted"
    e = err(send, 204, "Привет")
    assert e.code == "chat_muted" and e.extra["until"] and str(e.detail).startswith("Вы ограничены до ")
    assert err(send, ME, "смотри example.com").code == "chat_links"
    assert err(send, ME, "Привет", room="vip").code == "chat_room"
    assert err(send, 999, "Привет").code == "profile_not_found"
    st = feed(201)["state"]
    assert st["can_send"] is False and st["reason"] == "chat_level" and st["level"] == 1


def test_read_only_and_slow_from_admin_settings(env):
    db, published = env
    out = run(chat.admin_set_settings(chat.SettingsIn(read_only=True, slow_seconds=60), ADMIN))
    assert out == {"ok": True, "read_only": True, "slow_seconds": 60}
    assert published["settings"] == [{"read_only": True, "slow_seconds": 60}]
    log = [d for d in db.admin_log.docs if d["action"] == "chat_settings"]
    assert log and log[0]["payload"] == {"read_only": True, "slow_seconds": 60} and log[0]["tg_id"] == ADMIN
    e = err(send, ME, "Привет")
    assert e.code == "chat_read_only" and str(e.detail) == "Чат временно только для чтения."
    assert feed(ME)["state"]["reason"] == "chat_read_only"
    send(ADMIN, "Админ пишет")                       # админу «только чтение» не мешает
    e = err(send, ADMIN, "Ещё")
    assert e.code == "chat_slow" and e.extra["retry_after"] > 50   # пауза 60 с — и админу
    run(chat.admin_set_settings(chat.SettingsIn(read_only=False), ADMIN))
    chat_settings.reset_cache()                      # другой процесс: читает из базы после кеша
    assert run(chat_settings.get()) == {"read_only": False, "slow_seconds": 60}
    assert err(run, chat.admin_set_settings(chat.SettingsIn(slow_seconds=-1), ADMIN)).code == "chat_slow_value"
    assert err(run, chat.admin_set_settings(chat.SettingsIn(), ADMIN)).status_code == 400
    assert run(chat.admin_get_settings(ADMIN)) == {"ok": True, "read_only": False, "slow_seconds": 60}


def test_feed_blocks_deleted_cursors(env):
    db, _ = env
    db.blocks.docs.append({"blocker_id": ME, "blocked_id": THIRD})
    base = NOW - timedelta(hours=1)
    docs = [_put(db, OTHER if i % 2 else THIRD, f"m{i}", base + timedelta(seconds=i)) for i in range(10)]
    _put(db, OTHER, "удалено", base + timedelta(seconds=20), deleted_at=NOW, deleted_by=ADMIN)
    _put(db, OTHER, "в другой комнате", base, room="other")
    page = feed(ME, limit=3)
    assert [m["text"] for m in page["items"]] == ["m9", "m7", "m5"]   # THIRD заблокирован мной — скрыт
    assert page["blocked_ids"] == [THIRD] and page["next_before"] == page["items"][-1]["cursor"]
    older = feed(ME, before=page["next_before"], limit=3)
    assert [m["text"] for m in older["items"]] == ["m3", "m1"] and older["next_before"] is None
    # THIRD видит всех, включая того, кто его заблокировал, и не знает о блоке
    assert [m["text"] for m in feed(THIRD, limit=2)["items"]] == ["m9", "m8"]
    assert feed(THIRD)["blocked_ids"] == []
    newer = feed(ME, after=msg_cursor.encode(docs[4]["created_at"], docs[4]["_id"]), limit=2)
    assert [m["text"] for m in newer["items"]] == ["m7", "m5"] and newer["has_more_after"] is True
    assert err(feed, ME, before="x", after="y").code == "chat_cursor"
    assert err(feed, ME, before="bad").code == "chat_cursor"
    assert err(feed, ME, room="vip").code == "chat_room"


def test_open_starts_at_first_unread_and_read_cursor_only_grows(env):
    db, _ = env
    base = NOW - timedelta(hours=1)
    docs = [_put(db, OTHER, f"m{i}", base + timedelta(seconds=i)) for i in range(10)]
    first = feed(ME, limit=3)
    assert first["read_cursor"] is None and [m["text"] for m in first["items"]] == ["m9", "m8", "m7"]
    cur2 = msg_cursor.encode(docs[2]["created_at"], docs[2]["_id"])
    assert run(chat.read_feed(chat.ReadIn(cursor=cur2), tg(ME)))["read_cursor"] == cur2
    # Непрочитанных 7 > 3: открытие начинается с первого непрочитанного
    opened = feed(ME, limit=3)
    assert opened["read_cursor"] == cur2 and opened["has_more_after"] is True
    assert [m["text"] for m in opened["items"]] == ["m5", "m4", "m3"] and opened["next_before"]
    # Старый курсор не откатывает прочитанное
    cur1 = msg_cursor.encode(docs[1]["created_at"], docs[1]["_id"])
    assert run(chat.read_feed(chat.ReadIn(cursor=cur1), tg(ME)))["read_cursor"] == cur2
    cur8 = msg_cursor.encode(docs[8]["created_at"], docs[8]["_id"])
    run(chat.read_feed(chat.ReadIn(cursor=cur8), tg(ME)))
    opened = feed(ME, limit=3)   # непрочитанное одно — обычная последняя страница
    assert opened["has_more_after"] is False and [m["text"] for m in opened["items"]] == ["m9", "m8", "m7"]
    future = msg_cursor.encode(NOW + timedelta(hours=1), ObjectId())
    assert err(run, chat.read_feed(chat.ReadIn(cursor=future), tg(ME))).code == "chat_cursor"


def test_admin_delete_mute_and_user_messages(env):
    db, published = env
    msg = send(OTHER, "спам")["message"]
    assert err(run, admin_route.admin_only(tg(ME))).status_code == 404     # не-админу админки нет
    out = run(chat.admin_delete(chat.DeleteIn(message_id=msg["id"], reason="спам"), ADMIN))
    assert out == {"ok": True, "already": False}
    assert published["deleted"] == [("global", msg["id"])]
    assert run(chat.admin_delete(chat.DeleteIn(message_id=msg["id"]), ADMIN))["already"] is True
    assert len(published["deleted"]) == 1
    assert err(run, chat.admin_delete(chat.DeleteIn(message_id=str(ObjectId())), ADMIN)).code == "chat_message_not_found"
    doc = db.chat_messages.docs[0]
    assert doc["deleted_by"] == ADMIN and doc["text"] == "спам"           # запись осталась для разбора
    assert feed(ME)["items"] == [] and feed(OTHER)["items"] == []        # скрыто у всех, и у автора
    hist = run(chat.admin_user_messages(OTHER, None, ADMIN))
    assert hist["items"][0]["deleted"] is True and hist["items"][0]["delete_reason"] == "спам"
    assert hist["user"]["nickname"] == "Other"

    out = run(chat.admin_mute(chat.MuteIn(user_id=OTHER, hours=24, scope="chat"), ADMIN))
    assert out["scope"] == "chat" and out["until"]
    other = next(d for d in db.users.docs if d["telegram_id"] == OTHER)
    assert "chat_muted_until" in other and "muted_until" not in other
    assert err(send, OTHER, "снова").code == "chat_muted"
    run(chat.admin_mute(chat.MuteIn(user_id=OTHER, hours=0, scope="chat"), ADMIN))
    assert "chat_muted_until" not in other
    run(chat.admin_mute(chat.MuteIn(user_id=OTHER, hours=2, scope="all"), ADMIN))
    assert "muted_until" in other
    assert err(run, chat.admin_mute(chat.MuteIn(user_id=OTHER, hours=10_000), ADMIN)).code == "chat_mute_hours"
    assert err(run, chat.admin_mute(chat.MuteIn(user_id=555, hours=1), ADMIN)).status_code == 404
    actions = [d["action"] for d in db.admin_log.docs]
    assert actions.count("chat_delete") == 1 and actions.count("chat_mute") == 3


def test_chat_report_snapshot_duplicates_and_resolve_scope(env):
    db, _ = env
    base = NOW - timedelta(hours=1)
    rows = [_put(db, OTHER, f"m{i}", base + timedelta(seconds=i)) for i in range(15)]
    target = rows[7]

    def report(uid, message_id, **kw):
        body = reports.ReportIn(kind="chat", reason="abuse", message_id=message_id, **kw)
        return run(reports.create_report(body, tg(uid)))

    assert report(ME, str(target["_id"])) == {"ok": True, "ignored": False}
    rep = db.reports.docs[0]
    assert rep["target_id"] == OTHER and rep["message_id"] == target["_id"] and rep["kind"] == "chat"
    texts = [s["text"] for s in rep["snapshot"]]
    assert texts == [f"m{i}" for i in range(2, 13)]
    assert [s["reported"] for s in rep["snapshot"]].count(True) == 1
    assert report(ME, str(target["_id"]))["ignored"] is True              # то же сообщение — повтор
    assert report(ME, str(rows[8]["_id"]))["ignored"] is False            # другое сообщение — можно
    assert err(report, OTHER, str(target["_id"])).status_code == 400      # на себя нельзя
    assert err(report, ME, "bad").status_code == 404
    rows[9]["deleted_at"] = NOW
    assert report(ME, str(rows[9]["_id"]))["ignored"] is True             # уже удалено модератором
    assert len(db.reports.docs) == 2
    assert err(run, reports.create_report(reports.ReportIn(kind="dm", reason="spam"), tg(ME))).status_code == 400

    listed = run(reports.list_reports("new", 1, ADMIN))
    assert {it["message_id"] for it in listed["items"]} == {str(target["_id"]), str(rows[8]["_id"])}
    out = run(reports.resolve_report(str(rep["_id"]), reports.ResolveIn(action="mute", hours=3), ADMIN))
    assert out["scope"] == "chat"
    other = next(d for d in db.users.docs if d["telegram_id"] == OTHER)
    assert "chat_muted_until" in other and "muted_until" not in other
    second = db.reports.docs[1]
    out = run(reports.resolve_report(str(second["_id"]), reports.ResolveIn(action="mute", hours=3, scope="all"), ADMIN))
    assert out["scope"] == "all" and "muted_until" in other
