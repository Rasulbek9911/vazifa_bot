"""
Reyting handler: 🏆 Reyting tugmasi — UNIFIED (markaziy ball tizimi, matematikapro.uz).

Eski coin (tanga) reytingi o'rniga endi saytning yagona ball reytingini ko'rsatadi.
Admin monitoring (oylik coin hisobotlari) pastda saqlanib qoldi — ular tarixiy
ma'lumot uchun; yangi ball push signals.py orqali boradi.
"""
import os
import aiohttp
import pytz
from datetime import datetime
from io import BytesIO
from urllib.parse import quote
from aiogram import types
from aiogram.dispatcher import FSMContext
from data.config import API_BASE_URL, ADMIN_USERNAME
from loader import dp, bot
from asgiref.sync import sync_to_async
from filters.is_private import IsPrivate
from filters.is_any_admin import IsAnyAdmin
from handlers.users.admin_handlers import MONTH_NAMES_UZ
from utils.permissions import is_any_admin, is_course_admin_id
from utils.admin_courses import get_admin_course_ids

TASHKENT_TZ = pytz.timezone("Asia/Tashkent")


def _current_year_month():
    now = datetime.now(TASHKENT_TZ)
    return now.year, now.month


MEDAL = {1: "🥇", 2: "🥈", 3: "🥉"}


# ── Unified ball reytingi (matematikapro.uz markaziy ball tizimi) ──────────
_SITE_API_BASE = os.environ.get("MATEMATIKAPRO_API_URL", "https://10.10.1.2/api").rstrip("/")
_SITE_API_HOST = os.environ.get("MATEMATIKAPRO_API_HOST", "matematikapro.uz")
_SITE_API_KEY = os.environ.get("VAZIFA_BOT_API_KEY", "").strip()


async def _site_fetch(path: str):
    """matematikapro.uz sayt API (privat IP, Host header, X-Api-Key, ssl=False)."""
    headers = {"Host": _SITE_API_HOST}
    if _SITE_API_KEY:
        headers["X-Api-Key"] = _SITE_API_KEY
    try:
        timeout = aiohttp.ClientTimeout(total=12)
        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as s:
            async with s.get(f"{_SITE_API_BASE}{path}", headers=headers) as r:
                if r.status != 200:
                    return None
                return await r.json()
    except Exception:
        return None


def _build_unified_text(top: list, me: dict) -> str:
    lines = ["🏆 <b>Top 600 reyting</b>\n"]
    if not top:
        lines.append("Hozircha hech kim ball to'plamagan.")
    else:
        for e in top:
            medal = MEDAL.get(e["rank"], f"{e['rank']}.")
            lines.append(f"{medal} {e['ism']} — <b>{e['jami_ball']}</b> ball")
    lines.append("")
    # Faqat Top 600 ichidagi o'rin ko'rsatiladi. Undan pastda — o'rin raqami
    # umuman ko'rsatilmaydi (faqat jami ball).
    orin = me.get("orin") if me else None
    if orin and orin <= 600:
        lines.append(
            f"📍 Sizning o'rningiz: <b>{orin}</b>\n"
            f"💯 Jami ballingiz: <b>{me['jami_ball']}</b> ball"
        )
    elif me and me.get("jami_ball"):
        lines.append(
            f"💯 Jami ballingiz: <b>{me['jami_ball']}</b> ball\n"
            f"ℹ️ Siz hali Top 600 ichida emassiz."
        )
    else:
        lines.append("ℹ️ Siz hali ball to'plamagansiz. Test yeching va davomatdan o'ting!")

    # Hudud bo'yicha o'rin — faqat Student.viloyat/tuman to'ldirilgan bo'lsa
    # (sayt BallJami'ga signals.py orqali sinxronlangan).
    orin_viloyat = (me or {}).get("orin_viloyat")
    orin_tuman = (me or {}).get("orin_tuman")
    if orin_viloyat:
        lines.append(f"🗺 {me.get('viloyat')} bo'yicha o'rningiz: <b>{orin_viloyat}</b>")
    if orin_tuman:
        lines.append(f"🏘 {me.get('tuman')} bo'yicha o'rningiz: <b>{orin_tuman}</b>")
    return "\n".join(lines)


