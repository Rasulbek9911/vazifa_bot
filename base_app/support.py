"""Talaba ↔ xodim yozishmasi: kiruvchi xabarni kimga yo'naltirish va xodimni ogohlantirish.

Django (web) va bot jarayoni ikkalasi ishlatadi — Bot API chaqiruvlari bot_utils orqali
(sinxron HTTP), shuning uchun botdan asyncio.to_thread ichida chaqiriladi."""
import html
import logging

from django.contrib.auth.models import User
from django.db.models import Q

from .bot_utils import _call_telegram_api

logger = logging.getLogger(__name__)

PANEL_BASE = "https://vazifa.matematikapro.uz"


def support_students(qs=None):
    """Operator tizimi yoqilgan kurs talabalari (guruhi yoki ro'yxatdan o'tgan kursi bo'yicha)."""
    from django.db.models import Q
    from .models import Student
    qs = qs if qs is not None else Student.objects.all()
    return qs.filter(
        Q(groups__course__support_enabled=True) | Q(registered_course__support_enabled=True)
    ).distinct()


def is_support_student(student) -> bool:
    from .models import Student
    return support_students(Student.objects.filter(pk=student.pk)).exists()


def unassigned_q():
    """Support kursga yozilgan, lekin hali birorta support guruhiga kirmagan (yangi) talabalar —
    ularga hamma operator havola bera oladi (guruh aniqlangach o'z operatoriga o'tadi)."""
    from django.db.models import Exists, OuterRef
    from .models import Group
    return Q(registered_course__support_enabled=True) & ~Exists(
        Group.objects.filter(course__support_enabled=True, enrolled_students=OuterRef('pk')))


def responsible_operators(student):
    """Talaba guruhlariga biriktirilgan faol operatorlar. Hech kim bo'lmasa — superadminlar."""
    group_ids = list(student.groups.filter(course__support_enabled=True).values_list('id', flat=True))
    if not group_ids:
        return User.objects.filter(is_active=True).filter(
            Q(is_superuser=True) | Q(operator_profile__assigned_groups__course__support_enabled=True)).distinct()
    ops = User.objects.none()
    if group_ids:
        ops = User.objects.filter(
            is_active=True, operator_profile__assigned_groups__id__in=group_ids,
        ).distinct()
    if not ops.exists():
        ops = User.objects.filter(is_active=True, is_superuser=True)
    return ops


def panel_link(path: str) -> str:
    """WebApp tugmasi uchun URL: /tg-panel/ avval login qiladi, keyin `path` ga o'tadi."""
    from urllib.parse import quote
    return f"{PANEL_BASE}/tg-panel/?next={quote(path, safe='/')}"


def notify_staff(users, text: str, open_path: str, button_text: str = "💬 Ochish") -> int:
    """Bog'langan (StaffTelegram) xodimlarga bot orqali xabar + WebApp tugma. Yuborilganlar soni."""
    from .models import StaffTelegram

    links = StaffTelegram.objects.filter(user__in=users, user__is_active=True)
    sent = 0
    for link in links:
        result = _call_telegram_api('sendMessage', {
            'chat_id': link.telegram_id,
            'text': text,
            'parse_mode': 'HTML',
            'reply_markup': {'inline_keyboard': [[
                {'text': button_text, 'web_app': {'url': panel_link(open_path)}},
            ]]},
        })
        if result.get('ok'):
            sent += 1
    return sent


NOTIFY_THROTTLE_SECONDS = 60      # bitta talabaning ketma-ket xabarlari — bitta bildirishnoma
ACK_THROTTLE_SECONDS = 120        # talabaga "operatorga yuborildi" javobi tez-tez takrorlanmasin
REPLY_TAG = "#S"                  # bildirishnomadagi teg: operator reply qilganda talabani aniqlash


def user_role(user) -> str:
    """'super' | 'teacher' | 'operator'. Ustoz — TeacherProfile'i bor (superadmin bo'lmagan) xodim."""
    if user.is_superuser:
        return 'super'
    from .models import TeacherProfile
    if TeacherProfile.objects.filter(user=user).exists():
        return 'teacher'
    return 'operator'


