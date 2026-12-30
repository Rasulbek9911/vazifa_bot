import asyncio

from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters import Text
from asgiref.sync import sync_to_async

from book_shop.models import Order

from loader import dp, bot
from filters.is_private import IsPrivate
from filters.is_admin import IsAdmin
from states.broadcast_state import BroadcastState
from keyboards.default.admin_keyboard import admin_keyboard, BROADCAST_BUTTON_TEXT


@sync_to_async
def _get_all_telegram_ids():
    return list(
        Order.objects.exclude(telegram_id='').values_list('telegram_id', flat=True).distinct()
    )


@dp.message_handler(IsPrivate(), IsAdmin(), commands=['admin'], state='*')
async def cmd_admin(message: types.Message, state: FSMContext):
    await state.finish()
    await message.answer("👑 <b>Admin panel</b>", parse_mode="HTML", reply_markup=admin_keyboard())


@dp.message_handler(IsPrivate(), IsAdmin(), commands=['broadcast'], state='*')
@dp.message_handler(IsPrivate(), IsAdmin(), Text(equals=BROADCAST_BUTTON_TEXT), state='*')
async def cmd_broadcast(message: types.Message, state: FSMContext):
    await state.finish()
    await message.answer(
        "📢 <b>Barcha foydalanuvchilarga xabar yuborish</b>\n\n"
        "Yubormoqchi bo'lgan xabaringizni yuboring (matn, rasm, video yoki hujjat bo'lishi mumkin).\n"
        "❌ Bekor qilish uchun: /cancel",
        parse_mode="HTML",
    )
    await BroadcastState.waiting_for_message.set()


@dp.message_handler(IsPrivate(), IsAdmin(), state=BroadcastState.waiting_for_message, content_types=types.ContentTypes.ANY)
async def process_broadcast_message(message: types.Message, state: FSMContext):
    await state.finish()

    telegram_ids = await _get_all_telegram_ids()
    if not telegram_ids:
        await message.answer("⚠️ Yuboriladigan foydalanuvchilar topilmadi.")
        return

    status_msg = await message.answer(f"📤 Yuborilmoqda... (jami {len(telegram_ids)} ta foydalanuvchi)")

    from_chat_id = message.chat.id
    message_id = message.message_id
    success_count = 0
    fail_count = 0

    for telegram_id in telegram_ids:
        try:
            await bot.copy_message(chat_id=telegram_id, from_chat_id=from_chat_id, message_id=message_id)
            success_count += 1
        except Exception:
            fail_count += 1
        await asyncio.sleep(0.05)

    await status_msg.edit_text(
        "✅ Xabar yuborish tugadi!\n\n"
        f"📝 Jami: {len(telegram_ids)}\n"
        f"✅ Muvaffaqiyatli: {success_count}\n"
        f"❌ Xato: {fail_count}"
    )
    await message.answer("👑 Admin panel", reply_markup=admin_keyboard())
