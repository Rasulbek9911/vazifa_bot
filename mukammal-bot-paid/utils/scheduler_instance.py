"""
Bot butun umri davomida yagona AsyncIOScheduler obyekti.
app.py uni ishga tushiradi, admin_handlers.py esa Sozlamalar orqali
runtime'da vazifalarni qayta rejalashtirish (reschedule) uchun ishlatadi.

Har bir job_key endi kurs bo'yicha alohida sozlanishi mumkin (ScheduleConfig.course):
har bir o'ziga xos sozlamali kurs uchun alohida APScheduler job qo'shiladi
(faqat o'sha kurs ma'lumotlari bilan ishlaydi), qolgan (o'ziga xos sozlamasi
bo'lmagan) kurslar esa umumiy/standart job orqali xizmat qiladi.
"""
from apscheduler.schedulers.asyncio import AsyncIOScheduler

scheduler = AsyncIOScheduler(timezone="Asia/Tashkent")

JOB_FUNC_NAMES = {
    'weekly_report': 'send_weekly_reports',
    'unsubmitted_warnings': 'send_unsubmitted_warnings',
    'deadline_results': 'send_deadline_results',
    'attendance_csv': 'send_attendance_csv',
    'followup_reminders': 'send_followup_reminders',
    'course_payment_check': 'check_course_payments',
}


def _get_job_func(job_key: str):
    # Lazy import — modul yuklanish vaqtida handlers.users bilan circular importga tushmaslik uchun
    from handlers.users import scheduled_tasks
    return getattr(scheduled_tasks, JOB_FUNC_NAMES[job_key])

JOB_LABELS = {
    'weekly_report': "📊 Haftalik report",
    'unsubmitted_warnings': "⚠️ Vazifa eslatmasi",
    'deadline_results': "⏰ Deadline natijalari",
    'attendance_csv': "📋 Davomat CSV",
    'followup_reminders': "📞 Followup eslatma",
    'course_payment_check': "💳 Kurs to'lovi muddati",
}

DAY_LABELS = {
    'mon': 'Dushanba', 'tue': 'Seshanba', 'wed': 'Chorshanba',
    'thu': 'Payshanba', 'fri': 'Juma', 'sat': 'Shanba', 'sun': 'Yakshanba',
}
DAY_ORDER = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']

DEFAULT_SCHEDULE = {
    'weekly_report': {'weekdays': 'wed,sun', 'hour': 13, 'minute': 0},
    'unsubmitted_warnings': {'weekdays': 'mon,thu', 'hour': 21, 'minute': 0},
    'deadline_results': {'weekdays': '', 'hour': 21, 'minute': 0},
    'attendance_csv': {'weekdays': 'sun', 'hour': 7, 'minute': 0},
    'followup_reminders': {'weekdays': 'tue,fri', 'hour': 21, 'minute': 0},
    'course_payment_check': {'weekdays': '', 'hour': 9, 'minute': 0},
}


def days_str_to_label(weekdays: str) -> str:
    if not weekdays:
        return "Har kuni"
    codes = [c.strip() for c in weekdays.split(',') if c.strip()]
    if set(codes) == set(DAY_ORDER):
        return "Har kuni"
    return ", ".join(DAY_LABELS.get(c, c) for c in codes)


def _job_id(job_key: str, course_id=None) -> str:
    return f"{job_key}:{course_id or 0}"


def apply_job(job_key: str, weekdays: str, hour: int, minute: int, course_id=None, course_ids=None):
    """Jobni (qayta) rejalashtiradi. weekdays='' bo'lsa har kuni ishlaydi.

    course_id — bu job qaysi kursga tegishli (None = umumiy/standart job).
    course_ids — job ishga tushganda funksiyaga uzatiladigan kurs id lari ro'yxati
    (None = cheklovsiz, barcha kurslar/kursi yo'qlar).
    """
    func = _get_job_func(job_key)
    dow = weekdays if weekdays else '*'
    scheduler.add_job(
        func, "cron", day_of_week=dow, hour=hour, minute=minute,
        id=_job_id(job_key, course_id), replace_existing=True,
        kwargs={'course_ids': course_ids},
    )


def remove_job(job_key: str, course_id=None):
    try:
        scheduler.remove_job(_job_id(job_key, course_id))
    except Exception:
        pass


def reapply_job_key(job_key: str):
    """job_key uchun barcha ScheduleConfig qatorlarini (kurslar + umumiy) o'qib,
    APScheduler joblarini to'liq qayta hisoblab qo'yadi. Har safar shu job_key uchun
    biror kursning yoki umumiy sozlamaning holati o'zgarganda chaqiriladi."""
    from base_app.models import ScheduleConfig, Course

    configs = list(ScheduleConfig.objects.filter(job_key=job_key).select_related('course'))
    course_cfgs = [c for c in configs if c.course_id]
    global_cfg = next((c for c in configs if c.course_id is None), None)

    overridden_course_ids = set()
    for cfg in course_cfgs:
        overridden_course_ids.add(cfg.course_id)
        if cfg.enabled:
            apply_job(job_key, cfg.weekdays, cfg.hour, cfg.minute, course_id=cfg.course_id, course_ids=[cfg.course_id])
        else:
            remove_job(job_key, course_id=cfg.course_id)

    if global_cfg is None:
        d = DEFAULT_SCHEDULE[job_key]
        weekdays, hour, minute, enabled = d['weekdays'], d['hour'], d['minute'], True
    else:
        weekdays, hour, minute, enabled = global_cfg.weekdays, global_cfg.hour, global_cfg.minute, global_cfg.enabled

    if enabled:
        if overridden_course_ids:
            remaining_ids = list(
                Course.objects.filter(is_active=True).exclude(id__in=overridden_course_ids).values_list('id', flat=True)
            )
            apply_job(job_key, weekdays, hour, minute, course_id=None, course_ids=remaining_ids)
        else:
            apply_job(job_key, weekdays, hour, minute, course_id=None, course_ids=None)
    else:
        remove_job(job_key, course_id=None)
