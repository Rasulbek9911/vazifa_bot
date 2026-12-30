"""Telegram WebApp orqali panelga kirish + xodimlarni Telegram'ga bog'lash sahifasi."""
import json
import logging

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .models import StaffTelegram
from .staff_telegram import (
    get_active_link, link_staff, retry_panel_button, staff_users, unlink_staff,
    verify_panel_initdata,
)

logger = logging.getLogger(__name__)


def _home_url(user):
    from .context_processors import home_url
    return home_url(user)


# ────────────────── WebApp kirish ──────────────────

def _safe_next(value):
    """Faqat o'z saytimizdagi nisbiy yo'l (open redirect bo'lmasin)."""
    if value and url_has_allowed_host_and_scheme(value, allowed_hosts=None) and value.startswith('/') \
            and not value.startswith('//'):
        return value
    return ''


def tg_panel_entry(request):
    """Menu Button / inline tugma ochadigan sahifa — JS initData'ni /tg-panel/auth/ ga yuboradi.
    ?next=/talabalar/5/ — bildirishnoma tugmasi login'dan keyin shu sahifaga olib boradi."""
    return render(request, 'tg_panel/entry.html', {'next': _safe_next(request.GET.get('next'))})


@require_POST
def tg_panel_auth(request):
    try:
        body = json.loads(request.body or b'{}')
        init_data = body.get('init_data', '')
        next_url = _safe_next(body.get('next'))
    except (ValueError, AttributeError):
        init_data, next_url = '', ''

    telegram_id = verify_panel_initdata(init_data)
    if not telegram_id:
        return JsonResponse({'ok': False, 'error': "Telegram imzosi noto'g'ri yoki eskirgan"}, status=401)

    link = get_active_link(telegram_id)
    if not link:
        logger.warning("tg-panel: bog'lanmagan telegram_id=%s kirishga urindi", telegram_id)
        return JsonResponse({
            'ok': False,
            'error': "Sizning Telegram akkauntingiz panelga bog'lanmagan. Admin bilan bog'laning.",
            'telegram_id': telegram_id,
        }, status=403)

    login(request, link.user, backend='django.contrib.auth.backends.ModelBackend')
    request.session['tg_panel'] = True
    link.last_login_at = timezone.now()
    link.save(update_fields=['last_login_at'])
    logger.info("tg-panel: %s (telegram_id=%s) kirdi", link.user.username, telegram_id)
    return JsonResponse({'ok': True, 'redirect': next_url or _home_url(link.user)})


# ────────────────── Xodimlar (superadmin) ──────────────────

def _superadmin_only(request):
    return request.user.is_superuser


@login_required
def staff_list(request):
    if not _superadmin_only(request):
        return redirect('/followup/')

    # RelatedObjectDoesNotExist AttributeError'dan meros oladi — getattr default ishlaydi
    rows = [{'user': u, 'link': getattr(u, 'staff_telegram', None),
             'salary': getattr(u, 'salary', None)} for u in staff_users().select_related('salary')]
    return render(request, 'dashboard/staff.html', {'rows': rows})


@login_required
@require_POST
def staff_link(request, user_id):
    if not _superadmin_only(request):
        return redirect('/followup/')
    user = get_object_or_404(User, id=user_id, is_active=True)
    if 'first_name' in request.POST:
        first = request.POST.get('first_name', '').strip()[:150]
        if not first:
            messages.error(request, "Ism bo'sh bo'lmasligi kerak.")
            return redirect('/xodimlar/')
        user.first_name = first
        user.last_name = request.POST.get('last_name', '').strip()[:150]
        user.save(update_fields=['first_name', 'last_name'])
    if 'fixed_salary' in request.POST:
        _save_salary(user, request.POST.get('fixed_salary'))
    raw = request.POST.get('telegram_id', '').strip()
    if not raw:
        messages.success(request, f"{user.username} saqlandi.")
        return redirect('/xodimlar/')
    if not raw.isdigit():
        messages.error(request, "Telegram ID faqat raqamlardan iborat bo'lishi kerak.")
        return redirect('/xodimlar/')
    link, error = link_staff(user, int(raw), linked_by=request.user)
    if error:
        messages.error(request, error)
        return redirect('/xodimlar/')

    if link.menu_button_set:
        messages.success(request, f"{user.username} bog'landi — botda \"📊 Panel\" tugmasi paydo bo'ldi.")
    else:
        messages.warning(
            request,
            f"{user.username} bog'landi, lekin tugma o'rnatilmadi: xodim avval botga /start bossin "
            f"(shunda tugma avtomatik chiqadi).",
        )
    return redirect('/xodimlar/')


