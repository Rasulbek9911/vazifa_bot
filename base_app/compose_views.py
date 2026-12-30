"""Dashboard → "Xabar yuborish": admin o'zi yozadi yoki shablon tanlaydi, auditoriyani filtrlaydi, bot orqali yuboradi."""
from django.contrib import messages
from django.utils import timezone
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import dashboard_data as data
from .bulk import MAX_LEN, PLACEHOLDERS, admin_telegram_ids, effect, plans_for, render_text, send_test, start_job
from .models import AttendanceSession, BulkMessage, Course, MessageTemplate

# Tanlanadigan auditoriyalar: (kalit, nom, guruh) — guruhlar select'da optgroup bo'ladi
AUDIENCES = [
    ("To'lov", ['under50', 'over50', 'unpaid', 'full', 'expiring', 'removed']),
    ('Vazifa / davomat', ['missing', 'done', 'absent']),
    ("O'quvchilar", ['all', 'returning', 'new', 'notjoined', 'nogroup']),
    ('Hammaga', ['all_bot']),
]
ADMINS_KEY = 'admins'  # sinov auditoriyasi: faqat adminlar


def _super(request):
    if not request.user.is_superuser:
        raise PermissionDenied


@login_required
def compose(request):
    _super(request)
    courses = list(Course.objects.filter(support_enabled=True).order_by('-is_active', '-id'))
    course = next((c for c in courses if str(c.id) == request.POST.get('course', request.GET.get('course', ''))),
                  max(courses, key=lambda c: (c.is_active, c.groups.count())) if courses else None)
    if not course:
        return render(request, 'dashboard/compose.html', {'is_super': True, 'course': None})
    topics = data.course_topics(course)
    P = request.POST if request.method == 'POST' else request.GET
    key = P.get('f', 'under50')
    if key not in data.LIST_LABELS and key != ADMINS_KEY:
        key = 'under50'
    is_admins = key == ADMINS_KEY
    topic = next((t for t in topics if str(t.id) == P.get('topic')), topics[0] if topics else None)
    group_id = P.get('group', '') if key != 'all_bot' else ''
    q = P.get('q', '').strip()
    text = (P.get('text') or '').strip()
    groups = list(course.groups.order_by('name'))

    # Adminlar auditoriyasida namuna ma'lumotlari ({ism}, {qoldiq}...) uchun "To'lovi 50% dan kam" olinadi
    sessions = list(AttendanceSession.objects.order_by('-created_at')[:15])
    session = next((x for x in sessions if str(x.id) == P.get('session')), sessions[0] if sessions else None)
    qs = data.students_for('under50' if is_admins else key, request.user, course, topic, session)
    if group_id.isdigit() and any(g.id == int(group_id) for g in groups):
        qs = qs.filter(groups__id=int(group_id))
    if q:
        from .student_views import _search
        qs = _search(qs, q)
    ids = list(qs.values_list('id', flat=True).distinct())
    ok_qs = qs.filter(bot_blocked_at__isnull=True)
    deliver = list(ok_qs.values_list('id', flat=True).distinct())

    action = request.POST.get('action')
    if is_admins and action == 'send':
        action = 'test'  # adminlarga "Yuborish" = sinov, talabalarga hech narsa ketmaydi
    if request.method == 'POST' and action == 'send':
        title = data.LIST_LABELS[key] + (f" · {topic.title}" if key in ('missing', 'done') and topic else '')
        if key == 'absent' and session:
            title = "Davomatdan o'tmaganlar · %s" % timezone.localtime(session.created_at).strftime('%d.%m %H:%M')
        job, err = start_job(request.user, title, text, deliver, course, key,
                              topic.id if key in ('missing', 'done') and topic else (session.id if key == 'absent' and session else None))
        if err:
            messages.error(request, err)
        else:
            messages.success(request, f"{len(deliver)} kishiga yuborish boshlandi. Jarayonni bosh sahifadan kuzating.")
            return redirect('/dashboard/xabar/?course=%s&f=%s' % (course.id, key))

    if request.method == 'POST' and action == 'test':
        if not text:
            messages.error(request, "Avval xabar matnini yozing.")
        else:
            from .models import Student
            sample = Student.objects.filter(id=deliver[0]).first() if deliver else None
            ok, n = send_test(text, sample, course)
            note = f" (namuna: {sample.full_name} ma'lumotlari bilan)" if sample else " (auditoriya bo'sh — placeholderlar to'ldirilmadi)"
            (messages.success if ok else messages.error)(request, f"Sinov {ok}/{n} adminga yuborildi{note}. Talabalarga hech narsa ketmadi.")

    samples = []
    if text and deliver and not is_admins:
        from .models import Student
        pick = list(Student.objects.filter(id__in=deliver[:3]))
        info = plans_for(course, [s.id for s in pick])
        for s in pick:
            g = s.groups.filter(course=course).first()
            samples.append((s.full_name, render_text(text, s, course, info.get(s.id), g.name if g else '')))

    return render(request, 'dashboard/compose.html', {
        'is_super': True, 'course': course, 'courses': courses, 'topics': topics, 'topic': topic, 'groups': groups,
        'sessions': [(x.id, timezone.localtime(x.created_at).strftime('%d.%m.%Y %H:%M'), x.attendances.count()) for x in sessions],
        'session': session, 'key': key, 'group_id': group_id, 'q': q, 'text': text,
        'is_admins': is_admins, 'admin_count': len(admin_telegram_ids()),
        'audiences': [(g, [(k, data.LIST_LABELS[k]) for k in ks]) for g, ks in AUDIENCES],
        'total': len(ids), 'deliverable': len(deliver), 'blocked': len(ids) - len(deliver),
        'samples': samples, 'placeholders': PLACEHOLDERS, 'max_len': MAX_LEN,
        'templates': list(MessageTemplate.objects.values('id', 'title', 'category', 'text')),
        'categories': MessageTemplate.CATEGORY_CHOICES,
        'jobs': [(j, effect(j) if j.status == 'done' else []) for j in BulkMessage.objects.all()[:6]],
        'preview': request.method == 'POST' and action == 'preview',
    })


@login_required
@require_POST
def template_save(request):
    _super(request)
    title = (request.POST.get('title') or '').strip()[:100]
    text = (request.POST.get('text') or '').strip()
    category = request.POST.get('category')
    if category not in dict(MessageTemplate.CATEGORY_CHOICES):
        category = 'boshqa'
    if not title or not text or len(text) > MAX_LEN:
        messages.error(request, "Shablon nomi va matni kerak.")
    else:
        tpl = MessageTemplate.objects.filter(id=request.POST.get('id') or 0).first()
        if tpl:
            tpl.title, tpl.text, tpl.category = title, text, category
            tpl.save()
        else:
            MessageTemplate.objects.create(title=title, text=text, category=category)
        messages.success(request, f"Shablon saqlandi: {title}")
    return redirect(request.POST.get('next') or '/dashboard/xabar/')


@login_required
@require_POST
def template_delete(request, template_id):
    _super(request)
    get_object_or_404(MessageTemplate, id=template_id).delete()
    messages.success(request, "Shablon o'chirildi.")
    return redirect('/dashboard/xabar/')
