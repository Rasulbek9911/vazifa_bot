"""Kurs to'lovi uchun Payme/Click checkout havolalari — book_shop/payme.py va
click.py bilan bir xil merchant/service_id (siz bergan qaror: "xuddi shu kalitlar
bilan"), faqat account/param nomlari boshqacha — shu orqali bitta webhook ostida
kitob buyurtmalari bilan to'qnashmaydi:
  - Payme: ac.order_id (kitob) / ac.intent_id (kurs)
  - Click: merchant_trans_id oddiy integer (kitob) / "c<id>" prefiksli (kurs)
"""
import base64
from urllib.parse import urlencode

from django.conf import settings


# Payme kassasida faqat `order_id` (^[0-9]+$) rekviziti bor, `intent_id` yo'q. Shuning uchun
# kurs to'lovi ham `ac.order_id` orqali yuboriladi, lekin kitob buyurtmalari bilan
# to'qnashmasligi uchun katta ofset bilan: order_id >= OFFSET → kurs (PaymentIntent).
COURSE_ORDER_OFFSET = 100_000_000


def build_payme_checkout_url(intent, return_url: str = None) -> str:
    amount_tiyin = intent.amount * 100
    params = f"m={settings.PAYME_MERCHANT_ID};ac.order_id={COURSE_ORDER_OFFSET + intent.id};a={amount_tiyin}"
    if return_url:
        params += f";c={return_url}"
    encoded = base64.b64encode(params.encode()).decode()
    host = "test.paycom.uz" if settings.PAYME_TEST else "checkout.paycom.uz"
    return f"https://{host}/{encoded}"


def build_click_checkout_url(intent, return_url: str = None) -> str:
    params = {
        'service_id': settings.CLICK_SERVICE_ID,
        'merchant_id': settings.CLICK_MERCHANT_ID,
        'amount': intent.amount,
        'transaction_param': f"c{intent.id}",
    }
    if return_url:
        params['return_url'] = return_url
    return f"https://my.click.uz/services/pay?{urlencode(params)}"
