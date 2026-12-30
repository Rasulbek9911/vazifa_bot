from aiogram import Dispatcher

from loader import dp
from .is_private import IsPrivate
from .is_any_admin import IsAnyAdmin


if __name__ == "filters":
    dp.filters_factory.bind(IsPrivate)
    dp.filters_factory.bind(IsAnyAdmin)

