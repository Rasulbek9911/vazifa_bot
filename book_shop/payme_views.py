import base64
import hmac
import json
import time
import urllib.request

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import Order, PaymeMerchantKey, PaymeTransaction
from .payme import build_checkout_url

# Payme Merchant API xato kodlari (developer.help.paycom.uz)
ERR_PERM_DENIED = -32504
ERR_METHOD_NOT_FOUND = -32601
ERR_ORDER_NOT_FOUND = -31050
ERR_ALREADY_PAID = -31051
ERR_ORDER_CANCELLED = -31052
ERR_INVALID_AMOUNT = -31001
ERR_TRANSACTION_NOT_FOUND = -31003
ERR_UNABLE_TO_PERFORM = -31008
ERR_UNABLE_TO_CANCEL = -31007
ERR_ORDER_BUSY = -31099
ERR_ALREADY_DONE = -31060

PAYABLE_STATUSES = ('confirmed', 'payment_pending')


def _now_ms() -> int:
    return int(time.time() * 1000)


def _rpc_error(rpc_id, code, message):
    return JsonResponse({
        'jsonrpc': '2.0',
        'id': rpc_id,
        'error': {
            'code': code,
            'message': {'uz': message, 'ru': message, 'en': message},
        },
    })


def _rpc_result(rpc_id, result):
    return JsonResponse({'jsonrpc': '2.0', 'id': rpc_id, 'result': result})


def _get_active_key() -> str:
    obj, _ = PaymeMerchantKey.objects.get_or_create(id=1, defaults={'key': settings.PAYME_KEY})
    return obj.key


def _set_active_key(new_key: str):
    PaymeMerchantKey.objects.update_or_create(id=1, defaults={'key': new_key})


def _check_auth(request) -> bool:
    auth = request.META.get('HTTP_AUTHORIZATION', '')
    if not auth.startswith('Basic '):
        return False
    try:
        decoded = base64.b64decode(auth[6:]).decode()
        login, _, key = decoded.partition(':')
    except Exception:
        return False
    return login == 'Paycom' and hmac.compare_digest(key, _get_active_key())


def _notify_telegram(telegram_id: str, text: str):
    token = settings.BOOK_BOT_TOKEN
    if not token or not telegram_id:
        return
    try:
        api_url = f"https://api.telegram.org/bot{token}/sendMessage"
        data = json.dumps({'chat_id': telegram_id, 'text': text}).encode()
        req = urllib.request.Request(api_url, data=data, headers={'Content-Type': 'application/json'})
        urllib.request.urlopen(req, timeout=5)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Bitta Payme merchant/webhook — 2 mahsulot: kitob buyurtmasi (Order, ac.order_id)
# va kurs to'lovi (PaymentIntent, ac.intent_id). account'da qaysi kalit borligiga
# qarab ajratiladi ('xuddi shu kalitlar bilan' — Payme kabinetida qo'shimcha sozlash
# shart emas).
# ---------------------------------------------------------------------------

def _get_target(account: dict):
    """('book', Order|None) yoki ('course', PaymentIntent|None) yoki (None, None) qaytaradi.

    Payme kassasida bitta `order_id` rekviziti bor: qiymat COURSE_ORDER_OFFSET dan
    katta bo'lsa — kurs to'lovi (intent id = qiymat - offset), aks holda kitob.
    Eski `intent_id` kaliti ham qo'llab-quvvatlanadi (orqaga moslik)."""
    from base_app.course_pay_gateway import COURSE_ORDER_OFFSET
    from base_app.models import PaymentIntent

    def _course(pk):
        try:
            return 'course', PaymentIntent.objects.select_related('plan__student', 'plan__course').get(id=int(pk))
        except (PaymentIntent.DoesNotExist, ValueError, TypeError):
            return 'course', None

    order_id = account.get('order_id')
    if order_id:
        try:
            oid = int(order_id)
        except (ValueError, TypeError):
            return 'book', None
        if oid >= COURSE_ORDER_OFFSET:
            return _course(oid - COURSE_ORDER_OFFSET)
        try:
            return 'book', Order.objects.select_related('book').get(id=oid)
        except Order.DoesNotExist:
            return 'book', None

    intent_id = account.get('intent_id')
    if intent_id:
        return _course(intent_id)

    return None, None


def _transaction_result(tr) -> dict:
    """PaymeTransaction va CoursePaymeTransaction bir xil maydon nomlariga ega — umumiy."""
    return {
        'create_time': tr.create_time,
        'perform_time': tr.perform_time or 0,
        'cancel_time': tr.cancel_time or 0,
        'transaction': str(tr.pk),
        'state': tr.state,
        'reason': tr.reason,
    }


