from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

BROADCAST_BUTTON_TEXT = "📢 Xabar yuborish"


def admin_keyboard() -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.add(KeyboardButton(text=BROADCAST_BUTTON_TEXT))
    return kb
