"""'💰 Balans' bo'limi — bot orqali (Payme/Click) kurs to'lovi.

Narx/chegirma admin panelda (PaymentPlan) belgilanadi, student esa bu yerda
istagan summani (yoki to'liq qoldiqni) kiritib, Payme/Click orqali to'laydi.
To'lov tasdiqlanishi (webhook) book_shop/payme_views.py va click_views.py dagi
kurs-filiali orqali keladi — bu yerda faqat checkout havolasi yaratiladi.
"""
from urllib.parse import quote

from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters import Text
from asgiref.sync import sync_to_async

from data.config import ADMIN_USERNAME
from loader import dp, bot
from states.payment_state import PaymentState
from filters.is_private import IsPrivate
from keyboards.inline.payment_keyboard import (
    course_choice_keyboard, full_remaining_keyboard, provider_keyboard,
)

SITE_BASE_URL = "https://vazifa.matematikapro.uz"
MIN_BOT_PAYMENT = 50_000  # Click/Payme orqali erkin summa kiritishda minimal chek (oxirgi qoldiqni to'lashda qo'llanilmaydi)

_bot_username_cache = None


async def _get_return_url() -> str:
    global _bot_username_cache
    if _bot_username_cache is None:
        me = await bot.get_me()
        _bot_username_cache = me.username
    return f"https://t.me/{_bot_username_cache}"


@sync_to_async
def _get_student(telegram_id):
    from base_app.models import Student
    try:
        return Student.objects.get(telegram_id=str(telegram_id))
    except Student.DoesNotExist:
        return None


@sync_to_async
def _bot_payment_courses(student):
    from base_app.models import Course
    return list(
        Course.objects.filter(
            is_active=True, payment_mode='bot', groups__enrolled_students=student
        ).distinct()
    )


@sync_to_async
def _get_plan(student, course):
    from base_app.models import PaymentPlan
    plan = PaymentPlan.objects.filter(student=student, course=course).first()
    if not plan:
        # Narx toifali kursda (oldingi kurs / vebinar / yangi) toifani admin/operator belgilaydi —
        # belgilanmaguncha reja yaratilmaydi (talaba noto'g'ri narxda to'lamasligi uchun)
        from base_app.pricing import price_for
        price = price_for(student, course)
        if price:
            plan, _ = PaymentPlan.objects.get_or_create(
                student=student, course=course, defaults={'total_amount': price}
            )
    return plan


@sync_to_async
def _create_intent(plan, amount):
    from base_app.models import PaymentIntent
    return PaymentIntent.objects.create(plan=plan, amount=amount)


def _balance_view(plan):
    """Sinxron (DB so'raydigan) hisoblash — async handlerdan sync_to_async orqali
    chaqirilishi shart, chunki plan.remaining()/paid_total() ORM so'rov qiladi."""
    remaining = plan.remaining()
    deadline = plan.effective_deadline()
    deadline_str = deadline.strftime('%d.%m.%Y') if deadline else "—"
    text = (
        f"💰 <b>Balans — {plan.course.name}</b>\n\n"
        f"Jami narx: <b>{plan.total_amount:,} so'm</b>\n"
        f"To'langan: <b>{plan.paid_total():,} so'm</b>\n"
        f"Qoldiq: <b>{remaining:,} so'm</b>\n\n"
        f"📅 Muddat: <b>{deadline_str}</b>"
    )
    if remaining <= 0:
        text += "\n\n✅ To'liq to'langan!"
    return text, remaining


async def _show_balance(target, state: FSMContext, course):
    student = await _get_student(target.from_user.id)
    if not student:
        return

    send = target.message.answer if isinstance(target, types.CallbackQuery) else target.answer

    plan = await _get_plan(student, course)
    if not plan:
        await send(
            f"ℹ️ Sizga hali <b>{course.name}</b> kursi uchun to'lov rejasi belgilanmagan.\n"
            f"Admin bilan bog'laning: @{ADMIN_USERNAME}",
            parse_mode="HTML",
        )
        await state.finish()
        return

    text, remaining = await sync_to_async(_balance_view)(plan)
    await send(text, parse_mode="HTML")

    if remaining <= 0:
        await state.finish()
        return

    await state.update_data(plan_id=plan.id, course_id=course.id)
    min_amount = min(MIN_BOT_PAYMENT, remaining)
    await send(
        f"To'lov miqdorini tanlang yoki o'zingiz yozing.\n"
        f"<i>{min_amount:,} so'm dan {remaining:,} so'm gacha</i>",
        parse_mode="HTML", reply_markup=full_remaining_keyboard(remaining),
    )
    await PaymentState.amount.set()


