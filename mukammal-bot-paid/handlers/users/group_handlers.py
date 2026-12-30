"""
Guruhlarni bot admin menyusi orqali boshqarish: ro'yxat, qo'shish, tahrirlash, o'chirish.
Har bir kursning ro'yxatdan o'tish strategiyasiga (registration_strategy) qarab
guruhdan so'raladigan maydonlar farq qiladi (score_min/max, max_students, target_role).
"""
from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from asgiref.sync import sync_to_async

from data.config import ADMINS
from loader import dp, bot
from states.group_state import AddGroupState, EditGroupState
from filters.is_private import IsPrivate
from filters.is_any_admin import IsAnyAdmin
from handlers.users.admin_handlers import REGISTRATION_STRATEGY_LABELS
from utils.permissions import is_any_admin, is_course_admin, is_course_admin_id
from utils.admin_courses import get_admin_course_ids

TARGET_ROLE_LABELS = {
    'student': "🎓 Talaba",
    'teacher': "🧑‍🏫 O'qituvchi",
}


async def _is_admin(user_id) -> bool:
    return await is_any_admin(user_id)


# ─── Guruh uchun kurs tanlash ──────────────────────────────────────────────

async def _render_course_list(target, telegram_id=None):
    from base_app.models import Course

    courses = await sync_to_async(list)(Course.objects.all().order_by('name'))
    if telegram_id is not None:
        course_ids = await get_admin_course_ids(telegram_id)
        if course_ids is not None:
            courses = [c for c in courses if c.id in course_ids]
    if not courses:
        keyboard = InlineKeyboardMarkup(row_width=1)
        keyboard.add(InlineKeyboardButton("➕ Yangi kurs yaratish", callback_data="goto_add_course"))
        await target.answer(
            "❌ Hozircha kurslar mavjud emas.\n\nAvval kurs yarating:",
            reply_markup=keyboard,
        )
        return

    keyboard = InlineKeyboardMarkup(row_width=1)
    for course in courses:
        label = course.name if course.is_active else f"🔴 {course.name} (nofaol)"
        keyboard.add(InlineKeyboardButton(label, callback_data=f"groupmgmt_course_{course.id}"))

    await target.answer("👥 Qaysi kursning guruhlarini boshqarmoqchisiz?", reply_markup=keyboard)


@dp.message_handler(IsPrivate(), IsAnyAdmin(), lambda msg: msg.text == "👥 Guruhlarni boshqarish")
async def manage_groups_start(message: types.Message, telegram_id=None):
    telegram_id = telegram_id if telegram_id is not None else message.from_user.id
    await _render_course_list(message, telegram_id)


# ─── Bitta kursning guruhlar ro'yxati ──────────────────────────────────────

async def _render_group_list(callback_message, course):
    from base_app.models import Group

    groups = await sync_to_async(list)(
        Group.objects.filter(course=course).order_by('id')
    )

    keyboard = InlineKeyboardMarkup(row_width=1)
    keyboard.add(InlineKeyboardButton("➕ Guruh qo'shish", callback_data=f"groupmgmt_add_{course.id}"))

    lines = [f"👥 <b>{course.name}</b> — guruhlar\n"]
    lines.append(f"Ro'yxatdan o'tish tartibi: {REGISTRATION_STRATEGY_LABELS[course.registration_strategy]}\n")

    if not groups:
        lines.append("Hozircha guruh yo'q.")
    else:
        for g in groups:
            count = await sync_to_async(g.enrolled_students.count)()
            link_mark = "🔗" if g.telegram_group_id else "❌ ulanmagan"
            keyboard.add(InlineKeyboardButton(f"{g.name} ({count} ta) {link_mark}", callback_data=f"groupmgmt_detail_{g.id}"))

    keyboard.add(InlineKeyboardButton("⬅️ Orqaga", callback_data="groupmgmt_backcourses"))

    await callback_message.answer("\n".join(lines), parse_mode="HTML", reply_markup=keyboard)


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_course_"), state="*")
async def group_course_selected(callback: types.CallbackQuery, state: FSMContext):
    course_id = int(callback.data.split("_")[-1])
    if not await is_course_admin_id(callback.from_user.id, course_id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return

    from base_app.models import Course

    course = await sync_to_async(Course.objects.get)(id=course_id)
    await callback.message.delete()
    await _render_group_list(callback.message, course)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data == "groupmgmt_backcourses", state="*")
