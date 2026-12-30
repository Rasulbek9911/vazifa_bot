from aiogram import executor

from loader import dp, bot
import filters, handlers
import logging

import os
import sys
import django

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(BASE_DIR)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('/var/www/vazifa_bot/kitob-bot/bot.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


async def on_startup(dispatcher):
    await bot.delete_webhook(drop_pending_updates=True)
    logger.info("🤖 Kitob boti polling rejimida ishga tushdi")


async def on_shutdown(dispatcher):
    logger.warning("🔴 Kitob boti o'chirilmoqda...")


if __name__ == '__main__':
    executor.start_polling(
        dispatcher=dp,
        on_startup=on_startup,
        on_shutdown=on_shutdown,
        skip_updates=True,
    )
