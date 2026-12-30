"""Bootstrap: mavjud Student.groups a'zolarini CourseMembership'ga to'ldirish.

Chat_member event-sourced tekshiruv qo'shilganidan keyin bir marta ishga
tushirish kerak — chunki eski a'zolar bot admin qilinishidan oldin qo'shilgan
va CourseMembership'da yo'q.

Har (student, group) juftligi uchun getChatMember chaqiriladi (rate-limited).
Ma'lumot CourseMembership'ga yoziladi:
  - is_member (member/admin/creator/restricted) → group_joined_at=now
  - not_member (left/kicked) → group_left_at=now
  - API xato → skip

Kanal (course.channel_telegram_id) uchun ham xuddi shunday.

Foydalanish:
    python manage.py bootstrap_course_membership              # barcha kurslar
    python manage.py bootstrap_course_membership --course=7   # bitta kurs
    python manage.py bootstrap_course_membership --dry-run    # yozmaydi, faqat log
"""
import time
from django.core.management.base import BaseCommand
from django.utils import timezone


MEMBER_STATUSES = {'member', 'administrator', 'creator', 'restricted'}
RATE_LIMIT_SLEEP = 0.05  # 20 req/sec (Telegram cheklovidan pastroq)


class Command(BaseCommand):
    help = "Mavjud Student.groups a'zolarini CourseMembership jadvaliga to'ldirish"

    def add_arguments(self, parser):
        parser.add_argument('--course', type=int, default=None,
                            help='Bitta kurs ID uchun (default: barcha)')
        parser.add_argument('--dry-run', action='store_true',
                            help='DB yozmaydi, faqat log')
        parser.add_argument('--limit', type=int, default=None,
                            help='Nechta studentni tekshirish (default: hammasi)')
        parser.add_argument('--skip-recent-hours', type=int, default=0,
                            help='Shu soatdan yaqinda yangilangan CourseMembership yozuvlarini o\'tkazib yuborish (0=barchasini)')

    def handle(self, *args, **options):
        from base_app.models import (
            Student, Group, Course, CourseMembership,
        )
        from base_app.bot_utils import get_chat_member_status

        course_id = options['course']
        dry = options['dry_run']
        limit = options['limit']
        skip_hours = options['skip_recent_hours']

        recent_pairs = set()
        if skip_hours > 0:
            from datetime import timedelta
            from django.utils import timezone as tz
            cutoff = tz.now() - timedelta(hours=skip_hours)
            recent_pairs = set(
                CourseMembership.objects.filter(updated_at__gte=cutoff)
                .values_list('student_id', 'course_id')
            )
            self.stdout.write(f"Yaqinda yangilangan (<{skip_hours}h): {len(recent_pairs)} — o'tkazib yuboriladi")

        groups_qs = Group.objects.exclude(telegram_group_id__isnull=True)\
                                  .exclude(telegram_group_id='')\
                                  .select_related('course')
        if course_id:
            groups_qs = groups_qs.filter(course_id=course_id)

        groups = list(groups_qs)
        self.stdout.write(f"Tekshiriladigan guruhlar: {len(groups)}")

        # (student, group) juftliklari — M2M through jadval
        through = Student.groups.through
        pairs_qs = through.objects.filter(group__in=groups)\
                                   .select_related('student', 'group__course')
        if limit:
            pairs_qs = pairs_qs[:limit]

        total = pairs_qs.count()
        self.stdout.write(f"Jami (student, group) juftliklar: {total}")

        stats = {'member': 0, 'not_member': 0, 'error': 0, 'skipped': 0}
        now = timezone.now()

        for i, pair in enumerate(pairs_qs.iterator(chunk_size=200), 1):
            student = pair.student
            group = pair.group
            if not group.course or not group.telegram_group_id:
                stats['skipped'] += 1
                continue

            if (student.id, group.course_id) in recent_pairs:
                stats['skipped'] += 1
                continue

            tg_status = get_chat_member_status(
                group.telegram_group_id, student.telegram_id
            )
            if tg_status is None:
                stats['error'] += 1
                continue

            is_member = tg_status in MEMBER_STATUSES
            if is_member:
                stats['member'] += 1
                defaults = {'group_joined_at': now, 'group_left_at': None}
            else:
                stats['not_member'] += 1
                defaults = {'group_left_at': now}

            if not dry:
                try:
                    CourseMembership.objects.update_or_create(
                        student=student, course=group.course,
                        defaults=defaults,
                    )
                except Exception as e:
                    stats['error'] += 1
                    stats['member' if is_member else 'not_member'] -= 1
                    self.stderr.write(f"  DB xato tg={student.telegram_id} group={group.name}: {e}")

            if i % 50 == 0:
                self.stdout.write(
                    f"[{i}/{total}] member={stats['member']} "
                    f"not={stats['not_member']} err={stats['error']}"
                )
            time.sleep(RATE_LIMIT_SLEEP)

        # Kanallar (course.channel_telegram_id) — to'lov qilganlar shu yerda
        channels = Course.objects.exclude(channel_telegram_id='')\
                                  .exclude(channel_telegram_id__isnull=True)
        if course_id:
            channels = channels.filter(id=course_id)
        for course in channels:
            students = Student.objects.filter(
                groups__course=course
            ).distinct()
            if limit:
                students = students[:limit]
            for student in students.iterator(chunk_size=200):
                tg_status = get_chat_member_status(
                    course.channel_telegram_id, student.telegram_id
                )
                if tg_status is None:
                    stats['error'] += 1
                    continue
                is_member = tg_status in MEMBER_STATUSES
                if is_member:
                    stats['member'] += 1
                    defaults = {'channel_joined_at': now, 'channel_left_at': None}
                else:
                    stats['not_member'] += 1
                    defaults = {'channel_left_at': now}
                if not dry:
                    try:
                        CourseMembership.objects.update_or_create(
                            student=student, course=course,
                            defaults=defaults,
                        )
                    except Exception as e:
                        stats['error'] += 1
                        self.stderr.write(f"  Kanal DB xato tg={student.telegram_id}: {e}")
                time.sleep(RATE_LIMIT_SLEEP)

        self.stdout.write(self.style.SUCCESS(
            f"Tugadi. member={stats['member']} not_member={stats['not_member']} "
            f"error={stats['error']} skipped={stats['skipped']}"
            f"{' [DRY-RUN]' if dry else ''}"
        ))
