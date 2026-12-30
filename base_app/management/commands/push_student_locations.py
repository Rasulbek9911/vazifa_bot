"""Bir martalik backfill: barcha studentlarning viloyat/tuman ma'lumotini
markaziy ball tizimiga (matematikapro.uz BallJami) yuboradi.

Keyingi o'zgarishlar signals.py (Student post_save) orqali avtomatik boradi —
bu komanda faqat tizim ishga tushirilganda mavjud studentlarni bir marta
sinxronlash uchun.

Ishlatish: python manage.py push_student_locations
"""
import time

from django.core.management.base import BaseCommand

from base_app.ball_push import push_location
from base_app.models import Student


class Command(BaseCommand):
    help = "Barcha studentlarning viloyat/tuman ma'lumotini matematikapro.uz ga bir martalik yuboradi."

    def handle(self, *args, **options):
        qs = (
            Student.objects.exclude(viloyat="")
            .only("telegram_id", "viloyat", "tuman")
            .order_by("id")
        )
        total = qs.count()
        self.stdout.write(f"{total} ta student topildi (viloyat to'ldirilgan), yuborilmoqda...")

        sent = 0
        for s in qs.iterator():
            push_location(s.telegram_id, s.viloyat, s.tuman, background=False)
            sent += 1
            if sent % 100 == 0:
                self.stdout.write(f"{sent}/{total}")
            time.sleep(0.02)  # saytni bosib qolmaslik uchun kichik tanaffus

        self.stdout.write(self.style.SUCCESS(f"Tayyor. Jami yuborildi: {sent}"))