def staff_can_access(user, student) -> bool:
    """Superadmin — hamma; operator — o'z guruhlaridagi talabalar;
    ustoz — o'ziga vazifa qilib yo'naltirilgan talabalar."""
    if not user or not user.is_active:
        return False
    role = user_role(user)
    if role == 'super':
        return True
    if role == 'teacher':
        from .models import HelpTask
        return HelpTask.objects.filter(student=student, assigned_to=user).exists()
    if student.groups.filter(operators__user=user).exists():
        return True
    from .models import Student
    return Student.objects.filter(pk=student.pk).filter(unassigned_q()).exists()


OPEN_TASK_STATUSES = ('new', 'in_progress')


def open_task(student):
    """Talabaning hozir ochiq (yangi yoki jarayondagi) vazifasi — bitta talabaga bittadan."""
    from .models import HelpTask
    return (
        HelpTask.objects.filter(student=student, status__in=OPEN_TASK_STATUSES)
        .select_related('assigned_to').order_by('-created_at').first()
    )


def save_inbound(student, fields: dict):
    """Talabadan kelgan xabarni saqlaydi → (msg, notify_staff_kerakmi, talabaga_ack_kerakmi)."""
    from datetime import timedelta
    from django.utils import timezone
    from .models import Student, SupportMessage

    now = timezone.now()
    last_in = (
        SupportMessage.objects.filter(student=student, direction='in')
        .order_by('-created_at').values_list('created_at', flat=True).first()
    )
    msg = SupportMessage.objects.create(student=student, direction='in', task=open_task(student), **fields)
    if student.bot_blocked_at:
        Student.objects.filter(pk=student.pk).update(bot_blocked_at=None)

    notify = not last_in or now - last_in > timedelta(seconds=NOTIFY_THROTTLE_SECONDS)
    ack = not last_in or now - last_in > timedelta(seconds=ACK_THROTTLE_SECONDS)
    return msg, notify, ack


def notify_inbound(msg) -> int:
    """Kiruvchi xabar haqida mas'ul operator(lar)ga bot orqali bildirishnoma."""
    student = msg.student
    groups = ", ".join(g.name for g in student.groups.filter(course__support_enabled=True)) or "guruhsiz"
    body = preview(msg)
    text = (
        f"💬 <b>{html.escape(student.full_name)}</b> · {html.escape(groups)}\n"
        f"{body}\n\n"
        f"↩️ <i>Javob berish uchun shu xabarga reply qiling</i> · {REPLY_TAG}{student.id}"
    )
    recipients = responsible_operators(student)
    if msg.task_id and msg.task.assigned_to_id:
        # Vazifa ochiq — ustoz ham ko'rsin (operator ham xabardor bo'lib turadi)
        recipients = User.objects.filter(
            Q(id__in=recipients.values('id')) | Q(id=msg.task.assigned_to_id)
        )
    return notify_staff(
        recipients, text,
        open_path=f"/talabalar/{student.id}/#chat", button_text="💬 Profil va chat",
    )


def save_outbound(student, sender, fields: dict, tg_message_id=None, delivery='ok', error='',
                  count_work=True):
    """Xodim → talaba xabarini saqlaydi; yetkazilgan bo'lsa ish hisobiga yoziladi
    (count_work=False — avtomatik xabarlar, masalan invite link).
    Javob berilgandan keyin talabaning kiruvchi xabarlari o'qilgan hisoblanadi."""
    from django.utils import timezone
    from .models import Student, SupportMessage
    from .worklog import record_work

    # Ustoz yozsa — xabar uning ochiq vazifasiga bog'lanadi; ustozga "contact" emas,
    # yopilgan vazifa uchun haq to'lanadi
    task = None
    is_teacher = sender is not None and user_role(sender) == 'teacher'
    if is_teacher:
        task = open_task(student)
        if task and task.assigned_to_id != sender.id:
            task = None

    msg = SupportMessage.objects.create(
        student=student, direction='out', sender=sender, task=task,
        tg_message_id=tg_message_id, delivery=delivery, error=error[:255], **fields,
    )
    if delivery == 'blocked':
        Student.objects.filter(pk=student.pk).update(bot_blocked_at=timezone.now())
    if delivery == 'ok' and count_work:
        SupportMessage.objects.filter(student=student, direction='in', is_read=False).update(is_read=True)
        if is_teacher:
            if task and task.status == 'new':
                task.status, task.taken_at = 'in_progress', timezone.now()
                task.save(update_fields=['status', 'taken_at'])
        else:
            record_work(sender, 'contact', student=student, message=msg)
    return msg


