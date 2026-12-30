"""🧮 Mock test yechish — @MilliyRash_bot (rash_model_bot.py, sertifikat/Rasch testlari)
ochadigan HAQIQIY test-kiritish WebApp'ini shu vazifa_bot ichidan to'g'ridan-to'g'ri ochadi
(@MilliyRash_bot'ga o'tish shart emas). URL aynan rash_model_bot.py dagi bilan bir xil
(matematikapro.uz/tasdiqlash-kodi?tg_id=...) — bu sahifa tg_id'ni URL param orqali oladi,
Telegram WebApp initData imzosiga (bot tokeniga) bog'liq emas, shuning uchun boshqa botdan
ochilsa ham ishlaydi.

Pullik Mock testlar kursdagilar (vazifa_bot'da faol kursi bor studentlar) uchun
AVTOMATIK BEPUL ochiladi (ToifaTest/rash_model/utils/access.py::resolve_test_access,
manba 'vazifa_kurs' — has_vazifa_access(telegram_id) orqali), chunki telegram_id barcha
botlarda bir xil universal kalit.
"""
import time

from aiogram import types
from loader import dp
from filters.is_private import IsPrivate

WEBAPP_URL = 'https://matematikapro.uz/tasdiqlash-kodi'
MOCK_TEST_BUTTON = '🧮 Mock test yechish'


@dp.message_handler(IsPrivate(), lambda m: m.text == MOCK_TEST_BUTTON)
async def open_mock_test(message: types.Message):
    telegram_id = message.from_user.id
    v = int(time.time() * 1000)
    web_app_url = f'{WEBAPP_URL}?tg_id={telegram_id}&v={v}'

    kb = types.InlineKeyboardMarkup().add(
        types.InlineKeyboardButton(
            '🧮 Mock test yechish',
            web_app=types.WebAppInfo(url=web_app_url),
        )
    )
    await message.answer(
        '🧮 <b>Mock test</b>\n\n'
        'Pastdagi tugmani bosing va test kodini kiriting.\n'
        'Agar faol kursingiz bo\'lsa, pullik Mock testlar ham siz uchun BEPUL ochiladi.',
        reply_markup=kb,
        parse_mode='HTML',
    )
