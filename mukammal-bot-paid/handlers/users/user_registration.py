import html
import asyncio
import logging
import os
import sys
import time

import django
from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters import Text
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardRemove,
)

sys.path.insert(0, '/var/www/vazifa_bot')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from base_app.models import Group, Student
from django.db import close_old_connections
from asgiref.sync import sync_to_async

from data.config import ADMINS, ATTESTATSIYA_ADMIN, ADMIN_USERNAME
from keyboards.default.vazifa_keyboard import build_admin_keyboard, cancel_key, build_vazifa_keyboard
from utils.permissions import is_any_admin, is_superadmin
from loader import dp, bot
from handlers.users.staff_panel import sync_staff_panel
from states.register_state import RegisterState
from filters.is_private import IsPrivate

GROUP_MEMBER_LIMIT = 200
INVITE_EXPIRE_SECONDS = 24 * 3600  # 24 soat

# ---------------------------------------------------------------------------
# O'zbekiston viloyat → tumanlar ma'lumotlari
# ---------------------------------------------------------------------------
REGIONS = {
    "Toshkent shahri": [
        "Bektemir", "Chilonzor", "Hamza", "Mirobod", "Mirzo Ulug'bek",
        "Sergeli", "Shayxontohur", "Olmazor", "Uchtepa", "Yakkasaroy",
        "Yunusobod", "Yashnobod",
    ],
    "Toshkent viloyati": [
        "Angren", "Bekobod", "Bo'ka", "Bo'stonliq", "Chirchiq", "Chinoz",
        "Keles", "Ohangaron", "Parkent", "Piskent", "Quyichirchiq",
        "Toshkent tumani", "Urtachirchiq", "Yuqorichirchiq", "Zangiota", "Yangiyul",
    ],
    "Samarqand viloyati": [
        "Samarqand shahri", "Bulung'ur", "Ishtixon", "Jomboy", "Kattaqo'rg'on",
        "Narpay", "Nurobod", "Oqdaryo", "Pastdarg'om", "Payariq",
        "Qo'shrabot", "Toyloq", "Urgut",
    ],
    "Buxoro viloyati": [
        "Buxoro shahri", "Vobkent", "G'ijduvon", "Jondor", "Kogon",
        "Olot", "Peshku", "Qorovulbozor", "Romitan", "Shofirkon",
        "Qorako'l",
    ],
    "Farg'ona viloyati": [
        "Farg'ona shahri", "Oltiariq", "Bag'dod", "Beshariq", "Buvayda",
        "Dang'ara", "Furqat", "Qo'qon", "Marg'ilon", "Quva",
        "Rishton", "So'x", "Toshloq", "Uchko'prik", "O'zbekiston",
        "Yozyovon",
    ],
    "Andijon viloyati": [
        "Andijon shahri", "Asaka", "Baliqchi", "Bo'z", "Buloqboshi",
        "Jalaquduq", "Izboskan", "Qo'rg'ontepa", "Marhamat", "Oltinkol",
        "Paxtaobod", "Shahrixon", "Ulugnor", "Xo'jaobod",
    ],
    "Namangan viloyati": [
        "Namangan shahri", "Chortoq", "Chust", "Kosonsoy", "Mingbuloq",
        "Norin", "Pop", "To'raqo'rg'on", "Uchqo'rg'on", "Yangiqo'rg'on",
    ],
    "Qashqadaryo viloyati": [
        "Qarshi shahri", "Chiroqchi", "Dehqonobod", "G'uzor", "Kasbi",
        "Kitob", "Koson", "Mirishkor", "Muborak", "Nishon",
        "Shahrisabz", "Yakkabog'",
    ],
    "Surxondaryo viloyati": [
        "Termiz shahri", "Angor", "Bandixon", "Boysun", "Denov",
        "Jarqo'rg'on", "Muzrabot", "Oltinsoy", "Qiziriq", "Qumqo'rg'on",
        "Sariosiyo", "Sherobod", "Sho'rchi", "Uzun",
    ],
    "Xorazm viloyati": [
        "Urganch shahri", "Bog'ot", "Gurlan", "Xiva", "Xonqa",
        "Hazorasp", "Qo'shko'pir", "Shovot", "Tuproqqal'a", "Yangiariq",
        "Yangibozor",
    ],
    "Jizzax viloyati": [
        "Jizzax shahri", "Arnasoy", "Baxmal", "Do'stlik", "Forish",
        "G'allaorol", "Mirzacho'l", "Paxtakor", "Sharof Rashidov",
        "Yangiobod", "Zafarobod", "Zarbdor", "Zo'rdor",
    ],
    "Sirdaryo viloyati": [
        "Guliston shahri", "Baxt", "Boyovut", "Havast", "Mirzaobod",
        "Oqoltin", "Sardoba", "Sayxunobod", "Shirin", "Xovos",
    ],
    "Navoiy viloyati": [
        "Navoiy shahri", "Karmana", "Konimex", "Navbahor", "Nurota",
        "Qiziltepa", "Tomdi", "Uchquduq", "Xatirchi",
    ],
    "Qoraqalpog'iston": [
        "Nukus shahri", "Amudaryo", "Beruniy", "Chimboy", "Ellikkala",
        "Kegeyli", "Mo'ynoq", "Nukus tumani", "Qanliko'l", "Qo'ng'irot",
        "Qorao'zak", "Shumanay", "Taxtako'pir", "To'rtko'l", "Xo'jayli",
    ],
}

ADMIN_CONTACT = f"@{ADMIN_USERNAME}"


# ---------------------------------------------------------------------------
# DB yordamchi funksiyalar
# ---------------------------------------------------------------------------

async def get_student(telegram_id: int) -> dict:
    def _get():
        close_old_connections()
        try:
            s = Student.objects.select_related('registered_course').get(telegram_id=str(telegram_id))
            return {
                "exists": True,
                "full_name": s.full_name,
                "viloyat": s.viloyat,
                "tuman": s.tuman,
                "phone": s.phone,
                "phone2": s.phone2,
                "math_score": s.math_score,
                "groups": [{"id": g.id, "name": g.name} for g in s.groups.all()],
                "registered_course_id": s.registered_course_id,
                "registered_course_name": s.registered_course.name if s.registered_course_id else None,
                "role": s.role,
            }
        except Student.DoesNotExist:
            return {"exists": False}

    return await asyncio.to_thread(_get)


def _mark_group_full(group_id: int):
    close_old_connections()
    Group.objects.filter(id=group_id).update(is_full=True)


async def _pick_available_group(candidates: list) -> dict | None:
    """
    Har bir nomzod guruhning jonli Telegram a'zolar sonini tekshiradi
    (admin/owner/botlar hisobga olinmaydi). Birinchi bo'sh joy topilgan guruhga
    1-martalik 24 soatlik taklif havolasi yaratadi. `mark_full=True` bo'lgan
    nomzodlar to'lganda `is_full=True` deb belgilanadi (keyingi tekshiruvlarda
    Telegram API'ga bekorga murojaat qilinmasligi uchun).
    """
    for g in candidates:
        try:
            total = await bot.get_chat_member_count(g["tgid"])
            admins = await bot.get_chat_administrators(g["tgid"])
            regular_members = total - len(admins)

            logging.info(
                f"Guruh '{g['name']}': jami={total}, adminlar={len(admins)}, oddiy={regular_members}, limit={g['limit']}"
            )

            if regular_members < g["limit"]:
                expire_ts = int(time.time()) + INVITE_EXPIRE_SECONDS
                invite = await bot.create_chat_invite_link(
                    chat_id=g["tgid"],
                    member_limit=1,
                    expire_date=expire_ts,
                )
                return {
                    "id": g["id"],
                    "name": g["name"],
                    "invite_link": invite.invite_link,
                    "count": regular_members,
                }
            elif g.get("mark_full"):
                await asyncio.to_thread(_mark_group_full, g["id"])
        except Exception as e:
            logging.warning(f"Guruh '{g['name']}' tekshirishda xatolik: {e}")
            continue

    return None


