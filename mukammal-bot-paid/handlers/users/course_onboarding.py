"""Operator tizimi yoqilgan (support_enabled) kursga qabul: adminlar guruh/kanal havolasini
O'ZLARI beradi, bot esa talabani tekshiradi.

Oqim: ism → viloyat → tuman → asosiy telefon → QO'SHIMCHA telefon → talaba kursga yoziladi
(kursning guruhiga biriktiriladi, havola AVTOMATIK berilmaydi) → bot getChatMember bilan
guruh/kanalda borligini tekshiradi va holatini ko'rsatadi; talaba "🔄 Tekshirish" ni bosib
qayta tekshira oladi. Operator holatni web panelda ko'radi va qo'ng'iroq qilib yo'naltiradi.

DIQQAT: base_app importlari faqat funksiya ichida (django.setup() dan oldin import qilinadi),
ORM faqat asyncio.to_thread ichida."""
import asyncio
import html
import logging

from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardRemove
from django.db import close_old_connections

from filters.is_private import IsPrivate
from keyboards.default.vazifa_keyboard import build_vazifa_keyboard, cancel_key
from loader import dp
from states.register_state import RegisterState

logger = logging.getLogger(__name__)

# Ko'p talaba birdan /start bosganda thread-pool va Telegram limitini to'ldirib yubormaslik uchun
_CHECK_SEM = asyncio.Semaphore(4)
_CHECK_COOLDOWN = 15  # soniya: "🔄 Tekshirish" ni tez-tez bosishdan himoya
_last_check = {}


async def _status_limited(user_id, course_id):
    async with _CHECK_SEM:
        return await asyncio.to_thread(_status_sync, user_id, course_id)


def _norm_phone(raw: str):
    import re
    digits = re.sub(r"\D", "", raw or "")
    if re.fullmatch(r"998\d{9}", digits):
        return "+" + digits
    if re.fullmatch(r"\d{9}", digits):
        return "+998" + digits
    return None


# ── Sinxron yordamchilar (to_thread ichida) ─────────────────────────────────

def _course_info(course_id):
    close_old_connections()
    from base_app.models import Course
    c = Course.objects.filter(id=course_id).first()
    if not c:
        return None
    return {'id': c.id, 'name': c.name, 'support': c.support_enabled}


def is_support_course_sync(course_id) -> bool:
    info = _course_info(course_id) if course_id else None
    return bool(info and info['support'])


def _save_student_sync(user_id, data):
    """Talabani saqlaydi, kurs guruhiga biriktiradi. → (student_id, yangi_kursga_yozildimi)"""
    close_old_connections()
    from base_app.models import Group, Student
    s, _ = Student.objects.get_or_create(
        telegram_id=str(user_id), defaults={'full_name': data.get('full_name') or ''})
    for f in ('full_name', 'viloyat', 'tuman', 'phone', 'phone2'):
        if data.get(f):
            setattr(s, f, data[f])
    first_time = s.registered_course_id != data['course_id']
    s.registered_course_id = data['course_id']
    s.save()
    # Kursda bir nechta guruh bo'lsa, talaba qaysi guruhga kirishi noma'lum — refresh_membership
    # (yoki guruhdagi chat_member hodisasi) haqiqiy guruhini aniqlab biriktiradi.
    groups = list(Group.objects.filter(course_id=data['course_id'])[:2])
    if len(groups) == 1 and not s.groups.filter(id=groups[0].id).exists():
        s.groups.add(groups[0])
    return s.id, first_time


def _status_sync(user_id, course_id):
    """Jonli tekshiruv + holat ma'lumotlari."""
    close_old_connections()
    from base_app.membership import refresh_membership
    from base_app.models import BookBonus, Course, PaymentPlan, Student
    from base_app.pricing import course_has_tiers, price_for
    s = Student.objects.get(telegram_id=str(user_id))
    course = Course.objects.get(id=course_id)
    live = refresh_membership(s, course)
    plan = PaymentPlan.objects.filter(student=s, course=course).first()
    book = BookBonus.objects.filter(student=s, course=course).first()
    return {
        'course': course.name, 'live': live,
        'paid': plan.paid_total() if plan else 0,
        'total': plan.total_amount if plan else (price_for(s, course) or 0),
        'price_pending': (not plan) and course_has_tiers(course) and not price_for(s, course),
        'deadline': plan.effective_deadline() if plan else None,
        'book': book.get_stage_display() if book else None,
        'start': course.start_date,
    }


