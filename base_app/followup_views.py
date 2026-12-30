import json
import urllib.request
from pathlib import Path
from datetime import timedelta

from django.shortcuts import render, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.http import JsonResponse
from django.utils import timezone
from django.core.paginator import Paginator
from django.db.models import Count, Q

from .models import Student, Topic, Task, Course, Group, FollowUp, CallHistory, PaymentPlan, Payment, OperatorProfile, CourseMembership

PAGE_SIZE = 20
LOCK_MINUTES = 30


def _is_superadmin(user):
    return user.is_superuser


def _get_bot_token():
    try:
        from dotenv import dotenv_values
        env_path = Path(__file__).resolve().parent.parent / 'mukammal-bot-paid' / '.env'
        return dotenv_values(env_path).get('BOT_TOKEN', '')
    except Exception:
        return ''


def _unsubmitted_ids_for_student(student):
    course_ids = {
        g.course_id for g in student.groups.all()
        if g.course and g.course.is_active
    }
    if not course_ids:
        return []
    active_ids = list(
        Topic.objects.filter(is_active=True, course_id__in=course_ids)
        .values_list('id', flat=True)
    )
    submitted = set(
        Task.objects.filter(student=student, topic_id__in=active_ids)
        .values_list('topic_id', flat=True)
    )
    return [tid for tid in active_ids if tid not in submitted]


def _lock_status(fu, current_user):
    """Returns: 'free' | 'locked_by_me' | 'locked_by_other'"""
    if not fu:
        return 'free'
    if not fu.is_locked():
        return 'free'
    if fu.locked_by_id == current_user.id:
        return 'locked_by_me'
    return 'locked_by_other'


def _matches_search_row(full_name, phone, telegram_id, search_q, search_q_digits):
    if not search_q:
        return True
    if search_q in (full_name or '').lower():
        return True
    if search_q_digits:
        if phone and search_q_digits in ''.join(ch for ch in phone if ch.isdigit()):
            return True
        if telegram_id and search_q_digits in telegram_id:
            return True
    return False


def _matches_search(student, search_q, search_q_digits):
    return _matches_search_row(student.full_name, student.phone, student.telegram_id, search_q, search_q_digits)


def _called_today_by_other(fu, current_user):
    if not fu or not fu.called_at:
        return False
    if fu.called_by_id == current_user.id:
        return False
    today_start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return fu.called_at >= today_start


