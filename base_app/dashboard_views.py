from django.shortcuts import render, redirect
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.decorators import login_required
from datetime import timedelta
from django.utils import timezone
from django.db.models import Count, Q, Sum
from django.core.paginator import Paginator

from .models import Student, FollowUp, CallHistory, PaymentPlan, Payment, Course, ExamCheck, Expense, StaffTelegram
from book_shop.models import Order as BookOrder


def logout_view(request):
    auth_logout(request)
    return redirect('/accounts/login/')


@login_required
def home(request):
    from .context_processors import home_url
    return redirect(home_url(request.user))


def _pick_course(request):
    """Dashboard doim bitta kurs bo'yicha: ?course=<id>, bo'lmasa eng yangi operator-tizimi kursi."""
    from .course_ctx import resolve
    courses = list(Course.objects.filter(support_enabled=True).order_by('-is_active', '-id'))
    if not request.user.is_superuser:
        mine = set(request.user.operator_profile.assigned_groups.values_list('course_id', flat=True)) \
            if hasattr(request.user, 'operator_profile') else set()
        courses = [c for c in courses if c.id in mine]
    raw = resolve(request, 'course')
    course = next((c for c in courses if str(c.id) == raw), None)
    if not course and courses:
        # standart: eng ko'p guruhli faol kurs (bo'sh sinov kursi ochilib qolmasin)
        course = max(courses, key=lambda c: (c.is_active, c.groups.count()))
    return course, courses


def _pick_topic(request, topics):
    return next((t for t in topics if str(t.id) == request.GET.get('topic')), topics[0] if topics else None)


@login_required
def dashboard(request):
    from . import dashboard_data as data
    from .models import BulkMessage, HelpTask, SupportMessage
    from .support import user_role

    if user_role(request.user) == 'teacher':
        return redirect('/vazifalar/')
    is_super = request.user.is_superuser
    course, courses = _pick_course(request)
    if not course:
        return render(request, 'dashboard/home.html', {'courses': courses, 'is_super': is_super})

    now = timezone.localtime()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    groups = list(data.scope_groups(request.user, course).prefetch_related('operators__user'))
    topics = data.course_topics(course)
    topic = _pick_topic(request, topics)

    from .payment_stats import UNCLEAR, course_buckets, ids_in, summarize
    bk = course_buckets(course)          # bitta marta hisoblanadi — barcha plitkalar bir xil manbadan

    def count(key):
        return data.students_for(key, request.user, course, topic, buckets=bk).count()

    ctx = {
        'course': course, 'courses': courses, 'is_super': is_super,
        'topics': topics, 'topic': topic, 'group_count': len(groups),
        'n_all': count('all'), 'n_active': count('b_active'), 'n_free': count('b_free'),
        'n_removed': count('b_removed'), 'n_registered': count('b_registered'), 'n_unclear': count('b_unclear'),
        'n_reg_in': count('b_reg_in'), 'n_reg_left': count('b_reg_left'), 'n_reg_never': count('b_reg_never'), 'n_grace': count('b_grace'),
        'n_returning': count('returning'), 'n_new': count('new'),
        'n_nogroup': count('nogroup'),
    }
    if topic:
        n_done, n_missing = count('done'), count('missing')
        total = n_done + n_missing
        ctx.update(n_done=n_done, n_missing=n_missing,
                   percent=round(n_done * 100 / total) if total else 0,
                   group_rows=data.group_rows(course, groups, topic))
        if not is_super:
            ctx['missing_preview'] = (data.students_for('missing', request.user, course, topic)
                                      .prefetch_related('groups').order_by('full_name')[:15])

    mine = data.students_for('all', request.user, course)
    ctx['unread'] = SupportMessage.objects.filter(
        direction='in', is_read=False, student__in=mine.values('id')).values('student').distinct().count()
    tasks = HelpTask.objects.filter(status__in=('new', 'in_progress'))
    ctx['open_tasks'] = tasks.count() if is_super else tasks.filter(created_by=request.user).count()
    calls_today = CallHistory.objects.filter(called_at__gte=today_start, student__in=mine.values('id'))
    ctx['today_calls'] = calls_today.count()

    if is_super:
        expenses = Expense.objects.filter(spent_at__year=now.year, spent_at__month=now.month, course=course)
        unclear_ids = ids_in(bk, UNCLEAR)    # noaniqlar puli hisobga kirmaydi
        month_income = Payment.objects.filter(
            plan__course=course, paid_at__year=now.year, paid_at__month=now.month).exclude(plan__student_id__in=unclear_ids)
        ctx.update(
            money=summarize(bk),
            n_not_returned=count('not_returned'),
            month_income=month_income.aggregate(s=Sum('amount'))['s'] or 0,
            expense_month_total=expenses.aggregate(s=Sum('amount'))['s'] or 0,
            income_rows=data.monthly_income(course, exclude_students=unclear_ids),
            operator_stats=calls_today.values('operator__username', 'operator__first_name', 'operator__last_name')
                .annotate(count=Count('id')).order_by('-count'),
            bulk_jobs=BulkMessage.objects.all()[:3],
            book_orders_paid=BookOrder.objects.filter(status='paid').count(),
        )
        from . import adaptive_top
        ctx['adaptive_top'] = adaptive_top.get_adaptive_top_students(page=1, page_size=5)
    return render(request, 'dashboard/home.html', ctx)


