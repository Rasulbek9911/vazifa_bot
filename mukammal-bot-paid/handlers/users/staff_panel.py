"""Xodimlar (superadmin/operator) uchun "📊 Panel" WebApp.

Asosiy kirish — chatga shaxsan o'rnatiladigan Menu Button (Django dashboard → Xodimlar
sahifasida bog'langanda yoki xodim /start bosganda o'rnatiladi). /panel — zaxira yo'l:
inline WebApp tugma yuboradi (inline tugmalar initData beradi, reply-keyboard bermaydi)."""
import asyncio
import html
import logging

from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.handler import SkipHandler
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from filters import IsPrivate
from loader import dp
from states.staff_link_state import StaffAddState, StaffLinkState

# base_app/django importlari funksiyalar ichida: app.py handlers'ni django.setup()
# dan oldin import qiladi
PANEL_URL = "https://vazifa.matematikapro.uz/tg-panel/"

logger = logging.getLogger(__name__)


def _sync(telegram_id):
    from django.db import close_old_connections
    from base_app.staff_telegram import sync_panel_button_on_start
    close_old_connections()
    return sync_panel_button_on_start(telegram_id)


async def sync_staff_panel(telegram_id):
    """/start'da fon rejimida chaqiriladi — xatolik /start oqimini buzmasligi kerak."""
    try:
        await asyncio.to_thread(_sync, telegram_id)
    except Exception as e:
        logger.warning("Panel tugmasini sinxronlashda xato (%s): %s", telegram_id, e)


def _is_linked(telegram_id) -> bool:
    from django.db import close_old_connections
    from base_app.staff_telegram import get_active_link
    close_old_connections()
    return get_active_link(telegram_id) is not None


@dp.message_handler(IsPrivate(), commands=["panel"], state="*")
async def cmd_panel(message: types.Message):
    if not await asyncio.to_thread(_is_linked, message.from_user.id):
        await message.answer(
            "⛔ Sizning Telegram akkauntingiz panelga bog'lanmagan.\n"
            f"Telegram ID: <code>{message.from_user.id}</code> — shuni adminga yuboring.",
            parse_mode="HTML",
        )
        return

    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton(text="📊 Panelni ochish", web_app=WebAppInfo(url=PANEL_URL))
    )
    await message.answer("Boshqaruv paneli:", reply_markup=kb)
    asyncio.create_task(sync_staff_panel(message.from_user.id))


# ────────────────── /admin → 👤 Xodimlar (faqat superadmin) ──────────────────
# Dashboard'dagi /xodimlar/ sahifasining bot ichidagi varianti: xodimni Telegram'ga
# bog'lash, o'chirish, Panel tugmasini qayta o'rnatish.

# MUHIM: Django ORM faqat asyncio.to_thread ichidagi sinxron funksiyalarda — async handler
# ichida (hatto hasattr(user, 'teacher_profile') ham) so'rov SynchronousOnlyOperation beradi.

ROLE_ICON = {'super': "👑", 'teacher': "🎓", 'operator': "📞"}
ROLE_NAME = {'super': "👑 Superadmin", 'teacher': "🎓 Yordamchi ustoz", 'operator': "📞 Operator"}


def _staff_rows():
    from django.db import close_old_connections
    from base_app.staff_telegram import staff_users
    from base_app.support import user_role
    close_old_connections()
    return [(u, getattr(u, 'staff_telegram', None), user_role(u)) for u in staff_users()]


def _staff_one(user_id):
    """→ (user, link, role, info) — info: biriktirilgan guruhlar / ustozlar / operatorlar nomlari."""
    from django.contrib.auth.models import User
    from django.db import close_old_connections
    from base_app.staff_admin import display_name
    from base_app.support import user_role
    close_old_connections()
    user = User.objects.filter(id=user_id, is_active=True).select_related('staff_telegram').first()
    if not user:
        return None, None, None, {}
    role = user_role(user)
    info = {}
    if role == 'operator':
        info['groups'] = list(
            user.operator_profile.assigned_groups.filter(course__support_enabled=True).values_list('name', flat=True)
        ) if hasattr(user, 'operator_profile') else []
        info['teachers'] = [display_name(t) for t in User.objects.filter(
            is_active=True, teacher_profile__operators=user)]
    elif role == 'teacher':
        info['operators'] = [display_name(o) for o in user.teacher_profile.operators.filter(is_active=True)]
    return user, getattr(user, 'staff_telegram', None), role, info


