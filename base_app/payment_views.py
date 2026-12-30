import json
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.http import JsonResponse
from django.utils import timezone
from django.db.models import Sum, Count, Q
from django.core.paginator import Paginator

from .models import Student, Course, Group, PaymentPlan, Payment

PAGE_SIZE = 25


def _superadmin_required(func):
    from functools import wraps
    @wraps(func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.is_superuser:
            from django.contrib.auth.views import redirect_to_login
            return redirect_to_login(request.get_full_path())
        return func(request, *args, **kwargs)
    return wrapper


def _plan_summary(plan):
    payments = list(plan.payments.all())
    paid = sum(p.amount for p in payments)
    remaining = max(0, plan.total_amount - paid)
    if paid == 0:
        status = 'unpaid'
    elif paid >= plan.total_amount:
        status = 'complete'
    else:
        status = 'partial'
    return {'paid': paid, 'remaining': remaining, 'status': status, 'payments': payments}


@_superadmin_required
def payment_list(request):
    from .course_ctx import resolve
    cv = resolve(request, 'course_id')
    course_id = cv if cv.isdigit() else ''
    group_id = request.GET.get('group_id', '')
    status_filter = request.GET.get('status', '')
    search_q = request.GET.get('q', '').strip().lower()
    page_num = request.GET.get('page', 1)

    # ?arxiv=1 — yopilgan (is_active=False) kurslarni ham ko'rsatadi
    show_archive = request.GET.get('arxiv') == '1'
    courses = Course.objects.all().order_by('name') if show_archive else Course.objects.filter(is_active=True).order_by('name')
    groups_qs = Group.objects.all() if show_archive else Group.objects.filter(course__is_active=True)
    groups_qs = groups_qs.order_by('name')
    if course_id:
        groups_qs = groups_qs.filter(course_id=course_id)
    groups = list(groups_qs)

    # Har bir kurs talabalari BITTA guruhga ajratiladi (payment_stats): aktiv / chiqarilgan /
    # ro'yxatdan o'tgan-to'lamagan / noaniq. Statistika va ro'yxat shu manbadan — sonlar doim mos.
    from .payment_stats import (ACTIVE, REMOVED, REGISTERED, UNCLEAR, FREE, GRACE, REG_IN, REG_LEFT, REG_NEVER, course_buckets,
                                summarize, removed_at)
    target_courses = [c for c in courses if not course_id or str(c.id) == course_id]
    group_ids_by_course = {}
    for g in Group.objects.filter(course__in=target_courses).select_related('course'):
        group_ids_by_course.setdefault(g.course_id, []).append(g)
    group_students = None
    if group_id:
        group_students = set(Student.groups.through.objects.filter(group_id=group_id).values_list('student_id', flat=True))

    per_course = []   # (course, buckets, stats)
    all_rows = []
    for c in target_courses:
        buckets = course_buckets(c)
        per_course.append((c, buckets, summarize(buckets)))
        students = {s.id: s for s in Student.objects.filter(id__in=buckets).prefetch_related('groups')}
        for sid, b in buckets.items():
            st = students.get(sid)
            if not st:
                continue
            if group_students is not None and sid not in group_students:
                continue
            if search_q and search_q not in st.full_name.lower() and search_q not in (st.telegram_id or '').lower():
                continue
            plan = b['plan']
            paid = b['paid']
            summary = {'paid': paid, 'remaining': max(0, plan.total_amount - paid) if plan else 0,
                       'bucket': b['bucket'], 'reason': b['reason'], 'free': b['free']}
            all_rows.append({
                'student': st, 'course': c, 'groups_list': [g for g in st.groups.all() if g.course_id == c.id],
                'plan': plan, 'summary': summary, 'bucket': b['bucket'], 'reason': b['reason'], 'free': b['free'],
                'url': (f"/talabalar/{st.id}/?course={c.id}#tolov-{c.id}" if b['bucket'] == REGISTERED and c.support_enabled
                        else f"/payments/{st.id}/?course_id={c.id}"),
                'removed_at': removed_at(b['membership']) if b['bucket'] == REMOVED else None, 'sub': b['sub'], 'grace': b['grace'],
            })
    all_rows.sort(key=lambda r: (r['student'].full_name or '').lower())

    def _match(r):
        if not status_filter:
            return True
        if status_filter == FREE:
            return r['bucket'] == ACTIVE and r['free']
        if status_filter == GRACE:
            return bool(r['grace'])
        if status_filter in (REG_IN, REG_LEFT, REG_NEVER):
            return r['sub'] == status_filter
        return r['bucket'] == status_filter
    rows = [r for r in all_rows if _match(r)]

    # Umumiy statistika (tanlangan kurs(lar) bo'yicha, guruh/qidiruvdan qat'i nazar)
    stats = {k: sum(st[k] for _, _, st in per_course) for k in
             (ACTIVE, REMOVED, REGISTERED, UNCLEAR, FREE, 'total', REG_IN, REG_LEFT, REG_NEVER, GRACE, 'received', 'received_removed', 'unclear_paid', 'expected', 'remaining')}
    course_stats = None
    if not course_id:
        course_stats = []
        for c, _, st in per_course:
            item = dict(st)
            item['course'] = c
            course_stats.append(item)

    def qs_for_status(status_value):
        params = base_params.copy()
        if status_value:
            params['status'] = status_value
        return params.urlencode()

    base_params = request.GET.copy()
    base_params.pop('status', None)
    base_params.pop('page', None)
    stat_links = {k: qs_for_status(v) for k, v in
                  (('all', None), ('active', ACTIVE), ('free', FREE), ('removed', REMOVED),
                   ('registered', REGISTERED), ('unclear', UNCLEAR),
                   ('reg_in', REG_IN), ('reg_left', REG_LEFT), ('reg_never', REG_NEVER), ('grace', GRACE))}

    paginator = Paginator(rows, PAGE_SIZE)
    page = paginator.get_page(page_num)

    return render(request, 'payment/list.html', {
        'rows': page.object_list,
        'page': page,
        'paginator': paginator,
        'courses': courses,
        'groups': groups,
        'selected_course_id': course_id,
        'selected_group_id': group_id,
        'status_filter': status_filter,
        'show_archive': show_archive,
        'stats': stats,
        'total_students': len(rows),
        'stat_links': stat_links,
        'course_stats': course_stats,
    })


@_superadmin_required
def payment_detail(request, student_id):
    student = get_object_or_404(Student.objects.prefetch_related('groups__course'), id=student_id)
    course_id = request.GET.get('course_id', '')

    show_archive = request.GET.get('arxiv') == '1'
    courses_of_student = [g.course for g in student.groups.all() if g.course and (g.course.is_active or show_archive)]
    unique_courses = list({c.id: c for c in courses_of_student}.values())

    selected_course = None
    if course_id:
        selected_course = next((c for c in unique_courses if str(c.id) == str(course_id)), None)
    if not selected_course and unique_courses:
        selected_course = unique_courses[0]

    plan = None
    summary = None
    if selected_course:
        plan = PaymentPlan.objects.filter(student=student, course=selected_course).prefetch_related('payments__entered_by').first()
        if plan:
            summary = _plan_summary(plan)

    return render(request, 'payment/detail.html', {
        'student': student,
        'courses': unique_courses,
        'selected_course': selected_course,
        'plan': plan,
        'summary': summary,
        'today': timezone.now().date(),
    })


@_superadmin_required
@require_POST
def payment_set_plan(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    try:
        body = json.loads(request.body)
        course_id = body['course_id']
        total_amount = int(body['total_amount'])
        note = body.get('note', '').strip()
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Noto\'g\'ri ma\'lumot'}, status=400)

    course = get_object_or_404(Course, id=course_id)
    plan, created = PaymentPlan.objects.get_or_create(
        student=student, course=course,
        defaults={'total_amount': total_amount, 'note': note, 'created_by': request.user}
    )
    if not created:
        plan.total_amount = total_amount
        plan.note = note
        plan.save(update_fields=['total_amount', 'note', 'updated_at'])

    return JsonResponse({'ok': True, 'plan_id': plan.id, 'created': created})


