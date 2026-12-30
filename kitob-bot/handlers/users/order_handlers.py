import os
import re
import sys
from urllib.parse import quote

import django
from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters import Text
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    ReplyKeyboardMarkup,
    KeyboardButton,
)

sys.path.insert(0, '/var/www/vazifa_bot')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from asgiref.sync import sync_to_async

from book_shop.models import Region, District, Book, BookSample, Order, OrderChangeLog, CheckoutNotice
from book_shop.payme import build_checkout_url as _payme_checkout_url

from loader import dp, bot
from states.order_state import OrderState
from filters.is_private import IsPrivate
from keyboards.inline.order_keyboards import (
    region_keyboard, district_keyboard, book_pick_keyboard, payment_keyboard,
    profile_keyboard,
)
from keyboards.default.main_keyboard import main_keyboard, PROFILE_BUTTON_TEXT

ADMIN_CONTACT = "@A_Fayziev"
SITE_BASE_URL = "https://vazifa.matematikapro.uz"

_bot_username_cache = None


async def _get_return_url() -> str:
    global _bot_username_cache
    if _bot_username_cache is None:
        me = await bot.get_me()
        _bot_username_cache = me.username
    return f"https://t.me/{_bot_username_cache}"


# SINOV: checkout.paycom.uz'ga to'g'ridan-to'g'ri (wrapper-sahifasiz) yo'naltirish —
# Click kabi ilova/ichki-brauzerda to'g'ridan-to'g'ri ochilishini tekshirish uchun.
# Agar eski "bo'sh ekran" muammosi qaytsa, buni False qilib qo'yish yetarli.
PAYME_DIRECT_CHECKOUT = True


def _pay_url(order: Order, return_url: str) -> str:
    """
    checkout.paycom.uz o'rniga bizning domenimizga yo'naltiruvchi havola qaytaradi —
    shunda Telegramdan bosilganda Payme ilovasi (App Link) o'rniga to'g'ridan-to'g'ri
    brauzer ochiladi (ilova ba'zan bo'sh ekran ko'rsatib qolayotgani sabab qo'shildi).
    """
    if PAYME_DIRECT_CHECKOUT:
        return _payme_checkout_url(order, return_url=return_url)
    return f"{SITE_BASE_URL}/kitob/pay/{order.id}/?return={quote(return_url, safe='')}"


def _click_pay_url(order: Order, return_url: str) -> str:
    """Click checkout havolasiga bizning domenimiz orqali yo'naltiradi (_pay_url bilan bir xil sabab)."""
    return f"{SITE_BASE_URL}/kitob/pay-click/{order.id}/?return={quote(return_url, safe='')}"

EDIT_FIELD_LABELS = {
    'first_name': "Ism",
    'last_name': "Familya",
    'phone': "Telefon",
    'phone2': "Zahira telefon",
    'region': "Viloyat",
    'district': "Tuman",
}


def _is_valid_phone(phone: str) -> bool:
    return bool(re.match(r"^\+?998\d{9}$", phone.replace(" ", "").replace("-", "")))


def _phone_keyboard() -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    kb.add(KeyboardButton(text="📱 Raqamni yuborish", request_contact=True))
    return kb


# ---------------------------------------------------------------------------
# DB yordamchilari
# ---------------------------------------------------------------------------

@sync_to_async
def _create_order(telegram_id: str) -> Order:
    return Order.objects.create(telegram_id=str(telegram_id))


@sync_to_async
def _get_order(order_id: int) -> Order:
    return Order.objects.select_related('region', 'district', 'book').get(id=order_id)


@sync_to_async
def _save_order(order: Order, fields):
    order.save(update_fields=fields + ['updated_at'])


@sync_to_async
def _list_regions():
    return list(Region.objects.all())


@sync_to_async
def _list_districts(region_id):
    return list(District.objects.filter(region_id=region_id))


@sync_to_async
def _get_region(region_id):
    return Region.objects.get(id=region_id)


@sync_to_async
def _get_district(district_id):
    return District.objects.select_related('region').get(id=district_id)


@sync_to_async
def _list_books():
    return list(Book.objects.filter(is_active=True))


