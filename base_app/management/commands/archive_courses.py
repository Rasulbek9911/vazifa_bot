"""Eski kurslarni yopish: kurs + uning mavzulari is_active=False, registration_open=False.

Standart rejim — faqat ko'rsatadi (dry-run). Haqiqatan bajarish uchun --apply.
    manage.py archive_courses --courses 7 10            # ko'rish
    manage.py archive_courses --courses 7 10 --apply    # bajarish
Qaytarish: --restore --apply (kurs va mavzularini qayta faollashtiradi).
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from base_app.models import Course, Student, Topic


class Command(BaseCommand):
    help = "Kurslarni arxivlash (is_active=False) — standart dry-run"

    def add_arguments(self, parser):
        parser.add_argument('--courses', nargs='+', type=int, required=True, help="Kurs ID'lari")
        parser.add_argument('--apply', action='store_true', help="Haqiqatan bajarish")
        parser.add_argument('--restore', action='store_true', help="Arxivdan qaytarish")

    def handle(self, *args, **o):
        courses = list(Course.objects.filter(id__in=o['courses']))
        missing = set(o['courses']) - {c.id for c in courses}
        if missing:
            raise CommandError(f"Kurs topilmadi: {sorted(missing)}")
        target = bool(o['restore'])
        for c in courses:
            topics = Topic.objects.filter(course=c)
            studs = Student.objects.filter(groups__course=c).distinct().count()
            self.stdout.write(
                f"[{c.id}] {c.name}: is_active {c.is_active}→{target}, mavzular {topics.count()} "
                f"(faol {topics.filter(is_active=True).count()}), talabalar {studs}"
            )
        if not o['apply']:
            self.stdout.write(self.style.WARNING("Dry-run. Bajarish uchun --apply qo'shing."))
            return
        with transaction.atomic():
            for c in courses:
                Course.objects.filter(id=c.id).update(
                    is_active=target, **({} if target else {'registration_open': False}))
                if not target:
                    Topic.objects.filter(course=c, is_active=True).update(is_active=False)
        self.stdout.write(self.style.SUCCESS("Bajarildi."))
