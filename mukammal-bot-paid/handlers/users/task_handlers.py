"""
Task submission handlers: task sending, topic selection, file upload
Single group with approval link (200 user limit, excluding admins/owners/bots)
"""
from aiogram import types
import aiohttp
import re
import json
import time
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters import Text, Command
from data.config import ADMINS, API_BASE_URL
from loader import dp, bot
from states.task_state import TaskState
from keyboards.default.vazifa_keyboard import build_vazifa_keyboard
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from filters.is_private import IsPrivate
from filters.is_any_admin import IsAnyAdmin
from utils.course_guard import course_guard_message
from utils.permissions import is_course_admin_id
from utils.admin_courses import get_admin_course_ids


# General channel/group ID is configured in data.config


@dp.message_handler(IsPrivate(), Text(equals="📝 Test yuborish"))
async def send_test(message: types.Message, state: FSMContext):
    await state.update_data(task_type="test")
    # ✨ YANGI: Avvali course_type tanlash
    await _ask_course_type(message, state, "📝 Test")

async def _ask_course_type(message: types.Message, state: FSMContext, task_name: str):
    """Course type (milliy_sert / attestatsiya) tanlash"""
    telegram_id = message.from_user.id
    
    # Adminlarni tekshirish - adminlar vazifa yubormaydi
    if str(telegram_id) in ADMINS:
        await message.answer("ℹ️ Adminlar vazifa yubora olmaydi.")
        return

    guard_msg = await course_guard_message()
    if guard_msg:
        await message.answer(guard_msg)
        return

    # Studentni tekshirish
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/students/{telegram_id}/") as resp:
            if resp.status != 200:
                await message.answer(
                    "❌ Siz ro'yxatdan o'tmagansiz!\n\n"
                    "📝 /start ni bosib ro'yxatdan o'ting."
                )
                return
            student_data = await resp.json()
            
            # ✨ YANGI: Studentning barcha guruhlarini olamiz
            from base_app.models import Student
            from asgiref.sync import sync_to_async
            
            @sync_to_async
            def get_student_groups_and_courses(telegram_id):
                """Student guruh va kurslarini olish (async-safe)"""
                student_obj = Student.objects.get(telegram_id=telegram_id)
                if student_obj.is_blocked:
                    return 'blocked', None
                all_groups = student_obj.get_all_groups()

                if not all_groups:
                    return None, None

                # Faqat FAOL kursga tegishli guruhlarga a'zolik talab qilinadi.
                # Eski/o'chirilgan (nofaol kurs yoki kursi yo'q) guruhlar tekshiruvdan
                # chiqariladi — aks holda student allaqachon yopilgan guruhga
                # qo'shilishni talab qilib, vazifa yubora olmay qoladi.
                active_groups = [g for g in all_groups if g.course and g.course.is_active]

                if not active_groups:
                    return None, None

                student_courses = set()
                for grp in active_groups:
                    student_courses.add(grp.course.code)

                return list(active_groups), list(student_courses)

            all_groups, student_courses = await get_student_groups_and_courses(telegram_id)

            if all_groups == 'blocked':
                await message.answer(
                    "🚫 Sizning akkauntingiz bloklangan.\n\n"
                    "Qo'shimcha ma'lumot uchun admin bilan bog'laning."
                )
                return
            
            if all_groups is None:
                await message.answer(
                    "❌ Sizga guruh biriktirilmagan!\n\n"
                    "📝 /start ni bosib qayta ro'yxatdan o'ting."
                )
                return
            
            if not student_courses:
                await message.answer("❌ Sizning kurs turi aniqlanmadi!")
                return
    
    # Student ma'lumotlarini saqla va davom et
    await state.update_data(
        student_data=student_data,
        student_courses=student_courses,  # Ko'p kurs
        all_groups=all_groups
    )
    
    # Guruhga qo'shilganligini tekshirish
    await _check_group_and_send_topics(message, state, task_name)