async def _send_book_list(chat_id: int, books, state: FSMContext = None):
    """Har bir kitobni (rasm bo'lsa — rasm bilan) alohida xabar qilib, tanlash tugmasi bilan yuboradi.

    Har bir kitob xabarining message_id'si state'ga saqlanadi — shu orqali biror
    kitob tanlanganda qolgan (eski) kitoblarning tugmalari o'chiriladi, aks holda
    foydalanuvchi keyinroq eski tugmani bossa hech narsa bo'lmay qolar edi.
    """
    await bot.send_message(chat_id, "📚 <b>Qaysi kitobni sotib olmoqchisiz?</b>", parse_mode="HTML", reply_markup=main_keyboard())
    message_ids = []
    book_qty = {}
    for b in books:
        qty = 1
        kb = book_pick_keyboard(b, qty)
        caption = _book_caption(b, qty)
        if b.image and os.path.exists(b.image.path):
            msg = await bot.send_photo(chat_id, InputFile(b.image.path), caption=caption, parse_mode="HTML", reply_markup=kb)
        else:
            msg = await bot.send_message(chat_id, caption, parse_mode="HTML", reply_markup=kb)
        message_ids.append(msg.message_id)
        book_qty[b.id] = qty
    if state is not None:
        await state.update_data(book_list_msg_ids=message_ids, book_qty=book_qty)


MAX_BOOK_QTY = 20


def _book_caption(book: Book, qty: int = 1) -> str:
    total = book.price * qty
    return f"<b>{book.title}</b>\n{book.price:,} so'm x {qty} dona = <b>{total:,} so'm</b>"


@dp.callback_query_handler(lambda c: c.data == "qty:noop", state='*')
async def step_qty_noop(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("qty:") and c.data != "qty:noop", state='*')
async def step_qty_change(callback: types.CallbackQuery, state: FSMContext):
    _, book_id_str, direction = callback.data.split(":")
    book_id = int(book_id_str)

    data = await state.get_data()
    book_qty = dict(data.get('book_qty') or {})
    qty = book_qty.get(book_id, 1)
    qty = min(qty + 1, MAX_BOOK_QTY) if direction == 'inc' else max(qty - 1, 1)
    book_qty[book_id] = qty
    await state.update_data(book_qty=book_qty)

    book = await _get_book(book_id)
    kb = book_pick_keyboard(book, qty)
    caption = _book_caption(book, qty)
    try:
        if callback.message.photo:
            await callback.message.edit_caption(caption, parse_mode="HTML", reply_markup=kb)
        else:
            await callback.message.edit_text(caption, parse_mode="HTML", reply_markup=kb)
    except Exception:
        pass
    await callback.answer()


async def _mark_book_message_selected(message: types.Message, book: Book, qty: int):
    """Tanlangan kitob xabarini "✅ Kitob: ..." matniga o'zgartiradi.

    Kitob rasmli bo'lsa xabar send_photo (caption) orqali yuborilgan bo'ladi —
    bunday xabarda edit_text ishlamaydi ("There is no text in the message to
    edit"), edit_caption kerak. Aynan shu farq sabab rasmli kitob tanlanganda
    handler shu yerda exception bilan to'xtab qolar, natijada demo pdf ham,
    tasdiqlash ekrani ham chiqmas edi.
    """
    text = f"✅ Kitob: <b>{book.title}</b> — {qty} dona"
    if message.photo:
        await message.edit_caption(text, parse_mode="HTML")
    else:
        await message.edit_text(text, parse_mode="HTML")


async def _clear_book_list_keyboards(chat_id: int, state: FSMContext, keep_message_id: int = None):
    """Kitoblar ro'yxatidagi (tanlangandan boshqa) barcha xabarlarning tugmalarini olib tashlaydi."""
    data = await state.get_data()
    for mid in data.get('book_list_msg_ids') or []:
        if mid == keep_message_id:
            continue
        try:
            await bot.edit_message_reply_markup(chat_id, mid, reply_markup=None)
        except Exception:
            pass


@sync_to_async
def _get_book(book_id):
    return Book.objects.get(id=book_id)


@sync_to_async
def _list_samples(book_id):
    return list(BookSample.objects.filter(book_id=book_id))


@sync_to_async
def _get_checkout_notice() -> str:
    return CheckoutNotice.get_active_message()


@sync_to_async
def _log_change(order, field_name, old_value, new_value):
    OrderChangeLog.objects.create(
        order=order, field_name=field_name,
        old_value=str(old_value or ''), new_value=str(new_value or ''),
    )


async def _get_order_from_state(state: FSMContext) -> Order:
    data = await state.get_data()
    return await _get_order(data['order_id'])