async def group_back_to_courses(callback: types.CallbackQuery, state: FSMContext):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await callback.message.delete()
    await _render_course_list(callback.message, callback.from_user.id)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_back_"), state="*")
async def group_back_to_list(callback: types.CallbackQuery, state: FSMContext):
    course_id = int(callback.data.split("_")[-1])
    if not await is_course_admin_id(callback.from_user.id, course_id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return

    from base_app.models import Course

    course = await sync_to_async(Course.objects.get)(id=course_id)
    await callback.message.delete()
    await _render_group_list(callback.message, course)
    await callback.answer()


# ─── Guruh qo'shish ─────────────────────────────────────────────────────────

@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_add_"), state="*")
async def group_add_start(callback: types.CallbackQuery, state: FSMContext):
    course_id = int(callback.data.split("_")[-1])
    if not await is_course_admin_id(callback.from_user.id, course_id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return

    await state.update_data(course_id=course_id)
    await callback.message.edit_text(
        "➕ Yangi guruh\n\n📝 Guruh nomini yuboring:\n\n❌ Bekor qilish uchun /cancel"
    )
    await AddGroupState.waiting_for_name.set()
    await callback.answer()


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state=AddGroupState.waiting_for_name)
async def group_add_name(message: types.Message, state: FSMContext):
    name = message.text.strip()
    if not name:
        await message.answer("❌ Guruh nomi bo'sh bo'lishi mumkin emas. Qaytadan yuboring yoki /cancel")
        return

    from base_app.models import Group

    if await sync_to_async(Group.objects.filter(name=name).exists)():
        await message.answer("❌ Bu nomli guruh allaqachon mavjud. Boshqa nom kiriting yoki /cancel")
        return

    await state.update_data(name=name)

    keyboard = InlineKeyboardMarkup(row_width=1)
    keyboard.add(InlineKeyboardButton("⏭ Keyinroq ulayman", callback_data="groupmgmt_skiplink"))
    await message.answer(
        "🔗 Endi shu guruhni Telegram guruhiga ulaymiz.\n\n"
        "1️⃣ Botni o'sha Telegram guruhga admin qilib qo'shing\n"
        "2️⃣ Guruh ichida <code>/groupid</code> deb yozing — bot chat ID sini yuboradi\n"
        "3️⃣ Shu ID’ni (masalan <code>-1001234567890</code>) shu yerga yuboring\n\n"
        "Hozircha ulamasangiz ham bo'ladi — keyin guruh tafsilotidan ulashingiz mumkin.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    await AddGroupState.waiting_for_telegram_id.set()


@dp.callback_query_handler(lambda c: c.data == "groupmgmt_skiplink", state=AddGroupState.waiting_for_telegram_id)
async def group_add_skip_link(callback: types.CallbackQuery, state: FSMContext):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.update_data(telegram_group_id=None)
    await callback.answer()
    await _ask_strategy_fields(callback.message, state)


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state=AddGroupState.waiting_for_telegram_id)
async def group_add_telegram_id(message: types.Message, state: FSMContext):
    text = message.text.strip()
    if not (text.lstrip("-").isdigit()):
        await message.answer(
            "❌ Noto'g'ri format. Guruh ID raqam bo'lishi kerak (masalan -1001234567890).\n"
            "Qaytadan yuboring yoki ⏭ Keyinroq tugmasini bosing."
        )
        return
    await state.update_data(telegram_group_id=text)
    await _ask_strategy_fields(message, state)


async def _ask_strategy_fields(target, state: FSMContext):
    """Kurs strategiyasiga qarab keyingi qadamni so'raydi (score/capacity/role)."""
    from base_app.models import Course

    data = await state.get_data()
    course = await sync_to_async(Course.objects.get)(id=data["course_id"])

    if course.registration_strategy == 'score_range':
        await target.answer(
            "📊 Ball oralig'i — minimal ball (masalan <code>27</code>).\n"
            "Cheklov bo'lmasa <code>-</code> yuboring:",
            parse_mode="HTML",
        )
        await AddGroupState.waiting_for_score_min.set()
    elif course.registration_strategy == 'role':
        keyboard = InlineKeyboardMarkup(row_width=2)
        keyboard.add(
            InlineKeyboardButton(TARGET_ROLE_LABELS['student'], callback_data="groupmgmt_addrole_student"),
            InlineKeyboardButton(TARGET_ROLE_LABELS['teacher'], callback_data="groupmgmt_addrole_teacher"),
        )
        await target.answer("🎓 Bu guruh kimlar uchun?", reply_markup=keyboard)
        await AddGroupState.waiting_for_target_role.set()
    else:  # capacity
        await target.answer("🔢 Guruh sig'imi (nechta studentdan keyin to'lgan hisoblansin)? Masalan: <code>50</code>", parse_mode="HTML")
        await AddGroupState.waiting_for_max_students.set()


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state=AddGroupState.waiting_for_score_min)
async def group_add_score_min(message: types.Message, state: FSMContext):
    text = message.text.strip()
    if text == "-":
        await state.update_data(score_min=None)
    elif text.isdigit():
        await state.update_data(score_min=int(text))
    else:
        await message.answer("❌ Faqat raqam yoki <code>-</code> yuboring:", parse_mode="HTML")
        return

    await message.answer(
        "📊 Ball oralig'i — maksimal ball (masalan <code>35</code>).\n"
        "Cheklov bo'lmasa <code>-</code> yuboring:",
        parse_mode="HTML",
    )
    await AddGroupState.waiting_for_score_max.set()


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state=AddGroupState.waiting_for_score_max)
async def group_add_score_max(message: types.Message, state: FSMContext):
    text = message.text.strip()
    if text == "-":
        await state.update_data(score_max=None)
    elif text.isdigit():
        await state.update_data(score_max=int(text))
    else:
        await message.answer("❌ Faqat raqam yoki <code>-</code> yuboring:", parse_mode="HTML")
        return

    await _create_group_from_state(message, state)


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_addrole_"), state=AddGroupState.waiting_for_target_role)
async def group_add_role(callback: types.CallbackQuery, state: FSMContext):
    if not await _is_admin(callback.from_user.id):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    role = callback.data[len("groupmgmt_addrole_"):]
    await state.update_data(target_role=role)
    await callback.message.edit_text(f"✅ {TARGET_ROLE_LABELS[role]}")
    await callback.answer()
    await callback.message.answer("🔢 Guruh sig'imi (nechta studentdan keyin to'lgan hisoblansin)? Masalan: <code>50</code>", parse_mode="HTML")
    await AddGroupState.waiting_for_max_students.set()


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state=AddGroupState.waiting_for_max_students)
async def group_add_max_students(message: types.Message, state: FSMContext):
    text = message.text.strip()
    if not text.isdigit() or int(text) <= 0:
        await message.answer("❌ Musbat raqam kiriting:")
        return
    await state.update_data(max_students=int(text))
    await _create_group_from_state(message, state)


