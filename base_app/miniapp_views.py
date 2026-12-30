from datetime import datetime

import pytz
from django.shortcuts import render
from django.views.decorators.clickjacking import xframe_options_exempt

TASHKENT_TZ = pytz.timezone("Asia/Tashkent")


@xframe_options_exempt
def coins_miniapp(request):
    now = datetime.now(TASHKENT_TZ)
    return render(request, "miniapp/coins.html", {
        "current_year": now.year,
        "current_month": now.month,
    })


def vazifa_webapp(request):
    """Vazifa WebApp SPA — React build qilingan index.html ni qaytaradi."""
    from django.http import HttpResponse
    import os
    index_path = '/var/www/vazifa_bot/staticfiles/vazifa-webapp/index.html'
    try:
        with open(index_path, 'r', encoding='utf-8') as f:
            html = f.read()
        return HttpResponse(html)
    except FileNotFoundError:
        return HttpResponse('WebApp build qilinmagan', status=503)