@sync_to_async
def _get_resumable_order(telegram_id: str):
    """Faqat hali TO'LIQ to'ldirilmagan ('draft') buyurtmani qaytaradi — shu bosqichdan
    davom ettirish uchun. 'confirmed'/'payment_pending' (kitob tanlangan, to'lov kutilayotgan)
    buyurtmalar endi bu yerga kirmaydi: aks holda /start bosilganda mijoz to'lovga
    "majburlab" qaytarib yuborilar edi. Bunday holatlarda mijoz ma'lumotlari
    _get_last_known_order orqali topiladi va u shunchaki kitoblar ro'yxatiga
    yo'naltiriladi (avvalgi to'lanmagan buyurtma bazada saqlanib qoladi, xohlasa
    o'sha eski to'lov havolasidan ham foydalanishi mumkin)."""
    return (
        Order.objects
        .select_related('region', 'district', 'book')
        .filter(telegram_id=str(telegram_id), status='draft')
        .order_by('-created_at')
        .first()
    )


@sync_to_async
def _get_last_known_order(telegram_id: str):
    """Kontakt ma'lumotlari (viloyat/tuman/ism/familya/telefon) to'liq bo'lgan eng
    so'nggi buyurtmani qaytaradi — status'idan qat'i nazar (to'langan bo'lsa ham).
    Qaytgan mijoz /start bosganda shu ma'lumotlarni qayta so'ramaslik uchun ishlatiladi.
    """
    return (
        Order.objects
        .select_related('region', 'district')
        .filter(telegram_id=str(telegram_id), region__isnull=False, district__isnull=False)
        .exclude(first_name='').exclude(last_name='').exclude(phone='').exclude(phone2='')
        .order_by('-created_at')
        .first()
    )


# ---------------------------------------------------------------------------
# /start
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), commands=['start'], state='*')
async def cmd_start(message: types.Message, state: FSMContext):
    await state.finish()

    existing = await _get_resumable_order(message.from_user.id)
    if existing:
        await state.update_data(order_id=existing.id)
        await _resume_order(message, state, existing)
        return

    known = await _get_last_known_order(message.from_user.id)
    if known:
        new_order = await _create_order_copy(known)
        await state.update_data(order_id=new_order.id)

        books = await _list_books()
        if not books:
            await message.answer(f"⚠️ Hozircha kitoblar mavjud emas.\n📞 {ADMIN_CONTACT}")
            await state.finish()
            return

        await _send_book_list(message.chat.id, books, state)
        await OrderState.book.set()
        return

    order = await _create_order(message.from_user.id)
    await state.update_data(order_id=order.id)

    regions = await _list_regions()
    if not regions:
        await message.answer(
            "⚠️ Hozircha viloyatlar ro'yxati yuklanmagan.\n"
            f"📞 Admin bilan bog'laning: {ADMIN_CONTACT}"
        )
        await state.finish()
        return

    await message.answer(
        "👋 Assalomu alaykum! Kitob buyurtma botiga xush kelibsiz.\n\n"
        "🗺 <b>Viloyatingizni tanlang:</b>",
        parse_mode="HTML",
        reply_markup=region_keyboard(regions),
    )
    await OrderState.region.set()


# ---------------------------------------------------------------------------
# Profil (saqlangan ma'lumotlarni ko'rish / o'zgartirish)
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), commands=['profil'], state='*')
@dp.message_handler(IsPrivate(), Text(equals=PROFILE_BUTTON_TEXT), state='*')
async def cmd_profile(message: types.Message, state: FSMContext):
    known = await _get_last_known_order(message.from_user.id)
    if not known:
        await message.answer(
            "ℹ️ Sizda hali saqlangan ma'lumot yo'q.\n/start bosib buyurtma bering.",
            reply_markup=main_keyboard(),
        )
        return

    await state.finish()
    await state.update_data(order_id=known.id)
    await _show_profile_screen(message, state)


def _missing_step(order: Order) -> str | None:
    """
    order.step maydoniga tayanmasdan, aynan qaysi maydon bo'sh qolganini tekshiradi —
    order.step biror sabab bilan haqiqiy ma'lumotlardan orqada qolib ketsa ham
    (masalan qo'lda yaratilgan/nusxalangan buyurtmalarda), to'g'ri bosqichdan davom ettirish uchun.
    """
    if not order.region_id:
        return 'region'
    if not order.district_id:
        return 'district'
    if not order.first_name:
        return 'first_name'
    if not order.last_name:
        return 'last_name'
    if not order.phone:
        return 'phone'
    if not order.phone2:
        return 'phone2'
    if not order.book_id:
        return 'book'
    return None


