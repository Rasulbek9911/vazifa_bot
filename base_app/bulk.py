"""Ommaviy xabar: matnni talabaga moslashtirish (placeholder) va yuborishni fon jarayonida boshlash."""
import subprocess
import sys
from datetime import timedelta

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone

PLACEHOLDERS = [
    ('{ism}', "Ismi (F.I.Sh dagi 2-so'z)"),
    ('{fio}', "To'liq F.I.Sh"),
    ('{sana}', "Kirish muddati tugash sanasi"),
    ('{qoldiq}', "To'lanmagan qoldiq (so'm)"),
    ('{guruh}', "Guruhi"),
]
MAX_LEN = 4000


def plans_for(course, student_ids):
    """{student_id: (reja, to'langan)} — {sana}/{qoldiq} uchun."""
    from .models import PaymentPlan
    if not course:
        return {}
    qs = PaymentPlan.objects.filter(course=course, student_id__in=student_ids).annotate(paid=Sum('payments__amount'))
    return {p.student_id: (p, p.paid or 0) for p in qs}


def render_text(text, student, course=None, plan_info=None, group_name=''):
    """Faqat ma'lum {kalit}lar almashtiriladi (boshqa jingalak qavslar o'z holicha qoladi)."""
    parts = (student.full_name or '').split()
    plan, paid = plan_info if plan_info else (None, 0)
    deadline = plan.effective_deadline() if plan else None
    values = {
        '{ism}': parts[1] if len(parts) >= 2 else (parts[0] if parts else ''),
        '{fio}': student.full_name or '',
        '{sana}': deadline.strftime('%d.%m.%Y') if deadline else '—',
        '{qoldiq}': f"{max(0, plan.total_amount - paid):,}".replace(',', ' ') if plan else '—',
        '{guruh}': group_name,
    }
    for key, val in values.items():
        text = text.replace(key, val)
    return text


def start_job(user, title, text, student_ids, course=None, audience='', ref_id=None):
    """BulkMessage yaratib, `manage.py send_bulk` ni alohida jarayonda ishga tushiradi.
    → (job, None) yoki (None, xato). Bir xil matn 5 daqiqa ichida ikki marta ketmaydi."""
    from .models import BulkMessage
    if not text.strip() or len(text) > MAX_LEN:
        return None, f"Xabar matni bo'sh yoki {MAX_LEN} belgidan uzun."
    if not student_ids:
        return None, "Yuboriladigan talaba yo'q."
    if BulkMessage.objects.filter(text=text, created_at__gte=timezone.now() - timedelta(minutes=5)).exists():
        return None, "Aynan shu matn 5 daqiqa ichida yuborilgan."
    job = BulkMessage.objects.create(
        created_by=user, title=title[:255], text=text, course=course,
        student_ids=list(student_ids), total=len(student_ids), audience=audience, ref_id=ref_id)
    log = open(settings.BASE_DIR / 'bulk_send.log', 'a')
    subprocess.Popen(
        [sys.prefix + '/bin/python', str(settings.BASE_DIR / 'manage.py'), 'send_bulk', str(job.id)],
        stdout=log, stderr=log, start_new_session=True)
    log.close()
    return job, None


def admin_telegram_ids():
    """Sinov xabari oladigan adminlar: .env dagi ADMINS + panelga bog'langan superadminlar."""
    from pathlib import Path
    from django.contrib.auth.models import User
    from dotenv import dotenv_values
    ids = {x.strip() for x in (dotenv_values(Path(settings.BASE_DIR) / 'mukammal-bot-paid' / '.env').get('ADMINS') or '').split(',')}
    ids |= {str(t) for t in User.objects.filter(is_superuser=True, is_active=True, staff_telegram__isnull=False)
            .values_list('staff_telegram__telegram_id', flat=True)}
    return sorted(i for i in ids if i.isdigit())


def send_test(text, sample_student, course):
    """Matnni namuna talaba ma'lumotlari bilan to'ldirib, adminlarga yuboradi → (yuborildi, jami)."""
    from .bot_utils import _call_telegram_api
    plan = plans_for(course, [sample_student.id]).get(sample_student.id) if sample_student else None
    g = sample_student.groups.filter(course=course).first() if sample_student else None
    body = render_text(text, sample_student, course, plan, g.name if g else '') if sample_student else text
    msg = "🧪 SINOV (faqat adminlarga)\n\n" + body
    ids = admin_telegram_ids()
    ok = sum(1 for tid in ids if _call_telegram_api('sendMessage', {'chat_id': tid, 'text': msg[:4096]}).get('ok'))
    return ok, len(ids)


PAY_AUDIENCES = {'under50', 'over50', 'unpaid', 'partial', 'debt', 'full', 'expiring', 'removed'}


def effect(job):
    """Xabar yuborilgandan keyingi o'zgarish: qabul qiluvchilardan kimlar vazifa topshirdi / to'lov qildi / davomatdan o'tdi."""
    from django.db.models import Sum
    from .models import Attendance, Payment, Task, Topic
    ids, since = job.student_ids, job.created_at
    kind, ref = job.audience, job.ref_id
    if not kind and job.title.startswith('Vazifa bajarmaganlar · '):  # eski yozuvlar
        t = Topic.objects.filter(title=job.title.split(' · ', 1)[1]).first()
        kind, ref = ('missing', t.id) if t else ('', None)
    show = {'missing': ['task'], 'absent': ['att']}.get(kind) or (['pay'] if kind in PAY_AUDIENCES else ['task', 'pay', 'att'])
    out = []
    if 'task' in show:
        q = Task.objects.filter(student_id__in=ids, submitted_at__gte=since)
        if kind == 'missing' and ref:
            q = q.filter(topic_id=ref)
        out.append(('📝 vazifa topshirdi', q.values('student').distinct().count(), None))
    if 'pay' in show:
        q = Payment.objects.filter(plan__student_id__in=ids, paid_at__gte=timezone.localtime(since).date())
        out.append(("💰 to'lov qildi", q.values('plan__student').distinct().count(), q.aggregate(s=Sum('amount'))['s'] or 0))
    if 'att' in show:
        q = Attendance.objects.filter(student_id__in=ids, marked_at__gte=since)
        out.append(("✅ davomatdan o'tdi", q.values('student').distinct().count(), None))
    return out
