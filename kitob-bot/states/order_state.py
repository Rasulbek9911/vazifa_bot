from aiogram.dispatcher.filters.state import State, StatesGroup


class OrderState(StatesGroup):
    region = State()
    district = State()
    first_name = State()
    last_name = State()
    phone = State()
    phone2 = State()
    book = State()
    confirm = State()
    editing_first_name = State()
    editing_last_name = State()
    editing_phone = State()
    editing_phone2 = State()
    editing_region = State()
    editing_district = State()
