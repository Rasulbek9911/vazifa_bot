"""Xodimlar (superadmin/operator) uchun vazifa bot ichidagi "📊 Panel" WebApp.

Django tomonidan ham (dashboard → Xodimlar sahifasi), bot jarayonidan ham (/start,
/panel) ishlatiladi — ikkalasi bir xil DB va bir xil Bot API chaqiruvlarini
ishlatishi uchun mantiq shu yerda jamlangan."""
import logging
from pathlib import Path

from django.conf import settings

from .bot_utils import _call_telegram_api, get_vazifa_bot_token

logger = logging.getLogger(__name__)

PANEL_URL = "https://vazifa.matematikapro.uz/tg-panel/"
PANEL_BUTTON_TEXT = "📊 Panel"


def _bot_admin_ids() -> set:
    """mukammal-bot-paid/.env dagi ADMINS — ularga /admin buyrug'i ham ko'rinib turishi kerak."""
    try:
        from dotenv import dotenv_values
        env_path = Path(settings.BASE_DIR) / 'mukammal-bot-paid' / '.env'
        raw = dotenv_values(env_path).get('ADMINS', '') or ''
    except Exception:
        return set()
    return {int(p) for p in raw.replace(';', ',').split(',') if p.strip().isdigit()}


def _chat_commands(telegram_id: int, with_panel: bool) -> list:
    commands = [{'command': 'start', 'description': 'Botni boshlash / menyu'}]
    if int(telegram_id) in _bot_admin_ids():
        commands.append({'command': 'admin', 'description': 'Admin panel'})
    if with_panel:
        commands.append({'command': 'panel', 'description': 'Boshqaruv paneli'})
    return commands


def set_panel_button(telegram_id: int) -> bool:
    """Xodim chatiga Menu Button (WebApp) va /panel buyrug'ini o'rnatadi.
    Xodim botga hali /start bosmagan bo'lsa Telegram "chat not found" qaytaradi → False."""
    result = _call_telegram_api('setChatMenuButton', {
        'chat_id': int(telegram_id),
        'menu_button': {
            'type': 'web_app',
            'text': PANEL_BUTTON_TEXT,
            'web_app': {'url': PANEL_URL},
        },
    })
    if not result.get('ok'):
        return False
    _call_telegram_api('setMyCommands', {
        'commands': _chat_commands(telegram_id, with_panel=True),
        'scope': {'type': 'chat', 'chat_id': int(telegram_id)},
    })
    return True


def clear_panel_button(telegram_id: int):
    """Bog'lanish o'chirilganda Panel tugmasini olib tashlaydi (ADMINS uchun /admin qoladi)."""
    _call_telegram_api('setChatMenuButton', {
        'chat_id': int(telegram_id),
        'menu_button': {'type': 'default'},
    })
    commands = _chat_commands(telegram_id, with_panel=False)
    scope = {'type': 'chat', 'chat_id': int(telegram_id)}
    if commands:
        _call_telegram_api('setMyCommands', {'commands': commands, 'scope': scope})
    else:
        _call_telegram_api('deleteMyCommands', {'scope': scope})


def get_active_link(telegram_id):
    """telegram_id bog'langan va faol bo'lgan StaffTelegram, aks holda None."""
    from .models import StaffTelegram
    try:
        tid = int(telegram_id)
    except (TypeError, ValueError):
        return None
    return (
        StaffTelegram.objects.select_related('user')
        .filter(telegram_id=tid, user__is_active=True)
        .first()
    )


def sync_panel_button_on_start(telegram_id) -> bool:
    """Bot /start'da chaqiriladi: xodim bog'langan bo'lsa tugmani (qayta) o'rnatadi.
    Superadmin bog'lagan paytda xodim botni hali ochmagan bo'lsa, shu yerda tiklanadi."""
    link = get_active_link(telegram_id)
    if not link:
        return False
    ok = set_panel_button(link.telegram_id)
    if ok != link.menu_button_set:
        link.menu_button_set = ok
        link.save(update_fields=['menu_button_set'])
    return ok


def staff_users():
    """Panelga bog'lash mumkin bo'lgan faol xodimlar (superadmin, is_staff, operator yoki ustoz)."""
    from django.contrib.auth.models import User
    from django.db.models import Q
    return (
        User.objects.filter(is_active=True)
        .filter(Q(is_superuser=True) | Q(is_staff=True) | Q(operator_profile__isnull=False)
                | Q(teacher_profile__isnull=False))
        .select_related('staff_telegram')
        .distinct()
        .order_by('-is_superuser', 'username')
    )


def link_staff(user, telegram_id: int, linked_by=None):
    """User'ni telegram_id'ga bog'laydi va Panel tugmasini o'rnatadi.
    → (StaffTelegram, None) yoki (None, xato matni). Web va bot /admin ikkalasi ishlatadi."""
    from .models import StaffTelegram

    taken = (
        StaffTelegram.objects.filter(telegram_id=telegram_id)
        .exclude(user=user).select_related('user').first()
    )
    if taken:
        return None, f"{telegram_id} allaqachon {taken.user.username} ga bog'langan."

    old = StaffTelegram.objects.filter(user=user).first()
    if old and old.telegram_id != telegram_id:
        clear_panel_button(old.telegram_id)

    link, _ = StaffTelegram.objects.update_or_create(
        user=user, defaults={'telegram_id': telegram_id, 'linked_by': linked_by},
    )
    link.menu_button_set = set_panel_button(telegram_id)
    link.save(update_fields=['menu_button_set'])
    return link, None


def unlink_staff(user_id) -> bool:
    from .models import StaffTelegram
    link = StaffTelegram.objects.filter(user_id=user_id).first()
    if not link:
        return False
    clear_panel_button(link.telegram_id)
    link.delete()
    return True


def retry_panel_button(link) -> bool:
    link.menu_button_set = set_panel_button(link.telegram_id)
    link.save(update_fields=['menu_button_set'])
    return link.menu_button_set


def verify_panel_initdata(init_data: str):
    """WebApp initData'ni vazifa bot tokeni bilan tekshiradi → telegram_id yoki None."""
    from .vazifa_webapp_views import _verify_initdata

    token = get_vazifa_bot_token()
    if not token or not init_data:
        return None
    verified = _verify_initdata(init_data, token)
    if not verified:
        return None
    try:
        return int((verified.get('user') or {}).get('id'))
    except (TypeError, ValueError):
        return None