def _display_name(user):
    """HTML-escaped (xabarlar parse_mode=HTML)."""
    full = f"{user.first_name} {user.last_name}".strip()
    return html.escape(full or user.username)


def _status_line(link):
    if not link:
        return "❌ Bog'lanmagan"
    status = "✅ tugma o'rnatilgan" if link.menu_button_set else "⏳ /start kutilmoqda"
    return f"🔗 TG: <code>{link.telegram_id}</code> · {status}"


async def _deny(callback: types.CallbackQuery) -> bool:
    from utils.permissions import is_superadmin
    if is_superadmin(callback.from_user.id):
        return False
    await callback.answer("❌ Ruxsat yo'q.", show_alert=True)
    return True


async def staff_menu(callback: types.CallbackQuery):
    """admin_menu_dispatch'dan chaqiriladi (admin_menu_staff)."""
    rows = await asyncio.to_thread(_staff_rows)
    unassigned = await asyncio.to_thread(_unassigned_group_count)
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("➕ Xodim qo'shish", callback_data="staffadm:add"),
        InlineKeyboardButton(
            f"👥 Guruhlar taqsimoti{' ⚠️' + str(unassigned) if unassigned else ''}",
            callback_data="staffadm:groups",
        ),
    )
    for user, link, role in rows:
        icon = ("✅" if link.menu_button_set else "⏳") if link else "➕"
        kb.row(InlineKeyboardButton(
            f"{icon} {ROLE_ICON[role]} {_display_name(user)}", callback_data=f"staffadm:u:{user.id}"
        ))
    kb.row(InlineKeyboardButton("🔙 Orqaga", callback_data="admin_back"))
    linked = sum(1 for _, l, _ in rows if l)
    text = (
        "👤 <b>Xodimlar</b>\n\n"
        f"Bog'langan: <b>{linked}</b> / {len(rows)}\n"
        "✅ Panel tugmasi bor · ⏳ /start kutilmoqda · ➕ bog'lanmagan\n"
        "👑 superadmin · 📞 operator · 🎓 ustoz\n\n"
        "Bog'langan xodimda bot ichida <b>📊 Panel</b> tugmasi chiqadi."
    )
    if unassigned:
        text += f"\n\n⚠️ Operatorsiz guruhlar: <b>{unassigned}</b> — ularning xabarlari superadminga boradi."
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


