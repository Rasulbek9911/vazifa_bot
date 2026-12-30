"""Bot /admin → Kurslarni boshqarish → 🌿 Oqimlar (sub-kurs): oqim yaratish/tahrirlash,
guruh va kanal biriktirish. Oqim — kursning topic/test/reytingini bo'lishadi, lekin narx, sana,
guruh va kanali alohida (base_app.models.CourseStream). Faqat ADMINS."""
import asyncio
import html
from datetime import datetime

from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from asgiref.sync import sync_to_async
from django.db import close_old_connections

from data.config import ADMINS
from filters.is_private import IsPrivate
from loader import dp
from states.stream_state import StreamState


def _is_admin(user_id) -> bool:
    return str(user_id) in ADMINS


def _parse_date(text):
    try:
        return datetime.strptime(text.strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


def _fmt_date(d):
    return d.strftime('%d.%m.%Y') if d else '—'


def _db(fn):
    """Sinxron ORM funksiyasini thread'da ishga tushiradi (close_old_connections bilan)."""
    def run(*a, **kw):
        close_old_connections()
        return fn(*a, **kw)
    return sync_to_async(run)


# ── ro'yxat ─────────────────────────────────────────────────────────────────

@_db
def _list_streams(course_id):
    from base_app.models import Course
    course = Course.objects.get(id=course_id)
    return course.name, [(s.id, s.name, s.price, s.is_active) for s in course.streams.all()]


@dp.callback_query_handler(lambda c: c.data.startswith("strm_list_"), state="*")
async def streams_list(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.finish()
    course_id = int(callback.data.split("_")[-1])
    name, streams = await _list_streams(course_id)
    kb = InlineKeyboardMarkup(row_width=1)
    for sid, sname, price, active in streams:
        kb.add(InlineKeyboardButton(f"{'🟢' if active else '🔴'} {sname} — {price:,} so'm", callback_data=f"strm_d_{sid}"))
    kb.add(InlineKeyboardButton("➕ Yangi oqim", callback_data=f"strm_new_{course_id}"))
    kb.add(InlineKeyboardButton("⬅️ Orqaga", callback_data=f"course_manage_{course_id}"))
    text = (f"🌿 <b>{html.escape(name)}</b> — oqimlar\n\n"
            "Oqim: topic, test va reyting kursniki bilan bir xil; narx, boshlanish sanasi, guruh va kanal alohida.")
    if not streams:
        text += "\n\nHali oqim yo'q."
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    await callback.answer()


# ── yaratish ────────────────────────────────────────────────────────────────

@dp.callback_query_handler(lambda c: c.data.startswith("strm_new_"), state="*")
async def stream_new(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.finish()
    await state.update_data(course_id=int(callback.data.split("_")[-1]))
    await callback.message.answer("✏️ Oqim nomini yozing (masalan: <code>Maxsus dastur 3.0 test guruhi</code>).\n"
                                  "Bekor qilish: /cancel", parse_mode="HTML")
    await StreamState.name.set()
    await callback.answer()


@dp.message_handler(IsPrivate(), state=StreamState.name, user_id=ADMINS)
async def stream_new_name(message: types.Message, state: FSMContext):
    name = (message.text or "").strip()
    if not name or len(name) > 100:
        await message.answer("❌ Nom bo'sh yoki juda uzun. Qaytadan yozing:")
        return
    await state.update_data(name=name)
    await message.answer("💰 Oqim narxi (so'm), masalan: <code>400000</code>", parse_mode="HTML")
    await StreamState.price.set()


@dp.message_handler(IsPrivate(), state=StreamState.price, user_id=ADMINS)
async def stream_new_price(message: types.Message, state: FSMContext):
    raw = (message.text or "").replace(" ", "").replace(",", "")
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer("❌ Faqat musbat son kiriting:")
        return
    await state.update_data(price=int(raw))
    await message.answer("📅 Boshlanish sanasi (KK.OO.YYYY), masalan: <code>05.01.2027</code>", parse_mode="HTML")
    await StreamState.start_date.set()


@dp.message_handler(IsPrivate(), state=StreamState.start_date, user_id=ADMINS)
async def stream_new_start(message: types.Message, state: FSMContext):
    d = _parse_date(message.text or "")
    if not d:
        await message.answer("❌ Sana noto'g'ri. Format: KK.OO.YYYY")
        return
    await state.update_data(start_date=d.isoformat())
    await message.answer("📅 Tugash sanasi (KK.OO.YYYY) yoki kursning tugash sanasini olish uchun <code>-</code> yozing.",
                         parse_mode="HTML")
    await StreamState.end_date.set()


@_db
def _create_stream(data, end):
    from datetime import date
    from base_app.models import CourseStream
    if CourseStream.objects.filter(course_id=data['course_id'], name=data['name']).exists():
        return None
    return CourseStream.objects.create(
        course_id=data['course_id'], name=data['name'], price=data['price'],
        start_date=date.fromisoformat(data['start_date']), end_date=end).id


@dp.message_handler(IsPrivate(), state=StreamState.end_date, user_id=ADMINS)
async def stream_new_end(message: types.Message, state: FSMContext):
    txt = (message.text or "").strip()
    end = None
    if txt != "-":
        end = _parse_date(txt)
        if not end:
            await message.answer("❌ Sana noto'g'ri. Format: KK.OO.YYYY yoki <code>-</code>", parse_mode="HTML")
            return
    data = await state.get_data()
    from datetime import date
    if end and end <= date.fromisoformat(data['start_date']):
        await message.answer("❌ Tugash sanasi boshlanishdan keyin bo'lishi kerak:")
        return
    sid = await _create_stream(data, end)
    await state.finish()
    if not sid:
        await message.answer("❌ Bu kursda shunday nomli oqim allaqachon bor.")
        return
    await message.answer("✅ Oqim yaratildi. Endi guruh va kanal biriktiring.")
    await _send_detail(message, sid)


# ── tafsilot ────────────────────────────────────────────────────────────────

@_db
def _detail(stream_id):
    from base_app.models import CourseStream
    s = CourseStream.objects.select_related('course').filter(id=stream_id).first()
    if not s:
        return None
    return dict(
        id=s.id, course_id=s.course_id, course=s.course.name, name=s.name, price=s.price,
        start=s.start_date, end=s.end_date, end_eff=s.effective_end_date,
        active=s.is_active, open=s.registration_open,
        groups=[(g.name, g.telegram_group_id, g.enrolled_students.count()) for g in s.groups.all()],
        channels=[(c.id, c.title or c.telegram_id) for c in s.channels.all()],
        plans=s.payment_plans.count(),
    )


async def _send_detail(target, stream_id, edit=False):
    d = await _detail(stream_id)
    send = target.edit_text if edit else target.answer
    if not d:
        await send("❌ Oqim topilmadi.")
        return
    groups = "".join(
        f"\n   👥 {html.escape(n)} — {cnt} ta" + ("" if tg else " ⚠️ Telegram guruhi ulanmagan")
        for n, tg, cnt in d['groups']) or " yo'q"
    chans = "".join(f"\n   📢 {html.escape(t)}" for _, t in d['channels']) or " yo'q"
    text = (
        f"🌿 <b>{html.escape(d['name'])}</b>\n📚 Kurs: {html.escape(d['course'])}\n\n"
        f"💰 Narx: <b>{d['price']:,} so'm</b>\n"
        f"📅 Boshlanish: {_fmt_date(d['start'])}\n"
        f"📅 Tugash: {_fmt_date(d['end_eff'])}{'' if d['end'] else ' (kursniki)'}\n"
        f"Holati: {'🟢 Faol' if d['active'] else '🔴 Nofaol'} · Qabul: {'🔓 Ochiq' if d['open'] else '🔒 Yopiq'}\n"
        f"To'lov rejalari: {d['plans']} ta\n\n"
        f"Guruhlar:{groups}\nKanallar:{chans}"
    )
    sid = d['id']
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton("👥 Mavjud guruhni biriktirish/ajratish", callback_data=f"strm_gl_{sid}"),
        InlineKeyboardButton("➕ Yangi guruh yaratish", callback_data=f"strm_gnew_{sid}"),
        InlineKeyboardButton("➕ Kanal qo'shish", callback_data=f"strm_ch_{sid}"),
    )
    for ch_id, title in d['channels']:
        kb.add(InlineKeyboardButton(f"❌ {title[:30]} ni olib tashlash", callback_data=f"strm_chdel_{ch_id}"))
    kb.add(
        InlineKeyboardButton("💰 Narxni o'zgartirish", callback_data=f"strm_ed_price_{sid}"),
        InlineKeyboardButton("📅 Boshlanish sanasi", callback_data=f"strm_ed_start_{sid}"),
        InlineKeyboardButton("📅 Tugash sanasi", callback_data=f"strm_ed_end_{sid}"),
        InlineKeyboardButton("🔴 Nofaollashtirish" if d['active'] else "🟢 Faollashtirish", callback_data=f"strm_tg_active_{sid}"),
        InlineKeyboardButton("🔒 Qabulni yopish" if d['open'] else "🔓 Qabulni ochish", callback_data=f"strm_tg_open_{sid}"),
        InlineKeyboardButton("🗑 O'chirish", callback_data=f"strm_del_{sid}"),
        InlineKeyboardButton("⬅️ Orqaga", callback_data=f"strm_list_{d['course_id']}"),
    )
    await send(text, parse_mode="HTML", reply_markup=kb)


@dp.callback_query_handler(lambda c: c.data.startswith("strm_d_"), state="*")
async def stream_detail(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.finish()
    await _send_detail(callback.message, int(callback.data.split("_")[-1]), edit=True)
    await callback.answer()


# ── yoqish/o'chirish, o'chirib tashlash ─────────────────────────────────────

@_db
def _toggle(stream_id, field):
    from base_app.models import CourseStream
    s = CourseStream.objects.get(id=stream_id)
    setattr(s, field, not getattr(s, field))
    s.save(update_fields=[field])


@dp.callback_query_handler(lambda c: c.data.startswith("strm_tg_"), state="*")
async def stream_toggle(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    _, _, which, sid = callback.data.split("_")
    await _toggle(int(sid), 'is_active' if which == 'active' else 'registration_open')
    await _send_detail(callback.message, int(sid), edit=True)
    await callback.answer("✅")


@_db
def _delete(stream_id):
    from base_app.models import CourseStream
    s = CourseStream.objects.get(id=stream_id)
    if s.payment_plans.exists() or s.groups.exists() or s.channels.exists():
        return False
    s.delete()
    return True


@dp.callback_query_handler(lambda c: c.data.startswith("strm_del_"), state="*")
async def stream_delete(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    parts = callback.data.split("_")  # strm_del_<id> yoki strm_del_yes_<id>
    sid = int(parts[-1])
    if parts[2] != "yes":
        kb = InlineKeyboardMarkup(row_width=2).add(
            InlineKeyboardButton("✅ Ha, o'chirish", callback_data=f"strm_del_yes_{sid}"),
            InlineKeyboardButton("❌ Yo'q", callback_data=f"strm_d_{sid}"))
        await callback.message.edit_text("🗑 Oqimni o'chirishni tasdiqlaysizmi?", reply_markup=kb)
        await callback.answer()
        return
    d = await _detail(sid)
    if not await _delete(sid):
        await callback.answer("❌ Guruh, kanal yoki to'lov rejasi bog'langan oqimni o'chirib bo'lmaydi. "
                              "Uni nofaollashtiring.", show_alert=True)
        await _send_detail(callback.message, sid, edit=True)
        return
    await callback.answer("✅ O'chirildi")
    callback.data = f"strm_list_{d['course_id']}"
    await streams_list(callback, state)


# ── narx / sana tahriri ─────────────────────────────────────────────────────

@dp.callback_query_handler(lambda c: c.data.startswith("strm_ed_"), state="*")
async def stream_edit_start(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    _, _, field, sid = callback.data.split("_")
    await state.finish()
    await state.update_data(stream_id=int(sid), field=field)
    prompt = {
        'price': "💰 Yangi narx (so'm). Eslatma: faqat YANGI to'lov rejalariga ta'sir qiladi.",
        'start': "📅 Yangi boshlanish sanasi (KK.OO.YYYY):",
        'end': "📅 Yangi tugash sanasi (KK.OO.YYYY) yoki kursniki uchun <code>-</code>:",
    }[field]
    await callback.message.answer(prompt + "\nBekor qilish: /cancel", parse_mode="HTML")
    await StreamState.edit_value.set()
    await callback.answer()


@_db
def _apply_edit(stream_id, field, value):
    from base_app.models import CourseStream
    s = CourseStream.objects.get(id=stream_id)
    attr = {'price': 'price', 'start': 'start_date', 'end': 'end_date'}[field]
    setattr(s, attr, value)
    s.save(update_fields=[attr])


@dp.message_handler(IsPrivate(), state=StreamState.edit_value, user_id=ADMINS)
async def stream_edit_finish(message: types.Message, state: FSMContext):
    data = await state.get_data()
    field, txt = data['field'], (message.text or "").strip()
    if field == 'price':
        raw = txt.replace(" ", "").replace(",", "")
        if not raw.isdigit() or int(raw) <= 0:
            await message.answer("❌ Faqat musbat son kiriting:")
            return
        value = int(raw)
    elif field == 'end' and txt == "-":
        value = None
    else:
        value = _parse_date(txt)
        if not value:
            await message.answer("❌ Sana noto'g'ri. Format: KK.OO.YYYY")
            return
    await _apply_edit(data['stream_id'], field, value)
    await state.finish()
    await message.answer("✅ Saqlandi.")
    await _send_detail(message, data['stream_id'])


# ── guruhlar ────────────────────────────────────────────────────────────────

@_db
def _course_groups(stream_id):
    from base_app.models import CourseStream, Group
    s = CourseStream.objects.get(id=stream_id)
    return s.course.name, [(g.id, g.name, g.stream_id, g.stream.name if g.stream_id else None)
                           for g in Group.objects.filter(course_id=s.course_id).select_related('stream').order_by('name')]


@dp.callback_query_handler(lambda c: c.data.startswith("strm_gl_"), state="*")
async def stream_groups(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    sid = int(callback.data.split("_")[-1])
    cname, groups = await _course_groups(sid)
    kb = InlineKeyboardMarkup(row_width=1)
    for gid, gname, gsid, sname in groups:
        mark = "✅" if gsid == sid else ("↪️" if gsid else "▫️")
        extra = f" ({sname})" if gsid and gsid != sid else ""
        kb.add(InlineKeyboardButton(f"{mark} {gname}{extra}", callback_data=f"strm_gt_{sid}_{gid}"))
    kb.add(InlineKeyboardButton("⬅️ Orqaga", callback_data=f"strm_d_{sid}"))
    await callback.message.edit_text(
        f"👥 <b>{html.escape(cname)}</b> guruhlari\n\n✅ — shu oqimda (bosilsa ajraladi)\n"
        "▫️ — asosiy guruh (bosilsa oqimga o'tadi)\n↪️ — boshqa oqimda (bosilsa shu oqimga ko'chadi)\n\n"
        "⚠️ Guruhdagi talabalarning to'lovlari asosiy kurs yoki oqim bo'yicha qolgani uchun, "
        "ichida talabasi bor guruhni ko'chirishdan oldin tekshiring.",
        parse_mode="HTML", reply_markup=kb)
    await callback.answer()


@_db
def _toggle_group(stream_id, group_id):
    from base_app.models import Group
    g = Group.objects.get(id=group_id)
    g.stream_id = None if g.stream_id == stream_id else stream_id
    g.save(update_fields=['stream'])


@dp.callback_query_handler(lambda c: c.data.startswith("strm_gt_"), state="*")
async def stream_group_toggle(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    _, _, sid, gid = callback.data.split("_")
    await _toggle_group(int(sid), int(gid))
    callback.data = f"strm_gl_{sid}"
    await stream_groups(callback, state)


@dp.callback_query_handler(lambda c: c.data.startswith("strm_gnew_"), state="*")
async def stream_group_new(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.finish()
    await state.update_data(stream_id=int(callback.data.split("_")[-1]))
    await callback.message.answer("✏️ Yangi guruh nomi (unikal bo'lsin):\nBekor qilish: /cancel")
    await StreamState.group_name.set()
    await callback.answer()


@dp.message_handler(IsPrivate(), state=StreamState.group_name, user_id=ADMINS)
async def stream_group_name(message: types.Message, state: FSMContext):
    name = (message.text or "").strip()
    if not name or len(name) > 100:
        await message.answer("❌ Nom bo'sh yoki juda uzun:")
        return
    await state.update_data(group_name=name)
    await message.answer("🔢 Telegram guruh ID si (<code>-100...</code>). Botni guruhga admin qiling. "
                         "Hozircha ulamaslik uchun <code>-</code> yozing.", parse_mode="HTML")
    await StreamState.group_id.set()


@_db
def _create_group(stream_id, name, tg_id):
    from base_app.models import CourseStream, Group
    s = CourseStream.objects.get(id=stream_id)
    if Group.objects.filter(name=name).exists():
        return "Bunday nomli guruh bor."
    if tg_id and Group.objects.filter(telegram_group_id=tg_id).exists():
        return "Bu Telegram guruhi allaqachon ulangan."
    Group.objects.create(course_id=s.course_id, stream=s, name=name, telegram_group_id=tg_id or None,
                         max_students=1000)
    return None


@dp.message_handler(IsPrivate(), state=StreamState.group_id, user_id=ADMINS)
async def stream_group_id(message: types.Message, state: FSMContext):
    txt = (message.text or "").strip()
    tg_id = None
    if txt != "-":
        if not txt.lstrip("-").isdigit():
            await message.answer("❌ ID faqat raqamlardan iborat (<code>-100...</code>) yoki <code>-</code>:", parse_mode="HTML")
            return
        tg_id = txt
    data = await state.get_data()
    err = await _create_group(data['stream_id'], data['group_name'], tg_id)
    if err:
        await message.answer(f"❌ {err}")
        return
    await state.finish()
    await message.answer("✅ Guruh yaratildi va oqimga biriktirildi.")
    await _send_detail(message, data['stream_id'])


# ── kanallar ────────────────────────────────────────────────────────────────

@dp.callback_query_handler(lambda c: c.data.startswith("strm_ch_"), state="*")
async def stream_channel_start(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.finish()
    await state.update_data(stream_id=int(callback.data.split("_")[-1]))
    await callback.message.answer(
        "📢 Botni kanalga <b>admin</b> qiling, so'ng kanaldan xabarni shu yerga <b>forward</b> qiling "
        "yoki kanal ID sini (<code>-100...</code>) / <code>@username</code> ni yozing.\nBekor qilish: /cancel",
        parse_mode="HTML")
    await StreamState.channel.set()
    await callback.answer()


@_db
def _add_channel(stream_id, chat_id, link, title):
    from base_app.channels import add_channel
    from base_app.models import CourseStream
    s = CourseStream.objects.select_related('course').get(id=stream_id)
    try:
        add_channel(s.course, chat_id, link, title, stream=s)
    except ValueError as e:
        return str(e)
    return None


@dp.message_handler(IsPrivate(), state=StreamState.channel, user_id=ADMINS, content_types=types.ContentTypes.ANY)
async def stream_channel_finish(message: types.Message, state: FSMContext):
    from handlers.users.admin_handlers import _resolve_forwarded_channel
    result, error = await _resolve_forwarded_channel(message)
    if error:
        await message.answer(error)
        return
    chat_id, link, title = result
    data = await state.get_data()
    err = await _add_channel(data['stream_id'], chat_id, link, title)
    if err:
        await message.answer(f"❌ {err}")
        return
    await state.finish()
    await message.answer(f"✅ Kanal qo'shildi: <b>{html.escape(title or chat_id)}</b>", parse_mode="HTML")
    await _send_detail(message, data['stream_id'])


@_db
def _remove_channel(channel_id):
    from base_app.channels import remove_channel
    from base_app.models import CourseChannel
    ch = CourseChannel.objects.filter(id=channel_id).first()
    if not ch or not ch.stream_id:
        return None
    sid = ch.stream_id
    remove_channel(ch)
    return sid


@dp.callback_query_handler(lambda c: c.data.startswith("strm_chdel_"), state="*")
async def stream_channel_remove(callback: types.CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    sid = await _remove_channel(int(callback.data.split("_")[-1]))
    if sid is None:
        await callback.answer("Kanal topilmadi", show_alert=True)
        return
    await _send_detail(callback.message, sid, edit=True)
    await callback.answer("✅ Kanal olib tashlandi")
