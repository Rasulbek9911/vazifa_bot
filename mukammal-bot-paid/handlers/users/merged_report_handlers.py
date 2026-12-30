"""Multi-source birlashtirilgan PDF hisobot handlerlari.

Admin uch manbadan (vazifa_bot topic, matematikapro.uz sayt Test, main.py bot
TestBot) tanlab bitta PDF hisoboti oladi. Dublikat foydalanuvchilar (bir
telegram_id 2+ joyda yechgan) — eng birinchi urinishi qoldiriladi.
"""
import asyncio
import os
import aiohttp
from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from asgiref.sync import sync_to_async
from data.config import ADMINS
from loader import dp, bot
from states.merged_report_state import MergedReportState
from utils.permissions import is_any_admin
from utils.admin_courses import get_admin_course_ids
from utils.safe_send_message import safe_send_message


# ── Sozlamalar ────────────────────────────────────────────────────────────
# Vazifa_bot serveridan matematikapro.uz'ga tashqi tarmoq bloklangan
# (firewall/routing). Shu sabab **privat IP** orqali chaqiramiz
# (`10.10.1.2` — matematikapro.uz ichki manzil, /etc/hosts orqali).
# `Host: matematikapro.uz` header nginx virtual host'ni to'g'ri tanlashi uchun.
SITE_API_BASE = os.environ.get(
    'MATEMATIKAPRO_API_URL',
    'https://10.10.1.2/api'
).rstrip('/')
SITE_API_HOST_HEADER = os.environ.get('MATEMATIKAPRO_API_HOST', 'matematikapro.uz')
SITE_API_KEY = os.environ.get('VAZIFA_BOT_API_KEY', '').strip()
SITE_API_TIMEOUT = 20
TESTS_PAGE_SIZE = 8


# ── Yordamchi ─────────────────────────────────────────────────────────────
async def _fetch_json(url: str, params: dict = None):
    """matematikapro.uz API ga so'rov + X-Api-Key. None qaytarsa xato.

    Privat IP orqali chaqirilganda SSL sertifikati IP'ga mos kelmaydi —
    `ssl=False` bilan tekshiruvni o'chiramiz (LAN ichida xavfsiz).
    """
    if not SITE_API_KEY:
        return None
    headers = {
        "X-Api-Key": SITE_API_KEY,
        "Host": SITE_API_HOST_HEADER,
    }
    try:
        timeout = aiohttp.ClientTimeout(total=SITE_API_TIMEOUT)
        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as s:
            async with s.get(url, params=params, headers=headers) as r:
                if r.status != 200:
                    return None
                return await r.json()
    except Exception:
        return None


def _fmt_totals(state_data: dict) -> str:
    """Menu sarlavhasi uchun tanlangan sonlarni matn ko'rinishida."""
    v = len(state_data.get("vazifa_topic_ids") or [])
    s = len(state_data.get("site_test_ids") or [])
    b = len(state_data.get("bot_test_codes") or [])
    return f"Tanlangan: 📚 {v} vazifa · 🌐 {s} sayt · 🤖 {b} bot"


async def _get_50_topics_for_admin(user_id: int):
    """Vazifa_bot topic'lar (mavzular): admin'ga mos kelgan kurs bo'yicha,
    savollar soni test uchun oldindan filter qilinmaydi — hamma to'g'ri javob
    kalitli topic'larni beradi.
    """
    from base_app.models import Topic
    from utils.pdf_report import _parse_answers as parse_ans

    course_ids = await get_admin_course_ids(user_id)
    qs = Topic.objects.filter(correct_answers__isnull=False)
    if course_ids is not None:
        qs = qs.filter(course_id__in=course_ids)
    topics = await sync_to_async(list)(qs.select_related('course').order_by('-id')[:200])
    out = []
    for t in topics:
        if not t.correct_answers:
            continue
        code = next(iter(t.correct_answers), None)
        if not code:
            continue
        try:
            savol_count = len(parse_ans(t.correct_answers[code]))
        except Exception:
            savol_count = 0
        if savol_count == 0:
            continue
        out.append({
            "id": t.id,
            "title": t.title,
            "code": code,
            "savollar_soni": savol_count,
            "course_name": t.course.name if t.course else "—",
        })
    return out


