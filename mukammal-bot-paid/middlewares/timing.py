"""Sekin ishlagan yangilanishlarni logga yozadi (>1.5s) — /start sekinligini topish uchun."""
import logging
import time

from aiogram.dispatcher.middlewares import BaseMiddleware

logger = logging.getLogger("slow_update")


class TimingMiddleware(BaseMiddleware):
    async def on_pre_process_update(self, update, data: dict):
        data['_t0'] = time.monotonic()

    async def on_post_process_update(self, update, result, data: dict):
        t0 = data.get('_t0')
        if t0 is None:
            return
        dt = time.monotonic() - t0
        if dt > 1.5:
            m = update.message or (update.callback_query and update.callback_query.message)
            txt = (update.message.text if update.message and update.message.text else
                   (update.callback_query.data if update.callback_query else ''))
            logger.warning("SEKIN yangilanish %.1fs: %s", dt, (txt or '')[:40])
