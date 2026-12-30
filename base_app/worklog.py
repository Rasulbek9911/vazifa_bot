"""Xodimlar ishini (oylik uchun) WorkLog'ga yozish.

Summa yozilgan paytdagi PayRate'dan nusxalanadi — superadmin stavkani keyin
o'zgartirsa, o'tgan oylar hisobi o'zgarmaydi."""
import logging

from django.db import IntegrityError, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

# CallHistory.result → WorkLog.action. 'callback' — talaba javob berib, keyinroq
# gaplashishni so'ragan, ya'ni suhbat bo'lgan. 'other' — noaniq, haq to'lanmaydi.
CALL_RESULT_ACTION = {
    'answered': 'contact',
    'callback': 'contact',
    'not_answered': 'call_unanswered',
    'other': 'call_unanswered',
}


def current_rate(action: str) -> int:
    from .models import PayRate
    rate = PayRate.objects.filter(action=action).values_list('amount', flat=True).first()
    return rate or 0


def record_work(user, action: str, student=None, **refs):
    """WorkLog yozadi. 'contact' bir talaba bilan bir kunda faqat bir marta yoziladi
    (DB constraint) — takror chaqirilsa None qaytaradi. Xatolik asosiy amalni
    (qo'ng'iroq, xabar, to'lov) buzmasligi kerak, shuning uchun faqat log qilinadi."""
    from .models import WorkLog

    if not user or not getattr(user, 'is_authenticated', True):
        return None
    work_date = timezone.localdate()
    try:
        if action == 'contact' and student is not None:
            if WorkLog.objects.filter(user=user, student=student, work_date=work_date, action='contact').exists():
                return None
        with transaction.atomic():
            return WorkLog.objects.create(
                user=user, action=action, student=student,
                amount=current_rate(action), work_date=work_date, **refs,
            )
    except IntegrityError:
        return None  # parallel so'rov allaqachon yozgan
    except Exception:
        logger.exception("WorkLog yozishda xato: user=%s action=%s", getattr(user, 'id', None), action)
        return None


def record_call(call):
    """CallHistory yaratilgandan keyin chaqiriladi. Faqat operator tizimi yoqilgan kurs
    talabalari bo'yicha qo'ng'iroqlar haqli ish hisoblanadi — eski kurslar hisobga kirmaydi."""
    from .support import is_support_student
    if not is_support_student(call.student):
        return None
    action = CALL_RESULT_ACTION.get(call.result, 'call_unanswered')
    return record_work(call.operator, action, student=call.student, call=call)