def _region_rating_keyboard(me: dict) -> types.InlineKeyboardMarkup | None:
    """Student o'z viloyati/tumani bo'yicha reytingni ko'rishi uchun tugmalar."""
    viloyat = (me or {}).get("viloyat")
    tuman = (me or {}).get("tuman")
    if not viloyat and not tuman:
        return None
    kb = types.InlineKeyboardMarkup(row_width=2)
    buttons = []
    if viloyat:
        buttons.append(types.InlineKeyboardButton(f"🗺 {viloyat}", callback_data="rtgreg:vil"))
    if tuman:
        buttons.append(types.InlineKeyboardButton(f"🏘 {tuman}", callback_data="rtgreg:tum"))
    kb.add(*buttons)
    return kb


async def _send_unified_leaderboard(message, telegram_id: str, edit=False):
    lb = await _site_fetch("/ball/leaderboard/?limit=10")
    me = await _site_fetch(f"/ball/user/{telegram_id}/")
    if lb is None:
        await message.answer("❌ Reyting ma'lumotlarini olishda xatolik! Birozdan so'ng urinib ko'ring.")
        return
    text = _build_unified_text(lb.get("top", []), me or {})
    kb = _region_rating_keyboard(me or {})
    if edit:
        try:
            await message.edit_text(text, parse_mode="HTML", reply_markup=kb)
            return
        except Exception:
            pass
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


async def _send_region_leaderboard(message, telegram_id: str, scope: str, edit=False):
    """scope: 'vil' (viloyat) yoki 'tum' (tuman) — shu hudud ichidagi Top 30 + o'z o'rni."""
    me = await _site_fetch(f"/ball/user/{telegram_id}/")
    if not me:
        await message.answer("❌ Ma'lumot olishda xatolik! Birozdan so'ng urinib ko'ring.")
        return

    if scope == "tum":
        region_value = me.get("tuman")
        query = f"viloyat={quote(me.get('viloyat') or '')}&tuman={quote(region_value or '')}"
        title = f"🏘 {region_value} bo'yicha reyting"
        orin_key = "orin_tuman"
    else:
        region_value = me.get("viloyat")
        query = f"viloyat={quote(region_value or '')}"
        title = f"🗺 {region_value} bo'yicha reyting"
        orin_key = "orin_viloyat"

    if not region_value:
        await message.answer("ℹ️ Hudud ma'lumoti topilmadi.")
        return

    lb = await _site_fetch(f"/ball/leaderboard/?limit=30&{query}")
    if lb is None:
        await message.answer("❌ Reyting ma'lumotlarini olishda xatolik! Birozdan so'ng urinib ko'ring.")
        return

    lines = [f"<b>{title}</b>\n"]
    top = lb.get("top", [])
    if not top:
        lines.append("Hozircha hech kim ball to'plamagan.")
    else:
        for e in top:
            medal = MEDAL.get(e["rank"], f"{e['rank']}.")
            lines.append(f"{medal} {e['ism']} — <b>{e['jami_ball']}</b> ball")
    lines.append("")
    orin = me.get(orin_key)
    if orin:
        lines.append(f"📍 Sizning o'rningiz: <b>{orin}</b>")

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("⬅️ Orqaga", callback_data="rtgreg:back"))
    text = "\n".join(lines)
    if edit:
        try:
            await message.edit_text(text, parse_mode="HTML", reply_markup=kb)
            return
        except Exception:
            pass
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


@dp.callback_query_handler(lambda c: c.data in ("rtgreg:vil", "rtgreg:tum", "rtgreg:back"))
async def rating_region_switch(callback: types.CallbackQuery):
    telegram_id = str(callback.from_user.id)
    scope = callback.data.split(":")[1]
    await callback.answer()

    if scope == "back":
        await _send_unified_leaderboard(callback.message, telegram_id, edit=True)
        return

    await _send_region_leaderboard(callback.message, telegram_id, scope, edit=True)


async def _site_post(path: str, payload: dict):
    """matematikapro.uz sayt API ga POST (privat IP, Host, X-Api-Key, ssl=False)."""
    headers = {"Host": _SITE_API_HOST}
    if _SITE_API_KEY:
        headers["X-Api-Key"] = _SITE_API_KEY
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as s:
            async with s.post(f"{_SITE_API_BASE}{path}", json=payload, headers=headers) as r:
                if r.status != 200:
                    return None
                return await r.json()
    except Exception:
        return None


async def _site_post_bytes(path: str, payload: dict):
    """matematikapro.uz sayt API ga POST — xom (binary) javobni qaytaradi (masalan Excel fayl)."""
    headers = {"Host": _SITE_API_HOST}
    if _SITE_API_KEY:
        headers["X-Api-Key"] = _SITE_API_KEY
    try:
        timeout = aiohttp.ClientTimeout(total=30)
        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as s:
            async with s.post(f"{_SITE_API_BASE}{path}", json=payload, headers=headers) as r:
                if r.status != 200:
                    return None
                return await r.read()
    except Exception:
        return None


