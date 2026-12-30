"""
Scheduled tasks: weekly reports, unsubmitted task warnings, attendance CSV
"""
import aiohttp
import logging
from datetime import datetime, timedelta
import pytz
from data.config import ADMINS, API_BASE_URL
from loader import bot
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from asgiref.sync import sync_to_async
from utils.safe_send_message import safe_send_message
from utils.admin_courses import get_course_recipients

# Logger setup
logger = logging.getLogger(__name__)


# --- Haftalik report ---
async def send_weekly_reports(course_ids=None):
    """Har hafta guruh bo'yicha PDF report yuborish (faqat active mavzu bo'lsa).

    course_ids berilsa — faqat shu kurslarga (yoki kursi yo'q guruhlarga) tegishli
    guruhlar uchun ishlaydi (kurs admini o'ziga xos vaqt belgilaganda ishlatiladi).
    """
    logger.info("📊 Haftalik report yuborish jarayoni boshlandi")
    try:
        from base_app.models import Topic
        from django.db import close_old_connections
        close_old_connections()
        active_count = await sync_to_async(Topic.objects.filter(is_active=True).count)()
        if active_count == 0:
            logger.info("ℹ️ Active mavzular yo'q — haftalik report yuborilmadi")
            return

        timeout = aiohttp.ClientTimeout(total=60)  # 60 sekund timeout
        async with aiohttp.ClientSession(timeout=timeout) as session:
            # Guruhlarni olib kelamiz
            try:
                async with session.get(f"{API_BASE_URL}/groups/") as resp:
                    if resp.status != 200:
                        logger.error(f"❌ API dan guruhlarni olishda xatolik: status={resp.status}")
                        return
                    groups = await resp.json()
                    if course_ids is not None:
                        groups = [
                            g for g in groups
                            if (g.get("course") or {}).get("id") in course_ids
                            or not g.get("course")
                        ]
                    logger.info(f"✅ {len(groups)} ta guruh topildi")
            except Exception as e:
                logger.error(f"❌ API ga ulanishda xatolik: {e}")
                return
            
            success_count = 0
            fail_count = 0
            
            for g in groups:
                chat_id = g.get("telegram_group_id")
                group_id = g["id"]
                group_name = g.get("name", "Noma'lum")

                if not chat_id:
                    logger.warning(f"⚠️ Guruh {group_name} (ID: {group_id}) uchun telegram_group_id yo'q")
                    continue

                try:
                    # PDF reportni olib kelamiz (oxirgi 10 ta topic + umumiy o'rtacha)
                    async with session.get(f"{API_BASE_URL}/reports/{group_id}/weekly/pdf/") as resp:
                        if resp.status == 200:
                            pdf_bytes = await resp.read()
                            await bot.send_document(
                                chat_id,
                                ("weekly_report.pdf", pdf_bytes),
                                caption=f"📊 {group_name} guruhining haftalik hisobot"
                            )
                            success_count += 1
                            logger.info(f"✅ Guruh {group_name} uchun PDF yuborildi")
                        elif resp.status == 404:
                            logger.warning(f"⚠️ Guruh {group_name} uchun PDF topilmadi (404)")
                        else:
                            logger.error(f"❌ Guruh {group_name} uchun PDF olishda xatolik: status={resp.status}")
                            fail_count += 1
                except Exception as e:
                    logger.error(f"❌ Guruh {group_name} uchun PDF yuborishda xatolik: {e}", exc_info=True)
                    fail_count += 1
                    continue
                    
            logger.info(f"📊 Haftalik report yakunlandi: {success_count} muvaffaqiyatli, {fail_count} xatolik")
    except Exception as e:
        logger.error(f"❌ Haftalik report yuborishda critical xatolik: {e}", exc_info=True)
                    

