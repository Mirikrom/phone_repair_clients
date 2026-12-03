import logging

from django.core.management.base import BaseCommand

from phone_shop.load_env import load_env
from repairs.telegram_bot import run_bot


class Command(BaseCommand):
    help = "Qilingan ishlar Telegram botini ishga tushirish"

    def handle(self, *args, **options):
        load_env()
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        run_bot()