async def _render_staff_detail(message: types.Message, user_id: int, edit: bool = True):
    user, link, role, info = await asyncio.to_thread(_staff_one, user_id)
    if not user:
        await message.answer("❌ Xodim topilmadi.")
        return
    kb = InlineKeyboardMarkup(row_width=1)
    if role == 'operator':
        kb.add(InlineKeyboardButton(f"👥 Guruhlar ({len(info['groups'])})", callback_data=f"staffadm:grp:{user.id}:0"))
        kb.add(InlineKeyboardButton(f"🎓 Yordamchi ustozlar ({len(info['teachers'])})",
                                    callback_data=f"staffadm:rel:{user.id}"))
    elif role == 'teacher':
        kb.add(InlineKeyboardButton(f"📞 Operatorlar ({len(info['operators'])})",
                                    callback_data=f"staffadm:rel:{user.id}"))
    kb.add(InlineKeyboardButton(
        "✏️ Telegram ID'ni o'zgartirish" if link else "🔗 Telegram'ga bog'lash",
        callback_data=f"staffadm:link:{user.id}",
    ))
    if link and not link.menu_button_set:
        kb.add(InlineKeyboardButton("🔄 Tugmani qayta o'rnatish", callback_data=f"staffadm:retry:{user.id}"))
    if link:
        kb.add(InlineKeyboardButton("🗑 Bog'lanishni o'chirish", callback_data=f"staffadm:unlink:{user.id}"))
    if role != 'super':
        kb.add(InlineKeyboardButton("🚫 Xodimni o'chirish", callback_data=f"staffadm:deact:{user.id}"))
    kb.add(InlineKeyboardButton("🔙 Xodimlar ro'yxati", callback_data="staffadm:list"))

    last = ""
    if link and link.last_login_at:
        from django.utils import timezone
        last = f"\n🕒 Oxirgi kirish: {timezone.localtime(link.last_login_at):%d.%m.%Y %H:%M}"
    extra = ""
    if role == 'operator':
        extra = (f"\n\n👥 Guruhlar: {html.escape(', '.join(info['groups'])) or '—'}"
                 f"\n🎓 Ustozlar: {html.escape(', '.join(info['teachers'])) or '—'}")
    elif role == 'teacher':
        extra = f"\n\n📞 Operatorlar: {html.escape(', '.join(info['operators'])) or '—'}"
    text = (
        f"👤 <b>{_display_name(user)}</b>\n"
        f"<code>{user.username}</code> · {ROLE_NAME[role]}\n\n"
        f"{_status_line(link)}{last}{extra}"
    )
    if edit:
        await message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    else:
        await message.answer(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query_handler(lambda c: c.data == "staffadm:list", state="*")
async def staff_list_cb(callback: types.CallbackQuery, state: FSMContext):
    if await _deny(callback):
        return
    await state.finish()
    await staff_menu(callback)


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:u:"), state="*")
async def staff_detail_cb(callback: types.CallbackQuery, state: FSMContext):
    if await _deny(callback):
        return
    await state.finish()
    await _render_staff_detail(callback.message, int(callback.data.split(":")[2]))
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:link:"))
async def staff_link_cb(callback: types.CallbackQuery, state: FSMContext):
    if await _deny(callback):
        return
    user_id = int(callback.data.split(":")[2])
    await state.update_data(staff_user_id=user_id)
    await StaffLinkState.waiting_for_telegram_id.set()
    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("❌ Bekor qilish", callback_data=f"staffadm:u:{user_id}")
    )
    await callback.message.edit_text(
        "🔗 Xodimning <b>Telegram ID</b>'sini yuboring (faqat raqam).\n\n"
        "Yoki xodimning istalgan xabarini shu yerga <b>forward</b> qiling "
        "(agar uning maxfiylik sozlamalari ruxsat bersa).\n\n"
        "💡 Xodim o'z ID'sini botga /panel yozib bilib olishi mumkin.",
        reply_markup=kb, parse_mode="HTML",
    )
    await callback.answer()


@dp.message_handler(IsPrivate(), state=StaffLinkState.waiting_for_telegram_id, content_types=types.ContentTypes.ANY)
async def staff_link_receive(message: types.Message, state: FSMContext):
    from utils.permissions import is_superadmin
    if not is_superadmin(message.from_user.id):
        await state.finish()
        return
    if message.text and message.text.startswith("/"):
        # /start, /admin va h.k. — kutishni bekor qilib, buyruqni o'z handleriga o'tkazamiz
        await state.finish()
        raise SkipHandler()

    if message.forward_from:
        telegram_id = message.forward_from.id
    elif message.text and message.text.strip().isdigit():
        telegram_id = int(message.text.strip())
    else:
        hint = (
            "Bu xabardan ID'ni olib bo'lmadi — xodimning maxfiylik sozlamalari yopiq. "
            if message.forward_date else ""
        )
        await message.answer(f"⚠️ {hint}Telegram ID'ni raqam ko'rinishida yuboring.")
        return

    data = await state.get_data()
    user_id = data.get("staff_user_id")
    await state.finish()

    def _link():
        from django.contrib.auth.models import User
        from django.db import close_old_connections
        from base_app.staff_telegram import link_staff
        close_old_connections()
        user = User.objects.filter(id=user_id, is_active=True).first()
        if not user:
            return None, "Xodim topilmadi."
        return link_staff(user, telegram_id)

    link, error = await asyncio.to_thread(_link)
    if error:
        await message.answer(f"❌ {error}")
    elif link.menu_button_set:
        await message.answer("✅ Bog'landi — xodimning botida <b>📊 Panel</b> tugmasi paydo bo'ldi.", parse_mode="HTML")
    else:
        await message.answer(
            "✅ Bog'landi, lekin tugma hali o'rnatilmadi: xodim botga /start bosishi kerak "
            "(shunda tugma avtomatik chiqadi)."
        )
    if user_id:
        await _render_staff_detail(message, user_id, edit=False)


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:retry:"))
async def staff_retry_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    user_id = int(callback.data.split(":")[2])

    def _retry():
        from django.db import close_old_connections
        from base_app.models import StaffTelegram
        from base_app.staff_telegram import retry_panel_button
        close_old_connections()
        link = StaffTelegram.objects.filter(user_id=user_id).first()
        return bool(link) and retry_panel_button(link)

    ok = await asyncio.to_thread(_retry)
    await callback.answer(
        "✅ Tugma o'rnatildi" if ok else "⏳ Hali o'rnatilmadi — xodim /start bossin",
        show_alert=not ok,
    )
    await _render_staff_detail(callback.message, user_id)


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:unlink:"))
async def staff_unlink_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    user_id = int(callback.data.split(":")[2])
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("✅ Ha, o'chirish", callback_data=f"staffadm:unlinkok:{user_id}"),
        InlineKeyboardButton("❌ Yo'q", callback_data=f"staffadm:u:{user_id}"),
    )
    await callback.message.edit_text(
        "🗑 Bog'lanishni o'chirasizmi? Xodimning botidagi Panel tugmasi olib tashlanadi.",
        reply_markup=kb,
    )
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:unlinkok:"))
async def staff_unlink_ok_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    user_id = int(callback.data.split(":")[2])

    def _unlink():
        from django.db import close_old_connections
        from base_app.staff_telegram import unlink_staff
        close_old_connections()
        return unlink_staff(user_id)

    await asyncio.to_thread(_unlink)
    await callback.answer("🗑 O'chirildi")
    await _render_staff_detail(callback.message, user_id)


