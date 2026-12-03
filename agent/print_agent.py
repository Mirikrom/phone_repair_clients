#!/usr/bin/env python3
"""
NFix pechat agent
- label  -> Xprinter XP-T361U (etiketka 40x30), kontent ~5mm o'ngga (o'rtaga)
- receipt -> XP-80 (vizitka, karta, zapchast)
"""
from __future__ import annotations

import io
import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.json"
LOG_PATH = HERE / "agent.log"


def log(msg: str):
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_config():
    if not CONFIG_PATH.exists():
        raise SystemExit("config.json topilmadi.")
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["base_url"] = (cfg.get("base_url") or "").rstrip("/")
    cfg["token"] = (cfg.get("token") or "").strip()
    cfg["label_printer"] = (cfg.get("label_printer") or "").strip()
    cfg["receipt_printer"] = (cfg.get("receipt_printer") or "").strip()
    if not cfg["label_printer"] and cfg.get("printer_name"):
        cfg["label_printer"] = str(cfg.get("printer_name") or "").strip()
    if not cfg["label_printer"]:
        cfg["label_printer"] = "Xprinter XP-T361U"
    if not cfg["receipt_printer"]:
        cfg["receipt_printer"] = "XP-80"
    cfg["poll_seconds"] = float(cfg.get("poll_seconds") or 2)
    cfg["dpi"] = int(cfg.get("dpi") or 203)
    cfg["receipt_dpi"] = int(cfg.get("receipt_dpi") or 203)
    # etiketkani chapdan o'ngga surish (mm)
    cfg["label_offset_mm"] = float(cfg.get("label_offset_mm") or 5)
    if not cfg["base_url"] or not cfg["token"]:
        raise SystemExit("config.json da base_url va token shart.")
    return cfg


def headers(token: str):
    return {"X-Print-Token": token}


def list_printers():
    try:
        import win32print
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        return [p[2] for p in win32print.EnumPrinters(flags)]
    except Exception as e:
        log(f"Printerlar ro'yxati olinmadi: {e}")
        return []


def resolve_printer(wanted: str, printers: list[str]) -> str:
    wanted = (wanted or "").strip()
    if not wanted:
        raise RuntimeError("Printer nomi bo'sh")
    if wanted in printers:
        return wanted
    for p in printers:
        if p.lower() == wanted.lower():
            return p
    w = wanted.lower()
    for p in printers:
        if w in p.lower() or p.lower() in w:
            return p
    raise RuntimeError(f"Printer topilmadi: {wanted!r}. Mavjud: {printers}")


def mm_to_px(mm: float, dpi: int) -> int:
    return max(1, int(round(mm / 25.4 * dpi)))


def parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def fmt_dt(dt: datetime | None, short: bool = False) -> str:
    if not dt:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt.strftime("%d.%m.%y %H:%M" if short else "%d.%m.%Y %H:%M")


