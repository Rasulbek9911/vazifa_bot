import logging
from aiogram.utils.exceptions import BotBlocked, ChatNotFound, Unauthorized, RetryAfter
import asyncio
from loader import bot

log = logging.getLogger(__name__)


async def safe_send_message(user_id: int, text: str, parse_mode: str = None):
    try:
        await bot.send_message(user_id, text, parse_mode=parse_mode)
    except BotBlocked:
        log.info("%s student botni blok qildi", user_id)
    except ChatNotFound:
        log.info("%s student uchun chat topilmadi", user_id)
    except Unauthorized:
        log.info("%s student botni stop qildi", user_id)
    except RetryAfter as e:
        await asyncio.sleep(e.timeout)
        await safe_send_message(user_id, text, parse_mode=parse_mode)
    except Exception:
        pass
