"""Pullik kursni sotib olgan talaba uning guruhi/kanalida bormi — profil va ro'yxat filtri uchun.

"Sotib olgan": payment_mode='manual' kursda — kamida bitta to'lovi bor (plastik/naqd, muddat
yuritilmaydi); payment_mode='bot' kursda — to'lov muddati (effective_deadline) hali tugamagan.

Manba — CourseMembership (bot chat_member update'lari orqali yangilanadi). "Ichida" degani:
*_joined_at bor va *_left_at bo'sh (qayta qo'shilganda left_at tozalanadi). Bot guruh/kanalda
admin bo'lmasa update kelmaydi — profildagi "Jonli tekshirish" getChatMember bilan aniqlaydi."""
from django.db.models import Exists, OuterRef, Q, Sum
from django.utils import timezone

STATE_FULL = 'full'
STATE_PARTIAL = 'partial'
STATE_NONE = 'none'
# Faqat filtr uchun: sotib olgan, lekin bittasiga kirmagan
STATE_NO_CHANNEL = 'nochannel'   # guruhda bor, kanalga kirmagan
STATE_NO_GROUP = 'nogroup'       # kanalda bor (yoki kanalsiz kurs), guruhga kirmagan
STATE_LABELS = {
    STATE_FULL: "🟢 To'liq",
    STATE_PARTIAL: "🟡 Chala",
    STATE_NONE: "🔴 Qo'shilmagan",
    STATE_NO_CHANNEL: "📢 Kanalga kirmagan",
    STATE_NO_GROUP: "👥 Guruhga kirmagan",
}


def paid_courses():
    """Operator tizimi yoqilgan (support_enabled) kurslar — eski kurslarga tegilmaydi."""
    from .models import Course
    return Course.objects.filter(support_enabled=True, is_active=True).order_by('name')


def _has_bought(plan, paid_sum, today) -> bool:
    if plan.total_amount == 0:  # tekin reja (Narx turi: Tekin)
        return True
    if plan.course.payment_mode == 'bot':
        deadline = plan.effective_deadline()
        return bool(deadline and deadline >= today)
    return (paid_sum or 0) > 0


def _state(in_group: bool, in_channel: bool, has_channel: bool) -> str:
    if in_group and (in_channel or not has_channel):
        return STATE_FULL
    if in_group or (has_channel and in_channel):
        return STATE_PARTIAL
    return STATE_NONE


def student_membership_rows(student):
    """Profil uchun: talaba yozilgan (registered_course / guruh) yoki to'lov rejasi bor har bir
    pullik kurs bo'yicha holat. To'lov rejasi bo'lmasa ham a'zolik ko'rinadi (operator
    havola berishi uchun)."""
    from .models import Course, CourseMembership, PaymentPlan

    today = timezone.localdate()
    plans = {
        p.course_id: p for p in
        PaymentPlan.objects.filter(student=student, course__support_enabled=True, course__is_active=True)
        .select_related('course').annotate(paid_sum=Sum('payments__amount'))
    }
    group_by_course = {g.course_id: g for g in student.groups.all() if g.course_id}
    course_ids = set(plans) | {cid for cid in group_by_course} | (
        {student.registered_course_id} if student.registered_course_id else set())
    courses = Course.objects.filter(id__in=course_ids, support_enabled=True, is_active=True).order_by('name')
    memberships = {m.course_id: m for m in CourseMembership.objects.filter(student=student)}

    rows = []
    for course in courses:
        plan = plans.get(course.id)
        m = memberships.get(course.id)
        in_group = bool(m and m.group_joined_at and not m.group_left_at)
        in_channel = bool(m and m.channel_joined_at and not m.channel_left_at)
        has_channel = bool(course.channel_telegram_id)
        state = _state(in_group, in_channel, has_channel)
        rows.append({
            'course': course,
            'plan': plan,
            'group': group_by_course.get(course.id),
            'bought': bool(plan and _has_bought(plan, plan.paid_sum, today)),
            'paid_sum': (plan.paid_sum or 0) if plan else 0,
            'deadline': plan.effective_deadline() if plan else None,
            'in_group': in_group,
            'in_channel': in_channel,
            'has_channel': has_channel,
            'channels': __import__('base_app.channels', fromlist=['x']).channel_states(student, course) if has_channel else [],
            'groups_all': list(course.groups.exclude(telegram_group_id__isnull=True).exclude(telegram_group_id='').order_by('name')),
            'multi_groups': [g for g in student.groups.all() if g.course_id == course.id] if len([g for g in student.groups.all() if g.course_id == course.id]) > 1 else [],
            'multi_channels': [ch for ch, inside in __import__('base_app.channels', fromlist=['x']).channel_states(student, course) if inside] if has_channel and len([1 for ch, inside in __import__('base_app.channels', fromlist=['x']).channel_states(student, course) if inside]) > 1 else [],
            'membership_status': m.get_status_display() if m else None,
            'state': state,
            'state_label': STATE_LABELS[state],
        })
    return rows


