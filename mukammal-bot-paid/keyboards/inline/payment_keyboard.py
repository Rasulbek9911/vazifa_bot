from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def course_choice_keyboard(courses) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=1)
    for c in courses:
        kb.add(InlineKeyboardButton(text=c.name, callback_data=f"balpay_course:{c.id}"))
    return kb


def full_remaining_keyboard(remaining: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=4)
    kb.row(*[InlineKeyboardButton(text=f"{p}%", callback_data=f"balpay_pct:{p}") for p in (25, 50, 75, 100)])
    kb.add(InlineKeyboardButton(text="✏️ Boshqa summa kiritish", callback_data="balpay_custom"))
    return kb


def provider_keyboard(payme_url: str, click_url: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton(text="💳 Click orqali to'lash", url=click_url))
    kb.add(InlineKeyboardButton(text="💳 Payme orqali to'lash", url=payme_url))
    return kb
