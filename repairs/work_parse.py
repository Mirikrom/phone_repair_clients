"""Telegram matnini model / ish / narxga ajratish."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal


BRANDS = [
    (("iphone", "iphon", "ayfon", "ayphone", "айфон"), "iPhone"),
    (("samsung", "samsun", "samsug", "самсунг"), "Samsung"),
    (("xiaomi", "сяоми", "ksiaomi"), "Xiaomi"),
    (("redmi", "редми"), "Redmi"),
    (("poco", "pokko"), "Poco"),
    (("honor", "honer"), "Honor"),
    (("huawei", "huavey"), "Huawei"),
    (("oppo",), "Oppo"),
    (("realme", "relmi"), "Realme"),
    (("vivo",), "Vivo"),
    (("nokia",), "Nokia"),
    (("tecno", "tekno"), "Tecno"),
    (("infinix", "infiniks"), "Infinix"),
    (("motorola", "moto"), "Motorola"),
    (("pixel",), "Pixel"),
    (("oneplus", "vanplas"), "OnePlus"),
    (("nothing",), "Nothing"),
]

MODEL_WORDS = {
    "pro", "max", "plus", "ultra", "fe", "lite", "note", "mini", "se", "air",
    "fold", "flip", "neo", "play", "power", "prime", "gt",
}

WORK_WORDS = {
    "zaryadka", "zaryad", "zaryadnik", "proshivka", "proshit", "proshitka",
    "ekran", "ekrani", "batareya", "batareyka", "batarey", "akkumulyator", "akk",
    "kamera", "kamerali", "dinamik", "dinamika", "mikrofon", "mikrafon", "mik",
    "korpus", "shleyf", "razbor", "tozalash", "steklo", "sensor", "sensori",
    "plata", "plato", "mikrosxem", "mikroshema", "face", "touch", "laminat",
    "knopka", "klavish", "simka", "sim", "wifi", "antenna", "vibro", "port",
    "type-c", "typec", "lightning", "diagnostika", "remont", "tuzatish",
    "almashtirish", "almash", "almashdi", "almashtirdim", "almashtirildi",
    "orqa", "orqasi", "oldi", "ramka", "klema", "yelim", "flash", "frp",
    "icloud", "google", "account", "parol", "linza", "gnezdo", "razetka",
    "joyi", "joyini", "materinka", "speaker", "polip", "polyk", "shuna",
    "back", "glass", "battery", "charge", "charging", "display",
}

FILLERS = {
    "boldi", "bo'ldi", "bolidi", "buldi", "bo'ldi", "boladi", "qiberdim",
    "qiberaman", "qildim", "qilindi", "qilaman", "edi", "ekan", "deb", "ham",
}

SPECIAL = {
    "pro": "Pro", "max": "Max", "plus": "Plus", "ultra": "Ultra",
    "mini": "Mini", "lite": "Lite", "note": "Note", "fe": "FE",
    "se": "SE", "air": "Air", "fold": "Fold", "flip": "Flip",
    "neo": "Neo", "gt": "GT", "power": "Power", "prime": "Prime",
    "play": "Play",
}

PRICE_RE = re.compile(
    r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d+(?:[.,]\d+)?)\s*(ming|min|mln|so'm|so‘m|som|sum)?",
    re.IGNORECASE,
)


@dataclass
class ParsedWork:
    phone_model: str = ""
    work_done: str = ""
    price: Decimal | None = None
    ok: bool = False
    error: str = ""


_SEP_WORD_RE = re.compile(
    r"\b(?:nuqta|nukta|nuxta|noqta|nuqo|vergul|virgul|verg'ul)\b",
    re.IGNORECASE,
)
_THOUSANDS_RE = re.compile(r"\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+")
_NUM_GROUP_RE = re.compile(r"\d{1,3}(?:[.,]\d{3})+")


def _normalize(text: str) -> str:
    text = text.replace("’", "'").replace("`", "'").replace("‘", "'").replace("ʻ", "'")
    text = re.sub(r"\bchoyi\b", "joyi", text, flags=re.IGNORECASE)
    text = _SEP_WORD_RE.sub(".", text)
    text = _THOUSANDS_RE.sub(lambda match: re.sub(r"\s+", "", match.group(0)), text)
    text = _NUM_GROUP_RE.sub(lambda match: match.group(0).replace(".", "").replace(",", ""), text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _price_from(text: str) -> tuple[Decimal | None, str]:
    matches = list(PRICE_RE.finditer(text))
    if not matches:
        return None, text
    match = matches[-1]
    raw = match.group(1).replace(" ", "").replace("\u00a0", "").replace(",", ".")
    unit = (match.group(2) or "").lower().replace("‘", "'")
    try:
        number = Decimal(raw)
    except Exception:
        return None, text
    if unit in {"min", "ming"}:
        number *= 1000
    elif unit == "mln":
        number *= 1_000_000
    elif not unit and number < 1000:
        number *= 1000
    cleaned = (text[: match.start()] + " " + text[match.end() :]).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return number.quantize(Decimal("1")), cleaned


def _brand_at(token: str) -> str | None:
    low = token.lower().strip(".,")
    for aliases, label in BRANDS:
        if low in aliases:
            return label
    return None


def _pretty_model_token(token: str) -> str:
    low = token.lower()
    if low in SPECIAL:
        return SPECIAL[low]
    if any(ch.isdigit() for ch in token):
        return token.upper() if token[:1].isalpha() else token
    if len(token) <= 2 and token.isalpha():
        return token.upper()
    return token[:1].upper() + token[1:]


def _is_model_token(token: str, nxt: str | None) -> bool:
    low = token.lower().strip(".,")
    if low in WORK_WORDS or low in FILLERS:
        return False
    if any(ch.isdigit() for ch in low):
        return True
    if low in MODEL_WORDS:
        return True
    if len(low) == 1 and low.isalpha() and nxt and any(ch.isdigit() for ch in nxt):
        return True
    return False


DEVICE_TYPES = {
    "noutbuk", "noutnuk", "noutbook", "notbuk", "notebook", "laptop", "leptop",
    "kompyuter", "komputer",
    "planshet", "telefon", "monitor", "printer", "televizor", "kolonka",
    "quloqchin", "router", "modem", "macbook", "sistemnik",
}

_LABEL_RE = re.compile(
    r"^(?:modeli|model|qurilma|ishi|ish|tuzaldi|narxi|narx|pul)\s+",
    re.IGNORECASE,
)
_SPLIT_RE = re.compile(r"\s*(?:[.;!?,]|\bnuqta\b|\bnukta\b|\bvergul\b)\s*", re.IGNORECASE)
_PAUSE_HINT = "Nuqta yoki vergul deng. Yozganda . yoki , qo'ying: telefon, tozalandi, 5 000."


def _title_phrase(text: str) -> str:
    words = []
    for word in text.split():
        low = word.lower()
        if any(ch.isupper() for ch in word[1:]):
            words.append(word)
        elif low in SPECIAL:
            words.append(SPECIAL[low])
        elif any(ch.isdigit() for ch in word) and word[:1].isalpha():
            words.append(word.upper())
        else:
            words.append(word[:1].upper() + word[1:] if word else word)
    return " ".join(words)


def _strip_label(text: str) -> str:
    cleaned = _LABEL_RE.sub("", text.strip())
    return re.sub(r"\s+", " ", cleaned).strip(" .,")


def _segments(text: str) -> list[str]:
    return [part.strip(" ,") for part in _SPLIT_RE.split(text) if part.strip(" ,")]


def _finish(device: str, work: str, price: Decimal | None) -> ParsedWork:
    device = _strip_label(device)
    work = _strip_label(work)
    if device:
        device = _title_phrase(device)
    if work:
        work = work[0].upper() + work[1:]
    if not device:
        return ParsedWork(error=f"Qurilmani ajrata olmadim. {_PAUSE_HINT}")
    if not work:
        return ParsedWork(phone_model=device, price=price, error=f"Ishni ajrata olmadim. {_PAUSE_HINT}")
    if price is None:
        return ParsedWork(phone_model=device, work_done=work, error="Narxni tushunmadim. Oxirida ayting: 100 ming.")
    return ParsedWork(phone_model=device, work_done=work, price=price, ok=True)


def _from_pauses(text: str) -> ParsedWork | None:
    parts = _segments(text)
    if len(parts) < 2:
        return None
    price = None
    price_at = None
    for index in range(len(parts) - 1, -1, -1):
        found, rest = _price_from(parts[index])
        if found is None:
            continue
        rest_words = [word for word in rest.split() if word.lower().strip(".,") not in FILLERS]
        price = found
        price_at = index
        parts = parts[:index] + ([" ".join(rest_words)] if rest_words else []) + parts[index + 1 :]
        break
    if price is None or price_at is None:
        return None
    parts = [_strip_label(part) for part in parts if _strip_label(part)]
    if not parts:
        return ParsedWork(error=f"Qurilmani ajrata olmadim. {_PAUSE_HINT}")
    device = parts[0]
    work = " ".join(parts[1:])
    return _finish(device, work, price)


def _from_device_type(text: str) -> ParsedWork | None:
    price, rest = _price_from(text)
    tokens = [token.strip(".,:;!?") for token in rest.split() if token.strip(".,:;!?")]
    tokens = [token for token in tokens if token.lower() not in FILLERS]
    cut = None
    for index, token in enumerate(tokens[:6]):
        if token.lower() in DEVICE_TYPES:
            cut = index
            break
    if cut is None:
        return None
    device = " ".join(tokens[: cut + 1])
    work = " ".join(tokens[cut + 1 :])
    return _finish(device, work, price)


def _from_phone_brand(text: str) -> ParsedWork | None:
    price, rest = _price_from(text)
    tokens = [token.strip(".,:;!?") for token in rest.split() if token.strip(".,:;!?")]
    brand_i = None
    brand_label = ""
    for index, token in enumerate(tokens):
        label = _brand_at(token)
        if label:
            brand_i = index
            brand_label = label
            break
    if brand_i is None:
        return None
    model_tokens = []
    index = brand_i + 1
    while index < len(tokens):
        nxt = tokens[index + 1] if index + 1 < len(tokens) else None
        if not _is_model_token(tokens[index], nxt):
            break
        model_tokens.append(_pretty_model_token(tokens[index]))
        index += 1
    work_tokens = [token for token in tokens[index:] if token.lower() not in FILLERS]
    device = brand_label if not model_tokens else f"{brand_label} {' '.join(model_tokens)}"
    return _finish(device, " ".join(work_tokens), price)


def parse_work_text(text: str) -> ParsedWork:
    original = _normalize(text or "")
    if not original:
        return ParsedWork(error="Bo'sh xabar.")
    paused = _from_pauses(original)
    if paused is not None and paused.ok:
        return paused
    typed = _from_device_type(original)
    if typed is not None and typed.ok:
        return typed
    branded = _from_phone_brand(original)
    if branded is not None and branded.ok:
        return branded
    for attempt in (paused, typed, branded):
        if attempt is not None and attempt.error:
            return attempt
    return ParsedWork(error=_PAUSE_HINT)
