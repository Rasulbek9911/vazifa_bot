import json

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render, redirect
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Student, Course, Task, Topic, ExamCheck
from .followup_views import _matches_search

PAGE_SIZE = 20


def _student_active_course(student, course_id=None):
    """Studentning (filtrlangan yoki birinchi) faol kursini aniqlaydi"""
    active_courses = [g.course for g in student.groups.all() if g.course and g.course.is_active]
    if course_id:
        return next((c for c in active_courses if str(c.id) == str(course_id)), None)
    return active_courses[0] if active_courses else None


def exam_check_tab_context(request, user, is_super, operator_groups):
    course_id = request.GET.get('course_id', '')
    group_id = request.GET.get('group_id', '')
    search_q = request.GET.get('q', '').strip().lower()
    search_q_digits = ''.join(ch for ch in search_q if ch.isdigit())
    exam_status = request.GET.get('exam_status', '')
    page_num = request.GET.get('page', 1)

    students_qs = (
        Student.objects.filter(groups__isnull=False, is_blocked=False)
        .distinct()
        .prefetch_related('groups__course')
        .order_by('full_name')
    )
    if group_id:
        students_qs = students_qs.filter(groups__id=group_id)
    elif not is_super and operator_groups:
        # operator_groups (followup_views.py) allaqachon hech qaysi operatorga
        # bog'lanmagan guruhlarni ham o'z ichiga oladi.
        students_qs = students_qs.filter(groups__id__in=[g.id for g in operator_groups])
    if course_id:
        students_qs = students_qs.filter(groups__course_id=course_id)

    students = list(students_qs)

    exam_checks = {
        (ec.student_id, ec.course_id): ec
        for ec in ExamCheck.objects.select_related('asked_by').filter(student__in=students)
    }

    rows = []
    for student in students:
        if not _matches_search(student, search_q, search_q_digits):
            continue

        course = _student_active_course(student, course_id)
        if not course:
            continue

        ec = exam_checks.get((student.id, course.id))
        took_exam = ec.took_exam if ec else 'unknown'
        passed = ec.passed if ec else 'unknown'

        if exam_status == 'not_asked' and took_exam != 'unknown':
            continue
        if exam_status == 'not_taken' and took_exam != 'no':
            continue
        if exam_status == 'passed' and passed != 'yes':
            continue
        if exam_status == 'failed' and passed != 'no':
            continue

        all_grps = list(student.groups.all())
        rows.append({
            'student': student,
            'course': course,
            'groups_list': all_grps,
            'groups_str': ', '.join(g.name for g in all_grps),
            'exam_check': ec,
            'took_exam': took_exam,
            'passed': passed,
        })

    counts = {'total': len(rows), 'not_asked': 0, 'not_taken': 0, 'passed': 0, 'failed': 0}
    for r in rows:
        if r['took_exam'] == 'unknown':
            counts['not_asked'] += 1
        elif r['took_exam'] == 'no':
            counts['not_taken'] += 1
        if r['passed'] == 'yes':
            counts['passed'] += 1
        elif r['passed'] == 'no':
            counts['failed'] += 1

    paginator = Paginator(rows, PAGE_SIZE)
    page = paginator.get_page(page_num)

    return {
        'page': page,
        'paginator': paginator,
        'students_data': page.object_list,
        'exam_status_filter': exam_status,
        'exam_counts': counts,
        'total_exam': counts['total'],
    }


@login_required
@require_POST
def exam_check_save(request, student_id):
    student = get_object_or_404(Student, id=student_id)
    try:
        body = json.loads(request.body)
        course_id = body['course_id']
        took_exam = body.get('took_exam', 'unknown')
        passed = body.get('passed', 'unknown')
        note = body.get('note', '').strip()
    except Exception:
        return JsonResponse({'ok': False, 'error': "Noto'g'ri ma'lumot"}, status=400)

    course = get_object_or_404(Course, id=course_id)

    ec, _ = ExamCheck.objects.update_or_create(
        student=student, course=course,
        defaults={
            'took_exam': took_exam,
            'passed': passed,
            'note': note,
            'asked_by': request.user,
            'asked_at': timezone.now(),
        },
    )

    return JsonResponse({
        'ok': True,
        'took_exam': ec.get_took_exam_display(),
        'passed': ec.get_passed_display(),
        'asked_at': ec.asked_at.strftime('%d.%m.%Y %H:%M'),
        'asked_by': ec.asked_by.get_full_name() or ec.asked_by.username,
    })


@login_required
def exam_analysis(request):
    if not request.user.is_superuser:
        return redirect('/followup/')

    course_id = request.GET.get('course_id', '')
    courses = Course.objects.filter(is_active=True).order_by('name')

    checks_qs = ExamCheck.objects.select_related('student', 'course', 'asked_by')
    if course_id:
        checks_qs = checks_qs.filter(course_id=course_id)
    checks = list(checks_qs)

    course_ids = {ec.course_id for ec in checks}
    student_ids = {ec.student_id for ec in checks}

    total_topics_by_course = {
        row['course_id']: row['c']
        for row in Topic.objects.filter(is_active=True, course_id__in=course_ids)
        .values('course_id').annotate(c=Count('id'))
    }

    submitted_by_student_course = {}
    submitted_rows = (
        Task.objects.filter(
            student_id__in=student_ids,
            topic__is_active=True,
            topic__course_id__in=course_ids,
        )
        .values('student_id', 'topic__course_id', 'topic_id').distinct()
    )
    for row in submitted_rows:
        key = (row['student_id'], row['topic__course_id'])
        submitted_by_student_course.setdefault(key, set()).add(row['topic_id'])

    rows = []
    for ec in checks:
        total_topics = total_topics_by_course.get(ec.course_id, 0)
        submitted_count = len(submitted_by_student_course.get((ec.student_id, ec.course_id), ()))

        rows.append({
            'exam_check': ec,
            'student': ec.student,
            'course': ec.course,
            'submitted_count': submitted_count,
            'total_topics': total_topics,
            'submit_pct': round(submitted_count / total_topics * 100) if total_topics else None,
        })

    # Sort priority: o'tmaganlar > topshirmaganlar > qolganlar
    def sort_key(r):
        ec = r['exam_check']
        if ec.passed == 'no':
            return 0
        if ec.took_exam == 'no':
            return 1
        if ec.took_exam == 'unknown':
            return 2
        return 3

    rows.sort(key=sort_key)

    total_asked = len(rows)
    total_taken = sum(1 for r in rows if r['exam_check'].took_exam == 'yes')
    total_not_taken = sum(1 for r in rows if r['exam_check'].took_exam == 'no')
    total_passed = sum(1 for r in rows if r['exam_check'].passed == 'yes')
    total_failed = sum(1 for r in rows if r['exam_check'].passed == 'no')

    paginator = Paginator(rows, PAGE_SIZE)
    page = paginator.get_page(request.GET.get('page', 1))

    return render(request, 'dashboard/exam_analysis.html', {
        'page': page,
        'paginator': paginator,
        'rows': page.object_list,
        'courses': courses,
        'selected_course_id': course_id,
        'total_asked': total_asked,
        'total_taken': total_taken,
        'total_not_taken': total_not_taken,
        'total_passed': total_passed,
        'total_failed': total_failed,
        'pass_rate': round(total_passed / total_taken * 100) if total_taken else None,
    })