def bulk_states(student_ids):
    """Ro'yxat sahifasi uchun: {student_id: [(kurs_nomi, state)]} — faqat sotib olgan kurslari.
    Sahifadagi talabalar uchun 2 ta so'rov (har talabaga alohida emas)."""
    from .models import CourseMembership, PaymentPlan

    today = timezone.localdate()
    plans = (
        PaymentPlan.objects.filter(student_id__in=student_ids, course__support_enabled=True, course__is_active=True)
        .select_related('course').annotate(paid_sum=Sum('payments__amount'))
    )
    memberships = {
        (m.student_id, m.course_id): m
        for m in CourseMembership.objects.filter(student_id__in=student_ids, course__support_enabled=True, course__is_active=True)
    }
    result = {}
    for plan in plans:
        if not _has_bought(plan, plan.paid_sum, today):
            continue
        m = memberships.get((plan.student_id, plan.course_id))
        in_group = bool(m and m.group_joined_at and not m.group_left_at)
        in_channel = bool(m and m.channel_joined_at and not m.channel_left_at)
        state = _state(in_group, in_channel, bool(plan.course.channel_telegram_id))
        result.setdefault(plan.student_id, []).append((plan.course.name, state))
    return result


def _course_conditions(course):
    from .models import CourseMembership, Payment, PaymentPlan

    if course.payment_mode == 'bot':
        today = timezone.localdate()
        paid = Exists(
            PaymentPlan.objects.filter(student=OuterRef('pk'), course=course)
            .filter(Q(access_until__gte=today) | Q(extended_until__gte=today) | Q(total_amount=0))
        )
    else:
        paid = Exists(Payment.objects.filter(
            plan__student=OuterRef('pk'), plan__course=course, amount__gt=0,
        )) | Exists(PaymentPlan.objects.filter(student=OuterRef('pk'), course=course, total_amount=0))
    in_group = Exists(CourseMembership.objects.filter(
        student=OuterRef('pk'), course=course,
        group_joined_at__isnull=False, group_left_at__isnull=True,
    ))
    in_channel = Exists(CourseMembership.objects.filter(
        student=OuterRef('pk'), course=course,
        channel_joined_at__isnull=False, channel_left_at__isnull=True,
    ))
    return paid, in_group, in_channel


def filter_by_membership(qs, state: str, course=None):
    """Ro'yxat filtri: muddati amal qilayotgan (sotib olgan) talabalar orasidan berilgan
    holatdagilar. course berilmasa — istalgan pullik kurs bo'yicha mos kelsa kiradi."""
    courses = [course] if course else list(paid_courses())
    if not courses or state not in STATE_LABELS:
        return qs

    combined = Q(pk__in=[])
    for c in courses:
        paid, in_group, in_channel = _course_conditions(c)
        if c.channel_telegram_id:
            if state == STATE_FULL:
                cond = paid & in_group & in_channel
            elif state == STATE_PARTIAL:
                cond = paid & ((in_group & ~in_channel) | (~in_group & in_channel))
            elif state == STATE_NO_CHANNEL:
                cond = paid & in_group & ~in_channel
            elif state == STATE_NO_GROUP:
                cond = paid & ~in_group & in_channel
            else:
                cond = paid & ~in_group & ~in_channel
        else:
            if state == STATE_FULL:
                cond = paid & in_group
            elif state == STATE_NO_GROUP:
                cond = paid & ~in_group
            elif state in (STATE_PARTIAL, STATE_NO_CHANNEL):
                cond = Q(pk__in=[])  # kanalsiz kursda "chala"/"kanalga kirmagan" holat bo'lmaydi
            else:
                cond = paid & ~in_group
        combined |= cond
    return qs.filter(combined)