# ────────────────── ➕ Xodim qo'shish ──────────────────

def _unassigned_group_count():
    from django.db import close_old_connections
    from base_app.staff_admin import support_groups
    close_old_connections()
    return support_groups().filter(operators__isnull=True).count()


@dp.callback_query_handler(lambda c: c.data == "staffadm:add", state="*")
async def staff_add_cb(callback: types.CallbackQuery, state: FSMContext):
    if await _deny(callback):
        return
    await state.finish()
    from base_app.staff_admin import ROLE_LABELS
    kb = InlineKeyboardMarkup(row_width=1)
    for key, label in ROLE_LABELS.items():
        kb.add(InlineKeyboardButton(label, callback_data=f"staffadm:addrole:{key}"))
    kb.add(InlineKeyboardButton("❌ Bekor qilish", callback_data="staffadm:list"))
    await callback.message.edit_text("➕ <b>Yangi xodim</b>\n\nRolini tanlang:", reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:addrole:"), state="*")
async def staff_add_role_cb(callback: types.CallbackQuery, state: FSMContext):
    if await _deny(callback):
        return
    from base_app.staff_admin import ROLE_LABELS
    role = callback.data.split(":")[2]
    if role not in ROLE_LABELS:
        await callback.answer()
        return
    await state.update_data(new_staff_role=role)
    await StaffAddState.waiting_for_name.set()
    warn = ("\n\n⚠️ Admin web panelda <b>hamma narsaga</b> to'liq ruxsat oladi "
            "(to'lovlar, xarajatlar, xodimlar)." if role == 'admin' else "")
    await callback.message.edit_text(
        f"{ROLE_LABELS[role]}\n\nXodimning <b>ism-familiyasini</b> yozing:{warn}",
        reply_markup=InlineKeyboardMarkup().add(InlineKeyboardButton("❌ Bekor qilish", callback_data="staffadm:list")),
        parse_mode="HTML",
    )
    await callback.answer()


@dp.message_handler(IsPrivate(), state=StaffAddState.waiting_for_name, content_types=types.ContentTypes.ANY)
async def staff_add_name(message: types.Message, state: FSMContext):
    from utils.permissions import is_superadmin
    if not is_superadmin(message.from_user.id):
        await state.finish()
        return
    if message.text and message.text.startswith("/"):
        await state.finish()
        raise SkipHandler()
    name = (message.text or '').strip()
    if len(name) < 3 or len(name) > 100:
        await message.answer("⚠️ Ism-familiyani matn ko'rinishida yozing (3–100 belgi).")
        return
    await state.update_data(new_staff_name=name)
    await StaffAddState.waiting_for_telegram_id.set()
    await message.answer(
        f"👤 {html.escape(name)}\n\nEndi xodimning <b>Telegram ID</b>'sini yuboring (faqat raqam) "
        "yoki uning istalgan xabarini shu yerga <b>forward</b> qiling.\n\n"
        "💡 Xodim o'z ID'sini botga /panel yozib bilib olishi mumkin.",
        parse_mode="HTML",
    )


@dp.message_handler(IsPrivate(), state=StaffAddState.waiting_for_telegram_id, content_types=types.ContentTypes.ANY)
async def staff_add_tg(message: types.Message, state: FSMContext):
    from utils.permissions import is_superadmin
    if not is_superadmin(message.from_user.id):
        await state.finish()
        return
    if message.text and message.text.startswith("/"):
        await state.finish()
        raise SkipHandler()
    if message.forward_from:
        telegram_id = message.forward_from.id
    elif message.text and message.text.strip().isdigit():
        telegram_id = int(message.text.strip())
    else:
        hint = "Forward'dan ID olinmadi — xodimning maxfiylik sozlamalari yopiq. " if message.forward_date else ""
        await message.answer(f"⚠️ {hint}Telegram ID'ni raqam ko'rinishida yuboring.")
        return

    data = await state.get_data()
    await state.finish()

    def _create():
        from django.db import close_old_connections
        from base_app.staff_admin import create_staff
        close_old_connections()
        return create_staff(data.get('new_staff_role'), data.get('new_staff_name', ''), telegram_id)

    user, password, link, error = await asyncio.to_thread(_create)
    if not user:
        await message.answer(f"❌ {error}")
        return
    button = ("✅ Botida <b>📊 Panel</b> tugmasi paydo bo'ldi." if link and link.menu_button_set
              else "⏳ Panel tugmasi xodim botga /start bosganda paydo bo'ladi.")
    await message.answer(
        f"✅ <b>Xodim qo'shildi</b>\n\n"
        f"Login: <code>{user.username}</code>\n"
        f"Parol: <code>{password}</code>\n"
        f"<i>(parol faqat brauzerdan kirish uchun — bot ichida kerak emas; boshqa ko'rsatilmaydi)</i>\n\n"
        f"{button}" + (f"\n⚠️ {error}" if error else ""),
        parse_mode="HTML",
    )
    await _render_staff_detail(message, user.id, edit=False)


# ────────────────── 👥 Operator guruhlari ──────────────────

GROUPS_PER_PAGE = 8


def _operator_groups_page(user_id, page):
    from django.contrib.auth.models import User
    from django.db import close_old_connections
    from base_app.staff_admin import display_name, group_operator, support_groups
    close_old_connections()
    user = User.objects.get(id=user_id)
    groups = list(support_groups())
    rows = []
    for g in groups[page * GROUPS_PER_PAGE:(page + 1) * GROUPS_PER_PAGE]:
        owner = group_operator(g)
        rows.append((g.id, g.name, owner.id if owner else None, display_name(owner) if owner else None))
    return display_name(user), rows, len(groups)


async def _render_operator_groups(callback, user_id, page):
    name, rows, total = await asyncio.to_thread(_operator_groups_page, user_id, page)
    kb = InlineKeyboardMarkup(row_width=1)
    for gid, gname, owner_id, owner_name in rows:
        if owner_id == user_id:
            label = f"✅ {gname}"
        elif owner_id:
            label = f"⬜ {gname} (👤 {owner_name})"
        else:
            label = f"⬜ {gname} (operatorsiz)"
        kb.add(InlineKeyboardButton(label, callback_data=f"staffadm:grpt:{user_id}:{gid}:{page}"))
    pages = max(1, (total + GROUPS_PER_PAGE - 1) // GROUPS_PER_PAGE)
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("◀", callback_data=f"staffadm:grp:{user_id}:{page - 1}"))
        nav.append(InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="staffadm:noop"))
        if page < pages - 1:
            nav.append(InlineKeyboardButton("▶", callback_data=f"staffadm:grp:{user_id}:{page + 1}"))
        kb.row(*nav)
    kb.row(InlineKeyboardButton("🔙 Xodimga qaytish", callback_data=f"staffadm:u:{user_id}"))
    text = (f"👥 <b>{html.escape(name)}</b> — guruhlar\n\nBosib biriktiring yoki olib tashlang.\n"
            "Boshqa operatordagi guruhni tanlasangiz, guruh shu operatorga <b>ko'chiriladi</b>.")
    if not total:
        text = "👥 \"Operator tizimi\" yoqilgan kursda hali guruh yo'q."
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:grp:"), state="*")
async def staff_groups_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    _, _, uid, page = callback.data.split(":")
    await _render_operator_groups(callback, int(uid), int(page))
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:grpt:"), state="*")
async def staff_group_toggle_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    _, _, uid, gid, page = callback.data.split(":")

    def _toggle():
        from django.contrib.auth.models import User
        from django.db import close_old_connections
        from base_app.staff_admin import display_name, support_groups, toggle_group
        close_old_connections()
        group = support_groups().filter(id=int(gid)).first()
        if not group:
            return None, None
        added, previous = toggle_group(User.objects.get(id=int(uid)), group)
        return added, display_name(previous) if previous else None

    added, previous = await asyncio.to_thread(_toggle)
    if added is None:
        await callback.answer("Guruh topilmadi", show_alert=True)
        return
    note = "✅ Biriktirildi" if added else "➖ Olib tashlandi"
    if previous:
        note += f" ({previous} dan ko'chirildi)"
    await _render_operator_groups(callback, int(uid), int(page))
    await callback.answer(note, show_alert=bool(previous))