async def _resume_order(message: types.Message, state: FSMContext, order: Order):
    """To'liq to'ldirilmagan (yoki tasdiqlangan-lekin-to'lanmagan) buyurtmani davom ettiradi."""
    missing = _missing_step(order)

    if missing is None and order.status in ('confirmed', 'payment_pending'):
        return_url = await _get_return_url()
        checkout_url = _pay_url(order, return_url)
        click_url = _click_pay_url(order, return_url)
        notice = await _get_checkout_notice()
        notice_line = f"\n{notice}\n" if notice else ""
        await message.answer(
            f"💳 To'lov summasi: <b>{order.total_price():,} so'm</b>\n"
            f"{notice_line}\n"
            f"To'lovni amalga oshirish uchun quyidagi tugmani bosing:",
            parse_mode="HTML",
        )
        await message.answer("👇", reply_markup=payment_keyboard(checkout_url, click_url, order.id))
        await state.finish()
        return

    step = missing or order.step
    if missing and missing != order.step:
        order.step = missing
        await _save_order(order, ['step'])
    if step == 'region':
        regions = await _list_regions()
        await message.answer("🗺 <b>Viloyatingizni tanlang:</b>", parse_mode="HTML", reply_markup=region_keyboard(regions))
        await OrderState.region.set()
    elif step == 'district':
        districts = await _list_districts(order.region_id)
        await message.answer(
            f"✅ Viloyat: <b>{order.region.name}</b>\n\n🏘 <b>Tumaningizni tanlang:</b>",
            parse_mode="HTML", reply_markup=district_keyboard(districts),
        )
        await OrderState.district.set()
    elif step == 'first_name':
        await message.answer("👤 <b>Ismingizni kiriting:</b>", parse_mode="HTML", reply_markup=main_keyboard())
        await OrderState.first_name.set()
    elif step == 'last_name':
        await message.answer("👤 <b>Familyangizni kiriting:</b>", parse_mode="HTML")
        await OrderState.last_name.set()
    elif step == 'phone':
        await message.answer(
            "📱 <b>Telefon raqamingizni yuboring:</b>\n"
            "Tugmani bosing yoki +998XXXXXXXXX ko'rinishida qo'lda kiriting:",
            parse_mode="HTML", reply_markup=_phone_keyboard(),
        )
        await OrderState.phone.set()
    elif step == 'phone2':
        await message.answer(
            "📱 <b>Bog'lanish uchun yana bitta (zahira) telefon raqam kiriting:</b>\n"
            "(+998XXXXXXXXX ko'rinishida, birinchisi ishlamay qolsa shu raqamdan foydalanamiz)",
            parse_mode="HTML", reply_markup=main_keyboard(),
        )
        await OrderState.phone2.set()
    elif step == 'book':
        books = await _list_books()
        if not books:
            await message.answer(f"⚠️ Hozircha kitoblar mavjud emas.\n📞 {ADMIN_CONTACT}")
            await state.finish()
            return
        await _send_book_list(message.chat.id, books, state)
        await OrderState.book.set()
    else:
        # sample_sent / confirm — barcha maydonlar to'ldirilgan, to'lovga o'tkazamiz
        await _finalize_order_to_payment(message, state, order)


@sync_to_async
def _create_order_copy(old_order: Order) -> Order:
    """Kontakt ma'lumotlarini saqlab, boshqa kitob tanlash uchun yangi buyurtma ochadi"""
    return Order.objects.create(
        telegram_id=old_order.telegram_id,
        region=old_order.region, district=old_order.district,
        first_name=old_order.first_name, last_name=old_order.last_name,
        phone=old_order.phone, phone2=old_order.phone2,
        step='book', status='draft',
    )


