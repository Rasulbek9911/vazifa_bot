"""matematikapro.uz markaziy ball tizimiga hodisa yuborish (push).

Django signallaridan (Attendance, Task) chaqiriladi. Fon (daemon) oqimida
yuboriladi — bot/admin javobini sekinlashtirmaydi. Xato bo'lsa faqat log
(ball yetib bormasa ham bot ishlashda davom etadi). Idempotentlik `event_key`
orqali SAYT tomonida ta'minlanadi; a'zolik ham sayt tomonida tekshiriladi
(faqat faol kurs a'zolari ball oladi).

Config (env, default — aiogram bot bilan bir xil privat IP):
    MATEMATIKAPRO_API_URL   default https://10.10.1.2/api
    MATEMATIKAPRO_API_HOST  default matematikapro.uz   (nginx vhost header)
    VAZIFA_BOT_API_KEY      X-Api-Key (ikkala serverda bir xil)
"""
import json
import logging
import os
import ssl
import threading
import urllib.error
import urllib.request

logger = logging.getLogger(__name__)

_API_URL = os.environ.get("MATEMATIKAPRO_API_URL", "https://10.10.1.2/api").rstrip("/")
_API_HOST = os.environ.get("MATEMATIKAPRO_API_HOST", "matematikapro.uz")
_TIMEOUT = 6

# Privat IP (10.10.1.2) sertifikati host'ga mos kelmaydi — LAN'da xavfsiz, tekshirmaymiz.
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


def _post(payload, path="/ball/event/"):
    key = os.environ.get("VAZIFA_BOT_API_KEY", "").strip()
    if not key:
        logger.warning("VAZIFA_BOT_API_KEY yo'q — ball push o'tkazib yuborildi")
        return
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{_API_URL}{path}",
        data=data,
        headers={
            "Host": _API_HOST,
            "X-Api-Key": key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT, context=_SSL_CTX) as r:
            if r.status != 200:
                logger.warning("ball push %s: %s", r.status, r.read()[:200])
    except urllib.error.HTTPError as e:
        logger.warning("ball push %s: %s", e.code, e.read()[:200])
    except Exception as e:  # URLError, socket timeout, ...
        logger.warning("ball push xatosi: %s", e)


def push_event(telegram_id, manba, event_key, *, ball=None, rule=None,
               correct=None, total=None, test_name="", sinov_kodi=None):
    """Fon oqimida sayt /api/ball/event/ ga yuboradi (idempotent)."""
    if not telegram_id or not event_key:
        return
    payload = {
        "telegram_id": str(telegram_id),
        "manba": manba,
        "event_key": event_key,
    }
    if ball is not None:
        payload["ball"] = ball
    if rule:
        payload["rule"] = rule
    if correct is not None:
        payload["correct"] = correct
    if total is not None:
        payload["total"] = total
    if test_name:
        payload["test_name"] = test_name
    if sinov_kodi:
        payload["sinov_kodi"] = sinov_kodi
    threading.Thread(target=_post, args=(payload,), daemon=True).start()


def push_location(telegram_id, viloyat, tuman, *, background=True):
    """Talaba viloyat/tuman ma'lumotini markaziy ball tizimiga (sayt BallJami)
    sinxronlaydi — `/api/ball/location/`. Hudud bo'yicha reyting uchun kerak.

    `background=False` — backfill skriptlarida sinxron (bloklovchi) chaqirish uchun.
    """
    if not telegram_id:
        return
    payload = {
        "telegram_id": str(telegram_id),
        "viloyat": viloyat or "",
        "tuman": tuman or "",
    }
    if background:
        threading.Thread(target=_post, args=(payload, "/ball/location/"), daemon=True).start()
    else:
        _post(payload, "/ball/location/")
