"""Kurs talabalarini to'lov holati bo'yicha BITTA aniq guruhga ajratish.

Barcha statistika (to'lovlar sahifasi, talabalar bazasi) shu yerdan hisoblanadi — shuning uchun
yig'indilar doim mos tushadi: ACTIVE + REMOVED + REGISTERED + UNCLEAR = kursdagi jami talaba.

  ACTIVE     — kirish huquqi bor: tekin / to'liq to'lagan / muddati tugamagan (yoki qo'lda kursda kamida 1 ta to'lov).
               Tekinlar (`free`) shu guruhning ichida alohida sanaladi.
  REMOVED    — muddati tugab guruh/kanaldan chiqarilgan (yoki admin bloklagan). To'lab qaytsa —
               muddat tiklanishi bilan o'zi ACTIVE ga o'tadi (alohida amal kerak emas).
  REGISTERED — botda ro'yxatdan o'tgan, lekin hali to'lamagan (rejasi yo'q yoki to'lovi yo'q).
  UNCLEAR    — ma'lumot ziddiyatli, qo'lda tekshirish kerak (sababi `reason` da).
"""
from datetime import date

ACTIVE, REMOVED, REGISTERED, UNCLEAR = 'active', 'removed', 'registered', 'unclear'
BUCKET_LABELS = {
    ACTIVE: 'Aktiv',
    REMOVED: 'Chiqarilgan',
    REGISTERED: "Ro'yxatdan o'tgan, to'lamagan",
    UNCLEAR: 'Noaniq',
}
FREE = 'free'  # filtr kaliti: aktivlar ichidagi tekinlar
GRACE = 'grace'  # filtr kaliti: to'lamagan, lekin admin/operator imtiyozli muddat bergan
# «Ro'yxatdan o'tgan, to'lamagan» ning ichki bo'linishi (Telegram guruhiga nisbatan)
REG_IN, REG_LEFT, REG_NEVER = 'reg_in', 'reg_left', 'reg_never'
REG_LABELS = {REG_IN: "Guruhda turibdi (to'lamagan)", REG_LEFT: 'Guruhdan chiqib ketgan', REG_NEVER: 'Guruhga kirmagan'}


def reg_sub(membership):
    if membership and membership.group_left_at:
        return REG_LEFT
    if membership and membership.group_joined_at:
        return REG_IN
    return REG_NEVER


def classify(course, plan, paid, membership, today=None):
    """→ (bucket, reason, free). `paid` — shu reja bo'yicha to'langan jami summa."""
    today = today or date.today()
    mstatus = membership.status if membership else 'active'

    if plan is None:
        return REGISTERED, "To'lov rejasi yo'q", False

    free = plan.total_amount == 0
    deadline = plan.effective_deadline()
    complete = plan.total_amount > 0 and paid >= plan.total_amount

    if mstatus == 'removed_blocked':
        return REMOVED, 'Admin tomonidan bloklangan', free

    if course.payment_mode == 'bot' and not free and not complete and paid == 0 and deadline and deadline >= today:
        # To'lov yo'q, faqat admin/operator bergan imtiyozli muddat — AKTIV emas, to'lamagan hisoblanadi
        return REGISTERED, "Imtiyozli muddat %s gacha (to'lamagan)" % deadline.strftime('%d.%m.%Y'), False

    if course.payment_mode == 'manual':
        has_access = free or paid > 0
    else:
        has_access = free or complete or bool(deadline and deadline >= today)

    if has_access:
        if mstatus == 'removed_unpaid':
            return UNCLEAR, "To'lov/muddat bor, lekin a'zolik hali «chiqarilgan» (qayta tiklanmagan)", free
        return ACTIVE, '', free

    if mstatus == 'removed_unpaid':
        return REMOVED, ("Muddati %s da tugagan" % deadline.strftime('%d.%m.%Y')) if deadline else "To'lamagani uchun chiqarilgan", False
    if deadline and deadline < today:
        return REMOVED, "Muddati %s da tugagan (hali chiqarilmagan)" % deadline.strftime('%d.%m.%Y'), False
    if paid == 0:
        return REGISTERED, "Reja bor, to'lov yo'q", False
    return UNCLEAR, "To'lov bor, lekin muddat belgilanmagan", False