@dp.callback_query_handler(lambda c: c.data == "staffadm:noop", state="*")
async def staff_noop_cb(callback: types.CallbackQuery):
    await callback.answer()


# ────────────────── 🎓 Operator ↔ ustoz ──────────────────

def _relations(user_id):
    """Operator uchun — barcha ustozlar, ustoz uchun — barcha operatorlar (belgilanganlari bilan)."""
    from django.contrib.auth.models import User
    from django.db import close_old_connections
    from base_app.staff_admin import display_name, operators, teachers
    from base_app.support import user_role
    close_old_connections()
    user = User.objects.get(id=user_id)
    role = user_role(user)
    if role == 'operator':
        linked = set(User.objects.filter(teacher_profile__operators=user).values_list('id', flat=True))
        others = [(t.id, display_name(t), t.id in linked) for t in teachers()]
    else:
        linked = set(user.teacher_profile.operators.values_list('id', flat=True))
        others = [(o.id, display_name(o), o.id in linked) for o in operators()]
    return display_name(user), role, others


async def _render_relations(callback, user_id):
    name, role, others = await asyncio.to_thread(_relations, user_id)
    kb = InlineKeyboardMarkup(row_width=1)
    for oid, oname, on in others:
        kb.add(InlineKeyboardButton(f"{'✅' if on else '⬜'} {oname}",
                                    callback_data=f"staffadm:relt:{user_id}:{oid}"))
    kb.add(InlineKeyboardButton("🔙 Xodimga qaytish", callback_data=f"staffadm:u:{user_id}"))
    if role == 'operator':
        text = (f"🎓 <b>{html.escape(name)}</b> — yordamchi ustozlar\n\n"
                "Belgilangan ustozlarga bu operator talabaning savolini yo'naltira oladi.")
        empty = "Hali ustoz yo'q — avval ➕ Xodim qo'shish orqali ustoz qo'shing."
    else:
        text = f"📞 <b>{html.escape(name)}</b> — qaysi operatorlarga yordam beradi"
        empty = "Hali operator yo'q."
    await callback.message.edit_text(text + ("" if others else f"\n\n{empty}"), reply_markup=kb, parse_mode="HTML")


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:rel:"), state="*")
async def staff_rel_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    await _render_relations(callback, int(callback.data.split(":")[2]))
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:relt:"), state="*")
async def staff_rel_toggle_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    _, _, uid, oid = callback.data.split(":")

    def _toggle():
        from django.contrib.auth.models import User
        from django.db import close_old_connections
        from base_app.staff_admin import toggle_teacher
        from base_app.support import user_role
        close_old_connections()
        user, other = User.objects.get(id=int(uid)), User.objects.get(id=int(oid))
        if user_role(user) == 'operator':
            return toggle_teacher(user, other)
        return toggle_teacher(other, user)

    on = await asyncio.to_thread(_toggle)
    await _render_relations(callback, int(uid))
    await callback.answer("✅ Tayinlandi" if on else "➖ Olib tashlandi")