# --- Vazifa topshirmaganlarga eslatma ---
async def send_unsubmitted_warnings(course_ids=None):
    """Active mavzular bo'yicha vazifa topshirmagan studentlarga eslatma yuborish.

    course_ids berilsa — faqat shu kurslarga (yoki kursi yo'q mavzularga) tegishli
    mavzular ko'rib chiqiladi.
    """
    logger.info("⚠️ Vazifa topshirmaganlarga eslatma yuborish jarayoni boshlandi")
    try:
        from base_app.models import Student, Topic, Task
        from django.utils import timezone
        from django.db import close_old_connections
        from django.db.models import Q
        import asyncio

        close_old_connections()

        active_count = await sync_to_async(Topic.objects.filter(is_active=True).count)()
        if active_count == 0:
            logger.info("ℹ️ Active mavzular yo'q — eslatma yuborilmadi")
            return

        # ⚡ OPTIMIZATSIYA: Barcha ma'lumotlarni bitta querysetda prefetch qilamiz
        students = await sync_to_async(list)(
            Student.objects.filter(is_blocked=False)
            .prefetch_related('groups__course')
            .only('id', 'telegram_id', 'full_name', 'phone')
        )

        # Active topiclarni bir marta olamiz — faqat faol kurslar (har student uchun qayta-qayta emas)
        active_topics_qs = Topic.objects.filter(is_active=True, course__is_active=True)
        if course_ids is not None:
            active_topics_qs = active_topics_qs.filter(
                Q(course_id__in=course_ids) | Q(course__isnull=True)
            )
        active_topics = await sync_to_async(list)(
            active_topics_qs
            .select_related('course')
            .only('id', 'title', 'deadline', 'correct_answers', 'course', 'created_at', 'sinov_kodi')
        )
        
        # Har bir topic uchun course ma'lumotlarini oldindan olamiz
        topic_course_map = {}
        course_by_code = {}
        for t in active_topics:
            course = t.course
            if course:
                topic_course_map[t.id] = course.code
                course_by_code[course.code] = course
            else:
                topic_course_map[t.id] = None

        # Admin uchun kurs bo'yicha alohida yig'ma hisobotlar
        course_reports = {}  # course_code -> list of student dicts
        total_students_with_unsubmitted = 0

        for student in students:
            try:
                # Studentning barcha guruhlarini olamiz (prefetch_related ishlatganimiz uchun tez)
                all_groups = student.get_all_groups()
                if not all_groups:
                    continue

                # Student kurslarini yig'amiz, va har bir kurs uchun guruh(lar)ning
                # created_at cutoff'ini aniqlaymiz (yangi guruh eski mavzularni ko'rmasin)
                student_courses = set()
                course_cutoff = {}  # course_code -> datetime cutoff (None = cheklovsiz)
                for grp in all_groups:
                    if grp.course and grp.course.is_active:
                        code = grp.course.code
                        student_courses.add(code)
                        if code not in course_cutoff:
                            course_cutoff[code] = grp.created_at
                        elif grp.created_at is None or (
                            course_cutoff[code] is not None and grp.created_at < course_cutoff[code]
                        ):
                            course_cutoff[code] = grp.created_at

                if not student_courses:
                    continue

                # Student kurslariga mos topiclarni filter qilamiz (client-side, chunki allaqachon cached)
                filtered_topics = [
                    t for t in active_topics
                    if topic_course_map.get(t.id) in student_courses
                    and (
                        course_cutoff.get(topic_course_map.get(t.id)) is None
                        or t.created_at >= course_cutoff[topic_course_map.get(t.id)]
                    )
                ]
                
                # Har bir mavzu uchun vazifa yuborilganini tekshiramiz
                candidates = []
                for topic in filtered_topics:
                    expected_task_type = 'test' if topic.correct_answers else 'assignment'

                    # Task mavjudligini tekshiramiz
                    task_exists = await sync_to_async(
                        Task.objects.filter(
                            student=student,
                            topic=topic,
                            task_type=expected_task_type
                        ).exists
                    )()

                    if not task_exists:
                        candidates.append(topic)

                # `sinov_kodi` orqali saytga bog'langan mavzular — talaba ATTPRO
                # kabi testni saytda (botda emas) yechgan bo'lsa ham, "birinchi
                # ishlagan joyi hisoblanadi" qoidasiga ko'ra bu yerda eslatma
                # bermasligimiz kerak (CLAUDE.md §11, base_app/site_status.py).
                site_done_codes = set()
                candidate_codes = {t.sinov_kodi for t in candidates if t.sinov_kodi}
                if candidate_codes and student.telegram_id:
                    from base_app.site_status import check_sinov_kodi_done
                    site_done_codes = await sync_to_async(check_sinov_kodi_done)(
                        student.telegram_id, candidate_codes
                    )

                unsubmitted = [
                    t for t in candidates
                    if not (t.sinov_kodi and t.sinov_kodi in site_done_codes)
                ]

                if unsubmitted:
                    # Student ma'lumotlari allaqachon prefetch_related orqali olindi
                    student_tg_id = student.telegram_id
                    student_full_name = student.full_name
                    
                    # Xabar uchun ma'lumotlarni to'plamiz (prefetch_related ishlatganimiz uchun tez)
                    # Timezone ni local vaqtga o'tkazish
                    import pytz
                    local_tz = pytz.timezone('Asia/Tashkent')
                    
                    unsubmitted_info = [
                        {
                            'title': t.title,
                            'deadline': t.deadline.astimezone(local_tz) if t.deadline else None
                        }
                        for t in unsubmitted
                    ]
                    
                    msg = f"⚠️ Siz {len(unsubmitted)} ta mavzu bo'yicha vazifa topshirmagansiz!\n"
                    msg += "\n".join([
                        f"- {info['title']}" + (f" (Deadline: {info['deadline'].strftime('%d.%m.%Y %H:%M')})" if info['deadline'] else "")
                        for info in unsubmitted_info
                    ])
                    await safe_send_message(student_tg_id, msg)
                    logger.info(f"✅ Student {student_full_name} ({student_tg_id}) ga eslatma yuborildi")

                    # Har bir mavzuni o'z kursi bo'yicha alohida hisobotga qo'shamiz
                    per_course_topics = {}
                    for t, info in zip(unsubmitted, unsubmitted_info):
                        code = topic_course_map.get(t.id)
                        per_course_topics.setdefault(code, []).append(info)

                    for code, infos in per_course_topics.items():
                        course_reports.setdefault(code, []).append({
                            'full_name': student_full_name,
                            'telegram_id': student_tg_id,
                            'phone': student.phone,
                            'unsubmitted_count': len(infos),
                            'unsubmitted_info': infos,
                        })
                    total_students_with_unsubmitted += 1
            except Exception as e:
                logger.error(f"⚠️ Student {student.telegram_id} uchun eslatma yuborishda xatolik: {e}", exc_info=True)
                continue

        # ✨ Har bir kurs uchun alohida yig'ma hisobot — faqat o'sha kurs admin(lar)iga
        if course_reports:
            import io
            from aiogram.types import InputFile
            from datetime import datetime as dt

            for code, students_list in course_reports.items():
                course = course_by_code.get(code)
                course_label = course.name if course else (code or "Noma'lum kurs")

                lines = [f"Vazifa topshirmaganlar — {course_label} — {dt.now().strftime('%d.%m.%Y %H:%M')}\n"]
                lines.append(f"Jami: {len(students_list)} ta student\n")
                lines.append("=" * 50 + "\n")
                for idx, s in enumerate(students_list, 1):
                    phone_str = s['phone'] if s['phone'] else "—"
                    lines.append(f"{idx}. {s['full_name']}\n")
                    lines.append(f"   Telegram: {s['telegram_id']} | Tel: {phone_str}\n")
                    lines.append(f"   Topshirilmagan: {s['unsubmitted_count']} ta\n")
                    for info in s['unsubmitted_info']:
                        deadline_str = f" (Deadline: {info['deadline'].strftime('%d.%m.%Y %H:%M')})" if info['deadline'] else ""
                        lines.append(f"   - {info['title']}{deadline_str}\n")
                    lines.append("\n")

                file_content = "".join(lines).encode("utf-8")
                caption = f"🚨 {course_label} — Vazifa topshirmaganlar: <b>{len(students_list)} ta</b>"

                for admin_id in get_course_recipients(course):
                    try:
                        admin_id_int = int(admin_id)
                        file_obj = io.BytesIO(file_content)
                        file_obj.name = f"topshirmaganlar_{code or 'na'}_{dt.now().strftime('%Y%m%d')}.txt"
                        await bot.send_document(admin_id_int, InputFile(file_obj, filename=file_obj.name),
                                                caption=caption, parse_mode="HTML")
                        logger.info(f"✅ Admin {admin_id} ga {course_label} fayl hisobot yuborildi")
                    except Exception as e:
                        logger.error(f"⚠️ Admin {admin_id} ga fayl yuborishda xatolik: {e}", exc_info=True)

        logger.info(f"⚠️ Vazifa topshirmaganlarga eslatma yakunlandi: {total_students_with_unsubmitted} student uchun hisobot yuborildi")
    except Exception as e:
        logger.error(f"❌ Eslatma yuborishda critical xatolik: {e}", exc_info=True)


