"""Bot barcha kurs guruhlari va kanallarida ADMIN ekanligini tekshiradi.

Agar bot admin bo'lmasa yoki guruhda umuman yo'q bo'lsa → Telegram orqali
adminlarga ogohlantirish yuboriladi. Chunki bot admin bo'lmasa `chat_member`
event'lari kelmaydi, va CourseMembership event-sourced sinxronlashuvi buziladi.

Kunlik cron orqali ishga tushiriladi:
    0 4 * * * python manage.py check_bot_admin_status

Foydalanish:
    python manage.py check_bot_admin_status              # tekshiruv + admin xabar
    python manage.py check_bot_admin_status --dry-run    # xabar yubormaydi
"""
import os

from django.core.management.base import BaseCommand
from dotenv import dotenv_values
from pathlib import Path

from django.conf import settings


ADMIN_STATUSES = {'administrator', 'creator'}


def _bot_id() -> int:
    """BOT_TOKEN'dan bot'ning Telegram user_id sini oladi (token: '<bot_id>:AA...')."""
    try:
        env_path = Path(settings.BASE_DIR) / 'mukammal-bot-paid' / '.env'
        token = dotenv_values(env_path).get('BOT_TOKEN', '')
        return int(token.split(':', 1)[0])
    except (ValueError, IndexError, KeyError):
        return 0


def _admin_ids() -> list:
    try:
        env_path = Path(settings.BASE_DIR) / 'mukammal-bot-paid' / '.env'
        raw = dotenv_values(env_path).get('ADMINS', '')
        return [x.strip() for x in raw.split(',') if x.strip()]
    except Exception:
        return []


class Command(BaseCommand):
    help = "Bot barcha kurs guruh/kanallarida admin ekanligini tekshirish + alert"

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='Adminlarga xabar yubormaydi, faqat log')

    def handle(self, *args, **options):
        from base_app.models import Group, Course
        from base_app.bot_utils import get_chat_member_status, notify_student

        dry = options['dry_run']
        bot_id = _bot_id()
        if not bot_id:
            self.stderr.write("BOT_TOKEN o'qib bo'lmadi")
            return

        chats = []  # [(label, chat_id, kind)]
        # Yakunlangan (is_active=False) kurslar tekshirilmaydi
        for g in Group.objects.select_related('course').exclude(course__is_active=False).exclude(
            telegram_group_id__isnull=True
        ).exclude(telegram_group_id=''):
            course_name = g.course.name if g.course else '(kurssiz)'
            chats.append((f"{course_name} / {g.name}", g.telegram_group_id, 'guruh'))
        from base_app.models import CourseChannel
        for ch in CourseChannel.objects.select_related('course').exclude(course__is_active=False):
            chats.append((f"{ch.course.name} — {ch.title or 'yopiq kanal'}", ch.telegram_id, 'kanal'))

        self.stdout.write(f"Tekshiriladigan chatlar: {len(chats)}")
        import time
        problems = []
        for label, chat_id, kind in chats:
            status = None
            # 3 marta urinamiz — API vaqtincha yiqilgan bo'lsa (rate-limit)
            for attempt in range(3):
                status = get_chat_member_status(chat_id, str(bot_id))
                if status is not None:
                    break
                time.sleep(2 * (attempt + 1))
            if status is None:
                problems.append(f"❓ {label} ({kind}): API 3 marta xato — chatga umuman kirmagan?")
                self.stdout.write(f"  ❓ {label}: API xato (3 urinishdan keyin)")
                continue
            if status in ADMIN_STATUSES:
                self.stdout.write(f"  ✅ {label}: {status}")
            else:
                problems.append(f"⚠️ {label} ({kind}): bot status = <b>{status}</b> (admin emas)")
                self.stdout.write(self.style.WARNING(f"  ⚠️ {label}: {status}"))

        if not problems:
            self.stdout.write(self.style.SUCCESS(f"Barcha {len(chats)} chatda bot admin ✅"))
            return

        alert_text = (
            f"⚠️ <b>Bot admin holati tekshiruvi</b>\n\n"
            f"Muammoli chatlar: <b>{len(problems)} / {len(chats)}</b>\n\n"
            + "\n".join(problems) +
            f"\n\n<i>Bot admin bo'lmagan chatlarda `chat_member` event'lari kelmaydi — "
            f"CourseMembership sinxronlashuvi buziladi. Bot'ni qayta admin qiling.</i>"
        )

        self.stdout.write("\n" + alert_text)

        if dry:
            self.stdout.write(self.style.WARNING("[DRY-RUN] adminlarga xabar yuborilmadi"))
            return

        admins = _admin_ids()
        for admin_tg in admins:
            notify_student(admin_tg, alert_text)
        self.stdout.write(self.style.SUCCESS(f"{len(admins)} adminga xabar yuborildi"))