# ────────────────── 👥 Guruhlar taqsimoti ──────────────────

def _groups_overview():
    from django.db import close_old_connections
    from base_app.staff_admin import display_name, group_operator, support_groups
    close_old_connections()
    rows = []
    for g in support_groups():
        owner = group_operator(g)
        rows.append((g.id, g.name, display_name(owner) if owner else None, g.enrolled_students.count()))
    return rows


@dp.callback_query_handler(lambda c: c.data == "staffadm:groups", state="*")
async def staff_groups_overview_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    rows = await asyncio.to_thread(_groups_overview)
    kb = InlineKeyboardMarkup(row_width=1)
    for gid, gname, owner, cnt in sorted(rows, key=lambda r: (r[2] is not None, r[1])):
        kb.add(InlineKeyboardButton(f"{'⚠️' if not owner else '👤'} {gname} · {owner or 'operatorsiz'} · {cnt} ta",
                                    callback_data=f"staffadm:gsel:{gid}"))
    kb.add(InlineKeyboardButton("🔙 Xodimlar", callback_data="staffadm:list"))
    text = ("👥 <b>Guruhlar taqsimoti</b> (Operator tizimi kurslari)\n\n"
            "Guruhni bosib, operatorini tanlang. ⚠️ — operatorsiz guruhlar.")
    if not rows:
        text = "👥 \"Operator tizimi\" yoqilgan kursda hali guruh yo'q."
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