@dp.callback_query_handler(lambda c: c.data.startswith("newbook:"), state='*')
async def step_pick_new_book(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    old_order_id = int(callback.data.split(":")[1])
    old_order = await _get_order(old_order_id)

    if old_order.status in ('draft', 'confirmed', 'payment_pending'):
        old_order.status = 'cancelled'
        await _save_order(old_order, ['status'])

    new_order = await _create_order_copy(old_order)
    await state.update_data(order_id=new_order.id)

    books = await _list_books()
    if not books:
        await callback.message.answer(f"⚠️ Hozircha kitoblar mavjud emas.\n📞 {ADMIN_CONTACT}")
        await state.finish()
        return

    await _send_book_list(callback.message.chat.id, books, state)
    await OrderState.book.set()


# ---------------------------------------------------------------------------
# Viloyat / tuman
# ---------------------------------------------------------------------------

@dp.callback_query_handler(lambda c: c.data.startswith("reg:"), state=OrderState.region)
async def step_region(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    region_id = int(callback.data.split(":")[1])
    region = await _get_region(region_id)

    order = await _get_order_from_state(state)
    order.region_id = region.id
    order.step = 'district'
    await _save_order(order, ['region', 'step'])

    districts = await _list_districts(region.id)
    await callback.message.edit_text(
        f"✅ Viloyat: <b>{region.name}</b>\n\n🏘 <b>Tumaningizni tanlang:</b>",
        parse_mode="HTML",
    )
    await callback.message.answer("👇", reply_markup=district_keyboard(districts))
    await OrderState.district.set()


@dp.callback_query_handler(lambda c: c.data == "dist:back", state=OrderState.district)
async def step_district_back(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    regions = await _list_regions()
    await callback.message.edit_text("🗺 <b>Viloyatingizni tanlang:</b>", parse_mode="HTML")
    await callback.message.answer("👇", reply_markup=region_keyboard(regions))
    await OrderState.region.set()


@dp.callback_query_handler(lambda c: c.data.startswith("dist:"), state=OrderState.district)
async def step_district(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    district_id = int(callback.data.split(":")[1])
    district = await _get_district(district_id)

    order = await _get_order_from_state(state)
    order.district_id = district.id
    order.step = 'first_name'
    await _save_order(order, ['district', 'step'])

    await callback.message.edit_text(f"✅ Tuman: <b>{district.name}</b>", parse_mode="HTML")
    await callback.message.answer(
        "👤 <b>Ismingizni kiriting:</b>", parse_mode="HTML", reply_markup=main_keyboard()
    )
    await OrderState.first_name.set()


# ---------------------------------------------------------------------------
# Ism / Familya
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), state=OrderState.first_name)
async def step_first_name(message: types.Message, state: FSMContext):
    name = message.text.strip()
    if not name or len(name) > 100:
        await message.answer("❌ Iltimos, to'g'ri ism kiriting:")
        return

    order = await _get_order_from_state(state)
    order.first_name = name
    order.step = 'last_name'
    await _save_order(order, ['first_name', 'step'])

    await message.answer("👤 <b>Familyangizni kiriting:</b>", parse_mode="HTML")
    await OrderState.last_name.set()


@dp.message_handler(IsPrivate(), state=OrderState.last_name)
async def step_last_name(message: types.Message, state: FSMContext):
    name = message.text.strip()
    if not name or len(name) > 100:
        await message.answer("❌ Iltimos, to'g'ri familya kiriting:")
        return

    order = await _get_order_from_state(state)
    order.last_name = name
    order.step = 'phone'
    await _save_order(order, ['last_name', 'step'])

    await message.answer(
        "📱 <b>Telefon raqamingizni yuboring:</b>\n"
        "Tugmani bosing yoki +998XXXXXXXXX ko'rinishida qo'lda kiriting:",
        parse_mode="HTML",
        reply_markup=_phone_keyboard(),
    )
    await OrderState.phone.set()


# ---------------------------------------------------------------------------
# Telefon / zahira telefon
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), content_types=types.ContentType.CONTACT, state=OrderState.phone)
async def step_phone_contact(message: types.Message, state: FSMContext):
    phone = message.contact.phone_number
    if not phone.startswith("+"):
        phone = "+" + phone
    await _save_phone_and_continue(message, state, phone)


@dp.message_handler(IsPrivate(), state=OrderState.phone)
async def step_phone_text(message: types.Message, state: FSMContext):
    phone = message.text.strip()
    if not _is_valid_phone(phone):
        await message.answer("❌ Noto'g'ri format. +998XXXXXXXXX ko'rinishida kiriting:")
        return
    await _save_phone_and_continue(message, state, phone)