# ── Menu (asosiy) ─────────────────────────────────────────────────────────
def _menu_kb(state_data: dict) -> InlineKeyboardMarkup:
    v = len(state_data.get("vazifa_topic_ids") or [])
    s = len(state_data.get("site_test_ids") or [])
    b = len(state_data.get("bot_test_codes") or [])
    total = v + s + b

    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton(f"📚 Vazifa mavzu qo'shish ({v})",
                             callback_data="mr_pick_vazifa"),
        InlineKeyboardButton(f"🌐 Sayt testi qo'shish ({s})",
                             callback_data="mr_pick_site"),
        InlineKeyboardButton(f"🤖 @fayziev_attestatsiya_bot testi ({b})",
                             callback_data="mr_pick_bot"),
    )
    if total > 0:
        kb.add(InlineKeyboardButton(f"✅ PDF yaratish ({total} ta)",
                                    callback_data="mr_generate"))
        kb.add(InlineKeyboardButton("🗑 Barchasini tozalash",
                                    callback_data="mr_clear"))
    kb.add(InlineKeyboardButton("❌ Bekor qilish", callback_data="mr_cancel"))
    return kb


async def _render_menu(msg_or_cb, state_data: dict, edit=True):
    text = (
        "📊 <b>Birlashtirilgan PDF hisoboti</b>\n\n"
        "Uch manbadan tanlab bitta PDF oling:\n"
        "• 📚 vazifa_bot mavzulari\n"
        "• 🌐 matematikapro.uz sayt attestatsiya testlari\n"
        "• 🤖 @fayziev_attestatsiya_bot testlari\n\n"
        f"<b>{_fmt_totals(state_data)}</b>\n\n"
        "⚠️ <i>Tanlangan barcha testlar bir xil savollar soniga ega bo'lishi kerak. "
        "Bir foydalanuvchi bir necha joyda yechgan bo'lsa — eng birinchi urinishi olinadi.</i>"
    )
    kb = _menu_kb(state_data)
    if edit:
        await msg_or_cb.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    else:
        await msg_or_cb.answer(text, reply_markup=kb, parse_mode="HTML")


# ── Kirish nuqtasi: reports_merged ────────────────────────────────────────
@dp.callback_query_handler(lambda c: c.data == "reports_merged")
async def merged_start(callback: types.CallbackQuery, state: FSMContext):
    if not await is_any_admin(callback.from_user.id):
        await callback.answer("❌ Ruxsat yo'q.", show_alert=True)
        return
    if not SITE_API_KEY:
        await callback.answer(
            "❌ VAZIFA_BOT_API_KEY .env faylda sozlanmagan.",
            show_alert=True,
        )
        return
    await state.set_state(MergedReportState.selecting.state)
    await state.update_data(
        vazifa_topic_ids=[],
        site_test_ids=[],
        bot_test_codes=[],
    )
    await _render_menu(callback, {"vazifa_topic_ids": [], "site_test_ids": [], "bot_test_codes": []})
    await callback.answer()


# ── Bekor qilish / tozalash ───────────────────────────────────────────────
@dp.callback_query_handler(lambda c: c.data == "mr_cancel", state="*")
async def mr_cancel(callback: types.CallbackQuery, state: FSMContext):
    await state.finish()
    await callback.message.edit_text("❌ Birlashtirilgan PDF bekor qilindi.")
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data == "mr_clear",
                           state=MergedReportState.selecting)
async def mr_clear(callback: types.CallbackQuery, state: FSMContext):
    await state.update_data(vazifa_topic_ids=[], site_test_ids=[], bot_test_codes=[])
    data = await state.get_data()
    await _render_menu(callback, data)
    await callback.answer("Tozalandi.")


# ── Vazifa_bot topic tanlash ──────────────────────────────────────────────
@dp.callback_query_handler(lambda c: c.data == "mr_pick_vazifa",
                           state=MergedReportState.selecting)
