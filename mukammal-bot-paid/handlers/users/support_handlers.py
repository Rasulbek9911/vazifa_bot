"""Talaba ↔ operator yozishmasi (faqat support_enabled kurs talabalari).

Kirish yo'llari:
  1) "📩 Savol berish" → SupportState.chatting: shu rejimda har qanday xabar operatorga boradi
     (talaba test yoki boshqa jarayon o'rtasida bo'lsa ham — tugma o'sha jarayonni bekor qiladi).
  2) support_catchall.py — hech bir handler ushlamagan erkin xabarlar.
Operator javobi: bot yuborgan bildirishnomaga reply → copy_message bilan talabaga.

Bu modul handlers/users/__init__.py da birinchilardan import qilinadi (reply va rejim
handlerlari boshqalardan oldin ishlashi uchun); catch-all esa eng oxirida."""
import asyncio
import logging
import re

from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.handler import SkipHandler
from aiogram.utils.exceptions import BotBlocked, ChatNotFound, TelegramAPIError, UserDeactivated

from filters import IsPrivate
from keyboards.default.vazifa_keyboard import (
    SUPPORT_BUTTON_TEXT, SUPPORT_EXIT_TEXT, build_vazifa_keyboard, support_mode_key,
)
from loader import bot, dp
from states.support_state import SupportState

logger = logging.getLogger(__name__)

REPLY_TAG_RE = re.compile(r"#S(\d+)")


# ────────────────── Telegram xabari → SupportMessage maydonlari ──────────────────

def message_fields(message: types.Message) -> dict:
    """Har qanday turdagi xabardan saqlanadigan maydonlar (fayl o'zi emas, file_id)."""
    ct = message.content_type
    text = message.text or message.caption or ''
    file_id = file_name = mime = ''

    if ct == 'photo':
        file_id = message.photo[-1].file_id
    elif ct in ('document', 'audio', 'video', 'voice', 'video_note', 'animation', 'sticker'):
        obj = getattr(message, ct)
        file_id = obj.file_id
        file_name = getattr(obj, 'file_name', '') or ''
        mime = getattr(obj, 'mime_type', '') or ''
        if ct == 'sticker' and not text:
            text = obj.emoji or ''
    elif ct == 'contact':
        c = message.contact
        text = f"📇 {c.first_name or ''} {c.last_name or ''} {c.phone_number}".strip()
    elif ct == 'location':
        text = f"📍 {message.location.latitude}, {message.location.longitude}"
    elif ct != 'text':
        ct = 'other'

    return {
        'content_type': ct, 'text': text, 'file_id': file_id,
        'file_name': file_name[:255], 'mime_type': mime[:100],
        'tg_message_id': message.message_id,
    }


# ────────────────── Django (sinxron) qismlar ──────────────────

def _support_student(telegram_id):
    from django.db import close_old_connections
    from base_app.models import Student
    from base_app.support import support_students
    close_old_connections()
    return support_students(Student.objects.filter(telegram_id=str(telegram_id))).first()


def _store_inbound(student, fields):
    from django.db import close_old_connections
    from base_app.support import notify_inbound, save_inbound
    close_old_connections()
    msg, notify, ack = save_inbound(student, fields)
    if notify:
        notify_inbound(msg)
    return ack


async def forward_to_operator(message: types.Message, student, in_support_mode: bool):
    """Xabarni saqlaydi, operatorni ogohlantiradi, talabaga kerak bo'lsa tasdiq yuboradi."""
    try:
        ack = await asyncio.to_thread(_store_inbound, student, message_fields(message))
    except Exception:
        logger.exception("Kiruvchi xabarni saqlashda xato (student=%s)", student.id)
        await message.answer("⚠️ Xabarni yuborib bo'lmadi, birozdan keyin qayta urinib ko'ring.")
        return
    if ack:
        hint = "" if in_support_mode else f"\n\nYana yozmoqchi bo'lsangiz — <b>{SUPPORT_BUTTON_TEXT}</b>."
        await message.answer(f"✅ Xabaringiz operatorga yuborildi. Tez orada javob beramiz.{hint}")


def _remind_stale():
    from django.db import close_old_connections
    from base_app.support import remind_stale_tasks
    close_old_connections()
    return remind_stale_tasks()


async def remind_stale_help_tasks():
    """app.py scheduleri har soatda chaqiradi — 24 soatdan beri ochiq ustoz vazifalari."""
    try:
        n = await asyncio.to_thread(_remind_stale)
        if n:
            logger.info("Ustoz vazifalari eslatmasi: %s ta", n)
    except Exception:
        logger.exception("Ustoz vazifalari eslatmasida xato")


