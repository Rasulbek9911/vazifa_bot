from aiogram import types
from data.config import ADMINS


async def set_default_commands(dp):
    # Hamma uchun /start menyuda eng tepada
    await dp.bot.set_my_commands([types.BotCommand("start", "Botni boshlash / menyu")])
    
    await dp.bot.set_my_commands(
        [types.BotCommand("start", "Botni boshlash / menyu")],
        scope=types.BotCommandScopeAllPrivateChats())

    # Adminlar uchun
    admin_commands = [
        types.BotCommand("start", "Botni boshlash / menyu"),
        types.BotCommand("admin", "Admin panel"),
    ]
    
    for admin_id in ADMINS:
        try:
            await dp.bot.set_my_commands(
                admin_commands,
                scope=types.BotCommandScopeChat(chat_id=int(admin_id))
            )
        except Exception:
            pass

    # Bog'langan xodimlar: yuqoridagi /admin buyrug'i ularning /panel'ini ustidan
    # yozib yubormasligi uchun Panel tugmasi va buyruqlarini qayta o'rnatamiz
    import asyncio
    from django.db import close_old_connections
    from base_app.models import StaffTelegram
    from base_app.staff_telegram import sync_panel_button_on_start

    def _resync_staff():
        close_old_connections()
        for tid in StaffTelegram.objects.values_list('telegram_id', flat=True):
            sync_panel_button_on_start(tid)

    try:
        await asyncio.to_thread(_resync_staff)
    except Exception:
        pass