# ── Bosqich filtrlari (operator: talaba qayerda qolib ketgan) ───────────────
STAGE_LABELS = {
    'nogroup': "Guruh/kanalga kirmagan",
    'notbought': "Yozilgan, to'lamagan",
    'notask': "To'lagan, vazifa topshirmagan",
    'expiring': "Muddati 3 kun ichida tugaydi",
    'removed': "To'lamagani uchun chiqarilgan",
    'multigroup': "Bir kursda bir nechta guruh/kanalda",
}


def filter_by_stage(qs, stage: str, course=None):
    """nogroup — kursga yozilgan, lekin guruh (va kanal)ga hali kirmagan (operator havola beradi);
    notbought — kursga yozilgan, lekin sotib olmagan (muddati yo'q/tugagan);
    notask — sotib olgan, lekin shu kurs mavzulariga vazifa topshirmagan;
    expiring — muddati bugundan 3 kun ichida tugaydigan; removed — muddat tugagani uchun chiqarilgan."""
    from datetime import timedelta
    from .models import CourseMembership, Group, PaymentPlan, Task

    courses = [course] if course else list(paid_courses())
    if not courses or stage not in STAGE_LABELS:
        return qs
    today = timezone.localdate()
    combined = Q(pk__in=[])
    for c in courses:
        paid, in_group, in_channel = _course_conditions(c)
        in_course_group = Exists(Group.objects.filter(course=c, enrolled_students=OuterRef('pk')))
        enrolled = Q(registered_course=c) | in_course_group
        if stage == 'nogroup':
            joined_all = in_group & in_channel if c.channel_telegram_id else in_group
            combined |= enrolled & ~joined_all
        elif stage == 'notbought':
            combined |= enrolled & ~paid
        elif stage == 'notask':
            did_task = Exists(Task.objects.filter(student=OuterRef('pk'), topic__course=c))
            combined |= paid & ~did_task
        elif stage == 'expiring':
            combined |= Exists(
                PaymentPlan.objects.filter(student=OuterRef('pk'), course=c,
                                           access_until__range=(today, today + timedelta(days=3)))
                .filter(Q(extended_until__isnull=True) | Q(extended_until__lte=today + timedelta(days=3)))
            )
        elif stage == 'multigroup':
            from django.db.models import Count
            from .models import Student
            multi = Student.objects.filter(groups__course=c).annotate(n=Count('groups')).filter(n__gt=1)
            multi_ch = Student.objects.filter(channel_memberships__channel__course=c,
                                              channel_memberships__joined_at__isnull=False,
                                              channel_memberships__left_at__isnull=True) \
                .annotate(n=Count('channel_memberships')).filter(n__gt=1)
            combined |= Q(pk__in=multi.values('pk')) | Q(pk__in=multi_ch.values('pk'))
        else:  # removed
            combined |= Exists(CourseMembership.objects.filter(
                student=OuterRef('pk'), course=c, status='removed_unpaid'))
    return qs.filter(combined)


# ── Jonli tekshirish (bot va web uchun bitta mantiq) ────────────────────────
_INSIDE = {'member', 'administrator', 'creator', 'restricted'}


def _parallel_status(chat_ids, telegram_id):
    """getChatMember holatlari bir vaqtda (har biri o'z tezlik cheklovi bilan). Tartib saqlanadi."""
    from concurrent.futures import ThreadPoolExecutor
    from .bot_utils import get_chat_member_status
    if len(chat_ids) <= 1:
        return [get_chat_member_status(c, telegram_id) for c in chat_ids]
    with ThreadPoolExecutor(max_workers=min(8, len(chat_ids))) as ex:
        return list(ex.map(lambda c: get_chat_member_status(c, telegram_id), chat_ids))