@login_required
@require_POST
def staff_unlink(request, user_id):
    if not _superadmin_only(request):
        return redirect('/followup/')
    if unlink_staff(user_id):
        messages.success(request, "Bog'lanish o'chirildi, Panel tugmasi olib tashlandi.")
    return redirect('/xodimlar/')


@login_required
@require_POST
def staff_retry(request, user_id):
    if not _superadmin_only(request):
        return redirect('/followup/')
    link = get_object_or_404(StaffTelegram, user_id=user_id)
    if retry_panel_button(link):
        messages.success(request, "Panel tugmasi o'rnatildi.")
    else:
        messages.warning(request, "Hali ham o'rnatilmadi — xodim botga /start bosganiga ishonch hosil qiling.")
    return redirect('/xodimlar/')


@login_required
@require_POST
def staff_rename(request, user_id):
    if not _superadmin_only(request):
        return redirect('/followup/')
    user = get_object_or_404(User, id=user_id, is_active=True)
    first = request.POST.get('first_name', '').strip()[:150]
    last = request.POST.get('last_name', '').strip()[:150]
    if not first:
        messages.error(request, "Ism bo'sh bo'lmasligi kerak.")
        return redirect('/xodimlar/')
    user.first_name = first
    user.last_name = last
    user.save(update_fields=['first_name', 'last_name'])
    messages.success(request, f"{user.username} ismi o'zgartirildi.")
    return redirect('/xodimlar/')


def _save_salary(user, raw):
    from .models import StaffSalary
    raw = (raw or '').replace(' ', '')
    if raw.isdigit():
        StaffSalary.objects.update_or_create(user=user, defaults={'fixed_monthly': int(raw)})


@login_required
@require_POST
def staff_create(request):
    """Veb orqali yangi xodim (operator / ustoz / admin) qo'shish. Parol faqat bir marta ko'rsatiladi."""
    if not _superadmin_only(request):
        return redirect('/followup/')
    from .staff_admin import create_staff
    role = request.POST.get('role', 'operator')
    name = request.POST.get('full_name', '').strip()
    raw = request.POST.get('telegram_id', '').strip()
    if not name or not raw.isdigit():
        messages.error(request, "Ism va Telegram ID (faqat raqam) kiritilishi shart.")
        return redirect('/xodimlar/')
    user, password, link, error = create_staff(role, name, int(raw), created_by=request.user)
    if user is not None:
        _save_salary(user, request.POST.get('fixed_salary'))
    if user is None:
        messages.error(request, error or "Xodim qo'shilmadi.")
    else:
        messages.success(request, f"Xodim qo'shildi. Login: {user.username} · Parol: {password} (faqat hozir ko'rinadi, saqlab oling)")
        if error:
            messages.warning(request, error)
    return redirect('/xodimlar/')


@login_required
@require_POST
def staff_deactivate(request, user_id):
    if not _superadmin_only(request):
        return redirect('/followup/')
    from .staff_admin import deactivate_staff
    user = get_object_or_404(User, id=user_id, is_active=True)
    if user.is_superuser or user.id == request.user.id:
        messages.error(request, "Superadminni o'chirib bo'lmaydi.")
    else:
        deactivate_staff(user)
        messages.success(request, f"{user.username} o'chirildi (ish tarixi saqlanadi).")
    return redirect('/xodimlar/')