@sync_to_async
def _open_streams():
    """Sotib olish mumkin bo'lgan oqimlar (sub-kurslar): faol kurs, bot-to'lov, qabul ochiq, tugamagan."""
    from datetime import date
    from base_app.models import CourseStream
    out = []
    for st in CourseStream.objects.filter(
        is_active=True, registration_open=True, course__is_active=True, course__payment_mode='bot'
    ).select_related('course'):
        end = st.effective_end_date
        if end and end < date.today():
            continue
        out.append((st.id, st.name, st.price, st.start_date))
    return out


@sync_to_async
def _buy_stream(telegram_id, stream_id):
    """Talabaga oqim bo'yicha reja yaratadi va oqim guruhiga biriktiradi.
    → (status, course_id|None, matn): status 'ok' | 'other' | 'error'."""
    from django.db import close_old_connections, transaction
    from django.db.models import Count
    from base_app.models import CourseStream, PaymentPlan, Student
    close_old_connections()
    student = Student.objects.filter(telegram_id=str(telegram_id)).first()
    stream = CourseStream.objects.select_related('course').filter(id=stream_id, is_active=True).first()
    if not student or not stream:
        return 'error', None, "Oqim yoki talaba topilmadi."
    with transaction.atomic():
        plan = PaymentPlan.objects.filter(student=student, course=stream.course).first()
        if plan and plan.stream_id != stream.id:
            other = plan.stream.name if plan.stream_id else "asosiy guruh"
            return 'other', None, (f"Siz bu kursda allaqachon <b>{other}</b> bo'yicha yozilgansiz. "
                                   f"Oqimni almashtirish uchun admin bilan bog'laning.")
        if not plan:
            PaymentPlan.objects.create(student=student, course=stream.course, stream=stream,
                                       total_amount=stream.price, note=f"Oqim: {stream.name}")
        if not student.groups.filter(stream=stream).exists():
            group = (stream.groups.annotate(n=Count('enrolled_students')).order_by('n', 'id').first())
            if group:
                group.enrolled_students.add(student)
    return 'ok', stream.course_id, ''


@dp.message_handler(IsPrivate(), Text(equals='🛒 Kurs sotib olish'), state='*')
async def cmd_buy_course(message: types.Message, state: FSMContext):
    await state.finish()
    student = await _get_student(message.from_user.id)
    if not student:
        await message.answer("⚠️ Avval ro'yxatdan o'ting: /start")
        return
    streams = await _open_streams()
    if not streams:
        await message.answer("ℹ️ Hozircha sotib olish uchun ochiq kurs yo'q.")
        return
    kb = types.InlineKeyboardMarkup(row_width=1)
    for sid, name, price, start in streams:
        kb.add(types.InlineKeyboardButton(
            text=f"{name} — {price:,} so'm ({start:%d.%m.%Y} dan)", callback_data=f"buy_stream:{sid}"))
    await message.answer("🛒 <b>Qaysi kursni sotib olmoqchisiz?</b>", parse_mode="HTML", reply_markup=kb)