def _validate_order(order, amount):
    if order is None or not order.book:
        return ERR_ORDER_NOT_FOUND, "Buyurtma topilmadi"
    if order.status == 'cancelled':
        return ERR_ORDER_CANCELLED, "Buyurtma bekor qilingan"
    if order.status not in PAYABLE_STATUSES:
        return ERR_ALREADY_PAID, "Buyurtma allaqachon to'langan"
    if order.book.is_sold_out:
        return ERR_ORDER_CANCELLED, order.book.sold_out_message()
    if amount != order.total_price() * 100:
        return ERR_INVALID_AMOUNT, "Summasi mos emas"
    return None, None


def _order_busy(order, exclude_payme_id=None):
    qs = PaymeTransaction.objects.filter(order=order, state=PaymeTransaction.STATE_CREATED)
    if exclude_payme_id is not None:
        qs = qs.exclude(payme_id=exclude_payme_id)
    return qs.exists()


def _validate_intent(intent, amount):
    if intent is None:
        return ERR_ORDER_NOT_FOUND, "To'lov topilmadi"
    if intent.status == 'cancelled':
        return ERR_ORDER_CANCELLED, "To'lov bekor qilingan"
    if intent.status != 'pending':
        return ERR_ALREADY_PAID, "Bu to'lov allaqachon yakunlangan"
    if amount != intent.amount * 100:
        return ERR_INVALID_AMOUNT, "Summasi mos emas"
    return None, None


def _intent_busy(intent, exclude_payme_id=None):
    from base_app.models import CoursePaymeTransaction
    from base_app.course_pay_gateway import COURSE_ORDER_OFFSET
    qs = CoursePaymeTransaction.objects.filter(intent=intent, state=CoursePaymeTransaction.STATE_CREATED)
    if exclude_payme_id is not None:
        qs = qs.exclude(payme_id=exclude_payme_id)
    return qs.exists()


def _find_transaction(payme_id):
    """payme_id (Payme bergan tranzaksiya id) qaysi mahsulotga tegishli ekanini topadi."""
    tr = PaymeTransaction.objects.select_related('order', 'order__book').filter(payme_id=payme_id).first()
    if tr:
        return 'book', tr
    from base_app.models import CoursePaymeTransaction
    from base_app.course_pay_gateway import COURSE_ORDER_OFFSET
    tr = CoursePaymeTransaction.objects.select_related('intent__plan__student', 'intent__plan__course').filter(payme_id=payme_id).first()
    if tr:
        return 'course', tr
    return None, None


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


def _check_perform_transaction(rpc_id, params):
    kind, target = _get_target(params.get('account', {}))

    if kind == 'course':
        err_code, err_message = _validate_intent(target, params.get('amount'))
        if err_code:
            return _rpc_error(rpc_id, err_code, err_message)
        if _intent_busy(target):
            return _rpc_error(rpc_id, ERR_ORDER_BUSY, "Bu to'lov boshqa tranzaksiyada band")
        return _rpc_result(rpc_id, {'allow': True})

    order = target
    err_code, err_message = _validate_order(order, params.get('amount'))
    if err_code:
        return _rpc_error(rpc_id, err_code, err_message)
    if _order_busy(order):
        return _rpc_error(rpc_id, ERR_ORDER_BUSY, "Buyurtma boshqa tranzaksiyada band")
    return _rpc_result(rpc_id, {'allow': True})


def _create_transaction(rpc_id, params):
    payme_id = params.get('id')
    kind_existing, existing = _find_transaction(payme_id)
    if existing:
        if existing.state in (existing.STATE_CANCELLED, existing.STATE_CANCELLED_AFTER_PERFORM):
            return _rpc_error(rpc_id, ERR_UNABLE_TO_PERFORM, "Bu tranzaksiya bekor qilingan")
        return _rpc_result(rpc_id, _transaction_result(existing))

    kind, target = _get_target(params.get('account', {}))

    if kind == 'course':
        from base_app.models import CoursePaymeTransaction
        err_code, err_message = _validate_intent(target, params.get('amount'))
        if err_code:
            return _rpc_error(rpc_id, err_code, err_message)
        if _intent_busy(target, exclude_payme_id=payme_id):
            return _rpc_error(rpc_id, ERR_ORDER_BUSY, "Bu to'lov boshqa tranzaksiyada band")

        tr = CoursePaymeTransaction.objects.create(
            intent=target,
            payme_id=payme_id,
            amount=params.get('amount'),
            state=CoursePaymeTransaction.STATE_CREATED,
            create_time=params.get('time', _now_ms()),
        )
        return _rpc_result(rpc_id, _transaction_result(tr))

    order = target
    err_code, err_message = _validate_order(order, params.get('amount'))
    if err_code:
        return _rpc_error(rpc_id, err_code, err_message)

    if _order_busy(order, exclude_payme_id=payme_id):
        return _rpc_error(rpc_id, ERR_ORDER_BUSY, "Buyurtma boshqa tranzaksiyada band")

    tr = PaymeTransaction.objects.create(
        order=order,
        payme_id=payme_id,
        amount=params.get('amount'),
        state=PaymeTransaction.STATE_CREATED,
        create_time=params.get('time', _now_ms()),
    )
    order.status = 'payment_pending'
    order.step = 'payment'
    order.save(update_fields=['status', 'step', 'updated_at'])

    return _rpc_result(rpc_id, _transaction_result(tr))


