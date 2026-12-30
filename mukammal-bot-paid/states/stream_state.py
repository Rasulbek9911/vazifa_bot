from aiogram.dispatcher.filters.state import State, StatesGroup


class StreamState(StatesGroup):
    """Kurs oqimini (sub-kurs) bot adminida yaratish/tahrirlash."""
    name = State()
    price = State()
    start_date = State()
    end_date = State()
    edit_value = State()       # narx / sana tahriri (state data: field)
    channel = State()
    group_name = State()
    group_id = State()
