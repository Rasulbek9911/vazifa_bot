"""BulkMessage yuborish: manage.py send_bulk <id>. Dashboard fon jarayoni sifatida ishga tushiradi.
To'xtab qolsa qayta ishga tushirish mumkin — yuborilganlar (sent+failed) o'tkazib yuboriladi."""
import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from base_app.bot_utils import _call_telegram_api
from base_app.bulk import plans_for, render_text
from base_app.models import BulkMessage, Student, SupportMessage


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument('job_id', type=int)

    def handle(self, job_id, **options):
        # Bir ishni ikki jarayon yubormasin
        if not BulkMessage.objects.filter(id=job_id, status='pending').update(status='sending'):
            return
        job = BulkMessage.objects.get(id=job_id)
        rest = job.student_ids[job.sent + job.failed:]
        students = Student.objects.in_bulk(rest)
        plans = plans_for(job.course, rest) if '{sana}' in job.text or '{qoldiq}' in job.text else {}
        for sid in rest:
            student = students.get(sid)
            if student:
                group = ''
                if '{guruh}' in job.text:
                    g = student.groups.filter(course=job.course).first() if job.course else student.groups.first()
                    group = g.name if g else ''
                self._send(job, student, render_text(job.text, student, job.course, plans.get(sid), group))
            else:
                job.failed += 1
            job.save(update_fields=['sent', 'failed', 'updated_at'])
            time.sleep(0.05)  # Telegram limiti (~30 xabar/s) dan past
        job.status = 'done'
        job.save(update_fields=['status', 'updated_at'])

    def _send(self, job, student, text):
        payload = {'chat_id': student.telegram_id, 'text': text}
        result = _call_telegram_api('sendMessage', payload)
        for _ in range(2):
            if result.get('error_code') == 429:
                time.sleep(int(result.get('parameters', {}).get('retry_after', 3)) + 1)
            elif not result:
                # bo'sh natija = tarmoq/timeout xatosi (_call_telegram_api exception'ni
                # yutib {} qaytaradi) — Telegram bloklagani emas, qisqa kutib qayta urinamiz
                time.sleep(2)
            else:
                break
            result = _call_telegram_api('sendMessage', payload)
        ok = bool(result.get('ok'))
        error = '' if ok else (result.get('description') or "Telegram javob bermadi")
        blocked = 'blocked' in error.lower() or 'deactivated' in error.lower()
        # Profil chatida ko'rinsin; ish hisobiga (WorkLog) yozilmaydi, kiruvchi xabarlar o'qilmagan qoladi
        SupportMessage.objects.create(
            student=student, direction='out', sender=job.created_by, text=text,
            delivery='ok' if ok else ('blocked' if blocked else 'failed'), error=error[:255],
            tg_message_id=result['result']['message_id'] if ok else None,
        )
        if blocked:
            Student.objects.filter(pk=student.pk).update(bot_blocked_at=timezone.now())
        if ok:
            job.sent += 1
        else:
            job.failed += 1