def _perform_course_transaction(rpc_id, tr):
    from base_app.models import Payment
    from django.utils import timezone as dj_timezone

    if tr.state == tr.STATE_CREATED:
        intent = tr.intent
        if intent.status == 'cancelled':
            return _rpc_error(rpc_id, ERR_UNABLE_TO_PERFORM, "To'lov bekor qilingan")

        with transaction.atomic():
            tr.state = tr.STATE_PERFORMED
            tr.perform_time = _now_ms()
            tr.save(update_fields=['state', 'perform_time'])

            intent.status = 'paid'
            intent.save(update_fields=['status'])

            plan = intent.plan
            Payment.objects.create(
                plan=plan, amount=intent.amount, paid_at=dj_timezone.now().date(),
                note="Payme orqali (bot)", method='payme', intent=intent,
            )
            plan.extend_access(intent.amount)

        _notify_course_payment(intent.plan, intent.amount)
    elif tr.state != tr.STATE_PERFORMED:
        return _rpc_error(rpc_id, ERR_UNABLE_TO_PERFORM, "Bajarib bo'lmaydi")

    return _rpc_result(rpc_id, _transaction_result(tr))


def _perform_transaction(rpc_id, params):
    kind, tr = _find_transaction(params.get('id'))
    if tr is None:
        return _rpc_error(rpc_id, ERR_TRANSACTION_NOT_FOUND, "Tranzaksiya topilmadi")

    if kind == 'course':
        return _perform_course_transaction(rpc_id, tr)

    if tr.state == PaymeTransaction.STATE_CREATED:
        if tr.order.status == 'cancelled':
            return _rpc_error(rpc_id, ERR_UNABLE_TO_PERFORM, "Buyurtma bekor qilingan")

        with transaction.atomic():
            tr.state = PaymeTransaction.STATE_PERFORMED
            tr.perform_time = _now_ms()
            tr.save(update_fields=['state', 'perform_time'])

            order = tr.order
            order.status = 'paid'
            order.step = 'done'
            order.save(update_fields=['status', 'step', 'updated_at'])
            order.attribute_conversion()

        _notify_telegram(
            order.telegram_id,
            f"✅ To'lov qabul qilindi! \"{order.book.title}\" kitobi uchun buyurtmangiz tasdiqlandi. "
            f"Tez orada operatorlarimiz siz bilan bog'lanadi.",
        )
    elif tr.state != PaymeTransaction.STATE_PERFORMED:
        return _rpc_error(rpc_id, ERR_UNABLE_TO_PERFORM, "Bajarib bo'lmaydi")

    return _rpc_result(rpc_id, _transaction_result(tr))


def _cancel_transaction(rpc_id, params):
    kind, tr = _find_transaction(params.get('id'))
    if tr is None:
        return _rpc_error(rpc_id, ERR_TRANSACTION_NOT_FOUND, "Tranzaksiya topilmadi")

    if tr.state in (tr.STATE_CANCELLED, tr.STATE_CANCELLED_AFTER_PERFORM):
        return _rpc_result(rpc_id, _transaction_result(tr))

    reason = params.get('reason')
    with transaction.atomic():
        if tr.state == tr.STATE_CREATED:
            tr.state = tr.STATE_CANCELLED
        elif tr.state == tr.STATE_PERFORMED:
            tr.state = tr.STATE_CANCELLED_AFTER_PERFORM
        tr.reason = reason
        tr.cancel_time = _now_ms()
        tr.save(update_fields=['state', 'reason', 'cancel_time'])

        if kind == 'course':
            intent = tr.intent
            if intent.status in ('paid', 'pending'):
                intent.status = 'cancelled'
                intent.save(update_fields=['status'])
            # Diqqat: agar allaqachon Payment yozuvi va access_until uzaytirilgan bo'lsa,
            # bu yerda avtomatik qaytarilmaydi (book_shop'dagi Order bekor qilishda ham
            # xuddi shunday — real pul qaytarilgan holatlar admin tomonidan qo'lda tekshiriladi).
        else:
            order = tr.order
            if order.status in ('paid', 'payment_pending'):
                order.status = 'cancelled'
                order.save(update_fields=['status', 'updated_at'])

    return _rpc_result(rpc_id, _transaction_result(tr))