async def _save_phone_and_continue(message: types.Message, state: FSMContext, phone: str):
    order = await _get_order_from_state(state)
    order.phone = phone
    order.step = 'phone2'
    await _save_order(order, ['phone', 'step'])

    await message.answer(
        "📱 <b>Bog'lanish uchun yana bitta (zahira) telefon raqam kiriting:</b>\n"
        "(+998XXXXXXXXX ko'rinishida, birinchisi ishlamay qolsa shu raqamdan foydalanamiz)",
        parse_mode="HTML",
        reply_markup=main_keyboard(),
    )
    await OrderState.phone2.set()


@dp.message_handler(IsPrivate(), content_types=types.ContentType.CONTACT, state=OrderState.phone2)
async def step_phone2_contact(message: types.Message, state: FSMContext):
    phone = message.contact.phone_number
    if not phone.startswith("+"):
        phone = "+" + phone
    await _save_phone2_and_continue(message, state, phone)


@dp.message_handler(IsPrivate(), state=OrderState.phone2)
async def step_phone2_text(message: types.Message, state: FSMContext):
    phone = message.text.strip()
    if not _is_valid_phone(phone):
        await message.answer("❌ Noto'g'ri format. +998XXXXXXXXX ko'rinishida kiriting:")
        return
    await _save_phone2_and_continue(message, state, phone)


async def _save_phone2_and_continue(message: types.Message, state: FSMContext, phone: str):
    order = await _get_order_from_state(state)
    if phone == order.phone:
        await message.answer("❌ Zahira raqam birinchi raqam bilan bir xil bo'lmasligi kerak. Boshqa raqam kiriting:")
        return

    order.phone2 = phone
    order.step = 'book'
    await _save_order(order, ['phone2', 'step'])

    books = await _list_books()
    if not books:
        await message.answer(f"⚠️ Hozircha kitoblar mavjud emas.\n📞 {ADMIN_CONTACT}")
        await state.finish()
        return

    await _send_book_list(message.chat.id, books, state)
    await OrderState.book.set()


# ---------------------------------------------------------------------------
# Kitob tanlash + namuna PDF
# ---------------------------------------------------------------------------

@dp.callback_query_handler(lambda c: c.data.startswith("book:"), state=OrderState.book)
async def step_book(callback: types.CallbackQuery, state: FSMContext):
    book_id = int(callback.data.split(":")[1])
    book = await _get_book(book_id)

    # Tugagan bo'lsa buyurtmaga yozilmaydi — ro'yxat qoladi, boshqasini tanlash mumkin
    if book.is_sold_out:
        await callback.answer(f"⚠️ {book.sold_out_message()}", show_alert=True)
        return
    await callback.answer()

    data = await state.get_data()
    qty = (data.get('book_qty') or {}).get(book_id, 1)

    order = await _get_order_from_state(state)
    order.book = book
    order.quantity = qty
    order.step = 'sample_sent'
    await _save_order(order, ['book', 'quantity', 'step'])

    await _mark_book_message_selected(callback.message, book, qty)
    await _clear_book_list_keyboards(callback.message.chat.id, state, keep_message_id=callback.message.message_id)

    samples = await _list_samples(book.id)
    if samples:
        caption = "📄 Namuna sahifalar:"
        if book.description:
            caption = f"📖 {book.description}\n\n{caption}"
        await callback.message.answer(caption)
        for sample in samples:
            if sample.file and os.path.exists(sample.file.path):
                await bot.send_document(callback.from_user.id, InputFile(sample.file.path))

    await _finalize_order_to_payment(callback.message, state, order)


# ---------------------------------------------------------------------------
# Profil ekrani
# ---------------------------------------------------------------------------

def _profile_text(order: Order) -> str:
    return (
        "👤 <b>Sizning ma'lumotlaringiz:</b>\n\n"
        f"🗺 Viloyat: <b>{order.region.name if order.region else '—'}</b>\n"
        f"🏘 Tuman: <b>{order.district.name if order.district else '—'}</b>\n"
        f"👤 Ism: <b>{order.first_name or '—'}</b>\n"
        f"👤 Familya: <b>{order.last_name or '—'}</b>\n"
        f"📱 Telefon: <b>{order.phone or '—'}</b>\n"
        f"📱 Zahira telefon: <b>{order.phone2 or '—'}</b>\n\n"
        "O'zgartirmoqchi bo'lgan maydonni tanlang:"
    )