@login_required
def followup_list(request):
    course_id = request.GET.get('course_id', '')
    group_id = request.GET.get('group_id', '')
    search_q = request.GET.get('q', '').strip().lower()
    search_q_digits = ''.join(ch for ch in search_q if ch.isdigit())
    tab = request.GET.get('tab', 'not_called')
    page_num = request.GET.get('page', 1)
    user = request.user
    is_super = _is_superadmin(user)
    can_block = user.is_staff or user.is_superuser
    if tab == 'blocked' and not can_block:
        tab = 'not_called'

    topics_qs = Topic.objects.filter(is_active=True, course__is_active=True).select_related('course')
    if course_id:
        topics_qs = topics_qs.filter(course_id=course_id)
    active_topics = list(topics_qs)
    active_topic_ids = [t.id for t in active_topics]
    active_topics_dict = {t.id: t for t in active_topics}

    courses = Course.objects.filter(is_active=True).order_by('name')

    # Operator biriktirilgan guruhlar + hech qaysi operatorga bog'lanmagan guruhlar
    # (masalan, umumiy test guruhi) — bunday guruhlar barcha operatorlarga ko'rinishi kerak
    operator_groups = []
    if not is_super:
        assigned = []
        try:
            op_profile = user.operator_profile
            assigned = list(op_profile.assigned_groups.select_related('course').order_by('name'))
        except OperatorProfile.DoesNotExist:
            pass
        unassigned = list(
            Group.objects.filter(operators__isnull=True).select_related('course').order_by('name')
        )
        seen_ids = set()
        operator_groups = []
        for g in assigned + unassigned:
            if g.id not in seen_ids:
                seen_ids.add(g.id)
                operator_groups.append(g)
        operator_groups.sort(key=lambda g: g.name)

    # Guruhlar (kurs filter bo'lsa shu kurs guruhlari; operator uchun faqat o'z guruhlari)
    groups_qs = Group.objects.filter(course__is_active=True).order_by('name')
    if not is_super and operator_groups:
        groups_qs = groups_qs.filter(id__in=[g.id for g in operator_groups])
    if course_id:
        groups_qs = groups_qs.filter(course_id=course_id)
    all_groups_list = list(groups_qs)

    if tab == 'exam_check':
        from .exam_views import exam_check_tab_context
        exam_ctx = exam_check_tab_context(request, user, is_super, operator_groups)
        return render(request, 'followup/list.html', {
            'courses': courses, 'groups': all_groups_list,
            'selected_course_id': course_id, 'selected_group_id': group_id,
            'tab': tab, 'total_unsubmitted': 0, 'total_called': 0,
            'total_not_called': 0, 'total_blocked': 0,
            'is_super': is_super, 'can_block': can_block, 'operator_groups': operator_groups,
            **exam_ctx,
        })

    # --- BLOCKED studentlar (active_topics'ga bog'liq emas) ---
    blocked_qs = Student.objects.filter(is_blocked=True).distinct().prefetch_related('groups__course').order_by('full_name')
    if group_id:
        blocked_qs = blocked_qs.filter(groups__id=group_id)
    elif operator_groups:
        blocked_qs = blocked_qs.filter(groups__id__in=[g.id for g in operator_groups])
    if course_id:
        blocked_qs = blocked_qs.filter(groups__course_id=course_id)

    blocked_list = []
    for student in blocked_qs:
        if not _matches_search(student, search_q, search_q_digits):
            continue
        all_grps = list(student.groups.all())
        blocked_list.append({
            'student': student,
            'groups_str': ', '.join(g.name for g in all_grps),
            'groups_list': all_grps,
        })

    if not active_topics:
        if tab == 'blocked':
            paginator = Paginator(blocked_list, PAGE_SIZE)
            page = paginator.get_page(page_num)
            return render(request, 'followup/list.html', {
                'students_data': page.object_list, 'page': page, 'paginator': paginator,
                'courses': courses, 'groups': all_groups_list,
                'selected_course_id': course_id, 'selected_group_id': group_id,
                'tab': tab, 'total_unsubmitted': 0, 'total_called': 0,
                'total_not_called': 0, 'total_blocked': len(blocked_list),
                'is_super': is_super, 'can_block': can_block, 'operator_groups': operator_groups,
            })
        return render(request, 'followup/list.html', {
            'students_data': [], 'courses': courses, 'groups': all_groups_list,
            'selected_course_id': course_id, 'selected_group_id': group_id,
            'tab': tab, 'total_unsubmitted': 0, 'total_called': 0,
            'total_not_called': 0, 'total_blocked': len(blocked_list), 'is_super': is_super,
            'can_block': can_block, 'operator_groups': operator_groups,
        })

    submitted_pairs = set(
        Task.objects.filter(topic_id__in=active_topic_ids)
        .values_list('student_id', 'topic_id')
    )
    all_followups = {fu.student_id: fu for fu in FollowUp.objects.select_related('called_by', 'locked_by').all()}
    now = timezone.now()

    # Talaba -> guruh/kurs bog'lanishlarini YENGIL (Group/Course model
    # obyektlarisiz, xom values_list orqali) olamiz. Minglab studentga har
    # safar to'liq Group+Course obyektlarini prefetch qilish (ORM obyekt
    # yaratish) sahifani sekinlashtirar edi (~1s). To'liq model obyektlari
    # faqat quyida, sahifalangan ~20 qator uchun quriladi.
    base_students_qs = Student.objects.filter(groups__isnull=False, is_blocked=False)
    if group_id:
        base_students_qs = base_students_qs.filter(groups__id=group_id)
    elif operator_groups:
        op_group_ids = [g.id for g in operator_groups]
        base_students_qs = base_students_qs.filter(groups__id__in=op_group_ids)
    candidate_ids = list(base_students_qs.values_list('id', flat=True).distinct())

    student_basic = {}
    student_active_course_ids = {}
    for sid, full_name, phone, telegram_id, cid, course_active in Student.objects.filter(
        id__in=candidate_ids
    ).values_list('id', 'full_name', 'phone', 'telegram_id', 'groups__course_id', 'groups__course__is_active'):
        if sid not in student_basic:
            student_basic[sid] = {'full_name': full_name, 'phone': phone, 'telegram_id': telegram_id}
        if cid is not None and course_active:
            student_active_course_ids.setdefault(sid, set()).add(cid)

    candidate_ids.sort(key=lambda sid: (student_basic[sid]['full_name'] or ''))

    # --- NOT_CALLED ---
    not_called = []
    for sid in candidate_ids:
        basic = student_basic[sid]
        if not _matches_search_row(basic['full_name'], basic['phone'], basic['telegram_id'], search_q, search_q_digits):
            continue
        fu = all_followups.get(sid)
        if fu and fu.called_at:
            continue

        student_course_ids = student_active_course_ids.get(sid)
        if not student_course_ids:
            continue
        if course_id:
            filtered_topics = [t for t in active_topics if t.course_id in student_course_ids and str(t.course_id) == str(course_id)]
        else:
            filtered_topics = [t for t in active_topics if t.course_id in student_course_ids]

        unsubmitted = [t for t in filtered_topics if (sid, t.id) not in submitted_pairs]
        if len(unsubmitted) < 3:
            continue

        lock = _lock_status(fu, user)
        called_today_other = _called_today_by_other(fu, user)

        not_called.append({
            'student_id': sid,
            'unsubmitted': unsubmitted,
            'followup': fu,
            'progress': None,
            'original_count': None,
            'lock': lock,
            'called_today_other': called_today_other,
        })

    # --- CALLED_PENDING ---
    called_fus = [fu for fu in all_followups.values() if fu.called_at]

    # Operator faqat o'z chaqiruvlarini ko'radi
    if not is_super:
        called_fus = [fu for fu in called_fus if fu.called_by_id == user.id]

    called_student_ids = [fu.student_id for fu in called_fus]
    submitted_for_called = {}
    for row in Task.objects.filter(student_id__in=called_student_ids).values('student_id', 'topic_id'):
        submitted_for_called.setdefault(row['student_id'], set()).add(row['topic_id'])

    called_basic = {}
    called_group_ids = {}
    called_active_course_ids = {}
    for sid, full_name, phone, telegram_id, gid, cid, course_active in Student.objects.filter(
        id__in=called_student_ids, is_blocked=False
    ).values_list('id', 'full_name', 'phone', 'telegram_id', 'groups__id', 'groups__course_id', 'groups__course__is_active'):
        if sid not in called_basic:
            called_basic[sid] = {'full_name': full_name, 'phone': phone, 'telegram_id': telegram_id}
        if gid is not None:
            called_group_ids.setdefault(sid, set()).add(gid)
        if cid is not None and course_active:
            called_active_course_ids.setdefault(sid, set()).add(cid)

    called_pending = []
    for fu in called_fus:
        sid = fu.student_id
        basic = called_basic.get(sid)
        if not basic:
            continue
        if not _matches_search_row(basic['full_name'], basic['phone'], basic['telegram_id'], search_q, search_q_digits):
            continue

        if group_id and group_id not in {str(g) for g in called_group_ids.get(sid, set())}:
            continue
        submitted = submitted_for_called.get(sid, set())

        if fu.topic_ids_at_call:
            original_ids = set(fu.topic_ids_at_call)
            submitted_from_original = submitted & original_ids
            still_unsubmitted_ids = original_ids - submitted_from_original
            if not still_unsubmitted_ids:
                continue
            if course_id:
                still_unsubmitted_ids = {
                    tid for tid in still_unsubmitted_ids
                    if tid in active_topics_dict and str(active_topics_dict[tid].course_id) == str(course_id)
                }
                if not still_unsubmitted_ids:
                    continue
            still_unsubmitted = [active_topics_dict[tid] for tid in still_unsubmitted_ids if tid in active_topics_dict]
            progress = len(submitted_from_original)
            original_count = len(fu.topic_ids_at_call)
        else:
            student_course_ids = called_active_course_ids.get(sid, set())
            if course_id:
                relevant = [t for t in active_topics if t.course_id in student_course_ids and str(t.course_id) == str(course_id)]
            else:
                relevant = [t for t in active_topics if t.course_id in student_course_ids]
            still_unsubmitted = [t for t in relevant if t.id not in submitted]
            if not still_unsubmitted:
                continue
            progress = 0
            original_count = None

        lock = _lock_status(fu, user)
        called_today_other = _called_today_by_other(fu, user)

        called_pending.append({
            'student_id': sid,
            'unsubmitted': still_unsubmitted,
            'followup': fu,
            'progress': progress,
            'original_count': original_count,
            'lock': lock,
            'called_today_other': called_today_other,
        })

    called_pending.sort(key=lambda x: (called_basic[x['student_id']]['full_name'] or ''))

    if tab == 'blocked':
        active_list = blocked_list
    else:
        active_list = not_called if tab == 'not_called' else called_pending
    paginator = Paginator(active_list, PAGE_SIZE)
    page = paginator.get_page(page_num)

    # Faqat shu sahifada (odatda ~20 ta) ko'rsatiladigan qatorlar uchun
    # to'liq Student/Group/Course model obyektlarini quramiz.
    if tab in ('not_called', 'called_pending'):
        page_ids = [item['student_id'] for item in page.object_list]
        students_full = {
            s.id: s
            for s in Student.objects.filter(id__in=page_ids).prefetch_related('groups__course')
        }
        for item in page.object_list:
            student = students_full.get(item['student_id'])
            item['student'] = student
            all_grps = list(student.groups.all()) if student else []
            item['groups_list'] = all_grps
            item['groups_str'] = ', '.join(g.name for g in all_grps)

    # Superadmin statistikasi va payment ma'lumotlari
    stats = None
    payment_map = {}
    if is_super:
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_calls = list(
            CallHistory.objects.filter(called_at__gte=today_start)
            .values('operator__username', 'operator__first_name', 'operator__last_name')
            .annotate(today_count=Count('id'))
            .order_by('-today_count')
        )
        total_calls = list(
            CallHistory.objects.values('operator__username', 'operator__first_name', 'operator__last_name')
            .annotate(total_count=Count('id'))
            .order_by('-total_count')
        )
        stats_map = {s['operator__username']: s for s in today_calls}
        for t in total_calls:
            uname = t['operator__username']
            if uname in stats_map:
                stats_map[uname]['total_count'] = t['total_count']
            else:
                stats_map[uname] = {**t, 'today_count': 0}
        stats = list(stats_map.values())

        # Payment ma'lumotlari — har bir itemga to'g'ridan qo'shiladi
        page_student_ids = [item['student'].id for item in page.object_list]
        plans = PaymentPlan.objects.filter(
            student_id__in=page_student_ids
        ).prefetch_related('payments')
        payment_map = {}
        for plan in plans:
            paid = sum(p.amount for p in plan.payments.all())
            remaining = max(0, plan.total_amount - paid)
            status = 'complete' if paid >= plan.total_amount else ('partial' if paid > 0 else 'unpaid')
            payment_map[plan.student_id] = {
                'plan': plan,
                'paid': paid,
                'remaining': remaining,
                'status': status,
            }
        for item in page.object_list:
            item['payment'] = payment_map.get(item['student'].id)

        # Kurs a'zoligi (guruh/kanalga qo'shilganmi) — call-center kim qayerga
        # kirmaganini ko'rishi uchun. Kalit: (student_id, course_id).
        memberships = CourseMembership.objects.filter(student_id__in=page_student_ids)
        membership_map = {}
        for m in memberships:
            membership_map[(m.student_id, m.course_id)] = m
        for item in page.object_list:
            item_memberships = {}
            for g in item['groups_list']:
                if g.course_id:
                    item_memberships[g.course_id] = membership_map.get((item['student'].id, g.course_id))
            item['memberships'] = item_memberships

    return render(request, 'followup/list.html', {
        'students_data': page.object_list,  # har bir item['payment'] qo'shilgan (is_super uchun)
        'page': page,
        'paginator': paginator,
        'courses': courses,
        'groups': all_groups_list,
        'selected_course_id': course_id,
        'selected_group_id': group_id,
        'tab': tab,
        'total_unsubmitted': len(not_called) + len(called_pending),
        'total_called': len(called_pending),
        'total_not_called': len(not_called),
        'total_blocked': len(blocked_list),
        'is_super': is_super,
        'can_block': can_block,
        'current_user': user,
        'stats': stats,
        'operator_groups': operator_groups,
    })


