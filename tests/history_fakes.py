"""База в памяти для тестов журнала событий (шаг 13Б).

Поддерживает операции, которые используют маршруты со сменой владельца, и транзакцию
с откатом: run_tx снимает копию всех коллекций и восстанавливает её при исключении.
Уникальный частичный индекс history_events.dedup_key (только строки) проверяется, как в MongoDB."""
import copy
import re

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

_MISSING = object()


def _get(doc, path):
    cur = doc
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _eq(val, cond):
    if isinstance(val, list) and not isinstance(cond, list):
        return cond in val            # multikey, как в MongoDB
    return val == cond


def _cmp(val, op, arg):
    if val is _MISSING or val is None:
        return False
    if op == "$gte":
        return val >= arg
    if op == "$gt":
        return val > arg
    if op == "$lt":
        return val < arg
    if op == "$lte":
        return val <= arg
    raise NotImplementedError(op)


def match(doc, flt):
    for key, cond in flt.items():
        if key == "$or":
            if not any(match(doc, sub) for sub in cond):
                return False
            continue
        if key == "$and":
            if not all(match(doc, sub) for sub in cond):
                return False
            continue
        val = _get(doc, key)
        if isinstance(cond, dict) and cond and all(k.startswith("$") for k in cond):
            for op, arg in cond.items():
                if op == "$in":
                    vals = val if isinstance(val, list) else [val]
                    if not any(v in arg for v in vals if v is not _MISSING):
                        if not (None in arg and val in (_MISSING, None)):
                            return False
                elif op == "$nin":
                    if val is not _MISSING and val in arg:
                        return False
                elif op == "$ne":
                    if val is not _MISSING and _eq(val, arg):
                        return False
                elif op == "$exists":
                    if (val is not _MISSING) != bool(arg):
                        return False
                elif op == "$regex":
                    if val is _MISSING or not re.search(arg, str(val)):
                        return False
                else:
                    if not _cmp(val, op, arg):
                        return False
        elif cond is None:
            if val not in (_MISSING, None):
                return False
        elif val is _MISSING or not _eq(val, cond):
            return False
    return True


def project(doc, projection):
    if doc is None:
        return None
    doc = copy.deepcopy(doc)
    if not projection:
        return doc
    keep = {k for k, v in projection.items() if v}
    if not keep:
        return {k: v for k, v in doc.items() if k not in projection}
    out = {k: v for k, v in doc.items() if k in keep}
    if projection.get("_id", 1) and "_id" in doc:
        out["_id"] = doc["_id"]
    return out


