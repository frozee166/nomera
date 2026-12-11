"""Редкость автономеров: классификация и генерация. Чистые функции, БЕЗ базы данных.

===================== ТАБЛИЦА ПРАВИЛ (меняй здесь и в блоке КОНФИГ ниже) =====================
Итоговая редкость = максимум из сработавших правил. Правила одинаковы для всех стран,
отличается только то, какие буквы считаются «парой» и «одинаковыми».

ЦИФРЫ (3 цифры: RU, KZ, GE; 4 цифры: UA, BY). «000» и «0000» не существуют.
  legendary  777, 001, 007, 100, 700, ровные сотни (200, 500, ...)
             для 4 цифр: 0001, 0007, 0777, ровные тысячи (2000, 5000, ...), четыре одинаковые (7777)
  epic       три одинаковые подряд (333, 3331), зеркало (121, 1221),
             лесенка по всей цифровой части (123, 789, 321, 4567)
  rare       две одинаковые цифры подряд (112, 1123)
  common     всё остальное

БУКВЫ (считаются только «свободные» буквы; региональные буквы UA сюда не входят)
  «пара»        RU: две последние буквы равны (К777НН, но не ННН);
                KZ: две соседние равны (AAB, ABB);
                GE: удвоена одна из групп (AA-123-CD или AB-123-CC);
                UA и BY: отдельной «пары» нет, там две буквы = «одинаковые».
  «одинаковые»  RU, KZ: все три буквы одинаковые (ААА);
                UA, BY: две буквы суффикса одинаковые (ВВ);
                GE: обе группы удвоены (AA-123-BB).
  пара или одинаковые  -> минимум rare

РЕГИОН (только RU, UA, BY, KZ; в GE региона нет)
  столичный  RU 77, 97, 99, 177, 197, 199, 777, 797, 799; UA AA, KA; BY 7; KZ 01, 02  -> минимум rare
  красивый   списки BEAUTY в блоке КОНФИГ (СПб, Московская обл., одинаковые цифры и т.п.) -> минимум rare

MYTHIC (перекрывает всё остальное)
  а) legendary-цифры + «одинаковые» буквы         (А777АА, О001ОО, AA-777-BB)
  б) тройные цифры + «одинаковые» буквы + столичный регион (К333КК 77).
     В GE региона нет, поэтому там достаточно тройных цифр + «одинаковых» букв.
===============================================================================================
"""
import random
import re

# ============================ КОНФИГ ============================

RARITIES = ("common", "rare", "epic", "legendary", "mythic")
RARITY_RANK = {name: i for i, name in enumerate(RARITIES)}
RARITY_NAMES_RU = {
    "common": "Обычный", "rare": "Редкий", "epic": "Эпический",
    "legendary": "Легендарный", "mythic": "Мифический",
}

# Веса выпадения, в процентах (в сумме 100). Редкость выбирается ПЕРВОЙ, по этим весам.
RARITY_WEIGHTS = {"common": 70.0, "rare": 22.0, "epic": 6.0, "legendary": 1.7, "mythic": 0.3}

# Легендарные цифры. Ровные сотни/тысячи и «xxxx» (для 4 цифр) считаются отдельно в _digits_rarity
LEGENDARY_DIGITS = {
    3: {"777", "001", "007", "100", "700"},
    4: {"0001", "0007", "0777", "7777"},
}

# Кириллица -> латиница по схожему начертанию (для ключа номера)
_CYR2LAT = dict(zip("АВЕКМНОРСТУХІ", "ABEKMHOPCTYXI"))


def _codes(text: str) -> tuple:
    return tuple(text.split())