async def _show_profile_screen(message: types.Message, state: FSMContext):
    order = await _get_order_from_state(state)
    await message.answer(_profile_text(order), parse_mode="HTML", reply_markup=profile_keyboard())
    # "edit:..." tugmalari OrderState.confirm holatiga bog'langan (step_edit_choice) —
    # profil ekrani ham shu handlerlarni qayta ishlatgani uchun shu holatga o'tkaziladi.
    await OrderState.confirm.set()


async def _finalize_order_to_payment(message: types.Message, state: FSMContext, order: Order):
    """Kitob tanlangandan so'ng tasdiqlash ekranisiz to'g'ridan-to'g'ri to'lovga o'tkazadi."""
    # Yarim qolgan buyurtma davom ettirilganda kitob orada tugagan bo'lishi mumkin
    if order.book.is_sold_out:
        await message.answer(f"⚠️ {order.book.sold_out_message()}")
        await _send_book_list(message.chat.id, await _list_books(), state)
        await OrderState.book.set()
        return

    order.status = 'confirmed'
    order.step = 'payment'
    await _save_order(order, ['status', 'step'])

    return_url = await _get_return_url()
    checkout_url = _pay_url(order, return_url)
    click_url = _click_pay_url(order, return_url)
    notice = await _get_checkout_notice()
    notice_line = f"\n{notice}\n" if notice else ""
    await message.answer(
        f"💳 To'lov summasi ({order.quantity} dona): <b>{order.total_price():,} so'm</b>\n"
        f"{notice_line}\n"
        f"To'lovni amalga oshirish uchun quyidagi tugmani bosing:",
        parse_mode="HTML",
    )
    await message.answer("👇", reply_markup=payment_keyboard(checkout_url, click_url, order.id))
    await state.finish()


# ---------------------------------------------------------------------------
# Profil ekranidan o'zgartirish
# ---------------------------------------------------------------------------

EDIT_TARGET_STATE = {
    'first_name': OrderState.editing_first_name,
    'last_name': OrderState.editing_last_name,
    'phone': OrderState.editing_phone,
    'phone2': OrderState.editing_phone2,
}

EDIT_PROMPTS = {
    'first_name': "👤 Yangi ismingizni kiriting:",
    'last_name': "👤 Yangi familyangizni kiriting:",
    'phone': "📱 Yangi telefon raqamingizni kiriting (+998XXXXXXXXX):",
    'phone2': "📱 Yangi zahira telefon raqamingizni kiriting (+998XXXXXXXXX):",
}