@sync_to_async
def _course_member_tg_ids(course_id: int) -> list:
    """Kurs a'zolarining telegram_id ro'yxati (faol guruhlar orqali)."""
    from base_app.models import Student
    return list(
        Student.objects.filter(
            groups__course_id=course_id, groups__course__is_active=True
        ).values_list("telegram_id", flat=True).distinct()
    )


def _build_admin_unified_text(data: dict, title: str, adjusted: bool = False) -> str:
    results = data.get("results", [])
    lines = [f"<b>{title}</b>\n"]
    if not results:
        lines.append("Ma'lumot topilmadi.")
    elif adjusted:
        lines.append(
            "🕵 <i>Shubhali tezlikda (AI/sizib chiqqan javob ehtimoli) yechilgan "
            "mavzuli va 70% testlardan olingan ball chegirilgan.</i>\n"
        )
        for e in results:
            medal = MEDAL.get(e["rank"], f"{e['rank']}.")
            lines.append(
                f"{medal} {e['ism']} — <b>{e['yangi_ball']}</b> ball "
                f"(eski: {e['jami_ball']}, −{e['chegirilgan']}, "
                f"shubhali urinish: {e['shubhali_soni']})"
            )
    else:
        for e in results:
            medal = MEDAL.get(e["rank"], f"{e['rank']}.")
            lines.append(
                f"{medal} {e['ism']} — <b>{e['jami_ball']}</b> ball\n"
                f"      🗓 {e['davomat']} · 📝 {e['test']} · 🏠 {e['vazifa']}"
            )
    return "\n".join(lines)


async def _send_admin_unified(
    message, course_id, title, from_date=None, to_date=None, edit=False, adjusted=False,
):
    tg_ids = await _course_member_tg_ids(course_id)
    if not tg_ids:
        await message.answer("⚠️ Bu kursda a'zo topilmadi.")
        return
    payload = {"telegram_ids": tg_ids, "limit": 50}
    if from_date:
        payload["from"] = from_date
    if to_date:
        payload["to"] = to_date
    if adjusted:
        payload["adjusted"] = True
    data = await _site_post("/ball/admin-report/", payload)
    if data is None:
        await message.answer("❌ Hisobot ma'lumotlarini olishda xatolik!")
        return
    text = _build_admin_unified_text(data, title, adjusted=adjusted)
    sent_via_edit = False
    if edit:
        try:
            await message.edit_text(text, parse_mode="HTML")
            sent_via_edit = True
        except Exception:
            pass
    if not sent_via_edit:
        await message.answer(text, parse_mode="HTML")

    # To'liq (limitsiz) ro'yxatni alohida Excel fayl sifatida ham yuboramiz —
    # yuqoridagi matn faqat Top 50 ko'rsatadi.
    excel_bytes = await _site_post_bytes("/ball/admin-report-excel/", payload)
    if excel_bytes:
        filename = "reyting_haqiqiy.xlsx" if adjusted else "reyting.xlsx"
        await message.answer_document(
            types.InputFile(BytesIO(excel_bytes), filename=filename),
            caption="📥 To'liq ro'yxat (barcha a'zolar)",
        )


def _build_leaderboard_text(data: dict, course_name: str) -> str:
    top10 = data.get("top10", [])
    my_rank = data.get("my_rank")
    my_coins = data.get("my_coins", 0)
    my_streak = data.get("my_streak", 0)
    my_longest = data.get("my_longest_streak", 0)

    lines = [f"🏆 <b>Reyting — {course_name}</b>\n"]

    if not top10:
        lines.append("Hozircha hech kim tanga to'plamagan.")
    else:
        for e in top10:
            medal = MEDAL.get(e["rank"], f"{e['rank']}.")
            lines.append(
                f"{medal} {e['full_name']} — "
                f"<b>{e['total_coins']}</b> 🪙  "
                f"🔥{e['current_streak']}"
            )

    lines.append("")
    if my_rank is not None:
        lines.append(
            f"📍 Sizning o'rningiz: <b>{my_rank}</b>\n"
            f"💰 Tangalaringiz: <b>{my_coins}</b> 🪙\n"
            f"🔥 Joriy streak: <b>{my_streak}</b>  |  Rekord: <b>{my_longest}</b>"
        )
    elif my_coins > 0:
        lines.append(
            f"💰 Sizning tangalaringiz: <b>{my_coins}</b> 🪙\n"
            f"🔥 Joriy streak: <b>{my_streak}</b>  |  Rekord: <b>{my_longest}</b>"
        )

    return "\n".join(lines)


