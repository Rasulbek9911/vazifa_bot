"""Django (webhook/admin) tomonidan aiogram bot jarayoniga bog'lanmasdan Telegram
Bot API'ga to'g'ridan-to'g'ri HTTP so'rov yuborish uchun — book_shop/payme_views.py
dagi _notify_telegram bilan bir xil naqsh (ikkala jarayon alohida ishlaydi, faqat DB
umumiy)."""
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from django.conf import settings


def get_vazifa_bot_token() -> str:
    """mukammal-bot-paid/.env dagi BOT_TOKEN'ni o'qiydi (Django o'zining .env'idan alohida)."""
    try:
        from dotenv import dotenv_values
        env_path = Path(settings.BASE_DIR) / 'mukammal-bot-paid' / '.env'
        return dotenv_values(env_path).get('BOT_TOKEN', '')
    except Exception:
        return ''


def _call_telegram_api(method: str, payload: dict, timeout: int = 10) -> dict:
    """Telegram Bot API'ga POST. Har doim dict qaytaradi; xatoda {"ok": False, "description": <sabab>} —
    sabab (tarmoq xatosi, timeout, ...) xabar tarixidagi «xato» ustunida ko'rinadi.
    Faqat ulanish bosqichidagi xatoda (xabar hali ketmagan) bir marta qayta uriniladi."""
    import logging
    log = logging.getLogger(__name__)
    token = get_vazifa_bot_token()
    if not token:
        return {'ok': False, 'description': "BOT_TOKEN topilmadi (mukammal-bot-paid/.env)"}
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(payload).encode()
    last = ''
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            # 4xx javobida ham Telegram {"ok": false, "description": ...} qaytaradi —
            # chaqiruvchi sababni (masalan "bot was blocked by the user") ko'ra olsin
            try:
                return json.loads(e.read().decode())
            except Exception:
                log.warning("Telegram %s: HTTP %s (JSON emas)", method, e.code)
                return {'ok': False, 'description': f"Telegram HTTP {e.code} qaytardi"}
        except urllib.error.URLError as e:       # ulanish bosqichi — xabar ketmagan, qayta urinsa bo'ladi
            last = f"Telegramga ulanib bo'lmadi: {e.reason}"
            log.warning("Telegram %s: %s (urinish %s)", method, last, attempt)
        except Exception as e:                    # o'qish timeouti va b. — xabar ketgan bo'lishi mumkin, qayta yubormaymiz
            msg = f"Telegram javobi kelmadi ({type(e).__name__}: {e})"
            log.warning("Telegram %s: %s", method, msg)
            return {'ok': False, 'description': msg}
    return {'ok': False, 'description': last}


def call_telegram_multipart(method: str, fields: dict, file_field: str, filename: str,
                            content: bytes, content_type: str, timeout: int = 60) -> dict:
    """Fayl yuklash (sendPhoto/sendDocument) — requests kutubxonasisiz, multipart/form-data."""
    import uuid
    token = get_vazifa_bot_token()
    if not token:
        return {}
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )
    safe_name = filename.replace('"', '').replace('\r', '').replace('\n', '') or 'file'
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{safe_name}"\r\n'
        f'Content-Type: {content_type or "application/octet-stream"}\r\n\r\n'.encode('utf-8')
        + content + b'\r\n'
    )
    parts.append(f'--{boundary}--\r\n'.encode())
    body = b''.join(parts)
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}", data=body,
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}'},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {}
    except Exception:
        return {}


def download_telegram_file(file_id: str, max_bytes: int = 20 * 1024 * 1024):
    """file_id bo'yicha faylni yuklab oladi → (bytes, file_path) yoki (None, None).
    Bot API faqat 20 MB gacha bo'lgan fayllarni beradi."""
    token = get_vazifa_bot_token()
    info = _call_telegram_api('getFile', {'file_id': file_id})
    if not token or not info.get('ok'):
        return None, None
    path = info['result'].get('file_path')
    if not path or (info['result'].get('file_size') or 0) > max_bytes:
        return None, None
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/file/bot{token}/{path}", timeout=30) as resp:
            return resp.read(max_bytes + 1)[:max_bytes], path
    except Exception:
        return None, None


