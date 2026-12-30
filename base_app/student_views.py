"""Operator tizimi (support_enabled kurslar) talabalari: ro'yxat va profil."""
import json
from datetime import date
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Exists, F, IntegerField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .membership import STAGE_LABELS, STATE_LABELS, bulk_states, filter_by_membership, filter_by_stage, paid_courses, student_membership_rows
from .books import BOOK_PERCENT
from .pricing import course_has_tiers, get_tier, price_for, set_tier, suggested_tier, tier_label, tier_options
from .models import BookBonus, CallHistory, Course, Group, HelpTask, Payment, PaymentPlan, Student, SupportMessage
from .pay_bands import BAND_LABELS, band as pay_band, is_overpaid, percent as pay_percent
from .support import staff_can_access, support_students, user_role

PAGE_SIZE = 50

PAYMENT_FILTERS = {
    'under50': "50% dan kam",
    'over50': "50% va undan ko'p",
    'full': "To'liq",
    'overpaid': "⚠️ Ortiqcha to'lagan",
    'noplan': "To'lov rejasi yo'q",
}

CALL_FILTERS = {
    'called': "📞 Qo'ng'iroq qilingan",
    'notcalled': "☎️ Qo'ng'iroq qilinmagan",
    'noanswer': "Ko'tarmagan (oxirgi)",
}


def visible_students(user):
    """Superadmin — barcha support talabalari; operator — faqat o'z guruhlaridagilar."""
    qs = support_students()
    if not user.is_superuser:
        from .support import unassigned_q
        qs = qs.filter(Q(groups__operators__user=user) | unassigned_q()).distinct()
    return qs


def visible_groups(user):
    groups = Group.objects.filter(course__support_enabled=True, course__is_active=True).select_related('course')
    if not user.is_superuser:
        groups = groups.filter(operators__user=user)
    return groups.order_by('course__name', 'name')


def _annotate(qs):
    plan_total = PaymentPlan.objects.filter(
        student=OuterRef('pk'), course__support_enabled=True,
    ).values('student').annotate(s=Sum('total_amount')).values('s')
    paid_total = Payment.objects.filter(
        plan__student=OuterRef('pk'), plan__course__support_enabled=True,
    ).values('plan__student').annotate(s=Sum('amount')).values('s')
    inbound = SupportMessage.objects.filter(student=OuterRef('pk'), direction='in')
    last_call = CallHistory.objects.filter(student=OuterRef('pk')).order_by('-called_at')
    return qs.annotate(
        has_call=Exists(last_call),
        last_call_at=Subquery(last_call.values('called_at')[:1]),
        last_call_result=Subquery(last_call.values('result')[:1]),
        plan_total=Coalesce(Subquery(plan_total, output_field=IntegerField()), Value(0)),
        paid_total=Coalesce(Subquery(paid_total, output_field=IntegerField()), Value(0)),
        has_plan=Exists(PaymentPlan.objects.filter(student=OuterRef('pk'), course__support_enabled=True)),
        unread_count=Coalesce(Subquery(
            inbound.filter(is_read=False).values('student').annotate(c=Count('id')).values('c'),
            output_field=IntegerField(),
        ), Value(0)),
        last_in_at=Subquery(inbound.order_by('-created_at').values('created_at')[:1]),
    )


def _search(qs, q):
    q = q.strip()
    if not q:
        return qs
    digits = ''.join(ch for ch in q if ch.isdigit())
    cond = Q(full_name__icontains=q)
    if digits:
        cond |= Q(telegram_id=digits) | Q(phone__icontains=digits[-9:]) | Q(phone2__icontains=digits[-9:])
    return qs.filter(cond)