@dp.message_handler(IsPrivate(), lambda msg: msg.text == "🏆 Reyting")
async def show_rating_menu(message: types.Message):
    telegram_id = message.from_user.id

    # Adminlar uchun boshqacha yo'nalish
    if await is_any_admin(telegram_id):
        await _show_admin_rating_menu(message)
        return

    # Unified reyting (markaziy ball tizimi — matematikapro.uz)
    await _send_unified_leaderboard(message, str(telegram_id))


@dp.callback_query_handler(lambda c: c.data.startswith("rating_course_"))
async def rating_course_selected(callback: types.CallbackQuery):
    course_id = int(callback.data.split("_")[2])
    telegram_id = str(callback.from_user.id)

    from base_app.models import Course
    try:
        course = await sync_to_async(Course.objects.get)(id=course_id)
        course_name = course.name
    except Exception:
        await callback.answer("❌ Kurs topilmadi", show_alert=True)
        return

    await callback.answer()
    await _send_leaderboard(callback.message, course_id, course_name, telegram_id, edit=True)


async def _send_leaderboard(message, course_id, course_name, telegram_id, edit=False):
    async with aiohttp.ClientSession() as session:
        url = f"{API_BASE_URL}/coins/leaderboard/?course_id={course_id}&telegram_id={telegram_id}"
        async with session.get(url) as resp:
            if resp.status != 200:
                await message.answer("❌ Reyting ma'lumotlarini olishda xatolik!")
                return
            data = await resp.json()

    text = _build_leaderboard_text(data, course_name)
    if edit:
        try:
            await message.edit_text(text, parse_mode="HTML")
        except Exception:
            await message.answer(text, parse_mode="HTML")
    else:
        await message.answer(text, parse_mode="HTML")


# ── Tangalarim ────────────────────────────────────────────────────────────

async def _get_my_coin_months(telegram_id: str):
    from base_app.models import CoinTransaction
    qs = CoinTransaction.objects.filter(
        wallet__student__telegram_id=telegram_id
    ).dates('topic__activated_at', 'month', order='DESC')
    return await sync_to_async(list)(qs)


def _build_my_coins_kb(months: list) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    for d in months:
        kb.add(types.InlineKeyboardButton(
            f"📅 {MONTH_NAMES_UZ[d.month]} {d.year}",
            callback_data=f"mycoins_{d.year}_{d.month}"
        ))
    return kb


async def _build_month_coins_text(
    telegram_id: str, full_name: str, wallets: list, year: int, month: int,
    monthly_reset_enabled: bool = False,
) -> str:
    month_label = f"{MONTH_NAMES_UZ[month]} {year}"
    lines = [f"🪙 <b>Tangalarim — {full_name}</b>\n📅 {month_label}\n"]
    if monthly_reset_enabled:
        lines.append(
            "🔄 <i>Bu oy uchun maxsus hisoblash faol — streak shu oyning "
            "birinchi mavzusidan 1 dan boshlab hisoblanmoqda.</i>\n"
        )

    period_total = 0
    async with aiohttp.ClientSession() as session:
        for w in wallets:
            period_coins = w.get("period_coins", 0)
            period_total += period_coins

            url = (
                f"{API_BASE_URL}/coins/leaderboard/?course_id={w['course_id']}"
                f"&telegram_id={telegram_id}&year={year}&month={month}"
            )
            async with session.get(url) as resp2:
                lb = await resp2.json() if resp2.status == 200 else {}

            my_rank = lb.get("my_rank")

            block = (
                f"📚 <b>{w['course_name']}</b>\n"
                f"  💰 Shu oyda: <b>{period_coins}</b> 🪙"
            )
            # O'rin faqat Top 600 ichida ko'rsatiladi (undan pastda — yashiriladi).
            if my_rank and my_rank <= 600:
                block += f"\n  📍 Reyting o'rni (shu oy): <b>#{my_rank}</b>"
            lines.append(block)

    lines.append(f"\n💰 Jami (barcha kurslar): <b>{period_total}</b> 🪙")
    return "\n\n".join(lines)