async def _create_group_from_state(target, state: FSMContext):
    from base_app.models import Group, Course

    data = await state.get_data()
    course = await sync_to_async(Course.objects.get)(id=data["course_id"])

    group = await sync_to_async(Group.objects.create)(
        course=course,
        name=data["name"],
        telegram_group_id=data.get("telegram_group_id"),
        score_min=data.get("score_min"),
        score_max=data.get("score_max"),
        max_students=data.get("max_students") or 30,
        target_role=data.get("target_role"),
    )

    link_status = "🔗 Telegram guruhiga ulandi" if group.telegram_group_id else "❌ Telegram guruhiga hali ulanmagan"
    await target.answer(
        f"✅ Guruh yaratildi!\n\n"
        f"👥 Nomi: {group.name}\n"
        f"📚 Kurs: {course.name}\n"
        f"{link_status}\n\n"
        f"👥 Guruhlarni boshqarish orqali keyinroq ham tahrirlashingiz mumkin.",
    )
    await state.finish()


# ─── Guruh tafsiloti / tahrirlash ──────────────────────────────────────────

async def _render_group_detail(target, group):
    course = await sync_to_async(lambda: group.course)()
    count = await sync_to_async(group.enrolled_students.count)()

    lines = [
        f"👥 <b>{group.name}</b>\n",
        f"📚 Kurs: {course.name}",
        f"👤 Studentlar: {count} ta",
        f"🔗 Telegram ID: {group.telegram_group_id or '— ulanmagan'}",
    ]

    keyboard = InlineKeyboardMarkup(row_width=1)
    if course.registration_strategy == 'score_range':
        lines.append(f"📊 Ball oralig'i: {group.score_min if group.score_min is not None else '—'} – {group.score_max if group.score_max is not None else '—'}")
        keyboard.add(InlineKeyboardButton("📊 Ball oralig'ini o'zgartirish", callback_data=f"groupmgmt_editscore_{group.id}"))
    elif course.registration_strategy == 'role':
        role_label = TARGET_ROLE_LABELS.get(group.target_role, "— belgilanmagan")
        lines.append(f"🎓 Rol: {role_label}")
        lines.append(f"🔢 Sig'im: {group.max_students}")
        keyboard.add(InlineKeyboardButton("🎓 Rolni o'zgartirish", callback_data=f"groupmgmt_editrole_{group.id}"))
        keyboard.add(InlineKeyboardButton("🔢 Sig'imni o'zgartirish", callback_data=f"groupmgmt_editmax_{group.id}"))
    else:
        lines.append(f"🔢 Sig'im: {group.max_students}")
        keyboard.add(InlineKeyboardButton("🔢 Sig'imni o'zgartirish", callback_data=f"groupmgmt_editmax_{group.id}"))

    keyboard.add(
        InlineKeyboardButton("✏️ Nomini o'zgartirish", callback_data=f"groupmgmt_rename_{group.id}"),
        InlineKeyboardButton("🔗 Telegram guruhini ulash/o'zgartirish", callback_data=f"groupmgmt_link_{group.id}"),
        InlineKeyboardButton("🗑 O'chirish", callback_data=f"groupmgmt_delconfirm_{group.id}"),
        InlineKeyboardButton("⬅️ Orqaga", callback_data=f"groupmgmt_back_{course.id}"),
    )

    await target.answer("\n".join(lines), parse_mode="HTML", reply_markup=keyboard)


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_detail_"), state="*")
async def group_detail(callback: types.CallbackQuery, state: FSMContext):
    from base_app.models import Group

    group_id = int(callback.data.split("_")[-1])
    group = await sync_to_async(Group.objects.select_related('course').get)(id=group_id)

    if not is_course_admin(callback.from_user.id, group.course):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return

    await callback.message.delete()
    await _render_group_detail(callback.message, group)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_rename_"), state="*")
