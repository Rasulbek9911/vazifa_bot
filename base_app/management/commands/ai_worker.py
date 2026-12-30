"""AI savollar navbati ishchisi: `manage.py ai_worker` (systemd: ai_worker.service)."""
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "AI savollar navbatini parallel ishlaydi"

    def handle(self, *args, **opts):
        from base_app import ai_mentor
        from base_app.models import AIJob

        conc = int(getattr(settings, 'AI_WORKER_CONCURRENCY', 20))
        stale = timedelta(seconds=int(getattr(settings, 'AI_REQUEST_TIMEOUT', 240)) * 3)
        pool = ThreadPoolExecutor(max_workers=conc)
        running = set()

        def run(job_id):
            close_old_connections()
            try:
                job = AIJob.objects.select_related('student', 'user_message').get(pk=job_id)
                ai_mentor.process_job(job)
            except Exception:
                logger.exception('ai_worker job=%s', job_id)
            finally:
                running.discard(job_id)
                close_old_connections()

        self.stdout.write(f'ai_worker ishga tushdi (parallel={conc})')
        last_reap = 0
        while True:
            try:
                close_old_connections()
                now = time.time()
                if now - last_reap > 60:  # qulab tushgan worker'dan qolgan "processing"larni qaytarish
                    last_reap = now
                    AIJob.objects.filter(status='processing', started_at__lt=timezone.now() - stale,
                                         attempts__lt=2).update(status='pending')
                    for j in AIJob.objects.filter(status='processing', started_at__lt=timezone.now() - stale,
                                                  attempts__gte=2):
                        j.status, j.result_status = 'done', 'error'
                        j.result_text = ai_mentor.ERROR_TEXT
                        j.image_b64 = ''
                        j.save()
                        if j.user_message_id:
                            from base_app.models import AIChatMessage
                            AIChatMessage.objects.filter(pk=j.user_message_id).update(counted=False)
                free = conc - len(running)
                if free > 0:
                    with transaction.atomic():
                        jobs = list(AIJob.objects.select_for_update(skip_locked=True)
                                    .filter(status='pending').order_by('id')[:free])
                        for j in jobs:
                            j.status, j.started_at = 'processing', timezone.now()
                            j.attempts += 1
                            j.save(update_fields=['status', 'started_at', 'attempts'])
                    for j in jobs:
                        running.add(j.id)
                        pool.submit(run, j.id)
                    if jobs:
                        continue
            except Exception:
                logger.exception('ai_worker sikli')
            time.sleep(1)
