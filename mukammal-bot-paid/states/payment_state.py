from aiogram.dispatcher.filters.state import State, StatesGroup


class PaymentState(StatesGroup):
    choosing_course = State()
    amount = State()