def load_font(size: int, bold: bool = True):
    candidates = []
    if sys.platform.startswith("win"):
        windir = os.environ.get("WINDIR", r"C:\Windows")
        candidates += [
            os.path.join(windir, "Fonts", "arialbd.ttf" if bold else "arial.ttf"),
            os.path.join(windir, "Fonts", "ARIALBD.TTF" if bold else "ARIAL.TTF"),
        ]
    for path in candidates:
        if path and os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def draw_check(draw, x, y, size):
    w = max(2, size // 8)
    draw.line([(x, y + size * 0.55), (x + size * 0.35, y + size * 0.9)], fill=0, width=w)
    draw.line([(x + size * 0.35, y + size * 0.9), (x + size, y + size * 0.15)], fill=0, width=w)


def draw_x(draw, x, y, size):
    w = max(2, size // 8)
    draw.line([(x, y), (x + size, y + size)], fill=0, width=w)
    draw.line([(x + size, y), (x, y + size)], fill=0, width=w)


def render_label(job: dict, dpi: int, offset_mm: float = 5) -> Image.Image:
    """40x30mm etiketka. Kontent chapdan offset_mm o'ngga suriladi (o'rtaga)."""
    width = mm_to_px(40, dpi)
    height = mm_to_px(30, dpi)
    img = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(img)

    # chap padding + 5mm surish
    pad = mm_to_px(1.0, dpi) + mm_to_px(offset_mm, dpi)
    y = mm_to_px(1.0, dpi)
    bottom_reserve = mm_to_px(3.2, dpi)  # sana / status joyi

    payload = job.get("payload") or {}
    custom_lines = payload.get("lines") if isinstance(payload, dict) else None
    if isinstance(custom_lines, list) and custom_lines:
        content_lines = [str(x).strip() for x in custom_lines if str(x).strip()][:12]
    else:
        content_lines = []
        for t in (
            job.get("phone_model") or "",
            job.get("required_parts") or "",
            job.get("client_phone") or "",
            job.get("client_name") or "",
            f"Narxi:{job['repair_cost']}" if job.get("repair_cost") else "",
            f"Berildi:{job['deposit_amount']}" if job.get("deposit_amount") else "",
        ):
            t = (t or "").strip()
            if t:
                content_lines.append(t)

    mode = (job.get("mode") or "oddiy").strip()
    extra_rows = 2 if mode in ("tuzalgan", "tuzalmagan") else 1
    n = max(1, len(content_lines) + extra_rows)
    avail = max(mm_to_px(18, dpi), height - y - bottom_reserve)
    # barcha qator sig'ishi uchun shriftni kichraytiramiz
    line_h = max(8, avail // n)
    font_model = load_font(max(9, min(line_h, mm_to_px(2.6, dpi))))
    font_line = load_font(max(8, min(line_h - 1, mm_to_px(2.2, dpi))))
    font_money = load_font(max(8, min(line_h - 1, mm_to_px(2.0, dpi))))
    font_status = load_font(max(8, min(line_h, mm_to_px(2.2, dpi))))
    font_dates = load_font(max(7, mm_to_px(1.7, dpi)))
    gap = 1 if n >= 6 else 2

    def put(text, font, gap_y=gap):
        nonlocal y
        text = (text or "").strip()
        if not text:
            return
        # o'ng chegara — uzun matnni qisqartirish
        max_w = width - pad - mm_to_px(1.2, dpi)
        draw_text = text.upper()
        while draw_text and (draw.textbbox((0, 0), draw_text, font=font)[2] > max_w):
            draw_text = draw_text[:-1]
        if draw_text != text.upper() and len(draw_text) > 1:
            draw_text = draw_text[:-1] + "…"
        draw.text((pad, y), draw_text, font=font, fill=0)
        bbox = draw.textbbox((pad, y), draw_text, font=font)
        y = bbox[3] + gap_y

    for idx, text in enumerate(content_lines):
        if y >= height - bottom_reserve:
            break
        low = text.lower()
        if idx == 0:
            font = font_model
        elif low.startswith(("narxi:", "berildi:")):
            font = font_money
        else:
            font = font_line
        put(text, font)

    created = parse_dt(job.get("order_created_at"))
    printed = parse_dt(job.get("printed_at_client")) or datetime.now()

    if mode == "tuzalgan":
        status = "TUZALGAN"
        if y < height - bottom_reserve:
            draw.text((pad, y), status, font=font_status, fill=0)
            tb = draw.textbbox((pad, y), status, font=font_status)
            draw_check(draw, tb[2] + 4, y + 1, max(8, tb[3] - tb[1] - 2))
            y = tb[3] + 2
        draw.text((pad, min(y, height - mm_to_px(2.8, dpi))), f"{fmt_dt(created, True)} → {fmt_dt(printed, True)}", font=font_dates, fill=0)
    elif mode == "tuzalmagan":
        status = "TUZALMAGAN"
        if y < height - bottom_reserve:
            draw.text((pad, y), status, font=font_status, fill=0)
            tb = draw.textbbox((pad, y), status, font=font_status)
            mid_y = (tb[1] + tb[3]) // 2
            draw.line([(tb[0], mid_y), (tb[2], mid_y)], fill=0, width=max(2, (tb[3] - tb[1]) // 8))
            draw_x(draw, tb[2] + 4, y + 1, max(8, tb[3] - tb[1] - 2))
            y = tb[3] + 2
        draw.text((pad, min(y, height - mm_to_px(2.8, dpi))), f"{fmt_dt(created, True)} → {fmt_dt(printed, True)}", font=font_dates, fill=0)
    else:
        dates = fmt_dt(created, False)
        db = draw.textbbox((0, 0), dates, font=font_dates)
        draw.text(
            (
                max(pad, width - mm_to_px(1.5, dpi) - (db[2] - db[0])),
                height - mm_to_px(2.5, dpi) - (db[3] - db[1]),
            ),
            dates,
            font=font_dates,
            fill=0,
        )

    return img.convert("RGB")


def render_custom_label(job: dict, dpi: int, offset_mm: float = 5) -> Image.Image:
    """Erkin 7 qator + chop vaqti (40x30mm)."""
    width = mm_to_px(40, dpi)
    height = mm_to_px(30, dpi)
    img = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(img)

    pad = mm_to_px(1.0, dpi) + mm_to_px(offset_mm, dpi)
    y = mm_to_px(1.2, dpi)

    font_line = load_font(max(12, mm_to_px(2.35, dpi)))
    font_dates = load_font(max(10, mm_to_px(1.9, dpi)))

    payload = job.get("payload") or {}
    lines = payload.get("lines") if isinstance(payload, dict) else None
    if not isinstance(lines, list):
        lines = []
    lines = [str(x).strip() for x in lines if str(x).strip()][:7]

    for text in lines:
        draw.text((pad, y), text.upper(), font=font_line, fill=0)
        bbox = draw.textbbox((pad, y), text.upper(), font=font_line)
        y = bbox[3] + 2

    printed = parse_dt(job.get("printed_at_client")) or datetime.now()
    dates = fmt_dt(printed, False)
    db = draw.textbbox((0, 0), dates, font=font_dates)
    draw.text(
        (
            max(pad, width - mm_to_px(1.5, dpi) - (db[2] - db[0])),
            height - mm_to_px(2.5, dpi) - (db[3] - db[1]),
        ),
        dates,
        font=font_dates,
        fill=0,
    )
    return img.convert("RGB")


def _fetch_image(url: str):
    if not url:
        return None
    try:
        r = requests.get(url, timeout=15)
        r.raise_for_status()
        return Image.open(io.BytesIO(r.content)).convert("RGBA")
    except Exception as e:
        log(f"  rasm yuklanmadi: {e}")
        return None


def render_vizitka(job: dict, dpi: int) -> Image.Image:
    """Pastki ramka to'liq chiqishi uchun pastga yetarli joy + crop qilmaymiz."""
    payload = job.get("payload") or {}
    width = mm_to_px(72, dpi)
    # Ichki padding + pastki xavfsiz zona (printer kesib qo'ymasligi uchun)
    pad = mm_to_px(4, dpi)
    bottom_safe = mm_to_px(6, dpi)

    font_name = load_font(max(28, mm_to_px(7, dpi)))
    font_phone = load_font(max(24, mm_to_px(6, dpi)))
    font_tg = load_font(max(14, mm_to_px(3.5, dpi)))
    font_note = load_font(max(12, mm_to_px(3, dpi)), bold=False)

    # Avval balandlikni hisoblash (draft)
    lines_h = 0
    for text, font in (
        (payload.get("name") or "МИРКОМИЛ", font_name),
        (payload.get("phone") or "", font_phone),
    ):
        bb = ImageDraw.Draw(Image.new("RGB", (1, 1))).textbbox((0, 0), text, font=font)
        lines_h += (bb[3] - bb[1]) + 6

    logo_w = mm_to_px(28, dpi)
    qr_w = mm_to_px(30, dpi)
    brand_h = max(logo_w, qr_w) + 10

    note = payload.get("note") or ""
    tg = payload.get("telegram") or ""
    note_h = 0
    for text, font in ((note, font_note), (tg, font_tg)):
        if not text:
            continue
        # taxminiy 2-3 qator
        note_h += mm_to_px(8, dpi)

    height = pad + lines_h + brand_h + note_h + bottom_safe + pad + mm_to_px(4, dpi)
    height = max(height, mm_to_px(95, dpi))

    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    # Ramka — pastki chiziq canvas ichida, xavfsiz zona bilan
    border_inset = 3
    draw.rectangle(
        [border_inset, border_inset, width - border_inset - 1, height - border_inset - 1],
        outline=(0, 0, 0),
        width=4,
    )
    draw.rectangle(
        [border_inset + 6, border_inset + 6, width - border_inset - 7, height - border_inset - 7],
        outline=(0, 0, 0),
        width=2,
    )

    y = pad + 4
    for text, font in (
        (payload.get("name") or "МИРКОМИЛ", font_name),
        (payload.get("phone") or "", font_phone),
    ):
        bbox = draw.textbbox((0, 0), text, font=font)
        draw.text(((width - (bbox[2] - bbox[0])) // 2, y), text, font=font, fill=(0, 0, 0))
        y += (bbox[3] - bbox[1]) + 6

    logo = _fetch_image(payload.get("logo_url") or "")
    qr = _fetch_image(payload.get("qr_url") or "")
    row_y = y + 8
    gap = mm_to_px(4, dpi)
    total_w = (logo_w if logo else 0) + (qr_w if qr else 0) + (gap if logo and qr else 0)
    x0 = max(pad, (width - total_w) // 2)
    if logo:
        logo = ImageOps.contain(logo, (logo_w, logo_w))
        img.paste(logo, (x0, row_y), logo)
        x0 += logo_w + gap
    if qr:
        qr = ImageOps.contain(qr, (qr_w, qr_w))
        img.paste(qr, (x0, row_y), qr)
    y = row_y + max(logo_w if logo else 0, qr_w if qr else 0) + 10

    for text, font in ((note, font_note), (tg, font_tg)):
        if not text:
            continue
        words = text.split()
        line = ""
        for w in words:
            test = (line + " " + w).strip()
            bb = draw.textbbox((0, 0), test, font=font)
            if bb[2] - bb[0] > width - pad * 2 and line:
                bb2 = draw.textbbox((0, 0), line, font=font)
                draw.text(((width - (bb2[2] - bb2[0])) // 2, y), line, font=font, fill=(0, 0, 0))
                y += bb2[3] - bb2[1] + 4
                line = w
            else:
                line = test
        if line:
            bb2 = draw.textbbox((0, 0), line, font=font)
            draw.text(((width - (bb2[2] - bb2[0])) // 2, y), line, font=font, fill=(0, 0, 0))
            y += bb2[3] - bb2[1] + 8

    # Crop qilmaymiz — pastki ramka to'liq qoladi
    return img


def render_carta(job: dict, dpi: int) -> Image.Image:
    payload = job.get("payload") or {}
    width = mm_to_px(72, dpi)
    height = mm_to_px(48, dpi)
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([3, 3, width - 4, height - 4], outline=(0, 0, 0), width=3)
    font_l = load_font(max(22, mm_to_px(5.5, dpi)))
    font_n = load_font(max(20, mm_to_px(5, dpi)))
    font_m = load_font(max(16, mm_to_px(4, dpi)))
    y = mm_to_px(6, dpi)
    for text, font in (
        (payload.get("label") or "Karta Raqami", font_l),
        (payload.get("number") or "", font_n),
        (payload.get("name") or "", font_m),
    ):
        if not text:
            continue
        bb = draw.textbbox((0, 0), text, font=font)
        draw.text(((width - (bb[2] - bb[0])) // 2, y), text, font=font, fill=(0, 0, 0))
        y += bb[3] - bb[1] + 8
    return img


def render_zapchast(job: dict, dpi: int) -> Image.Image:
    payload = job.get("payload") or {}
    items = payload.get("items") or []
    width = mm_to_px(72, dpi)
    pad = mm_to_px(3, dpi)
    font_h = load_font(max(16, mm_to_px(4, dpi)))
    font_i = load_font(max(14, mm_to_px(3.5, dpi)))
    line_h = max(18, mm_to_px(5, dpi))
    height = pad * 2 + line_h * (4 + max(len(items), 1)) + 40
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = pad
    title = "ZAPCHASTLAR"
    bb = draw.textbbox((0, 0), title, font=font_h)
    draw.text(((width - (bb[2] - bb[0])) // 2, y), title, font=font_h, fill=(0, 0, 0))
    y += bb[3] - bb[1] + 4
    sub = f"{len(items)} ta"
    bb = draw.textbbox((0, 0), sub, font=font_i)
    draw.text(((width - (bb[2] - bb[0])) // 2, y), sub, font=font_i, fill=(0, 0, 0))
    y += bb[3] - bb[1] + 6
    draw.line([(pad, y), (width - pad, y)], fill=(0, 0, 0), width=1)
    y += 8
    for it in items:
        pm = (it.get("phone_model") or "").strip()
        name = (it.get("name") or "").strip()
        qty = int(it.get("quantity") or 1)
        text = f"[ ] {pm + ' - ' if pm else ''}{name}"
        if qty > 1:
            text += f"  x{qty}"
        words = text.split(" ")
        line = ""
        for w in words:
            test = (line + " " + w).strip()
            tb = draw.textbbox((0, 0), test, font=font_i)
            if tb[2] - tb[0] > width - pad * 2 and line:
                draw.text((pad, y), line, font=font_i, fill=(0, 0, 0))
                y += line_h
                line = w
            else:
                line = test
        if line:
            draw.text((pad, y), line, font=font_i, fill=(0, 0, 0))
            y += line_h
    draw.line([(pad, y), (width - pad, y)], fill=(0, 0, 0), width=1)
    y += pad + mm_to_px(4, dpi)
    return img.crop((0, 0, width, min(img.height, y + 4)))


def print_image_windows(img: Image.Image, printer_name: str, x_offset_px: int = 0) -> None:
    import win32ui
    from PIL import ImageWin

    if not printer_name:
        raise RuntimeError("printer_name bo'sh — chop etish bekor")

    hdc = win32ui.CreateDC()
    hdc.CreatePrinterDC(printer_name)
    printable_w = hdc.GetDeviceCaps(8)
    iw, ih = img.size
    scale = printable_w / float(iw)
    out_w = max(1, int(iw * scale))
    out_h = max(1, int(ih * scale))
    x = max(0, (printable_w - out_w) // 2) + x_offset_px
    dib = ImageWin.Dib(img)
    hdc.StartDoc("NFix Print")
    hdc.StartPage()
    dib.draw(hdc.GetHandleOutput(), (x, 0, x + out_w, out_h))
    hdc.EndPage()
    hdc.EndDoc()
    hdc.DeleteDC()
    log(f"  chop etildi -> {printer_name}")


def fetch_next(cfg):
    url = f"{cfg['base_url']}/api/print-agent/next/"
    r = requests.get(url, headers=headers(cfg["token"]), timeout=30)
    if r.status_code == 401:
        raise SystemExit("Token noto'g'ri (401).")
    r.raise_for_status()
    data = r.json()
    if not data.get("ok"):
        return None
    return data.get("job")


def mark_done(cfg, job_id: int):
    requests.post(f"{cfg['base_url']}/api/print-agent/{job_id}/done/", headers=headers(cfg["token"]), timeout=30).raise_for_status()


def mark_fail(cfg, job_id: int, error: str):
    requests.post(
        f"{cfg['base_url']}/api/print-agent/{job_id}/fail/",
        headers=headers(cfg["token"]),
        data={"error": error[:1000]},
        timeout=30,
    ).raise_for_status()


def process_job(cfg, job: dict, printers: list[str]):
    job_id = job["id"]
    kind = (job.get("job_kind") or "").strip().lower() or "label"
    target = (job.get("printer_target") or "").strip().lower()

    if kind in ("vizitka", "carta", "zapchast"):
        target = "receipt"
    if kind in ("label", "custom"):
        target = "label"
    if not target:
        target = "label" if kind in ("label", "custom") else "receipt"

    log(f"[job #{job_id}] kind={kind} target={target}")

    x_off = 0
    if target == "receipt":
        if kind == "vizitka":
            img = render_vizitka(job, cfg["receipt_dpi"])
        elif kind == "carta":
            img = render_carta(job, cfg["receipt_dpi"])
        elif kind == "zapchast":
            img = render_zapchast(job, cfg["receipt_dpi"])
        else:
            raise RuntimeError(f"receipt uchun noma'lum kind: {kind}")
        printer = resolve_printer(cfg["receipt_printer"], printers)
    else:
        offset_mm = float(cfg.get("label_offset_mm") or 5)
        if kind == "custom":
            img = render_custom_label(job, cfg["dpi"], offset_mm=offset_mm)
        else:
            img = render_label(job, cfg["dpi"], offset_mm=offset_mm)
        printer = resolve_printer(cfg["label_printer"], printers)

    if target == "receipt" and "t361" in printer.lower():
        raise RuntimeError(f"XATO: receipt job etiketka printerga ketmoqchi edi: {printer}")

    log(f"  selected printer: {printer}")
    print_image_windows(img, printer, x_offset_px=x_off)
    mark_done(cfg, job_id)
    log(f"[job #{job_id}] OK")


def main():
    cfg = load_config()
    printers = list_printers()
    log("NFix print agent ishga tushdi")
    log(f"  server: {cfg['base_url']}")
    log(f"  label_printer: {cfg['label_printer']} (offset {cfg['label_offset_mm']}mm)")
    log(f"  receipt_printer: {cfg['receipt_printer']}")
    log(f"  Windows printerlar: {printers}")
    try:
        log(f"  resolved label: {resolve_printer(cfg['label_printer'], printers)}")
        log(f"  resolved receipt: {resolve_printer(cfg['receipt_printer'], printers)}")
    except Exception as e:
        log(f"  PRINTER NOMI XATO: {e}")
        raise SystemExit(str(e))

    while True:
        try:
            job = fetch_next(cfg)
            if job:
                try:
                    process_job(cfg, job, printers)
                except Exception as e:
                    log(f"[job #{job.get('id')}] FAIL: {e}")
                    try:
                        mark_fail(cfg, job["id"], f"{e}\n{traceback.format_exc()}")
                    except Exception as e2:
                        log(f"  fail belgilash xato: {e2}")
            else:
                time.sleep(cfg["poll_seconds"])
        except KeyboardInterrupt:
            log("Agent to'xtatildi.")
            break
        except Exception as e:
            log(f"Poll xato: {e}")
            time.sleep(max(3.0, cfg["poll_seconds"]))


if __name__ == "__main__":
    main()