def _notify_operators_sync(student_ids_and_lines):
    """[(student_id, qator), ...] — bir xil operatorlarga BITTA jamlangan xabar (Telegram:
    bitta chatga ~1 xabar/soniya; 100 ta talaba birdan kelsa ham bloklanmaydi)."""
    close_old_connections()
    from base_app.models import Student
    from base_app.support import notify_staff, responsible_operators
    by_user = {}
    for sid, line in student_ids_and_lines:
        s = Student.objects.filter(id=sid).first()
        if not s:
            continue
        for u in responsible_operators(s):
            by_user.setdefault(u.id, (u, []))[1].append((s.id, line))
    from django.contrib.auth.models import User
    for _, (u, items) in by_user.items():
        shown = items[:15]
        text = f"🆕 <b>Yangi talabalar: {len(items)} ta</b>\n\n" + "\n\n".join(l for _, l in shown)
        if len(items) > len(shown):
            text += f"\n\n… va yana {len(items) - len(shown)} ta"
        text += "\n\nGuruh/kanal havolasini yuboring."
        notify_staff(User.objects.filter(id=u.id), text, "/talabalar/?stage=nogroup", "👥 Ro'yxatni ochish")


_pending_notes = []
_flush_task = [None]
NOTIFY_DELAY = 60  # soniya: shu vaqt ichida kelgan yangi talabalar bitta xabarga jamlanadi


async def _flush_notes():
    await asyncio.sleep(NOTIFY_DELAY)
    items = _pending_notes[:]
    _pending_notes.clear()
    _flush_task[0] = None
    try:
        await asyncio.to_thread(_notify_operators_sync, items)
    except Exception as e:
        logger.warning(f"Operatorlarga xabar yuborilmadi: {e}")


def queue_operator_note(student_id, line):
    _pending_notes.append((student_id, line))
    if _flush_task[0] is None:
        _flush_task[0] = asyncio.create_task(_flush_notes())


def _fmt(n):
    return f"{int(n):,}".replace(",", " ")


def _status_text(st) -> str:
    live = st['live']
    g, c = live.get('in_group'), live.get('in_channel')

    def mark(v):
        return "✅ a'zo" if v else ("❌ qo'shilmagan" if v is False else "❔ aniqlanmadi")

    lines = [f"📚 <b>{html.escape(st['course'])}</b>\n"]
    if live.get('has_group'):
        lines.append(f"👥 Guruh: {mark(g)}")
    if live.get('has_channel'):
        lines.append(f"📢 Kanal: {mark(c)}")
    if st.get('price_pending'):
        lines.append("💰 Narx: operator sizga mos narx toifasini belgilaydi")
    elif st['total']:
        lines.append(f"💰 To'lov: {_fmt(st['paid'])} / {_fmt(st['total'])} so'm")
    if st['deadline']:
        lines.append(f"📅 Muddat: {st['deadline'].strftime('%d.%m.%Y')} gacha")
    if st['start']:
        lines.append(f"🚀 Kurs boshlanishi: {st['start'].strftime('%d.%m.%Y')}")
    if st['book']:
        lines.append(f"📖 Bonus kitob: {st['book']}")
    if live.get('multi_groups'):
        lines.append("⚠️ Siz bir nechta guruhdasiz: " + ", ".join(html.escape(n) for n in live['multi_groups'])
                     + ". Faqat bittasida qolishingiz kerak — operator bilan bog'laning.")
    if live.get('multi_channels'):
        lines.append("⚠️ Siz bir nechta kanaldasiz: " + ", ".join(html.escape(n) for n in live['multi_channels'])
                     + ". Faqat bittasida qolishingiz kerak — ortiqchasidan chiqing.")
    done = (g or not live.get('has_group')) and (c or not live.get('has_channel'))
    if done:
        lines.append("\n🎉 Hammasi joyida — guruh va kanalga qo'shilgansiz.")
    else:
        lines.append(
            "\nℹ️ Guruh/kanal havolasini <b>admin yoki operator</b> sizga yuboradi. "
            "Havola orqali qo'shilgach, <b>🔄 Tekshirish</b> tugmasini bosing.")
    return "\n".join(lines)


def _status_kb(course_id):
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("🔄 Tekshirish", callback_data=f"onb_check_{course_id}"))
    return kb


# ── Oqim ────────────────────────────────────────────────────────────────────

async def ask_phone2(target, state: FSMContext):
    await target.answer(
        "📞 <b>Qo'shimcha telefon raqamingizni kiriting</b> (ota-onangiz yoki yaqiningiz raqami ham bo'ladi).\n"
        "Asosiy raqamingiz o'chiq bo'lsa, biz shu raqamga qo'ng'iroq qilamiz.\n\n"
        "<i>Format: +998XXXXXXXXX</i>",
        parse_mode="HTML", reply_markup=cancel_key,
    )
    await RegisterState.phone2.set()


@dp.message_handler(IsPrivate(), state=RegisterState.phone2)
async def step_phone2(message: types.Message, state: FSMContext):
    if message.text == "❌ Bekor qilish":
        await state.finish()
        await message.answer("❌ Bekor qilindi.", reply_markup=ReplyKeyboardRemove())
        return
    phone2 = _norm_phone(message.text or "")
    if not phone2:
        await message.answer("❌ Noto'g'ri format. Iltimos, +998XXXXXXXXX ko'rinishida kiriting:")
        return
    data = await state.get_data()
    main = _norm_phone(data.get('phone') or '')
    if not main:
        def _main():
            close_old_connections()
            from base_app.models import Student
            return Student.objects.filter(telegram_id=str(message.from_user.id)).values_list('phone', flat=True).first()
        main = _norm_phone(await asyncio.to_thread(_main) or '')
    if main and main == phone2:
        await message.answer("❌ Qo'shimcha raqam asosiy raqamdan farqli bo'lishi kerak. Boshqa raqam kiriting:")
        return
    await state.update_data(phone2=phone2)
    await finish_onboarding(message, state)


