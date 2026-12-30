import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .click import build_checkout_url
from .models import Order, ClickMerchantTransaction
from .payme_views import _notify_telegram

logger = logging.getLogger(__name__)

# Click Merchant API xato kodlari (docs.click.uz)
ERR_SUCCESS = 0
ERR_SIGN_CHECK_FAILED = -1
ERR_INVALID_AMOUNT = -2
ERR_ACTION_NOT_FOUND = -3
ERR_ALREADY_PAID = -4
ERR_USER_NOT_FOUND = -5
ERR_TRANSACTION_NOT_FOUND = -6
ERR_FAILED_UPDATE = -7
ERR_BAD_REQUEST = -8
ERR_TRANSACTION_CANCELLED = -9

ACTION_PREPARE = '0'
ACTION_COMPLETE = '1'

PAYABLE_STATUSES = ('confirmed', 'payment_pending')


def _resp(click_trans_id, merchant_trans_id, error=ERR_SUCCESS, error_note='Success', **extra):
    data = {
        'click_trans_id': click_trans_id,
        'merchant_trans_id': merchant_trans_id,
        'error': error,
        'error_note': error_note,
    }
    data.update(extra)
    return JsonResponse(data)


def _sign_ok(post, action) -> bool:
    parts = [
        post.get('click_trans_id', ''),
        post.get('service_id', ''),
        settings.CLICK_SECRET_KEY,
        post.get('merchant_trans_id', ''),
    ]
    if action == ACTION_COMPLETE:
        parts.append(post.get('merchant_prepare_id', ''))
    parts += [post.get('amount', ''), post.get('action', ''), post.get('sign_time', '')]

    expected = hashlib.md5(''.join(str(p) for p in parts).encode()).hexdigest()
    return hmac.compare_digest(expected, post.get('sign_string', ''))


# ---------------------------------------------------------------------------
# Bitta Click service_id/webhook — 2 mahsulot: kitob buyurtmasi (Order, plain
# integer merchant_trans_id) va kurs to'lovi (PaymentIntent, "c<id>" prefiksli
# merchant_trans_id). Shu orqali bitta Merchant URL ostida to'qnashmaydi.
# ---------------------------------------------------------------------------

def _get_target(merchant_trans_id):
    """('book', Order|None) yoki ('course', PaymentIntent|None) qaytaradi."""
    if merchant_trans_id.startswith('c'):
        from base_app.models import PaymentIntent
        try:
            return 'course', PaymentIntent.objects.select_related('plan__student', 'plan__course').get(id=int(merchant_trans_id[1:]))
        except (PaymentIntent.DoesNotExist, ValueError, TypeError):
            return 'course', None

    try:
        return 'book', Order.objects.select_related('book').get(id=int(merchant_trans_id))
    except (Order.DoesNotExist, ValueError, TypeError):
        return 'book', None


def _amount_matches_decimal(expected, amount_str) -> bool:
    try:
        amount = Decimal(amount_str)
    except (InvalidOperation, TypeError):
        return False
    return amount == Decimal(expected)


def _notify_course_payment(plan, amount):
    from base_app.bot_utils import notify_student, reactivate_course_membership
    deadline = plan.effective_deadline()
    deadline_str = deadline.strftime('%d.%m.%Y') if deadline else '—'
    text = (
        f"✅ {plan.course.name} kursi uchun <b>{amount:,} so'm</b> to'lov qabul qilindi.\n"
        f"📅 Muddat: <b>{deadline_str}</b> gacha\n"
        f"💰 Qoldiq: <b>{plan.remaining():,} so'm</b>"
    )
    links = reactivate_course_membership(plan)
    if links:
        text += "\n\n✅ Guruh/kanalga qaytadan qo'shilishingiz mumkin:\n" + "\n".join(links)
    notify_student(plan.student.telegram_id, text)


