"""Dashboard raqamlari va ularning ortidagi ro'yxatlar — bitta manba, shuning uchun
plitkadagi son va bosilganda ochiladigan ro'yxat doim bir xil chiqadi."""
from django.db.models import Count, Exists, F, IntegerField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from .models import Attendance, AttendanceSession, Course, CourseMembership, Group, Payment, PaymentPlan, Student, Task, Topic

LIST_LABELS = {
    'b_active': "Aktiv o'quvchilar (kirish huquqi bor)",
    'b_free': "Aktiv — tekin o'quvchilar",
    'b_removed': "Chiqarilgan (muddati tugagan)",
    'b_registered': "Ro'yxatdan o'tgan, to'lamagan",
    'b_unclear': "Noaniq — qo'lda tekshirish kerak",
    'b_reg_in': "To'lamagan, lekin guruhda turibdi",
    'b_reg_left': "To'lamagan, guruhdan chiqib ketgan",
    'b_reg_never': "To'lamagan, guruhga kirmagan",
    'b_grace': "To'lamagan, imtiyozli muddatda",
    'all': "Kursdagi barcha o'quvchilar",
    'missing': "Vazifa bajarmaganlar",
    'done': "Vazifa bajarganlar",
    'returning': "Eski kursda ham, shu kursda ham o'qiyotganlar",
    'new': "Birinchi marta o'qiyotganlar",
    'not_returned': "Eski kursda o'qigan, shu kursga yozilmaganlar",
    'noprice_old': "Narxi noaniq — eski kursda o'qiganlar",
    'noprice_new': "Narxi noaniq — yangilar",
    'unpaid': "Rejasi bor, hali to'lamaganlar",
    'partial': "Qisman to'laganlar",
    'full': "To'liq to'laganlar",
    'debt': "Qarzdorlar",
    'paid_any': "To'lov qilganlar",
    'nogroup': "Guruhga biriktirilmaganlar",
    'under50': "To'lovi 50% dan kam",
    'over50': "To'lovi 50% va undan ko'p (to'liq emas)",
    'expiring': "Muddati 3 kun ichida tugaydiganlar",
    'removed': "To'lamagani uchun chiqarilganlar",
    'notjoined': "Guruh/kanalga kirmaganlar",
    'absent': "Davomatdan o'tmaganlar (tanlangan dars)",
    'all_bot': "Botdagi BARCHA foydalanuvchilar (hamma kurslar)",
}


def scope_groups(user, course):
    """Kurs guruhlari; operator uchun — faqat o'ziga biriktirilganlari."""
    qs = Group.objects.filter(course=course)
    if not user.is_superuser:
        qs = qs.filter(operators__user=user)
    return qs.order_by('name')


def course_students(course):
    return Student.objects.filter(
        Q(registered_course=course)
        | Exists(Group.objects.filter(course=course, enrolled_students=OuterRef('pk'))))


def _other_course(course):
    return Exists(Group.objects.filter(enrolled_students=OuterRef('pk'), course__isnull=False)
                  .exclude(course=course))


def _money(qs, course):
    plan = PaymentPlan.objects.filter(student=OuterRef('pk'), course=course)
    paid = (Payment.objects.filter(plan__student=OuterRef('pk'), plan__course=course)
            .values('plan__student').annotate(s=Sum('amount')).values('s'))
    return qs.annotate(
        has_plan=Exists(plan),
        plan_total=Coalesce(Subquery(plan.values('total_amount')[:1], output_field=IntegerField()), Value(0)),
        paid_total=Coalesce(Subquery(paid, output_field=IntegerField()), Value(0)),
    )


def course_topics(course):
    return list(Topic.objects.filter(course=course, is_active=True)
                .order_by(F('activated_at').desc(nulls_last=True), '-id'))


def homework_students(course, groups, topic):
    """(vazifa bajarishi kerak bo'lganlar, topshirganlik sharti). Bloklangan va kursdan chiqarilganlar
    hisoblanmaydi; guruh mavzudan keyin ochilgan bo'lsa u mavzu uchun javobgar emas."""
    group_ids = [g.id for g in groups if not g.created_at or topic.created_at >= g.created_at]
    qs = Student.objects.filter(
        Exists(Group.objects.filter(id__in=group_ids, enrolled_students=OuterRef('pk'))),
        is_blocked=False,
    ).exclude(Exists(CourseMembership.objects.filter(
        student=OuterRef('pk'), course=course, status__startswith='removed')))
    return qs, Exists(Task.objects.filter(student=OuterRef('pk'), topic=topic))