async def find_telegram_joined_group(course_id: int, user_id: int) -> dict | None:
    """
    Student hali DB'da hech qanday guruhga biriktirilmagan bo'lsa ham, balki
    admin uni shu kursning biror guruhiga Telegram orqali qo'lda qo'shib
    qo'ygan bo'lishi mumkin (link/DB orqali emas). Shunday holatni aniqlash
    uchun shu kursning barcha guruhlarini Telegram a'zoligi bo'yicha
    tekshiramiz — birinchi topilgan guruhni qaytaramiz.
    """
    def _get_candidates():
        close_old_connections()
        qs = Group.objects.filter(
            course_id=course_id, telegram_group_id__isnull=False
        ).exclude(telegram_group_id='')
        return [{"id": g.id, "name": g.name, "tgid": g.telegram_group_id} for g in qs]

    candidates = await asyncio.to_thread(_get_candidates)
    for g in candidates:
        try:
            member = await bot.get_chat_member(g["tgid"], user_id)
            if member.status in ("member", "administrator", "creator"):
                return g
        except Exception as e:
            logging.warning(f"Guruh '{g['name']}' a'zoligini tekshirishda xatolik: {e}")
            continue
    return None


async def find_available_group(course_id: int, score: int = None, role: str = None) -> dict | None:
    """
    Berilgan kursning ro'yxatdan o'tish strategiyasiga (registration_strategy) qarab
    mos bo'sh guruhni topadi:
      - score_range: ball oralig'iga (score_min/score_max) qarab (eski, ishlab turgan mantiq)
      - capacity:    guruhlar ketma-ket to'ldiriladi (max_students yetguncha)
      - role:        student/o'qituvchi (target_role) ga mos guruh
    """
    from base_app.models import Course

    def _get_course():
        close_old_connections()
        try:
            return Course.objects.get(id=course_id)
        except Course.DoesNotExist:
            return None

    course = await asyncio.to_thread(_get_course)
    if course is None:
        return None

    strategy = course.registration_strategy

    if strategy == 'capacity':
        def _get_candidates():
            close_old_connections()
            qs = Group.objects.filter(
                course_id=course_id,
                is_full=False,
                telegram_group_id__isnull=False,
            ).exclude(telegram_group_id='').order_by('id')
            return [
                {"id": g.id, "name": g.name, "tgid": g.telegram_group_id, "limit": g.max_students, "mark_full": True}
                for g in qs
            ]
        candidates = await asyncio.to_thread(_get_candidates)
        return await _pick_available_group(candidates)

    if strategy == 'role':
        def _get_candidates():
            close_old_connections()
            qs = Group.objects.filter(
                course_id=course_id,
                target_role=role,
                is_full=False,
                telegram_group_id__isnull=False,
            ).exclude(telegram_group_id='').order_by('id')
            return [
                {"id": g.id, "name": g.name, "tgid": g.telegram_group_id, "limit": g.max_students, "mark_full": True}
                for g in qs
            ]
        candidates = await asyncio.to_thread(_get_candidates)
        return await _pick_available_group(candidates)

    # score_range (default) — eski, ishlab turgan mantiq: faqat course bo'yicha filtr qo'shildi
    def _get_candidates():
        close_old_connections()
        if score is not None and score > 26:
            qs = Group.objects.filter(
                course_id=course_id,
                score_min__gte=27,
                telegram_group_id__isnull=False,
            ).exclude(telegram_group_id='').order_by('id')
        else:
            qs = Group.objects.filter(
                course_id=course_id,
                score_max__lte=26,
                telegram_group_id__isnull=False,
            ).exclude(telegram_group_id='').order_by('id')
        return [
            {"id": g.id, "name": g.name, "tgid": g.telegram_group_id, "limit": GROUP_MEMBER_LIMIT, "mark_full": False}
            for g in qs
        ]
    candidates = await asyncio.to_thread(_get_candidates)
    return await _pick_available_group(candidates)


async def save_student(telegram_id: int, data: dict, group_id: int):
    def _save():
        close_old_connections()
        student, _ = Student.objects.get_or_create(telegram_id=str(telegram_id))
        student.full_name  = data["full_name"]
        student.viloyat    = data["viloyat"]
        student.tuman      = data["tuman"]
        student.phone      = data["phone"]
        student.math_score = data.get("math_score")
        student.registered_course_id = data.get("course_id")
        student.role = data.get("role")
        student.save()
        group = Group.objects.get(id=group_id)
        student.groups.add(group)

    await asyncio.to_thread(_save)


async def update_student_extra(telegram_id: int, data: dict):
    """Mavjud student uchun qo'shimcha ma'lumotlarni yangilash."""
    def _upd():
        close_old_connections()
        Student.objects.filter(telegram_id=str(telegram_id)).update(
            viloyat=data["viloyat"],
            tuman=data["tuman"],
            phone=data["phone"],
            math_score=data.get("math_score"),
            registered_course_id=data.get("course_id"),
            role=data.get("role"),
        )

    await asyncio.to_thread(_upd)


# ---------------------------------------------------------------------------
# Inline keyboard yordamchilari
# ---------------------------------------------------------------------------

def viloyat_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    buttons = [
        InlineKeyboardButton(text=name, callback_data=f"vil:{name}")
        for name in REGIONS
    ]
    kb.add(*buttons)
    return kb


def tuman_keyboard(viloyat: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    tumanlar = REGIONS.get(viloyat, [])
    buttons = [
        InlineKeyboardButton(text=t, callback_data=f"tum:{t}")
        for t in tumanlar
    ]
    kb.add(*buttons)
    kb.add(InlineKeyboardButton(text="⬅️ Orqaga", callback_data="vil:back"))
    return kb


def phone_keyboard() -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    kb.add(KeyboardButton(text="📱 Raqamni yuborish", request_contact=True))
    kb.add(KeyboardButton(text="❌ Bekor qilish"))
    return kb


def role_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton(text="🎓 Talaba", callback_data="regrole_student"),
        InlineKeyboardButton(text="🧑‍🏫 O'qituvchi", callback_data="regrole_teacher"),
    )
    return kb


# ---------------------------------------------------------------------------
# KURS TANLASH (ro'yxatdan o'tishning 1-navbatdagi qadami)
# ---------------------------------------------------------------------------

REGISTRATION_CLOSED_TEXT = (
    "🔒 Hozircha kurslarga qabul yopiq.\n\n"
    f"📞 Iltimos, admin bilan bog'laning:\n{ADMIN_CONTACT}"
)


async def _open_courses() -> list:
    """Faol va qabuli ochiq kurslar."""
    from base_app.models import Course

    return await sync_to_async(list)(
        Course.objects.filter(is_active=True, registration_open=True).order_by('name')
    )


