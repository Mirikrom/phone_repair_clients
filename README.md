# Telefon Ustaxonasi - Klentlar bilan ishlash tizimi

Django va Django template bilan yozilgan telefon ta'mirlash ustaxonasi uchun klentlar boshqaruv tizimi.

## O'rnatish va ishga tushirish (Windows)

`run.bat` ni ikki marta bosing yoki PowerShell da:

```bat
run.bat
```

Bu virtual muhitni yaratadi, `requirements.txt` ni o'rnatadi, migratsiyani qo'llaydi va serverni ochadi.

Brauzerda: http://127.0.0.1:8000/

Admin (ro'yxatdan o'tish o'chiq):

```bat
venv\Scripts\python.exe manage.py createsuperuser
```

Pechat agent (Windows printer): `agent\config.example.json` dan `agent\config.json` nusxa oling, tokenni yozing, so'ng `agent\run_agent.bat`.

## O'rnatish (macOS / Linux server)

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

## Imkoniyatlar

- **Telefon modeli** (majburiy) - iPhone 12, Samsung A52 va boshqalar
- **Klent telefon raqami** (majburiy)
- **Tuzalish narxi** - nechpulga tuzalishi (ixtiyoriy)
- **Zaklad summasi** - klent nechpul zaklad berib ketgani (ixtiyoriy)
- **Tayyor bo'lish sanasi** - qachonga tayyor qilish kerak (ixtiyoriy)
- **Kiritilgan vaqt** - avtomatik qo'yiladi
- **Qo'shimcha eslatmalar** (ixtiyoriy)

## Bazasi

SQLite - `db.sqlite3` fayli avtomatik yaratiladi.