# ────────────────── Talaba: savol rejimi ──────────────────

@dp.message_handler(IsPrivate(), text=SUPPORT_BUTTON_TEXT, state="*")
async def support_start(message: types.Message, state: FSMContext):
    student = await asyncio.to_thread(_support_student, message.from_user.id)
    if not student:
        await message.answer("Bu bo'lim sizning kursingiz uchun mavjud emas.")
        return
    await state.finish()  # test/boshqa jarayon o'rtasida bo'lsa ham — bekor qilinadi
    await SupportState.chatting.set()
    await message.answer(
        "📩 <b>Savolingizni yozing</b>\n\n"
        "Matn, rasm, fayl yoki ovozli xabar yuborishingiz mumkin — hammasi operatorga boradi. "
        "Javob shu chatga keladi.\n\n"
        f"Tugatganingizdan keyin <b>{SUPPORT_EXIT_TEXT}</b> tugmasini bosing.",
        reply_markup=support_mode_key,
    )


@dp.message_handler(IsPrivate(), text=SUPPORT_EXIT_TEXT, state="*")
async def support_exit(message: types.Message, state: FSMContext):
    # state="*": bot restart bo'lib holat yo'qolgan bo'lsa ham tugma ishlashi kerak
    await state.finish()
    kb = await build_vazifa_keyboard(message.from_user.id)
    await message.answer("✅ Rahmat! Yana savol bo'lsa — <b>📩 Savol berish</b>.", reply_markup=kb)


@dp.message_handler(IsPrivate(), state=SupportState.chatting, content_types=types.ContentTypes.ANY)
async def support_chatting(message: types.Message, state: FSMContext):
    if message.text and message.text.startswith('/'):
        await state.finish()
        raise SkipHandler()  # /start va h.k. o'z handleriga
    student = await asyncio.to_thread(_support_student, message.from_user.id)
    if not student:
        await state.finish()
        return
    await forward_to_operator(message, student, in_support_mode=True)


# ────────────────── Operator: bildirishnomaga reply → talabaga ──────────────────

def _reply_context(operator_tg_id, student_id):
    """→ (sender_user, student) yoki xato matni."""
    from django.db import close_old_connections
    from base_app.models import Student
    from base_app.staff_telegram import get_active_link
    from base_app.support import staff_can_access
    close_old_connections()
    link = get_active_link(operator_tg_id)
    if not link:
        return None, None, "Siz panelga bog'lanmagansiz."
    student = Student.objects.filter(id=student_id).first()
    if not student:
        return None, None, "Talaba topilmadi."
    if not staff_can_access(link.user, student):
        return None, None, "Bu talaba sizning guruhlaringizda emas."
    return link.user, student, None


def _store_outbound(student, sender, fields, tg_message_id, delivery, error):
    from django.db import close_old_connections
    from base_app.support import save_outbound
    close_old_connections()
    save_outbound(student, sender, fields, tg_message_id=tg_message_id, delivery=delivery, error=error)


def _is_support_reply(message: types.Message) -> bool:
    r = message.reply_to_message
    if not r or not r.from_user or r.from_user.id != bot.id:
        return False
    return bool(REPLY_TAG_RE.search(r.text or r.caption or ''))


@dp.message_handler(IsPrivate(), _is_support_reply, state="*", content_types=types.ContentTypes.ANY)
async def operator_reply(message: types.Message):
    student_id = int(REPLY_TAG_RE.search(message.reply_to_message.text or message.reply_to_message.caption).group(1))
    sender, student, error = await asyncio.to_thread(_reply_context, message.from_user.id, student_id)
    if error:
        await message.reply(f"⛔ {error}")
        return

    fields = message_fields(message)
    fields.pop('tg_message_id', None)
    delivery, err, sent_id = 'ok', '', None
    try:
        sent = await bot.copy_message(int(student.telegram_id), message.chat.id, message.message_id)
        sent_id = sent.message_id
    except (BotBlocked, UserDeactivated) as e:
        delivery, err = 'blocked', str(e)
    except (ChatNotFound, TelegramAPIError) as e:
        delivery, err = 'failed', str(e)

    await asyncio.to_thread(_store_outbound, student, sender, fields, sent_id, delivery, err)
    if delivery == 'ok':
        await message.reply(f"✅ {student.full_name} ga yuborildi.")
    elif delivery == 'blocked':
        await message.reply(f"🚫 Yuborilmadi — {student.full_name} botni bloklagan. Telefon orqali bog'laning.")
    else:
        await message.reply(f"❌ Yuborilmadi: {err[:200]}")