# --- Deadline tugaganda batafsil javoblarni yuborish ---
async def send_deadline_results(course_ids=None):
    """Deadline tugagan mavzular uchun test yechgan talabalar batafsil natijalarni oladi.

    course_ids berilsa — faqat shu kurslarga (yoki kursi yo'q mavzularga) tegishli
    mavzular ko'rib chiqiladi.
    """
    logger.info("📊 Deadline tugagan mavzular uchun batafsil natijalar yuborish boshlandi")
    try:
        from base_app.models import Topic, Task
        from django.utils import timezone
        from django.db import close_old_connections
        from django.db.models import Q
        from datetime import datetime, timedelta
        import re
        import pytz

        close_old_connections()

        # Bugunning boshidan oxirigacha deadline tugagan topiclarni topamiz
        local_tz = pytz.timezone('Asia/Tashkent')
        now_local = timezone.now().astimezone(local_tz)
        today_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        today_end = now_local.replace(hour=23, minute=59, second=59, microsecond=999999)

        # Deadline bugun tugagan mavzularni olamiz
        expired_topics_qs = Topic.objects.filter(
            deadline__gte=today_start,
            deadline__lte=today_end,
            correct_answers__isnull=False  # Faqat test mavzulari
        ).exclude(correct_answers={}).select_related('course')
        # Yopilgan (arxiv) kurs mavzulari bo'yicha hisobot yuborilmaydi
        expired_topics_qs = expired_topics_qs.filter(Q(course__is_active=True) | Q(course__isnull=True))
        if course_ids is not None:
            expired_topics_qs = expired_topics_qs.filter(
                Q(course_id__in=course_ids) | Q(course__isnull=True)
            )
        expired_topics = await sync_to_async(list)(expired_topics_qs)

        if not expired_topics:
            logger.info("ℹ️ Bugun deadline tugagan mavzular yo'q")
            return

        logger.info(f"📋 {len(expired_topics)} ta mavzuda deadline bugun tugadi")

        total_sent = 0
        total_errors = 0
        # Kurs bo'yicha alohida hisobot uchun: course_code -> {course, sent, errors, topics}
        course_stats = {}

        for topic in expired_topics:
            topic_id = topic.id
            topic_title = topic.title
            correct_answers = topic.correct_answers
            course = topic.course
            course_code = course.code if course else None
            stats = course_stats.setdefault(course_code, {'course': course, 'sent': 0, 'errors': 0, 'topics': 0})
            stats['topics'] += 1

            logger.info(f"🔍 {topic_title} mavzusi uchun natijalarni yuborish...")
            
            # Bu mavzu bo'yicha test javoblarini yuborgan studentlarni topamiz 
            # FAQAT deadline tugamasidan oldin yuborgan talabalar uchun
            # (deadline dan keyin yechganlar allaqachon batafsil javoblarni ko'rgan)
            tasks = await sync_to_async(list)(
                Task.objects.filter(
                    topic_id=topic_id,
                    task_type='test',
                    test_answers__isnull=False,
                    submitted_at__lte=topic.deadline  # Faqat deadline dan oldin yuborgan
                ).exclude(test_answers='')
                .select_related('student')
                .only('id', 'test_code', 'test_answers', 'student__telegram_id', 'student__full_name', 'submitted_at')
            )
            
            if not tasks:
                logger.info(f"  ℹ️ {topic_title} uchun test javoblari topilmadi")
                continue
            
            logger.info(f"  📤 {len(tasks)} ta talabaga natija yuborilmoqda...")
            
            for task in tasks:
                try:
                    student_telegram_id = task.student.telegram_id
                    test_code = task.test_code
                    user_answer = task.test_answers
                    submitted_at = task.submitted_at
                    
                    # To'g'ri javoblarni topamiz
                    if test_code not in correct_answers:
                        logger.warning(f"  ⚠️ Test kod {test_code} uchun to'g'ri javob topilmadi")
                        continue
                    
                    correct = correct_answers[test_code].lower().strip()
                    user_answer = user_answer.lower().strip()
                    
                    # Parse admin correct answers
                    correct_answers_list = []
                    has_numbers = bool(re.search(r'\d', correct))
                    
                    if has_numbers:
                        for match in re.finditer(r'\d+([a-zx]+)', correct):
                            answers = match.group(1)
                            if answers == 'x':
                                correct_answers_list.append(['x'])
                            else:
                                correct_answers_list.append(list(answers))
                    elif re.match(r'^[a-zx]+$', correct):
                        correct_answers_list = [[ch] for ch in correct]
                    else:
                        filtered = ''.join(ch for ch in correct if ch.isalpha() or ch == 'x')
                        correct_answers_list = [[ch] for ch in filtered]
                    
                    # Parse student answers
                    student_answers_list = []
                    has_numbers_student = bool(re.search(r'\d', user_answer))
                    
                    if has_numbers_student:
                        for match in re.finditer(r'\d+([a-zx])', user_answer):
                            student_answers_list.append(match.group(1))
                    elif re.match(r'^[a-zx]+$', user_answer):
                        student_answers_list = list(user_answer)
                    else:
                        filtered = ''.join(ch for ch in user_answer if ch.isalpha() or ch == 'x')
                        student_answers_list = list(filtered)
                    
                    if len(correct_answers_list) != len(student_answers_list):
                        logger.warning(f"  ⚠️ Javoblar soni mos kelmaydi: {test_code}")
                        continue
                    
                    # Batafsil natijalarni tayyorlash
                    correct_count = 0
                    total_count = len(correct_answers_list)
                    result_text = f"📊 {topic_title} - Batafsil natijalar:\n\n"
                    result_text += f"🗓 <b>Deadline tugadi!</b> Sizning natijalaringiz:\n\n"
                    
                    for i in range(total_count):
                        student_ans = student_answers_list[i]
                        correct_ans_list = correct_answers_list[i]
                        
                        if student_ans in correct_ans_list:
                            result_text += f"{i+1}. ✅ {student_ans.upper()}\n"
                            correct_count += 1
                        else:
                            valid_answers = '/'.join([a.upper() for a in correct_ans_list])
                            result_text += f"{i+1}. ❌ {student_ans.upper()} (To'g'ri: {valid_answers})\n"
                    
                    percentage = (correct_count / total_count * 100) if total_count > 0 else 0
                    result_text += f"\n📈 Natija: {correct_count}/{total_count} ({percentage:.1f}%)"
                    
                    # Deadline dan oldin topshirgan (chunki filter qilganimiz)
                    result_text += f"\n⏰ Siz testni deadline tugamasidan oldin topshirgansiz."
                    final_grade = correct_count
                    result_text += f"\n🎯 Ball: {final_grade}/{total_count}"
                    
                    # Userga yuborish
                    await safe_send_message(student_telegram_id, result_text, parse_mode="HTML")
                    total_sent += 1
                    stats['sent'] += 1

                except Exception as e:
                    logger.error(f"  ❌ Student {student_telegram_id} ga natija yuborishda xatolik: {e}", exc_info=True)
                    total_errors += 1
                    stats['errors'] += 1
                    continue
            
            logger.info(f"  ✅ {topic_title} uchun natijalar yuborildi")
        
        logger.info(f"📊 Deadline natijalarini yuborish yakunlandi: {total_sent} yuborildi, {total_errors} xato")

        # Adminga hisobot — har bir kurs uchun alohida, faqat o'sha kurs admin(lar)iga
        for course_code, stats in course_stats.items():
            if stats['sent'] == 0:
                continue
            course = stats['course']
            course_label = course.name if course else "Noma'lum kurs"
            report_msg = (
                f"📊 <b>Deadline natijalar hisobot — {course_label}</b>\n\n"
                f"📤 Yuborilgan: {stats['sent']}\n"
                f"❌ Xatolar: {stats['errors']}\n"
                f"📋 Mavzular: {stats['topics']}"
            )
            for admin_id in get_course_recipients(course):
                try:
                    await bot.send_message(int(admin_id), report_msg, parse_mode="HTML")
                except Exception as e:
                    logger.error(f"⚠️ Admin {admin_id} ga hisobot yuborishda xatolik: {e}")

    except Exception as e:
        logger.error(f"❌ Deadline natijalarini yuborishda critical xatolik: {e}", exc_info=True)


