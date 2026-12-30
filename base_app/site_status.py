"""matematikapro.uz saytidagi `sinov_kodi` orqali bog'langan testning
holatini sinxron tekshirish (vazifa_bot "Uyga vazifa" ro'yxatida
ko'rsatish uchun — talaba saytda yechgan bo'lsa, botda yashiriladi).

Config — ball_push.py bilan BIR XIL (xuddi shu .env o'zgaruvchilari):
    MATEMATIKAPRO_API_URL   default https://10.10.1.2/api
    MATEMATIKAPRO_API_HOST  default matematikapro.uz   (nginx vhost header)
    VAZIFA_BOT_API_KEY      X-Api-Key (ikkala serverda bir xil)

ball_push.py'dan farqi: bu yerda fon oqimi (thread) emas — javobni darhol
kutib, natijani filtr uchun ishlatamiz. Xato/noma'lum holatda bo'sh to'plam
qaytadi (fail-open — sayt ishlamasa, mavzu ro'yxatdan noto'g'ri yashirinmaydi).
"""
import json
import logging
import os
import ssl
import urllib.error
import urllib.request

logger = logging.getLogger(__name__)

_API_URL = os.environ.get("MATEMATIKAPRO_API_URL", "https://10.10.1.2/api").rstrip("/")
_API_HOST = os.environ.get("MATEMATIKAPRO_API_HOST", "matematikapro.uz")
_TIMEOUT = 4

# Privat IP (10.10.1.2) sertifikati host'ga mos kelmaydi — LAN'da xavfsiz, tekshirmaymiz.
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


def check_sinov_kodi_done(telegram_id, codes) -> set:
    """`codes` ichidan qaysi sinov_kodi'lar sayt tomonida allaqachon
    yechilgan bo'lsa, o'shalarni to'plam qilib qaytaradi."""
    codes = [c for c in codes if c]
    if not telegram_id or not codes:
        return set()
    key = os.environ.get("VAZIFA_BOT_API_KEY", "").strip()
    if not key:
        return set()

    payload = json.dumps({
        "telegram_id": str(telegram_id),
        "sinov_kodlari": list(codes),
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{_API_URL}/reports/sinov-kodi-status/",
        data=payload,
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
                logger.warning("sinov_kodi status %s: %s", r.status, r.read()[:200])
                return set()
            data = json.loads(r.read().decode("utf-8"))
            return set(data.get("done") or [])
    except urllib.error.HTTPError as e:
        logger.warning("sinov_kodi status xatosi %s: %s", e.code, e.read()[:200])
    except Exception as e:
        logger.warning("sinov_kodi status so'rovi muvaffaqiyatsiz: %s", e)
    return set()