async def _is_registration_open(course_id) -> bool:
    from base_app.models import Course

    if not course_id:
        return bool(await _open_courses())
    return await sync_to_async(
        Course.objects.filter(id=course_id, is_active=True, registration_open=True).exists
    )()


async def _ask_course(target, state: FSMContext):
    """
    Faol (qabuli ochiq) kurslar ro'yxatini ko'rsatadi. Faqat bitta shunday kurs
    bo'lsa, savol berilmay avtomatik tanlanadi (bitta-kursli serverlarda oqim o'zgarmaydi).
    """
    courses = await _open_courses()

    if not courses:
        await target.answer(REGISTRATION_CLOSED_TEXT, reply_markup=ReplyKeyboardRemove())
        await state.finish()
        return

    if len(courses) == 1:
        course = courses[0]
        await state.update_data(course_id=course.id)
        await _after_course_chosen(target, state, course)
        return

    kb = InlineKeyboardMarkup(row_width=1)
    for c in courses:
        kb.add(InlineKeyboardButton(text=c.name, callback_data=f"regcourse_{c.id}"))
    await target.answer("📚 <b>Qaysi kursga ro'yxatdan o'tmoqchisiz?</b>", parse_mode="HTML", reply_markup=kb)
    await RegisterState.course.set()


async def _after_course_chosen(target, state: FSMContext, course):
    await target.answer(
        f"✅ Kurs: <b>{course.name}</b>\n\n🗺 <b>Viloyatingizni tanlang:</b>",
        parse_mode="HTML",
        reply_markup=viloyat_keyboard(),
    )
    await RegisterState.viloyat.set()