async def _check_group_and_send_topics(message: types.Message, state: FSMContext, task_name: str):
    """Guruhga qo'shilganligini tekshir va mavzularni yuborish"""
    telegram_id = message.from_user.id
    data = await state.get_data()
    
    student_data = data.get("student_data", {})
    all_groups = data.get("all_groups", [])
    student_courses = data.get("student_courses", [])
    
    # ✨ YANGI: Har bir guruhga qo'shilganligini tekshirish
    not_joined_groups = []
    kicked_from_groups = []
    
    for group_obj in all_groups:
        if not group_obj.telegram_group_id:
            continue
            
        try:
            bot_info = await bot.get_me()
            bot_member = await bot.get_chat_member(group_obj.telegram_group_id, bot_info.id)
            
            if bot_member.status in ["administrator", "creator"]:
                group_member = await bot.get_chat_member(group_obj.telegram_group_id, telegram_id)
                
                if group_member.status == "kicked":
                    kicked_from_groups.append(group_obj)
                elif group_member.status not in ["member", "administrator", "creator"]:
                    not_joined_groups.append(group_obj)
            else:
                not_joined_groups.append(group_obj)
        except Exception as e:
            print(f"❌ Guruh {group_obj.name} membership tekshiruvida xatolik: {e}")
            not_joined_groups.append(group_obj)
    
    # Agar hech bo'lmasa bitta guruhga qo'shilmagan bo'lsa
    if not_joined_groups or kicked_from_groups:
        from asgiref.sync import sync_to_async
        from base_app.bot_utils import has_valid_course_access

        @sync_to_async
        def _check_access(course):
            from base_app.models import Student
            try:
                student = Student.objects.get(telegram_id=str(telegram_id))
            except Student.DoesNotExist:
                return False
            return has_valid_course_access(student, course)

        @sync_to_async
        def _save_invite_link(group_id, link):
            from base_app.models import Group
            Group.objects.filter(id=group_id).update(invite_link=link)

        @sync_to_async
        def _courses_map(group_ids):
            # grp.course FK'siga to'g'ridan-to'g'ri murojaat qilib bo'lmaydi —
            # all_groups FSM state'da oldindan (select_related'siz) saqlangan,
            # shuning uchun bitta so'rov bilan barcha kurslarni oldindan olamiz.
            from base_app.models import Group
            return {g.id: g.course for g in Group.objects.filter(id__in=group_ids).select_related('course')}

        courses_map = await _courses_map(
            [g.id for g in list(not_joined_groups) + list(kicked_from_groups)]
        )

        # payment_mode='bot' guruhlar uchun: to'lamagan bo'lsa hech qanday link
        # berilmaydi (o'rniga to'lov so'raladi); to'lagan bo'lsa YANGI, faqat
        # bitta odam ishlata oladigan (member_limit=1) link yaratiladi — DOIMIY
        # (Group.invite_link) link BERILMAYDI, chunki u cheksiz marta
        # ishlatilishi/forward qilinishi mumkin. Qo'lda (manual) kurslar uchun
        # eski xatti-harakat (doimiy link, kick bo'lsa admin xabar) o'zgarmaydi.
        bot_unpaid_courses = set()
        join_lines = []
        manual_kicked_groups = []

        for grp in not_joined_groups:
            course = courses_map.get(grp.id)
            if course and course.payment_mode == 'bot':
                if not await _check_access(course):
                    bot_unpaid_courses.add(course.name)
                    continue
                try:
                    invite = await bot.create_chat_invite_link(
                        grp.telegram_group_id, member_limit=1, expire_date=int(time.time()) + 24 * 3600,
                    )
                    join_lines.append(f"❌ {grp.name}\n   🔗 {invite.invite_link}")
                except Exception as e:
                    print(f"❌ {grp.name} uchun 1-martalik link yaratib bo'lmadi: {e}")
                    join_lines.append(f"❌ {grp.name}\n   ⚠️ Havola yaratib bo'lmadi — admin bilan bog'laning")
            else:
                link = grp.invite_link
                if not link and grp.telegram_group_id:
                    try:
                        invite = await bot.create_chat_invite_link(grp.telegram_group_id)
                        link = invite.invite_link
                        await _save_invite_link(grp.id, link)
                    except Exception as e:
                        print(f"❌ {grp.name} uchun invite link yaratib bo'lmadi: {e}")
                join_lines.append(
                    f"❌ {grp.name}\n   🔗 {link}" if link
                    else f"❌ {grp.name}\n   ⚠️ Havola yo'q — admin bilan bog'laning (bot guruhda admin emas)"
                )

        for grp in kicked_from_groups:
            course = courses_map.get(grp.id)
            if course and course.payment_mode == 'bot':
                if not await _check_access(course):
                    bot_unpaid_courses.add(course.name)
                    continue
                try:
                    invite = await bot.create_chat_invite_link(
                        grp.telegram_group_id, member_limit=1, expire_date=int(time.time()) + 24 * 3600,
                    )
                    join_lines.append(f"❌ {grp.name}\n   🔗 {invite.invite_link}")
                except Exception:
                    join_lines.append(f"❌ {grp.name}\n   ⚠️ Havola yaratib bo'lmadi — admin bilan bog'laning")
            else:
                manual_kicked_groups.append(grp)

        msg = ""
        if bot_unpaid_courses:
            courses_text = ", ".join(sorted(bot_unpaid_courses))
            msg += (
                f"❌ <b>{courses_text}</b> guruhiga qo'shilish uchun avval to'lov qilishingiz kerak.\n"
                f"💳 To'lovlarim bo'limidan to'lovni amalga oshiring.\n\n"
            )
        if join_lines:
            msg += "⚠️ Siz ba'zi guruhlarga qo'shilmagansiz:\n\n" + "\n".join(join_lines) + "\n"

        if manual_kicked_groups:
            msg += "\n🚫 Quyidagi guruhlardan chiqarilgansiz:\n"
            for grp in manual_kicked_groups:
                msg += f"   • {grp.name}\n"
            msg += "\n📞 Admin bilan bog'lanib, qayta qo'shilishni so'rang.\n"

            # Adminlarga xabar
            admin_msg = (
                f"🔔 Kicked user qayta guruhlarga qo'shilmoqchi:\n\n"
                f"👤 User: {message.from_user.full_name}\n"
                f"🆔 ID: {telegram_id}\n"
                f"📱 Username: @{message.from_user.username or 'N/A'}\n\n"
                f"🔗 Guruhlar:\n"
            )
            for grp in manual_kicked_groups:
                admin_msg += f"   • {grp.name}\n"
            admin_msg += "\n⚠️ Iltimos, userni guruhlarga qayta qo'shing (unban + invite)."

            for admin_id in ADMINS:
                try:
                    await bot.send_message(int(admin_id), admin_msg)
                except Exception:
                    pass

        if not msg:
            msg = "⚠️ Guruh holatini tekshirishda muammo yuz berdi. Iltimos qaytadan urinib ko'ring yoki admin bilan bog'laning.\n"
        else:
            msg += "\n⚠️ Barcha guruhlarga qo'shilgandan keyin vazifa yuborishingiz mumkin.\n"
        await message.answer(msg, parse_mode="HTML")
        return
    
    # 1️⃣ Mavzularni olish (barcha kurslar uchun)
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/topics/?student_id={telegram_id}") as resp:
            active_topics = await resp.json()
        if not active_topics:
            await message.answer(f"❌ Hozirda siz uchun active mavzu yo'q!")
            return

        # 2️⃣ Student yuborgan vazifalar
        async with session.get(f"{API_BASE_URL}/tasks/?student_id={telegram_id}") as resp:
            submitted_tasks = await resp.json()
    
    # Hozirgi vazifa turini olamiz
    task_type = data.get("task_type", "test")

    # 3️⃣ Faqat shu task_type uchun yuborilgan mavzularni filter qilamiz
    # ✨ YANGI: Barcha kurslar uchun
    submitted_topic_ids = {
        task["topic"]["id"] 
        for task in submitted_tasks 
        if task.get("task_type") == task_type
    }

    # 4️⃣ Faqat yubormagan active mavzularni filter qilamiz (barcha kurslar uchun)
    available_topics = []
    for t in active_topics:
        if t["id"] in submitted_topic_ids:
            continue
        
        # Mavzuning kursini aniqlaymiz
        topic_course_code = t["course"]["code"] if t.get("course") else None
        
        # Agar topic student kurslarida bo'lsa, qo'shamiz
        if topic_course_code in student_courses:
            available_topics.append(t)

    if not available_topics:
        task_name_lower = "test" if task_type == "test" else "mock test"
        await message.answer(f"✅ Siz barcha active mavzular uchun {task_name_lower} yuborgansiz!")
        return

    # ✨ YANGI: Kurs bo'yicha grouping qilamiz
    topics_by_course = {}
    for t in available_topics:
        course_code = t["course"]["code"] if t.get("course") else None
        course_name = t.get("course", {}).get("name") if t.get("course") else ("Milliy Sertifikat" if course_code == "milliy_sert" else "Attestatsiya")

        if course_code not in topics_by_course:
            topics_by_course[course_code] = {
                "name": course_name,
                "topics": []
            }
        topics_by_course[course_code]["topics"].append(t)

    # ✨ YANGI: Agar student bir nechta kursda bo'lsa, avval kursni tanlashni so'raymiz —
    # aks holda bitta kursda mavzular ko'paygani sari ikkinchi kursning mavzulari ro'yxatda pastga tushib ketadi
    if len(topics_by_course) > 1:
        await state.update_data(topics_by_course=topics_by_course, task_name=task_name)
        kb = types.InlineKeyboardMarkup()
        for course_code, course_data in topics_by_course.items():
            kb.add(types.InlineKeyboardButton(
                text=f"📚 {course_data['name']} ({len(course_data['topics'])} ta mavzu)",
                callback_data=f"taskcourse_{course_code if course_code else 'none'}"
            ))
        await message.answer(f"📚 {task_name} uchun avval kursni tanlang:", reply_markup=kb)
        await TaskState.course_filter.set()
        return

    # Bitta kursda bo'lsa, to'g'ridan-to'g'ri mavzu ro'yxatini yuboramiz
    only_course = next(iter(topics_by_course.values()))
    await message.answer(
        f"📚 {only_course['name']} — {task_name} uchun mavzuni tanlang:",
        reply_markup=_build_topic_keyboard(only_course["topics"]),
    )
    await TaskState.topic.set()


