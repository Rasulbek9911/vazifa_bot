from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, WebAppInfo
from asgiref.sync import sync_to_async
import hashlib
import hmac

from data.config import BOT_TOKEN

# Ballarim WebApp — matematikapro.uz markaziy ball ledgeridan to'g'ridan o'qiydi
# (sayt bilan aynan bir xil raqam). Telegram WebApp initData.user.id orqali
# telegram_id ni oladi — imzolangan token shart emas.
BALL_WEBAPP_URL = "https://matematikapro.uz/ball-webapp"
# Reyting WebApp — sayt /reyting bilan AYNAN bir xil Top 600 (ortiqcha narsasiz).
REYTING_WEBAPP_URL = "https://matematikapro.uz/reyting-webapp"
VAZIFA_TEST_WEBAPP = "https://vazifa.matematikapro.uz/vazifa-test/"
VAZIFA_PROFILE_WEBAPP = "https://vazifa.matematikapro.uz/vazifa-profile/"


def _vazifa_webapp_url(base_url: str, telegram_id) -> str:
    """Reply-keyboard WebApp'lari initData olmaydi — backend tekshiradigan
    imzolangan token qo'shamiz (base_app/vazifa_webapp_views._verify_link_token)."""
    if telegram_id is None:
        return base_url
    sig = hmac.new(
        BOT_TOKEN.encode(), f"vazifa-webapp:{telegram_id}".encode(), hashlib.sha256
    ).hexdigest()
    return f"{base_url}?t={telegram_id}.{sig}"


def _ballarim_button(telegram_id=None) -> KeyboardButton:
    """💯 Ballarim — markaziy ball tarixi (WebApp). Sayt /ball-webapp sahifasini
    ochadi; u sayt /profile bilan aynan bir xil jami ball + paginatsiyali tarixni
    ko'rsatadi. Reply-keyboard WebApp initData bermaydi — telegram_id ni URL'ga
    qo'shamiz (sayt `?tg=` ni o'qiydi)."""
    url = BALL_WEBAPP_URL
    if telegram_id is not None:
        url = f"{BALL_WEBAPP_URL}?tg={telegram_id}"
    return KeyboardButton(text='💯 Ballarim', web_app=WebAppInfo(url=url))


def _rating_button(telegram_id=None, is_admin=False) -> KeyboardButton:
    # Student: WebApp → sayt /reyting-webapp (Top 600, saytdagidek, ortiqcha narsasiz).
    # Admin: matn tugma — rating_handler admin menyusi (kurs bo'yicha hisobot) ishlaydi.
    if is_admin:
        return KeyboardButton(text='🏆 Reyting')
    # Reply-keyboard WebApp initData bermaydi — o'z o'rni (sticky "Siz") paneli uchun
    # telegram_id ni URL'ga qo'shib yuboramiz (sayt `?tg=` ni o'qiydi).
    url = REYTING_WEBAPP_URL
    if telegram_id is not None:
        url = f"{REYTING_WEBAPP_URL}?tg={telegram_id}"
    return KeyboardButton(text='🏆 Reyting', web_app=WebAppInfo(url=url))

vazifa_key = ReplyKeyboardMarkup(
    keyboard = [
        [KeyboardButton(text='/start')],
        [
            KeyboardButton(text='📝 Uyga vazifa', web_app=WebAppInfo(url=VAZIFA_TEST_WEBAPP)),
            KeyboardButton(text='🗓 Davomat'),
        ],
        [
            KeyboardButton(text='👤 Profil', web_app=WebAppInfo(url=VAZIFA_PROFILE_WEBAPP)),
            _rating_button(),
        ],
        [
            _ballarim_button(),
        ],
        [
            KeyboardButton(text='🔗 Saytga kirish'),
        ],
    ],
    resize_keyboard=True
)


@sync_to_async
def _student_has_assignment_course(telegram_id) -> bool:
    """Student a'zo bo'lgan faol kurslardan birortasida has_assignments=True bo'lsa True"""
    from base_app.models import Student

    try:
        student = Student.objects.get(telegram_id=str(telegram_id))
    except Student.DoesNotExist:
        return False

    return student.groups.filter(
        course__is_active=True, course__has_assignments=True
    ).exists()


@sync_to_async
def _student_has_bot_payment_course(telegram_id) -> bool:
    """Student a'zo bo'lgan faol kurslardan birortasida payment_mode='bot' bo'lsa True"""
    from base_app.models import Student

    try:
        student = Student.objects.get(telegram_id=str(telegram_id))
    except Student.DoesNotExist:
        return False

    return student.groups.filter(
        course__is_active=True, course__payment_mode='bot'
    ).exists()


AI_WEBAPP_URL = "https://vazifa.matematikapro.uz/miniapp/ai/"


@sync_to_async
def _student_ai_eligible(telegram_id) -> bool:
    """AI yordamchi: faol kursga to'lov qilgan talaba bo'lsa True"""
    from base_app.models import Student
    from base_app.ai_mentor import is_eligible, admin_only
    from data.config import ADMINS
    from django.db import close_old_connections

    if admin_only():
        return str(telegram_id) in {str(a).strip() for a in ADMINS}
    close_old_connections()
    student = Student.objects.filter(telegram_id=str(telegram_id)).first()
    return bool(student and is_eligible(student))


