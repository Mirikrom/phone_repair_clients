"""Telegram bot: matn yoki ovoz -> qilingan ish."""
from __future__ import annotations

import logging
import os
import time

import requests
from django.db import IntegrityError
from django.db.models import Sum
from django.utils import timezone

from .models import DoneWork, Shop
from .work_parse import parse_work_text

log = logging.getLogger(__name__)

STATS_TEXTS = {"bugungi ishlar", "/bugun", "/stat"}
HELP_TEXT = (
    "Har bir qismdan keyin nuqta yoki vergul deb ayting.\n"
    "Yozganda . yoki , qo'ying.\n"
    "Misol: telefon nuqta tozalandi nuqta 5 000\n"
    "Misol: telefon, tozalandi, 5000\n\n"
    "Bugungi ishlar tugmasi bugungi soni, jami ish va jami olingan pulni chiqaradi."
)


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip().strip('"').strip("'")


def allowed_ids() -> set[int]:
    raw = _env("TELEGRAM_ALLOWED_IDS")
    ids = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            ids.add(int(part))
    return ids


def bot_shop() -> Shop | None:
    raw = _env("TELEGRAM_SHOP_ID")
    if raw.isdigit():
        shop = Shop.objects.filter(pk=int(raw)).first()
        if shop:
            return shop
    linked = Shop.objects.filter(users__isnull=False).distinct().order_by("id").first()
    if linked:
        return linked
    return Shop.objects.order_by("id").first()


def format_sum(value) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 0
    return f"{number:,}".replace(",", " ")


def stats_message(shop: Shop) -> str:
    qs = DoneWork.objects.filter(shop=shop)
    today_qs = qs.filter(created_at__date=timezone.localdate())
    today_count = today_qs.count()
    all_count = qs.count()
    all_sum = qs.aggregate(s=Sum("price"))["s"] or 0
    today_sum = today_qs.aggregate(s=Sum("price"))["s"] or 0
    return (
        f"Bugun: {today_count} ta ish, {format_sum(today_sum)} so'm\n"
        f"Jami: {all_count} ta ish\n"
        f"Jami olingan: {format_sum(all_sum)} so'm"
    )


class TelegramApi:
    def __init__(self, token: str):
        self.base = f"https://api.telegram.org/bot{token}"
        self.file_base = f"https://api.telegram.org/file/bot{token}"

    def call(self, method: str, payload: dict | None = None, timeout: int = 40):
        response = requests.post(f"{self.base}/{method}", json=payload or {}, timeout=timeout)
        response.raise_for_status()
        data = response.json()
        if not data.get("ok"):
            raise RuntimeError(data)
        return data["result"]

    def send(self, chat_id: int, text: str):
        self.call("sendMessage", {
            "chat_id": chat_id,
            "text": text,
            "reply_markup": {
                "keyboard": [[{"text": "Bugungi ishlar"}]],
                "resize_keyboard": True,
            },
        })

    def download(self, file_id: str) -> bytes:
        info = self.call("getFile", {"file_id": file_id})
        response = requests.get(f"{self.file_base}/{info['file_path']}", timeout=60)
        response.raise_for_status()
        return response.content


def _stt_provider(key: str) -> str:
    if key.startswith("AQ."):
        return "gemini"
    explicit = _env("STT_PROVIDER").lower()
    if explicit in {"google", "openai", "gemini"}:
        return explicit
    if key.startswith("AIza"):
        return "gemini"
    return "openai"


def _google_text(payload: dict) -> str:
    parts = []
    for item in payload.get("results") or []:
        alternatives = item.get("alternatives") or []
        if alternatives:
            parts.append((alternatives[0].get("transcript") or "").strip())
    return " ".join(part for part in parts if part).strip()