# ────────────────── Ustoz vazifalari ──────────────────

def teachers_for(user):
    """Operator vazifa yo'naltira oladigan ustozlar (superadmin — barchasi)."""
    qs = User.objects.filter(is_active=True, teacher_profile__isnull=False)
    if not user.is_superuser:
        qs = qs.filter(teacher_profile__operators=user)
    return qs.distinct().order_by('first_name', 'username')


def create_task(student, operator, teacher, note: str):
    """→ (HelpTask, None) yoki (None, xato). Ustozga bot orqali bildirishnoma yuboriladi."""
    from .models import HelpTask

    if open_task(student):
        return None, "Bu talabada ochiq vazifa bor — avval uni yoping."
    if not teachers_for(operator).filter(id=teacher.id).exists():
        return None, "Bu ustoz sizga biriktirilmagan."
    task = HelpTask.objects.create(student=student, created_by=operator, assigned_to=teacher, note=note)
    op_name = operator.get_full_name() or operator.username
    notify_staff(
        [teacher],
        f"🎓 <b>Yangi vazifa #{task.id}</b>\n"
        f"👤 {html.escape(student.full_name)}\n"
        f"📝 {html.escape(note)}\n"
        f"Yo'naltirdi: {html.escape(op_name)}\n\n"
        f"↩️ <i>Talabaga yozish uchun shu xabarga reply qiling</i> · {REPLY_TAG}{student.id}",
        open_path=f"/talabalar/{student.id}/#tasks", button_text="🎓 Vazifani ochish",
    )
    return task, None


STALE_TASK_HOURS = 24


