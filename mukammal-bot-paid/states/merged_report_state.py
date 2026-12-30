from aiogram.dispatcher.filters.state import State, StatesGroup


class MergedReportState(StatesGroup):
    """Multi-source birlashtirilgan PDF hisoboti uchun FSM state.

    User FSM'da tanlangan test ID/kodlarini saqlaydi:
      - vazifa_topic_ids: list[int] — vazifa_bot Topic id lar
      - site_test_ids: list[int]    — matematikapro.uz Test id lar
      - bot_test_codes: list[str]   — main.py TestBot kodlar
      - ball_per_answer: int        — 1 to'g'ri javobga necha ball
      - columns_enabled: dict       — {fan, ped, jami, toifa, manba: bool}
    """
    selecting = State()
    entering_ball_per_answer = State()
    selecting_columns = State()
