"""
Kurs bo'yicha admin ruxsatlari.

- Superadmin: .env dagi ADMINS ro'yxati — barcha kurslarni to'liq boshqaradi.
- Kurs admini: Course.admin_telegram_id ga teng bo'lgan odam — faqat o'sha kursni boshqaradi.
"""
from asgiref.sync import sync_to_async

from data.config import ADMINS


def is_superadmin(telegram_id) -> bool:
    return str(telegram_id) in ADMINS


def is_course_admin(telegram_id, course) -> bool:
    """`course` — allaqachon yuklangan Course obyekti (qo'shimcha so'rov yubormaydi)."""
    if is_superadmin(telegram_id):
        return True
    if course is None:
        return False
    return str(course.admin_telegram_id or '') == str(telegram_id)


@sync_to_async
def is_course_admin_id(telegram_id, course_id) -> bool:
    if is_superadmin(telegram_id):
        return True
    from base_app.models import Course
    return Course.objects.filter(id=course_id, admin_telegram_id=str(telegram_id)).exists()


@sync_to_async
def is_any_admin(telegram_id) -> bool:
    if is_superadmin(telegram_id):
        return True
    from base_app.models import Course
    return Course.objects.filter(admin_telegram_id=str(telegram_id)).exists()


@sync_to_async
def get_admin_courses(telegram_id):
    """superadmin -> barcha faol kurslar; kurs admini -> faqat o'ziniki."""
    from base_app.models import Course
    qs = Course.objects.filter(is_active=True)
    if not is_superadmin(telegram_id):
        qs = qs.filter(admin_telegram_id=str(telegram_id))
    return list(qs.order_by('name'))