@login_required
def student_list(request):
    user = request.user
    # Filtr holati sessiyada saqlanadi: profilga kirib qaytganda (yoki "Talabalar" tabini bosganda)
    # qidiruv/filtr/sahifa yo'qolmasin. "Tozalash" (?reset=1) saqlangan holatni o'chiradi.
    if request.GET.get('reset'):
        request.session.pop('student_list_qs', None)
        return redirect('/talabalar/')
    if not request.GET and request.session.get('student_list_qs'):
        return redirect('/talabalar/?' + request.session['student_list_qs'])

    base = visible_students(user)
    courses = list(paid_courses())
    groups = list(visible_groups(user))

    q = request.GET.get('q', '')
    course_id = request.GET.get('course', '')
    group_id = request.GET.get('group', '')
    state = request.GET.get('state', '')
    pay = request.GET.get('pay', '')
    unread = request.GET.get('unread', '')
    call = request.GET.get('call', '')
    blocked = request.GET.get('blocked', '')
    stage = request.GET.get('stage', '')
    only_active = request.GET.get('active', '1') == '1'  # standart: yoqilgan

    course = next((c for c in courses if str(c.id) == course_id), None)

    qs = _search(base, q)
    if only_active:
        # Kamida bitta faol support kursida guruhi (yoki ro'yxatdan o'tgan kursi) bor talabalar
        qs = qs.filter(
            Q(groups__course__support_enabled=True, groups__course__is_active=True)
            | Q(registered_course__support_enabled=True, registered_course__is_active=True)
        ).distinct()
    if course:
        qs = qs.filter(Q(groups__course=course) | Q(registered_course=course)).distinct()
    if group_id.isdigit() and any(g.id == int(group_id) for g in groups):
        qs = qs.filter(groups__id=int(group_id))

    stage_counts = {k: filter_by_stage(qs, k, course).count() for k in STAGE_LABELS}
    if stage in STAGE_LABELS:
        qs = filter_by_stage(qs, stage, course)

    # A'zolik chiplaridagi sonlar holat filtridan oldingi to'plam bo'yicha
    state_counts = {s: filter_by_membership(qs, s, course).count() for s in STATE_LABELS}
    if state in STATE_LABELS:
        qs = filter_by_membership(qs, state, course)

    qs = _annotate(qs)
    if pay == 'full':
        qs = qs.filter(plan_total__gt=0, paid_total__gte=F('plan_total'))
    elif pay == 'overpaid':
        qs = qs.filter(plan_total__gt=0, paid_total__gt=F('plan_total'))
    elif pay == 'noplan':
        qs = qs.filter(has_plan=False)
    elif pay == 'over50':
        qs = qs.filter(plan_total__gt=0, plan_total__lte=F('paid_total') * 2, paid_total__lt=F('plan_total'))
    elif pay == 'under50':
        qs = qs.filter(has_plan=True, plan_total__gt=F('paid_total') * 2)
    if call == 'called':
        qs = qs.filter(has_call=True)
    elif call == 'notcalled':
        qs = qs.filter(has_call=False)
    elif call == 'noanswer':
        qs = qs.filter(last_call_result='not_answered')
    if unread:
        qs = qs.filter(unread_count__gt=0)
    if blocked:
        qs = qs.filter(bot_blocked_at__isnull=False)

    unread_total = _annotate(base).filter(unread_count__gt=0).count()

    qs = qs.prefetch_related('groups').order_by(
        F('unread_count').desc(), F('last_in_at').desc(nulls_last=True), 'full_name',
    )
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    states = bulk_states([s.id for s in page.object_list])
    for s in page.object_list:
        s.membership_states = states.get(s.id, [])

    params = {k: v for k, v in request.GET.items() if k != 'page' and v}
    request.session['student_list_qs'] = urlencode({k: v for k, v in request.GET.items() if v})
    return render(request, 'students/list.html', {
        'page': page,
        'courses': courses,
        'groups': groups,
        'q': q,
        'course_id': course_id,
        'group_id': group_id,
        'state': state,
        'pay': pay,
        'call': call,
        'call_filters': CALL_FILTERS,
        'unread': unread,
        'blocked': blocked,
        'only_active': only_active,
        'stage': stage,
        'stage_chips': [(k, label, stage_counts[k]) for k, label in STAGE_LABELS.items()],
        'state_chips': [(k, label, state_counts[k]) for k, label in STATE_LABELS.items()],
        'state_label_map': STATE_LABELS,
        'pay_filters': PAYMENT_FILTERS,
        'unread_total': unread_total,
        'qs_no_page': urlencode(params),
        'qs_without': {k: urlencode({kk: vv for kk, vv in params.items() if kk != k}) for k in
                       ('state', 'pay', 'call', 'unread', 'blocked', 'active', 'stage')},
        'is_super': user.is_superuser,
    })



# ────────────────── Profil ──────────────────