def _handle_course_prepare(post, intent, click_trans_id, merchant_trans_id):
    from base_app.models import CourseClickTransaction

    if not _amount_matches_decimal(intent.amount, post.get('amount')):
        return _resp(click_trans_id, merchant_trans_id, ERR_INVALID_AMOUNT, "Summa mos emas")
    if intent.status == 'cancelled':
        return _resp(click_trans_id, merchant_trans_id, ERR_TRANSACTION_CANCELLED, "To'lov bekor qilingan")
    if intent.status == 'paid':
        return _resp(click_trans_id, merchant_trans_id, ERR_ALREADY_PAID, "Bu to'lov allaqachon yakunlangan")

    existing = CourseClickTransaction.objects.filter(click_trans_id=click_trans_id).first()
    if existing:
        if existing.state in (CourseClickTransaction.STATE_CANCELLED, CourseClickTransaction.STATE_CANCELLED_AFTER_CONFIRM):
            return _resp(click_trans_id, merchant_trans_id, ERR_TRANSACTION_CANCELLED, "Tranzaksiya bekor qilingan")
        return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_prepare_id=existing.id)

    tr = CourseClickTransaction.objects.create(
        intent=intent,
        click_trans_id=click_trans_id,
        click_paydoc_id=post.get('click_paydoc_id', ''),
        amount=post.get('amount'),
        state=CourseClickTransaction.STATE_CREATED,
    )
    return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_prepare_id=tr.id)


def _handle_course_complete(post, intent, click_trans_id, merchant_trans_id):
    from base_app.models import CourseClickTransaction, Payment

    tr = (
        CourseClickTransaction.objects
        .select_related('intent__plan__student', 'intent__plan__course')
        .filter(id=post.get('merchant_prepare_id'), click_trans_id=click_trans_id)
        .first()
    )
    if tr is None:
        return _resp(click_trans_id, merchant_trans_id, ERR_TRANSACTION_NOT_FOUND, "Tranzaksiya topilmadi")

    error = int(post.get('error') or 0)
    if error < 0:
        with transaction.atomic():
            if tr.state not in (CourseClickTransaction.STATE_CANCELLED, CourseClickTransaction.STATE_CANCELLED_AFTER_CONFIRM):
                tr.state = (
                    CourseClickTransaction.STATE_CANCELLED_AFTER_CONFIRM
                    if tr.state == CourseClickTransaction.STATE_CONFIRMED
                    else CourseClickTransaction.STATE_CANCELLED
                )
                tr.error = error
                tr.cancelled_at = timezone.now()
                tr.save(update_fields=['state', 'error', 'cancelled_at'])

            if tr.intent.status != 'paid':
                tr.intent.status = 'cancelled'
                tr.intent.save(update_fields=['status'])
        return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_confirm_id=tr.id)

    if tr.state == CourseClickTransaction.STATE_CONFIRMED:
        return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_confirm_id=tr.id)
    if tr.state in (CourseClickTransaction.STATE_CANCELLED, CourseClickTransaction.STATE_CANCELLED_AFTER_CONFIRM):
        return _resp(click_trans_id, merchant_trans_id, ERR_TRANSACTION_CANCELLED, "Tranzaksiya bekor qilingan")

    intent = tr.intent
    if intent.status == 'cancelled':
        with transaction.atomic():
            tr.state = CourseClickTransaction.STATE_CONFIRMED
            tr.confirmed_at = timezone.now()
            tr.save(update_fields=['state', 'confirmed_at'])
        return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_confirm_id=tr.id)

    with transaction.atomic():
        tr.state = CourseClickTransaction.STATE_CONFIRMED
        tr.confirmed_at = timezone.now()
        tr.save(update_fields=['state', 'confirmed_at'])

        intent.status = 'paid'
        intent.save(update_fields=['status'])

        plan = intent.plan
        Payment.objects.create(
            plan=plan, amount=intent.amount, paid_at=timezone.now().date(),
            note="Click orqali (bot)", method='click', intent=intent,
        )
        plan.extend_access(intent.amount)

    _notify_course_payment(plan, intent.amount)

    return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_confirm_id=tr.id)


def _amount_matches(order, amount_str) -> bool:
    return _amount_matches_decimal(order.total_price(), amount_str)


