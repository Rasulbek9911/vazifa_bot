"""Imtiyozli muddat: to'lamagan talabaga admin/operator «shu sanagacha to'lang» deb muddat beradi.

Muddat PaymentPlan.extended_until ga yoziladi (reja bo'lmasa kurs narxi bilan yaratiladi). Shundan keyin
mavjud avtomatik nazorat (bot, scheduled_tasks) o'zi ishlaydi: muddatga 3 va 1 kun qolganda ogohlantiradi,
tugagach guruh/kanaldan chiqaradi va xabar yuboradi. To'lasa — muddat uzayadi va qayta qo'shiladi.
Imtiyozli muddatdagi talaba statistikada AKTIV emas, «to'lamagan» (⏳ imtiyozli muddatda) hisoblanadi."""
from datetime import timedelta

from django.db.models import Sum
from django.utils import timezone

MAX_DAYS = 60


def grant_grace(student, course, days, user, outbox=None):
    """→ (True, sana) yoki (False, xato matni). outbox (ro'yxat) berilsa — xabar darrov yuborilmaydi,
    (telegram_id, matn) shu ro'yxatga qo'shiladi (ommaviy berishda keyin fon oqimida yuboriladi)."""
    from .bot_utils import notify_student, reactivate_course_membership
    from .models import PaymentPlan
    from .pricing import price_for

    try:
        days = int(days)
    except (TypeError, ValueError):
        return False, "Kun soni noto'g'ri."
    if not 1 <= days <= MAX_DAYS:
        return False, f"Kun soni 1 dan {MAX_DAYS} gacha bo'lishi kerak."
    if course.payment_mode != 'bot':
        return False, "Imtiyozli muddat faqat avtomatik nazorat (bot) kurslarida ishlaydi."

    plan = PaymentPlan.objects.filter(student=student, course=course).first()
    if plan is None:
        price = price_for(student, course)
        if price is None:
            price = course.default_price
        if not price:
            return False, "Avval narx toifasini belgilang (kursda narx aniqlanmadi)."
        plan = PaymentPlan.objects.create(student=student, course=course, total_amount=price, created_by=user)
    paid = plan.payments.aggregate(s=Sum('amount'))['s'] or 0
    if plan.total_amount == 0:
        return False, "Talaba tekin toifada — muddat kerak emas."
    if paid >= plan.total_amount:
        return False, "Talaba to'liq to'lagan."

    until = timezone.localdate() + timedelta(days=days)
    plan.extended_until = until
    plan.save(update_fields=['extended_until', 'updated_at'])

    links = reactivate_course_membership(plan)   # chiqarilgan bo'lsa tiklaydi, guruhda bo'lmasa havola beradi
    text = (f"⏳ {course.name} kursi uchun sizga <b>{until:%d.%m.%Y}</b> gacha imtiyozli muddat berildi.\n"
            f"Shu sanagacha 💳 To'lovlarim bo'limidan to'lovni amalga oshiring, aks holda guruh va kanaldan chiqarilasiz.")
    if links:
        text += "\n\n" + "\n".join(links)
    if outbox is not None:
        outbox.append((student.telegram_id, text))
    else:
        notify_student(student.telegram_id, text)
    return True, until
