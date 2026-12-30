"""AI Tahlil sahifasi (faqat superadmin)."""
import json

from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render, redirect
from django.views.decorators.http import require_POST

from . import ai_analysis as A
from .models import AIReport, Course, Topic


def _is_super(user):
    return user.is_authenticated and user.is_superuser


def _courses():
    ids = Topic.objects.values_list('course_id', flat=True).distinct()
    return Course.objects.filter(id__in=ids, is_active=True).order_by('-id')


def _snapshot_cached(course, days):
    key = f'ai_snap:{course.id}:{days}'
    snap = cache.get(key)
    if snap is None:
        snap = A.build_snapshot(course, days)
        cache.set(key, snap, 300)
    return snap


def _view_model(snap):
    """Shablon uchun diagramma ma'lumotlari."""
    topics = snap.get('mavzular', [])[-6:]
    for i, t in enumerate(topics):
        t['h'] = max(4, int(t['foiz'] * 1.6))
        t['last'] = i == len(topics) - 1
    wd = snap.get('hafta_kunlari_topshiriqlar_28kun', {})
    mx = max(wd.values()) if wd else 1
    days = [{'n': k, 'v': wd.get(k, 0), 'h': max(4, int(wd.get(k, 0) * 100 / mx)), 'top': wd.get(k, 0) == mx}
            for k in ['Du', 'Se', 'Ch', 'Pa', 'Ju', 'Sh', 'Ya']]
    hr = snap.get('soat_boyicha_topshiriqlar_28kun', {})
    hmx = max([int(v) for v in hr.values()] or [1]) or 1
    hours = [{'h': h, 'v': int(hr.get(str(h), 0)), 'ph': max(3, int(int(hr.get(str(h), 0)) * 70 / hmx)),
              'op': round(0.25 + 0.75 * int(hr.get(str(h), 0)) / hmx, 2)} for h in range(24)]
    peak_h = max(hours, key=lambda x: x['v']) if hours else None
    seg_names = [('0', 'Hech qachon boshlamagan', 'e'), ('1', '1 ta mavzu topshirgan', 'w'),
                 ('2-3', '2–3 ta mavzu', ''), ('4-5', '4–5 ta mavzu', 'o'), ('6+', 'Barcha mavzular', 'o')]
    segd = snap.get('nechta_mavzu_topshirgan_talabalar', {})
    smx = max(segd.values()) if segd else 1
    segs = [{'name': n, 'v': segd.get(k, 0), 'w': int(segd.get(k, 0) * 100 / smx), 'cls': c} for k, n, c in seg_names]
    return {'topics': topics, 'days': days, 'hours': hours, 'peak_hour': peak_h,
            'peak_day': max(days, key=lambda x: x['v']) if days else None, 'segs': segs}


@login_required
def ai_report_page(request):
    if not _is_super(request.user):
        return redirect('/dashboard/')
    courses = list(_courses())
    if not courses:
        return render(request, 'dashboard/ai_report.html', {'courses': [], 'is_super': True})
    cid = request.GET.get('course')
    course = next((c for c in courses if str(c.id) == cid), courses[0])
    days = request.GET.get('days')
    days = int(days) if days in ('7', '14', '30') else 14
    snap = _snapshot_cached(course, days)
    report = AIReport.objects.filter(course=course, kind='analysis', status='done').first()
    running = AIReport.objects.filter(status='running').first()
    ctx = {
        'is_super': True, 'courses': courses, 'course': course, 'days': days, 'snap': snap,
        'vm': _view_model(snap), 'report': report, 'rep': report.result if report else None,
        'running': running,
        'history': AIReport.objects.filter(course=course, kind='analysis').exclude(status='running')[:5],
        'used_today': A.used_today(), 'daily_limit': A.daily_limit(),
        'spend': round(A.month_spend_usd(), 2), 'budget': A.budget(),
        'reasons': snap.get('qongiroqlar', {}).get('sabab', {}),
        'has_reasons': any(k != 'belgilanmagan' for k in snap.get('qongiroqlar', {}).get('sabab', {})),
    }
    return render(request, 'dashboard/ai_report.html', ctx)


def _body(request):
    try:
        return json.loads(request.body or b'{}')
    except ValueError:
        return {}


@login_required
@require_POST
def ai_report_run(request):
    if not _is_super(request.user):
        return JsonResponse({'ok': False, 'error': 'Ruxsat yo\'q'}, status=403)
    b = _body(request)
    course = get_object_or_404(Course, id=b.get('course'))
    days = int(b.get('days') or 14)
    days = days if days in (7, 14, 30) else 14
    kind = 'ask' if b.get('question') else 'analysis'
    question = (b.get('question') or '').strip()[:500]
    rep, err = A.start_report(course, days, request.user, kind=kind, question=question)
    if err:
        return JsonResponse({'ok': False, 'error': err})
    return JsonResponse({'ok': True, 'id': rep.id})


@login_required
def ai_report_status(request, report_id):
    if not _is_super(request.user):
        return JsonResponse({'ok': False}, status=403)
    rep = get_object_or_404(AIReport, id=report_id)
    out = {'ok': True, 'status': rep.status, 'error': rep.error, 'kind': rep.kind}
    if rep.status == 'done' and rep.kind == 'ask':
        out['answer'] = (rep.result or {}).get('javob', '')
    return JsonResponse(out)