async def finish_onboarding(message: types.Message, state: FSMContext):
    data = await state.get_data()
    user_id = message.from_user.id
    course_id = data.get('course_id')
    await state.finish()

    from handlers.users.user_registration import _is_registration_open, REGISTRATION_CLOSED_TEXT
    if not await _is_registration_open(course_id):
        await message.answer(REGISTRATION_CLOSED_TEXT, reply_markup=ReplyKeyboardRemove())
        return

    student_id, first_time = await asyncio.to_thread(_save_student_sync, user_id, data)
    await message.answer("✅ <b>Ro'yxatdan o'tdingiz!</b>", parse_mode="HTML",
                         reply_markup=await build_vazifa_keyboard(user_id))
    await show_status(message, user_id, course_id)

    if first_time:
        queue_operator_note(student_id, f"👤 {html.escape(data.get('full_name') or '')}\n"
                                        f"📞 {html.escape(data.get('phone') or '—')} · {html.escape(data.get('phone2') or '—')}")


async def show_status(message: types.Message, user_id, course_id):
    try:
        st = await _status_limited(user_id, course_id)
    except Exception as e:
        logger.error(f"onboarding status xatosi: {e}", exc_info=True)
        await message.answer("⚠️ Holatni tekshirib bo'lmadi, birozdan keyin qayta urinib ko'ring.")
        return
    await message.answer(_status_text(st), parse_mode="HTML", reply_markup=_status_kb(course_id))


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("onb_check_"), state="*")
async def onboarding_check(callback: types.CallbackQuery, state: FSMContext):
    import time as _t
    now = _t.monotonic()
    if now - _last_check.get(callback.from_user.id, 0) < _CHECK_COOLDOWN:
        await callback.answer("⏳ Biroz kuting, yaqinda tekshirilgan.", show_alert=False)
        return
    _last_check[callback.from_user.id] = now
    if len(_last_check) > 5000:
        _last_check.clear()
    await callback.answer("Tekshirilmoqda...")
    try:
        course_id = int(callback.data.split("_")[-1])
        st = await _status_limited(callback.from_user.id, course_id)
    except Exception as e:
        logger.error(f"onboarding check xatosi: {e}", exc_info=True)
        return
    try:
        await callback.message.edit_text(_status_text(st), parse_mode="HTML", reply_markup=_status_kb(course_id))
    except Exception:
        pass  # matn o'zgarmagan ("message is not modified")


async def route_existing_student(message: types.Message, state: FSMContext, student: dict) -> bool:
    """cmd_start / yangi kursga yozilish uchun: talaba support kursda bo'lsa — qo'shimcha raqam
    yo'q bo'lsa so'raydi, aks holda holat ko'rsatadi. → True bo'lsa chaqiruvchi to'xtaydi."""
    course_id = student.get('registered_course_id')
    if not course_id or not await asyncio.to_thread(is_support_course_sync, course_id):
        return False

    def _active():
        close_old_connections()
        from base_app.models import Course
        return Course.objects.filter(id=course_id, is_active=True).exists()

    if not await asyncio.to_thread(_active):
        return False
    if not student.get('phone2'):
        await state.update_data(course_id=course_id, full_name=student['full_name'], is_existing=True,
                                phone=student.get('phone'))
        await message.answer(f"👋 Xush kelibsiz, {html.escape(student['full_name'])}!", parse_mode="HTML")
        await ask_phone2(message, state)
        return True
    await message.answer(f"👋 Xush kelibsiz, {html.escape(student['full_name'])}!", parse_mode="HTML",
                         reply_markup=await build_vazifa_keyboard(message.from_user.id))
    await show_status(message, message.from_user.id, course_id)
    return True


async def finish_onboarding_existing(message: types.Message, user_id, course_id):
    """Eski talaba ma'lumotlari to'liq (ikkala telefon ham bor) — faqat kursga yozish va holatni ko'rsatish."""
    def _load():
        close_old_connections()
        from base_app.models import Student
        s = Student.objects.get(telegram_id=str(user_id))
        return {'full_name': s.full_name, 'course_id': course_id}

    data = await asyncio.to_thread(_load)
    student_id, first_time = await asyncio.to_thread(_save_student_sync, user_id, data)
    await message.answer("✅ <b>Yangi kursga yozildingiz!</b>", parse_mode="HTML",
                         reply_markup=await build_vazifa_keyboard(user_id))
    await show_status(message, user_id, course_id)
    if first_time:
        queue_operator_note(student_id, f"👤 {html.escape(data['full_name'])} (eski talaba)")