def _handle_prepare(post, order, click_trans_id, merchant_trans_id):
    if not _amount_matches(order, post.get('amount')):
        return _resp(click_trans_id, merchant_trans_id, ERR_INVALID_AMOUNT, "Summa mos emas")

    if order.status == 'cancelled':
        return _resp(click_trans_id, merchant_trans_id, ERR_TRANSACTION_CANCELLED, "Buyurtma bekor qilingan")
    if order.status == 'paid':
        return _resp(click_trans_id, merchant_trans_id, ERR_ALREADY_PAID, "Buyurtma allaqachon to'langan")
    if order.book.is_sold_out:
        return _resp(click_trans_id, merchant_trans_id, ERR_TRANSACTION_CANCELLED, order.book.sold_out_message())

    existing = ClickMerchantTransaction.objects.filter(click_trans_id=click_trans_id).first()
    if existing:
        if existing.state in (ClickMerchantTransaction.STATE_CANCELLED, ClickMerchantTransaction.STATE_CANCELLED_AFTER_CONFIRM):
            return _resp(click_trans_id, merchant_trans_id, ERR_TRANSACTION_CANCELLED, "Tranzaksiya bekor qilingan")
        return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_prepare_id=existing.id)

    tr = ClickMerchantTransaction.objects.create(
        order=order,
        click_trans_id=click_trans_id,
        click_paydoc_id=post.get('click_paydoc_id', ''),
        amount=post.get('amount'),
        state=ClickMerchantTransaction.STATE_CREATED,
    )
    order.status = 'payment_pending'
    order.step = 'payment'
    order.save(update_fields=['status', 'step', 'updated_at'])

    return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_prepare_id=tr.id)


def _handle_complete(post, order, click_trans_id, merchant_trans_id):
    tr = (
        ClickMerchantTransaction.objects
        .select_related('order', 'order__book')
        .filter(id=post.get('merchant_prepare_id'), click_trans_id=click_trans_id)
        .first()
    )
    if tr is None:
        return _resp(click_trans_id, merchant_trans_id, ERR_TRANSACTION_NOT_FOUND, "Tranzaksiya topilmadi")

    error = int(post.get('error') or 0)
    if error < 0:
        # Click tomonidan bekor qilingan / muvaffaqiyatsiz to'lov
        with transaction.atomic():
            if tr.state not in (ClickMerchantTransaction.STATE_CANCELLED, ClickMerchantTransaction.STATE_CANCELLED_AFTER_CONFIRM):
                tr.state = (
                    ClickMerchantTransaction.STATE_CANCELLED_AFTER_CONFIRM
                    if tr.state == ClickMerchantTransaction.STATE_CONFIRMED
                    else ClickMerchantTransaction.STATE_CANCELLED
                )
                tr.error = error
                tr.cancelled_at = timezone.now()
                tr.save(update_fields=['state', 'error', 'cancelled_at'])

            if tr.order.status != 'paid':
                tr.order.status = 'cancelled'
                tr.order.save(update_fields=['status', 'updated_at'])
        return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_confirm_id=tr.id)

    if tr.state == ClickMerchantTransaction.STATE_CONFIRMED:
        return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_confirm_id=tr.id)

    if tr.state in (ClickMerchantTransaction.STATE_CANCELLED, ClickMerchantTransaction.STATE_CANCELLED_AFTER_CONFIRM):
        return _resp(click_trans_id, merchant_trans_id, ERR_TRANSACTION_CANCELLED, "Tranzaksiya bekor qilingan")

    order = tr.order
    # Buyurtma shu orada (masalan foydalanuvchi botda "Boshqa kitob tanlash" bosgani uchun)
    # allaqachon bekor qilingan bo'lsa — pul Click tomonida ketgan bo'lsa ham, buni
    # eski/bekor qilingan buyurtmaga "to'landi" deb yopishtirmaymiz. Faqat tranzaksiyani
    # audit uchun tasdiqlangan deb belgilaymiz — admin panelda ko'rinib, qo'lda tekshiriladi.
    if order.status == 'cancelled':
        with transaction.atomic():
            tr.state = ClickMerchantTransaction.STATE_CONFIRMED
            tr.confirmed_at = timezone.now()
            tr.save(update_fields=['state', 'confirmed_at'])
        return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_confirm_id=tr.id)

    with transaction.atomic():
        tr.state = ClickMerchantTransaction.STATE_CONFIRMED
        tr.confirmed_at = timezone.now()
        tr.save(update_fields=['state', 'confirmed_at'])

        order.status = 'paid'
        order.step = 'done'
        order.save(update_fields=['status', 'step', 'updated_at'])
        order.attribute_conversion()

    _notify_telegram(
        order.telegram_id,
        f"✅ To'lov qabul qilindi! \"{order.book.title}\" kitobi uchun buyurtmangiz tasdiqlandi. "
        f"Tez orada operatorlarimiz siz bilan bog'lanadi.",
    )

    return _resp(click_trans_id, merchant_trans_id, ERR_SUCCESS, "Success", merchant_confirm_id=tr.id)