@dp.callback_query_handler(lambda c: c.data.startswith("edit:"), state=OrderState.confirm)
async def step_edit_choice(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    field = callback.data.split(":")[1]

    if field == 'region':
        regions = await _list_regions()
        await callback.message.edit_text("🗺 <b>Yangi viloyatni tanlang:</b>", parse_mode="HTML")
        await callback.message.answer("👇", reply_markup=region_keyboard(regions))
        await OrderState.editing_region.set()
        return

    if field == 'district':
        order = await _get_order_from_state(state)
        if not order.region_id:
            await callback.message.answer("⚠️ Avval viloyatni tanlang.")
            return
        districts = await _list_districts(order.region_id)
        await callback.message.edit_text("🏘 <b>Yangi tumanni tanlang:</b>", parse_mode="HTML")
        await callback.message.answer("👇", reply_markup=district_keyboard(districts))
        await OrderState.editing_district.set()
        return

    await callback.message.edit_text(EDIT_PROMPTS[field], parse_mode="HTML")
    await EDIT_TARGET_STATE[field].set()


@dp.message_handler(IsPrivate(), state=[OrderState.editing_first_name, OrderState.editing_last_name])
async def step_edit_name(message: types.Message, state: FSMContext):
    cur_state = await state.get_state()
    field = 'first_name' if cur_state.endswith('editing_first_name') else 'last_name'
    value = message.text.strip()
    if not value or len(value) > 100:
        await message.answer("❌ Iltimos, to'g'ri qiymat kiriting:")
        return

    order = await _get_order_from_state(state)
    old_value = getattr(order, field)
    await _log_change(order, EDIT_FIELD_LABELS[field], old_value, value)
    setattr(order, field, value)
    await _save_order(order, [field])

    await _show_profile_screen(message, state)


@dp.message_handler(IsPrivate(), content_types=types.ContentType.CONTACT, state=[OrderState.editing_phone, OrderState.editing_phone2])
async def step_edit_phone_contact(message: types.Message, state: FSMContext):
    phone = message.contact.phone_number
    if not phone.startswith("+"):
        phone = "+" + phone
    await _apply_phone_edit(message, state, phone)


@dp.message_handler(IsPrivate(), state=[OrderState.editing_phone, OrderState.editing_phone2])
async def step_edit_phone_text(message: types.Message, state: FSMContext):
    phone = message.text.strip()
    if not _is_valid_phone(phone):
        await message.answer("❌ Noto'g'ri format. +998XXXXXXXXX ko'rinishida kiriting:")
        return
    await _apply_phone_edit(message, state, phone)


async def _apply_phone_edit(message: types.Message, state: FSMContext, phone: str):
    cur_state = await state.get_state()
    field = 'phone' if cur_state.endswith('editing_phone') else 'phone2'
    other_field = 'phone2' if field == 'phone' else 'phone'

    order = await _get_order_from_state(state)
    if phone == getattr(order, other_field):
        await message.answer("❌ Bu raqam ikkinchi raqam bilan bir xil bo'lmasligi kerak. Boshqa raqam kiriting:")
        return

    old_value = getattr(order, field)
    await _log_change(order, EDIT_FIELD_LABELS[field], old_value, phone)
    setattr(order, field, phone)
    await _save_order(order, [field])

    await _show_profile_screen(message, state)


@dp.callback_query_handler(lambda c: c.data.startswith("reg:"), state=OrderState.editing_region)
async def step_edit_region(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    region_id = int(callback.data.split(":")[1])
    region = await _get_region(region_id)

    order = await _get_order_from_state(state)
    old_value = order.region.name if order.region else ''
    await _log_change(order, EDIT_FIELD_LABELS['region'], old_value, region.name)
    order.region_id = region.id
    order.district_id = None
    await _save_order(order, ['region', 'district'])

    districts = await _list_districts(region.id)
    await callback.message.edit_text(f"✅ Viloyat: <b>{region.name}</b>\n\n🏘 <b>Endi tumanni tanlang:</b>", parse_mode="HTML")
    await callback.message.answer("👇", reply_markup=district_keyboard(districts))
    await OrderState.editing_district.set()


@dp.callback_query_handler(lambda c: c.data == "dist:back", state=OrderState.editing_district)
async def step_edit_district_back(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await _show_profile_screen(callback.message, state)


@dp.callback_query_handler(lambda c: c.data.startswith("dist:"), state=OrderState.editing_district)
async def step_edit_district(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    district_id = int(callback.data.split(":")[1])
    district = await _get_district(district_id)

    order = await _get_order_from_state(state)
    old_value = order.district.name if order.district else ''
    await _log_change(order, EDIT_FIELD_LABELS['district'], old_value, district.name)
    order.district_id = district.id
    await _save_order(order, ['district'])

    await callback.message.edit_text(f"✅ Tuman: <b>{district.name}</b>", parse_mode="HTML")
    await _show_profile_screen(callback.message, state)


# ---------------------------------------------------------------------------
# CANCEL
# ---------------------------------------------------------------------------

@dp.message_handler(IsPrivate(), commands=['cancel'], state='*')
async def cmd_cancel(message: types.Message, state: FSMContext):
    cur = await state.get_state()
    if cur is None:
        return
    await state.finish()
    await message.answer("❌ Bekor qilindi.\n\nQaytadan boshlash uchun /start ni bosing.", reply_markup=main_keyboard())


# ---------------------------------------------------------------------------
# Eskirgan (allaqachon o'chirilishi kerak bo'lgan) kitob tugmasi bosilsa
# ---------------------------------------------------------------------------

@dp.callback_query_handler(lambda c: c.data.startswith("book:"), state='*')
async def step_book_stale(callback: types.CallbackQuery, state: FSMContext):
    """Yuqoridagi state-ga bog'liq handlerlar mos kelmasa (masalan foydalanuvchi
    boshqa kitobni allaqachon tanlab bo'lgan yoki jarayon boshqa bosqichda bo'lsa)
    ushbu tugma bosilganda hech narsa bo'lmay qolishining oldini oladi."""
    await callback.answer(
        "⚠️ Bu tanlov eskirgan. /start bosib joriy holatni ko'ring yoki qaytadan boshlang.",
        show_alert=True,
    )
