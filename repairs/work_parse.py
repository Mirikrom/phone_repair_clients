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


def _normalize(text: str) -> str:
    text = text.replace("’", "'").replace("`", "'").replace("‘", "'").replace("ʻ", "'")
    text = re.sub(r"\bchoyi\b", "joyi", text, flags=re.IGNORECASE)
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


def parse_work_text(text: str) -> ParsedWork:
    original = _normalize(text or "")
    if not original:
        return ParsedWork(error="Bo'sh xabar.")

    price, rest = _price_from(original)
    tokens = [t.strip(".,:;!?") for t in rest.split() if t.strip(".,:;!?")]
    brand_i = None
    brand_label = ""
    for i, token in enumerate(tokens):
        label = _brand_at(token)
        if label:
            brand_i = i
            brand_label = label
            break
    if brand_i is None:
        return ParsedWork(error="Telefon modelini tushunmadim. Masalan: Samsung A51 zaryadka joyi 50 ming")

    model_tokens = []
    i = brand_i + 1
    while i < len(tokens):
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        if not _is_model_token(tokens[i], nxt):
            break
        model_tokens.append(_pretty_model_token(tokens[i]))
        i += 1

    work_tokens = []
    for token in tokens[i:]:
        if token.lower() in FILLERS:
            continue
        work_tokens.append(token)
    work = " ".join(work_tokens).strip()
    if work:
        work = work[0].upper() + work[1:]

    phone_model = brand_label
    if model_tokens:
        phone_model = f"{brand_label} {' '.join(model_tokens)}"

    if not work:
        return ParsedWork(
            phone_model=phone_model,
            price=price,
            error="Nima tuzatilganini tushunmadim. Masalan: zaryadka joyi almashdi",
        )
    if price is None:
        return ParsedWork(
            phone_model=phone_model,
            work_done=work,
            error="Narxni tushunmadim. Oxirida yozing: 50 ming yoki 45 min",
        )
    return ParsedWork(phone_model=phone_model, work_done=work, price=price, ok=True)
