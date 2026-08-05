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
