"""matematikapro.uz 'attestatsiya-pdf/generate/' endpointiga so'rov yuborib
PDF baytlarini oladi. Yagona PDF logikasi matematikapro.uz'da, biz esa
faqat javob ma'lumotini yuboramiz.

Bu funksiya nazoratchi (vazifa_bot) foydalanuvchisi 50 savolli test
yechib bo'lganda avtomatik chaqiriladi.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime
from typing import Optional

import aiohttp
from asgiref.sync import sync_to_async

logger = logging.getLogger(__name__)

SITE_API_BASE = os.environ.get(
    'MATEMATIKAPRO_API_URL', 'https://10.10.1.2/api'
).rstrip('/')
SITE_API_HOST_HEADER = os.environ.get('MATEMATIKAPRO_API_HOST', 'matematikapro.uz')
SITE_API_KEY = os.environ.get('VAZIFA_BOT_API_KEY', '').strip()
SITE_API_TIMEOUT = 30


def _parse_correct(correct_str: str) -> list:
    """Admin 'abc' yoki '1ab2x3abcd' formatidan [[a],[b,c],...] ga."""
    if not correct_str:
        return []
    s = correct_str.lower().strip()
    out = []
    if re.search(r'\d', s):
        for m in re.finditer(r'\d+([a-zx]+)', s):
            ans = m.group(1)
            if ans == 'x':
                out.append(['x'])
            else:
                out.append(list(ans))
    elif re.match(r'^[a-zx]+$', s):
        out = [[ch] for ch in s]
    else:
        filtered = ''.join(ch for ch in s if ch.isalpha() or ch == 'x')
        out = [[ch] for ch in filtered]
    return out


def _parse_student(ans_str: str) -> list:
    """Student javoblari 'abc' yoki '1a2b3c' formatidan ['a','b','c']."""
    if not ans_str:
        return []
    s = ans_str.lower().strip()
    if re.search(r'\d', s):
        return [m.group(1) for m in re.finditer(r'\d+([a-zx])', s)]
    if re.match(r'^[a-zx]+$', s):
        return list(s)
    filtered = ''.join(ch for ch in s if ch.isalpha() or ch == 'x')
    return list(filtered)


def _to_answers_map(student_list: list) -> dict:
    return {str(i + 1): ch for i, ch in enumerate(student_list)}


def _to_correct_map(correct_list: list) -> dict:
    out = {}
    for i, ans_list in enumerate(correct_list):
        key = str(i + 1)
        if len(ans_list) == 1:
            out[key] = ans_list[0]
        else:
            out[key] = list(ans_list)
    return out


@sync_to_async
def _fetch_recent_50q_tasks_sync(telegram_id: int, current_topic_id: int, limit: int = 2):
    """Vazifa_bot Django DB'dan foydalanuvchining oxirgi `limit` ta 50-savolli
    test Task natijalarini oladi (joriy topic'dan tashqari). eski→yangi.
    """
    from base_app.models import Task, Topic  # lazy import — django.setup() dan keyin
    tasks = (Task.objects
             .filter(student__telegram_id=telegram_id, task_type='test')
             .exclude(topic_id=current_topic_id)
             .select_related('topic')
             .order_by('-submitted_at')[:limit * 3])   # 50 emaslarini o'tkazish uchun zaxira

    history = []
    for t in tasks:
        topic = t.topic
        correct_json = topic.correct_answers or {}
        correct_str = correct_json.get(t.test_code)
        if not correct_str:
            # test_code mos kelmasa, birinchisini olish (fallback)
            if not correct_json:
                continue
            correct_str = next(iter(correct_json.values()))
        c_list = _parse_correct(correct_str)
        s_list = _parse_student(t.test_answers or '')
        if len(c_list) != 50 or len(s_list) != 50:
            continue
        history.append({
            "test_name": topic.title or f"Topic {topic.id}",
            "yechilgan_at": t.submitted_at.isoformat() if t.submitted_at else datetime.now().isoformat(),
            "answers_map": _to_answers_map(s_list),
            "correct_map": _to_correct_map(c_list),
        })
        if len(history) >= limit:
            break
    history.reverse()  # eski→yangi
    return history


async def fetch_recent_history(telegram_id: int, current_topic_id: int, limit: int = 2) -> list:
    try:
        return await _fetch_recent_50q_tasks_sync(telegram_id, current_topic_id, limit)
    except Exception:
        logger.exception("history yig'ishda xato (telegram_id=%s)", telegram_id)
        return []


async def fetch_attestatsiya_pdf(
    *,
    full_name: str,
    test_name: str,
    answers_map: dict,
    correct_map: dict,
    yechilgan_at: Optional[datetime] = None,
    history: Optional[list] = None,
) -> Optional[bytes]:
    """PDF baytlarini qaytaradi, xato bo'lsa — None."""
    if not SITE_API_KEY:
        logger.warning("VAZIFA_BOT_API_KEY .env da sozlanmagan")
        return None

    url = f"{SITE_API_BASE}/attestatsiya-pdf/generate/"
    payload = {
        "full_name": full_name,
        "test_name": test_name,
        "source_label": "📚 Nazoratchi",
        "yechilgan_at": (yechilgan_at or datetime.now()).isoformat(),
        "answers_map": answers_map,
        "correct_map": correct_map,
    }
    if history:
        # datetime → ISO string
        norm_history = []
        for h in history:
            dt = h.get("yechilgan_at")
            if isinstance(dt, datetime):
                dt = dt.isoformat()
            norm_history.append({
                "test_name": h.get("test_name") or "",
                "yechilgan_at": dt or datetime.now().isoformat(),
                "answers_map": h.get("answers_map") or {},
                "correct_map": h.get("correct_map") or {},
            })
        payload["history"] = norm_history

    headers = {
        "X-Api-Key": SITE_API_KEY,
        "Host": SITE_API_HOST_HEADER,
        "Content-Type": "application/json",
    }
    try:
        timeout = aiohttp.ClientTimeout(total=SITE_API_TIMEOUT)
        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as s:
            async with s.post(url, json=payload, headers=headers) as r:
                if r.status != 200:
                    body = await r.text()
                    logger.warning(
                        "attestatsiya-pdf/generate xato: status=%s, body=%s",
                        r.status, body[:200]
                    )
                    return None
                return await r.read()
    except Exception:
        logger.exception("attestatsiya-pdf/generate so'rovda istisno")
        return None
