from aiogram import types
from aiogram.dispatcher.filters import BoundFilter

from data import config


class IsAdmin(BoundFilter):
    """Filter - faqat .env dagi ADMINS ro'yxatidagi foydalanuvchilar uchun"""
    async def check(self, message: types.Message) -> bool:
        return str(message.from_user.id) in config.ADMINS
