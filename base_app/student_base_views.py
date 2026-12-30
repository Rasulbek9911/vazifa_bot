"""/baza/ — Talabalar bazasi: o'qigan va o'qiyotgan BARCHA talabalar (eski kurslardagilar ham).
Yangi kurs e'loni uchun: kurs/holat/viloyat filtrlari, qidiruv (ism, telefon, Telegram ID), CSV va ommaviy xabar.
Faqat superadmin."""
import csv

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import redirect, render

from .bulk import MAX_LEN, PLACEHOLDERS, render_text, plans_for, start_job
from .models import Course, Student
from .payment_stats import ACTIVE, BUCKET_LABELS, FREE, GRACE, REG_LABELS, REGISTERED, REMOVED, UNCLEAR, classify, course_buckets, ids_in
from .student_views import _search

PAGE_SIZE = 50
STATUS_CHOICES = [
    (ACTIVE, '✅ Aktiv'), (FREE, '🎁 Aktiv — tekin'), (REMOVED, '🚪 Chiqarilgan'),
    (REGISTERED, "📝 Ro'yxatdan o'tgan, to'lamagan"),
    ('reg_in', "   ↳ to'lamagan, guruhda turibdi"), ('reg_left', '   ↳ to\'lamagan, guruhdan chiqib ketgan'), ('reg_never', '   ↳ to\'lamagan, guruhga kirmagan'), ('grace', "   ↳ to'lamagan, imtiyozli muddatda"), (UNCLEAR, '❓ Noaniq'),
]
SCOPE_CHOICES = [
    ('current', "✅ Hozir o'qiyotganlar (aktiv kursda)"),
    ('past', "📚 Oldin o'qiganlar (hozir aktiv kursda yo'q)"),
    ('never', "📝 Hech qaysi kursda to'lamaganlar"),
]


def _filtered(request, P):
    """Filtrlar bo'yicha Student queryset. → (qs, course, courses, info)"""
    courses = list(Course.objects.order_by('-is_active', 'name'))
    course = next((c for c in courses if str(c.id) == P.get('course', '')), None)
    not_course = next((c for c in courses if str(c.id) == P.get('not_course', '')), None)
    status = P.get('status', '')
    scope = P.get('scope', '')
    viloyat = P.get('viloyat', '').strip()
    blocked = P.get('blocked', '')
    q = P.get('q', '').strip()

    qs = Student.objects.all()
    if course:
        ids = course_buckets(course)
        if status in (FREE, GRACE) or status in REG_LABELS:
            keep = ids_in(ids, status)
        elif status in BUCKET_LABELS:
            keep = [sid for sid, b in ids.items() if b['bucket'] == status]
        else:
            keep = list(ids)
        qs = qs.filter(id__in=keep)
    if not_course:
        qs = qs.exclude(id__in=list(course_buckets(not_course)))
    if scope in ('current', 'past', 'never'):
        active_ids = set()
        for c in courses:
            if c.is_active:
                active_ids |= {sid for sid, b in course_buckets(c).items() if b['bucket'] == ACTIVE}
        if scope == 'current':
            qs = qs.filter(id__in=active_ids)
        else:
            linked = Student.objects.filter(
                Q(groups__isnull=False) | Q(payment_plans__payments__isnull=False)).values('id')
            if scope == 'past':
                qs = qs.filter(id__in=linked).exclude(id__in=active_ids)
            else:
                qs = qs.exclude(id__in=Student.objects.filter(payment_plans__payments__isnull=False).values('id'))
    if viloyat:
        qs = qs.filter(viloyat=viloyat)
    if blocked == '1':
        qs = qs.filter(bot_blocked_at__isnull=False)
    elif blocked == '0':
        qs = qs.filter(bot_blocked_at__isnull=True)
    if q:
        qs = _search(qs, q)
    return qs.distinct(), course, courses