COUNTRIES = {
    "RU": {
        "name": "Россия", "digits": 3,
        "alphabet": "АВЕКМНОРСТУХ",  # КИРИЛЛИЦА (для вида номера)
        "regions": _codes(
            "01 02 03 04 05 06 07 08 09 10 11 12 13 14 15 16 17 18 19 21 22 23 24 25 26 27 28 29 30 "
            "31 32 33 34 35 36 37 38 39 40 41 42 43 44 45 46 47 48 49 50 51 52 53 54 55 56 57 58 59 "
            "60 61 62 63 64 65 66 67 68 69 70 71 72 73 74 75 76 77 78 79 80 81 82 83 84 85 86 87 88 "
            "89 90 91 92 93 94 95 96 97 98 99 102 113 116 121 123 124 125 126 134 136 138 142 150 "
            "152 154 159 161 163 164 173 174 177 178 186 190 196 197 198 199 702 716 725 750 761 "
            "763 774 777 790 797 799"),
        "capital": frozenset(_codes("77 97 99 177 197 199 777 797 799")),
        "beauty": frozenset(_codes("78 98 178 198 11 22 33 44 55 66 88 123")),
    },
    "UA": {
        "name": "Украина", "digits": 4,
        "alphabet": "ABCEHIKMOPTX",
        "regions": _codes(
            "AA KA AI KI AB KB AC KC AE KE AH KH AM KM AO KO AP KP AT KT AX KX AK KK BA HA BB HB "
            "BC HC BE HE BH HH BI HI BK HK BM HM BO HO BT HT BX HX CA IA CB IB CE IE CH IH"),
        "capital": frozenset(_codes("AA KA")),
        "beauty": frozenset(_codes("AI KI AX KX BC HC BH HH AE KE")),
    },
    "BY": {
        "name": "Беларусь", "digits": 4,
        "alphabet": "ABEIKMHOPCTX",
        "regions": _codes("1 2 3 4 5 6 7"),
        "capital": frozenset(_codes("7")),
        "beauty": frozenset(),
    },
    "KZ": {
        "name": "Казахстан", "digits": 3,
        "alphabet": "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "regions": tuple(f"{i:02d}" for i in range(1, 21)),
        "capital": frozenset(_codes("01 02")),
        "beauty": frozenset(_codes("07 11")),
    },
    "GE": {
        "name": "Грузия", "digits": 3,
        "alphabet": "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "regions": (), "capital": frozenset(), "beauty": frozenset(),
    },
}

# ============================ СЛУЖЕБНОЕ ============================

_rng = random.SystemRandom()


def _check_country(country: str) -> None:
    if country not in COUNTRIES:
        raise ValueError(f"Неизвестная страна: {country!r}")


def normalize_text(text: str) -> str:
    """Верхний регистр, кириллица -> латиница (по начертанию), без пробелов, дефисов и прочего."""
    s = "".join(_CYR2LAT.get(ch, ch) for ch in str(text).upper())
    return re.sub(r"[^A-Z0-9]", "", s)


def normalize_key(country: str, plate: str) -> str:
    """Ключ номера: «А777АА 77» и «A777AA-77» дают один и тот же ключ «A777AA77»."""
    _check_country(country)
    return normalize_text(plate)


def _latin_alphabet(country: str) -> str:
    return "".join(sorted({_CYR2LAT.get(ch, ch) for ch in COUNTRIES[country]["alphabet"]}))


def _build_patterns() -> dict:
    ru, ua, by, kz, ge = (_latin_alphabet(c) for c in ("RU", "UA", "BY", "KZ", "GE"))
    return {
        "RU": re.compile(rf"^([{ru}])(\d{{3}})([{ru}]{{2}})(\d{{2,3}})$"),
        "UA": re.compile(rf"^([{ua}]{{2}})(\d{{4}})([{ua}]{{2}})$"),
        "BY": re.compile(rf"^(\d{{4}})([{by}]{{2}})([1-7])$"),
        "KZ": re.compile(rf"^(\d{{3}})([{kz}]{{3}})(\d{{2}})$"),
        "GE": re.compile(rf"^([{ge}]{{2}})(\d{{3}})([{ge}]{{2}})$"),
    }


_PATTERNS = _build_patterns()