# ─── Har 2 kunda 21:00 — followup eslatma ────────────────────────────────────

async def send_followup_reminders(course_ids=None):
    """Qo'ng'iroq qilingan lekin hali vazifa bajarmaganlar haqida eslatma.

    course_ids berilsa — faqat shu kurslarga ro'yxatdan o'tgan (yoki kursi
    belgilanmagan) studentlar va shu kurslarning active mavzulari hisobga olinadi.
    """
    logger.info("📞 Followup eslatmalari tekshirish boshlandi")
    try:
        from base_app.models import FollowUp, Task, Topic
        from django.db import close_old_connections
        from django.db.models import Q
        close_old_connections()

        # Barcha qo'ng'iroq qilingan followuplar (bloklangan studentlar tashqari)
        followups_qs = FollowUp.objects.filter(
            called_at__isnull=False, student__is_blocked=False
        ).select_related('student', 'student__registered_course')
        # Yakunlangan (is_active=False) kurs talabalariga eslatma yuborilmaydi
        followups_qs = followups_qs.filter(
            Q(student__registered_course__is_active=True) | Q(student__registered_course__isnull=True)
        )
        if course_ids is not None:
            followups_qs = followups_qs.filter(
                Q(student__registered_course_id__in=course_ids) | Q(student__registered_course__isnull=True)
            )
        followups = await sync_to_async(list)(followups_qs)

        if not followups:
            logger.info("ℹ️ Hech qanday followup yozuvi yo'q")
            return

        # Active topiclar IDlari
        active_topics_qs = Topic.objects.filter(is_active=True, course__is_active=True)
        if course_ids is not None:
            active_topics_qs = active_topics_qs.filter(
                Q(course_id__in=course_ids) | Q(course__isnull=True)
            )
        topic_rows = await sync_to_async(
            lambda: list(active_topics_qs.values_list('id', 'course_id'))
        )()
        active_topic_ids = [t[0] for t in topic_rows]

        if not active_topic_ids:
            logger.info("ℹ️ Active mavzular yo'q")
            return

        import pytz
        local_tz = pytz.timezone('Asia/Tashkent')

        still_not_done = []
        for fu in followups:
            submitted_ids = await sync_to_async(
                lambda s=fu.student: set(
                    Task.objects.filter(student=s, topic_id__in=active_topic_ids).values_list('topic_id', flat=True)
                )
            )()
            # Talabaga faqat o'z kursining mavzulari hisoblanadi (kursi yo'q bo'lsa — hammasi)
            rc = fu.student.registered_course_id
            own_ids = {tid for tid, cid in topic_rows if rc is None or cid == rc or cid is None}
            unsubmitted_count = len(own_ids - submitted_ids)
            if unsubmitted_count >= 3:
                from django.utils import timezone as tz
                days_since = (tz.now() - fu.called_at).days
                still_not_done.append({
                    'name': fu.student.full_name,
                    'phone': fu.student.phone or '—',
                    'days_since': days_since,
                    'unsubmitted_count': unsubmitted_count,
                    'note': fu.note,
                    'called_at': fu.called_at.astimezone(local_tz).strftime('%d.%m.%Y'),
                    'course': fu.student.registered_course,
                })

        if not still_not_done:
            logger.info("✅ Barcha qo'ng'iroq qilingan talabalar vazifa bajardi")
            return

        # Kurs bo'yicha guruhlab, har biriga alohida yuboramiz (kursi bo'lmaganlar umumiy admin(lar)ga)
        by_course = {}
        for item in still_not_done:
            course = item['course']
            code = course.id if course else None
            by_course.setdefault(code, {'course': course, 'items': []})['items'].append(item)

        for code, group in by_course.items():
            course = group['course']
            items = group['items']
            course_label = course.name if course else "Kursi noma'lum"

            msg = f"📞 <b>Ogohlantirish eslatmasi — {course_label}</b>\n\n"
            msg += f"Qo'ng'iroq qilingan, lekin hali vazifa bajarmaganlar:\n\n"
            for i, item in enumerate(items, 1):
                msg += f"{i}. <b>{item['name']}</b>\n"
                msg += f"   📞 Tel: {item['phone']}\n"
                msg += f"   ⏰ {item['days_since']} kun oldin qo'ng'iroq qilingan ({item['called_at']})\n"
                msg += f"   📚 Topshirilmagan: {item['unsubmitted_count']} ta\n"
                if item['note']:
                    msg += f"   📝 {item['note']}\n"
                msg += "\n"
            msg += f"Jami: <b>{len(items)} ta</b>\n"
            msg += f"\n🔗 Sahifa: http://vazifa.matematikapro.uz/followup/"

            for admin_id in get_course_recipients(course):
                try:
                    await bot.send_message(int(admin_id), msg, parse_mode="HTML")
                    logger.info(f"✅ Admin {admin_id} ga followup eslatma yuborildi")
                except Exception as e:
                    logger.error(f"⚠️ Admin {admin_id} ga followup eslatma yuborishda xatolik: {e}")

        logger.info(f"📞 Followup eslatma yakunlandi: {len(still_not_done)} ta talaba")
    except Exception as e:
        logger.error(f"❌ Followup eslatma yuborishda critical xatolik: {e}", exc_info=True)