def _get_student(request, student_id, operator_only=False):
    """Faqat support kurs talabasi va xodimning unga ruxsati bo'lsa (aks holda 404 —
    boshqa operator talabalari borligini oshkor qilmaymiz). operator_only — to'lov,
    qo'ng'iroq, a'zolik amallari: ustozlarga yopiq."""
    student = get_object_or_404(support_students(), id=student_id)
    if not staff_can_access(request.user, student):
        raise Http404
    if operator_only and user_role(request.user) == 'teacher':
        raise PermissionDenied
    return student


def _body(request):
    try:
        return json.loads(request.body or b'{}')
    except ValueError:
        return {}


@login_required
def student_profile(request, student_id):
    student = _get_student(request, student_id)
    support_courses = list(paid_courses())
    plans = {
        p.course_id: p for p in
        PaymentPlan.objects.filter(student=student, course__support_enabled=True, course__is_active=True)
        .select_related('course').prefetch_related('payments__entered_by')
    }
    payment_blocks = []
    for course in support_courses:
        plan = plans.get(course.id)
        paid = sum(p.amount for p in plan.payments.all()) if plan else 0
        tier = get_tier(student, course)
        payment_blocks.append({
            'tiers': tier_options(course),
            'tier': tier,
            'tier_label': tier_label(tier),
            'free': bool(plan) and plan.total_amount == 0,
            'suggested': suggested_tier(student, course) if tier_options(course) else '',
            'needs_tier': course_has_tiers(course) and not tier and not plan,
            'course': course,
            'plan': plan,
            'paid': paid,
            'remaining': max(0, plan.total_amount - paid) if plan else None,
            'band': pay_band(paid, plan.total_amount) if plan else None,
            'band_label': BAND_LABELS.get(pay_band(paid, plan.total_amount), '') if plan else '',
            'percent': round(pay_percent(paid, plan.total_amount)) if plan else 0,
            'overpaid': bool(plan) and is_overpaid(paid, plan.total_amount),
            'over_amount': max(0, paid - plan.total_amount) if plan else 0,
            'payments': list(plan.payments.all()) if plan else [],
        })

    calls = (
        CallHistory.objects.filter(student=student)
        .select_related('operator').order_by('-called_at')[:20]
    )
    from .support import open_task, teachers_for
    role = user_role(request.user)
    tasks = HelpTask.objects.filter(student=student).select_related('created_by', 'assigned_to')[:20]
    return render(request, 'students/profile.html', {
        'role': role,
        'tasks': tasks,
        'open_task': open_task(student),
        'teachers': teachers_for(request.user) if role != 'teacher' else [],
        'student': student,
        'groups': student.groups.filter(course__is_active=True).select_related('course'),
        'membership_rows': student_membership_rows(student),
        'books': BookBonus.objects.filter(student=student, course__support_enabled=True, course__is_active=True)
                 .select_related('course', 'sent_by', 'confirmed_by'),
        'book_percent': BOOK_PERCENT,
        'payment_blocks': payment_blocks,
        'calls': calls,
        'call_results': CallHistory.RESULT_CHOICES,
        'call_reasons': CallHistory.REASON_CHOICES,
        'pay_methods': [('card', "💳 Plastik"), ('manual', "💵 Naqd / boshqa")],
        'today': timezone.localdate().isoformat(),
        'is_super': request.user.is_superuser,
    })


@login_required
@require_POST
def student_membership_check(request, student_id):
    """getChatMember bilan jonli tekshirib, CourseMembership'ni yangilaydi."""
    from .membership import refresh_membership

    student = _get_student(request, student_id, operator_only=True)
    result = []
    for row in student_membership_rows(student):
        live = refresh_membership(student, row['course'])
        result.append({'course': row['course'].name, 'group': live['in_group'], 'channel': live['in_channel'],
                       'has_group': live['has_group'], 'has_channel': live['has_channel']})
    return JsonResponse({'ok': True, 'rows': result})


