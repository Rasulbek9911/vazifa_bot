from aiogram.dispatcher.filters.state import State, StatesGroup


class StaffLinkState(StatesGroup):
    waiting_for_telegram_id = State()


class StaffAddState(StatesGroup):
    waiting_for_name = State()
    waiting_for_telegram_id = State()
