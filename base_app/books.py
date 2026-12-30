"""Bonus kitob: kurs narxining 50% va undan ko'pini to'lagan talabalar ro'yxati va bosqichlari.

Bosqichlar (BookBonus.stage): eligible → sent (admin) → received | not_received (operator).
Ro'yxatga tushish to'lov saqlanganda (signals.py) avtomatik; qayta-qayta tushmaydi."""
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

BOOK_PERCENT = 50


def paid_percent(plan) -> float:
    if not plan.total_amount:
        return 0.0
    return plan.paid_total() * 100 / plan.total_amount


def sync_book_bonus(plan):
    """Reja bo'yicha to'langan summa narxning BOOK_PERCENT%idan oshsa — BookBonus yaratadi.
    Faqat support_enabled kurslar. Mavjud yozuvga tegmaydi (bosqich orqaga qaytmaydi)."""
    from .models import BookBonus
    if not plan.course.support_enabled:
        return None
    # Tekin reja (total_amount == 0) — to'lovsiz ham kitob oladi; qolganlar — chegirmali narxning 50%+
    if plan.total_amount and plan.paid_total() * 100 < plan.total_amount * BOOK_PERCENT:
        return None
    obj, _ = BookBonus.objects.get_or_create(student=plan.student, course=plan.course)
    return obj


def resync_after_decrease(plan):
    """To'lov o'zgartirilgan/o'chirilgan: summa 50% dan tushib ketgan bo'lsa va kitob hali
    yuborilmagan (eligible) bo'lsa — ro'yxatdan chiqariladi. Yuborilgan bosqichga tegilmaydi."""
    from .models import BookBonus
    if not plan.total_amount or plan.paid_total() * 100 >= plan.total_amount * BOOK_PERCENT:
        return
    BookBonus.objects.filter(student=plan.student, course=plan.course, stage='eligible').delete()


def backfill_book_bonuses(course=None) -> int:
    """Mavjud to'lovlar bo'yicha ro'yxatni to'ldirish (bir martalik / qo'lda)."""
    from .models import BookBonus, PaymentPlan
    plans = PaymentPlan.objects.filter(course__support_enabled=True).select_related('course', 'student')
    if course:
        plans = plans.filter(course=course)
    created = 0
    for plan in plans:
        had = BookBonus.objects.filter(student=plan.student, course=plan.course).exists()
        if sync_book_bonus(plan) and not had:
            created += 1
    return created


def mark_sent(bonus, user, note=''):
    """Admin: kitob yuborildi. Faqat eligible yoki not_received dan (qayta yuborish)."""
    if bonus.stage not in ('eligible', 'not_received'):
        return False
    bonus.stage = 'sent'
    bonus.sent_at = timezone.now()
    bonus.sent_by = user
    bonus.sent_note = (note or '')[:255]
    bonus.confirmed_at = None
    bonus.confirmed_by = None
    bonus.confirm_note = ''
    bonus.save()
    return True


def mark_confirmed(bonus, user, received: bool, note=''):
    """Operator: talabaga qo'ng'iroq qilib so'radi — oldi / olmadi. Faqat yuborilgandan keyin."""
    if bonus.stage not in ('sent', 'received', 'not_received'):
        return False
    bonus.stage = 'received' if received else 'not_received'
    bonus.confirmed_at = timezone.now()
    bonus.confirmed_by = user
    bonus.confirm_note = (note or '')[:255]
    bonus.save()
    return True


def stage_counts(qs):
    counts = dict(qs.values_list('stage').annotate(c=Count('id')))
    return {k: counts.get(k, 0) for k, _ in qs.model.STAGE_CHOICES}
