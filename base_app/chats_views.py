"""/guruhlar/ — support kurslarning guruh va kanallari: Telegramdagi jonli a'zolar soni, botning
admin ekani va bazadagi talabalar bilan solishtirish (operator/adminlar nazorati uchun)."""
from concurrent.futures import ThreadPoolExecutor

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render

from .bot_utils import _call_telegram_api, get_vazifa_bot_token
from .membership import paid_courses
from .models import CourseMembership, Group, Student
from .support import user_role


def _check(user):
    if user_role(user) == 'teacher':
        raise PermissionDenied


def _bot_id() -> int:
    try:
        return int(get_vazifa_bot_token().split(':', 1)[0])
    except (ValueError, IndexError):
        return 0


def _course_rows():
    rows = []
    for c in paid_courses():
        enrolled = Student.objects.filter(Q(registered_course=c) | Q(groups__course=c)).distinct()
        total = enrolled.count()
        in_group = CourseMembership.objects.filter(
            course=c, group_joined_at__isnull=False, group_left_at__isnull=True).count()
        in_channel = CourseMembership.objects.filter(
            course=c, channel_joined_at__isnull=False, channel_left_at__isnull=True).count()
        chats = []
        for g in Group.objects.filter(course=c).order_by('id'):
            chats.append({'kind': 'group', 'name': g.name, 'chat_id': g.telegram_group_id or '',
                          'db_students': g.enrolled_students.count()})
        for ch in c.channels.all().order_by('id'):
            chats.append({'kind': 'channel', 'name': ch.title or 'Kanal', 'chat_id': ch.telegram_id,
                          'db_students': None})
        if not c.channels.exists():
            chats.append({'kind': 'channel', 'name': 'Kanal', 'chat_id': '', 'db_students': None})
        rows.append({'course': c, 'total': total, 'in_group': in_group, 'in_channel': in_channel,
                     'not_group': max(0, total - in_group), 'not_channel': max(0, total - in_channel),
                     'has_channel': c.channels.exists(), 'chats': chats})
    return rows


@login_required
def chat_overview(request):
    _check(request.user)
    return render(request, 'chats/overview.html', {'rows': _course_rows()})


def _live(chat_id, bot_id):
    out = {'chat_id': chat_id, 'ok': False}
    chat = _call_telegram_api('getChat', {'chat_id': chat_id}, timeout=8)
    if not chat.get('ok'):
        out['error'] = chat.get('description') or "Telegramga ulanib bo'lmadi"
        return out
    out['title'] = chat['result'].get('title', '')
    cnt = _call_telegram_api('getChatMemberCount', {'chat_id': chat_id}, timeout=8)
    if cnt.get('ok'):
        out['count'] = cnt['result']
    me = _call_telegram_api('getChatMember', {'chat_id': chat_id, 'user_id': bot_id}, timeout=8)
    st = me.get('result', {}).get('status') if me.get('ok') else None
    out['bot_status'] = st
    out['bot_admin'] = st in ('administrator', 'creator') if st else None
    out['ok'] = True
    return out


@login_required
def chat_live(request):
    """Barcha ulangan guruh/kanallar uchun jonli ma'lumot: {chat_id: {...}}."""
    _check(request.user)
    ids = []
    for r in _course_rows():
        ids += [ch['chat_id'] for ch in r['chats'] if ch['chat_id']]
    bot_id = _bot_id()
    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(lambda i: _live(i, bot_id), ids))
    return JsonResponse({'ok': True, 'chats': {r['chat_id']: r for r in results}})