@login_required
@require_POST
def student_send_invite(request, student_id):
    """Bir martalik invite linklarni bot orqali yuboradi. Talaba BITTA guruhda va kanallardan
    BIRORTASIDA bo'lishi kerak: operator guruh (group_id) va kanal (channel_id) ni tanlaydi;
    tanlanmasa — talabaning o'z guruhi / kursda yagona kanal bo'lsa o'sha."""
    from .bot_utils import create_one_time_invite_link
    from .models import CourseChannel
    from .support import send_text

    student = _get_student(request, student_id, operator_only=True)
    body = _body(request)
    course = get_object_or_404(paid_courses(), id=body.get('course_id'))
    row = next((r for r in student_membership_rows(student) if r['course'].id == course.id), None)
    in_group = bool(row and row['in_group'])
    in_channel = bool(row and row['in_channel'])

    links = []
    if not in_group:
        group = None
        if str(body.get('group_id') or '').isdigit():
            group = Group.objects.filter(id=int(body['group_id']), course=course).first()
        if group is None:
            group = student.groups.filter(course=course).exclude(telegram_group_id__isnull=True) \
                .exclude(telegram_group_id='').first()
        if group and group.telegram_group_id:
            link = create_one_time_invite_link(group.telegram_group_id)
            if link:
                links.append(f"👥 Guruh: {link}")
    if not in_channel:
        chans = list(course.channels.all())
        ch = None
        if str(body.get('channel_id') or '').isdigit():
            ch = next((c for c in chans if c.id == int(body['channel_id'])), None)
        elif len(chans) == 1:
            ch = chans[0]
        if ch:
            link = create_one_time_invite_link(ch.telegram_id)
            if link:
                links.append(f"📢 {ch.title or 'Kanal'}: {link}")
    if not links:
        return JsonResponse({'ok': False, 'error': "Havola yaratilmadi: talaba allaqachon a'zo, yoki guruh/kanal "
                                                    "tanlanmagan, yoki bot admin emas."})
    msg = send_text(
        student, request.user,
        f"🔗 {course.name} kursi guruh/kanaliga qo'shilish uchun havolalar "
        f"(bir martalik, 24 soat amal qiladi):\n\n" + "\n".join(links),
        count_work=False,
    )
    if msg.delivery != 'ok':
        return JsonResponse({'ok': False, 'error': msg.error or "Yuborilmadi"})
    return JsonResponse({'ok': True, 'count': len(links)})


@login_required
@require_POST
def student_add_payment(request, student_id):
    """Operator/superadmin: plastik yoki naqd to'lovni biriktirish. Reja bo'lmasa —
    kursning standart narxi bilan yaratiladi."""
    from .payment_service import attach_manual_payment
    from .worklog import record_work

    student = _get_student(request, student_id, operator_only=True)
    body = _body(request)
    course = get_object_or_404(paid_courses(), id=body.get('course_id'))
    try:
        amount = int(str(body.get('amount', '')).replace(' ', ''))
        paid_at = date.fromisoformat(body.get('paid_at') or timezone.localdate().isoformat())
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': "Summa yoki sana noto'g'ri."}, status=400)
    if amount <= 0:
        return JsonResponse({'ok': False, 'error': "Summa 0 dan katta bo'lishi kerak."}, status=400)
    if paid_at > timezone.localdate():
        return JsonResponse({'ok': False, 'error': "Kelajakdagi sana bo'lishi mumkin emas."}, status=400)
    method = body.get('method') if body.get('method') in ('card', 'manual') else 'card'
    note = (body.get('note') or '').strip()[:500]

    plan = PaymentPlan.objects.filter(student=student, course=course).first()
    force = bool(body.get('force')) and request.user.is_superuser
    from .payment_service import overpay_error
    if plan is not None:
        err = overpay_error(plan, amount)
    else:
        price = price_for(student, course)
        err = None
        if price and amount > price:
            err = f"Ortiqcha to'lov: kurs narxi {price:,} so'm, siz {amount:,} so'm kiritdingiz."
    if err and not force:
        return JsonResponse({'ok': False, 'overpay': True, 'can_force': request.user.is_superuser,
                             'error': err}, status=400)
    if plan is None:
        price = price_for(student, course)
        if price is None and course_has_tiers(course):
            return JsonResponse({'ok': False, 'error': "Avval narx toifasini belgilang "
                                                        "(oldingi kurs / vebinar / yangi talaba)."}, status=400)
        plan = PaymentPlan.objects.create(student=student, course=course,
                                          total_amount=price or amount, created_by=request.user)
    payment = attach_manual_payment(plan, amount, paid_at, note, request.user, method=method)
    record_work(request.user, 'payment_attached', student=student, payment=payment)
    return JsonResponse({'ok': True, 'payment_id': payment.id})


def _own_payment(request, student_id, payment_id):
    student = _get_student(request, student_id, operator_only=True)
    return student, get_object_or_404(Payment, id=payment_id, plan__student=student,
                                      plan__course__support_enabled=True)