def _forward_to_toifatest(post, click_trans_id, merchant_trans_id):
    """Click so'rovini TOIFATEST loyihasining o'z ichki webhook'iga forward qiladi
    (Click kabinetida bitta Merchant URL ostida 2-service sifatida ro'yxatdan
    o'tgan, shuning uchun Click doim shu serverga POST qiladi)."""
    data = urlencode(post.dict()).encode()
    req = urllib.request.Request(
        settings.TOIFATEST_INTERNAL_URL,
        data=data,
        headers={
            'Content-Type': 'application/x-www-form-urlencoded',
            'X-Internal-Proxy-Key': settings.TOIFATEST_INTERNAL_PROXY_KEY,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return JsonResponse(json.loads(resp.read().decode()))
    except (urllib.error.URLError, TimeoutError, ValueError):
        logger.exception("TOIFATEST forward failed (trans_id=%s)", merchant_trans_id)
        # Click qayta urinib ko'rishi uchun "update error" qaytaramiz (doimiy xato emas)
        return _resp(click_trans_id, merchant_trans_id, ERR_FAILED_UPDATE, "Update error (proxy failed)")


@csrf_exempt
@require_POST
def book_click_callback(request):
    post = request.POST
    click_trans_id = post.get('click_trans_id', '')
    merchant_trans_id = post.get('merchant_trans_id', '')
    action = post.get('action', '')
    service_id = str(post.get('service_id', ''))

    if service_id == str(settings.TOIFATEST_CLICK_SERVICE_ID) and settings.TOIFATEST_CLICK_SERVICE_ID:
        return _forward_to_toifatest(post, click_trans_id, merchant_trans_id)

    if service_id != str(settings.CLICK_SERVICE_ID):
        return _resp(click_trans_id, merchant_trans_id, ERR_BAD_REQUEST, "Noto'g'ri service_id")

    if not _sign_ok(post, action):
        return _resp(click_trans_id, merchant_trans_id, ERR_SIGN_CHECK_FAILED, "SIGN CHECK FAILED!")

    kind, target = _get_target(merchant_trans_id)

    if kind == 'course':
        if target is None:
            return _resp(click_trans_id, merchant_trans_id, ERR_USER_NOT_FOUND, "To'lov topilmadi")
        if action == ACTION_PREPARE:
            return _handle_course_prepare(post, target, click_trans_id, merchant_trans_id)
        elif action == ACTION_COMPLETE:
            return _handle_course_complete(post, target, click_trans_id, merchant_trans_id)
        return _resp(click_trans_id, merchant_trans_id, ERR_ACTION_NOT_FOUND, "Action topilmadi")

    order = target
    if order is None or not order.book:
        return _resp(click_trans_id, merchant_trans_id, ERR_USER_NOT_FOUND, "Buyurtma topilmadi")

    if action == ACTION_PREPARE:
        return _handle_prepare(post, order, click_trans_id, merchant_trans_id)
    elif action == ACTION_COMPLETE:
        return _handle_complete(post, order, click_trans_id, merchant_trans_id)

    return _resp(click_trans_id, merchant_trans_id, ERR_ACTION_NOT_FOUND, "Action topilmadi")


def book_click_pay_redirect(request, order_id):
    """Click checkout havolasiga bizning domenimiz orqali yo'naltiradi (Payme'dagi book_pay_redirect kabi)."""
    order = get_object_or_404(Order.objects.select_related('book'), id=order_id)
    return_url = request.GET.get('return') or None
    checkout_url = build_checkout_url(order, return_url=return_url)

    html = f"""<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="0;url={checkout_url}">
<title>To'lovga o'tish...</title></head>
<body style="font-family:sans-serif;text-align:center;padding-top:60px;">
<p>To'lov sahifasiga yo'naltirilyapsiz...</p>
<p><a href="{checkout_url}">Agar avtomatik o'tmasa, shu yerni bosing</a></p>
<script>window.location.replace("{checkout_url}");</script>
</body></html>"""
    return HttpResponse(html)
