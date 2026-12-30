class TelegramFrameMiddleware:
    """Telegram Web (web.telegram.org) WebApp'larni iframe ichida ochadi, X-Frame-Options:
    DENY esa buni bloklaydi. Shuning uchun XFO o'rniga CSP frame-ancestors qo'yamiz:
    o'zimiz + Telegram Web freymlay oladi, boshqa saytlar baribir freymlay olmaydi.

    settings.MIDDLEWARE da XFrameOptionsMiddleware'dan OLDIN turishi kerak — javob
    teskari tartibda o'tadi, ya'ni bu XFO header qo'yilgandan keyin ishlaydi."""

    FRAME_ANCESTORS = "frame-ancestors 'self' https://web.telegram.org"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if getattr(response, 'xframe_options_exempt', False):
            return response
        if 'X-Frame-Options' in response:
            del response['X-Frame-Options']
        if 'Content-Security-Policy' not in response:
            response['Content-Security-Policy'] = self.FRAME_ANCESTORS
        return response