SUPPORT_BUTTON_TEXT = '📩 Savol berish'
SUPPORT_EXIT_TEXT = '❌ Savolni yakunlash'

support_mode_key = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=SUPPORT_EXIT_TEXT)]],
    resize_keyboard=True,
)


@sync_to_async
def _student_has_support_course(telegram_id) -> bool:
    """Operator tizimi (support_enabled) yoqilgan kurs talabasi bo'lsa True"""
    from base_app.models import Student
    from base_app.support import support_students

    return support_students(Student.objects.filter(telegram_id=str(telegram_id))).exists()


async def build_vazifa_keyboard(telegram_id) -> ReplyKeyboardMarkup:
    """Studentning kurslariga qarab 'To\'lovlarim' tugmasini shartli qo'shadi"""
    show_balance = await _student_has_bot_payment_course(telegram_id)
    show_support = await _student_has_support_course(telegram_id)
    # Admin bo'lsa reyting matn tugma (admin menyusi) — aks holda WebApp (Top 600).
    try:
        from utils.permissions import is_any_admin
        is_admin = await is_any_admin(telegram_id)
    except Exception:
        is_admin = False

    first_row = [KeyboardButton(text='📝 Uyga vazifa', web_app=WebAppInfo(url=_vazifa_webapp_url(VAZIFA_TEST_WEBAPP, telegram_id)))]
    first_row.append(KeyboardButton(text='🗓 Davomat'))

    third_row = [_ballarim_button(telegram_id)]  # '📊 Natijalarim' menyudan olib tashlangan
    if show_balance:
        third_row.append(KeyboardButton(text='💳 To\'lovlarim'))
    third_row.append(KeyboardButton(text='🛒 Kurs sotib olish'))

    rows = [
        [KeyboardButton(text='/start')],  # eng yuqorida: bosilsa /start buyrug'i yuboriladi
        first_row,
        [KeyboardButton(text='🧮 Mock test yechish')],  # @MilliyRash_bot (sertifikat/Rasch) ga havola
        [
            # 🔗 Saytga kirish — Profil o'rnida, scroll qilmasdan ko'rinishi uchun
            # yuqoriroqqa ko'chirildi (pastki qatorda ba'zi userlarda bosilmas edi).
            KeyboardButton(text='🔗 Saytga kirish'),
            _rating_button(telegram_id, is_admin),
        ],
        third_row,
    ]
    last_row = []
    if await _student_ai_eligible(telegram_id):
        last_row.append(KeyboardButton(
            text='🤖 AI yordamchi',
            web_app=WebAppInfo(url=_vazifa_webapp_url(AI_WEBAPP_URL, telegram_id))))
    # '📩 Savol berish' menyudan olib tashlangan (handler saqlangan; erkin xabarlar catch-all orqali baribir operatorga boradi)
    if last_row:
        rows.append(last_row)

    # 👤 Profil — Saytga kirish o'rniga pastga tushirildi.
    rows.append([KeyboardButton(text='👤 Profil', web_app=WebAppInfo(url=_vazifa_webapp_url(VAZIFA_PROFILE_WEBAPP, telegram_id)))])

    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def build_admin_keyboard(is_superadmin: bool = True, telegram_id=None) -> ReplyKeyboardMarkup:
    """Kurs admini uchun faqat o'z kursiga tegishli funksiyalar; superadmin uchun
    qo'shimcha ravishda kurs yaratish/boshqarish tugmalari ham qo'shiladi."""
    keyboard = [
        [
            KeyboardButton(text='🔧 Test javoblarini o\'zgartirish'),
            KeyboardButton(text="➕ Mavzu qo'shish"),
        ],
        [
            KeyboardButton(text='📢 Broadcast'),
            KeyboardButton(text='📅 Davomat sessiyasi'),
        ],
        [
            KeyboardButton(text="👥 Guruhlarni boshqarish"),
        ],
    ]
    if is_superadmin:
        keyboard.append([
            KeyboardButton(text="➕ Kurs qo'shish"),
            KeyboardButton(text="📚 Kurslarni boshqarish"),
        ])
    # 🔗 Saytga kirish — adminlarda ham (bot orqali shu akkaunt bilan saytga login)
    keyboard.append([KeyboardButton(text='🔗 Saytga kirish')])
    # AI yordamchi (sinov): faqat ADMINS ro'yxatidagilarga
    from data.config import ADMINS
    if telegram_id is not None and str(telegram_id) in {str(a).strip() for a in ADMINS}:
        keyboard.append([KeyboardButton(
            text='🤖 AI yordamchi',
            web_app=WebAppInfo(url=_vazifa_webapp_url(AI_WEBAPP_URL, telegram_id)))])
    return ReplyKeyboardMarkup(keyboard=keyboard, resize_keyboard=True)


# Orqaga moslik uchun — superadmin ko'rinishi
admin_key = build_admin_keyboard(is_superadmin=True)

cancel_key = ReplyKeyboardMarkup(
    keyboard = [
        [
            KeyboardButton(text='❌ Bekor qilish'),
        ],
    ],
    resize_keyboard=True
)