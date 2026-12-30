"""Superadmin: xodimlar ish statistikasi va oylik hisob (WorkLog asosida), stavkalar."""
import csv
from datetime import date, timedelta

from django.contrib import messages
from django.db import transaction
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db.models import Avg, Count, F, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import (CallHistory, Course, Employee, Expense, ExpenseCategory, HelpTask, Payment, PayRate,
                     SupportMessage, StaffPayout, WorkLog)
from .support import support_students, user_role

ROLE_LABEL = {'super': "Superadmin", 'teacher': "Ustoz", 'operator': "Operator"}


def _superadmin(view):
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.is_superuser:
            return redirect('/')
        return view(request, *args, **kwargs)
    wrapper.__name__ = view.__name__
    return login_required(wrapper)


def _period(request):
    """?preset=this|last yoki ?from=YYYY-MM-DD&to=YYYY-MM-DD → (from, to, preset). Standart — joriy oy."""
    today = timezone.localdate()
    preset = request.GET.get('preset', '')
    month = request.GET.get('month', '')
    if month:
        try:
            y, m = (int(x) for x in month.split('-'))
            start = date(y, m, 1)
            end = (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
            return start, end, 'month'
        except (ValueError, TypeError):
            pass
    try:
        start = date.fromisoformat(request.GET['from'])
        end = date.fromisoformat(request.GET['to'])
        preset = 'custom'
    except (KeyError, ValueError):
        if preset == 'last':
            end = today.replace(day=1) - timedelta(days=1)
            start = end.replace(day=1)
        else:
            preset = 'this'
            start, end = today.replace(day=1), today
    if start > end:
        start, end = end, start
    return start, end, preset


def support_courses():
    return Course.objects.filter(support_enabled=True).order_by('-id')


def _course_param(request):
    """?course=<id> | all. Berilmasa — eng yangi support kurs (o'tgan kurslar aralashmasin)."""
    from .course_ctx import resolve
    courses = list(support_courses())
    raw = resolve(request, 'course')
    for c in courses:
        if str(c.id) == raw:
            return c, courses
    return None, courses


def staff_stats_rows(start, end, course=None):
    """Har bir xodim bo'yicha davr statistikasi (support kurs talabalari; course berilsa — faqat shu kurs)."""
    students = support_students()
    if course:
        students = students.filter(Q(groups__course=course) | Q(registered_course=course)).distinct()
    students = students.values('id')
    logs = WorkLog.objects.filter(work_date__range=(start, end))
    if course:
        logs = logs.filter(student__in=students)

    def by_user(qs, key, **agg):
        return {r[key]: r for r in qs.values(key).annotate(**agg)}

    work = by_user(
        logs, 'user',
        total=Sum('amount', filter=Q(rejected=False)),
        contact=Count('id', filter=Q(action='contact', rejected=False)),
        flagged=Count('id', filter=Q(flagged=True, rejected=False)),
        rejected=Count('id', filter=Q(rejected=True)),
    )
    calls = by_user(
        CallHistory.objects.filter(called_at__date__range=(start, end), student__in=students), 'operator',
        answered=Count('id', filter=Q(result__in=('answered', 'callback'))),
        unanswered=Count('id', filter=~Q(result__in=('answered', 'callback'))),
    )
    chats = by_user(
        SupportMessage.objects.filter(direction='out', delivery='ok', sender__isnull=False,
                                      created_at__date__range=(start, end),
                                      **({'student__in': students} if course else {})), 'sender',
        msgs=Count('id'), students=Count('student', distinct=True),
    )
    payments = by_user(
        Payment.objects.filter(created_at__date__range=(start, end), entered_by__isnull=False,
                               plan__course__support_enabled=True,
                               **({'plan__course': course} if course else {})), 'entered_by',
        pay_count=Count('id'), pay_sum=Sum('amount'),
    )
    task_scope = {'student__in': students} if course else {}
    created = by_user(HelpTask.objects.filter(created_at__date__range=(start, end), **task_scope), 'created_by',
                      tasks_created=Count('id'))
    closed = by_user(
        HelpTask.objects.filter(status='closed', closed_at__date__range=(start, end), **task_scope), 'assigned_to',
        tasks_closed=Count('id'), avg_close=Avg(F('closed_at') - F('created_at')),
    )

    user_ids = set(work) | set(calls) | set(chats) | set(payments) | set(created) | set(closed)
    user_ids.discard(None)
    users = User.objects.filter(
        Q(id__in=user_ids) | Q(is_active=True, operator_profile__isnull=False)
        | Q(is_active=True, teacher_profile__isnull=False)
        | Q(is_active=True, salary__fixed_monthly__gt=0)
    ).distinct().order_by('first_name', 'username')

    from .models import StaffSalary
    fixed_map = dict(StaffSalary.objects.filter(fixed_monthly__gt=0).values_list('user_id', 'fixed_monthly'))
    months = (end.year - start.year) * 12 + end.month - start.month + 1
    rows = []
    for u in users:
        w, c, ch = work.get(u.id, {}), calls.get(u.id, {}), chats.get(u.id, {})
        p, cr, cl = payments.get(u.id, {}), created.get(u.id, {}), closed.get(u.id, {})
        avg = cl.get('avg_close')
        rows.append({
            'user': u,
            'name': u.get_full_name() or u.username,
            'role': ROLE_LABEL[user_role(u)],
            'calls_answered': c.get('answered', 0),
            'calls_unanswered': c.get('unanswered', 0),
            'chat_students': ch.get('students', 0),
            'chat_msgs': ch.get('msgs', 0),
            'contact_units': w.get('contact', 0),
            'pay_count': p.get('pay_count', 0),
            'pay_sum': p.get('pay_sum') or 0,
            'tasks_created': cr.get('tasks_created', 0),
            'tasks_closed': cl.get('tasks_closed', 0),
            'avg_close_hours': round(avg.total_seconds() / 3600, 1) if avg else None,
            'flagged': w.get('flagged', 0),
            'rejected': w.get('rejected', 0),
            'work_total': w.get('total') or 0,
            'fixed': fixed_map.get(u.id, 0) * months,
            'total': (w.get('total') or 0) + fixed_map.get(u.id, 0) * months,
        })
    rows.sort(key=lambda r: (-r['total'], r['name']))
    month = start.replace(day=1)
    if (end.year, end.month) == (start.year, start.month):
        payouts = {p.user_id: p for p in StaffPayout.objects.filter(month=month, course=course)}
    else:
        payouts = {}
    for r in rows:
        r['payout'] = payouts.get(r['user'].id)
    return rows


NUM_KEYS = ('calls_answered', 'calls_unanswered', 'chat_students', 'chat_msgs', 'contact_units',
            'pay_count', 'pay_sum', 'tasks_created', 'tasks_closed', 'flagged', 'rejected', 'fixed', 'total')


@_superadmin
def staff_stats(request):
    start, end, preset = _period(request)
    course, courses = _course_param(request)
    rows = staff_stats_rows(start, end, course)
    totals = {k: sum(r[k] for r in rows) for k in NUM_KEYS}
    rates = [(r, r.get_action_display()) for r in PayRate.objects.order_by('id')]
    return render(request, 'stats/staff.html', {
        'rows': rows, 'totals': totals,
        'single_month': (end.year, end.month) == (start.year, start.month),
        'month_str': f"{start:%Y-%m}", 'course_id_str': str(course.id) if course else 'all',
        'today': timezone.localdate(), 'start': start, 'end': end, 'preset': preset,
        'period_qs': f"from={start.isoformat()}&to={end.isoformat()}&course={course.id if course else 'all'}",
        'course': course, 'courses': courses,
        'period_qs_nocourse': f"from={start.isoformat()}&to={end.isoformat()}",
        'rates': rates,
    })


@_superadmin
def staff_stats_detail(request, user_id):
    start, end, preset = _period(request)
    user = get_object_or_404(User, id=user_id)
    course, _ = _course_param(request)
    logs = (
        WorkLog.objects.filter(user=user, work_date__range=(start, end))
        .select_related('student', 'call', 'task', 'payment').order_by('-created_at')
    )
    if course:
        logs = logs.filter(Q(student__groups__course=course) | Q(student__registered_course=course)).distinct()
    only = request.GET.get('only', '')
    if only == 'flagged':
        logs = logs.filter(flagged=True)
    summary = logs.aggregate(
        total=Sum('amount', filter=Q(rejected=False)),
        cnt=Count('id', filter=Q(rejected=False)),
        flagged=Count('id', filter=Q(flagged=True, rejected=False)),
    )
    return render(request, 'stats/staff_detail.html', {
        'staff': user, 'name': user.get_full_name() or user.username, 'role': ROLE_LABEL[user_role(user)],
        'logs': logs[:500], 'summary': summary, 'start': start, 'end': end, 'only': only,
        'course': course,
        'period_qs': f"from={start.isoformat()}&to={end.isoformat()}&course={course.id if course else 'all'}",
    })


@_superadmin
@require_POST
def worklog_toggle_reject(request, log_id):
    log = get_object_or_404(WorkLog, id=log_id)
    log.rejected = not log.rejected
    log.save(update_fields=['rejected'])
    return JsonResponse({'ok': True, 'rejected': log.rejected})


@_superadmin
@require_POST
def pay_rates_update(request):
    """Stavkalarni yangilaydi — faqat bundan keyingi ishlarga ta'sir qiladi."""
    changed = []
    for rate in PayRate.objects.all():
        raw = (request.POST.get(f'rate_{rate.action}') or '').replace(' ', '')
        if not raw.isdigit():
            continue
        amount = int(raw)
        if amount != rate.amount:
            rate.amount, rate.updated_by = amount, request.user
            rate.save(update_fields=['amount', 'updated_by', 'updated_at'])
            changed.append(f"{rate.get_action_display()}: {amount:,} so'm")
    if changed:
        messages.success(request, "Stavkalar yangilandi (keyingi ishlardan boshlab): " + "; ".join(changed))
    return redirect(f"/statistika/xodimlar/?{request.POST.get('period_qs', '')}")


def _csv_response(filename):
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="{filename}"'
    resp.write('﻿')  # BOM — Excel UTF-8 (o'zbek harflari) ni to'g'ri ochishi uchun
    return resp


@_superadmin
def staff_stats_export(request):
    """?kind=summary (xodimlar bo'yicha) | detail (har bir ish yozuvi). Excel ';' ajratgich bilan ochadi."""
    start, end, _ = _period(request)
    course, _courses = _course_param(request)
    period = f"{start:%Y%m%d}-{end:%Y%m%d}" + (f"_{course.code}" if course else '')
    if request.GET.get('kind') == 'detail':
        resp = _csv_response(f"ish_yozuvlari_{period}.csv")
        w = csv.writer(resp, delimiter=';')
        w.writerow(['Sana', 'Xodim', 'Ish turi', 'Talaba', 'Summa', 'Shubhali', 'Sabab', 'Rad etilgan'])
        logs = (WorkLog.objects.filter(work_date__range=(start, end))
                .select_related('user', 'student').order_by('user__username', 'work_date'))
        if course:
                logs = logs.filter(Q(student__groups__course=course) | Q(student__registered_course=course)).distinct()
        for log in logs:
            w.writerow([
                log.work_date.strftime('%d.%m.%Y'), log.user.get_full_name() or log.user.username,
                log.get_action_display(), log.student.full_name if log.student else '',
                log.amount, 'ha' if log.flagged else '', log.flag_reason, 'ha' if log.rejected else '',
            ])
        return resp

    resp = _csv_response(f"xodimlar_oylik_{period}.csv")
    w = csv.writer(resp, delimiter=';')
    w.writerow([f"Davr: {start:%d.%m.%Y} — {end:%d.%m.%Y}", f"Kurs: {course.name if course else 'Barcha kurslar'}"])
    w.writerow(['Xodim', 'Rol', "Qo'ng'iroq (javob berdi)", "Qo'ng'iroq (javobsiz)", 'Chatda talabalar',
                'Chat xabarlari', 'Haqli kunlik ishlar', "Biriktirgan to'lovlar", "To'lovlar summasi",
                "Ustozga yo'naltirgan", 'Yopgan vazifalar', "O'rtacha yopish (soat)", 'Shubhali', 'Rad etilgan',
                "Belgilangan oylik", "Hisoblangan summa (so'm)"])
    for r in staff_stats_rows(start, end, course):
        w.writerow([r['name'], r['role'], r['calls_answered'], r['calls_unanswered'], r['chat_students'],
                    r['chat_msgs'], r['contact_units'], r['pay_count'], r['pay_sum'], r['tasks_created'],
                    r['tasks_closed'], r['avg_close_hours'] if r['avg_close_hours'] is not None else '',
                    r['flagged'], r['rejected'], r['fixed'], r['total']])
    return resp


def _payout_scope(request):
    """POST: user_id, month=YYYY-MM, course (id|all) → (user, month_date, course|None)."""
    user = get_object_or_404(User, id=request.POST.get('user_id'))
    try:
        y, m = (int(x) for x in request.POST.get('month', '').split('-'))
        month = date(y, m, 1)
    except (ValueError, TypeError):
        return None
    cid = request.POST.get('course_id', '')
    course = Course.objects.filter(id=cid).first() if cid.isdigit() else None
    return user, month, course


@_superadmin
@require_POST
def payout_save(request):
    """Xodimga ma'lum oy uchun oylik to'langanini belgilaydi/yangilaydi + Xarajatlarga yozadi."""
    scope = _payout_scope(request)
    back = request.POST.get('back') or '/statistika/xodimlar/'
    if not scope:
        messages.error(request, "Oy noto'g'ri.")
        return redirect(back)
    user, month, course = scope
    raw = (request.POST.get('amount') or '').replace(' ', '')
    if not raw.isdigit() or int(raw) <= 0:
        messages.error(request, "Summani to'g'ri kiriting.")
        return redirect(back)
    amount = int(raw)
    try:
        paid_at = date.fromisoformat(request.POST.get('paid_at') or '')
    except ValueError:
        paid_at = timezone.localdate()
    note = (request.POST.get('note') or '').strip()[:255]
    calculated = int(request.POST.get('calculated') or 0) if (request.POST.get('calculated') or '0').isdigit() else 0
    name = user.get_full_name() or user.username
    category, _ = ExpenseCategory.objects.get_or_create(name='Oylik')
    employee, _ = Employee.objects.get_or_create(full_name=name)
    exp_note = f"{name} — {month:%m.%Y} oyligi" + (f" · {note}" if note else '')
    with transaction.atomic():
        payout = StaffPayout.objects.filter(user=user, month=month, course=course).first()
        if payout:
            payout.amount, payout.paid_at, payout.note, payout.calculated = amount, paid_at, note, calculated
            exp = payout.expense
            if exp:
                exp.amount, exp.spent_at, exp.note = amount, paid_at, exp_note
                exp.save(update_fields=['amount', 'spent_at', 'note'])
            else:
                payout.expense = Expense.objects.create(category=category, employee=employee, course=course,
                    amount=amount, spent_at=paid_at, note=exp_note, created_by=request.user)
            payout.save()
        else:
            exp = Expense.objects.create(category=category, employee=employee, course=course, amount=amount,
                                         spent_at=paid_at, note=exp_note, created_by=request.user)
            StaffPayout.objects.create(user=user, month=month, course=course, amount=amount, calculated=calculated,
                                       paid_at=paid_at, note=note, expense=exp, created_by=request.user)
    messages.success(request, f"{name}: {month:%m.%Y} oyligi {amount:,} so'm to'langan deb belgilandi (Xarajatlarga yozildi).")
    return redirect(back)


@_superadmin
@require_POST
def payout_delete(request):
    scope = _payout_scope(request)
    back = request.POST.get('back') or '/statistika/xodimlar/'
    if scope:
        user, month, course = scope
        payout = StaffPayout.objects.filter(user=user, month=month, course=course).first()
        if payout:
            with transaction.atomic():
                if payout.expense_id:
                    payout.expense.delete()
                payout.delete()
            messages.success(request, "To'lov belgisi olib tashlandi (xarajat ham o'chirildi).")
    return redirect(back)
