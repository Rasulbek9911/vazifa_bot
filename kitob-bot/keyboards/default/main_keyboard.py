from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

PROFILE_BUTTON_TEXT = "👤 Profil"


def main_keyboard() -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.add(KeyboardButton(text=PROFILE_BUTTON_TEXT))
    return kb