def _course_badges(students, courses):
    """{student_id: [(kurs nomi, bucket, tekinmi), ...]} — sahifadagi talabalar uchun."""
    by_id = {c.id: c for c in courses}
    out = {}
    for s in students:
        links = {}
        for g in s.groups.all():
            if g.course_id:
                links[g.course_id] = True
        if s.registered_course_id:
            links[s.registered_course_id] = True
        plans = {p.course_id: p for p in s.payment_plans.all()}
        members = {m.course_id: m for m in s.course_memberships.all()}
        links.update({cid: True for cid in plans})
        links.update({cid: True for cid in members})
        items = []
        for cid in links:
            c = by_id.get(cid)
            if not c:
                continue
            plan = plans.get(cid)
            paid = sum(p.amount for p in plan.payments.all()) if plan else 0
            bucket, reason, free = classify(c, plan, paid, members.get(cid))
            items.append((c, bucket, free, reason))
        items.sort(key=lambda x: (not x[0].is_active, x[0].name))
        out[s.id] = items
    return out


@login_required
def student_base(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    P = request.POST if request.method == 'POST' else request.GET
    qs, course, courses = _filtered(request, P)
    total = qs.count()

    if request.method == 'POST' and P.get('action') == 'send':
        text = (P.get('text') or '').strip()
        ids = list(qs.filter(bot_blocked_at__isnull=True).values_list('id', flat=True))
        title = 'Talabalar bazasi' + (f' · {course.name}' if course else '')
        job, err = start_job(request.user, title, text, ids, course, 'baza')
        if err:
            messages.error(request, err)
        else:
            messages.success(request, f"{len(ids)} kishiga yuborish boshlandi. Jarayonni /dashboard/xabar/ sahifasidan kuzating.")
        keep = {k: v for k, v in P.items() if k in ('course', 'not_course', 'status', 'scope', 'viloyat', 'blocked', 'q') and v}
        from urllib.parse import urlencode
        return redirect('/baza/?' + urlencode(keep))

    if request.GET.get('csv'):
        resp = HttpResponse(content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="talabalar_bazasi.csv"'
        resp.write('\ufeff')
        w = csv.writer(resp)
        w.writerow(['ID', 'F.I.Sh', 'Telegram ID', 'Telefon', 'Telefon 2', 'Viloyat', 'Tuman', 'Kurslar', 'Bot bloklangan'])
        rows = qs.prefetch_related('groups', 'payment_plans__payments', 'course_memberships').order_by('full_name')
        for s in rows:
            badges = _course_badges([s], courses)[s.id]
            w.writerow([s.id, s.full_name, s.telegram_id, s.phone, s.phone2, s.viloyat, s.tuman,
                        '; '.join(f"{c.name}: {BUCKET_LABELS[b]}{' (tekin)' if f else ''}" for c, b, f, _ in badges),
                        'ha' if s.bot_blocked_at else ''])
        return resp

    qs = qs.prefetch_related('groups', 'payment_plans__payments', 'course_memberships').order_by('full_name')
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page', 1))
    badges = _course_badges(list(page.object_list), courses)
    rows = [(s, badges.get(s.id, [])) for s in page.object_list]

    deliverable = Student.objects.filter(id__in=qs.values('id'), bot_blocked_at__isnull=True).count() if total else 0
    params = request.GET.copy()
    params.pop('page', None)
    params.pop('csv', None)
    sample = qs.first()
    text = (P.get('text') or '').strip()
    sample_text = ''
    if text and sample:
        info = plans_for(course, [sample.id])
        g = sample.groups.filter(course=course).first() if course else None
        sample_text = render_text(text, sample, course, info.get(sample.id), g.name if g else '')

    return render(request, 'students/base.html', {
        'rows': rows, 'page': page, 'total': total, 'deliverable': deliverable, 'blocked': total - deliverable,
        'all_total': Student.objects.count(),
        'courses': courses, 'course': course,
        'f': {k: P.get(k, '') for k in ('course', 'not_course', 'status', 'scope', 'viloyat', 'blocked', 'q')},
        'status_choices': STATUS_CHOICES, 'scope_choices': SCOPE_CHOICES,
        'viloyatlar': list(Student.objects.exclude(viloyat='').values_list('viloyat', flat=True).distinct().order_by('viloyat')),
        'qs': params.urlencode(), 'labels': BUCKET_LABELS,
        'placeholders': PLACEHOLDERS, 'max_len': MAX_LEN, 'text': text, 'sample_text': sample_text,
        'sample_name': sample.full_name if sample else '',
    })
