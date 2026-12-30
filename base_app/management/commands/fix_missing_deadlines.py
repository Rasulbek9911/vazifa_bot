"""To'lovi bor, lekin access_until (muddat) yozilmagan rejalarni topadi va muddatni to'lovlar bo'yicha qayta hisoblaydi.

Bunday talabalar to'lov statistikasida «Noaniq» guruhiga tushadi. Odatiy sabab: to'lov kiritilgan paytda
kurs sanalari (start/end) yo'q bo'lgani uchun `extend_access` kunlarni hisoblay olmagan.

  manage.py fix_missing_deadlines            # faqat ko'rsatadi (hech narsa o'zgarmaydi)
  manage.py fix_missing_deadlines --apply    # access_until ni yozadi
  manage.py fix_missing_deadlines --course 14

Hisob extend_access bilan bir xil, lekin «bugun» o'rniga to'lov sanasi olinadi (kurs boshlanmagan bo'lsa — boshlanish sanasi).
Guruhga qo'shish/xabar yuborish QILINMAYDI — faqat muddat yoziladi."""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Sum

from base_app.models import PaymentPlan


def replay_deadline(plan):
    start = plan.course.start_date
    access = None
    for pay in plan.payments.order_by('paid_at', 'id'):
        days = plan.days_for_amount(pay.amount)
        if days <= 0:
            continue
        base_day = max(pay.paid_at, start) if start else pay.paid_at
        base = access if (access and access > base_day) else base_day
        access = base + timedelta(days=days)
    return access


class Command(BaseCommand):
    help = "To'lovi bor, lekin muddati yo'q rejalar uchun access_until ni hisoblaydi"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help="O'zgarishlarni bazaga yozish")
        parser.add_argument('--course', type=int, help='Faqat shu kurs id')

    def handle(self, *args, **opts):
        qs = (PaymentPlan.objects.select_related('student', 'course')
              .filter(access_until__isnull=True, extended_until__isnull=True, total_amount__gt=0)
              .annotate(paid_sum=Sum('payments__amount')).filter(paid_sum__gt=0))
        if opts.get('course'):
            qs = qs.filter(course_id=opts['course'])
        fixed = skipped = 0
        for plan in qs:
            if plan.paid_sum >= plan.total_amount:
                continue  # to'liq to'lagan — muddat kerak emas (har doim ruxsat)
            new = replay_deadline(plan)
            line = f"reja {plan.id} · {plan.student.full_name} (tg {plan.student.telegram_id}) · {plan.course.name} · to'langan {plan.paid_sum:,}/{plan.total_amount:,}"
            if not new:
                self.stdout.write(self.style.WARNING(f"O'TKAZILDI (kurs sanalari yoki kunlik narx yo'q): {line}"))
                skipped += 1
                continue
            self.stdout.write(f"{line} → muddat {new:%d.%m.%Y}")
            if opts['apply']:
                plan.access_until = new
                plan.save(update_fields=['access_until', 'updated_at'])
            fixed += 1
        mode = 'YOZILDI' if opts['apply'] else "faqat ko'rsatildi (yozish uchun --apply)"
        self.stdout.write(self.style.SUCCESS(f"{fixed} ta reja, {skipped} ta o'tkazildi — {mode}"))
