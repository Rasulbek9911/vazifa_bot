"""Lid kuzatuvchi: /start bosgan va ro'yxatdan o'tishni tugatmagan odamlarni `Lead` jadvaliga yozadi.

Handlerlardan KEYIN ishlaydi (post_process), xatolik botni to'xtatmaydi. Django ORM faqat
asyncio.to_thread ichida. Ro'yxatdan o'tgan talabaga (kurs + telefon bor) hech narsa yozilmaydi."""
import asyncio
import logging

from aiogram import types
from aiogram.dispatcher.middlewares import BaseMiddleware

from loader import dp

logger = logging.getLogger(__name__)
PREFIX = 'RegisterState:'


def _touch(telegram_id: int, username: str, first_name: str, step: str, is_start: bool):
    from django.db import close_old_connections
    from django.utils import timezone

    close_old_connections()
    from base_app.models import Lead, Student

    s = Student.objects.filter(telegram_id=str(telegram_id)).only('registered_course_id', 'phone').first()
    if s and s.registered_course_id and s.phone:
        return  # to'liq ro'yxatdan o'tgan — lid emas
    lead, created = Lead.objects.get_or_create(
        telegram_id=str(telegram_id),
        defaults={'username': username or '', 'first_name': first_name or '', 'step': step},
    )
    if created:
        return
    lead.username = username or lead.username
    lead.first_name = first_name or lead.first_name
    lead.step = step
    lead.last_seen_at = timezone.now()
    if is_start:
        lead.start_count += 1
    lead.save(update_fields=['username', 'first_name', 'step', 'last_seen_at', 'start_count'])


class LeadTrackerMiddleware(BaseMiddleware):
    async def _track(self, user: types.User, chat_type: str, text: str):
        try:
            if chat_type != 'private' or user.is_bot:
                return
            state = await dp.current_state(chat=user.id, user=user.id).get_state()
            is_start = bool(text) and text.startswith('/start')
            if state and state.startswith(PREFIX):
                step = state[len(PREFIX):]
                if step == 'change_name':
                    return
            elif is_start:
                step = 'start'
            else:
                return
            await asyncio.to_thread(_touch, user.id, user.username, user.first_name, step, is_start)
        except Exception as e:  # kuzatuv hech qachon botni buzmasin
            logger.warning(f"LeadTracker xatosi: {e}")

    async def on_post_process_message(self, message: types.Message, results, data: dict):
        await self._track(message.from_user, message.chat.type, message.text or '')

    async def on_post_process_callback_query(self, callback: types.CallbackQuery, results, data: dict):
        msg = callback.message
        await self._track(callback.from_user, msg.chat.type if msg else 'private', '')