async def mr_pick_vazifa(callback: types.CallbackQuery, state: FSMContext):
    await _render_vazifa_list(callback, state, page=1)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("mr_vpage_"),
                           state=MergedReportState.selecting)
async def mr_vazifa_page(callback: types.CallbackQuery, state: FSMContext):
    page = int(callback.data.split("_")[-1])
    await _render_vazifa_list(callback, state, page=page)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("mr_vtoggle_"),
                           state=MergedReportState.selecting)
async def mr_vazifa_toggle(callback: types.CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    tid = int(parts[2])
    page = int(parts[3]) if len(parts) > 3 else 1
    data = await state.get_data()
    ids = list(data.get("vazifa_topic_ids") or [])
    if tid in ids:
        ids.remove(tid)
    else:
        ids.append(tid)
    await state.update_data(vazifa_topic_ids=ids)
    await _render_vazifa_list(callback, state, page=page)
    await callback.answer("✔" if tid in ids else "—")


async def _render_vazifa_list(callback: types.CallbackQuery,
                              state: FSMContext, page: int = 1):
    topics = await _get_50_topics_for_admin(callback.from_user.id)
    if not topics:
        await callback.answer("❌ Sizda mos mavzular yo'q.", show_alert=True)
        return
    data = await state.get_data()
    selected = set(data.get("vazifa_topic_ids") or [])

    total = len(topics)
    total_pages = max(1, (total + TESTS_PAGE_SIZE - 1) // TESTS_PAGE_SIZE)
    page = max(1, min(page, total_pages))
    start = (page - 1) * TESTS_PAGE_SIZE
    page_items = topics[start:start + TESTS_PAGE_SIZE]

    kb = InlineKeyboardMarkup(row_width=1)
    for t in page_items:
        mark = "✅ " if t["id"] in selected else ""
        label = f"{mark}{t['title'][:35]} · {t['savollar_soni']} savol"
        kb.add(InlineKeyboardButton(label,
               callback_data=f"mr_vtoggle_{t['id']}_{page}"))
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◀", callback_data=f"mr_vpage_{page-1}"))
    nav.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="mr_noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("▶", callback_data=f"mr_vpage_{page+1}"))
    if len(nav) > 1:
        kb.row(*nav)
    kb.add(InlineKeyboardButton("🔙 Menyu", callback_data="mr_back_menu"))
    await callback.message.edit_text(
        f"📚 <b>Vazifa mavzulari</b> ({total} ta, tanlangan: {len(selected)})\n\n"
        "Tanlash uchun bosing (qayta bosish — olib tashlash):",
        reply_markup=kb, parse_mode="HTML",
    )


# ── Sayt testi tanlash ─────────────────────────────────────────────────────
@dp.callback_query_handler(lambda c: c.data == "mr_pick_site",
                           state=MergedReportState.selecting)
async def mr_pick_site(callback: types.CallbackQuery, state: FSMContext):
    await _render_site_list(callback, state, page=1)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("mr_spage_"),
                           state=MergedReportState.selecting)
async def mr_site_page(callback: types.CallbackQuery, state: FSMContext):
    page = int(callback.data.split("_")[-1])
    await _render_site_list(callback, state, page=page)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("mr_stoggle_"),
                           state=MergedReportState.selecting)
