"""matematikapro.uz 70% bo'limidan eng ko'p vaqt kamaytirgan talabalar ro'yxatini
olib kelish (dashboard'da ko'rsatish uchun).

Config — ball_push.py/site_status.py bilan BIR XIL (xuddi shu .env o'zgaruvchilari):
    MATEMATIKAPRO_API_URL   default https://10.10.1.2/api
    MATEMATIKAPRO_API_HOST  default matematikapro.uz   (nginx vhost header)
    VAZIFA_BOT_API_KEY      X-Api-Key (ikkala serverda bir xil)

Fail-open: sayt javob bermasa yoki xato bo'lsa bo'sh natija qaytadi — dashboard
buzilmaydi, shunchaki karta/ro'yxat bo'sh ko'rinadi.
"""
import json
import logging
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

_API_URL = os.environ.get("MATEMATIKAPRO_API_URL", "https://10.10.1.2/api").rstrip("/")
_API_HOST = os.environ.get("MATEMATIKAPRO_API_HOST", "matematikapro.uz")
_TIMEOUT = 4

# Privat IP (10.10.1.2) sertifikati host'ga mos kelmaydi — LAN'da xavfsiz, tekshirmaymiz.
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE

_EMPTY = {"bolim": None, "students": [], "page": 1, "page_size": 0, "total": 0, "total_pages": 0}


def get_adaptive_top_students(page=1, page_size=50):
    """{"bolim", "students": [{telegram_id, full_name, group_name, qualifying_count,
    joriy_vaqt_min, kamaygan_min}, ...], "page", "page_size", "total", "total_pages"}

    Guruh nomi shu serverdagi Student orqali to'ldiriladi (telegram_id bo'yicha)."""
    key = os.environ.get("VAZIFA_BOT_API_KEY", "").strip()
    if not key:
        return dict(_EMPTY)

    qs = urllib.parse.urlencode({"page": page, "page_size": page_size})
    req = urllib.request.Request(
        f"{_API_URL}/adaptive/top-students/?{qs}",
        headers={"Host": _API_HOST, "X-Api-Key": key},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT, context=_SSL_CTX) as r:
            if r.status != 200:
                logger.warning("adaptive top-students %s: %s", r.status, r.read()[:200])
                return dict(_EMPTY)
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        logger.warning("adaptive top-students xatosi %s: %s", e.code, e.read()[:200])
        return dict(_EMPTY)
    except Exception as e:
        logger.warning("adaptive top-students so'rovi muvaffaqiyatsiz: %s", e)
        return dict(_EMPTY)

    students = data.get("students") or []
    if students:
        from .models import Student
        tg_ids = [str(s["telegram_id"]) for s in students]
        students_by_tg = {
            s.telegram_id: s
            for s in Student.objects.filter(telegram_id__in=tg_ids).prefetch_related("groups")
        }
        enriched = []
        for s in students:
            student = students_by_tg.get(str(s["telegram_id"]))
            group_name = ""
            if student:
                group_names = [g.name for g in student.groups.all()[:2]]
                group_name = ", ".join(group_names)
            enriched.append({
                **s,
                "full_name": (student.full_name if student else s["full_name"]) or "—",
                "group_name": group_name,
            })
        data["students"] = enriched

    data.setdefault("bolim", None)
    data.setdefault("page", page)
    data.setdefault("page_size", page_size)
    data.setdefault("total", 0)
    data.setdefault("total_pages", 0)
    return data
