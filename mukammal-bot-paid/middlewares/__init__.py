from aiogram import Dispatcher

from loader import dp
from .throttling import ThrottlingMiddleware
from .lead_tracker import LeadTrackerMiddleware
from .timing import TimingMiddleware


if __name__ == "middlewares":
    dp.middleware.setup(TimingMiddleware())
    dp.middleware.setup(ThrottlingMiddleware())
    dp.middleware.setup(LeadTrackerMiddleware())