def _parse(country: str, plate: str):
    """Разбирает номер на (цифры, свободные буквы, регион|None). Неверный формат -> ValueError."""
    _check_country(country)
    m = _PATTERNS[country].match(normalize_text(plate))
    if not m:
        raise ValueError(f"Номер {plate!r} не соответствует формату страны {country}")
    g = m.groups()
    if country == "RU":
        letters, digits, region = g[0] + g[2], g[1], g[3]
    elif country == "UA":
        region, digits, letters = g
    elif country in ("BY", "KZ"):
        digits, letters, region = g
    else:  # GE
        letters, digits, region = g[0] + g[2], g[1], None
    if set(digits) == {"0"}:
        raise ValueError("Цифры номера не могут состоять только из нулей")
    if region is not None and region not in COUNTRIES[country]["regions"]:
        raise ValueError(f"Неизвестный код региона {region!r} для страны {country}")
    return digits, letters, region


def parse(country: str, plate: str) -> tuple:
    """Публичный разбор номера: (цифры, свободные буквы латиницей, регион|None).
    Неверный формат -> ValueError. Используют описания номеров (шаг 18З)."""
    return _parse(country, plate)


# ============================ ПРАВИЛА ПО ЦИФРАМ ============================

def _has_pair(d: str) -> bool:
    return any(d[i] == d[i + 1] for i in range(len(d) - 1))


# has_triple, is_ladder, is_round, is_mirror — публичные: ими же пользуются описания номеров
# (services/plate_notes.py, шаг 18З), чтобы шаблоны не расходились с правилами редкости.
def has_triple(d: str) -> bool:
    return any(d[i] == d[i + 1] == d[i + 2] for i in range(len(d) - 2))


def is_ladder(d: str) -> bool:
    steps = {int(d[i + 1]) - int(d[i]) for i in range(len(d) - 1)}
    return steps == {1} or steps == {-1}


def is_round(d: str) -> bool:
    return d[0] != "0" and set(d[1:]) == {"0"}  # 100, 500, 3000


def is_mirror(d: str) -> bool:
    return d == d[::-1]  # 121, 303, 1221


def _digits_rarity(d: str) -> str:
    """Редкость только по цифрам."""
    if d in LEGENDARY_DIGITS[len(d)] or is_round(d) or (len(d) == 4 and len(set(d)) == 1):
        return "legendary"
    if has_triple(d) or is_mirror(d) or is_ladder(d):
        return "epic"
    if _has_pair(d):
        return "rare"
    return "common"


# ============================ ПРАВИЛА ПО БУКВАМ И РЕГИОНУ ============================

def _letter_flags(country: str, s: str) -> tuple:
    """(пара, одинаковые) для свободных букв номера. См. таблицу правил."""
    if country == "RU":
        uni = s[0] == s[1] == s[2]
        return (s[1] == s[2] and not uni), uni
    if country in ("UA", "BY"):
        return False, s[0] == s[1]
    if country == "KZ":
        uni = s[0] == s[1] == s[2]
        return ((s[0] == s[1] or s[1] == s[2]) and not uni), uni
    uni = s[0] == s[1] and s[2] == s[3]  # GE
    return ((s[0] == s[1] or s[2] == s[3]) and not uni), uni


def _region_class(country: str, region) -> str:
    if region is None:
        return "none"
    c = COUNTRIES[country]
    if region in c["capital"]:
        return "capital"
    if region in c["beauty"]:
        return "beauty"
    return "plain"


def _max_rarity(a: str, b: str) -> str:
    return a if RARITY_RANK[a] >= RARITY_RANK[b] else b


def classify(country: str, plate: str) -> str:
    """Определяет редкость номера. Принимает номер в любом написании (с пробелами, дефисами,
    кириллицей или латиницей). Неверный формат -> ValueError."""
    digits, letters, region = _parse(country, plate)
    digit_r = _digits_rarity(digits)
    pair, uni = _letter_flags(country, letters)
    reg = _region_class(country, region)

    result = digit_r
    if pair or uni or reg in ("beauty", "capital"):
        result = _max_rarity(result, "rare")
    if uni and (digit_r == "legendary" or (has_triple(digits) and reg in ("capital", "none"))):
        result = "mythic"
    return result