@login_required
@require_POST
def student_payment_update(request, student_id, payment_id):
    """To'lovni o'zgartirish (summa, sana, usul, izoh) — faqat qo'lda/plastik to'lovlar."""
    from .payment_service import update_payment
    student, payment = _own_payment(request, student_id, payment_id)
    body = _body(request)
    try:
        amount = int(str(body.get('amount', '')).replace(' ', ''))
        paid_at = date.fromisoformat(body.get('paid_at') or '')
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': "Summa yoki sana noto'g'ri."}, status=400)
    if paid_at > timezone.localdate():
        return JsonResponse({'ok': False, 'error': "Kelajakdagi sana bo'lishi mumkin emas."}, status=400)
    method = body.get('method') if body.get('method') in ('card', 'manual') else payment.method
    try:
        update_payment(payment, request.user, amount, paid_at, method,
                       (body.get('note') or '').strip()[:500],
                       force=bool(body.get('force')) and request.user.is_superuser)
    except ValueError as e:
        return JsonResponse({'ok': False, 'error': str(e), 'overpay': getattr(e, 'overpay', False),
                             'can_force': request.user.is_superuser}, status=400)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def student_payment_delete(request, student_id, payment_id):
    """To'lovni o'chirish. Bot orqali (Payme/Click) kelganini faqat superadmin o'chira oladi."""
    from .payment_service import EDITABLE_METHODS, delete_payment
    student, payment = _own_payment(request, student_id, payment_id)
    if payment.method not in EDITABLE_METHODS and not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': "Bot orqali kelgan to'lovni faqat superadmin o'chira oladi."},
                            status=403)
    delete_payment(payment, request.user)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def student_set_tier(request, student_id):
    """Operator/admin: talabaning narx toifasini belgilaydi (oldingi kurs / vebinar / yangi)."""
    student = _get_student(request, student_id, operator_only=True)
    body = _body(request)
    course = get_object_or_404(paid_courses(), id=body.get('course_id'))
    try:
        plan = set_tier(student, course, body.get('tier'), request.user)
    except ValueError as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=400)
    return JsonResponse({'ok': True, 'total': plan.total_amount})


@login_required
@require_POST
def price_tier_create(request):
    """Superadmin: yangi narx turi (nom + narx; 0 — tekin). Barcha talabalar uchun tanlanadi."""
    from .models import CustomPriceTier
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': "Faqat superadmin"}, status=403)
    body = _body(request)
    name = str(body.get('name') or '').strip()[:60]
    try:
        price = int(str(body.get('price', '')).replace(' ', ''))
    except ValueError:
        price = -1
    if not name or price < 0:
        return JsonResponse({'ok': False, 'error': "Nom va narxni to'g'ri kiriting (0 — tekin)."}, status=400)
    tier, created = CustomPriceTier.objects.get_or_create(name=name, defaults={'price': price})
    if not created:
        tier.price, tier.is_active = price, True
        tier.save(update_fields=['price', 'is_active'])
    return JsonResponse({'ok': True, 'key': f'c{tier.id}'})


@login_required
@require_POST
def student_update(request, student_id):
    """Operator/admin: talaba ma'lumotlarini (ism, telefon, hudud) tahrirlaydi."""
    import re
    student = _get_student(request, student_id, operator_only=True)
    body = _body(request)

    def clean(key, maxlen):
        return str(body.get(key) or '').strip()[:maxlen]

    full_name = clean('full_name', 255)
    if not full_name:
        return JsonResponse({'ok': False, 'error': "Ism bo'sh bo'lmasligi kerak"}, status=400)
    phones = {}
    for key in ('phone', 'phone2'):
        v = clean(key, 20)
        if v and len(re.sub(r'\D', '', v)) < 9:
            return JsonResponse({'ok': False, 'error': "Telefon raqam noto'g'ri"}, status=400)
        phones[key] = v
    student.full_name = full_name
    student.phone = phones['phone']
    student.phone2 = phones['phone2']
    student.viloyat = clean('viloyat', 100)
    student.tuman = clean('tuman', 100)
    student.save(update_fields=['full_name', 'phone', 'phone2', 'viloyat', 'tuman'])
    return JsonResponse({'ok': True})