def remind_stale_tasks() -> int:
    """Bot scheduleri har soatda chaqiradi: 24 soatdan beri ochiq vazifalar haqida ustoz va
    operatorga eslatma (har vazifaga sutkada bir marta, faqat kunduzi 9:00–21:00)."""
    from datetime import timedelta
    from django.utils import timezone
    from .models import HelpTask

    now = timezone.now()
    if not 9 <= timezone.localtime(now).hour < 21:
        return 0
    border = now - timedelta(hours=STALE_TASK_HOURS)
    tasks = (
        HelpTask.objects.filter(status__in=OPEN_TASK_STATUSES, created_at__lt=border)
        .filter(Q(reminded_at__isnull=True) | Q(reminded_at__lt=border))
        .select_related('student', 'assigned_to', 'created_by')
    )
    sent = 0
    for task in tasks:
        hours = int((now - task.created_at).total_seconds() // 3600)
        users = [u for u in (task.assigned_to, task.created_by) if u]
        notify_staff(
            users,
            f"⏰ <b>Vazifa #{task.id} {hours} soatdan beri ochiq</b>\n"
            f"👤 {html.escape(task.student.full_name)}\n📝 {html.escape(task.note[:300])}",
            open_path=f"/talabalar/{task.student_id}/#tasks", button_text="🎓 Vazifani ochish",
        )
        task.reminded_at = now
        task.save(update_fields=['reminded_at'])
        sent += 1
    return sent


QUICK_CLOSE_SECONDS = 60


def close_task(task, user, resolution: str):
    """Ustoz (yoki superadmin) vazifani yopadi → ish hisobiga 'task_closed'.
    Shubhali holatlar belgilanadi: juda tez yopilgan yoki ustoz talabaga umuman yozmagan."""
    from django.utils import timezone
    from .models import SupportMessage
    from .worklog import record_work

    now = timezone.now()
    task.status, task.closed_at, task.resolution = 'closed', now, resolution
    if not task.taken_at:
        task.taken_at = now
    task.save(update_fields=['status', 'closed_at', 'resolution', 'taken_at'])

    reasons = []
    if (now - task.created_at).total_seconds() < QUICK_CLOSE_SECONDS:
        reasons.append("1 daqiqadan tez yopilgan")
    wrote = SupportMessage.objects.filter(task=task, direction='out', sender=task.assigned_to, delivery='ok').exists()
    if not wrote:
        reasons.append("ustoz talabaga bot orqali yozmagan")
    if task.assigned_to_id:
        log = record_work(task.assigned_to, 'task_closed', student=task.student, task=task)
        if log and reasons:
            log.flagged, log.flag_reason = True, "; ".join(reasons)
            log.save(update_fields=['flagged', 'flag_reason'])

    if task.created_by_id:
        t_name = task.assigned_to.get_full_name() or task.assigned_to.username if task.assigned_to else '—'
        notify_staff(
            [task.created_by],
            f"✅ <b>Vazifa #{task.id} yopildi</b> ({html.escape(t_name)})\n"
            f"👤 {html.escape(task.student.full_name)}\n"
            f"📝 {html.escape(resolution)}",
            open_path=f"/talabalar/{task.student_id}/#tasks", button_text="👤 Profil",
        )
    return reasons


def _failure(result):
    error = result.get('description', '') or "Telegram javob bermadi"
    delivery = 'blocked' if 'blocked' in error.lower() or 'deactivated' in error.lower() else 'failed'
    return delivery, error


def send_text(student, sender, text: str, count_work=True):
    """Web'dan talabaga bot orqali matn yuborish (HTML'siz) + tarixga yozish → SupportMessage."""
    result = _call_telegram_api('sendMessage', {'chat_id': student.telegram_id, 'text': text})
    if result.get('ok'):
        return save_outbound(student, sender, {'content_type': 'text', 'text': text},
                             tg_message_id=result['result']['message_id'], count_work=count_work)
    delivery, error = _failure(result)
    return save_outbound(student, sender, {'content_type': 'text', 'text': text},
                         delivery=delivery, error=error, count_work=count_work)


PHOTO_TYPES = {'image/jpeg', 'image/png', 'image/webp'}
PHOTO_MAX_BYTES = 10 * 1024 * 1024     # sendPhoto chegarasi; kattaroq rasm fayl sifatida ketadi
UPLOAD_MAX_BYTES = 50 * 1024 * 1024    # Bot API yuklash chegarasi


def send_file(student, sender, uploaded, caption: str = ''):
    """Web'dan yuklangan faylni talabaga yuborish (rasm → sendPhoto, qolgani → sendDocument)."""
    from .bot_utils import call_telegram_multipart

    content = uploaded.read()
    ctype = (uploaded.content_type or '').lower()
    as_photo = ctype in PHOTO_TYPES and len(content) <= PHOTO_MAX_BYTES
    method, field = ('sendPhoto', 'photo') if as_photo else ('sendDocument', 'document')
    fields = {'chat_id': student.telegram_id}
    if caption:
        fields['caption'] = caption[:1024]
    result = call_telegram_multipart(method, fields, field, uploaded.name, content, ctype)

    saved = {'content_type': 'photo' if as_photo else 'document', 'text': caption,
             'file_name': uploaded.name[:255], 'mime_type': ctype[:100]}
    if result.get('ok'):
        sent = result['result']
        if as_photo:
            saved['file_id'] = sent['photo'][-1]['file_id']
        else:
            saved['file_id'] = (sent.get('document') or {}).get('file_id', '')
        return save_outbound(student, sender, saved, tg_message_id=sent['message_id'])
    delivery, error = _failure(result)
    return save_outbound(student, sender, saved, delivery=delivery, error=error)


def message_json(m) -> dict:
    """Chat oynasi uchun xabar ko'rinishi."""
    from django.utils import timezone
    sender = ''
    if m.direction == 'out' and m.sender:
        sender = m.sender.get_full_name() or m.sender.username
    return {
        'id': m.id,
        'dir': m.direction,
        'type': m.content_type,
        'type_label': m.get_content_type_display(),
        'text': m.text,
        'file': f"/talabalar/xabar-fayl/{m.id}/" if m.file_id else '',
        'file_name': m.file_name,
        'sender': sender,
        'delivery': m.delivery,
        'error': m.error,
        'is_read': m.is_read,
        'time': timezone.localtime(m.created_at).strftime('%d.%m %H:%M'),
    }


def preview(msg) -> str:
    """Bildirishnoma uchun xabarning qisqa ko'rinishi (HTML-escaped)."""
    label = '' if msg.content_type == 'text' else f"[{msg.get_content_type_display()}] "
    body = (msg.text or '').strip()
    if len(body) > 300:
        body = body[:300] + '…'
    return html.escape(label + body) if (label or body) else ''