@dp.callback_query_handler(lambda c: c.data.startswith("regcourse_"), state=RegisterState.course)
async def step_course(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    from base_app.models import Course

    course_id = int(callback.data.split("_")[-1])
    if not await _is_registration_open(course_id):
        await callback.message.answer(REGISTRATION_CLOSED_TEXT, reply_markup=ReplyKeyboardRemove())
        await state.finish()
        return
    course = await sync_to_async(Course.objects.get)(id=course_id)
    await state.update_data(course_id=course_id)
    await _after_course_chosen(callback.message, state, course)


# ---------------------------------------------------------------------------
# RO'YXATDAN O'TISHNI YAKUNLASH (guruhga biriktirish)
# ---------------------------------------------------------------------------

async def _group_rejoin_lines(telegram_id) -> str:
    """Student DB'da a'zo bo'lgan guruhlaridan qay biri uchun u hali haqiqiy
    Telegram guruhga qo'shilmagan yoki undan chiqarilgan bo'lsa (CourseMembership
    orqali), o'sha guruhning taklif havolasini alohida qatorlar sifatida qaytaradi.
    MUHIM: payment_mode='bot' kursda hozirgi muddat (has_valid_course_access) —
    to'lov yoki admin grace period orqali — amal qilmasa, link BERILMAYDI (na
    yangi, hech qachon to'lamagan, na to'lamagani uchun chiqarilgan student uchun
    ham) — aks holda student /start bosib bepul (qayta) qo'shilib oladi. Bunday
    holda o'rniga "avval to'lang" xabari beriladi."""
    def _get():
        close_old_connections()
        from base_app.models import CourseMembership
        from base_app.bot_utils import has_valid_course_access

        try:
            s = Student.objects.prefetch_related('groups__course').get(telegram_id=str(telegram_id))
        except Student.DoesNotExist:
            return [], []
        groups_to_link = []  # (name, telegram_group_id) — fresh link keyin yaratiladi
        unpaid_courses = []
        for g in s.groups.all():
            # Faqat payment_mode='bot' kurslar uchun — chunki bu tekshiruv faqat
            # bizning to'lov-kick tsiklimizga tegishli. Qo'lda boshqariladigan
            # kurslarda (masalan Attestatsiya) group_left_at boshqa sabablarga
            # ko'ra ham bo'lishi mumkin (guruh almashtirish va h.k.) — u yerda bu
            # tekshiruv noto'g'ri bo'lardi.
            if not g.course or not g.telegram_group_id or g.course.payment_mode != 'bot':
                continue
            if not has_valid_course_access(s, g.course):
                unpaid_courses.append(g.course.name)
                continue
            membership = CourseMembership.objects.filter(student=s, course=g.course).first()
            not_joined = (not membership) or (not membership.group_joined_at) or membership.group_left_at
            if not_joined:
                groups_to_link.append((g.name, g.telegram_group_id))
        return groups_to_link, unpaid_courses

    groups_to_link, unpaid_courses = await asyncio.to_thread(_get)

    # DIQQAT: Group.invite_link (doimiy, saqlangan) ISHLATILMAYDI — u cheksiz
    # marta ishlatilishi mumkin (forward qilinsa ham). Har safar YANGI, faqat
    # bitta odam ishlata oladigan (member_limit=1) link yaratamiz.
    join_lines = []
    for name, tgid in groups_to_link:
        try:
            invite = await bot.create_chat_invite_link(
                chat_id=tgid, member_limit=1, expire_date=int(time.time()) + INVITE_EXPIRE_SECONDS,
            )
            join_lines.append(f"🔗 {name}: {invite.invite_link}")
        except Exception as e:
            logging.warning(f"Guruh '{name}' uchun 1-martalik link yaratib bo'lmadi: {e}")

    text = ""
    if unpaid_courses:
        courses_text = ", ".join(sorted(set(unpaid_courses)))
        text += (
            f"❌ <b>{courses_text}</b> guruhi/kanaliga qo'shilish uchun avval to'lov qilishingiz kerak "
            f"(yoki muddatingiz tugagan bo'lsa — uzaytiring).\n"
            f"💳 To'lovlarim bo'limidan davom eting.\n\n"
        )
    if join_lines:
        text += "⚠️ Siz hali quyidagi guruh(lar)ga qo'shilmagansiz:\n" + "\n".join(join_lines) + "\n\n"
    return text


async def _channel_invite_line(course_id, telegram_id=None) -> str:
    """Kurs uchun yopiq kanal bog'langan bo'lsa, taklif havolasini alohida qator
    sifatida qaytaradi (guruh linki bilan bir qatorda studentga yuboriladi).
    Student kanalga allaqachon qo'shilgan bo'lsa (CourseMembership.channel_joined_at),
    linkni qaytarmaydi — har safar /start bosganda qayta yuborilavermasligi uchun.
    payment_mode='bot' kursda joriy muddat (has_valid_course_access) amal
    qilmasa (na yangi hech to'lamagan, na to'lamagani uchun chiqarilgan bo'lsin)
    link BERILMAYDI — bepul (qayta) qo'shilishning oldini olish uchun
    (_group_rejoin_lines o'sha holatda alohida "avval to'lang" xabarini
    allaqachon ko'rsatadi)."""
    if not course_id:
        return ""

    def _get():
        close_old_connections()
        from base_app.models import Course, Student
        from base_app.bot_utils import has_valid_course_access
        from base_app.channels import channel_states, course_channels
        try:
            c = Course.objects.get(id=course_id)
        except Course.DoesNotExist:
            return []
        chans = course_channels(c)
        if not chans:
            return []
        if telegram_id is not None:
            student = Student.objects.filter(telegram_id=str(telegram_id)).first()
            if student and not has_valid_course_access(student, c):
                return []
            if student:
                st = channel_states(student, c)
                if any(inside for _, inside in st):
                    return []  # kanallardan biortasida bo'lsa yetarli
        if len(chans) > 1:
            return []  # qaysi kanalga qo'shishni operator hal qiladi
        return [(ch.telegram_id, ch.title) for ch in chans]

    pending = await asyncio.to_thread(_get)
    if not pending:
        return ""
    # DIQQAT: doimiy saqlangan linklar ISHLATILMAYDI — har safar YANGI, bitta odam ishlata oladigan
    # (member_limit=1) link yaratiladi.
    lines = ""
    for ch_id, title in pending:
        try:
            invite = await bot.create_chat_invite_link(
                chat_id=ch_id, member_limit=1, expire_date=int(time.time()) + INVITE_EXPIRE_SECONDS,
            )
        except Exception as e:
            logging.warning(f"Kanal uchun 1-martalik link yaratib bo'lmadi: {e}")
            continue
        lines += f"📢 {html.escape(title or 'Kanal')} — qo'shilish uchun:\n{invite.invite_link}\n\n"
    return lines


async def _group_invite_or_paywall_line(group: dict, course_id, telegram_id) -> str:
    """Kursga yozilgan studentga guruh linkini beradi — LEKIN payment_mode='bot' kursda
    to'lov/grace period yo'q bo'lsa (yangi, hech qachon to'lamagan student), link o'rniga
    nima uchun link yo'qligini va nima qilish kerakligini tushuntiradi (DB'dagi
    Student.groups yozuvi baribir saqlanadi — shu orqali 💳 To'lovlarim ko'rinadi va
    to'lovdan keyin link avtomatik yuboriladi)."""
    def _get():
        close_old_connections()
        from base_app.models import Course, Student
        from base_app.bot_utils import has_valid_course_access
        try:
            course = Course.objects.get(id=course_id)
            student = Student.objects.get(telegram_id=str(telegram_id))
        except (Course.DoesNotExist, Student.DoesNotExist):
            return True, "", None, False
        return has_valid_course_access(student, course), course.name, course.default_price, course.support_enabled

    ok, course_name, price, support = await asyncio.to_thread(_get)
    if ok:
        return f"🔗 Guruhga qo'shilish uchun havola:\n{group['invite_link']}\n\n"
    price_line = f"💵 Kurs narxi: <b>{int(price):,}</b> so'm\n".replace(",", " ") if price else ""
    ask_line = "❓ Savol bo'lsa, \"📩 Savol berish\" tugmasi orqali yozing.\n" if support else ""
    return (
        f"ℹ️ Siz <b>{course_name}</b> kursiga yozildingiz, lekin guruh va kanalga kirish uchun "
        f"avval to'lov qilish kerak.\n"
        f"{price_line}"
        f"💳 <b>To'lovlarim</b> bo'limiga o'tib to'lovni amalga oshiring — to'lov tasdiqlangach guruh "
        f"havolasi shu yerga avtomatik yuboriladi.\n"
        f"{ask_line}\n"
    )


async def _finalize_registration(send_msg, user_id: int, state: FSMContext, score: int = None, role: str = None):
    """
    Kurs strategiyasidan qat'i nazar ro'yxatdan o'tishning so'nggi qadami:
    guruh qidiradi, topilsa student+guruhni saqlaydi, topilmasa admin bilan
    bog'lanishni so'raydi. `send_msg` — Message yoki CallbackQuery.message
    (ikkalasida ham .answer() bor).
    """
    await state.update_data(math_score=score, role=role)
    data = await state.get_data()
    course_id = data.get("course_id")

    if not await _is_registration_open(course_id):
        await send_msg.answer(REGISTRATION_CLOSED_TEXT, reply_markup=ReplyKeyboardRemove())
        await state.finish()
        return

    await send_msg.answer("⏳ Ma'lumotlar tekshirilmoqda...", reply_markup=ReplyKeyboardRemove())

    # Agar student allaqachon biror guruhga qo'shilgan bo'lsa (masalan, admin
    # tomonidan yangi guruhga qo'lda biriktirilgan bo'lsa) — yangi guruh
    # qidirib, ortiqcha taklif havolasi YUBORMAYMIZ, u allaqachon guruhda.
    existing_groups = []
    if data.get("is_existing"):
        def _get_existing_groups():
            close_old_connections()
            s = Student.objects.get(telegram_id=str(user_id))
            return list(s.groups.all())

        existing_groups = await asyncio.to_thread(_get_existing_groups)

    # DB'da guruh topilmasa ham — balki admin studentni shu kursning Telegram
    # guruhiga qo'lda qo'shib qo'ygan (hali DB'ga yozilmagan, yoki student
    # umuman yangi). Shuni ham tekshiramiz — topilsa, o'sha guruhga biriktirib,
    # yangi guruh QIDIRMAYMIZ va taklif havolasi YUBORMAYMIZ.
    matched_group = None
    if not existing_groups and course_id:
        matched_group = await find_telegram_joined_group(course_id, user_id)

    if existing_groups or matched_group:
        def _save_and_link():
            close_old_connections()
            student_obj, _ = Student.objects.get_or_create(
                telegram_id=str(user_id), defaults={"full_name": data.get("full_name", "")}
            )
            student_obj.full_name = data.get("full_name", student_obj.full_name)
            student_obj.viloyat = data["viloyat"]
            student_obj.tuman = data["tuman"]
            student_obj.phone = data["phone"]
            student_obj.math_score = data.get("math_score")
            student_obj.registered_course_id = data.get("course_id")
            student_obj.role = data.get("role")
            student_obj.save()
            if matched_group:
                student_obj.groups.add(Group.objects.get(id=matched_group["id"]))
            return list(student_obj.groups.all())

        all_groups_after = await asyncio.to_thread(_save_and_link)

        if role:
            role_label = "Talaba" if role == "student" else "O'qituvchi"
            detail_line = f"🎓 Rol: {role_label}\n"
        elif score is not None:
            detail_line = f"📊 Ball: {score}/35\n"
        else:
            detail_line = ""

        group_names = ", ".join(g.name for g in all_groups_after)
        channel_line = await _channel_invite_line(course_id, telegram_id=user_id)
        await send_msg.answer(
            f"✅ <b>Ro'yxatdan muvaffaqiyatli o'tdingiz!</b>\n\n"
            f"👤 Ism: {data['full_name']}\n"
            f"🗺 Viloyat: {data['viloyat']}\n"
            f"🏘 Tuman: {data['tuman']}\n"
            f"{detail_line}\n"
            f"👥 Guruhingiz: <b>{group_names}</b>\n\n"
            f"✅ Siz allaqachon guruhga qo'shilgansiz — vazifa yuborishingiz mumkin!\n\n"
            f"{channel_line}",
            parse_mode="HTML",
            reply_markup=await build_vazifa_keyboard(user_id),
        )
        await state.finish()
        return

    group = await find_available_group(course_id, score=score, role=role)

    if group is None:
        await send_msg.answer(
            f"⚠️ Afsuski, hozircha sizga mos bo'sh guruh mavjud emas.\n\n"
            f"📞 Iltimos, admin bilan bog'laning:\n{ADMIN_CONTACT}",
            parse_mode="HTML",
            reply_markup=ReplyKeyboardRemove(),
        )
        if data.get("is_existing"):
            await update_student_extra(user_id, data)
        await state.finish()
        return

    try:
        if data.get("is_existing"):
            await update_student_extra(user_id, data)

            def _add_group():
                close_old_connections()
                s = Student.objects.get(telegram_id=str(user_id))
                g = Group.objects.get(id=group["id"])
                s.groups.add(g)

            await asyncio.to_thread(_add_group)
        else:
            await save_student(user_id, data, group["id"])
    except Exception as e:
        logging.error(f"save_student error for {user_id}: {e}")
        await send_msg.answer(
            "❌ Ma'lumotlarni saqlashda xatolik yuz berdi.\n"
            "Iltimos, admin bilan bog'laning: " + ADMIN_CONTACT,
        )
        await state.finish()
        return

    if role:
        role_label = "Talaba" if role == "student" else "O'qituvchi"
        detail_line = f"🎓 Rol: {role_label}\n"
    elif score is not None:
        detail_line = f"📊 Ball: {score}/35\n"
    else:
        detail_line = ""

    channel_line = await _channel_invite_line(course_id, telegram_id=user_id)
    group_access_line = await _group_invite_or_paywall_line(group, course_id, user_id)
    await send_msg.answer(
        f"✅ <b>Ro'yxatdan muvaffaqiyatli o'tdingiz!</b>\n\n"
        f"👤 Ism: {data['full_name']}\n"
        f"🗺 Viloyat: {data['viloyat']}\n"
        f"🏘 Tuman: {data['tuman']}\n"
        f"{detail_line}\n"
        f"👥 Yozilgan guruh: <b>{group['name']}</b>\n\n"
        f"{group_access_line}"
        f"{channel_line}"
        f"Guruhga qo'shilgach vazifa yuborishingiz mumkin bo'ladi.",
        parse_mode="HTML",
        reply_markup=await build_vazifa_keyboard(user_id),
    )
    await state.finish()


@dp.callback_query_handler(lambda c: c.data.startswith("regrole_"), state=RegisterState.role)
async def step_role(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    role = callback.data.split("_", 1)[1]  # "student" yoki "teacher"
    role_label = "Talaba" if role == "student" else "O'qituvchi"
    await callback.message.edit_text(f"✅ Rol: {role_label}")
    await _finalize_registration(callback.message, callback.from_user.id, state, role=role)


# ---------------------------------------------------------------------------
# CANCEL
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), Text(equals="❌ Bekor qilish", ignore_case=True), state="*")
async def cancel_registration(message: types.Message, state: FSMContext):
    cur = await state.get_state()
    if cur is None:
        return
    await state.finish()
    await message.answer(
        "❌ Bekor qilindi.\n\nQaytadan boshlash uchun /start ni bosing.",
        reply_markup=ReplyKeyboardRemove(),
    )