class _Res:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class Cursor:
    """Проекция применяется при выдаче: сортировать можно по полям, которых нет в проекции."""
    def __init__(self, docs, projection=None):
        self.docs = docs
        self.projection = projection

    def sort(self, spec, direction=None):
        if isinstance(spec, str):
            spec = [(spec, direction or 1)]
        for key, d in reversed(spec):
            # как в MongoDB: нет поля или null — меньше любого значения
            self.docs.sort(key=lambda x: (0, 0) if _get(x, key) in (_MISSING, None)
                           else (1, _get(x, key)), reverse=d < 0)
        return self

    def skip(self, n):
        self.docs = self.docs[n:]
        return self

    def limit(self, n):
        if n:
            self.docs = self.docs[:n]
        return self

    async def to_list(self, n=None):
        docs = self.docs[:n] if n else self.docs
        return [project(d, self.projection) for d in docs]

    def __aiter__(self):
        self._it = iter([project(d, self.projection) for d in self.docs])
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class Coll:
    def __init__(self, name, docs=(), unique=None):
        self.name = name
        self.docs = [copy.deepcopy(d) for d in docs]
        self.unique = unique          # имя поля (только строки) или кортеж полей уникального индекса

    # --- обновления ---
    @staticmethod
    def _parent(doc, key, create=True):
        """Родитель поля по пути с точками (шаг 20: cosmetics.equipped.signal) и последний ключ."""
        parts = key.split(".")
        cur = doc
        for part in parts[:-1]:
            if not isinstance(cur.get(part), dict):
                if not create:
                    return None, parts[-1]
                cur[part] = {}
            cur = cur[part]
        return cur, parts[-1]

    @classmethod
    def _apply(cls, doc, upd):
        for key, val in upd.get("$set", {}).items():
            parent, last = cls._parent(doc, key)
            parent[last] = copy.deepcopy(val)
        for key in upd.get("$unset", {}):
            parent, last = cls._parent(doc, key, create=False)
            if parent is not None:
                parent.pop(last, None)
        for key, val in upd.get("$inc", {}).items():
            parent, last = cls._parent(doc, key)
            parent[last] = parent.get(last, 0) + val
        for key, val in upd.get("$max", {}).items():
            parent, last = cls._parent(doc, key)
            parent[last] = max(parent.get(last, val), val)
        for key, val in upd.get("$addToSet", {}).items():
            parent, last = cls._parent(doc, key)
            arr = parent.setdefault(last, [])
            if val not in arr:
                arr.append(copy.deepcopy(val))
        for key, val in upd.get("$pull", {}).items():
            parent, last = cls._parent(doc, key, create=False)
            if parent is not None and isinstance(parent.get(last), list):
                parent[last] = [v for v in parent[last] if v != val]

    def _first(self, flt, sort=None):
        docs = [d for d in self.docs if match(d, flt or {})]
        if sort:
            docs = Cursor(docs).sort(sort).docs
        return docs[0] if docs else None

    async def find_one(self, flt=None, projection=None, session=None, sort=None):
        return project(self._first(flt, sort), projection)

    def find(self, flt=None, projection=None, session=None):
        return Cursor([d for d in self.docs if match(d, flt or {})], projection)

    async def insert_one(self, doc, session=None):
        if "_id" not in doc:
            doc["_id"] = ObjectId()
        # Поле без значения не участвует (частичный индекс, шаг 23: chat_messages.client_id)
        if isinstance(self.unique, tuple) and all(doc.get(f) is not None for f in self.unique):
            key = tuple(doc.get(f) for f in self.unique)
            if any(tuple(d.get(f) for f in self.unique) == key for d in self.docs):
                raise DuplicateKeyError(f"dup {self.unique}")
        val = doc.get(self.unique) if isinstance(self.unique, str) else None
        if isinstance(val, str) and any(d.get(self.unique) == val for d in self.docs):
            raise DuplicateKeyError(f"dup {self.unique}")
        self.docs.append(copy.deepcopy(doc))
        return _Res(inserted_id=doc["_id"])

    async def insert_many(self, docs, session=None, ordered=True):
        ids = [(await self.insert_one(d, session=session)).inserted_id for d in docs]
        return _Res(inserted_ids=ids)

    async def update_one(self, flt, upd, session=None, upsert=False):
        doc = self._first(flt)
        if doc:
            self._apply(doc, upd)
        return _Res(matched_count=1 if doc else 0, modified_count=1 if doc else 0)

    async def update_many(self, flt, upd, session=None):
        docs = [d for d in self.docs if match(d, flt)]
        for d in docs:
            self._apply(d, upd)
        return _Res(matched_count=len(docs), modified_count=len(docs))

    async def find_one_and_update(self, flt, upd, projection=None, return_document=False,
                                  session=None, sort=None, upsert=False):
        doc = self._first(flt, sort)
        if doc is None and upsert:   # шаг 23: admin_settings — документ по _id создаётся при первой записи
            doc = {k: copy.deepcopy(v) for k, v in flt.items() if not k.startswith("$") and not isinstance(v, dict)}
            doc.setdefault("_id", ObjectId())
            self.docs.append(doc)
            self._apply(doc, upd)
            return project(doc if return_document else None, projection)
        if doc is None:
            return None
        before = copy.deepcopy(doc)
        self._apply(doc, upd)
        return project(doc if return_document else before, projection)

    async def find_one_and_delete(self, flt, session=None):
        doc = self._first(flt)
        if doc:
            self.docs.remove(doc)
        return doc

    async def delete_one(self, flt, session=None):
        doc = self._first(flt)
        if doc:
            self.docs.remove(doc)
        return _Res(deleted_count=1 if doc else 0)

    async def delete_many(self, flt, session=None):
        gone = [d for d in self.docs if match(d, flt)]
        for d in gone:
            self.docs.remove(d)
        return _Res(deleted_count=len(gone))

    def aggregate(self, pipeline, session=None):
        """Только $match и $group по одному полю с {"$sum": 1} (счётчики склада)."""
        docs = list(self.docs)
        for stage in pipeline:
            if "$match" in stage:
                docs = [d for d in docs if match(d, stage["$match"])]
            elif "$group" in stage:
                field = stage["$group"]["_id"].lstrip("$")
                out_key = next(k for k in stage["$group"] if k != "_id")
                groups: dict = {}
                for d in docs:
                    groups[d.get(field)] = groups.get(d.get(field), 0) + 1
                docs = [{"_id": k, out_key: n} for k, n in groups.items()]
            else:
                raise NotImplementedError(stage)
        return Cursor(docs)

    async def count_documents(self, flt, limit=0, session=None):
        n = sum(1 for d in self.docs if match(d, flt))
        return min(n, limit) if limit else n


COLLECTIONS = {
    "get_users": "users", "get_plates": "plates", "get_plate_reservations": "plate_reservations",
    "get_listings": "listings", "get_sales": "sales", "get_transactions": "transactions",
    "get_trades": "trades", "get_garage": "garage", "get_upgrade_log": "upgrade_log",
    "get_history_events": "history_events", "get_admin_log": "admin_log",
    "get_daily_tasks": "daily_tasks", "get_blocks": "blocks", "get_likes": "likes",
    "get_car_listings": "car_listings", "get_user_cosmetics": "user_cosmetics",
    "get_chat_messages": "chat_messages", "get_admin_settings": "admin_settings", "get_reports": "reports",
}
UNIQUE = {"history_events": "dedup_key", "likes": ("user_id", "kind", "target"),
          "user_cosmetics": ("user_id", "item_id"), "chat_messages": ("from_id", "client_id")}


class FakeDB:
    def __init__(self):
        self.colls = {name: Coll(name, unique=UNIQUE.get(name)) for name in COLLECTIONS.values()}
        self.fail_commit = False   # True: колбэк выполнится, а «коммит» откатится

    def __getattr__(self, name):
        colls = self.__dict__.get("colls", {})
        if name in colls:
            return colls[name]
        raise AttributeError(name)

    async def run_tx(self, callback):
        snapshot = {n: copy.deepcopy(c.docs) for n, c in self.colls.items()}
        try:
            out = await callback(object())   # сессия-заглушка
            if self.fail_commit:
                raise RuntimeError("commit failed (тест)")
            return out
        except BaseException:
            for n, docs in snapshot.items():
                self.colls[n].docs = docs
            raise

    def patch(self, monkeypatch, *modules):
        """Подменяет getters коллекций и run_tx во всех переданных модулях."""
        for mod in modules:
            for getter, name in COLLECTIONS.items():
                if hasattr(mod, getter):
                    monkeypatch.setattr(mod, getter, lambda c=self.colls[name]: c)
            for tx_name in ("run_tx", "_run_tx"):
                if hasattr(mod, tx_name):
                    monkeypatch.setattr(mod, tx_name, self.run_tx)