def _transcribe_google(key: str, audio: bytes) -> tuple[str, str]:
    import base64

    encoded = base64.b64encode(audio).decode("ascii")
    last_status = 0
    last_body = ""
    for rate in (48000, 16000):
        response = requests.post(
            "https://speech.googleapis.com/v1/speech:recognize",
            params={"key": key},
            json={
                "config": {
                    "encoding": "OGG_OPUS",
                    "sampleRateHertz": rate,
                    "languageCode": "uz-UZ",
                    "alternativeLanguageCodes": ["ru-RU", "en-US"],
                    "enableAutomaticPunctuation": True,
                },
                "audio": {"content": encoded},
            },
            timeout=90,
        )
        last_status = response.status_code
        last_body = response.text[:300]
        if response.status_code < 400:
            text = _google_text(response.json())
            if not text:
                return "", "Ovozdan matn chiqmadi. Qayta gapiring yoki yozing."
            return text, ""
        if response.status_code == 400 and "sample" in response.text.lower() and rate == 48000:
            continue
        break
    log.warning("Google STT %s %s", last_status, last_body)
    if last_status in {400, 403}:
        return "", "Google kalit ishlamadi. Speech-to-Text API yoqilganini va kalitni tekshiring."
    return "", "Ovozni o'qib bo'lmadi. Qayta yuboring yoki matn yozing."


def _interaction_text(payload: dict) -> str:
    direct = (payload.get("output_text") or "").strip()
    if direct:
        return direct
    chunks = []
    for step in payload.get("steps") or []:
        content = step.get("content")
        if isinstance(content, str):
            chunks.append(content)
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("text"):
                    chunks.append(item["text"])
    return " ".join(part.strip() for part in chunks if part and part.strip()).strip()


def _transcribe_gemini(key: str, audio: bytes) -> tuple[str, str]:
    import base64

    encoded = base64.b64encode(audio).decode("ascii")
    attempts = [
        (
            "gemini-3.5-transcribe",
            [{"type": "audio", "data": encoded, "mime_type": "audio/ogg"}],
            {
                "transcription_config": {
                    "mode": {"type": "verbatim"},
                    "custom_vocabulary": [
                        "Samsung", "iPhone", "Xiaomi", "Redmi", "Poco",
                        "proshivka", "zaryadka", "nuqta", "vergul",
                    ],
                }
            },
        ),
        (
            "gemini-3.5-transcribe",
            [{"type": "audio", "data": encoded, "mime_type": "audio/ogg"}],
            {"transcription_config": {"mode": {"type": "verbatim"}}},
        ),
        (
            "gemini-3.5-flash",
            [
                {
                    "type": "text",
                    "text": "Ovozdagi gapni aynan eshitilganidek yoz. nuqta va vergul so'zlarini tushirib qoldirma. Faqat matnni qaytar.",
                },
                {"type": "audio", "data": encoded, "mime_type": "audio/ogg"},
            ],
            None,
        ),
    ]
    last_status = 0
    last_body = ""
    for model, payload_input, generation in attempts:
        body = {"model": model, "input": payload_input}
        if generation:
            body["generation_config"] = generation
        response = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            json=body,
            timeout=90,
        )
        last_status = response.status_code
        last_body = response.text[:400]
        if response.status_code < 400:
            text = _interaction_text(response.json())
            if text:
                return text, ""
            continue
        log.warning("Gemini STT %s %s %s", model, last_status, last_body)
        if response.status_code == 401:
            return "", "Gemini kalit qabul qilinmadi. AI Studio dan to'liq Copy key bilan qayta qo'ying."
    return "", f"Ovozni o'qib bo'lmadi (HTTP {last_status}). Qayta yuboring yoki matn yozing."


def _transcribe_openai(key: str, audio: bytes, filename: str) -> tuple[str, str]:
    base = _env("STT_API_BASE", "https://api.openai.com/v1").rstrip("/")
    model = _env("STT_MODEL", "whisper-1")
    response = requests.post(
        f"{base}/audio/transcriptions",
        headers={"Authorization": f"Bearer {key}"},
        data={"model": model},
        files={"file": (filename, audio, "audio/ogg")},
        timeout=90,
    )
    if response.status_code >= 400:
        log.warning("STT %s %s", response.status_code, response.text[:300])
        return "", "Ovozni o'qib bo'lmadi. Qayta yuboring yoki matn yozing."
    text = (response.json().get("text") or "").strip()
    if not text:
        return "", "Ovozdan matn chiqmadi. Qayta gapiring yoki yozing."
    return text, ""