def students_for(key, user, course, topic=None, session=None, buckets=None):
    """Ro'yxat kaliti → Student queryset. Operator faqat o'z guruhlarini ko'radi."""
    groups = list(scope_groups(user, course))
    if key in ('missing', 'done'):
        if not topic:
            return Student.objects.none()
        qs, submitted = homework_students(course, groups, topic)
        return qs.filter(submitted if key == 'done' else ~submitted)

    if key == 'all_bot':
        return Student.objects.all() if user.is_superuser else Student.objects.none()
    if key == 'not_returned':
        if not user.is_superuser:
            return Student.objects.none()
        return Student.objects.filter(_other_course(course)).exclude(pk__in=course_students(course).values('pk'))

    qs = course_students(course)
    if not user.is_superuser:
        qs = qs.filter(Exists(Group.objects.filter(
            id__in=[g.id for g in groups], enrolled_students=OuterRef('pk'))))

    if key.startswith('b_') or key in ('returning', 'new', 'nogroup', 'removed'):
        # To'lov holati bo'yicha (payment_stats): aktiv / chiqarilgan / to'lamagan / noaniq
        from .payment_stats import ACTIVE, FREE, REGISTERED, REMOVED, UNCLEAR, course_buckets, ids_in
        buckets = buckets if buckets is not None else course_buckets(course)
        bk = {'b_active': ACTIVE, 'b_free': FREE, 'b_removed': REMOVED, 'b_registered': REGISTERED,
              'b_unclear': UNCLEAR, 'removed': REMOVED,
              'b_reg_in': 'reg_in', 'b_reg_left': 'reg_left', 'b_reg_never': 'reg_never', 'b_grace': 'grace'}.get(key, ACTIVE)
        if user.is_superuser:   # superadmin: kursning BARCHA talabalari (rejasi/a'zoligi bor, lekin guruhsizlar ham)
            qs = Student.objects.all()
        qs = qs.filter(pk__in=ids_in(buckets, bk))
        if key == 'returning':
            return qs.filter(_other_course(course))
        if key == 'new':
            return qs.exclude(_other_course(course))
        if key == 'nogroup':
            return qs.exclude(Exists(Group.objects.filter(course=course, enrolled_students=OuterRef('pk'))))
        return qs

    if key in ('expiring', 'notjoined'):
        from .membership import filter_by_stage
        return filter_by_stage(qs, {'expiring': 'expiring', 'notjoined': 'nogroup'}[key], course)
    if key == 'absent':
        session = session or AttendanceSession.objects.first()
        if not session:
            return Student.objects.none()
        return qs.exclude(Exists(Attendance.objects.filter(session=session, student=OuterRef('pk'))))
    if key in ('noprice_old', 'noprice_new'):
        qs = qs.exclude(Exists(PaymentPlan.objects.filter(student=OuterRef('pk'), course=course)))
        return qs.filter(_other_course(course)) if key == 'noprice_old' else qs.exclude(_other_course(course))
    if key in ('unpaid', 'partial', 'full', 'debt', 'paid_any', 'under50', 'over50'):
        qs = _money(qs, course).filter(has_plan=True)
        if key == 'under50':
            return qs.filter(plan_total__gt=0, paid_total__lt=F('plan_total') * 0.5)
        if key == 'over50':
            return qs.filter(paid_total__gte=F('plan_total') * 0.5, paid_total__lt=F('plan_total'))
        if key == 'unpaid':
            return qs.filter(plan_total__gt=0, paid_total=0)
        if key == 'partial':
            return qs.filter(paid_total__gt=0, paid_total__lt=F('plan_total'))
        if key == 'full':
            return qs.filter(paid_total__gte=F('plan_total'))
        if key == 'debt':
            return qs.filter(paid_total__lt=F('plan_total'))
        return qs.filter(paid_total__gt=0)
    return qs


def group_rows(course, groups, topic):
    """Har bir guruh: jami / bajarmagan / foiz / operator."""
    qs, submitted = homework_students(course, groups, topic)
    ids = set(qs.values_list('id', flat=True))
    done = set(Task.objects.filter(topic=topic).values_list('student_id', flat=True))
    members = {}
    for gid, sid in Student.groups.through.objects.filter(
            group_id__in=[g.id for g in groups]).values_list('group_id', 'student_id'):
        if sid in ids:
            members.setdefault(gid, []).append(sid)
    rows = []
    for g in groups:
        total = len(members.get(g.id, []))
        if not total:
            continue
        ok = sum(1 for s in members[g.id] if s in done)
        rows.append({
            'group': g, 'total': total, 'missing': total - ok, 'percent': round(ok * 100 / total),
            'operator': ', '.join(o.user.get_full_name() or o.user.username for o in g.operators.all()),
        })
    return sorted(rows, key=lambda r: r['percent'])


def monthly_income(course, months=6, exclude_students=()):
    from django.db.models.functions import TruncMonth
    from django.utils import timezone
    names = ['Yanvar', 'Fevral', 'Mart', 'Aprel', 'May', 'Iyun',
             'Iyul', 'Avgust', 'Sentabr', 'Oktabr', 'Noyabr', 'Dekabr']
    today = timezone.localdate()
    keys = []
    for back in range(months - 1, -1, -1):
        y, m = divmod(today.year * 12 + today.month - 1 - back, 12)
        keys.append((y, m + 1))
    qs = Payment.objects.filter(paid_at__gte=today.replace(year=keys[0][0], month=keys[0][1], day=1))
    if course:
        qs = qs.filter(plan__course=course)
    if exclude_students:
        qs = qs.exclude(plan__student_id__in=list(exclude_students))
    sums = {(r['m'].year, r['m'].month): r['s']
            for r in qs.annotate(m=TruncMonth('paid_at')).values('m').annotate(s=Sum('amount'))}
    top = max(sums.values(), default=0) or 1
    return [{'label': names[m - 1], 'sum': sums.get((y, m), 0), 'width': round(sums.get((y, m), 0) * 100 / top)}
            for y, m in keys]