async def mr_site_toggle(callback: types.CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    tid = int(parts[2])
    page = int(parts[3]) if len(parts) > 3 else 1
    data = await state.get_data()
    ids = list(data.get("site_test_ids") or [])
    if tid in ids:
        ids.remove(tid)
    else:
        ids.append(tid)
    await state.update_data(site_test_ids=ids)
    await _render_site_list(callback, state, page=page)
    await callback.answer("✔" if tid in ids else "—")


async def _render_site_list(callback: types.CallbackQuery,
                            state: FSMContext, page: int = 1):
    resp = await _fetch_json(f"{SITE_API_BASE}/reports/site-tests/")
    if not resp:
        await callback.answer("❌ Sayt API bilan bog'lanib bo'lmadi.",
                              show_alert=True)
        return
    tests = resp.get("tests", []) or []
    if not tests:
        await callback.answer("❌ Saytda testlar yo'q.", show_alert=True)
        return

    data = await state.get_data()
    selected = set(data.get("site_test_ids") or [])
    total = len(tests)
    total_pages = max(1, (total + TESTS_PAGE_SIZE - 1) // TESTS_PAGE_SIZE)
    page = max(1, min(page, total_pages))
    start = (page - 1) * TESTS_PAGE_SIZE
    page_items = tests[start:start + TESTS_PAGE_SIZE]

    kb = InlineKeyboardMarkup(row_width=1)
    for t in page_items:
        mark = "✅ " if t["id"] in selected else ""
        active_ico = "" if t.get("is_active") else "🔒 "
        label = f"{mark}{active_ico}{t['name']} · {t['savollar_soni']} savol · 👥 {t['qatnash']}"
        kb.add(InlineKeyboardButton(label[:60],
               callback_data=f"mr_stoggle_{t['id']}_{page}"))
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◀", callback_data=f"mr_spage_{page-1}"))
    nav.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="mr_noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("▶", callback_data=f"mr_spage_{page+1}"))
    if len(nav) > 1:
        kb.row(*nav)
    kb.add(InlineKeyboardButton("🔙 Menyu", callback_data="mr_back_menu"))
    await callback.message.edit_text(
        f"🌐 <b>Sayt attestatsiya testlari</b> ({total} ta, tanlangan: {len(selected)})",
        reply_markup=kb, parse_mode="HTML",
    )


# ── Bot testi tanlash ─────────────────────────────────────────────────────
@dp.callback_query_handler(lambda c: c.data == "mr_pick_bot",
                           state=MergedReportState.selecting)
async def mr_pick_bot(callback: types.CallbackQuery, state: FSMContext):
    await _render_bot_list(callback, state, page=1)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("mr_bpage_"),
                           state=MergedReportState.selecting)
async def mr_bot_page(callback: types.CallbackQuery, state: FSMContext):
    page = int(callback.data.split("_")[-1])
    await _render_bot_list(callback, state, page=page)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("mr_btoggle_"),
                           state=MergedReportState.selecting)
async def mr_bot_toggle(callback: types.CallbackQuery, state: FSMContext):
    # code'da `_` bo'lishi mumkin — split limit qo'yamiz
    payload = callback.data[len("mr_btoggle_"):]
    # oxirgi `_<page>` ni ajratamiz
    idx = payload.rfind("_")
    if idx < 0:
        return
    code = payload[:idx]
    page = int(payload[idx+1:])
    data = await state.get_data()
    codes = list(data.get("bot_test_codes") or [])
    if code in codes:
        codes.remove(code)
    else:
        codes.append(code)
    await state.update_data(bot_test_codes=codes)
    await _render_bot_list(callback, state, page=page)
    await callback.answer("✔" if code in codes else "—")


async def _render_bot_list(callback: types.CallbackQuery,
                           state: FSMContext, page: int = 1):
    resp = await _fetch_json(f"{SITE_API_BASE}/reports/bot-tests/")
    if not resp:
        await callback.answer("❌ @fayziev_attestatsiya_bot API bilan bog'lanib bo'lmadi.",
                              show_alert=True)
        return
    tests = resp.get("tests", []) or []
    if not tests:
        await callback.answer("❌ Botda testlar yo'q.", show_alert=True)
        return

    data = await state.get_data()
    selected = set(data.get("bot_test_codes") or [])
    total = len(tests)
    total_pages = max(1, (total + TESTS_PAGE_SIZE - 1) // TESTS_PAGE_SIZE)
    page = max(1, min(page, total_pages))
    start = (page - 1) * TESTS_PAGE_SIZE
    page_items = tests[start:start + TESTS_PAGE_SIZE]

    kb = InlineKeyboardMarkup(row_width=1)
    for t in page_items:
        mark = "✅ " if t["code"] in selected else ""
        fin_ico = "🏁 " if t.get("is_finished") else ""
        label = f"{mark}{fin_ico}{t['name']} [{t['code']}] · {t['savollar_soni']} savol · 👥 {t['qatnash']}"
        kb.add(InlineKeyboardButton(label[:60],
               callback_data=f"mr_btoggle_{t['code']}_{page}"))
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton("◀", callback_data=f"mr_bpage_{page-1}"))
    nav.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="mr_noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton("▶", callback_data=f"mr_bpage_{page+1}"))
    if len(nav) > 1:
        kb.row(*nav)
    kb.add(InlineKeyboardButton("🔙 Menyu", callback_data="mr_back_menu"))
    await callback.message.edit_text(
        f"🤖 <b>@fayziev_attestatsiya_bot testlari</b> ({total} ta, tanlangan: {len(selected)})",
        reply_markup=kb, parse_mode="HTML",
    )


