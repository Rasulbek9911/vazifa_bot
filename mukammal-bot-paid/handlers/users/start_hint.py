"""/start xato yozilganda ("start", "/strat", "старт"...) yoki ro'yxatdan o'tmagan odam
ixtiyoriy narsa yozganda — to'g'ri buyruqni ko'rsatadi. support_catchall'dan OLDIN import qilinadi."""
import asyncio
import difflib

from aiogram import types
from aiogram.dispatcher import FSMContext

from data.config import ADMINS
from filters import IsPrivate
from loader import dp

_TARGETS = ("start", "старт", "boshlash", "bosh", "menu", "menyu")


def _looks_like_start(text: str) -> bool:
    t = text.strip().lower().lstrip('/').split('@')[0]
    if not t or ' ' in t or len(t) > 10:
        return False
    return any(difflib.SequenceMatcher(None, t, w).ratio() >= 0.7 for w in _TARGETS)


def _is_unregistered(tg_id: int) -> bool:
    from django.db import close_old_connections
    from base_app.models import Student, StaffTelegram
    close_old_connections()
    if str(tg_id) in {str(a) for a in ADMINS}:
        return False
    if StaffTelegram.objects.filter(telegram_id=tg_id).exists():
        return False
    return not Student.objects.filter(telegram_id=str(tg_id)).exists()


@dp.message_handler(IsPrivate(), state=None, content_types=types.ContentTypes.TEXT)
async def start_typo_hint(message: types.Message, state: FSMContext):
    text = message.text or ''
    if _looks_like_start(text):
        await message.answer("ℹ️ Botni boshlash uchun to'g'ri buyruq: /start\nQuyidagini bosing 👉 /start")
        from handlers.users.user_registration import cmd_start
        await cmd_start(message, state)
        return
    if text.startswith('/'):
        return
    if await asyncio.to_thread(_is_unregistered, message.from_user.id):
        await message.answer("👋 Botdan foydalanish uchun avval /start tugmasini bosing 👉 /start")
