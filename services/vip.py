"""VIP игрока (шаг 20: общий источник проверки). Чистая функция без базы.

VIP активен, пока users.vip_until в будущем. Если vip_until нет (старые профили), работает
прежнее поле is_vip. Нужные поля документа: vip_until, is_vip (VIP_FIELDS)."""
from datetime import datetime, timezone

VIP_FIELDS = {"vip_until": 1, "is_vip": 1}


def is_vip_active(doc: dict, now: datetime | None = None) -> bool:
    until = doc.get("vip_until")
    if until is None:
        return bool(doc.get("is_vip"))
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    return until > (now or datetime.now(timezone.utc))