def _check_transaction(rpc_id, params):
    kind, tr = _find_transaction(params.get('id'))
    if tr is None:
        return _rpc_error(rpc_id, ERR_TRANSACTION_NOT_FOUND, "Tranzaksiya topilmadi")
    return _rpc_result(rpc_id, _transaction_result(tr))


def _get_statement(rpc_id, params):
    from base_app.models import CoursePaymeTransaction
    from base_app.course_pay_gateway import COURSE_ORDER_OFFSET

    date_from = params.get('from', 0)
    date_to = params.get('to', _now_ms())

    book_qs = PaymeTransaction.objects.filter(create_time__gte=date_from, create_time__lte=date_to).order_by('create_time')
    course_qs = CoursePaymeTransaction.objects.filter(create_time__gte=date_from, create_time__lte=date_to).order_by('create_time')

    transactions = [
        {
            'id': tr.payme_id,
            'time': tr.create_time,
            'amount': tr.amount,
            'account': {'order_id': str(tr.order_id)},
            'create_time': tr.create_time,
            'perform_time': tr.perform_time or 0,
            'cancel_time': tr.cancel_time or 0,
            'transaction': str(tr.pk),
            'state': tr.state,
            'reason': tr.reason,
        }
        for tr in book_qs
    ] + [
        {
            'id': tr.payme_id,
            'time': tr.create_time,
            'amount': tr.amount,
            'account': {'order_id': str(COURSE_ORDER_OFFSET + tr.intent_id)},
            'create_time': tr.create_time,
            'perform_time': tr.perform_time or 0,
            'cancel_time': tr.cancel_time or 0,
            'transaction': str(tr.pk),
            'state': tr.state,
            'reason': tr.reason,
        }
        for tr in course_qs
    ]
    return _rpc_result(rpc_id, {'transactions': transactions})


def _change_password(rpc_id, params):
    new_password = params.get('password')
    if not new_password:
        return _rpc_error(rpc_id, -32600, "Parol ko'rsatilmagan")

    if new_password == _get_active_key():
        return _rpc_error(rpc_id, ERR_PERM_DENIED, "Yangi parol eskisi bilan bir xil bo'lishi mumkin emas")

    _set_active_key(new_password)
    return _rpc_result(rpc_id, {'success': True})


METHODS = {
    'CheckPerformTransaction': _check_perform_transaction,
    'CreateTransaction': _create_transaction,
    'PerformTransaction': _perform_transaction,
    'CancelTransaction': _cancel_transaction,
    'CheckTransaction': _check_transaction,
    'GetStatement': _get_statement,
    'ChangePassword': _change_password,
}


@csrf_exempt
@require_POST
def book_payme_callback(request):
    try:
        body = json.loads(request.body)
    except Exception:
        body = {}
    rpc_id = body.get('id')

    # Auth JSON tuzilishidan qat'i nazar tekshiriladi — noto'g'ri so'rov ham
    # avtorizatsiyasiz metod nomini "sinab ko'rish"ga ishlatilmasin.
    if not _check_auth(request):
        return _rpc_error(rpc_id, ERR_PERM_DENIED, "Ruxsat yo'q")

    method = body.get('method')
    handler = METHODS.get(method)
    if handler is None:
        return _rpc_error(rpc_id, ERR_METHOD_NOT_FOUND, "Metod topilmadi")

    return handler(rpc_id, body.get('params', {}))


def book_pay_redirect(request, order_id):
    """
    Payme checkout havolasiga bizning domenimiz orqali yo'naltiradi.
    checkout.paycom.uz ga to'g'ridan-to'g'ri (Telegramdan) o'tilsa, Android/iOS
    uni App Link/Universal Link deb tanib, Payme ilovasini ochadi — agar ilova
    tranzaksiyani to'g'ri ko'rsata olmasa, bo'sh ekran chiqadi. Bizning domenimiz
    ilova bilan bog'lanmagan, shuning uchun bu havola har doim brauzerda ochiladi;
    keyin sahifa ichidagi JS/meta-refresh orqali Payme'ga o'tish esa (OS darajasidagi
    tashqi intent bo'lmagani uchun) ilovani ochib yubormaydi.
    """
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