async def group_rename_start(callback: types.CallbackQuery, state: FSMContext):
    from base_app.models import Group

    group_id = int(callback.data.split("_")[-1])
    group = await sync_to_async(Group.objects.select_related('course').get)(id=group_id)
    if not is_course_admin(callback.from_user.id, group.course):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.update_data(edit_group_id=group_id)
    await callback.message.answer("✏️ Guruhning yangi nomini yuboring:\n\n❌ Bekor qilish uchun /cancel")
    await EditGroupState.waiting_for_new_name.set()
    await callback.answer()


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state=EditGroupState.waiting_for_new_name)
async def group_rename_finish(message: types.Message, state: FSMContext):
    new_name = message.text.strip()
    if not new_name:
        await message.answer("❌ Guruh nomi bo'sh bo'lishi mumkin emas. Qaytadan yuboring yoki /cancel")
        return

    from base_app.models import Group

    data = await state.get_data()
    group_id = data["edit_group_id"]

    if await sync_to_async(Group.objects.filter(name=new_name).exclude(id=group_id).exists)():
        await message.answer("❌ Bu nomli guruh allaqachon mavjud. Boshqa nom kiriting yoki /cancel")
        return

    group = await sync_to_async(Group.objects.select_related('course').get)(id=group_id)
    old_name = group.name
    group.name = new_name
    await sync_to_async(group.save)()

    await state.finish()
    await message.answer(f"✅ Guruh nomi o'zgartirildi: {old_name} → {new_name}")
    await _render_group_detail(message, group)


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_link_"), state="*")
async def group_link_start(callback: types.CallbackQuery, state: FSMContext):
    from base_app.models import Group

    group_id = int(callback.data.split("_")[-1])
    group = await sync_to_async(Group.objects.select_related('course').get)(id=group_id)
    if not is_course_admin(callback.from_user.id, group.course):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.update_data(edit_group_id=group_id)
    await callback.message.answer(
        "🔗 Telegram guruh ID sini yuboring.\n\n"
        "1️⃣ Botni o'sha guruhga admin qilib qo'shing\n"
        "2️⃣ Guruh ichida <code>/groupid</code> deb yozing\n"
        "3️⃣ Bot yuborgan ID’ni shu yerga yuboring (masalan <code>-1001234567890</code>)\n\n"
        "❌ Bekor qilish uchun /cancel",
        parse_mode="HTML",
    )
    await EditGroupState.waiting_for_new_telegram_id.set()
    await callback.answer()


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state=EditGroupState.waiting_for_new_telegram_id)
async def group_link_finish(message: types.Message, state: FSMContext):
    text = message.text.strip()
    if not text.lstrip("-").isdigit():
        await message.answer("❌ Noto'g'ri format. Guruh ID raqam bo'lishi kerak. Qaytadan yuboring yoki /cancel")
        return

    from base_app.models import Group

    data = await state.get_data()
    group = await sync_to_async(Group.objects.select_related('course').get)(id=data["edit_group_id"])
    group.telegram_group_id = text
    await sync_to_async(group.save)()

    await state.finish()
    await message.answer(f"✅ <b>{group.name}</b> Telegram guruhiga ulandi.", parse_mode="HTML")
    await _render_group_detail(message, group)


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_editmax_"), state="*")
async def group_edit_max_start(callback: types.CallbackQuery, state: FSMContext):
    from base_app.models import Group

    group_id = int(callback.data.split("_")[-1])
    group = await sync_to_async(Group.objects.select_related('course').get)(id=group_id)
    if not is_course_admin(callback.from_user.id, group.course):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.update_data(edit_group_id=group_id)
    await callback.message.answer("🔢 Yangi sig'imni yuboring (musbat raqam):\n\n❌ Bekor qilish uchun /cancel")
    await EditGroupState.waiting_for_new_max_students.set()
    await callback.answer()


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state=EditGroupState.waiting_for_new_max_students)
async def group_edit_max_finish(message: types.Message, state: FSMContext):
    text = message.text.strip()
    if not text.isdigit() or int(text) <= 0:
        await message.answer("❌ Musbat raqam kiriting:")
        return

    from base_app.models import Group

    data = await state.get_data()
    group = await sync_to_async(Group.objects.select_related('course').get)(id=data["edit_group_id"])
    group.max_students = int(text)
    group.is_full = False
    await sync_to_async(group.save)()

    await state.finish()
    await message.answer(f"✅ Sig'im yangilandi: {group.max_students}")
    await _render_group_detail(message, group)


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_editscore_"), state="*")
async def group_edit_score_start(callback: types.CallbackQuery, state: FSMContext):
    from base_app.models import Group

    group_id = int(callback.data.split("_")[-1])
    group = await sync_to_async(Group.objects.select_related('course').get)(id=group_id)
    if not is_course_admin(callback.from_user.id, group.course):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    await state.update_data(edit_group_id=group_id)
    await callback.message.answer(
        "📊 Yangi minimal ball (cheklov bo'lmasa <code>-</code>):",
        parse_mode="HTML",
    )
    await EditGroupState.waiting_for_new_score_min.set()
    await callback.answer()


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state=EditGroupState.waiting_for_new_score_min)
async def group_edit_score_min_finish(message: types.Message, state: FSMContext):
    text = message.text.strip()
    if text == "-":
        await state.update_data(new_score_min=None)
    elif text.isdigit():
        await state.update_data(new_score_min=int(text))
    else:
        await message.answer("❌ Faqat raqam yoki <code>-</code> yuboring:", parse_mode="HTML")
        return

    await message.answer("📊 Yangi maksimal ball (cheklov bo'lmasa <code>-</code>):", parse_mode="HTML")
    await EditGroupState.waiting_for_new_score_max.set()


