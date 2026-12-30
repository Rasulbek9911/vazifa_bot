from aiogram.dispatcher.filters.state import State, StatesGroup

class AddCourseState(StatesGroup):
    """Yangi kurs yaratish uchun state"""
    waiting_for_name = State()  # Kurs nomini kutish
    waiting_for_task_type = State()  # Vazifa turini kutish (test/assignment)
    waiting_for_registration_strategy = State()  # Ro'yxatdan o'tish strategiyasini kutish
    waiting_for_payment_mode = State()  # To'lov rejimini kutish (qo'lda/bot)
    waiting_for_start_date = State()  # Kurs boshlanish sanasini kutish
    waiting_for_end_date = State()  # Kurs (taxminiy) tugash sanasini kutish
    waiting_for_price = State()  # Kurs narxini kutish (default_price)
    waiting_for_channel = State()  # Yopiq kanaldan forward xabar (yoki o'tkazib yuborish) kutish