@login_required
def adaptive_top_list(request):
    """70% bo'lim — vaqtini kamaytirgan BARCHA talabalar, tartib raqami bilan, sahifalab."""
    from django.http import Http404
    if not request.user.is_superuser:
        raise Http404
    from . import adaptive_top
    try:
        page = max(1, int(request.GET.get('page', 1)))
    except (TypeError, ValueError):
        page = 1
    data = adaptive_top.get_adaptive_top_students(page=page, page_size=50)
    students = data.get('students') or []
    start = (data.get('page', 1) - 1) * data.get('page_size', 50)
    rows = [{'tartib': start + i + 1, **s} for i, s in enumerate(students)]
    return render(request, 'dashboard/adaptive_top.html', {
        'bolim': data.get('bolim'),
        'rows': rows,
        'page': data.get('page', 1),
        'total_pages': data.get('total_pages', 0),
        'total': data.get('total', 0),
    })


@login_required
def dashboard_list(request):
    """Dashboarddagi raqam bosilganda ochiladigan ro'yxat (guruh filtri, qidiruv, CSV, ommaviy xabar)."""
    import csv
    from django.http import Http404, HttpResponse
    from . import dashboard_data as data
    from .support import user_role

    if user_role(request.user) == 'teacher':
        return redirect('/vazifalar/')
    key = request.GET.get('f', 'all')
    course, courses = _pick_course(request)
    if key not in data.LIST_LABELS or not course:
        raise Http404
    groups = list(data.scope_groups(request.user, course))
    topics = data.course_topics(course)
    topic = _pick_topic(request, topics)
    from .models import AttendanceSession
    sess = AttendanceSession.objects.filter(id=request.GET.get('session') or 0).first()
    qs = data.students_for(key, request.user, course, topic, sess)

    group_id = request.GET.get('group', '')
    if group_id.isdigit() and any(g.id == int(group_id) for g in groups):
        qs = qs.filter(groups__id=int(group_id))
    q = request.GET.get('q', '').strip()
    if q:
        from .student_views import _search
        qs = _search(qs, q)
    qs = data._money(qs, course) if 'plan_total' not in qs.query.annotations else qs
    qs = qs.prefetch_related('groups').order_by('full_name', 'id')

    if request.GET.get('export') and request.user.is_superuser:
        resp = HttpResponse(content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = f'attachment; filename="{key}.csv"'
        resp.write('\ufeff')
        w = csv.writer(resp)
        w.writerow(['F.I.Sh', 'Telefon', "Qo'shimcha telefon", 'Guruh', 'Reja', "To'lagan"])

        def safe(v):  # Excel formula sifatida bajarmasin
            return "'" + v if v[:1] in ('=', '@', '-', '+') and not v[1:].isdigit() else v

        for s in qs:
            w.writerow([safe(s.full_name), s.phone, s.phone2, ', '.join(g.name for g in s.groups.all()),
                        s.plan_total if s.has_plan else '', s.paid_total])
        return resp

    params = request.GET.copy()
    params.pop('page', None)
    params['course'] = course.id
    return render(request, 'dashboard/list.html', {
        'page': Paginator(qs, 50).get_page(request.GET.get('page')),
        'key': key, 'label': data.LIST_LABELS[key], 'course': course, 'topics': topics, 'topic': topic,
        'groups': groups, 'group_id': group_id, 'q': q, 'qs': params.urlencode(),
        'is_super': request.user.is_superuser,
        'default_text': (f"Assalomu alaykum! Siz «{topic.title}» vazifasini hali topshirmadingiz. "
                         "Iltimos, bot orqali topshiring." if key == 'missing' and topic else ''),
    })


@login_required
def dashboard_bulk_send(request):
    """Faqat superadmin: ko'rib turilgan (filtrlangan) ro'yxatga bot orqali xabar yuborish."""
    from django.contrib import messages
    from django.core.exceptions import PermissionDenied
    from django.http import QueryDict
    from . import dashboard_data as data
    from .models import BulkMessage

    if not request.user.is_superuser:
        raise PermissionDenied
    if request.method != 'POST':
        return redirect('/dashboard/')
    params = QueryDict(request.POST.get('qs', ''))
    back = '/dashboard/royxat/?' + params.urlencode()
    text = (request.POST.get('text') or '').strip()
    key = params.get('f', '')
    course = Course.objects.filter(support_enabled=True, id=params.get('course') or 0).first()
    if not text or len(text) > 4000 or not course or key not in data.LIST_LABELS:
        messages.error(request, "Xabar matni bo'sh yoki juda uzun (4000 belgigacha).")
        return redirect(back)

    topics = data.course_topics(course)
    topic = next((t for t in topics if str(t.id) == params.get('topic')), topics[0] if topics else None)
    from .models import AttendanceSession
    sess = AttendanceSession.objects.filter(id=params.get('session') or 0).first()
    qs = data.students_for(key, request.user, course, topic, sess)
    if params.get('group', '').isdigit():
        qs = qs.filter(groups__id=int(params['group']))
    if params.get('q', '').strip():
        from .student_views import _search
        qs = _search(qs, params['q'])
    ids = list(qs.filter(bot_blocked_at__isnull=True).values_list('id', flat=True).distinct())
    title = data.LIST_LABELS[key] + (f" · {topic.title}" if key in ('missing', 'done') and topic else '')
    from .bulk import start_job
    job, err = start_job(request.user, title, text, ids, course)
    if err:
        messages.error(request, err)
    else:
        messages.success(request, f"{len(ids)} kishiga yuborish boshlandi. Jarayonni bosh sahifada kuzating.")
    return redirect(back)


@login_required
def call_history(request):
    if not request.user.is_superuser:
        return redirect('/followup/')

    from django.contrib.auth.models import User
    from django.db.models import Q

    from .course_ctx import resolve, support_course_chips
    course_val = resolve(request, 'course')
    course = next((c for c in support_course_chips() if str(c.id) == course_val), None)
    cq = (Q(student__groups__course=course) | Q(student__registered_course=course)) if course else Q()

    operator_id = request.GET.get('operator_id', '')
    result_filter = request.GET.get('result', '')
    date_filter = request.GET.get('date', '')
    search_q = request.GET.get('q', '').strip().lower()
    page_num = request.GET.get('page', 1)

    now = timezone.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = today_start - timedelta(days=today_start.weekday())

    # Operator statistikasi (filtrsiz, umumiy)
    from django.db.models import Count as DjCount
    op_stats_qs = (
        CallHistory.objects.filter(cq)
        .values('operator__id', 'operator__username', 'operator__first_name', 'operator__last_name')
        .annotate(
            today=DjCount('id', filter=Q(called_at__gte=today_start), distinct=True),
            this_week=DjCount('id', filter=Q(called_at__gte=week_start), distinct=True),
            total=DjCount('id', distinct=True),
            answered=DjCount('id', filter=Q(result='answered'), distinct=True),
            not_answered=DjCount('id', filter=Q(result='not_answered'), distinct=True),
        )
        .filter(total__gt=0)
        .order_by('-total')
    )
    op_stats = list(op_stats_qs)

    qs = CallHistory.objects.filter(cq).distinct().select_related('student', 'operator').order_by('-called_at')

    if operator_id:
        qs = qs.filter(operator_id=operator_id)
    if result_filter:
        qs = qs.filter(result=result_filter)
    if date_filter:
        try:
            from datetime import datetime
            d = datetime.strptime(date_filter, '%Y-%m-%d').date()
            qs = qs.filter(called_at__date=d)
        except ValueError:
            pass
    if search_q:
        qs = qs.filter(student__full_name__icontains=search_q)

    operators = User.objects.filter(is_staff=True).order_by('username')
    paginator = Paginator(qs, 50)
    page = paginator.get_page(page_num)

    return render(request, 'dashboard/call_history.html', {
        'page': page,
        'paginator': paginator,
        'operators': operators,
        'op_stats': op_stats,
        'selected_operator': operator_id,
        'result_filter': result_filter,
        'date_filter': date_filter,
        'result_choices': CallHistory.RESULT_CHOICES,
        'total_count': qs.count(),
        'course': course, 'courses': support_course_chips(),
    })


@login_required
def delete_student(request, student_id):
    if not request.user.is_superuser:
        from django.http import JsonResponse
        return JsonResponse({'ok': False, 'error': 'Ruxsat yo\'q'}, status=403)
    if request.method != 'POST':
        from django.http import JsonResponse
        return JsonResponse({'ok': False}, status=405)

    from django.shortcuts import get_object_or_404
    from django.http import JsonResponse
    student = get_object_or_404(Student, id=student_id)
    name = student.full_name
    student.delete()
    return JsonResponse({'ok': True, 'name': name})
