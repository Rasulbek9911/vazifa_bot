"""Hech bir handler ushlamagan shaxsiy xabarlar → operatorga (faqat support_enabled kurs talabalari).

MUHIM: handlers/users/__init__.py da ENG OXIRIDA import qilinadi — aiogram handlerlarni
ro'yxatdan o'tish tartibida tekshiradi, shuning uchun bu faqat qolgan hamma handler
o'tkazib yuborgan xabarlarga yetib keladi. Eski kurs talabalari va xodimlar xabari
avvalgidek e'tiborsiz qoladi."""
import asyncio

from aiogram import types

from filters import IsPrivate
from loader import dp

from .support_handlers import _support_student, forward_to_operator


@dp.message_handler(IsPrivate(), state="*", content_types=types.ContentTypes.ANY)
async def support_catchall(message: types.Message):
    if message.text and message.text.startswith('/'):
        return  # noma'lum buyruq — savol emas
    student = await asyncio.to_thread(_support_student, message.from_user.id)
    if not student:
        return
    await forward_to_operator(message, student, in_support_mode=False)
