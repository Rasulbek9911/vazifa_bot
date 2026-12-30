"""Narx toifalari: oldingi kursda o'qigan / vebinarga qatnashgan / yangi talaba.
Toifani admin va operatorlar belgilaydi; to'lov rejasi (PaymentPlan.total_amount) shu narxda bo'ladi —
50% kitob sharti, kunlik narx va muddat ham shundan hisoblanadi."""
TIERS = [('old', "Oldingi kursda o'qigan"), ('webinar', "Vebinarga qatnashgan"), ('new', "Yangi talaba")]
TIER_LABELS = dict(TIERS)


def _custom(tier):
    """'c<id>' → CustomPriceTier yoki None."""
    if not (isinstance(tier, str) and tier.startswith('c') and tier[1:].isdigit()):
        return None
    from .models import CustomPriceTier
    return CustomPriceTier.objects.filter(id=int(tier[1:])).first()


def tier_label(tier) -> str:
    if tier == 'std':
        return "Standart narx"
    c = _custom(tier)
    return c.name if c else TIER_LABELS.get(tier, '')


def tier_price(course, tier):
    """Narx (so'm); toifa topilmasa None. Maxsus tur uchun 0 ham to'g'ri qiymat (tekin)."""
    if tier == 'std':
        return course.default_price or None
    c = _custom(tier)
    if c:
        return c.price
    return {'old': course.price_old, 'webinar': course.price_webinar, 'new': course.price_new}.get(tier) or None


def course_has_tiers(course) -> bool:
    return any((course.price_old, course.price_webinar, course.price_new))


def tier_options(course):
    """[(kod, nom, narx)] — kursning narxi belgilangan toifalari + superadmin qo'shgan maxsus turlar."""
    from .models import CustomPriceTier
    opts = [(k, label, tier_price(course, k)) for k, label in TIERS if tier_price(course, k)]
    if not opts and course.default_price:
        opts.append(('std', "Standart narx", course.default_price))
    opts += [(f'c{t.id}', t.name, t.price) for t in CustomPriceTier.objects.filter(is_active=True)]
    return opts


def get_tier(student, course) -> str:
    from .models import CourseMembership
    m = CourseMembership.objects.filter(student=student, course=course).only('price_tier').first()
    return m.price_tier if m else ''


def suggested_tier(student, course) -> str:
    """Taklif (belgilanmaydi): boshqa kursning guruhida bo'lgan — 'old', aks holda 'new'."""
    studied = student.groups.exclude(course__isnull=True).exclude(course=course).exists()
    return 'old' if studied else 'new'


def price_for(student, course):
    """Belgilangan toifa narxi. Toifa belgilanmagan bo'lsa — None (kursda toifalar bo'lmasa default_price)."""
    tier = get_tier(student, course)
    if tier:
        return tier_price(course, tier)
    if not course_has_tiers(course):
        return course.default_price
    return None


def set_tier(student, course, tier, user=None):
    """Toifani saqlaydi va to'lov rejasini shu narxda yaratadi/yangilaydi. → PaymentPlan.
    Diqqat: avval to'langan summalar bo'yicha berilgan muddat (access_until) qayta hisoblanmaydi."""
    from django.db import transaction
    from .models import CourseMembership, PaymentPlan
    price = tier_price(course, tier)
    if price is None or not tier_label(tier):
        raise ValueError("Bu toifa uchun narx belgilanmagan")
    with transaction.atomic():
        m, _ = CourseMembership.objects.get_or_create(student=student, course=course)
        m.price_tier = tier
        m.save(update_fields=['price_tier', 'updated_at'])
        plan, created = PaymentPlan.objects.get_or_create(
            student=student, course=course, defaults={'total_amount': price, 'created_by': user})
        was_free = (not created) and plan.total_amount == 0
        if not created and plan.total_amount != price:
            plan.total_amount = price
            plan.note = (plan.note + "\n" if plan.note else "") + f"Narx toifasi: {tier_label(tier)} ({price:,} so'm)"
            plan.save()
        if price == 0:
            # Tekin: kirish muddati cheklanmaydi (bot-kursda ham guruhdan chiqarilmaydi, "sotib olgan" hisoblanadi)
            from datetime import date
            until = course.end_date or date(2099, 12, 31)
            if not plan.extended_until or plan.extended_until < until:
                plan.extended_until = until
                plan.save(update_fields=['extended_until', 'updated_at'])
        elif was_free and plan.extended_until:
            plan.extended_until = None
            plan.save(update_fields=['extended_until', 'updated_at'])
    return plan


# Narxi hali aniqlanmagan (toifa/reja belgilanmagan) talabalar uchun TAXMINIY narx — superadmin
# kutilayotgan tushumni ko'rib turishi uchun. Hech narsa yozilmaydi: operator toifani belgilagach
# talaba haqiqiy narxga o'tadi.
ESTIMATE_OLD = 666_000   # boshqa kursda o'qigan
ESTIMATE_NEW = 720_000   # yangi talaba


def revenue_forecast(courses):
    """courses: Course iterable → kutilayotgan tushum:
    confirmed (rejalar bo'yicha), est_* (narxi noaniq talabalar, taxminiy), received (kelgan), remaining."""
    from django.db.models import Exists, OuterRef, Q, Sum
    from .models import Group, Payment, PaymentPlan, Student

    out = dict(confirmed=0, plans=0, est_old=0, est_new=0, est_old_sum=0, est_new_sum=0, received=0)
    for course in courses:
        plans = PaymentPlan.objects.filter(course=course)
        out['confirmed'] += plans.aggregate(s=Sum('total_amount'))['s'] or 0
        out['plans'] += plans.count()
        out['received'] += Payment.objects.filter(plan__course=course).aggregate(s=Sum('amount'))['s'] or 0
        noplan = (
            Student.objects.filter(Q(groups__course=course) | Q(registered_course=course)).distinct()
            .exclude(payment_plans__course=course)
            .annotate(was_old=Exists(
                Group.objects.filter(enrolled_students=OuterRef('pk')).exclude(course=course)
                .exclude(course__isnull=True)))
        )
        for _id, was_old in noplan.values_list('id', 'was_old'):  # id kerak: aks holda DISTINCT bo'yicha 2 qatorga qisqaradi
            if was_old:
                out['est_old'] += 1
            else:
                out['est_new'] += 1
    out['est_old_sum'] = out['est_old'] * ESTIMATE_OLD
    out['est_new_sum'] = out['est_new'] * ESTIMATE_NEW
    out['est_total'] = out['est_old_sum'] + out['est_new_sum']
    out['forecast'] = out['confirmed'] + out['est_total']
    out['remaining'] = max(0, out['forecast'] - out['received'])
    out['percent'] = round(out['received'] * 100 / out['forecast']) if out['forecast'] else 0
    out['est_old_price'], out['est_new_price'] = ESTIMATE_OLD, ESTIMATE_NEW
    return out