@_superadmin_required
@require_POST
def payment_add(request, plan_id):
    plan = get_object_or_404(PaymentPlan, id=plan_id)
    try:
        body = json.loads(request.body)
        amount = int(body['amount'])
        paid_at = body['paid_at']
        note = body.get('note', '').strip()
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Noto\'g\'ri ma\'lumot'}, status=400)

    from .payment_service import attach_manual_payment, overpay_error
    if amount <= 0:
        return JsonResponse({'ok': False, 'error': "Summa 0 dan katta bo'lishi kerak."}, status=400)
    err = overpay_error(plan, amount)
    if err and not body.get('force'):
        return JsonResponse({'ok': False, 'overpay': True, 'error': err}, status=400)
    payment = attach_manual_payment(plan, amount, paid_at, note, request.user)

    summary = _plan_summary(plan)
    return JsonResponse({
        'ok': True,
        'payment_id': payment.id,
        'paid': summary['paid'],
        'remaining': summary['remaining'],
        'status': summary['status'],
        'access_until': plan.access_until.strftime('%d.%m.%Y') if plan.access_until else None,
    })


@_superadmin_required
@require_POST
def payment_extend_deadline(request, plan_id):
    """Admin studentga to'lovsiz ham qo'shimcha muddat (grace period) beradi —
    shu sanagacha guruh/kanaldan avtomatik chiqarilmaydi."""
    plan = get_object_or_404(PaymentPlan, id=plan_id)
    try:
        body = json.loads(request.body)
        extended_until = body['extended_until']
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Noto\'g\'ri ma\'lumot'}, status=400)

    plan.extended_until = extended_until
    plan.save(update_fields=['extended_until', 'updated_at'])
    deadline = plan.effective_deadline()

    from .bot_utils import notify_student, reactivate_course_membership
    links = reactivate_course_membership(plan)
    if links:
        deadline_str = deadline.strftime('%d.%m.%Y') if deadline else '—'
        notify_student(
            plan.student.telegram_id,
            f"✅ {plan.course.name} kursida sizga qo'shimcha muddat berildi.\n"
            f"📅 Muddat: <b>{deadline_str}</b> gacha\n\n"
            f"✅ Guruh/kanalga qaytadan qo'shilishingiz mumkin:\n" + "\n".join(links),
        )

    return JsonResponse({
        'ok': True,
        'extended_until': plan.extended_until.strftime('%d.%m.%Y'),
        'effective_deadline': deadline.strftime('%d.%m.%Y') if deadline else None,
    })