# ---------------------------------------------------------------------------
# START
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# YANGI KURSGA YOZILISH (eski talaba uchun)
# ---------------------------------------------------------------------------

async def _joinable_courses(telegram_id) -> list:
    """Talaba hali guruhida bo'lmagan ochiq kurslar. FAQAT talabaning barcha guruhlari
    yopilgan (faol bo'lmagan) kurslarda bo'lsa qaytaradi — faol kursdagi talabalarga
    hech narsa ko'rsatilmaydi (hozirgi kurslar oqimi o'zgarmaydi)."""
    def _get():
        close_old_connections()
        from base_app.models import Course
        try:
            s = Student.objects.get(telegram_id=str(telegram_id))
        except Student.DoesNotExist:
            return []
        own = list(s.groups.exclude(course__isnull=True).values_list('course_id', 'course__is_active'))
        if not own:
            # Guruhi yo'q: faqat ro'yxatdan o'tgan kursi yopilgan bo'lsa yangi kurs taklif qilinadi
            rc = s.registered_course
            if rc is not None and rc.is_active:
                return []
        elif any(active for _, active in own):
            return []
        own_ids = {cid for cid, _ in own}
        return list(
            Course.objects.filter(is_active=True, registration_open=True)
            .exclude(id__in=own_ids).order_by('name').values_list('id', 'name')
        )

    return await asyncio.to_thread(_get)


async def _offer_new_courses(message: types.Message):
    courses = await _joinable_courses(message.from_user.id)
    if not courses:
        return
    kb = InlineKeyboardMarkup(row_width=1)
    for cid, name in courses:
        kb.add(InlineKeyboardButton(text=f"🆕 {name} kursiga yozilish", callback_data=f"newcourse_{cid}"))
    await message.answer(
        "🆕 <b>Yangi kurs ochilgan!</b>\nYozilish uchun kursni tanlang:",
        parse_mode="HTML", reply_markup=kb,
    )


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("newcourse_"), state="*")
async def join_new_course(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    user_id = callback.from_user.id
    try:
        course_id = int(callback.data.split("_")[-1])
    except ValueError:
        return
    allowed = {cid: name for cid, name in await _joinable_courses(user_id)}
    if course_id not in allowed:
        await callback.message.answer(REGISTRATION_CLOSED_TEXT)
        return
    try:
        await callback.message.edit_reply_markup()
    except Exception:
        pass

    student = await get_student(user_id)
    from handlers.users import course_onboarding
    from base_app.models import Course
    if await asyncio.to_thread(course_onboarding.is_support_course_sync, course_id):
        # Operator tizimi kursi: viloyat/telefonlar to'liq bo'lmasa to'liq forma, aks holda qo'shimcha raqam
        await state.update_data(course_id=course_id, full_name=student["full_name"], is_existing=True,
                                phone=student.get("phone"))
        if not (student.get("viloyat") and student.get("tuman") and student.get("phone")):
            await _after_course_chosen(callback.message, state,
                                       await sync_to_async(Course.objects.get)(id=course_id))
        elif not student.get("phone2"):
            await course_onboarding.ask_phone2(callback.message, state)
        else:
            await state.finish()
            await course_onboarding.finish_onboarding_existing(callback.message, user_id, course_id)
        return
    group = await find_available_group(course_id, score=student.get("math_score"), role=student.get("role"))
    if not group:
        await callback.message.answer(
            f"⚠️ <b>{allowed[course_id]}</b> kursi uchun sizga mos bo'sh guruh topilmadi.\n\n"
            f"📞 Iltimos, admin bilan bog'laning:\n{ADMIN_CONTACT}",
            parse_mode="HTML",
        )
        return

    def _assign():
        close_old_connections()
        s = Student.objects.get(telegram_id=str(user_id))
        s.groups.add(Group.objects.get(id=group["id"]))
        # Eski (yopilgan) kurs o'rniga yangi kursni asosiy qilib qo'yamiz
        Student.objects.filter(pk=s.pk).update(registered_course_id=course_id)

    await asyncio.to_thread(_assign)

    channel_line = await _channel_invite_line(course_id, telegram_id=user_id)
    group_access_line = await _group_invite_or_paywall_line(group, course_id, user_id)
    await callback.message.answer(
        f"✅ <b>{allowed[course_id]}</b> kursiga yozildingiz!\n"
        f"👥 Guruh: <b>{group['name']}</b>\n\n"
        f"{group_access_line}{channel_line}"
        f"📝 Vazifa yuborish uchun pastdagi tugmalardan foydalaning.",
        parse_mode="HTML",
        reply_markup=await build_vazifa_keyboard(user_id),
    )

    from data.config import ADMINS as ADMIN_IDS
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                int(admin_id),
                f"🆕 <b>Eski talaba yangi kursga yozildi</b>\n\n"
                f"👤 {html.escape(student['full_name'])} (<code>{user_id}</code>)\n"
                f"📚 Kurs: <b>{html.escape(allowed[course_id])}</b>\n👥 Guruh: <b>{html.escape(group['name'])}</b>",
                parse_mode="HTML",
            )
        except Exception:
            pass