@login_required
@require_POST
def followup_lock(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    fu, _ = FollowUp.objects.get_or_create(student=student)
    now = timezone.now()

    if fu.is_locked() and fu.locked_by_id != request.user.id:
        remaining = int((fu.locked_until - now).total_seconds() / 60)
        return JsonResponse({
            'ok': False,
            'locked_by': fu.locked_by.get_full_name() or fu.locked_by.username,
            'remaining': remaining,
        })

    fu.locked_by = request.user
    fu.locked_until = now + timedelta(minutes=LOCK_MINUTES)
    fu.save(update_fields=['locked_by', 'locked_until'])
    return JsonResponse({'ok': True})


@login_required
@require_POST
def followup_mark(request, student_id):
    student = get_object_or_404(
        Student.objects.prefetch_related('groups__course'), id=student_id
    )
    try:
        body = json.loads(request.body)
        note = body.get('note', '').strip()
        result = body.get('result', 'answered')
        force = body.get('force', False)
        reason = body.get('reason', '') or ''
    except Exception:
        note = ''
        result = 'answered'
        force = False
        reason = ''
    if reason not in dict(CallHistory.REASON_CHOICES):
        reason = ''

    # Boshqa operator bugun chaqirgan — force bo'lmasa blok
    fu, _ = FollowUp.objects.select_related('called_by').get_or_create(student=student)
    now = timezone.now()

    if not force and fu.called_at and fu.called_by_id and fu.called_by_id != request.user.id:
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if fu.called_at >= today_start:
            op_name = fu.called_by.get_full_name() or fu.called_by.username
            return JsonResponse({
                'ok': False,
                'warn': True,
                'message': f"Bu student bugun {fu.called_at.strftime('%H:%M')} da {op_name} tomonidan chaqirilgan.",
            })

    unsubmitted_ids = _unsubmitted_ids_for_student(student)
    fu.called_at = now
    fu.called_by = request.user
    fu.note = note
    fu.topic_ids_at_call = unsubmitted_ids
    fu.locked_by = None
    fu.locked_until = None
    fu.save()

    call = CallHistory.objects.create(
        student=student,
        operator=request.user,
        note=note,
        result=result,
        reason=reason,
    )
    from .worklog import record_call
    record_call(call)

    return JsonResponse({
        'ok': True,
        'called_at': fu.called_at.strftime('%d.%m.%Y %H:%M'),
    })


@login_required
@require_POST
def followup_unmark(request, student_id):
    if not _is_superadmin(request.user):
        return JsonResponse({'ok': False, 'error': 'Ruxsat yoq'}, status=403)
    student = get_object_or_404(Student, id=student_id)
    try:
        fu = student.followup
        fu.called_at = None
        fu.called_by = None
        fu.note = ''
        fu.topic_ids_at_call = None
        fu.locked_by = None
        fu.locked_until = None
        fu.save()
    except FollowUp.DoesNotExist:
        pass
    return JsonResponse({'ok': True})


@login_required
@require_POST
def followup_block(request, student_id):
    if not (request.user.is_staff or request.user.is_superuser):
        return JsonResponse({'ok': False, 'error': 'Ruxsat yoq'}, status=403)
    student = get_object_or_404(Student.objects.prefetch_related('groups__course'), id=student_id)
    student.is_blocked = True
    student.save(update_fields=['is_blocked'])

    from .bot_utils import kick_from_chat, notify_student
    courses_seen = set()
    for group in student.groups.all():
        if group.telegram_group_id:
            kick_from_chat(group.telegram_group_id, student.telegram_id)
        course = group.course
        if not course or course.id in courses_seen:
            continue
        courses_seen.add(course.id)
        if course.channel_telegram_id:
            kick_from_chat(course.channel_telegram_id, student.telegram_id)
        membership, _ = CourseMembership.objects.get_or_create(student=student, course=course)
        membership.status = 'removed_blocked'
        membership.group_left_at = timezone.now()
        if course.channel_telegram_id:
            membership.channel_left_at = timezone.now()
        membership.save(update_fields=['status', 'group_left_at', 'channel_left_at', 'updated_at'])

    notify_student(student.telegram_id, "⛔ Siz administrator tomonidan bloklandingiz va guruh(lar)/kanal(lar)dan chiqarildingiz.")
    return JsonResponse({'ok': True, 'blocked': True})


@login_required
@require_POST
def followup_unblock(request, student_id):
    if not (request.user.is_staff or request.user.is_superuser):
        return JsonResponse({'ok': False, 'error': 'Ruxsat yoq'}, status=403)
    student = get_object_or_404(Student.objects.prefetch_related('groups__course'), id=student_id)
    student.is_blocked = False
    student.save(update_fields=['is_blocked'])

    from .bot_utils import notify_student, create_one_time_invite_link
    # DIQQAT: group.invite_link / course.channel_invite_link (doimiy, saqlangan)
    # ISHLATILMAYDI — ular cheksiz marta ishlatilishi mumkin (forward qilinsa
    # ham). Har safar YANGI, faqat bitta odam ishlata oladigan link yaratamiz.
    links = []
    courses_seen = set()
    for group in student.groups.all():
        course = group.course
        membership = CourseMembership.objects.filter(student=student, course=course).first() if course else None
        if membership and membership.status == 'removed_blocked':
            membership.status = 'active'
            membership.save(update_fields=['status', 'updated_at'])
        if group.telegram_group_id:
            link = create_one_time_invite_link(group.telegram_group_id)
            if link:
                links.append(f"👥 Guruh: {link}")
        if course and course.id not in courses_seen and course.channel_telegram_id:
            courses_seen.add(course.id)
            link = create_one_time_invite_link(course.channel_telegram_id)
            if link:
                links.append(f"📢 Kanal: {link}")

    text = "✅ Blok olib tashlandi."
    if links:
        text += "\n\nQaytadan qo'shilish uchun:\n" + "\n".join(links)
    notify_student(student.telegram_id, text)
    return JsonResponse({'ok': True, 'blocked': False})


@login_required
def followup_tg_link(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    telegram_id = student.telegram_id

    # 1-urinish: Bot API orqali username olish
    token = _get_bot_token()
    if token:
        try:
            api_url = f"https://api.telegram.org/bot{token}/getChat?chat_id={telegram_id}"
            with urllib.request.urlopen(api_url, timeout=5) as resp:
                data = json.loads(resp.read())
            if data.get('ok') and data['result'].get('username'):
                return JsonResponse({'url': f"https://t.me/{data['result']['username']}"})
        except Exception:
            pass

    # Fallback: Telegram ID orqali (har doim to'g'ri profil ochadi)
    return JsonResponse({'url': f"tg://user?id={telegram_id}"})