# ── Menyuga qaytish ───────────────────────────────────────────────────────
@dp.callback_query_handler(lambda c: c.data == "mr_back_menu",
                           state=MergedReportState.selecting)
async def mr_back_menu(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await _render_menu(callback, data)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data == "mr_noop", state="*")
async def mr_noop(callback: types.CallbackQuery):
    await callback.answer()


# ── PDF generatsiya ───────────────────────────────────────────────────────
_DEFAULT_MR_COLUMNS = {"fan": True, "ped": True, "jami": True, "toifa": True, "manba": True}
_MR_COLUMN_LABELS = {
    "fan": "Fan", "ped": "Ped", "jami": "Jami", "toifa": "Toifa", "manba": "Manba",
}


def _mr_column_kb(columns: dict) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=1)
    for key, label in _MR_COLUMN_LABELS.items():
        mark = "✅ " if columns.get(key, True) else "⬜ "
        kb.add(InlineKeyboardButton(f"{mark}{label}", callback_data=f"mr_col_{key}"))
    kb.add(InlineKeyboardButton("✅ PDF yaratish", callback_data="mr_col_confirm"))
    return kb


@dp.callback_query_handler(lambda c: c.data == "mr_generate",
                           state=MergedReportState.selecting)
async def mr_generate(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    vazifa_ids = list(data.get("vazifa_topic_ids") or [])
    site_ids = list(data.get("site_test_ids") or [])
    bot_codes = list(data.get("bot_test_codes") or [])
    total = len(vazifa_ids) + len(site_ids) + len(bot_codes)
    if total == 0:
        await callback.answer("Hech nima tanlanmagan.", show_alert=True)
        return

    await MergedReportState.entering_ball_per_answer.set()
    await callback.message.edit_text(
        "✏️ 1 ta to'g'ri javobga necha ball beraylik?\n"
        "(butun musbat son kiriting, masalan: 1 yoki 2)"
    )
    await callback.answer()


@dp.message_handler(state=MergedReportState.entering_ball_per_answer)
async def mr_enter_ball_per_answer(message: types.Message, state: FSMContext):
    try:
        ball = int((message.text or "").strip())
        if ball <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Butun musbat son kiriting (masalan: 1 yoki 2).")
        return
    columns = dict(_DEFAULT_MR_COLUMNS)
    await state.update_data(ball_per_answer=ball, columns_enabled=columns)
    await MergedReportState.selecting_columns.set()
    await message.answer(
        f"💯 Har to'g'ri javobga <b>{ball} ball</b>.\n\n"
        "Qaysi ustunlar PDF'da ko'rinsin? (bosib yoqing/o'chiring)",
        reply_markup=_mr_column_kb(columns), parse_mode="HTML",
    )


@dp.callback_query_handler(lambda c: c.data.startswith("mr_col_") and c.data != "mr_col_confirm",
                           state=MergedReportState.selecting_columns)
async def mr_toggle_column(callback: types.CallbackQuery, state: FSMContext):
    key = callback.data[len("mr_col_"):]
    data = await state.get_data()
    columns = dict(data.get("columns_enabled") or _DEFAULT_MR_COLUMNS)
    columns[key] = not columns.get(key, True)
    await state.update_data(columns_enabled=columns)
    await callback.message.edit_reply_markup(reply_markup=_mr_column_kb(columns))
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data == "mr_col_confirm",
                           state=MergedReportState.selecting_columns)
