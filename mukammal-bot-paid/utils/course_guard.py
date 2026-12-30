"""
Tizim darajasidagi tekshiruv: hech qanday faol kurs (yoki studenti) bo'lmasa,
davomat va vazifa (test/mock test) oqimlari ishga tushmasligi kerak.
"""
import asyncio
import time

_CACHE_TTL = 60  # soniya — natija kam o'zgaradi, har bosishda DB'ga bormaymiz
_cache = {"ts": 0.0, "value": None}


def _check_system_state():
    from django.db import close_old_connections
    from base_app.models import Course

    close_old_connections()
    active_courses = Course.objects.filter(is_active=True)
    if not active_courses.exists():
        return "no_course"

    has_students = active_courses.filter(groups__enrolled_students__isnull=False).exists()
    if not has_students:
        return "no_student"

    return None


async def course_guard_message():
    """
    Agar tizim tayyor bo'lmasa (faol kurs yo'q yoki faol kurslarda student yo'q),
    userga ko'rsatiladigan xabarni qaytaradi. Hammasi joyida bo'lsa None qaytaradi.
    """
    now = time.monotonic()
    if now - _cache["ts"] < _CACHE_TTL:
        reason = _cache["value"]
    else:
        reason = await asyncio.to_thread(_check_system_state)
        _cache["ts"] = now
        _cache["value"] = reason

    if reason == "no_course":
        return "❌ Hozircha faol kurs mavjud emas.\n\nAdmin bilan bog'laning."

    if reason == "no_student":
        return "❌ Hozircha faol kurslarda studentlar mavjud emas.\n\nAdmin bilan bog'laning."

    return None