# ============================ ГЕНЕРАЦИЯ ============================

def pick_rarity(weights: dict | None = None) -> str:
    """Выбор редкости по весам. Вызывается ДО генерации номера."""
    w = weights or RARITY_WEIGHTS
    return _rng.choices(RARITIES, weights=[w[r] for r in RARITIES])[0]


def downgrade(rarity: str):
    """Редкость на ступень ниже (None, если ниже некуда)."""
    i = RARITY_RANK[rarity]
    return RARITIES[i - 1] if i > 0 else None


def _build_digit_pools(n: int) -> dict:
    """Все допустимые цифровые части, разложенные по классам (для быстрого выбора)."""
    pools = {k: [] for k in
             ("common", "rare", "epic", "epic_nt", "triple_epic", "legendary", "triple_any")}
    for i in range(1, 10 ** n):
        d = str(i).zfill(n)
        r = _digits_rarity(d)
        pools[r].append(d)
        if has_triple(d):
            pools["triple_any"].append(d)
            if r == "epic":
                pools["triple_epic"].append(d)
        elif r == "epic":
            pools["epic_nt"].append(d)  # epic без тройки (зеркало, лесенка)
    return pools


_DIGIT_POOLS = {3: _build_digit_pools(3), 4: _build_digit_pools(4)}


def _build_region_pools() -> dict:
    out = {}
    for code, c in COUNTRIES.items():
        cap = [r for r in c["regions"] if r in c["capital"]]
        beauty = [r for r in c["regions"] if r in c["beauty"]]
        plain = [r for r in c["regions"] if r not in c["capital"] and r not in c["beauty"]]
        out[code] = {"capital": cap, "beauty": beauty, "plain": plain}
    return out


_REGION_POOLS = _build_region_pools()

# Шаблоны: (класс цифр, класс букв, класс региона). Для каждого шаблона результат
# дополнительно проверяется через classify, так что ошибка в шаблоне не выдаст неверный номер.
_TEMPLATES = {
    "common": [("common", "plain", "plain")],
    "rare": [
        ("rare", "plain", "plain"), ("rare", "pair", "plain"), ("common", "pair", "plain"),
        ("common", "uniform", "plain"), ("common", "plain", "beauty"), ("common", "plain", "capital"),
    ],
    "epic": [
        ("epic", "plain", "plain"), ("epic", "pair", "plain"), ("epic", "plain", "beauty"),
        ("epic", "plain", "capital"), ("triple_epic", "plain", "plain"), ("triple_epic", "pair", "plain"),
        ("triple_epic", "plain", "capital"), ("triple_epic", "uniform", "plain"),
        ("epic_nt", "uniform", "capital"),
    ],
    "legendary": [
        ("legendary", "plain", "plain"), ("legendary", "pair", "plain"), ("legendary", "plain", "beauty"),
        ("legendary", "plain", "capital"), ("legendary", "pair", "capital"),
    ],
    "mythic": [
        ("legendary", "uniform", "plain"), ("legendary", "uniform", "beauty"),
        ("legendary", "uniform", "capital"), ("triple_any", "uniform", "capital"),
    ],
}
# Страна без региона (GE): регион всегда "none"
_TEMPLATES_NOREGION = {
    "common": [("common", "plain", "none")],
    "rare": [("rare", "plain", "none"), ("rare", "pair", "none"), ("common", "pair", "none"),
             ("common", "uniform", "none")],
    "epic": [("epic", "plain", "none"), ("epic", "pair", "none"), ("triple_epic", "plain", "none"),
             ("triple_epic", "pair", "none"), ("epic_nt", "uniform", "none")],
    "legendary": [("legendary", "plain", "none"), ("legendary", "pair", "none")],
    "mythic": [("legendary", "uniform", "none"), ("triple_any", "uniform", "none")],
}
_TPL_CACHE: dict = {}