@dp.message_handler(IsPrivate(), commands=["start"], state="*")
async def cmd_start(message: types.Message, state: FSMContext):
    await state.finish()

    # Bog'langan xodim bo'lsa "📊 Panel" Menu Button'ni o'rnatadi (fon rejimida)
    asyncio.create_task(sync_staff_panel(message.from_user.id))

    if await is_any_admin(message.from_user.id):
        kb = build_admin_keyboard(is_superadmin(message.from_user.id), message.from_user.id)
        await message.answer("👋 Salom, Admin!", reply_markup=kb)
        return

    student = await get_student(message.from_user.id)

    if student["exists"]:
        from handlers.users.course_onboarding import route_existing_student
        if await route_existing_student(message, state, student):
            return
        # Barcha ma'lumotlar to'ldirilganmi? (math_score faqat "Ball oralig'i bo'yicha"
        # strategiyali kurslarda so'raladi, shuning uchun to'liqlik mezoni sifatida
        # math_score o'rniga "kurs tanlangani" ishlatiladi)
        has_extra = all([
            student.get("viloyat"),
            student.get("tuman"),
            student.get("phone"),
            student.get("registered_course_id") is not None,
        ])
        if has_extra:
            groups = student.get("groups", [])
            if groups:
                # Student boshqa guruhga ham (Telegram orqali, link bilan) qo'shilgan bo'lishi
                # mumkin, lekin bu hali bazaga yozilmagan bo'lishi mumkin — /start bosganda
                # shuni tekshirib, topilsa avtomatik biriktiramiz (masalan "muhokama" guruhlari).
                def _get_missing_groups():
                    close_old_connections()
                    s = Student.objects.get(telegram_id=str(message.from_user.id))
                    linked_ids = set(s.groups.values_list('id', flat=True))
                    return list(
                        Group.objects.exclude(id__in=linked_ids)
                        .exclude(telegram_group_id__isnull=True)
                        .exclude(telegram_group_id='')
                    )

                async def _link_missing_in_background(tg_id=message.from_user.id):
                    """Telegram'da a'zo bo'lib, bazaga yozilmagan guruhlarni jim biriktiradi.
                    Javobni sekinlashtirmaslik uchun /start javobidan KEYIN fonda bajariladi."""
                    try:
                        missing_groups = await asyncio.to_thread(_get_missing_groups)
                        sem = asyncio.Semaphore(10)

                        async def _check(g):
                            async with sem:
                                try:
                                    m = await asyncio.wait_for(bot.get_chat_member(g.telegram_group_id, tg_id), timeout=8)
                                except Exception:
                                    return None
                            return g.id if m.status in ("member", "administrator", "creator") else None

                        ids = [x for x in await asyncio.gather(*[_check(g) for g in missing_groups]) if x]
                        if ids:
                            def _link():
                                close_old_connections()
                                s = Student.objects.get(telegram_id=str(tg_id))
                                s.groups.add(*Group.objects.filter(id__in=ids))
                            await asyncio.to_thread(_link)
                    except Exception:
                        pass

                asyncio.create_task(_link_missing_in_background())

                g_text = "\n".join(f"   • {g['name']}" for g in groups)
                group_rejoin_lines = await _group_rejoin_lines(message.from_user.id)
                channel_line = await _channel_invite_line(
                    student.get("registered_course_id"), telegram_id=message.from_user.id
                )
                await message.answer(
                    f"👋 Xush kelibsiz, {student['full_name']}!\n\n"
                    f"👥 Guruhlar:\n{g_text}\n\n"
                    f"{group_rejoin_lines}"
                    f"{channel_line}"
                    f"📝 Vazifa yuborish uchun pastdagi tugmalardan foydalaning.",
                    parse_mode="HTML",
                    reply_markup=await build_vazifa_keyboard(message.from_user.id),
                )
                await _offer_new_courses(message)
            else:
                # Ro'yxatdan o'tgan, lekin guruh yo'q — qayta urinib ko'ramiz
                # (masalan, avval mos guruh bo'lmagan, admin keyin guruh qo'shgan bo'lishi mumkin)
                score = student.get("math_score")
                course_id = student.get("registered_course_id")
                role = student.get("role")

                if not await _is_registration_open(course_id):
                    # Eski (yopilgan) kursda o'qigan, guruhi yo'q talaba — yangi ochiq kursni taklif qilamiz
                    if await _joinable_courses(message.from_user.id):
                        await message.answer(f"👋 Xush kelibsiz, {student['full_name']}!",
                                             reply_markup=ReplyKeyboardRemove())
                        await _offer_new_courses(message)
                        return
                    await message.answer(
                        f"👋 Xush kelibsiz, {student['full_name']}!\n\n{REGISTRATION_CLOSED_TEXT}",
                        reply_markup=ReplyKeyboardRemove(),
                    )
                    return

                # Avval: student shu kursning biror guruhiga Telegram orqali
                # allaqachon a'zo emasmi (admin qo'lda qo'shgan bo'lishi mumkin)?
                # Shunday bo'lsa, yangi guruh qidirib, taklif havolasi
                # YUBORMAYMIZ — to'g'ridan-to'g'ri o'sha guruhga biriktiramiz.
                matched_group = await find_telegram_joined_group(course_id, message.from_user.id) if course_id else None

                if role:
                    role_label = "Talaba" if role == "student" else "O'qituvchi"
                    detail_line = f"🎓 Rol: {role_label}\n"
                elif score is not None:
                    detail_line = f"📊 Ball: {score}/35\n"
                else:
                    detail_line = ""

                if matched_group:
                    def _link_matched():
                        close_old_connections()
                        s = Student.objects.get(telegram_id=str(message.from_user.id))
                        s.groups.add(Group.objects.get(id=matched_group["id"]))

                    await asyncio.to_thread(_link_matched)

                    channel_line = await _channel_invite_line(course_id, telegram_id=message.from_user.id)
                    await message.answer(
                        f"👋 Xush kelibsiz, {student['full_name']}!\n\n"
                        f"✅ Siz allaqachon <b>{matched_group['name']}</b> guruhida ekansiz — tizimga yozildingiz!\n\n"
                        f"{channel_line}"
                        f"📝 Vazifa yuborish uchun pastdagi tugmalardan foydalaning.",
                        parse_mode="HTML",
                        reply_markup=await build_vazifa_keyboard(message.from_user.id),
                    )
                    return

                group = await find_available_group(course_id, score=score, role=role)

                if group:
                    # Avtomatik guruhga biriktirish
                    def _assign_group():
                        close_old_connections()
                        s = Student.objects.get(telegram_id=str(message.from_user.id))
                        g = Group.objects.get(id=group["id"])
                        s.groups.add(g)

                    await asyncio.to_thread(_assign_group)

                    channel_line = await _channel_invite_line(course_id, telegram_id=message.from_user.id)
                    group_access_line = await _group_invite_or_paywall_line(group, course_id, message.from_user.id)
                    await message.answer(
                        f"👋 Xush kelibsiz, {student['full_name']}!\n\n"
                        f"✅ Siz <b>{group['name']}</b> guruhiga yozildingiz!\n\n"
                        f"{group_access_line}"
                        f"{channel_line}"
                        f"📝 Vazifa yuborish uchun pastdagi tugmalardan foydalaning.",
                        parse_mode="HTML",
                        reply_markup=await build_vazifa_keyboard(message.from_user.id),
                    )

                    # Adminga xabar
                    from data.config import ADMINS as ADMIN_IDS
                    for admin_id in ADMIN_IDS:
                        try:
                            await bot.send_message(
                                int(admin_id),
                                f"✅ <b>Avtomatik guruhga yozildi</b>\n\n"
                                f"👤 {student['full_name']} (<code>{message.from_user.id}</code>)\n"
                                f"{detail_line}"
                                f"👥 Guruh: <b>{group['name']}</b>",
                                parse_mode="HTML",
                            )
                        except Exception:
                            pass
                else:
                    # Mos guruh yo'q — admin hal qiladi
                    await message.answer(
                        f"👋 Xush kelibsiz, {student['full_name']}!\n\n"
                        f"⚠️ Sizga mos bo'sh guruh topilmadi.\n\n"
                        f"📞 Iltimos, admin bilan bog'laning:\n"
                        f"{ADMIN_CONTACT}",
                        parse_mode="HTML",
                        reply_markup=ReplyKeyboardRemove(),
                    )

                    from data.config import ADMINS as ADMIN_IDS
                    for admin_id in ADMIN_IDS:
                        try:
                            await bot.send_message(
                                int(admin_id),
                                f"🔔 <b>Guruhsiz student</b>\n\n"
                                f"👤 {student['full_name']} (<code>{message.from_user.id}</code>)\n"
                                f"{detail_line}"
                                f"❌ Mos bo'sh guruh topilmadi\n\n"
                                f"➕ 👥 Guruhlarni boshqarish (yoki Django admin) orqali qo'lda biriktiring.",
                                parse_mode="HTML",
                            )
                        except Exception:
                            pass
            return

        # Mavjud user, lekin qo'shimcha ma'lumotlar to'ldirilmagan
        if not await _open_courses():
            await message.answer(
                f"👋 Xush kelibsiz, {student['full_name']}!\n\n{REGISTRATION_CLOSED_TEXT}",
                reply_markup=ReplyKeyboardRemove(),
            )
            return
        await state.update_data(
            full_name=student["full_name"],
            is_existing=True,
        )
        await message.answer(
            f"👋 Xush kelibsiz, {student['full_name']}!\n\n"
            "Bir necha qo'shimcha ma'lumot kerak.",
            parse_mode="HTML",
            reply_markup=ReplyKeyboardRemove(),
        )
        await _ask_course(message, state)
        return

    # Yangi user — qabul yopiq bo'lsa, ro'yxatdan o'tkazmaymiz
    if not await _open_courses():
        await message.answer(
            f"👋 Assalomu alaykum!\n\n{REGISTRATION_CLOSED_TEXT}",
            reply_markup=ReplyKeyboardRemove(),
        )
        return

    # Yangi user — to'liq forma
    await message.answer(
        "👋 Assalomu alaykum!\n\n"
        "Ro'yxatdan o'tish uchun bir necha savol beramiz.\n\n"
        "📝 <b>To'liq ismingizni kiriting:</b>\n"
        "<i>Masalan: Karimov Jasur Aliyevich</i>",
        parse_mode="HTML",
        reply_markup=cancel_key,
    )
    await RegisterState.full_name.set()