async def _check_payment_block(course_id: int, telegram_id) -> str | None:
    """payment_mode='bot' kursda joriy muddat (has_valid_course_access — to'lov
    yoki admin grace period orqali) amal qilmasa, bloklovchi xabar qaytaradi;
    aks holda None (ruxsat). Faqat avval chiqarilganlarga emas — hali hech
    qachon to'lamagan yangi studentlarga ham bab-baravar qo'llanadi."""
    from asgiref.sync import sync_to_async

    @sync_to_async
    def _check():
        from base_app.models import Course, Student
        from base_app.bot_utils import has_valid_course_access
        try:
            course = Course.objects.get(id=course_id)
        except Course.DoesNotExist:
            return None
        if course.payment_mode != 'bot':
            return None
        try:
            student = Student.objects.get(telegram_id=str(telegram_id))
        except Student.DoesNotExist:
            return None
        if not has_valid_course_access(student, course):
            return course.name
        return None

    course_name = await _check()
    if not course_name:
        return None
    return (
        f"❌ To'lov muddati tugagani uchun <b>{course_name}</b> kursida vazifa yubora olmaysiz.\n\n"
        f"💳 To'lovlarim bo'limidan to'lovni davom ettiring, shundan so'ng qaytadan urinib ko'ring."
    )


def _build_topic_keyboard(topics) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup()
    for t in topics:
        kb.add(types.InlineKeyboardButton(
            text=t['title'],
            callback_data=f"topic_{t['id']}"
        ))
    return kb


@dp.callback_query_handler(lambda c: c.data.startswith("taskcourse_"), state=TaskState.course_filter)
async def process_course_filter(callback: types.CallbackQuery, state: FSMContext):
    """Student bir nechta kursda bo'lsa, tanlagan kursi bo'yicha mavzu ro'yxatini ko'rsatish"""
    raw_course_code = callback.data[len("taskcourse_"):]
    course_code = None if raw_course_code == 'none' else raw_course_code

    data = await state.get_data()
    topics_by_course = data.get("topics_by_course", {})
    task_name = data.get("task_name", "Vazifa")

    course_data = topics_by_course.get(course_code)
    if not course_data:
        await callback.answer("❌ Xatolik yuz berdi, qaytadan /test yoki /maxsus buyrug'ini yuboring", show_alert=True)
        return

    try:
        await callback.message.edit_reply_markup()
    except Exception:
        pass

    await callback.message.answer(
        f"📚 {course_data['name']} — {task_name} uchun mavzuni tanlang:",
        reply_markup=_build_topic_keyboard(course_data["topics"]),
    )
    await TaskState.topic.set()
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("topic_"), state=TaskState.topic)
async def process_topic(callback: types.CallbackQuery, state: FSMContext):
    topic_id = int(callback.data.split("_")[1])
    data = await state.get_data()
    task_type = data.get("task_type", "test")
    telegram_id = callback.from_user.id

    # Topic dan correct_answers borligini tekshirish
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/topics/{topic_id}/") as resp:
            if resp.status != 200:
                await callback.message.answer("❌ Mavzu topilmadi!")
                await callback.answer()
                return

            topic = await resp.json()

            # Mavzuning turi (correct_answers bor bo'lsa test, yo'q bo'lsa mock test)
            topic_has_answers = bool(topic.get('correct_answers'))

        # 💳 Bot orqali to'lov qilinadigan kursda to'lov muddati tugab, guruh/kanaldan
        # chiqarilgan bo'lsa (CourseMembership.status='removed_unpaid') — vazifa ham
        # yubora olmaydi (aks holda guruhdan chiqarilgan bo'lsa ham botga vazifa
        # yuborishda davom etaveradi).
        topic_course = topic.get('course') or {}
        topic_course_id = topic_course.get('id')
        if topic_course_id:
            payment_block_msg = await _check_payment_block(topic_course_id, telegram_id)
            if payment_block_msg:
                await callback.message.answer(payment_block_msg, parse_mode="HTML")
                await state.finish()
                await callback.answer()
                return

        # ✅ Eski/stale tugma bosilgan bo'lishi mumkin — student bu mavzuni
        # shu task_type uchun allaqachon topshirganini qayta tekshiramiz
        # (unique_together xatosini oldindan ushlab, tushunarli xabar beramiz)
        async with session.get(f"{API_BASE_URL}/tasks/?student_id={telegram_id}") as resp:
            submitted_tasks = await resp.json() if resp.status == 200 else []

    already_submitted = any(
        t.get("topic", {}).get("id") == topic_id and t.get("task_type") == task_type
        for t in submitted_tasks
    )
    if already_submitted:
        task_name_lower = "test" if task_type == "test" else "mock test"
        await callback.message.answer(
            f"✅ Siz bu mavzu uchun {task_name_lower} allaqachon topshirgansiz!\n\n"
            f"Qayta topshirish kerak bo'lsa, admin bilan bog'laning."
        )
        await state.finish()
        await callback.answer()
        return

    # Agar user test yubormoqchi, lekin mavzu mock test uchun (correct_answers yo'q)
    if task_type == "test" and not topic_has_answers:
        await callback.message.answer(
            "❌ Bu mavzu test uchun emas!\n\n"
            "📋 Bu mavzu mock test uchun. Topshirish uchun admin bilan bog'laning."
        )
        await state.finish()
        await callback.answer()
        return
    
    # Agar user mock test yubormoqchi, lekin mavzu test uchun (correct_answers bor)
    if task_type == "assignment" and topic_has_answers:
        await callback.message.answer(
            "❌ Bu mavzu mock test uchun emas!\n\n"
            "📝 Bu mavzu test uchun.\n"
            "Iltimos, '📝 Test yuborish' tugmasini bosing."
        )
        await state.finish()
        await callback.answer()
        return
    
    await state.update_data(topic_id=topic_id)
    
    if task_type == "test":
        await callback.message.answer(
            "📝 Test javoblarini quyidagi formatda yuboring:\n\n"
            "📌 Format: test_kodi separator javoblar\n\n"
            "🔹 Test kodi: 1, 2, A, B, + va boshqalar\n"
            "🔹 Separator: - yoki + yoki *\n"
            "🔹 Javoblar: abc yoki 1a2b3c\n\n"
            "💡 Misol:\n"
            "• 1-abc (har bir harf ketma-ket savol)\n"
            "• 1+1a2b3c (raqam-harf formati)\n"
            "• A*1a2c3b4d (istalgan separator)\n\n"
            "⚠️ Agar bir savolda bir nechta to'g'ri javob bo'lsa,\n"
            "   birontasini yuboring. Misol: 1ab → 1a yoki 1b"
        )
    else:
        await state.update_data(collected_files=[])
        await callback.message.answer(
            "📎 Fayl(lar)ni yuboring (rasm yoki hujjat).\n\n"
            "Bir nechtasini ketma-ket yoki albom qilib bir yo'la yuborishingiz mumkin.\n"
            "Yuborib bo'lgach, \"✅ Yuborishni yakunlash\" tugmasini bosing."
        )

    await TaskState.file.set()
    await callback.answer()