@_superadmin_required
@require_POST
def payment_delete(request, payment_id):
    payment = get_object_or_404(Payment, id=payment_id)
    plan = payment.plan
    from .payment_service import delete_payment
    delete_payment(payment, request.user)
    summary = _plan_summary(plan)
    return JsonResponse({
        'ok': True,
        'paid': summary['paid'],
        'remaining': summary['remaining'],
        'status': summary['status'],
    })


@_superadmin_required
@require_POST
def payment_bulk_grace(request):
    """Joriy filtrdagi (to'lamagan) talabalarning hammasiga imtiyozli muddat. Xabarlar fon oqimida ketadi."""
    import threading
    from .grace import grant_grace
    from .bot_utils import notify_student
    from .payment_stats import REGISTERED, GRACE, REG_IN, REG_LEFT, REG_NEVER, course_buckets, ids_in
    from django.contrib import messages

    P = request.POST
    course = Course.objects.filter(id=P.get('course_id') or 0).first()
    status = P.get('status', '')
    back = '/payments/?' + '&'.join(f"{k}={P.get(k, '')}" for k in ('course_id', 'group_id', 'status', 'q') if P.get(k))
    if not course or status not in (REG_IN, REG_LEFT, REG_NEVER):
        messages.error(request, "Avval kursni va «to'lamagan» holatlaridan birini tanlang (guruhda turibdi / chiqib ketgan / kirmagan).")
        return redirect(back)
    buckets = course_buckets(course)
    ids = set(ids_in(buckets, status))
    if P.get('group_id'):
        ids &= set(Student.groups.through.objects.filter(group_id=P['group_id']).values_list('student_id', flat=True))
    students = Student.objects.filter(id__in=ids)
    q = (P.get('q') or '').strip().lower()
    outbox, done, failed = [], 0, []
    for st in students:
        if q and q not in st.full_name.lower() and q not in (st.telegram_id or '').lower():
            continue
        if buckets[st.id]['grace']:
            continue   # allaqachon imtiyozda
        ok, res = grant_grace(st, course, P.get('days'), request.user, outbox=outbox)
        if ok:
            done += 1
        else:
            failed.append(res)
            if done == 0 and len(failed) >= 3:
                break   # umumiy xato (kun soni, narx...) — davom etmaymiz
    threading.Thread(target=lambda: [notify_student(t, m) for t, m in outbox], daemon=True).start()
    msg = f"{done} ta talabaga imtiyozli muddat berildi, xabarlar yuborilmoqda."
    if failed:
        msg += f" O'tkazib yuborilgan: {len(failed)} (sabab: {failed[0]})."
    messages.success(request, msg) if done else messages.error(request, msg)
    return redirect(back)