@dp.message_handler(IsPrivate(), lambda msg: msg.text == "🪙 Tangalarim")
async def show_my_coins(message: types.Message):
    """Eski keshlangan klaviaturalar uchun fallback. Tanga tizimi o'rniga endi
    markaziy ball ko'rsatiladi (sayt bilan bir xil). To'liq tarix — 💯 Ballarim
    tugmasi (WebApp)."""
    telegram_id = str(message.from_user.id)
    me = await _site_fetch(f"/ball/user/{telegram_id}/")
    jami = (me or {}).get("jami_ball", 0)
    orin = (me or {}).get("orin")
    lines = [f"💯 <b>Ballaringiz:</b> {jami} ball"]
    # O'rin faqat Top 600 ichida ko'rsatiladi.
    if orin and orin <= 600:
        lines.append(f"📍 Reyting o'rningiz: <b>{orin}</b>")
    lines.append("\nTo'liq tarix uchun <b>💯 Ballarim</b> tugmasini bosing.")
    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.callback_query_handler(lambda c: c.data.startswith("mycoins_"))
async def mycoins_month_filter(callback: types.CallbackQuery):
    _, year_str, month_str = callback.data.split("_")
    year, month = int(year_str), int(month_str)
    telegram_id = str(callback.from_user.id)
    await callback.answer("⏳ Yuklanmoqda...")

    async with aiohttp.ClientSession() as session:
        url = f"{API_BASE_URL}/coins/my/?telegram_id={telegram_id}&year={year}&month={month}"
        async with session.get(url) as resp:
            if resp.status != 200:
                await callback.message.answer("❌ Ma'lumot olishda xatolik.")
                return
            data = await resp.json()

    wallets = data.get("wallets", [])
    full_name = data.get("full_name", "")
    monthly_reset_enabled = data.get("monthly_reset_enabled", False)
    text = await _build_month_coins_text(telegram_id, full_name, wallets, year, month, monthly_reset_enabled)
    months = await _get_my_coin_months(telegram_id)
    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=_build_my_coins_kb(months))
    except Exception:
        await callback.message.answer(text, parse_mode="HTML", reply_markup=_build_my_coins_kb(months))


# ── Admin reyting menyusi ──────────────────────────────────────────────────

async def _show_admin_rating_menu(message: types.Message, telegram_id=None):
    """`telegram_id` berilmasa `message.from_user.id` ishlatiladi (oddiy xabar
    uchun to'g'ri). Callback orqali chaqirilganda (masalan Hisobotlar menyusi)
    `message` botning OLDINGI xabari bo'lishi mumkin — shu holda haqiqiy admin
    ID'sini `telegram_id` orqali aniq uzatish kerak, aks holda kurslar
    filtrlanib, bo'sh chiqadi (bot o'zining ID'si bo'yicha filtrlanadi)."""
    from base_app.models import Course
    telegram_id = telegram_id or message.from_user.id
    courses = await sync_to_async(list)(Course.objects.filter(is_active=True))
    course_ids = await get_admin_course_ids(telegram_id)
    if course_ids is not None:
        courses = [c for c in courses if c.id in course_ids]

    kb = types.InlineKeyboardMarkup()
    for c in courses:
        kb.add(types.InlineKeyboardButton(
            text=f"📚 {c.name}",
            callback_data=f"adm_rating_course_{c.id}"
        ))
    await message.answer("📊 Admin reyting — kursni tanlang:", reply_markup=kb)