@login_required
@require_POST
def student_log_call(request, student_id):
    from .worklog import record_call

    student = _get_student(request, student_id, operator_only=True)
    body = _body(request)
    result = body.get('result')
    if result not in dict(CallHistory.RESULT_CHOICES):
        return JsonResponse({'ok': False, 'error': "Natijani tanlang."}, status=400)
    reason = body.get('reason') or ''
    if reason not in dict(CallHistory.REASON_CHOICES):
        reason = ''
    call = CallHistory.objects.create(
        student=student, operator=request.user,
        result=result, note=(body.get('note') or '').strip()[:1000], reason=reason,
    )
    record_call(call)
    return JsonResponse({'ok': True})


# ────────────────── Chat ──────────────────

CHAT_PAGE = 100


@login_required
def student_messages(request, student_id):
    """?after=<id> — faqat yangi xabarlar (polling); bo'lmasa oxirgi CHAT_PAGE ta."""
    from .support import message_json

    student = _get_student(request, student_id)
    qs = SupportMessage.objects.filter(student=student).select_related('sender')
    after = request.GET.get('after', '')
    if after.isdigit():
        msgs = list(qs.filter(id__gt=int(after)).order_by('id')[:CHAT_PAGE])
    else:
        msgs = list(qs.order_by('-id')[:CHAT_PAGE])[::-1]
    return JsonResponse({
        'ok': True,
        'messages': [message_json(m) for m in msgs],
        'unread': qs.filter(direction='in', is_read=False).count(),
    })


@login_required
@require_POST
def student_send_message(request, student_id):
    """multipart: text va/yoki file. Fayl bo'lsa matn izoh (caption) bo'ladi."""
    from .support import UPLOAD_MAX_BYTES, message_json, send_file, send_text

    student = _get_student(request, student_id)
    text = (request.POST.get('text') or '').strip()
    upload = request.FILES.get('file')
    if not text and not upload:
        return JsonResponse({'ok': False, 'error': "Xabar bo'sh."}, status=400)
    if upload:
        if upload.size > UPLOAD_MAX_BYTES:
            return JsonResponse({'ok': False, 'error': "Fayl 50 MB dan katta."}, status=400)
        if len(text) > 1024:
            return JsonResponse({'ok': False, 'error': "Fayl izohi 1024 belgidan oshmasin."}, status=400)
        msg = send_file(student, request.user, upload, caption=text)
    else:
        if len(text) > 4096:
            return JsonResponse({'ok': False, 'error': "Xabar 4096 belgidan oshmasin."}, status=400)
        msg = send_text(student, request.user, text)
    return JsonResponse({'ok': msg.delivery == 'ok', 'message': message_json(msg),
                         'error': '' if msg.delivery == 'ok' else (
                             "Talaba botni bloklagan." if msg.delivery == 'blocked' else msg.error)})


@login_required
@require_POST
def student_grant_grace(request, student_id):
    """Operator/superadmin: to'lamagan talabaga imtiyozli muddat (kun) belgilaydi. Muddat tugagach bot
    avtomatik chiqaradi (base_app/grace.py)."""
    from .grace import grant_grace

    student = _get_student(request, student_id, operator_only=True)
    body = _body(request)
    course = get_object_or_404(paid_courses(), id=body.get('course_id'))
    ok, res = grant_grace(student, course, body.get('days'), request.user)
    if not ok:
        return JsonResponse({'ok': False, 'error': res}, status=400)
    return JsonResponse({'ok': True, 'until': res.strftime('%d.%m.%Y')})


@login_required
@require_POST
def student_mark_read(request, student_id):
    """"Javob shart emas" — kiruvchi xabarlarni o'qilgan qiladi (ish hisobiga yozilmaydi)."""
    student = _get_student(request, student_id)
    n = SupportMessage.objects.filter(student=student, direction='in', is_read=False).update(is_read=True)
    return JsonResponse({'ok': True, 'updated': n})


@login_required
def student_message_file(request, message_id):
    """Telegram'dagi faylni (file_id) proksi qilib beradi — ruxsat talaba orqali tekshiriladi."""
    import mimetypes
    from django.http import HttpResponse
    from .bot_utils import download_telegram_file

    msg = get_object_or_404(SupportMessage.objects.select_related('student'), id=message_id)
    if not msg.file_id:
        raise Http404
    _get_student(request, msg.student_id)
    data, path = download_telegram_file(msg.file_id)
    if data is None:
        return HttpResponse("Faylni olib bo'lmadi (20 MB dan katta yoki Telegram'da topilmadi).",
                            status=404, content_type='text/plain; charset=utf-8')
    ctype = msg.mime_type or mimetypes.guess_type(path or '')[0] or 'application/octet-stream'
    resp = HttpResponse(data, content_type=ctype)
    name = msg.file_name or (path or 'file').rsplit('/', 1)[-1]
    inline = ctype.startswith(('image/', 'audio/', 'video/')) or ctype == 'application/pdf'
    from urllib.parse import quote
    resp['Content-Disposition'] = f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(name)}"
    resp['Cache-Control'] = 'private, max-age=3600'
    return resp