# Test javoblarini qabul qilish
@dp.message_handler(state=TaskState.file, content_types=types.ContentTypes.TEXT)
async def process_test_answers(message: types.Message, state: FSMContext):
    data = await state.get_data()
    task_type = data.get("task_type", "test")
    
    # Agar mock test bo'lsa, text qabul qilmaymiz
    if task_type != "test":
        await message.answer("❌ Mock test uchun fayl yuboring!")
        return
    
    topic_id = data["topic_id"]
    text = message.text.strip()
    
    # Text formatini tekshirish: "test_code separator javoblar"
    # Separator: -, + yoki *
    test_code = None
    test_answers = None
    
    for sep in ['-', '+', '*']:
        if sep in text:
            parts = text.split(sep, 1)
            if len(parts) == 2:
                test_code = parts[0].strip()
                test_answers = parts[1].strip()
                break
    
    if not test_code or not test_answers:
        await message.answer(
            "❌ Noto'g'ri format!\n\n"
            "📌 To'g'ri format: test_kodi separator javoblar\n"
            "Separator: - yoki + yoki *\n\n"
            "💡 Misol:\n"
            "• 1-abc\n"
            "• 1+1a2c3b\n"
            "• A*abcd\n\n"
            "⚠️ Uchala separatordan birini ishlating!"
        )
        return
    
    # Topic dan to'g'ri javoblarni olish
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/topics/{topic_id}/") as resp_topics:
            if resp_topics.status != 200:
                await message.answer("❌ Mavzu topilmadi!")
                return
            
            current_topic = await resp_topics.json()
            correct_answers = current_topic.get('correct_answers') or {}
    
    # ✨ YANGI: Agar correct_answers mavjud bo'lsa, test kodi tekshiriladi
    if correct_answers:
        if test_code not in correct_answers:
            # Mavzuning barcha test kodlarini ko'rsatish
            topic_title = current_topic.get('title', 'Mavzu')
            all_test_codes = ", ".join(sorted(correct_answers.keys()))
            first_test_code = list(correct_answers.keys())[0] if correct_answers else "N/A"
            await message.answer(
                f"❌ Test kodi xato!\n\n"
                f"📚 Siz tanlagan mavzu: {topic_title}\n"
                f"✅ Test kodlari: {all_test_codes}\n\n"
                f"Format: test_kodi-javoblar\n"
                f"Misol: {first_test_code}-abc\n\n"
                f"Iltimos, to'g'ri formatda qayta yuboring:"
            )
            # State'da qolamiz - user qayta kiritishi mumkin
            return
    
    # Test javoblarini tekshirish
    if correct_answers and test_code in correct_answers:
        import re
        
        correct = correct_answers[test_code].lower().strip()
        user_answer = test_answers.lower().strip()
        
        # Parse admin correct answers (supports multi-correct: 1ab2x3abcd)
        correct_answers_list = []
        
        # Raqam bor-yo'qligini tekshirish
        has_numbers = bool(re.search(r'\d', correct))
        
        if has_numbers:
            # Format 2: 1a2b3c or 1ab2x3abcd -> [[a], [b], [c]] or [[a,b], [x], [a,b,c,d]]
            for match in re.finditer(r'\d+([a-zx]+)', correct):
                answers = match.group(1)
                if answers == 'x':
                    correct_answers_list.append(['x'])
                else:
                    correct_answers_list.append(list(answers))
        elif re.match(r'^[a-zx]+$', correct):
            # Format 1: abc -> [[a], [b], [c]]
            correct_answers_list = [[ch] for ch in correct]
        else:
            # Noma'lum format - barcha kichik harflarni olamiz
            filtered = ''.join(ch for ch in correct if ch.isalpha() or ch == 'x')
            correct_answers_list = [[ch] for ch in filtered]
        
        # Parse student answers (single answer per question)
        student_answers_list = []
        
        # Raqam bor-yo'qligini tekshirish
        has_numbers_student = bool(re.search(r'\d', user_answer))
        
        if has_numbers_student:
            # Format 2: 1a2b3c -> [a, b, c]
            # Raqamlar bor - formatli parse qilamiz: 1a2b3c
            for match in re.finditer(r'\d+([a-zx])', user_answer):
                student_answers_list.append(match.group(1))
        elif re.match(r'^[a-zx]+$', user_answer):
            # Format 1: abc -> [a, b, c]
            student_answers_list = list(user_answer)
        else:
            # Noma'lum format - barcha kichik harflarni olamiz
            filtered = ''.join(ch for ch in user_answer if ch.isalpha() or ch == 'x')
            student_answers_list = list(filtered)
        
        # Savol sonini tekshirish
        if len(correct_answers_list) != len(student_answers_list):
            await message.answer(
                f"❌ Javoblar soni noto'g'ri!\n\n"
                f"Kerakli javoblar soni: {len(correct_answers_list)}\n"
                f"Sizning javoblaringiz: {len(student_answers_list)}\n\n"
                f"Iltimos, to'g'ri formatda qayta yuboring.",
                reply_markup=await build_vazifa_keyboard(message.from_user.id)
            )
            await state.finish()
            return
        
        # Har bir javobni tekshirish (multi-correct support)
        correct_count = 0
        total_count = len(correct_answers_list)
        
        # Deadline tekshiruvi va show_detailed_results maydonini tekshirish
        deadline_passed = False
        # Admin belgilagan show_detailed_results har doim hisobga olinadi
        show_detailed = bool(current_topic.get('show_detailed_results', False))

        if current_topic.get('deadline'):
            from datetime import datetime
            deadline_str = current_topic['deadline']
            deadline_dt = datetime.fromisoformat(deadline_str.replace('Z', '+00:00'))
            current_dt = datetime.now(deadline_dt.tzinfo)

            if current_dt > deadline_dt:
                deadline_passed = True
                show_detailed = True  # Deadline o'tgan - batafsil ko'rsatamiz
        
        if show_detailed:
            # Batafsil natijalarni ko'rsatish (har bir savol uchun)
            result_text = "📊 Test natijalari:\n\n"
            
            for i in range(total_count):
                student_ans = student_answers_list[i]
                correct_ans_list = correct_answers_list[i]
                
                if student_ans in correct_ans_list:
                    result_text += f"{i+1}. ✅ {student_ans.upper()}\n"
                    correct_count += 1
                else:
                    # Show all valid answers
                    valid_answers = '/'.join([a.upper() for a in correct_ans_list])
                    result_text += f"{i+1}. ❌ {student_ans.upper()} (To'g'ri: {valid_answers})\n"
        else:
            # Faqat umumiy natijani ko'rsatish (batafsil emas)
            result_text = "📊 Test natijalari:\n\n"
            
            for i in range(total_count):
                student_ans = student_answers_list[i]
                correct_ans_list = correct_answers_list[i]
                
                if student_ans in correct_ans_list:
                    correct_count += 1
        
        # Foiz hisoblab userga ko'rsatish (baho ko'rsatmaslik)
        percentage = (correct_count / total_count * 100) if total_count > 0 else 0
        
        result_text += f"\n📈 Natija: {correct_count}/{total_count} ({percentage:.1f}%)"
        
        # Deadline dan keyin baho pasaytirish
        final_grade = correct_count
        
        if deadline_passed:
            # 80% ball berish
            final_grade = int(correct_count * 0.8)
            result_text += f"\n\n⏰ Deadline o'tgan! Ball 80% ga tushirildi: {final_grade}/{total_count}"

        # Markaziy reytingga yig'iladigan ball (test uchun 5 + har to'g'ri 1 ball).
        # matematikapro.uz BallSozlama bilan mos (ms_test/vazifa_bot: base 5, per 1).
        yigilgan_ball = 5 + final_grade
        result_text += f"\n🏆 Yig'ilgan ball: +{yigilgan_ball} (test uchun 5 + {final_grade} ta to'g'ri)"

        await message.answer(result_text, reply_markup=await build_vazifa_keyboard(message.from_user.id))

        # 50-savolli attestatsiya testlari uchun mavzuli tahlil PDF
        if total_count == 50:
            try:
                from utils.attestatsiya_pdf_client import fetch_attestatsiya_pdf
                from aiogram.types import InputFile
                from io import BytesIO

                answers_map = {}
                correct_map = {}
                for i in range(total_count):
                    key = str(i + 1)
                    answers_map[key] = student_answers_list[i]
                    correct_list = correct_answers_list[i]
                    if len(correct_list) == 1:
                        correct_map[key] = correct_list[0]
                    else:
                        correct_map[key] = list(correct_list)

                full_name_user = (message.from_user.full_name or "").strip() or f"telegram_id {message.from_user.id}"
                topic_title = current_topic.get("title") or f"Test {test_code}"

                # Foydalanuvchining oxirgi 2 ta 50-savolli natijasi — progression uchun
                from utils.attestatsiya_pdf_client import fetch_recent_history
                history_prev = await fetch_recent_history(
                    telegram_id=message.from_user.id,
                    current_topic_id=topic_id,
                    limit=4,
                )
                # eski→yangi, joriy oxirida
                history_full = history_prev + [{
                    "test_name": topic_title,
                    "yechilgan_at": None,   # server datetime.now() qo\'yadi
                    "answers_map": answers_map,
                    "correct_map": correct_map,
                }]

                pdf_bytes = await fetch_attestatsiya_pdf(
                    full_name=full_name_user,
                    test_name=topic_title,
                    answers_map=answers_map,
                    correct_map=correct_map,
                    history=history_full if len(history_full) >= 2 else None,
                )
                if pdf_bytes:
                    buf = BytesIO(pdf_bytes)
                    buf.name = f"attestatsiya_{test_code}.pdf"
                    await bot.send_document(
                        message.chat.id,
                        InputFile(buf, filename=buf.name),
                        caption=(
                            "📊 Mavzuli tahlil hisoboti\n"
                            "35 ta matematika mavzusi bo‘yicha to‘liq tahlil."
                        ),
                    )
            except Exception as _e:
                print(f"attestatsiya PDF xatoligi: {_e}")

        # DBga saqlash - grade qismiga to'g'ri javoblar soni (yoki 80% agar deadline o'tgan bo'lsa)
        # course_type ni yubormaymiz, backend topic.course dan oladi
        # ✅ IMPORTANT: test_answers faqat javoblar bo'lishi kerak (test_code-javoblar emas!)
        payload = {
            "student_id": message.from_user.id,
            "topic_id": topic_id,
            "task_type": "test",
            "test_code": test_code,
            "test_answers": test_answers,  # Faqat javoblar: "abc" yoki "dbcaa..."
            "grade": final_grade  # To'g'ri javoblar soni yoki 80% agar deadline o'tgan
        }
    else:
        # To'g'ri javoblar mavjud emas - oddiy saqlash
        await message.answer("✅ 📝 Test javoblari yuborildi! Admin tekshiradi.", reply_markup=await build_vazifa_keyboard(message.from_user.id))
        
        payload = {
            "student_id": message.from_user.id,
            "topic_id": topic_id,
            "task_type": "test",
            "test_code": test_code,
            "test_answers": test_answers
        }
    
    # DBga saqlash
    async with aiohttp.ClientSession() as session:
        async with session.post(f"{API_BASE_URL}/tasks/submit/", json=payload) as resp:
            if resp.status != 201:
                error_text = await resp.text()
                print(f"❌ Test saqlashda xatolik. Status: {resp.status}, Error: {error_text}")
                print(f"Payload: {payload}")

                try:
                    import json
                    error_data = json.loads(error_text)
                    error_detail = str(error_data)
                except:
                    error_detail = error_text[:200]

                await message.answer(
                    f"❌ Test javoblarini saqlashda xatolik!\n\n"
                    f"Status: {resp.status}\n"
                    f"Xato: {error_detail}\n\n"
                    f"Iltimos, admin bilan bog'laning.",
                    reply_markup=await build_vazifa_keyboard(message.from_user.id)
                )
            else:
                resp_data = await resp.json()
                coin_info = resp_data.get("coin_info")
                if coin_info:
                    coin_text = (
                        f"\n\n🪙 <b>Tanga hisoblash:</b>\n"
                        f"  📚 Natija tangasi: +{coin_info['result_coins']}\n"
                        f"  🔥 Streak tangasi: +{coin_info['streak_coins']} "
                        f"(ketma-ket {coin_info['new_streak']}-chi)\n"
                        f"  ━━━━━━━━━━━━━━\n"
                        f"  💰 Jami: +{coin_info['total']} tanga\n"
                        f"  💼 Hamyon: {coin_info['total_wallet']} 🪙  "
                        f"🔥Rekord: {coin_info['longest_streak']}"
                    )
                    await message.answer(coin_text, parse_mode="HTML")

    await state.finish()