def transcribe(audio: bytes, filename: str = "voice.ogg") -> tuple[str, str]:
    key = _env("STT_API_KEY") or _env("OPENAI_API_KEY")
    if not key:
        return "", "Ovoz uchun .env da STT_API_KEY kerak. Hozircha matn yozing."
    provider = _stt_provider(key)
    if provider == "gemini":
        return _transcribe_gemini(key, audio)
    if provider == "google":
        return _transcribe_google(key, audio)
    return _transcribe_openai(key, audio, filename)


def save_work(shop: Shop, text: str, user_id: int, message_id: int) -> str:
    parsed = parse_work_text(text)
    if not parsed.ok:
        return parsed.error
    try:
        obj = DoneWork.objects.create(
            shop=shop,
            phone_model=parsed.phone_model,
            work_done=parsed.work_done,
            price=parsed.price,
            source="telegram",
            raw_text=text,
            telegram_user_id=user_id,
            telegram_message_id=message_id,
        )
    except IntegrityError:
        return "Bu xabar allaqachon saqlangan."
    when = timezone.localtime(obj.created_at).strftime("%d.%m.%Y %H:%M")
    return (
        "Saqlandi\n"
        f"Qurilma: {obj.phone_model}\n"
        f"Tuzaldi: {obj.work_done}\n"
        f"Narxi: {format_sum(obj.price)}\n"
        f"Vaqt: {when}"
    )


def handle_message(api: TelegramApi, message: dict, allowed: set[int]):
    user = message.get("from") or {}
    user_id = user.get("id")
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if not user_id or not chat_id:
        return
    if user_id not in allowed:
        api.send(chat_id, "Bu bot faqat ruxsat etilgan hisoblar uchun.")
        return
    shop = bot_shop()
    if shop is None:
        api.send(chat_id, "Ustaxona topilmadi. Avval saytda ustaxona bo'lishi kerak.")
        return

    text = (message.get("text") or "").strip()
    voice = message.get("voice") or message.get("audio")
    heard = ""
    if text.lower() in {"/start", "/help"}:
        api.send(chat_id, HELP_TEXT + "\n\n" + stats_message(shop))
        return
    if voice:
        try:
            audio = api.download(voice["file_id"])
        except Exception:
            log.exception("telegram file")
            api.send(chat_id, "Ovoz faylini ololmadim.")
            return
        heard, err = transcribe(audio, "voice.ogg")
        if err:
            api.send(chat_id, err)
            return
        text = heard
    if not text:
        return
    if text.lower() in STATS_TEXTS:
        api.send(chat_id, stats_message(shop))
        return
    reply = save_work(shop, text, user_id, message["message_id"])
    if heard:
        reply = f"Eshitildi: {heard}\n\n{reply}"
    api.send(chat_id, reply)


def run_bot():
    token = _env("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN yo'q.")
    allowed = allowed_ids()
    if not allowed:
        raise SystemExit("TELEGRAM_ALLOWED_IDS yo'q. .env ga vergul bilan yozing.")
    api = TelegramApi(token)
    offset = 0
    log.warning("Telegram bot ishga tushdi, ruxsat: %s", sorted(allowed))
    while True:
        try:
            updates = api.call("getUpdates", {"offset": offset, "timeout": 25}, timeout=35)
        except Exception:
            log.exception("getUpdates")
            time.sleep(3)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            message = update.get("message") or update.get("edited_message")
            if not message:
                continue
            try:
                handle_message(api, message, allowed)
            except Exception:
                log.exception("message")
                try:
                    api.send(message["chat"]["id"], "Xatolik. Qayta yuboring.")
                except Exception:
                    log.exception("send error")