@dp.message_handler(IsPrivate(), IsAnyAdmin(), state=EditGroupState.waiting_for_new_score_max)
async def group_edit_score_max_finish(message: types.Message, state: FSMContext):
    text = message.text.strip()
    if text == "-":
        score_max = None
    elif text.isdigit():
        score_max = int(text)
    else:
        await message.answer("❌ Faqat raqam yoki <code>-</code> yuboring:", parse_mode="HTML")
        return

    from base_app.models import Group

    data = await state.get_data()
    group = await sync_to_async(Group.objects.select_related('course').get)(id=data["edit_group_id"])
    group.score_min = data.get("new_score_min")
    group.score_max = score_max
    await sync_to_async(group.save)()

    await state.finish()
    await message.answer(f"✅ Ball oralig'i yangilandi: {group.score_min if group.score_min is not None else '—'} – {group.score_max if group.score_max is not None else '—'}")
    await _render_group_detail(message, group)


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_editrole_"), state="*")
async def group_edit_role_start(callback: types.CallbackQuery, state: FSMContext):
    from base_app.models import Group

    group_id = int(callback.data.split("_")[-1])
    group = await sync_to_async(Group.objects.select_related('course').get)(id=group_id)
    if not is_course_admin(callback.from_user.id, group.course):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    keyboard = InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        InlineKeyboardButton(TARGET_ROLE_LABELS['student'], callback_data=f"groupmgmt_setrole_{group_id}:student"),
        InlineKeyboardButton(TARGET_ROLE_LABELS['teacher'], callback_data=f"groupmgmt_setrole_{group_id}:teacher"),
    )
    await callback.message.edit_text("🎓 Bu guruh kimlar uchun?", reply_markup=keyboard)
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_setrole_"), state="*")
async def group_edit_role_finish(callback: types.CallbackQuery, state: FSMContext):
    from base_app.models import Group

    payload = callback.data[len("groupmgmt_setrole_"):]
    group_id_str, role = payload.split(":", 1)
    group = await sync_to_async(Group.objects.select_related('course').get)(id=int(group_id_str))
    if not is_course_admin(callback.from_user.id, group.course):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    group.target_role = role
    await sync_to_async(group.save)()

    await callback.answer(f"✅ Rol o'zgartirildi: {TARGET_ROLE_LABELS[role]}")
    await _render_group_detail(callback.message, group)


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_delconfirm_"), state="*")
async def group_delete_confirm(callback: types.CallbackQuery, state: FSMContext):
    from base_app.models import Group

    group_id = int(callback.data.split("_")[-1])
    group = await sync_to_async(Group.objects.select_related('course').get)(id=group_id)
    if not is_course_admin(callback.from_user.id, group.course):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    count = await sync_to_async(group.enrolled_students.count)()

    keyboard = InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        InlineKeyboardButton("✅ Ha, o'chirish", callback_data=f"groupmgmt_delyes_{group_id}"),
        InlineKeyboardButton("❌ Yo'q", callback_data=f"groupmgmt_detail_{group_id}"),
    )
    warn = f"\n\n⚠️ Bu guruhda hozir {count} ta student bor — ular guruhsiz qoladi!" if count else ""
    await callback.message.edit_text(
        f"⚠️ Rostdan ham <b>{group.name}</b> guruhini o'chirmoqchimisiz?{warn}\n\n"
        f"Bu amalni ortga qaytarib bo'lmaydi.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("groupmgmt_delyes_"), state="*")
async def group_delete_execute(callback: types.CallbackQuery, state: FSMContext):
    from base_app.models import Group

    group_id = int(callback.data.split("_")[-1])
    group = await sync_to_async(Group.objects.select_related('course').get)(id=group_id)
    if not is_course_admin(callback.from_user.id, group.course):
        await callback.answer("❌ Sizda bu huquq yo'q.", show_alert=True)
        return
    group_name = group.name

    await sync_to_async(group.delete)()

    await callback.message.edit_text(f"✅ <b>{group_name}</b> guruhi o'chirildi.", parse_mode="HTML")
    await callback.answer()


# ─── /groupid — guruh ichida chat ID’ni bilish uchun ───────────────────────

@dp.message_handler(commands=["groupid"])
async def group_id_command(message: types.Message):
    if message.chat.type not in ("group", "supergroup"):
        return
    await message.answer(f"🆔 Bu guruhning chat ID’si:\n<code>{message.chat.id}</code>", parse_mode="HTML")


# ─── Guruhga (link orqali) qo'shilganda avtomatik biriktirish ──────────────
# Ro'yxatdan o'tgan student botning istalgan guruhiga Telegram orqali (link bilan)
# qo'shilsa, lekin bu hali Student.groups'da bo'lmasa — avtomatik biriktiriladi.
# Aks holda o'sha guruhning kursi uchun vazifa/mavzular ko'rinmay qoladi.

async def _delete_service_message(message: types.Message):
    """«X guruhga qo'shildi / chiqdi» xizmat xabarini o'chiradi (botda 'Xabarlarni o'chirish' huquqi kerak;
    huquq yo'q bo'lsa jimgina o'tkazib yuboriladi)."""
    try:
        await message.delete()
    except Exception as e:
        print(f"⚠️ Xizmat xabarini o'chirib bo'lmadi (chat {message.chat.id}): {e}")


@dp.message_handler(content_types=types.ContentTypes.LEFT_CHAT_MEMBER)
async def delete_left_member_message(message: types.Message):
    if message.chat.type in ("group", "supergroup"):
        await _delete_service_message(message)


@dp.message_handler(content_types=types.ContentTypes.NEW_CHAT_MEMBERS)
async def sync_new_group_member(message: types.Message):
    if message.chat.type not in ("group", "supergroup"):
        return

    await _delete_service_message(message)

    from base_app.models import Group, Student, CourseMembership

    @sync_to_async
    def _link_group(telegram_group_id, telegram_id):
        try:
            group = Group.objects.select_related('course').get(telegram_group_id=str(telegram_group_id))
        except Group.DoesNotExist:
            return None
        try:
            student = Student.objects.get(telegram_id=str(telegram_id))
        except Student.DoesNotExist:
            return None

        if group.course:
            from django.utils import timezone
            membership, _ = CourseMembership.objects.get_or_create(student=student, course=group.course)
            membership.group_joined_at = timezone.now()
            membership.group_left_at = None
            membership.save(update_fields=['group_joined_at', 'group_left_at', 'updated_at'])

        if student.groups.filter(id=group.id).exists():
            return None
        student.groups.add(group)
        return group.name

    for member in message.new_chat_members:
        if member.is_bot:
            continue
        try:
            linked_group_name = await _link_group(message.chat.id, member.id)
        except Exception as e:
            print(f"❌ Guruhga avtomatik biriktirishda xatolik: {e}")
            continue
        if linked_group_name:
            print(f"✅ {member.full_name} ({member.id}) avtomatik '{linked_group_name}' guruhiga biriktirildi")


# ─── Bot guruh/kanalga qo'shilganda yoki huquqi o'zgarganda superadminlarga xabar ───────

@dp.my_chat_member_handler()
async def notify_bot_chat_status(update: types.ChatMemberUpdated):
    import html
    from data.config import ADMINS
    from utils.safe_send_message import safe_send_message

    chat = update.chat
    if chat.type not in ("group", "supergroup", "channel"):
        return
    new = update.new_chat_member
    kind = {"group": "Guruh", "supergroup": "Guruh", "channel": "Kanal"}[chat.type]
    status = new.status
    print(f"ℹ️ my_chat_member: {kind} '{chat.title}' ({chat.id}) — bot holati: {status}")

    def yn(v):
        return "✅" if v else "❌"

    if status == "administrator":
        lines = [
            f"🤖 Bot <b>admin</b> qilindi/yangilandi\n",
            f"{'📢' if chat.type == 'channel' else '👥'} {kind}: <b>{html.escape(chat.title or '')}</b>",
            f"🆔 ID: <code>{chat.id}</code>",
        ]
        if chat.username:
            lines.append(f"🔗 @{chat.username}")
        lines.append(f"\n{yn(getattr(new, 'can_delete_messages', False))} Xabarlarni o'chirish")
        lines.append(f"{yn(getattr(new, 'can_invite_users', False))} Foydalanuvchilarni taklif qilish")
        lines.append(f"{yn(getattr(new, 'can_restrict_members', False))} A'zolarni cheklash/chiqarish")
        if chat.type == "channel":
            lines.append(f"{yn(getattr(new, 'can_post_messages', False))} Xabar yuborish")
    elif status in ("member", "restricted"):
        lines = [f"🤖 Bot {kind.lower()}ga qo'shildi (admin emas)\n",
                 f"<b>{html.escape(chat.title or '')}</b>", f"🆔 ID: <code>{chat.id}</code>"]
    elif status in ("left", "kicked"):
        lines = [f"🤖 Bot {kind.lower()}dan chiqarildi\n",
                 f"<b>{html.escape(chat.title or '')}</b>", f"🆔 ID: <code>{chat.id}</code>"]
    else:
        return

    text = "\n".join(lines)
    for admin_id in ADMINS:
        try:
            await safe_send_message(admin_id, text, parse_mode="HTML")
        except Exception as e:
            print(f"⚠️ my_chat_member xabarini {admin_id} ga yuborib bo'lmadi: {e}")


# ─── Guruh/kanal a'zoligini kuzatish (CourseMembership) ────────────────────
# Call-center kim guruhga/kanalga kirgan-kirmaganini ko'rishi, va to'lov
# muddati tugaganda "chiqarilgan" holatini aniqlash uchun. Kanallar
# new_chat_members xabarini yubormaydi — shu sabab chat_member update turi
# kerak (app.py'da ALLOWED_UPDATES ga qo'shilgan).

_multi_warned = {}  # (telegram_id, kurs, tur) -> oxirgi ogohlantirish vaqti (monotonic): takrorlamaslik
MULTI_WARN_COOLDOWN = 6 * 3600


def _multi_sync(kind, student_id, course_id, joined_pk):
    """Talaba AYNI kursning guruhlari (kind='group') yoki kanallari (kind='channel') dan nechtasida
    ekanini jonli tekshiradi; 2+ bo'lsa nomlarini qaytaradi. Turli kurslarda bittadan bo'lishi normal."""
    from django.db import close_old_connections
    close_old_connections()
    from base_app.bot_utils import get_chat_member_status
    from base_app.models import CourseChannel, Group, Student
    from base_app.membership import _INSIDE
    s = Student.objects.get(id=student_id)
    if kind == 'group':
        ids = set(s.groups.filter(course_id=course_id).values_list('id', flat=True)) | {joined_pk}
        chats = [(g.name, g.telegram_group_id) for g in Group.objects.filter(id__in=ids)
                 if g.telegram_group_id]
    else:
        chats = [(c.title or c.telegram_id, c.telegram_id) for c in CourseChannel.objects.filter(course_id=course_id)]
    if len(chats) < 2:
        return []
    inside = [name for name, cid in chats if get_chat_member_status(cid, s.telegram_id) in _INSIDE]
    if len(inside) < 2:
        return []
    from base_app.support import notify_staff, responsible_operators
    import html as _h
    label = "guruhda" if kind == 'group' else "kanalda"
    notify_staff(
        responsible_operators(s),
        f"⚠️ <b>Bir kursning bir nechta {label}</b>\n👤 {_h.escape(s.full_name)}\n"
        + ", ".join(_h.escape(n) for n in inside),
        f"/talabalar/{s.id}/", "👤 Talabani ochish")
    return inside


async def _warn_if_multiple(kind, student_id, course_id, chat_pk, telegram_id):
    import asyncio
    import html as _h
    import time as _t
    names = await asyncio.to_thread(_multi_sync, kind, student_id, course_id, chat_pk)
    if not names:
        return
    key = (telegram_id, course_id, kind)
    now = _t.monotonic()
    if now - _multi_warned.get(key, -MULTI_WARN_COOLDOWN) < MULTI_WARN_COOLDOWN:
        return
    _multi_warned[key] = now
    what, plural = ("guruhda", "guruhlardan") if kind == 'group' else ("kanalda", "kanallardan")
    try:
        await bot.send_message(
            int(telegram_id),
            f"⚠️ <b>Siz bir kursning bir nechta {what} turibsiz:</b> " + ", ".join(_h.escape(n) for n in names)
            + f"\n\nFaqat <b>bitta</b> {what} bo'lishingiz kerak. Iltimos, <b>ortiqcha {plural} chiqing</b>. "
            "Qaysi birida qolishni bilmasangiz, operator bilan bog'laning.",
            parse_mode="HTML",
        )
    except Exception as e:
        print(f"⚠️ Ko'p {what} ogohlantirishi yuborilmadi ({telegram_id}): {e}")


@dp.chat_member_handler()
async def track_chat_membership(update: types.ChatMemberUpdated):
    if update.new_chat_member.user.is_bot:
        return

    from base_app.models import Group, Course, CourseMembership, Student

    chat_id = str(update.chat.id)
    telegram_id = str(update.new_chat_member.user.id)
    is_member = update.new_chat_member.status in ("member", "administrator", "creator", "restricted")

    @sync_to_async
    def _update():
        from django.utils import timezone

        try:
            student = Student.objects.get(telegram_id=telegram_id)
        except Student.DoesNotExist:
            return
        now = timezone.now()

        group = Group.objects.filter(telegram_group_id=chat_id).select_related('course').first()
        if group and group.course:
            membership, _ = CourseMembership.objects.get_or_create(student=student, course=group.course)
            if is_member:
                membership.group_joined_at = now
                membership.group_left_at = None
            else:
                membership.group_left_at = now
            membership.save(update_fields=['group_joined_at', 'group_left_at', 'updated_at'])
            if is_member and group.course.support_enabled:
                return ('group', student.id, group.course_id, group.id)
            return

        from base_app.models import CourseChannel
        from base_app.channels import set_channel_member
        channel = CourseChannel.objects.filter(telegram_id=chat_id).select_related('course').first()
        if channel:
            set_channel_member(student, channel, is_member)
            if is_member and channel.course.support_enabled:
                return ('channel', student.id, channel.course_id, channel.id)

    try:
        joined = await _update()
        if joined:
            await _warn_if_multiple(*joined, telegram_id)
    except Exception as e:
        print(f"❌ CourseMembership yangilashda xatolik: {e}")