@dp.callback_query_handler(lambda c: c.data.startswith("adm_rating_course_"))
async def adm_rating_course(callback: types.CallbackQuery):
    course_id = int(callback.data.split("_")[3])
    if not await is_course_admin_id(callback.from_user.id, course_id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return

    from base_app.models import Course
    try:
        course = await sync_to_async(Course.objects.get)(id=course_id)
    except Exception:
        await callback.answer("❌ Kurs topilmadi", show_alert=True)
        return

    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("📊 Umumiy ball (Top 50)", callback_data=f"adm_ball_total_{course_id}"),
        types.InlineKeyboardButton("📅 Davr bo'yicha", callback_data=f"adm_ball_period_{course_id}"),
        types.InlineKeyboardButton("🕵 Haqiqiy reyting (shubha tekshirilgan)", callback_data=f"adm_ball_adj_total_{course_id}"),
        types.InlineKeyboardButton("🕵📅 Haqiqiy reyting — davr bo'yicha", callback_data=f"adm_ball_adj_period_{course_id}"),
    )
    await callback.message.edit_text(
        f"📚 <b>{course.name}</b> — unified ball hisoboti:",
        reply_markup=kb,
        parse_mode="HTML"
    )
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("adm_ball_total_"))
async def adm_ball_total(callback: types.CallbackQuery):
    course_id = int(callback.data.split("_")[3])
    if not await is_course_admin_id(callback.from_user.id, course_id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await callback.answer("⏳ Yuklanmoqda...")
    await _send_admin_unified(
        callback.message, course_id, "📊 Umumiy ball — Top 50", edit=True
    )


@dp.callback_query_handler(lambda c: c.data.startswith("adm_ball_adj_total_"))
async def adm_ball_adj_total(callback: types.CallbackQuery):
    course_id = int(callback.data.split("_")[4])
    if not await is_course_admin_id(callback.from_user.id, course_id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await callback.answer("⏳ Yuklanmoqda...")
    await _send_admin_unified(
        callback.message, course_id, "🕵 Haqiqiy reyting (shubha tekshirilgan) — Top 50",
        edit=True, adjusted=True,
    )


async def _adm_top_period_start(callback: types.CallbackQuery, course_id: int, adjusted: bool):
    from states.admin_rating_state import AdminRatingState
    state = dp.current_state(user=callback.from_user.id, chat=callback.message.chat.id)
    await state.update_data(rating_course_id=course_id, rating_adjusted=adjusted)
    await state.set_state(AdminRatingState.waiting_period)
    await callback.message.answer(
        "📅 Davr kiriting (format: <code>YYYY-MM-DD YYYY-MM-DD</code>)\n"
        "Misol: <code>2026-04-01 2026-05-06</code>\n\n"
        "❌ Bekor qilish: /cancel",
        parse_mode="HTML"
    )
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("adm_ball_period_"))
async def adm_top_period_start(callback: types.CallbackQuery):
    course_id = int(callback.data.split("_")[3])
    if not await is_course_admin_id(callback.from_user.id, course_id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await _adm_top_period_start(callback, course_id, adjusted=False)


@dp.callback_query_handler(lambda c: c.data.startswith("adm_ball_adj_period_"))
async def adm_top_period_adj_start(callback: types.CallbackQuery):
    course_id = int(callback.data.split("_")[4])
    if not await is_course_admin_id(callback.from_user.id, course_id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await _adm_top_period_start(callback, course_id, adjusted=True)


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state="AdminRatingState:waiting_period")
async def adm_top_period_filter(message: types.Message, state: FSMContext):
    parts = message.text.strip().split()
    if len(parts) != 2:
        await message.answer("❌ Format: <code>YYYY-MM-DD YYYY-MM-DD</code>", parse_mode="HTML")
        return

    from_date, to_date = parts
    data = await state.get_data()
    course_id = data.get('rating_course_id')
    adjusted = bool(data.get('rating_adjusted'))

    title = (
        f"📅 {from_date} — {to_date} | 🕵 Haqiqiy reyting (shubha tekshirilgan)"
        if adjusted else
        f"📅 {from_date} — {to_date} | 📊 Ball Top 50"
    )
    await _send_admin_unified(
        message, course_id, title,
        from_date=from_date, to_date=to_date, adjusted=adjusted,
    )
    await state.finish()


async def _send_admin_top(message, data: dict, title: str, edit=False):
    results = data.get("results", [])
    sort_by = data.get("sort_by", "coins")

    lines = [f"<b>{title}</b>\n"]
    if not results:
        lines.append("Ma'lumot topilmadi.")
    else:
        for e in results:
            medal = MEDAL.get(e["rank"], f"{e['rank']}.")
            if sort_by == "streak":
                lines.append(
                    f"{medal} {e['full_name']} — "
                    f"🔥 rekord: <b>{e['longest_streak']}</b>  "
                    f"(joriy: {e['current_streak']})  "
                    f"💰 {e['total_coins']} 🪙"
                )
            else:
                period_coins = e.get("period_coins", e.get("total_coins", 0))
                lines.append(
                    f"{medal} {e['full_name']} — "
                    f"<b>{period_coins}</b> 🪙  "
                    f"🔥{e.get('max_streak_in_period', e.get('longest_streak', 0))}"
                )

    text = "\n".join(lines)

    # Telegram xabar uzunligi cheki uchun bo'lib yuboramiz
    if len(text) > 4000:
        text = text[:4000] + "\n..."

    if edit:
        try:
            await message.edit_text(text, parse_mode="HTML")
            return
        except Exception:
            pass
    await message.answer(text, parse_mode="HTML")