# ─── Yakshanba 07:00 — haftalik davomat CSV ───────────────────────────────────

async def send_attendance_csv(course_ids=None):
    """Haftalik davomat hisobotini CSV ko'rinishda adminga yuboradi (Dush–Shan)"""
    # Diqqat: davomat sessiyalari hech qanday kursga bog'lanmagan (AttendanceSession
    # umumiy), shuning uchun bu hisobot hozircha kurs bo'yicha bo'linmaydi — hammasi
    # ADMINS (superadminlar)ga yuboriladi. course_ids qabul qilinadi (chaqiruv
    # birligi uchun), lekin e'tiborga olinmaydi.
    logger.info("📋 Haftalik davomat CSV yuborish boshlandi")
    try:
        tz = pytz.timezone("Asia/Tashkent")
        today = datetime.now(tz)
        # Yakshanba: oxirgi 7 kunni olish (Dush–Shan)
        from_dt = (today - timedelta(days=6)).strftime("%Y-%m-%d")
        to_dt = today.strftime("%Y-%m-%d")

        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                f"{API_BASE_URL}/attendance/csv/",
                params={"from": from_dt, "to": to_dt},
            ) as resp:
                if resp.status == 200:
                    csv_bytes = await resp.read()
                    filename = f"davomat_{from_dt}_{to_dt}.csv"
                    caption = (
                        f"📋 <b>Haftalik davomat hisobot</b>\n"
                        f"📅 {from_dt} — {to_dt}"
                    )
                    for admin_id in ADMINS:
                        try:
                            await bot.send_document(
                                int(admin_id),
                                (filename, csv_bytes),
                                caption=caption,
                                parse_mode="HTML",
                            )
                            logger.info(f"✅ Admin {admin_id} ga davomat CSV yuborildi")
                        except Exception as e:
                            logger.error(f"⚠️ Admin {admin_id} ga CSV yuborishda xatolik: {e}")
                else:
                    logger.error(f"❌ CSV olishda xatolik: status={resp.status}")
    except Exception as e:
        logger.error(f"❌ Davomat CSV yuborishda critical xatolik: {e}", exc_info=True)


