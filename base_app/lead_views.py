"""Lidlar: /start bosgan, lekin ro'yxatdan o'tishni tugatmaganlar — operator bog'lanadi va yo'naltiradi."""
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Lead, Student
from .support import user_role

STEP_LABELS = {
    'start': "Faqat /start bosdi",
    'full_name': "Ism kiritmadi",
    'course': "Kurs tanlamadi",
    'viloyat': "Viloyat tanlamadi",
    'tuman': "Tuman tanlamadi",
    'phone': "Telefon bermadi",
    'role': "Rol tanlamadi",
    'math_score': "Ball kiritmadi",
}
STEP_HINTS = {
    'start': "Ism so'ralganda to'xtagan. Botga o'tib ismini yozishni tushuntiring.",
    'full_name': "Ismini yozmagan. To'liq F.I.Sh yozish kerakligini ayting.",
    'course': "Kursni tanlamagan. Qaysi kurs kerakligini so'rang va tavsiya qiling.",
    'viloyat': "Viloyatni tanlamagan. Tugmalardan tanlash kerakligini ayting.",
    'tuman': "Tumanni tanlamagan. Tugmalardan tanlash kerakligini ayting.",
    'phone': "Telefon raqamini bermagan. '📱 Raqamni yuborish' tugmasini bosishni ayting.",
    'role': "Rolni (talaba/o'qituvchi) tanlamagan.",
    'math_score': "Ballini yozmagan. 0–35 oralig'ida raqam yozishni ayting.",
}
DEFAULT_NUDGE = (
    "Assalomu alaykum! Siz botimizga kirgan edingiz, lekin ro'yxatdan o'tish tugamadi. "
    "Yakunlash uchun /start ni bosing — bir necha daqiqa vaqt oladi. "
    "Savolingiz bo'lsa, shu yerga yozing."
)
PAGE_SIZE = 50


def _check_role(user):
    if user_role(user) == 'teacher':
        raise PermissionDenied


def incomplete_leads():
    """Ro'yxatdan to'liq o'tmagan lidlar (kurs + telefon yo'q)."""
    done = Student.objects.filter(registered_course__isnull=False).exclude(phone__isnull=True).exclude(phone='')
    return Lead.objects.exclude(telegram_id__in=done.values('telegram_id'))


@login_required
def lead_list(request):
    _check_role(request.user)
    base = incomplete_leads()
    q = request.GET.get('q', '').strip()
    step = request.GET.get('step', '')
    show = request.GET.get('show', 'new')  # new | contacted | all

    qs = base
    if q:
        qs = qs.filter(Q(first_name__icontains=q) | Q(username__icontains=q.lstrip('@')) | Q(telegram_id__icontains=q))
    step_counts = {k: qs.filter(step=k).count() for k in STEP_LABELS}
    if step in STEP_LABELS:
        qs = qs.filter(step=step)
    counts = {
        'new': qs.filter(contacted_at__isnull=True).count(),
        'contacted': qs.filter(contacted_at__isnull=False).count(),
    }
    if show == 'new':
        qs = qs.filter(contacted_at__isnull=True)
    elif show == 'contacted':
        qs = qs.filter(contacted_at__isnull=False)

    page = Paginator(qs.select_related('contacted_by'), PAGE_SIZE).get_page(request.GET.get('page'))
    for lead in page.object_list:
        lead.step_label = STEP_LABELS.get(lead.step, lead.step)
        lead.hint = STEP_HINTS.get(lead.step, '')
    params = {k: v for k, v in request.GET.items() if k != 'page' and v}
    return render(request, 'leads/list.html', {
        'page': page, 'q': q, 'step': step, 'show': show, 'counts': counts,
        'step_chips': [(k, label, step_counts[k]) for k, label in STEP_LABELS.items()],
        'qs_without_step': urlencode({k: v for k, v in params.items() if k != 'step'}),
        'qs_without_show': urlencode({k: v for k, v in params.items() if k != 'show'}),
        'qs_no_page': urlencode(params), 'default_nudge': DEFAULT_NUDGE,
        'is_super': request.user.is_superuser,
    })


def _back(request):
    return redirect(request.POST.get('next') or '/lidlar/')


@login_required
@require_POST
def lead_contact(request, lead_id):
    """Aloqa qilindi deb belgilash + izoh."""
    _check_role(request.user)
    lead = get_object_or_404(Lead, id=lead_id)
    note = (request.POST.get('note') or '').strip()
    lead.contacted_at = timezone.now()
    lead.contacted_by = request.user
    if note:
        lead.note = note[:2000]
    lead.save(update_fields=['contacted_at', 'contacted_by', 'note'])
    return _back(request)


@login_required
@require_POST
def lead_send(request, lead_id):
    """Botdan lidga xabar yuborish (u bot bilan yozishgan, shuning uchun yetib boradi)."""
    from .bot_utils import _call_telegram_api

    _check_role(request.user)
    lead = get_object_or_404(Lead, id=lead_id)
    text = (request.POST.get('text') or '').strip() or DEFAULT_NUDGE
    result = _call_telegram_api('sendMessage', {'chat_id': lead.telegram_id, 'text': text[:4096]})
    if result.get('ok'):
        lead.contacted_at = timezone.now()
        lead.contacted_by = request.user
        lead.note = (lead.note + f"\n[{timezone.localtime():%d.%m %H:%M}] Botdan yozildi").strip()[:2000]
        lead.save(update_fields=['contacted_at', 'contacted_by', 'note'])
        messages.success(request, "Xabar yuborildi.")
    else:
        why = result.get('description') or "yuborib bo'lmadi"
        messages.error(request, f"Yuborilmadi: {why}")
    return _back(request)
