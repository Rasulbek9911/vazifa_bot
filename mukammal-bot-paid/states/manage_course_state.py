from aiogram.dispatcher.filters.state import State, StatesGroup

class ManageCourseState(StatesGroup):
    """Kursni tahrirlash (nomini o'zgartirish, admin belgilash, to'lov sozlamalari) uchun state"""
    waiting_for_new_name = State()
    waiting_for_admin_telegram_id = State()
    waiting_for_start_date = State()
    waiting_for_end_date = State()
    waiting_for_price = State()
    waiting_for_channel_forward = State()
    waiting_for_tier_prices = State()
