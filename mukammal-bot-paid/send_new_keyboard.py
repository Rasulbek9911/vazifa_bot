"""Barcha studentlarga yangi (imzolangan WebApp linkli) klaviaturani yuboradi.

Eski reply-keyboard'dagi "📝 Testlar" / "👤 Profil" tugmalarida token yo'q,
shuning uchun WebApp "init_data yo'q" xatosini beradi. Bu skript har bir
studentga build_vazifa_keyboard() bilan yangi klaviatura yuboradi.

Adminlar (superadmin + kurs adminlari) va is_blocked=True studentlar o'tkazib
yuboriladi. Yuborilganlar SENT_LOG faylga yoziladi — qayta ishga tushirilsa,
ular takror yuborilmaydi.

Foydalanish (mukammal-bot-paid papkasidan):
    ../venv/bin/python send_new_keyboard.py --dry-run          # faqat sanaydi
    ../venv/bin/python send_new_keyboard.py --only 1462442461  # bitta odamga test
    ../venv/bin/python send_new_keyboard.py                    # hammaga
    ../venv/bin/python send_new_keyboard.py --active-only      # faqat faol kurs guruhidagilarga
"""
import argparse
import asyncio
import logging
import os
import sys

import django

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(BASE_DIR)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from aiogram import Bot, types
from aiogram.utils import exceptions
from asgiref.sync import sync_to_async

from data.config import BOT_TOKEN
from keyboards.default.vazifa_keyboard import build_vazifa_keyboard
from utils.permissions import is_any_admin

SENT_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "send_new_keyboard.sent")
MESSAGE_TEXT = (
    "🔄 Bot menyusi yangilandi!\n\n"
    "📝 <b>Testlar</b> va 👤 <b>Profil</b> tugmalari endi to'g'ri ishlaydi. "
    "Pastdagi menyudan foydalaning."
)
DELAY = 0.05  # ~20 xabar/sek (Telegram limiti ~30/sek)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("send_new_keyboard")


@sync_to_async
def _get_targets(active_only: bool):
    from base_app.models import Student
    qs = Student.objects.filter(is_blocked=False).exclude(telegram_id__isnull=True).exclude(telegram_id="")
    if active_only:
        qs = qs.filter(groups__course__is_active=True).distinct()
    return [t for t in qs.values_list("telegram_id", flat=True) if str(t).strip().isdigit()]


def _load_sent() -> set:
    try:
        with open(SENT_LOG) as f:
            return {line.strip() for line in f if line.strip()}
    except FileNotFoundError:
        return set()


async def _send(bot: Bot, telegram_id: int) -> str:
    kb = await build_vazifa_keyboard(telegram_id)
    while True:
        try:
            await bot.send_message(telegram_id, MESSAGE_TEXT, reply_markup=kb)
            return "ok"
        except exceptions.RetryAfter as e:
            log.warning("RetryAfter %ss", e.timeout)
            await asyncio.sleep(e.timeout + 1)
        except (exceptions.BotBlocked, exceptions.UserDeactivated):
            return "blocked"
        except exceptions.ChatNotFound:
            return "not_found"
        except exceptions.TelegramAPIError as e:
            log.error("%s: %s", telegram_id, e)
            return "error"


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Yubormaydi, faqat sanaydi")
    parser.add_argument("--only", type=int, help="Faqat shu telegram_id ga yuborish (test)")
    parser.add_argument("--active-only", action="store_true", help="Faqat faol kurs guruhidagilar")
    args = parser.parse_args()

    if args.only:
        targets = [str(args.only)]
    else:
        targets = await _get_targets(args.active_only)
        sent = _load_sent()
        targets = [t for t in targets if t not in sent]
        log.info("Oldin yuborilgan: %d", len(sent))

    filtered = []
    for t in targets:
        if not args.only and await is_any_admin(t):
            continue
        filtered.append(t)
    log.info("Yuboriladi: %d ta", len(filtered))

    if args.dry_run:
        return

    bot = Bot(token=BOT_TOKEN, parse_mode=types.ParseMode.HTML)
    stats = {"ok": 0, "blocked": 0, "not_found": 0, "error": 0}
    try:
        with open(SENT_LOG, "a") as sent_f:
            for i, t in enumerate(filtered, 1):
                result = await _send(bot, int(t))
                stats[result] += 1
                if result != "error" and not args.only:
                    sent_f.write(f"{t}\n")
                    sent_f.flush()
                if i % 100 == 0:
                    log.info("%d/%d — %s", i, len(filtered), stats)
                await asyncio.sleep(DELAY)
    finally:
        await (await bot.get_session()).close()
    log.info("Tugadi: %s", stats)


if __name__ == "__main__":
    asyncio.run(main())