@dp.callback_query_handler(lambda c: c.data.startswith("buy_stream:"), state='*')
async def step_buy_stream(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    status, course_id, msg = await _buy_stream(callback.from_user.id, int(callback.data.split(":")[1]))
    if status != 'ok':
        await callback.message.answer(f"⚠️ {msg}", parse_mode="HTML")
        return

    @sync_to_async
    def _get_course(cid):
        from base_app.models import Course
        return Course.objects.get(id=cid)

    await state.finish()
    await _show_balance(callback, state, await _get_course(course_id))


@dp.message_handler(IsPrivate(), Text(equals='💰 Balans'), state='*')
async def cmd_balance(message: types.Message, state: FSMContext):
    await state.finish()
    student = await _get_student(message.from_user.id)
    if not student:
        await message.answer("⚠️ Avval ro'yxatdan o'ting: /start")
        return

    courses = await _bot_payment_courses(student)
    if not courses:
        await message.answer("ℹ️ Sizda hozircha bot orqali to'lov qilinadigan kurs yo'q.")
        return

    if len(courses) == 1:
        await _show_balance(message, state, courses[0])
        return

    await message.answer("📚 <b>Qaysi kurs bo'yicha balansni ko'rmoqchisiz?</b>", parse_mode="HTML",
                          reply_markup=course_choice_keyboard(courses))
    await PaymentState.choosing_course.set()


@dp.callback_query_handler(lambda c: c.data.startswith("balpay_course:"), state=PaymentState.choosing_course)
async def step_choose_course(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()

    @sync_to_async
    def _get_course(course_id):
        from base_app.models import Course
        return Course.objects.get(id=course_id)

    course_id = int(callback.data.split(":")[1])
    course = await _get_course(course_id)
    await _show_balance(callback, state, course)


@dp.callback_query_handler(lambda c: c.data.startswith("balpay_pct:"), state=PaymentState.amount)
async def step_pay_percent(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    pct = int(callback.data.split(":")[1])
    data = await state.get_data()

    plan = await _get_plan_by_id(data['plan_id'])
    if not plan:
        await callback.message.answer("⚠️ Xatolik yuz berdi, qaytadan /start bosing.")
        await state.finish()
        return

    remaining = await sync_to_async(plan.remaining)()
    if remaining <= 0:
        await callback.message.answer("✅ To'liq to'langan!")
        await state.finish()
        return
    if pct >= 100:
        amount = remaining
    else:
        amount = int(round(remaining * pct / 100 / 1000.0)) * 1000  # 1000 so'mgacha yaxlitlash
        amount = max(min(amount, remaining), min(MIN_BOT_PAYMENT, remaining))
    await _send_payment_links(callback.message, state, plan, amount)


@dp.callback_query_handler(lambda c: c.data == "balpay_full", state=PaymentState.amount)
async def step_pay_full(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    data = await state.get_data()

    plan = await _get_plan_by_id(data['plan_id'])
    if not plan:
        await callback.message.answer("⚠️ Xatolik yuz berdi, qaytadan /start bosing.")
        await state.finish()
        return

    remaining = await sync_to_async(plan.remaining)()
    await _send_payment_links(callback.message, state, plan, remaining)


@dp.callback_query_handler(lambda c: c.data == "balpay_custom", state=PaymentState.amount)
async def step_pay_custom(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    data = await state.get_data()
    plan = await _get_plan_by_id(data['plan_id'])
    if not plan:
        await callback.message.answer("⚠️ Xatolik yuz berdi, qaytadan /start bosing.")
        await state.finish()
        return
    remaining = await sync_to_async(plan.remaining)()
    await callback.message.answer(
        f"✏️ Necha so'm to'lamoqchisiz?\n"
        f"<i>{min(MIN_BOT_PAYMENT, remaining):,} so'm dan {remaining:,} so'm gacha</i>",
        parse_mode="HTML",
    )
    # Holat PaymentState.amount'da qoladi — endi matn handler kutiladi


@sync_to_async
def _get_plan_by_id(plan_id):
    from base_app.models import PaymentPlan
    return PaymentPlan.objects.select_related('student', 'course').filter(id=plan_id).first()


@dp.message_handler(IsPrivate(), state=PaymentState.amount)
async def step_amount_text(message: types.Message, state: FSMContext):
    raw = message.text.strip().replace(" ", "").replace(",", "")
    if not raw.isdigit():
        await message.answer("❌ Iltimos, faqat son kiriting (masalan: 70000):")
        return

    amount = int(raw)
    data = await state.get_data()
    plan = await _get_plan_by_id(data['plan_id'])
    if not plan:
        await message.answer("⚠️ Xatolik yuz berdi, qaytadan /start bosing.")
        await state.finish()
        return

    remaining = await sync_to_async(plan.remaining)()
    if amount <= 0:
        await message.answer("❌ Summa 0 dan katta bo'lishi kerak:")
        return
    if amount > remaining:
        await message.answer(f"❌ Qoldiqdan (<b>{remaining:,} so'm</b>) ko'p kiritdingiz. Qaytadan kiriting:", parse_mode="HTML")
        return
    if amount < MIN_BOT_PAYMENT and amount != remaining:
        await message.answer(
            f"❌ Minimal to'lov summasi <b>{MIN_BOT_PAYMENT:,} so'm</b> "
            f"(agar oxirgi qoldiqni to'lasangiz, undan kam bo'lishi mumkin). Qaytadan kiriting:",
            parse_mode="HTML",
        )
        return

    await _send_payment_links(message, state, plan, amount)


async def _send_payment_links(target, state: FSMContext, plan, amount: int):
    intent = await _create_intent(plan, amount)
    return_url = await _get_return_url()

    payme_url = f"{SITE_BASE_URL}/kurs-pay/{intent.id}/?return={quote(return_url, safe='')}"
    click_url = f"{SITE_BASE_URL}/kurs-pay-click/{intent.id}/?return={quote(return_url, safe='')}"

    send = target.answer
    await send(
        f"💳 To'lov summasi: <b>{amount:,} so'm</b>\n\nTo'lovni amalga oshirish uchun quyidagi tugmani bosing:",
        parse_mode="HTML",
    )
    await send("👇", reply_markup=provider_keyboard(payme_url, click_url))
    await state.finish()