def _templates(country: str, rarity: str) -> list:
    """Шаблоны, реально применимые к стране (есть нужные пулы регионов, нужный тип букв)."""
    key = (country, rarity)
    if key not in _TPL_CACHE:
        pools = _REGION_POOLS[country]
        src = _TEMPLATES if COUNTRIES[country]["regions"] else _TEMPLATES_NOREGION
        ok = []
        for d, l, r in src[rarity]:
            if l == "pair" and country in ("UA", "BY"):
                continue  # у UA/BY «пары» нет, там сразу «одинаковые»
            if r != "none" and not pools[r]:
                continue
            ok.append((d, l, r))
        _TPL_CACHE[key] = ok
    return _TPL_CACHE[key]


def _other(alphabet: str, *exclude: str) -> str:
    return _rng.choice([ch for ch in alphabet if ch not in exclude])


def _gen_letters(country: str, kind: str) -> str:
    """Свободные буквы нужного вида: plain (без пар), pair, uniform (одинаковые)."""
    A = COUNTRIES[country]["alphabet"]
    pick = _rng.choice
    if country in ("UA", "BY"):
        if kind == "uniform":
            x = pick(A)
            return x + x
        a = pick(A)  # plain: буквы разные
        return a + _other(A, a)
    if country == "RU":
        if kind == "uniform":
            x = pick(A)
            return x * 3
        if kind == "pair":
            a = pick(A)
            b = _other(A, a)
            return a + b + b
        a, b = pick(A), pick(A)
        return a + b + _other(A, b)
    if country == "KZ":
        if kind == "uniform":
            x = pick(A)
            return x * 3
        if kind == "pair":
            a = pick(A)
            b = _other(A, a)
            return a + a + b if _rng.random() < 0.5 else a + b + b
        a = pick(A)
        b = _other(A, a)
        return a + b + _other(A, b)
    # GE: две группы по две буквы
    if kind == "uniform":
        a, b = pick(A), pick(A)
        return a + a + b + b
    if kind == "pair":
        a, b = pick(A), pick(A)
        c = _other(A, b)
        return a + a + b + c if _rng.random() < 0.5 else b + c + a + a
    a = pick(A)
    c = pick(A)
    return a + _other(A, a) + c + _other(A, c)


def _format(country: str, letters: str, digits: str, region):
    """Собирает (display, text). display — красивый вид, text — слитно, без пробелов."""
    if country == "RU":
        return f"{letters[0]}{digits}{letters[1:]} {region}", f"{letters[0]}{digits}{letters[1:]}{region}"
    if country == "UA":
        return f"{region} {digits} {letters}", f"{region}{digits}{letters}"
    if country == "BY":
        return f"{digits} {letters}-{region}", f"{digits}{letters}{region}"
    if country == "KZ":
        return f"{digits} {letters} {region}", f"{digits}{letters}{region}"
    return f"{letters[:2]}-{digits}-{letters[2:]}", f"{letters[:2]}{digits}{letters[2:]}"


def generate(country: str, rarity: str) -> dict:
    """Генерирует номер ЗАДАННОЙ редкости: шаблон -> номер -> проверка через classify.
    Возвращает {"text", "key", "region", "display"}."""
    _check_country(country)
    if rarity not in RARITY_RANK:
        raise ValueError(f"Неизвестная редкость: {rarity!r}")
    templates = _templates(country, rarity)
    pools = _DIGIT_POOLS[COUNTRIES[country]["digits"]]
    for _ in range(100):
        dcls, lcls, rcls = _rng.choice(templates)
        digits = _rng.choice(pools[dcls])
        letters = _gen_letters(country, lcls)
        region = None if rcls == "none" else _rng.choice(_REGION_POOLS[country][rcls])
        display, text = _format(country, letters, digits, region)
        if classify(country, display) == rarity:
            return {"text": text, "key": normalize_key(country, text),
                    "region": region, "display": display}
    raise RuntimeError(f"Не удалось сгенерировать номер {country}/{rarity}")
