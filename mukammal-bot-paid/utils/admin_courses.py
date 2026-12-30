"""
Admin oqimlarida "kursni tanlash" bosqichi uchun umumiy yordamchilar.

- Superadmin barcha faol kurslarni ko'radi.
- Kurs admini faqat o'ziga biriktirilgan kurs(lar)ni ko'radi; agar bitta bo'lsa,
  tanlov ekrani butunlay o'tkazib yuboriladi.
"""
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from data.config import ADMINS
from utils.permissions import get_admin_courses, is_superadmin


async def get_admin_course_ids(telegram_id):
    """superadmin -> None (cheklovsiz); kurs admini -> o'ziga tegishli kurs id lari ro'yxati."""
    if is_superadmin(telegram_id):
        return None
    courses = await get_admin_courses(telegram_id)
    return [c.id for c in courses]


async def resolve_course_selection(telegram_id):
    """Qaytaradi: (auto_course | None, courses_list).

    `auto_course` — agar admin uchun faqat 1 ta kurs mavjud bo'lsa, o'sha kurs
    (chaqiruvchi tanlov ekranini ko'rsatmay to'g'ridan-to'g'ri davom etadi).
    """
    courses = await get_admin_courses(telegram_id)
    auto_course = courses[0] if len(courses) == 1 else None
    return auto_course, courses


def build_course_kb(courses, cb_prefix: str, back_cb: str = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=1)
    for course in courses:
        kb.add(InlineKeyboardButton(course.name, callback_data=f"{cb_prefix}{course.id}"))
    if back_cb:
        kb.add(InlineKeyboardButton("🔙 Orqaga", callback_data=back_cb))
    return kb


def get_course_recipients(course) -> list:
    """`course.admin_telegram_id` bo'lsa — faqat o'sha admin; bo'lmasa — ADMINS (fallback)."""
    if course is not None and getattr(course, "admin_telegram_id", None):
        return [str(course.admin_telegram_id)]
    return list(ADMINS)
