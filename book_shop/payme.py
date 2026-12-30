import base64

from django.conf import settings


def build_checkout_url(order, return_url: str = None) -> str:
    """Payme Checkout havolasini quradi (bitta martalik to'lov, ac.order_id orqali)."""
    amount_tiyin = order.total_price() * 100
    params = f"m={settings.PAYME_MERCHANT_ID};ac.order_id={order.id};a={amount_tiyin}"
    if return_url:
        params += f";c={return_url}"
    encoded = base64.b64encode(params.encode()).decode()
    host = "test.paycom.uz" if settings.PAYME_TEST else "checkout.paycom.uz"
    return f"https://{host}/{encoded}"