# ---------------------------------------------------------------------------
# 1-QADAM: F.I.Sh
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), state=RegisterState.full_name)
async def step_full_name(message: types.Message, state: FSMContext):
    if message.text == "❌ Bekor qilish":
        await state.finish()
        await message.answer("❌ Bekor qilindi.", reply_markup=ReplyKeyboardRemove())
        return

    name = message.text.strip()
    if len(name) < 5:
        await message.answer("❌ Ism juda qisqa. Iltimos, to'liq F.I.Sh kiriting:")
        return
    if len(name) > 100:
        await message.answer("❌ Ism juda uzun. Qaytadan kiriting:")
        return

    await state.update_data(full_name=name)
    await message.answer("✅ Yaxshi!", reply_markup=ReplyKeyboardRemove())
    await _ask_course(message, state)


# ---------------------------------------------------------------------------
# 2-QADAM: Viloyat (inline callback)
# ---------------------------------------------------------------------------

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("vil:"), state=RegisterState.viloyat)
async def step_viloyat(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    value = callback.data[4:]

    if value == "back":
        # yangi user → ismga qayt, mavjud user → bu yo'lga kelmaydi
        data = await state.get_data()
        if data.get("is_existing"):
            await callback.message.edit_text("❌ Bekor qilindi.")
            await state.finish()
        else:
            await callback.message.edit_text(
                "📝 <b>To'liq ismingizni kiriting:</b>",
                parse_mode="HTML",
            )
            await RegisterState.full_name.set()
        return

    await state.update_data(viloyat=value)
    await callback.message.edit_text(
        f"✅ Viloyat: <b>{value}</b>\n\n🏘 <b>Tumaning/shahringizni tanlang:</b>",
        parse_mode="HTML",
        reply_markup=tuman_keyboard(value),
    )
    await RegisterState.tuman.set()


# ---------------------------------------------------------------------------
# 3-QADAM: Tuman (inline callback)
# ---------------------------------------------------------------------------

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("tum:"), state=RegisterState.tuman)
async def step_tuman(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    tuman = callback.data[4:]
    data = await state.get_data()

    await state.update_data(tuman=tuman)
    await callback.message.edit_text(
        f"✅ Viloyat: <b>{data['viloyat']}</b>\n"
        f"✅ Tuman: <b>{tuman}</b>\n\n"
        f"📱 <b>Telefon raqamingizni yuboring:</b>",
        parse_mode="HTML",
    )
    await callback.message.answer(
        "👇 Tugmani bosing yoki raqamni qo'lda kiriting (+998XXXXXXXXX):",
        reply_markup=phone_keyboard(),
    )
    await RegisterState.phone.set()


@dp.callback_query_handler(lambda c: c.data == "vil:back", state=RegisterState.tuman)
async def step_tuman_back(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.edit_text(
        "🗺 <b>Viloyatingizni tanlang:</b>",
        parse_mode="HTML",
        reply_markup=viloyat_keyboard(),
    )
    await RegisterState.viloyat.set()


# ---------------------------------------------------------------------------
# 4-QADAM: Telefon raqam
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), content_types=types.ContentType.CONTACT, state=RegisterState.phone)
async def step_phone_contact(message: types.Message, state: FSMContext):
    phone = message.contact.phone_number
    if not phone.startswith("+"):
        phone = "+" + phone
    await state.update_data(phone=phone)
    await _after_phone(message, state)


@dp.message_handler(IsPrivate(), state=RegisterState.phone)
async def step_phone_text(message: types.Message, state: FSMContext):
    if message.text == "❌ Bekor qilish":
        await state.finish()
        await message.answer("❌ Bekor qilindi.", reply_markup=ReplyKeyboardRemove())
        return

    phone = message.text.strip()
    if not _is_valid_phone(phone):
        await message.answer(
            "❌ Noto'g'ri format. Iltimos, +998XXXXXXXXX ko'rinishida kiriting:"
        )
        return

    await state.update_data(phone=phone)
    await _after_phone(message, state)