async def mr_confirm_columns(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    vazifa_ids = list(data.get("vazifa_topic_ids") or [])
    site_ids = list(data.get("site_test_ids") or [])
    bot_codes = list(data.get("bot_test_codes") or [])
    ball_per_answer = int(data.get("ball_per_answer") or 2)
    columns = data.get("columns_enabled") or _DEFAULT_MR_COLUMNS

    await state.finish()
    status_msg = await callback.message.edit_text(
        "⏳ Birlashtirilgan PDF tayyorlanmoqda...\n"
        f"📚 {len(vazifa_ids)} vazifa · 🌐 {len(site_ids)} sayt · 🤖 {len(bot_codes)} bot\n"
        f"💯 Har to'g'riga {ball_per_answer} ball"
    )
    await callback.answer()

    asyncio.create_task(_build_and_send_merged_pdf(
        user_id=callback.from_user.id,
        chat_id=callback.message.chat.id,
        status_msg_id=status_msg.message_id,
        vazifa_topic_ids=vazifa_ids,
        site_test_ids=site_ids,
        bot_test_codes=bot_codes,
        ball_per_answer=ball_per_answer,
        columns=columns,
    ))


async def _build_and_send_merged_pdf(user_id: int, chat_id: int,
                                     status_msg_id: int,
                                     vazifa_topic_ids: list,
                                     site_test_ids: list,
                                     bot_test_codes: list,
                                     ball_per_answer: int = 2,
                                     columns: dict = None):
    from aiogram.types import InputFile
    from utils.pdf_report import generate_merged_pdf, get_category

    try:
        # 1) Har manbadan natijalarni yig'ish
        all_rows = []
        savol_counts = set()
        source_labels = []  # PDF sarlavhasi uchun

        # 1a) Vazifa_bot
        if vazifa_topic_ids:
            v_rows, v_counts, v_labels = await sync_to_async(_collect_vazifa_rows)(
                vazifa_topic_ids, ball_per_answer,
            )
            all_rows.extend(v_rows)
            savol_counts.update(v_counts)
            source_labels.extend(v_labels)

        # 1b) Sayt
        for tid in site_test_ids:
            resp = await _fetch_json(f"{SITE_API_BASE}/reports/site-results/",
                                     params={"test_id": tid})
            if not resp:
                continue
            savol_counts.add(int(resp.get("savollar_soni") or 0))
            source_labels.append(f"🌐 {resp.get('test_name')}")
            for r in resp.get("results", []) or []:
                fan = int(r.get("fan_correct") or 0) * ball_per_answer
                ped = int(r.get("ped_correct") or 0) * ball_per_answer
                r["fan_ball"], r["ped_ball"], r["jami"] = fan, ped, fan + ped
                r["toifa"] = get_category(r["jami"])
                r["manba"] = "sayt"
                all_rows.append(r)

        # 1c) Bot
        for code in bot_test_codes:
            resp = await _fetch_json(f"{SITE_API_BASE}/reports/bot-results/",
                                     params={"test_code": code})
            if not resp:
                continue
            savol_counts.add(int(resp.get("savollar_soni") or 0))
            source_labels.append(f"🤖 {resp.get('test_name')}")
            for r in resp.get("results", []) or []:
                fan = int(r.get("fan_correct") or 0) * ball_per_answer
                ped = int(r.get("ped_correct") or 0) * ball_per_answer
                r["fan_ball"], r["ped_ball"], r["jami"] = fan, ped, fan + ped
                r["toifa"] = get_category(r["jami"])
                r["manba"] = "bot"
                all_rows.append(r)

        # 2) Validatsiya
        # 0 ni ignor qilamiz (topilmagan). Bo'sh manba bo'lsa noshartida
        savol_counts.discard(0)
        if len(savol_counts) > 1:
            await bot.edit_message_text(
                f"❌ Tanlangan testlar bir xil savollar soniga ega emas!\n"
                f"Turli sonlar topildi: {sorted(savol_counts)}\n"
                "Iltimos, barchasi bir xil savollar soniga ega testlarni tanlang.",
                chat_id=chat_id, message_id=status_msg_id,
            )
            return
        if not all_rows:
            await bot.edit_message_text(
                "❌ Tanlangan testlarda foydalanuvchi natijasi topilmadi.",
                chat_id=chat_id, message_id=status_msg_id,
            )
            return

        # 3) Dublikat tozalash: bir telegram_id → eng birinchi (min yechilgan_at)
        by_tg = {}
        for r in all_rows:
            tg = r.get("telegram_id")
            if not tg:
                continue
            key = r.get("yechilgan_at") or "9999"
            cur = by_tg.get(tg)
            if cur is None or key < (cur.get("yechilgan_at") or "9999"):
                by_tg[tg] = r
        deduped = list(by_tg.values())

        # 4) Sortlash: asosiy — jami ball DESC (yuqoriroqda katta ball).
        # Teng ball bo'lsa — kim erta yuborgan bo'lsa u yuqoriroqda
        # (yechilgan_at ASC). ISO 8601 string leksikografik = xronologik.
        deduped.sort(key=lambda r: (
            -(r.get("jami") or 0),
            r.get("yechilgan_at") or "9999",
        ))

        savol_count = next(iter(savol_counts)) if savol_counts else 0

        # 5) PDF yaratish
        pdf_buffer = await sync_to_async(generate_merged_pdf)(
            deduped, savol_count, source_labels,
            ball_per_answer=ball_per_answer, columns=columns,
        )

        filename = f"Birlashtirilgan_hisobot_{len(deduped)}_talaba.pdf"
        await bot.send_document(
            user_id,
            InputFile(pdf_buffer, filename=filename),
            caption=(f"📊 <b>Birlashtirilgan hisobot</b>\n"
                     f"👥 {len(deduped)} ta talaba (dublikatsizlik: telegram_id)\n"
                     f"📝 {savol_count} savol · {len(source_labels)} manba"),
            parse_mode="HTML",
        )
        try:
            await bot.delete_message(chat_id=chat_id, message_id=status_msg_id)
        except Exception:
            pass

    except Exception as e:
        import traceback
        traceback.print_exc()
        try:
            await bot.edit_message_text(
                f"❌ Xatolik: {str(e)[:300]}",
                chat_id=chat_id, message_id=status_msg_id,
            )
        except Exception:
            pass


def _collect_vazifa_rows(topic_ids: list, ball_per_answer: int = 2):
    """Vazifa_bot topic'lardan natija yig'ish (sync, DB'da ishlaydi).

    Returns: (rows, savollar_soni_lar_set, labels)
    """
    from base_app.models import Topic, Task
    from utils.pdf_report import _parse_answers, calc_fan_ped, get_category

    rows = []
    savol_counts = set()
    labels = []
    for tid in topic_ids:
        topic = Topic.objects.filter(id=tid).select_related('course').first()
        if not topic or not topic.correct_answers:
            continue
        code = next(iter(topic.correct_answers), None)
        correct_str = topic.correct_answers.get(code, "") if code else ""
        try:
            sc = len(_parse_answers(correct_str))
        except Exception:
            sc = 0
        if sc == 0:
            continue
        # Har topicning o'z savol soni alohida qo'shiladi (max() bilan
        # yashirilmaydi) — chaqiruvchi mr_generate'dagi `len(savol_counts) > 1`
        # tekshiruvi turli sonli vazifa topiclarini ham tutadi.
        savol_counts.add(sc)
        labels.append(f"📚 {topic.title}")
        tasks = Task.objects.filter(topic_id=tid, task_type='test') \
            .select_related('student') \
            .exclude(test_answers__isnull=True).exclude(test_answers='')
        for t in tasks:
            if not t.test_answers:
                continue
            fan, ped = calc_fan_ped(correct_str, t.test_answers, ball_per_answer)
            if fan is None:
                continue
            jami = fan + ped
            rows.append({
                "telegram_id": int(t.student.telegram_id) if t.student.telegram_id else None,
                "full_name": t.student.full_name,
                "fan_ball": fan,
                "ped_ball": ped,
                "jami": jami,
                "toifa": get_category(jami),
                "yechilgan_at": t.submitted_at.isoformat() if t.submitted_at else None,
                "manba": "vazifa",
            })
    return rows, savol_counts, labels
