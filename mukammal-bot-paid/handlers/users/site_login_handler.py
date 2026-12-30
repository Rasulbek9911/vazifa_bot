"""🔗 Saytga kirish — foydalanuvchini matematikapro.uz saytiga shu Telegram
akkaunt bilan kiritadigan bir martalik havola yuboradi.

Muammo: brauzerdagi Telegram Login Widget ko'p akkaunt / kesh sababli noto'g'ri
akkauntni qaytaradi va almashtirib bo'lmaydi. Bu tugma esa botni qaysi akkaunt
bilan ochgan bo'lsangiz, o'sha telegram_id ni oladi va imzolangan token orqali
saytga kiritadi — widget umuman ishlatilmaydi.

Token = base64url(payload).hmac_sha256(VAZIFA_BOT_API_KEY).  Saytda
`base_app/tg_weblogin.py::verify_weblogin_token` tekshiradi (imzo + 5 daqiqa
muddat + bir martalik nonce).
"""
import base64
import hashlib
import hmac
import json
import os
import time

from aiogram import types
from loader import dp
from filters.is_private import IsPrivate

SITE_URL = "https://matematikapro.uz"
SITE_LOGIN_BUTTON = "🔗 Saytga kirish"
TOKEN_TTL = 300  # 5 daqiqa


def _secret() -> bytes:
    return (os.environ.get("VAZIFA_BOT_API_KEY") or "").strip().encode()


def _make_token(telegram_id, first_name="", last_name="", username="") -> str:
    payload = {
        "tg": int(telegram_id),
        "exp": int(time.time()) + TOKEN_TTL,
        "nonce": base64.urlsafe_b64encode(os.urandom(9)).decode().rstrip("="),
        "fn": (first_name or "")[:250],
        "ln": (last_name or "")[:250],
        "un": (username or "")[:64],
    }
    body = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).decode().rstrip("=")
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


@dp.message_handler(IsPrivate(), lambda m: m.text == SITE_LOGIN_BUTTON)
async def site_login(message: types.Message):
    if not _secret():
        await message.answer("⚠️ Sayt kirishi sozlanmagan. Admin bilan bog'laning.")
        return
    u = message.from_user
    token = _make_token(u.id, u.first_name, u.last_name, u.username)
    url = f"{SITE_URL}/kirish?token={token}"
    kb = types.InlineKeyboardMarkup().add(
        types.InlineKeyboardButton("🔐 Saytga kirish", url=url)
    )
    await message.answer(
        "Quyidagi tugma orqali <b>shu akkaunt</b> bilan saytga kiring 👇\n\n"
        "⚠️ Havola <b>5 daqiqa</b> amal qiladi va <b>bir marta</b> ishlaydi.\n"
        "Agar boshqa akkaunt kerak bo'lsa — Telegram'da o'sha akkauntga o'tib, "
        "shu tugmani qayta bosing.",
        reply_markup=kb,
        parse_mode="HTML",
    )