def _is_valid_phone(phone: str) -> bool:
    import re
    return bool(re.match(r"^\+?998\d{9}$", phone.replace(" ", "").replace("-", "")))


async def _after_phone(message: types.Message, state: FSMContext):
    """
    Telefondan keyingi qadam kurs strategiyasiga bog'liq:
      - role:        "Talaba/O'qituvchi" so'raladi
      - score_range: matematika balli so'raladi
      - capacity:    hech narsa so'ralmaydi, to'g'ridan-to'g'ri guruh qidiriladi
    """
    from base_app.models import Course

    data = await state.get_data()
    course = await sync_to_async(Course.objects.get)(id=data["course_id"])
    if course.support_enabled:
        # Operator tizimi kursi: qo'shimcha telefon so'raladi, guruh/kanal havolasini adminlar beradi
        from handlers.users.course_onboarding import ask_phone2
        await message.answer("✅ Telefon raqam saqlandi!", reply_markup=ReplyKeyboardRemove())
        await ask_phone2(message, state)
        return
    strategy = course.registration_strategy

    if strategy == 'role':
        await message.answer("✅ Telefon raqam saqlandi!", reply_markup=ReplyKeyboardRemove())
        await message.answer("🧑‍🎓 <b>Siz kimsiz?</b>", parse_mode="HTML", reply_markup=role_keyboard())
        await RegisterState.role.set()
    elif strategy == 'score_range':
        await message.answer(
            "✅ Telefon raqam saqlandi!\n\n"
            "📊 <b>Oxirgi attestatsiya imtihonida matematika qismidan "
            "nechta to'g'ri javob topgansiz?</b>\n\n"
            "Jami 35 ta savol. <b>Faqat raqam kiriting (1–35):</b>",
            parse_mode="HTML",
            reply_markup=cancel_key,
        )
        await RegisterState.math_score.set()
    else:  # capacity
        await message.answer("✅ Telefon raqam saqlandi!", reply_markup=ReplyKeyboardRemove())
        await _finalize_registration(message, message.from_user.id, state)


# ---------------------------------------------------------------------------
# 5-QADAM: Math score → guruh tanlash
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), state=RegisterState.math_score)
async def step_math_score(message: types.Message, state: FSMContext):
    if message.text == "❌ Bekor qilish":
        await state.finish()
        await message.answer("❌ Bekor qilindi.", reply_markup=ReplyKeyboardRemove())
        return

    text = message.text.strip()
    if not text.isdigit():
        await message.answer("❌ Faqat raqam kiriting (1–35):")
        return

    score = int(text)
    if not (1 <= score <= 35):
        await message.answer("❌ Raqam 1 dan 35 gacha bo'lishi kerak:")
        return

    await _finalize_registration(message, message.from_user.id, state, score=score)


# ---------------------------------------------------------------------------
# PROFIL
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), Text(equals="👤 Profil"), state="*")
async def show_profile(message: types.Message, state: FSMContext):
    try:
        await state.finish()
    except Exception:
        pass

    student = await get_student(message.from_user.id)
    if not student["exists"]:
        await message.answer("❌ Siz ro'yxatdan o'tmagansiz. /start ni bosing.")
        return

    groups = student.get("groups", [])
    g_text = "\n".join(f"   • {g['name']}" for g in groups) if groups else "Guruh biriktirilmagan"

    text = (
        f"📋 <b>Profil</b>\n\n"
        f"👤 <b>Ism:</b> {student['full_name']}\n"
        f"🗺 <b>Viloyat:</b> {student['viloyat'] or '—'}\n"
        f"🏘 <b>Tuman:</b> {student['tuman'] or '—'}\n"
        f"📱 <b>Telefon:</b> {student['phone'] or '—'}\n"
        f"📊 <b>Math ball:</b> {student['math_score'] if student['math_score'] is not None else '—'}/35\n\n"
        f"👥 <b>Guruhlar:</b>\n{g_text}"
    )

    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("✏️ Ismni o'zgartirish", callback_data="change_name"))

    await message.answer(text, parse_mode="HTML", reply_markup=kb)


@dp.callback_query_handler(Text(equals="change_name"), state="*")
async def request_name_change(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.answer(
        "✏️ Yangi ism familiyangizni kiriting:\n"
        "(Misol: Karimov Jasur)\n\nBekor qilish uchun /start ni bosing."
    )
    await RegisterState.change_name.set()


@dp.message_handler(IsPrivate(), state=RegisterState.change_name)
async def process_name_change(message: types.Message, state: FSMContext):
    new_name = message.text.strip()
    if len(new_name) < 3:
        await message.answer("❌ Ism juda qisqa. Qaytadan kiriting:")
        return
    if len(new_name) > 100:
        await message.answer("❌ Ism juda uzun. Qaytadan kiriting:")
        return

    telegram_id = message.from_user.id

    def _update():
        close_old_connections()
        Student.objects.filter(telegram_id=str(telegram_id)).update(full_name=new_name)

    await asyncio.to_thread(_update)

    if await is_any_admin(telegram_id):
        keyboard = build_admin_keyboard(is_superadmin(telegram_id), telegram_id)
    else:
        keyboard = await build_vazifa_keyboard(telegram_id)
    await message.answer(
        f"✅ Ismingiz o'zgartirildi!\n\n👤 Yangi ism: {new_name}",
        reply_markup=keyboard,
    )
    await state.finish()


# ---------------------------------------------------------------------------
# NATIJALARIM
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), Text(equals="📊 Natijalarim"), state="*")
async def show_results(message: types.Message, state: FSMContext):
    import aiohttp
    from data.config import API_BASE_URL

    try:
        await state.finish()
    except Exception:
        pass

    telegram_id = message.from_user.id
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/students/{telegram_id}/results/") as resp:
            if resp.status == 404:
                err = await resp.json()
                if "no groups" in err.get("error", "").lower():
                    await message.answer(
                        "⚠️ Sizga guruh biriktirilmagan.\n\n"
                        f"📞 Admin bilan bog'laning: {ADMIN_CONTACT}"
                    )
                else:
                    await message.answer("❌ Siz ro'yxatdan o'tmagansiz. /start ni bosing.")
                return
            elif resp.status != 200:
                await message.answer("❌ Ma'lumot olishda xatolik. Qayta urinib ko'ring.")
                return
            data = await resp.json()

    full_name = data.get("full_name", "N/A")
    results = data.get("results", [])

    if not results:
        await message.answer(f"👤 {full_name}\n\n📊 Natijalar hali yo'q")
        return

    lines = (
        "<b>📊 NATIJALARIM</b>\n\n"
        f"<b>👤 {full_name}</b>\n\n"
        "<pre>"
        "┌────────────────────────────┬──────┐\n"
        "│ Mavzu                      │ Ball │\n"
        "├────────────────────────────┼──────┤\n"
    )
    for r in results:
        title = r.get("topic_title", "N/A")[:25]
        grade = r.get("grade", 0)
        lines += f"│ {title:<26} │ {grade:>4} │\n"
    lines += "└────────────────────────────┴──────┘</pre>"

    await message.answer(lines, parse_mode="HTML")