MAX_ASSIGNMENT_FILES = 10


def _finish_assignment_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("✅ Yuborishni yakunlash", callback_data="finish_assignment"))
    return kb


# Mock test uchun fayl(lar) qabul qilish (bir nechtasi to'planib, "Yakunlash" bosilganda birga yuboriladi)
@dp.message_handler(content_types=["document", "photo"], state=TaskState.file)
async def process_file(message: types.Message, state: FSMContext):
    data = await state.get_data()
    task_type = data.get("task_type", "test")

    # Agar test bo'lsa, fayl qabul qilmaymiz
    if task_type == "test":
        await message.answer("❌ Test uchun matn yuboring, fayl emas!")
        return

    collected = data.get("collected_files", [])

    if len(collected) >= MAX_ASSIGNMENT_FILES:
        await message.answer(
            f"⚠️ Siz allaqachon maksimal {MAX_ASSIGNMENT_FILES} ta fayl yubordingiz.\n"
            f"Yuborishni yakunlash uchun pastdagi tugmani bosing.",
            reply_markup=_finish_assignment_kb()
        )
        return

    if message.document:
        file_id = message.document.file_id
        file_type = "document"
    else:
        file_id = message.photo[-1].file_id
        file_type = "photo"

    collected.append({"file_id": file_id, "type": file_type})
    await state.update_data(collected_files=collected)

    await message.answer(
        f"📎 {len(collected)}-fayl qabul qilindi.\n\n"
        f"Yana yuborishingiz mumkin yoki yakunlash uchun tugmani bosing.",
        reply_markup=_finish_assignment_kb()
    )


