from django.http import HttpResponse
from django.shortcuts import get_object_or_404

from .models import PaymentIntent
from .course_pay_gateway import build_payme_checkout_url, build_click_checkout_url


def _wrapper_html(checkout_url: str) -> str:
    """Payme/Click checkout'iga bizning domenimiz orqali yo'naltiradi — to'g'ridan-to'g'ri
    checkout.paycom.uz/my.click.uz'ga Telegramdan o'tilsa, App Link sifatida tanilib
    bo'sh ekran chiqishi mumkin (book_shop/payme_views.py::book_pay_redirect bilan bir xil sabab)."""
    return f"""<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="0;url={checkout_url}">
<title>To'lovga o'tish...</title></head>
<body style="font-family:sans-serif;text-align:center;padding-top:60px;">
<p>To'lov sahifasiga yo'naltirilyapsiz...</p>
<p><a href="{checkout_url}">Agar avtomatik o'tmasa, shu yerni bosing</a></p>
<script>window.location.replace("{checkout_url}");</script>
</body></html>"""


def course_pay_redirect(request, intent_id):
    intent = get_object_or_404(PaymentIntent.objects.select_related('plan'), id=intent_id)
    return_url = request.GET.get('return') or None
    checkout_url = build_payme_checkout_url(intent, return_url=return_url)
    return HttpResponse(_wrapper_html(checkout_url))


def course_pay_click_redirect(request, intent_id):
    intent = get_object_or_404(PaymentIntent.objects.select_related('plan'), id=intent_id)
    return_url = request.GET.get('return') or None
    checkout_url = build_click_checkout_url(intent, return_url=return_url)
    return HttpResponse(_wrapper_html(checkout_url))