# ────────────────── Ustoz vazifalari ──────────────────

@login_required
@require_POST
def student_create_task(request, student_id):
    """Operator/superadmin → ustozga vazifa."""
    from django.contrib.auth.models import User
    from .support import create_task

    student = _get_student(request, student_id, operator_only=True)
    body = _body(request)
    note = (body.get('note') or '').strip()
    if len(note) < 5:
        return JsonResponse({'ok': False, 'error': "Izohda talaba nimani tushunmaganini yozing."}, status=400)
    teacher = User.objects.filter(id=body.get('teacher_id'), is_active=True).first()
    if not teacher:
        return JsonResponse({'ok': False, 'error': "Ustozni tanlang."}, status=400)
    task, error = create_task(student, request.user, teacher, note[:2000])
    if error:
        return JsonResponse({'ok': False, 'error': error}, status=400)
    return JsonResponse({'ok': True, 'task_id': task.id})


def _get_task_for_teacher(request, task_id):
    """Vazifani faqat biriktirilgan ustoz (yoki superadmin) boshqaradi."""
    task = get_object_or_404(HelpTask.objects.select_related('student', 'assigned_to', 'created_by'), id=task_id)
    if not (request.user.is_superuser or task.assigned_to_id == request.user.id):
        raise PermissionDenied
    return task


@login_required
@require_POST
def task_start(request, task_id):
    task = _get_task_for_teacher(request, task_id)
    if task.status == 'new':
        task.status, task.taken_at = 'in_progress', timezone.now()
        task.save(update_fields=['status', 'taken_at'])
    return JsonResponse({'ok': True})


@login_required
@require_POST
def task_close(request, task_id):
    from .support import close_task

    task = _get_task_for_teacher(request, task_id)
    if task.status == 'closed':
        return JsonResponse({'ok': False, 'error': "Vazifa allaqachon yopilgan."}, status=400)
    resolution = (_body(request).get('resolution') or '').strip()
    if len(resolution) < 10:
        return JsonResponse({'ok': False, 'error': "Xulosa yozing: talabaga nima tushuntirildi (kamida 10 belgi)."},
                            status=400)
    warnings = close_task(task, request.user, resolution[:2000])
    return JsonResponse({'ok': True, 'warnings': warnings})


TASK_STATUS_TABS = [('open', "Ochiq"), ('closed', "Yopilgan"), ('all', "Hammasi")]


@login_required
def task_list(request):
    """Ustoz — o'ziga biriktirilganlar; operator — o'zi yo'naltirganlar; superadmin — hammasi."""
    role = user_role(request.user)
    qs = HelpTask.objects.select_related('student', 'assigned_to', 'created_by')
    if role == 'teacher':
        qs = qs.filter(assigned_to=request.user)
    elif role == 'operator':
        qs = qs.filter(created_by=request.user)

    tab = request.GET.get('tab', 'open')
    counts = {
        'open': qs.filter(status__in=('new', 'in_progress')).count(),
        'closed': qs.filter(status='closed').count(),
        'all': qs.count(),
    }
    if tab == 'open':
        qs = qs.filter(status__in=('new', 'in_progress')).order_by('created_at')
    elif tab == 'closed':
        qs = qs.filter(status='closed').order_by('-closed_at')
    else:
        qs = qs.order_by('-created_at')

    unread = SupportMessage.objects.filter(direction='in', is_read=False, task__isnull=False) \
        .values('task_id').annotate(c=Count('id'))
    unread_map = {r['task_id']: r['c'] for r in unread}
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get('page'))
    for t in page.object_list:
        t.unread = unread_map.get(t.id, 0)
    return render(request, 'students/tasks.html', {
        'page': page, 'tab': tab, 'tabs': [(k, l, counts[k]) for k, l in TASK_STATUS_TABS],
        'role': role,
    })