@dp.callback_query_handler(lambda c: c.data == "finish_assignment", state=TaskState.file)
async def finish_assignment(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    task_type = data.get("task_type", "test")
    collected = data.get("collected_files", [])

    if task_type == "test":
        await callback.answer()
        return

    if not collected:
        await callback.answer("❌ Avval kamida bitta fayl yuboring!", show_alert=True)
        return

    await callback.answer()
    topic_id = data["topic_id"]

    # course_type ni yubormaymiz, backend topic.course dan oladi
    payload = {
        "student_id": callback.from_user.id,  # telegram_id
        "topic_id": topic_id,
        "task_type": task_type,
        "files": collected,
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(f"{API_BASE_URL}/tasks/submit/", json=payload) as resp:
            if resp.status == 201:
                resp_data = await resp.json()
                task_id = resp_data["id"]
                student_name = resp_data["student"]["full_name"]

                # Birinchi guruhni olish
                all_groups = resp_data["student"].get("all_groups", [])
                group_name = all_groups[0]["name"] if all_groups else "N/A"

                topic_title = resp_data["topic"]["title"]

                # ✅ Studentga javob
                await callback.message.answer(
                    f"✅ 📋 Mock test yuborildi! ({len(collected)} ta fayl)",
                    reply_markup=await build_vazifa_keyboard(callback.from_user.id)
                )

                # ✅ Admin uchun inline keyboard (faqat mock test uchun)
                kb = InlineKeyboardMarkup(row_width=3)
                kb.add(
                    InlineKeyboardButton("3️⃣", callback_data=f"grade_{task_id}_3"),
                    InlineKeyboardButton("4️⃣", callback_data=f"grade_{task_id}_4"),
                    InlineKeyboardButton("5️⃣", callback_data=f"grade_{task_id}_5"),
                )

                caption = (
                    f"📋 Yangi mock test!\n\n"
                    f"👤 Student: {student_name}\n"
                    f"👥 Guruh: {group_name}\n"
                    f"📚 Mavzu: {topic_title}\n"
                    f"📎 Fayllar soni: {len(collected)}\n"
                )

                # ✨ Topic'dan course ma'lumotlarini olamiz — faqat o'sha kurs adminiga yuboramiz
                topic_data = resp_data["topic"]
                course_admin_id = None
                if topic_data.get("course"):
                    course_admin_id = topic_data["course"].get("admin_telegram_id")

                # Kursga admin biriktirilgan bo'lsa — faqat o'sha admin oladi;
                # bo'lmasa — xavfsizlik uchun barcha superadminlarga (ADMINS) yuboriladi
                admins_to_notify = [str(course_admin_id)] if course_admin_id else list(ADMINS)

                photos = [f for f in collected if f["type"] == "photo"]
                documents = [f for f in collected if f["type"] == "document"]

                for admin_id in admins_to_notify:
                    try:
                        if len(photos) == 1:
                            await bot.send_photo(admin_id, photos[0]["file_id"])
                        elif len(photos) >= 2:
                            media = [types.InputMediaPhoto(p["file_id"]) for p in photos[:10]]
                            await bot.send_media_group(admin_id, media)

                        for doc in documents:
                            await bot.send_document(admin_id, doc["file_id"])

                        # Bitta yagona xabar - izoh + baholash tugmalari
                        await bot.send_message(admin_id, caption, reply_markup=kb)
                    except Exception as e:
                        print(f"❌ Admin {admin_id} ga yuborishda xato: {e}")

            else:
                error_text = await resp.text()
                print(f"❌ Vazifa saqlashda xatolik. Status: {resp.status}, Error: {error_text}")
                print(f"Payload: {payload}")

                # Parse JSON error if possible
                try:
                    error_data = json.loads(error_text)
                    error_detail = str(error_data)
                except Exception:
                    error_detail = error_text[:200]

                await callback.message.answer(
                    f"❌ Vazifa yuborishda xatolik bo'ldi!\n\n"
                    f"Status: {resp.status}\n"
                    f"Xato: {error_detail}\n\n"
                    f"Iltimos, admin bilan bog'laning.",
                    reply_markup=await build_vazifa_keyboard(callback.from_user.id)
                )

    try:
        await state.finish()
    except Exception:
        pass


# --- ADMIN TEST QO'SHISH ---
@dp.message_handler(IsPrivate(), IsAnyAdmin(), Command("addtest"))
async def admin_add_test_start(message: types.Message, state: FSMContext, telegram_id=None):
    telegram_id = telegram_id if telegram_id is not None else message.from_user.id
    try:
        await state.finish()
    except Exception:
        pass
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/courses/") as resp:
            courses = await resp.json()
    course_ids = await get_admin_course_ids(telegram_id)
    if course_ids is not None:
        courses = [c for c in courses if c["id"] in course_ids]
    if not courses:
        await message.answer("❌ Kurslar topilmadi.")
        return
    kb = types.InlineKeyboardMarkup()
    for c in courses:
        kb.add(types.InlineKeyboardButton(text=c["name"], callback_data=f"addtest_course_{c['id']}"))
    await message.answer("📚 Kursni tanlang:", reply_markup=kb)
    await state.set_state("addtest_course")

@dp.callback_query_handler(lambda c: c.data.startswith("addtest_course_"), state="addtest_course")
async def admin_add_test_course(callback: types.CallbackQuery, state: FSMContext):
    course_id = int(callback.data.split("_")[-1])
    if not await is_course_admin_id(callback.from_user.id, course_id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.update_data(course_id=course_id)
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/topics/?all=1&course_id={course_id}") as resp:
            topics = await resp.json()
    if not topics:
        await callback.message.answer("❌ Bu kursda mavzu topilmadi.")
        await callback.answer()
        return
    kb = types.InlineKeyboardMarkup()
    for t in topics:
        status = "" if t.get("is_active") else "🔴 "
        kb.add(types.InlineKeyboardButton(text=f"{status}{t['title']}", callback_data=f"addtest_topic_{t['id']}"))
    await callback.message.answer("📝 Mavzuni tanlang:\n(🔴 = inactive)", reply_markup=kb)
    await state.set_state("addtest_topic")
    await callback.answer()

@dp.callback_query_handler(lambda c: c.data.startswith("addtest_topic_"), state="addtest_topic")
async def admin_add_test_topic(callback: types.CallbackQuery, state: FSMContext):
    topic_id = int(callback.data.split("_")[-1])
    await state.update_data(topic_id=topic_id)
    await callback.message.answer("Test kodi (masalan: 1, A, +) ni kiriting:")
    await state.set_state("addtest_code")
    await callback.answer()

@dp.message_handler(IsPrivate(), IsAnyAdmin(), state="addtest_code")
async def admin_add_test_code(message: types.Message, state: FSMContext):
    test_code = message.text.strip()
    data = await state.get_data()
    topic_id = data["topic_id"]
    
    # Avval mavzudan eski testlarni tekshiramiz
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/topics/{topic_id}/") as resp:
            if resp.status != 200:
                await message.answer("❌ Mavzu topilmadi!")
                try:
                    await state.finish()
                except KeyError:
                    pass
                return
            topic = await resp.json()
        
        correct_answers = topic.get("correct_answers") or {}
        
        # Agar bu test kodi allaqachon mavjud bo'lsa, ogohlantirish
        if test_code in correct_answers:
            await state.update_data(test_code=test_code, overwrite_warning=True)
            await message.answer(
                f"⚠️ Diqqat! Bu mavzuda '{test_code}' test kodi allaqachon mavjud:\n"
                f"Eski javob: {correct_answers[test_code]}\n\n"
                f"Yangi javobni kiritishda davom etsangiz, eski test o'chiriladi va yangi test qo'shiladi.\n\n"
                f"Yangi javobni kiriting yoki /cancel ni bosib bekor qiling:"
            )
            await state.set_state("addtest_answer")
            return
    
    await state.update_data(test_code=test_code)
    await message.answer(
        "✅ To'g'ri javobni kiriting.\n"
        "\n"
        "📝 Formatlar:\n"
        "1️⃣ Oddiy format: abc\n"
        "   • Har bir harf ketma-ket savol\n"
        "   • Misol: abcdabcd (8 ta savol)\n"
        "\n"
        "2️⃣ Raqam-harf formati: 1a2b3c\n"
        "   • Raqam = savol, harf = javob\n"
        "   • Misol: 1a2c3b4d5a (5 ta savol)\n"
        "\n"
        "3️⃣ Ko'p to'g'ri javob: 1ab2x3abcd\n"
        "   • 1ab = 1-savolda a yoki b to'g'ri\n"
        "   • 2x = 2-savolda to'g'ri javob yo'q\n"
        "   • 3abcd = 3-savolda a/b/c/d to'g'ri\n"
        "\n"
        "⚠️ Studentlar bitta javob yuboradi:\n"
        "• Format: test_kodi-javoblar\n"
        "• Misol: 1-abc yoki 1-1a2b3c"
    )
    await state.set_state("addtest_answer")

@dp.message_handler(IsPrivate(), IsAnyAdmin(), state="addtest_answer")
async def admin_add_test_answer(message: types.Message, state: FSMContext):
    data = await state.get_data()
    topic_id = data["topic_id"]
    test_code = data["test_code"]
    correct_answer = message.text.strip()
    overwrite_warning = data.get("overwrite_warning", False)
    
    # API orqali correct_answers ni yangilash
    async with aiohttp.ClientSession() as session:
        # Avval eski correct_answers ni olish
        async with session.get(f"{API_BASE_URL}/topics/{topic_id}/") as resp:
            if resp.status != 200:
                await message.answer("❌ Mavzu topilmadi!")
                try:
                    await state.finish()
                except KeyError:
                    pass
                return
            topic = await resp.json()
        
        correct_answers = topic.get("correct_answers") or {}
        
        # Agar overwrite_warning bo'lsa, eski testni o'chiramiz
        if overwrite_warning:
            old_answer = correct_answers.get(test_code, "N/A")
            correct_answers[test_code] = correct_answer
            
            # PATCH request
            async with session.patch(f"{API_BASE_URL}/topics/{topic_id}/", json={"correct_answers": correct_answers}) as resp2:
                if resp2.status == 200:
                    await message.answer(
                        f"✅ Test yangilandi!\n\n"
                        f"Test kodi: {test_code}\n"
                        f"Eski javob: {old_answer}\n"
                        f"Yangi javob: {correct_answer}"
                    )
                else:
                    await message.answer("❌ Test qo'shishda xatolik!")
        else:
            # Oddiy qo'shish
            correct_answers[test_code] = correct_answer
            
            # PATCH request
            async with session.patch(f"{API_BASE_URL}/topics/{topic_id}/", json={"correct_answers": correct_answers}) as resp2:
                if resp2.status == 200:
                    await message.answer(f"✅ Test qo'shildi: {test_code} → {correct_answer}")
                else:
                    await message.answer("❌ Test qo'shishda xatolik!")
    
    try:
        await state.finish()
    except KeyError:
        pass


# --- DEADLINE TUGAGANDAN KEYIN AVVALGI USERLARGA BATAFSIL NATIJALARNI YUBORISH ---
@dp.message_handler(IsPrivate(), Command("send_past_results"), user_id=ADMINS)
async def admin_send_past_results(message: types.Message, state: FSMContext):
    """
    Deadline tugagan mavzular uchun avval test yechgan userlarga batafsil natijalarni yuborish
    /send_past_results
    """
    try:
        await state.finish()
    except Exception:
        pass
    
    await message.answer("⏳ Deadline tugagan mavzularni qidiryapman...")
    
    # Deadline tugagan mavzularni topish
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/topics/") as resp:
            if resp.status != 200:
                await message.answer("❌ Mavzularni olishda xatolik!")
                return
            all_topics = await resp.json()
    
    from datetime import datetime
    import pytz
    
    sent_count = 0
    error_count = 0
    
    for topic in all_topics:
        if not topic.get('deadline') or not topic.get('correct_answers'):
            continue
        
        # Deadline tekshirish
        deadline_str = topic['deadline']
        deadline_dt = datetime.fromisoformat(deadline_str.replace('Z', '+00:00'))
        current_dt = datetime.now(pytz.UTC)
        
        # Faqat deadline tugagan mavzular
        if current_dt <= deadline_dt:
            continue
        
        # Bu mavzu uchun deadline tugashidan oldin test yechgan userlarni topish
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{API_BASE_URL}/tasks/") as resp:
                if resp.status != 200:
                    continue
                all_tasks = await resp.json()
        
        # Bu mavzu uchun test task'larni filter
        topic_id = topic['id']
        topic_title = topic['title']
        correct_answers = topic['correct_answers']
        
        for task in all_tasks:
            if task['topic']['id'] != topic_id:
                continue
            if task['task_type'] != 'test':
                continue
            if not task.get('test_code') or not task.get('test_answers'):
                continue
            
            # Task deadline tugashidan oldin yuboriganligini tekshirish
            task_created = datetime.fromisoformat(task['created_at'].replace('Z', '+00:00'))
            if task_created > deadline_dt:
                continue  # Deadline tugagandan keyin yuborilgan - avval batafsil ko'rgan
            
            # Userga batafsil natijalarni hisoblash
            student_telegram_id = task['student']['telegram_id']
            test_code = task['test_code']
            test_answers = task['test_answers']
            
            if test_code not in correct_answers:
                continue
            
            # Parse answers (oldingi koddan copy)
            correct = correct_answers[test_code].lower().strip()
            user_answer = test_answers.lower().strip()
            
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
                continue
            
            # Batafsil natijalarni tayyorlash
            correct_count = 0
            total_count = len(correct_answers_list)
            result_text = f"📊 {topic_title} - Batafsil natijalar:\n\n"
            result_text += f"🗓 Deadline tugadi. Sizning natijalaringiz:\n\n"
            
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
            final_grade = int(correct_count * 0.8)  # 80% ball
            
            result_text += f"\n📈 Natija: {correct_count}/{total_count} ({percentage:.1f}%)"
            result_text += f"\n⏰ Deadline tugagandan oldin topshirgan edingiz."
            result_text += f"\n🎯 Ball (80%): {final_grade}/{total_count}"
            
            # Userga yuborish
            try:
                await bot.send_message(int(student_telegram_id), result_text)
                sent_count += 1
            except Exception as e:
                print(f"❌ Userga yuborishda xatolik {student_telegram_id}: {e}")
                error_count += 1
    
    await message.answer(
        f"✅ Yuborildi!\n\n"
        f"📤 Yuborilgan xabarlar: {sent_count}\n"
        f"❌ Xatolar: {error_count}"
    )


# --- DEADLINE TUGAGANDA AVTOMATIK NATIJALARNI YUBORISH (test uchun) ---
@dp.message_handler(IsPrivate(), Command("test_deadline_results"), user_id=ADMINS)
async def test_deadline_results_command(message: types.Message):
    """Admin: Deadline natijalarini yuborish funksiyasini test qilish"""
    await message.answer("⏳ Deadline natijalarini yuborish boshlandi...")
    
    from handlers.users.scheduled_tasks import send_deadline_results
    
    try:
        await send_deadline_results()
        await message.answer("✅ Deadline natijalarini yuborish yakunlandi!")
    except Exception as e:
        await message.answer(f"❌ Xatolik: {str(e)[:200]}")
