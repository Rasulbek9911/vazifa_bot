"""Qo'lda (naqd/plastik) to'lov biriktirish — /payments/ sahifasi (superadmin) va
talaba profili (operatorlar) bitta mantiqdan foydalanadi."""
from django.db import transaction

from .bot_utils import notify_student, reactivate_course_membership


def attach_manual_payment(plan, amount: int, paid_at, note: str, user, method: str = 'manual'):
    """To'lov yozadi, muddatni uzaytiradi, kerak bo'lsa a'zolikni tiklab talabaga
    invite link yuboradi. → Payment."""
    from .models import Payment

    with transaction.atomic():
        payment = Payment.objects.create(
            plan=plan, amount=amount, paid_at=paid_at,
            note=note, entered_by=user, method=method,
        )
        plan.extend_access(amount)

    links = reactivate_course_membership(plan)
    if links:
        deadline = plan.effective_deadline()
        deadline_str = deadline.strftime('%d.%m.%Y') if deadline else '—'
        notify_student(
            plan.student.telegram_id,
            f"✅ {plan.course.name} kursi uchun <b>{amount:,} so'm</b> to'lov qabul qilindi.\n"
            f"📅 Muddat: <b>{deadline_str}</b> gacha\n\n"
            f"✅ Guruh/kanalga qaytadan qo'shilishingiz mumkin:\n" + "\n".join(links),
        )
    return payment


OVERPAY_MSG = "Ortiqcha to'lov: qoldiq {rem:,} so'm, siz {amount:,} so'm kiritdingiz."
EDITABLE_METHODS = ('manual', 'card')


def remaining_for(plan, exclude_payment_id=None) -> int:
    paid = sum(p.amount for p in plan.payments.all() if p.id != exclude_payment_id)
    return max(0, plan.total_amount - paid)


def overpay_error(plan, amount, exclude_payment_id=None):
    """Summa qoldiqdan oshsa — xabar matni, aks holda None."""
    rem = remaining_for(plan, exclude_payment_id)
    if amount > rem:
        return OVERPAY_MSG.format(rem=rem, amount=amount)
    return None


def _shift_access(plan, old_amount: int, new_amount: int):
    """To'lov summasi o'zgarganda access_until'ni kunlarga mos suradi."""
    from datetime import timedelta
    delta = plan.days_for_amount(new_amount) - plan.days_for_amount(old_amount)
    if delta and plan.access_until:
        plan.access_until = plan.access_until + timedelta(days=delta)
        plan.save(update_fields=['access_until', 'updated_at'])


def _log(user, payment, action, new_amount=None, details=''):
    from .models import PaymentLog
    PaymentLog.objects.create(
        student=payment.plan.student, plan=payment.plan, payment_id=payment.id, action=action,
        old_amount=payment.amount, new_amount=new_amount, details=details[:1000], by=user,
    )


def update_payment(payment, user, amount: int, paid_at, method: str, note: str, force=False):
    """To'lovni o'zgartiradi (faqat qo'lda/plastik). ValueError — foydalanuvchiga xabar."""
    from .books import resync_after_decrease
    if payment.method not in EDITABLE_METHODS:
        raise ValueError("Bot orqali (Payme/Click) kelgan to'lovni o'zgartirib bo'lmaydi.")
    if amount <= 0:
        raise ValueError("Summa 0 dan katta bo'lishi kerak.")
    err = overpay_error(payment.plan, amount, exclude_payment_id=payment.id)
    if err and not force:
        e = ValueError(err)
        e.overpay = True
        raise e
    plan = payment.plan
    with transaction.atomic():
        _log(user, payment, 'edit', new_amount=amount,
             details=f"{payment.amount} → {amount}; sana {payment.paid_at} → {paid_at}; "
                     f"usul {payment.method} → {method}; izoh: {payment.note!r} → {note!r}")
        old = payment.amount
        payment.amount, payment.paid_at, payment.method, payment.note = amount, paid_at, method, note
        payment.save()
        _shift_access(plan, old, amount)
        resync_after_decrease(plan)
    return payment


def delete_payment(payment, user):
    """To'lovni o'chiradi: muddat qaytariladi, tarixga yoziladi, shu to'lov uchun yozilgan
    ish haqi rad etiladi, kitob ro'yxati qayta tekshiriladi."""
    from .books import resync_after_decrease
    from .models import WorkLog
    plan = payment.plan
    with transaction.atomic():
        _log(user, payment, 'delete',
             details=f"{payment.amount} so'm, {payment.paid_at}, {payment.method}, izoh: {payment.note!r}")
        WorkLog.objects.filter(payment=payment, action='payment_attached').update(
            rejected=True, flagged=True, flag_reason="To'lov o'chirildi")
        amount = payment.amount
        payment.delete()
        _shift_access(plan, amount, 0)
        resync_after_decrease(plan)