def notify_student(telegram_id: str, text: str, parse_mode: str = 'HTML'):
    if not telegram_id:
        return
    payload = {'chat_id': telegram_id, 'text': text}
    if parse_mode:
        payload['parse_mode'] = parse_mode
    _call_telegram_api('sendMessage', payload)


_gcm_lock = threading.Lock()
_gcm_last = [0.0]
GCM_MIN_INTERVAL = 0.06  # ~16 so'rov/soniya — Telegram umumiy limiti (~30/s) dan past


def get_chat_member_status(chat_id: str, telegram_id: str, timeout: int = 10):
    """getChatMember orqali foydalanuvchining chatdagi holatini jonli tekshiradi
    (masalan 'member', 'left', 'kicked'). Aniqlab bo'lmasa (tarmoq xatosi,
    chat/foydalanuvchi topilmadi) None qaytaradi — DB'ga ko'r-ko'rona ishonib
    bo'lmaydi, chunki Student.groups guruhdan chiqib ketgandan keyin ham saqlanib qoladi.
    Ko'p talaba birdan bossa Telegram bloklamasligi uchun so'rovlar umumiy tezlik
    cheklovidan o'tadi va 429 (retry_after) kelsa bir marta kutib qayta uriniladi."""
    if not chat_id or not telegram_id:
        return None
    for attempt in range(2):
        with _gcm_lock:
            wait = GCM_MIN_INTERVAL - (time.monotonic() - _gcm_last[0])
            if wait > 0:
                time.sleep(wait)
            _gcm_last[0] = time.monotonic()
        result = _call_telegram_api('getChatMember', {'chat_id': chat_id, 'user_id': telegram_id}, timeout=timeout)
        if result.get('ok'):
            return result.get('result', {}).get('status')
        if result.get('error_code') == 429 and attempt == 0:
            time.sleep(min(int(result.get('parameters', {}).get('retry_after', 1)), 5))
            continue
        return None
    return None


def kick_from_chat(chat_id: str, telegram_id: str):
    """Chat (guruh/kanal)dan chiqaradi — darhol unban qiladi, shunda invite link orqali
    keyinroq qayta qo'shilish imkoni saqlanib qoladi (butunlay bloklanmaydi)."""
    if not chat_id or not telegram_id:
        return
    _call_telegram_api('banChatMember', {'chat_id': chat_id, 'user_id': telegram_id})
    _call_telegram_api('unbanChatMember', {'chat_id': chat_id, 'user_id': telegram_id, 'only_if_banned': True})


def create_one_time_invite_link(chat_id: str, expire_seconds: int = 24 * 3600):
    """Bitta martalik (member_limit=1), muddatli taklif havolasi yaratadi.
    MUHIM: Group.invite_link / Course.channel_invite_link kabi DOIMIY saqlangan
    linklarni bu yerda ISHLATMANG — ular hech qachon eskirmaydi va cheksiz
    marta ishlatilishi mumkin, ya'ni bitta to'lagan studentga yuborilgan link
    boshqa (to'lamagan) odamga forward qilinsa, ular ham bepul kira oladi.
    Har bir qayta qo'shilish/to'lov holatida shu funksiya orqali YANGI, faqat
    bitta odam ishlata oladigan link yaratilishi shart. None — xatolik bo'lsa."""
    if not chat_id:
        return None
    import time
    expire_ts = int(time.time()) + expire_seconds
    result = _call_telegram_api('createChatInviteLink', {
        'chat_id': chat_id, 'member_limit': 1, 'expire_date': expire_ts,
    })
    if not result.get('ok'):
        return None
    return result.get('result', {}).get('invite_link')


