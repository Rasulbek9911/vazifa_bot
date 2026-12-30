"""Signallar.

registered_course ni yangilash: talaba ro'yxatdan o'tgan kursi yopilgan (is_active=False)
bo'lsa va u faol kursning guruhiga biriktirilsa, registered_course shu yangi kursga o'tadi.
Faol (yoki bo'sh) registered_course'ga TEGILMAYDI — hozirgi kurslarga ta'sir qilmaydi.

Ball push: Attendance (davomat) va Task (vazifa/test) saqlanganda markaziy ball
tizimiga (matematikapro.uz /api/ball/event/) fon oqimida hodisa yuboriladi.
"""
from django.db.models.signals import m2m_changed, post_save
from django.dispatch import receiver

from .models import Attendance, Group, Payment, PaymentPlan, Student, Task


@receiver(m2m_changed, sender=Student.groups.through)
def retarget_registered_course(sender, instance, action, reverse, pk_set, **kwargs):
    if action != 'post_add' or not pk_set:
        return
    if reverse:  # group.enrolled_students.add(student, ...)
        group = instance
        if not group.course_id or not group.course.is_active:
            return
        students = Student.objects.filter(
            id__in=pk_set, registered_course__isnull=False, registered_course__is_active=False,
        )
        students.update(registered_course_id=group.course_id)
    else:  # student.groups.add(group, ...)
        student = instance
        rc = student.registered_course
        if rc is None or rc.is_active:
            return
        new = (
            Group.objects.filter(id__in=pk_set, course__is_active=True, course__isnull=False)
            .order_by('id').values_list('course_id', flat=True).first()
        )
        if new:
            Student.objects.filter(pk=student.pk).update(registered_course_id=new)


@receiver(post_save, sender=Payment)
def book_bonus_on_payment(sender, instance, **kwargs):
    """To'lov saqlanganda (yangi yoki tahrirlangan) — to'lovlar YIG'INDISI kurs narxining 50% va
    undan ko'pi bo'lsa talaba kitob ro'yxatiga tushadi (bo'lib-bo'lib to'lasa ham)."""
    from .books import sync_book_bonus
    sync_book_bonus(instance.plan)


@receiver(post_save, sender=PaymentPlan)
def book_bonus_on_plan(sender, instance, **kwargs):
    """Reja narxi o'zgarsa (masalan chegirma) — 50% sharti qayta tekshiriladi."""
    from .books import sync_book_bonus
    sync_book_bonus(instance)


# ─────────────────────── Markaziy ball tizimi (push) ───────────────────────
# Faqat faol kurs a'zolari ball oladi — bu SAYT tomonida (/api/ball/event/)
# tekshiriladi. event_key idempotent: dublikat ball bermaydi.

@receiver(post_save, sender=Attendance)
def ball_push_on_attendance(sender, instance, created, **kwargs):
    """Davomat belgilanganda: har dars (sessiya) uchun +2 ball."""
    if not created:
        return
    try:
        from .ball_push import push_event
        tg = instance.student.telegram_id
        if tg:
            push_event(
                tg, "davomat", f"davomat:{tg}:{instance.session_id}",
                rule="davomat", test_name=f"Davomat ({instance.session.code})",
            )
    except Exception:
        import logging
        logging.getLogger(__name__).exception("ball_push_on_attendance xatosi")


@receiver(post_save, sender=Student)
def ball_push_on_student_location(sender, instance, **kwargs):
    """Student saqlanganda (ro'yxatdan o'tish/tahrir) viloyat/tuman markaziy
    ball tizimiga (sayt BallJami) sinxronlanadi — hudud bo'yicha reyting uchun."""
    if not instance.telegram_id or not (instance.viloyat or instance.tuman):
        return
    try:
        from .ball_push import push_location
        push_location(instance.telegram_id, instance.viloyat, instance.tuman)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("ball_push_on_student_location xatosi")


@receiver(post_save, sender=Task)
def ball_push_on_task(sender, instance, **kwargs):
    """Vazifa/test baholanganda: +5 + har to'g'ri/baho uchun 1 ball (mavzuga 1 marta).

    task_type='test'       → manba 'vazifa_bot' (alohida test)
    task_type='assignment' → manba 'uyga_vazifa'
    grade (0-55) = test to'g'ri javoblari soni yoki admin bahosi.
    grade None bo'lsa (hali baholanmagan) — o'tkazib yuboriladi.
    """
    if instance.grade is None:
        return
    try:
        from .ball_push import push_event
        tg = instance.student.telegram_id
        if not tg:
            return
        manba = "uyga_vazifa" if instance.task_type == "assignment" else "vazifa_bot"
        # Haqiqiy savol soni (ilgari 55 ga qotib qolgan edi → Ballarim'da "30/55"
        # kabi noto'g'ri ko'rinardi). Testda topic savollari sonini hisoblaymiz.
        total = None
        if instance.task_type == "test":
            try:
                from .vazifa_webapp_views import _topic_question_count
                total = _topic_question_count(instance.topic)
            except Exception:
                total = None
        push_event(
            tg, manba, f"vztask:{tg}:{instance.topic_id}:{instance.task_type}",
            rule="entry_plus_1", correct=instance.grade, total=total,
            test_name=instance.topic.title,
            sinov_kodi=getattr(instance.topic, "sinov_kodi", None),
        )
    except Exception:
        import logging
        logging.getLogger(__name__).exception("ball_push_on_task xatosi")