def _group_operator_choices(gid):
    from django.db import close_old_connections
    from base_app.staff_admin import display_name, group_operator, operators, support_groups
    close_old_connections()
    g = support_groups().filter(id=gid).first()
    if not g:
        return None, None, []
    owner = group_operator(g)
    return g.name, owner.id if owner else None, [(o.id, display_name(o)) for o in operators()]


async def _render_group_select(callback, gid):
    gname, owner_id, ops = await asyncio.to_thread(_group_operator_choices, gid)
    if gname is None:
        return False
    kb = InlineKeyboardMarkup(row_width=1)
    for oid, oname in ops:
        kb.add(InlineKeyboardButton(f"{'✅' if oid == owner_id else '⬜'} {oname}",
                                    callback_data=f"staffadm:gset:{gid}:{oid}"))
    kb.add(InlineKeyboardButton("🔙 Guruhlar", callback_data="staffadm:groups"))
    await callback.message.edit_text(
        f"👥 <b>{html.escape(gname)}</b> — operatorni tanlang"
        + ("" if ops else "\n\nHali operator yo'q — avval ➕ Xodim qo'shish orqali operator qo'shing."),
        reply_markup=kb, parse_mode="HTML",
    )
    return True


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:gsel:"), state="*")
async def staff_group_select_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    if await _render_group_select(callback, int(callback.data.split(":")[2])):
        await callback.answer()
    else:
        await callback.answer("Guruh topilmadi", show_alert=True)


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:gset:"), state="*")
async def staff_group_set_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    _, _, gid, oid = callback.data.split(":")

    def _set():
        from django.contrib.auth.models import User
        from django.db import close_old_connections
        from base_app.staff_admin import support_groups, toggle_group
        close_old_connections()
        group = support_groups().filter(id=int(gid)).first()
        return toggle_group(User.objects.get(id=int(oid)), group)[0] if group else None

    added = await asyncio.to_thread(_set)
    await _render_group_select(callback, int(gid))
    await callback.answer("✅ Biriktirildi" if added else "➖ Operatordan olindi")


# ────────────────── 🚫 Xodimni o'chirish ──────────────────

@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:deact:"), state="*")
async def staff_deactivate_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    uid = int(callback.data.split(":")[2])
    kb = InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("✅ Ha, o'chirish", callback_data=f"staffadm:deactok:{uid}"),
        InlineKeyboardButton("❌ Yo'q", callback_data=f"staffadm:u:{uid}"),
    )
    await callback.message.edit_text(
        "🚫 Xodim o'chirilsinmi?\n\nU panelga kira olmaydi, Panel tugmasi olinadi, guruhlari bo'shaydi. "
        "Ish tarixi va yozishmalar saqlanib qoladi.",
        reply_markup=kb,
    )
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("staffadm:deactok:"), state="*")
async def staff_deactivate_ok_cb(callback: types.CallbackQuery):
    if await _deny(callback):
        return
    uid = int(callback.data.split(":")[2])

    def _deact():
        from django.contrib.auth.models import User
        from django.db import close_old_connections
        from base_app.staff_admin import deactivate_staff
        close_old_connections()
        user = User.objects.filter(id=uid, is_superuser=False).first()
        if user:
            deactivate_staff(user)
        return bool(user)

    await asyncio.to_thread(_deact)
    await staff_menu(callback)  # callback.answer() shu ichida