def has_valid_course_access(student, course) -> bool:
    """payment_mode='bot' kurs uchun: PaymentPlan mavjud va uning
    effective_deadline()i bugundan kech yoki teng bo'lsa True (to'lagan yoki
    admin grace period bergan — manba farqi yo'q, faqat muddat hal qiladi).
    PaymentPlan yo'q yoki muddat o'tgan/belgilanmagan bo'lsa False. Qo'lda
    (manual) kurslar uchun bu tekshiruv qo'llanilmaydi — har doim True."""
    if course.payment_mode != 'bot':
        return True
    from datetime import date
    from .models import PaymentPlan
    plan = PaymentPlan.objects.filter(student=student, course=course).first()
    if not plan:
        return False
    # Tekin (total_amount=0) yoki to'liq to'langan reja ('complete') — muddat
    # cheklanmaydi, hamisha ruxsat (bloklanmaydi, chiqarilmaydi).
    if plan.status() == 'complete':
        return True
    deadline = plan.effective_deadline()
    return bool(deadline and deadline >= date.today())


def reactivate_course_membership(plan) -> list:
    """To'lov kelib effective_deadline bugungidan keyin (yoki teng) bo'lib qolsa:
      1) avval to'lamagani uchun chiqarilgan (removed_unpaid) a'zolikni 'active'ga
         qaytaradi,
      2) student hali umuman guruh/kanalga qo'shilmagan yoki ulardan chiqib
         ketgan bo'lsa (CourseMembership.group_joined_at/channel_joined_at va
         mos *_left_at maydonlariga qarab — status='removed_unpaid'ga bog'liq
         emas, masalan yangi student to'g'ridan-to'g'ri admin kartasiga to'lab,
         hali linkni bosmagan bo'lishi ham mumkin), tegishli invite link(lar)ni
         qaytaradi (chaqiruvchi to'lov xabariga qo'shib yuboradi).
    Hech narsa kerak bo'lmasa — bo'sh ro'yxat."""
    from datetime import date

    deadline = plan.effective_deadline()
    if not deadline or deadline < date.today():
        return []

    from .models import CourseMembership

    membership, _ = CourseMembership.objects.get_or_create(student=plan.student, course=plan.course)
    if membership.status == 'removed_unpaid':
        membership.status = 'active'
        membership.save(update_fields=['status', 'updated_at'])

    links = []
    group = plan.student.groups.filter(course=plan.course, stream=plan.stream).first()
    if not group:
        # Talaba bu kurs guruhiga hali yozilmagan (masalan, saytdan to'lagan) —
        # botda /start bossa, yangi kursga yozilish tugmasi chiqadi va havola beriladi.
        links.append("ℹ️ Guruh va kanal havolasini olish uchun botda /start ni bosing va kursni tanlang.")
    group_missing = (not membership.group_joined_at) or membership.group_left_at
    if group and plan.stream_id and group.telegram_group_id:
        # A'zolik (CourseMembership) butun kurs bo'yicha umumiy — talaba kursning boshqa guruhida bo'lsa,
        # "kirgan" deb belgilanadi. Oqim guruhi uchun aynan o'sha guruhdagi jonli holat hal qiladi.
        from .membership import _INSIDE
        group_missing = get_chat_member_status(group.telegram_group_id, plan.student.telegram_id) not in _INSIDE
    if group and group.telegram_group_id and group_missing:
        link = create_one_time_invite_link(group.telegram_group_id)
        if link:
            links.append(f"👥 Guruh: {link}")

    from .channels import channel_states
    states = channel_states(plan.student, plan.course, plan.stream)
    if states and not any(inside for _, inside in states):
        if len(states) == 1:
            link = create_one_time_invite_link(states[0][0].telegram_id)
            if link:
                links.append(f"📢 Kanal: {link}")
        else:
            # Kanallardan BIRORTASI yetarli — qaysi biriga qo'shishni operator hal qiladi
            links.append("ℹ️ Kanal havolasini operator sizga yuboradi.")
    return links