def course_buckets(course, today=None):
    """{student_id: {'bucket','reason','free','plan','paid','membership'}} — kursdagi barcha talaba.
    Talaba kursda hisoblanadi: rejasi, a'zoligi, ro'yxatdan o'tgan kursi yoki guruhi shu kursda bo'lsa."""
    from django.db.models import Sum
    from .models import CourseMembership, PaymentPlan, Student

    today = today or date.today()
    plans = {p.student_id: p for p in PaymentPlan.objects.filter(course=course).annotate(paid_sum=Sum('payments__amount'))}
    members = {m.student_id: m for m in CourseMembership.objects.filter(course=course)}
    ids = set(plans) | set(members)
    ids |= set(Student.objects.filter(registered_course=course).values_list('id', flat=True))
    ids |= set(Student.objects.filter(groups__course=course).values_list('id', flat=True))

    out = {}
    for sid in ids:
        plan = plans.get(sid)
        paid = (plan.paid_sum or 0) if plan else 0
        member = members.get(sid)
        bucket, reason, free = classify(course, plan, paid, member, today)
        out[sid] = {'bucket': bucket, 'reason': reason, 'free': free, 'sub': reg_sub(member) if bucket == REGISTERED else '',
                  'grace': plan.effective_deadline() if (bucket == REGISTERED and plan and paid == 0 and plan.effective_deadline()) else None, 'plan': plan, 'paid': paid, 'membership': member}
    return out


def summarize(buckets):
    """Statistika: sonlar, tekinlar va pul. NOANIQ talabalar puli hisobga KIRMAYDI (`unclear_paid`
    da alohida ko'rsatiladi). Kutilgan/qolgan summa faqat aktivlardan."""
    s = {ACTIVE: 0, REMOVED: 0, REGISTERED: 0, UNCLEAR: 0, FREE: 0, 'total': len(buckets),
         REG_IN: 0, REG_LEFT: 0, REG_NEVER: 0, GRACE: 0,
         'received': 0, 'received_removed': 0, 'unclear_paid': 0, 'expected': 0, 'remaining': 0}
    for b in buckets.values():
        s[b['bucket']] += 1
        if b['sub']:
            s[b['sub']] += 1
        if b['grace']:
            s[GRACE] += 1
        if b['bucket'] == UNCLEAR:
            s['unclear_paid'] += b['paid']
            continue
        s['received'] += b['paid']
        if b['bucket'] == ACTIVE:
            if b['free']:
                s[FREE] += 1
            elif b['plan']:
                s['expected'] += b['plan'].total_amount
                s['remaining'] += max(0, b['plan'].total_amount - b['paid'])
        elif b['bucket'] == REMOVED:
            s['received_removed'] += b['paid']
    return s


def ids_in(buckets, bucket):
    """Berilgan guruhdagi talaba id'lari ('free' — aktivlar ichidagi tekinlar)."""
    if bucket == FREE:
        return [sid for sid, b in buckets.items() if b['bucket'] == ACTIVE and b['free']]
    if bucket == GRACE:
        return [sid for sid, b in buckets.items() if b['grace']]
    if bucket in REG_LABELS:
        return [sid for sid, b in buckets.items() if b['sub'] == bucket]
    return [sid for sid, b in buckets.items() if b['bucket'] == bucket]


def removed_at(membership):
    """Chiqarilgan sana (taxminan): guruh/kanaldan chiqarilgan vaqt, bo'lmasa a'zolik yangilangan vaqt."""
    if not membership:
        return None
    dates = [d for d in (membership.group_left_at, membership.channel_left_at) if d]
    return max(dates) if dates else membership.updated_at