# ─── Har kuni — bot-to'lovli kurslarda muddat nazorati ────────────────────

async def check_course_payments(course_ids=None):
    """payment_mode='bot' kurslarda: muddat tugashiga 3 kun qolganda ogohlantirish,
    muddat (access_until/extended_until'dan kechrogi) tugaganda guruh+kanaldan
    avtomatik chiqarish (kick+unban — keyin to'lasa qayta qo'shiladi)."""
    logger.info("💳 Kurs to'lovi muddatlarini tekshirish boshlandi")
    try:
        from base_app.models import PaymentPlan, CourseMembership
        from django.db import close_old_connections
        from django.db.models import Q
        from django.utils import timezone
        close_old_connections()

        today = timezone.now().date()
        warn_date = today + timedelta(days=3)
        warn_date_1 = today + timedelta(days=1)

        # DIQQAT: bu yerda barcha guruhga biriktirilgan studentlarga ommaviy
        # PaymentPlan YARATILMAYDI (avval shunday edi, olib tashlandi) — chunki
        # bu haqiqiy to'lov niyati bildirmagan (hech qachon 💳 To'lovlarimni
        # ochmagan) studentlarni ham "Jami/To'lamagan" statistikasiga (dashboard)
        # qo'shib, raqamlarni ma'nosiz shishirar edi. Kirish nazorati
        # (has_valid_course_access) PaymentPlan yo'qligida ham to'g'ri ishlaydi
        # (reja yo'q = kirish yo'q), shuning uchun bu shart emas edi. Reja endi
        # faqat HAQIQIY holatlarda yaratiladi: student 💳 To'lovlarimni ochganda
        # (payment_handlers.py::_get_plan) yoki admin dashboardda qo'lda
        # belgilaganda.

        plans_qs = PaymentPlan.objects.filter(
            course__payment_mode='bot', course__is_active=True
        ).select_related('student', 'course', 'stream').prefetch_related('payments')
        if course_ids is not None:
            plans_qs = plans_qs.filter(Q(course_id__in=course_ids))
        plans = await sync_to_async(list)(plans_qs)

        checked = 0
        warned = 0
        removed = 0

        for plan in plans:
            # Tekin (total_amount=0) yoki to'liq to'langan reja ('complete') —
            # ogohlantirilmaydi ham, chiqarilmaydi ham. (payments prefetch qilingan,
            # shuning uchun status() async kontekstda qo'shimcha so'rov qilmaydi.)
            if plan.status() == 'complete':
                continue
            deadline = plan.effective_deadline()
            if not deadline:
                continue
            checked += 1

            # Kurs hali boshlanmagan — bot nazorati kurs boshlanish kunidan boshlanadi
            plan_start = plan.start_date()
            if plan_start and today < plan_start:
                continue

            membership, _ = await sync_to_async(CourseMembership.objects.get_or_create)(
                student=plan.student, course=plan.course
            )
            if membership.status != 'active':
                continue

            if deadline < today:
                # Talaba kursning bir nechta guruhida bo'lishi mumkin — hammasidan chiqariladi
                group_ids = await sync_to_async(
                    lambda p=plan: list(p.student.groups.filter(course=p.course, stream=p.stream)
                                        .exclude(telegram_group_id__isnull=True)
                                        .values_list('telegram_group_id', flat=True))
                )()
                for gid in group_ids:
                    try:
                        await bot.ban_chat_member(gid, int(plan.student.telegram_id))
                        await bot.unban_chat_member(gid, int(plan.student.telegram_id), only_if_banned=True)
                        membership.group_left_at = timezone.now()
                    except Exception as e:
                        logger.warning(f"⚠️ {plan.student.telegram_id} ni guruhdan ({gid}) chiqarishda xatolik: {e}")
                channel_ids = await sync_to_async(
                    lambda p=plan: list(p.course.channels.filter(stream=p.stream).values_list('telegram_id', flat=True)))()
                for ch_id in channel_ids:
                    try:
                        await bot.ban_chat_member(ch_id, int(plan.student.telegram_id))
                        await bot.unban_chat_member(ch_id, int(plan.student.telegram_id), only_if_banned=True)
                        membership.channel_left_at = timezone.now()
                    except Exception as e:
                        logger.warning(f"⚠️ {plan.student.telegram_id} ni kanaldan ({ch_id}) chiqarishda xatolik: {e}")

                membership.status = 'removed_unpaid'
                await sync_to_async(membership.save)(
                    update_fields=['status', 'group_left_at', 'channel_left_at', 'updated_at']
                )
                await safe_send_message(
                    plan.student.telegram_id,
                    f"❌ To'lov muddati tugagani uchun {plan.course.name} kursi guruhi/kanalidan chiqarildingiz.\n"
                    f"💳 To'lovlarim bo'limidan to'lovni davom ettirsangiz, qayta qo'shilasiz.",
                )
                removed += 1

            elif deadline in (warn_date, warn_date_1):
                days_left = (deadline - today).days  # 3 yoki 1
                field = 'warned_at' if days_left == 3 else 'warned_1d_at'
                last = getattr(membership, field)
                if last and timezone.localtime(last).date() == today:
                    continue
                await safe_send_message(
                    plan.student.telegram_id,
                    f"⚠️ {plan.course.name} kursidagi to'lov muddatingiz {deadline.strftime('%d.%m.%Y')} sanasida tugaydi ({days_left} kun qoldi).\n"
                    f"Aks holda guruh va kanaldan chiqarilasiz. 💳 To'lovlarim bo'limidan yoki operator orqali to'lovni davom ettiring.",
                )
                setattr(membership, field, timezone.now())
                await sync_to_async(membership.save)(update_fields=[field])
                warned += 1

        logger.info(f"💳 Kurs to'lovi tekshiruvi yakunlandi: {checked} tekshirildi, {warned} ogohlantirildi, {removed} chiqarildi")
    except Exception as e:
        logger.error(f"❌ Kurs to'lovi muddatlarini tekshirishda xatolik: {e}", exc_info=True)
