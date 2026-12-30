from aiogram.dispatcher.filters.state import State, StatesGroup


class SupportState(StatesGroup):
    chatting = State()
