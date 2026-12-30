from aiogram import executor

from loader import dp, bot
import middlewares, filters, handlers
from utils.notify_admins import on_startup_notify
from utils.set_bot_commands import set_default_commands
from utils.scheduler_instance import scheduler, reapply_job_key, JOB_FUNC_NAMES
from asgiref.sync import sync_to_async
from data.config import BOT_TOKEN
import logging

import os
import sys
import django

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(BASE_DIR)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()


def _heal_dead_db_connections():
    """PostgreSQL qayta ishga tushsa (yangilanish va h.k.) bot ishlatayotgan ulanishlar o'ladi va
    handlerlar close_old_connections() chaqirmagani uchun hech qachon tiklanmaydi ("connection already
    closed" → har xabarga 500). Yopilgan ulanish topilsa — tashlab, yangisini ochamiz."""
    from django.db.backends.base.base import BaseDatabaseWrapper
    original = BaseDatabaseWrapper.ensure_connection

    def ensure_connection(self):
        conn = getattr(self, 'connection', None)
        if conn is not None and getattr(conn, 'closed', 0):
            self.connection = None
        original(self)

    BaseDatabaseWrapper.ensure_connection = ensure_connection


_heal_dead_db_connections()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('/var/www/vazifa_bot/mukammal-bot-paid/bot.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ==== Webhook sozlamalari ====
WEBHOOK_HOST = os.getenv('WEBHOOK_HOST', 'https://vazifa.matematikapro.uz')
WEBHOOK_PATH = f'/webhook/{BOT_TOKEN}'
WEBHOOK_URL = f'{WEBHOOK_HOST}{WEBHOOK_PATH}'

# Nginx allaqachon /webhook/ ni 127.0.0.1:8090 ga proxy qiladi
WEBAPP_HOST = os.getenv('WEBAPP_HOST', '127.0.0.1')
WEBAPP_PORT = int(os.getenv('WEBAPP_PORT', '8090'))


# Standart Telegram update turlari + chat_member (guruh/kanaldan chiqib-kirishni
# kuzatish uchun — chat_member Telegram tomonidan default ro'yxatga kiritilmagan,
# alohida so'ralishi shart, aks holda CourseMembership yangilanmaydi).
ALLOWED_UPDATES = [
    "message", "edited_message", "channel_post", "edited_channel_post",
    "inline_query", "chosen_inline_result", "callback_query",
    "shipping_query", "pre_checkout_query", "poll", "poll_answer",
    "my_chat_member", "chat_member", "chat_join_request",
]


async def on_startup(dispatcher):
    # asyncio.to_thread standart puli 2 CPUda atigi 6 ta oqim — ko'p odam bir vaqtda /start bossa
    # (va fon sinxronizatsiyalar bilan) navbat kutib sekinlashadi. Kengaytiramiz.
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=48, thread_name_prefix='bot'))
    await set_default_commands(dispatcher)
    await on_startup_notify(dispatcher)

    # Webhook o'rnatish
    await bot.set_webhook(
        WEBHOOK_URL,
        allowed_updates=ALLOWED_UPDATES,
        drop_pending_updates=True,
    )
    logger.info(f"🤖 Webhook rejimi ishga tushdi: {WEBHOOK_URL}")

    from django.db import close_old_connections
    close_old_connections()

    for job_key in JOB_FUNC_NAMES:
        await sync_to_async(reapply_job_key)(job_key)
        logger.info(f"✅ '{job_key}' scheduleri (kurslar bo'yicha) qayta hisoblandi")

    from handlers.users.support_handlers import remind_stale_help_tasks
    scheduler.add_job(remind_stale_help_tasks, "interval", hours=1,
                      id="help_task_reminders", replace_existing=True)

    async def _sync_memberships():
        import asyncio
        from base_app.membership import sync_support_memberships

        def _run():
            from django.db import close_old_connections
            close_old_connections()
            try:
                return sync_support_memberships()
            finally:
                close_old_connections()
        n = await asyncio.to_thread(_run)
        logger.info(f"🔄 A'zolik sinxronizatsiyasi: {n} ta tekshirildi")

    scheduler.add_job(_sync_memberships, "interval", minutes=15,
                      id="membership_sync", replace_existing=True, max_instances=1)

    scheduler.start()
    logger.info("🚀 Scheduler ishga tushdi")


async def on_shutdown(dispatcher):
    logger.warning("🔴 Bot o'chirilmoqda...")
    await bot.delete_webhook()


if __name__ == '__main__':
    executor.start_webhook(
        dispatcher=dp,
        webhook_path=WEBHOOK_PATH,
        on_startup=on_startup,
        on_shutdown=on_shutdown,
        skip_updates=False,
        host=WEBAPP_HOST,
        port=WEBAPP_PORT,
    )
