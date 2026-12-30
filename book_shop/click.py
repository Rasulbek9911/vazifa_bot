from urllib.parse import urlencode

from django.conf import settings


def build_checkout_url(order, return_url: str = None) -> str:
    """Click Checkout havolasini quradi (my.click.uz, bitta martalik to'lov, order.id orqali)."""
    params = {
        'service_id': settings.CLICK_SERVICE_ID,
        'merchant_id': settings.CLICK_MERCHANT_ID,
        'amount': order.total_price(),
        'transaction_param': order.id,
    }
    if return_url:
        params['return_url'] = return_url
    return f"https://my.click.uz/services/pay?{urlencode(params)}"