def refresh_membership(student, course) -> dict:
    """getChatMember bilan kurs guruhi/kanalida borligini jonli tekshirib, CourseMembership'ni
    yangilaydi. Guruh — talabaning o'z guruhi, bo'lmasa kursning guruhlari orasidan topilgani
    (adminlar linkni qo'lda beradi, talaba hali DB'da guruhga biriktirilmagan bo'lishi mumkin;
    topilsa talaba guruhga ham biriktiriladi). Sinxron (HTTP) — botdan to_thread ichida chaqiring.
    -> {'in_group': True/False/None, 'in_channel': ..., 'has_group', 'has_channel'}; None — aniqlab bo'lmadi."""
    from .bot_utils import get_chat_member_status
    from .models import CourseMembership, Group

    now = timezone.now()
    m, _ = CourseMembership.objects.get_or_create(student=student, course=course)
    fields = []
    out = {'in_group': None, 'in_channel': None, 'has_channel': bool(course.channel_telegram_id), 'multi_groups': [], 'multi_channels': []}

    own = [g for g in student.groups.filter(course=course) if g.telegram_group_id]
    candidates = own or list(Group.objects.filter(course=course).exclude(telegram_group_id__isnull=True)
                             .exclude(telegram_group_id=''))
    out['has_group'] = bool(candidates)
    if candidates:
        found, known, inside_groups = None, False, []
        # Telegram so'rovlari bir vaqtda (ketma-ket emas) — /start sekin bo'lmasligi uchun.
        # Kursning barcha guruhlarini skanerlashda 6 tadan bo'lib tekshiramiz va topilgach to'xtaymiz.
        step = len(candidates) if own else 6
        for i in range(0, len(candidates), step):
            chunk = candidates[i:i + step]
            for g, st in zip(chunk, _parallel_status([g.telegram_group_id for g in chunk], student.telegram_id)):
                if st is None:
                    continue
                known = True
                if st in _INSIDE:
                    inside_groups.append(g)
                    found = found or g
            if found and not own:
                break
        # Talaba faqat BITTA guruhda bo'lishi kerak — bir nechtasida bo'lsa operatorga ogohlantirish
        out['multi_groups'] = [g.name for g in inside_groups] if len(inside_groups) > 1 else []
        if known:
            out['in_group'] = found is not None
            if found:
                m.group_joined_at = m.group_joined_at or now
                m.group_left_at = None
                if not student.groups.filter(id=found.id).exists():
                    student.groups.add(found)
            elif m.group_joined_at and not m.group_left_at:
                m.group_left_at = now
            fields += ['group_joined_at', 'group_left_at']

    from .channels import course_channels, set_channel_member
    chans = course_channels(course)
    out['has_channel'] = bool(chans)
    out['channels'] = []
    if chans:
        any_in, known_all = False, True
        for ch, st in zip(chans, _parallel_status([c.telegram_id for c in chans], student.telegram_id)):
            if st is None:
                known_all = False
                out['channels'].append({'title': ch.title or ch.telegram_id, 'in': None})
                continue
            inside = st in _INSIDE
            any_in = any_in or inside
            out['channels'].append({'title': ch.title or ch.telegram_id, 'in': inside})
            set_channel_member(student, ch, inside)
        # Kanallardan BIRORTASIDA bo'lishi yetarli
        out['in_channel'] = True if any_in else (False if known_all else None)
        inside_ch = [c['title'] for c in out['channels'] if c['in']]
        out['multi_channels'] = inside_ch if len(inside_ch) > 1 else []
    if fields:
        m.save(update_fields=fields + ['updated_at'])
    return out


def sync_support_memberships(max_checks: int = 400) -> int:
    """Fon sinxronizatsiyasi: sotib olgan, lekin holati "To'liq" bo'lmagan (yoki hali tekshirilmagan)
    talabalarni getChatMember bilan jonli tekshiradi — chat_member update'lari yo'qolsa ham
    ro'yxat filtri to'g'ri bo'lib turishi uchun. Eng uzoq tekshirilmaganlari birinchi.
    Sinxron (HTTP) — to_thread ichida chaqiring. -> tekshirilgan juftliklar soni."""
    from .models import CourseMembership, PaymentPlan

    today = timezone.localdate()
    plans = (
        PaymentPlan.objects.filter(course__support_enabled=True, course__is_active=True)
        .select_related('course', 'student').annotate(paid_sum=Sum('payments__amount'))
    )
    memberships = {(m.student_id, m.course_id): m
                   for m in CourseMembership.objects.filter(course__support_enabled=True, course__is_active=True)}
    todo = []
    for plan in plans:
        if not _has_bought(plan, plan.paid_sum, today):
            continue
        m = memberships.get((plan.student_id, plan.course_id))
        in_group = bool(m and m.group_joined_at and not m.group_left_at)
        in_channel = bool(m and m.channel_joined_at and not m.channel_left_at)
        if _state(in_group, in_channel, bool(plan.course.channel_telegram_id)) == STATE_FULL:
            continue
        todo.append((m.updated_at if m else None, plan.student, plan.course))
    from datetime import datetime
    todo.sort(key=lambda t: t[0] or timezone.make_aware(datetime(2000, 1, 1)))
    done = 0
    for _, student, course in todo[:max_checks]:
        try:
            refresh_membership(student, course)
            done += 1
        except Exception as e:
            print(f"⚠️ a'zolik sinxronizatsiyasi ({student.id}/{course.id}): {e}")
    return done
