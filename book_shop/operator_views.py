import json
from functools import wraps

from django.contrib.auth import get_user_model
from django.contrib.auth.views import redirect_to_login
from django.core.paginator import Paginator
from django.db.models import Count, Exists, OuterRef, Q
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import (
    Order, Book, Region, District, OrderChangeLog, OrderCallLog,
    PaymeTransaction, ClickTelegramPayment, ClickMerchantTransaction,
)
from .payme_views import _notify_telegram

PAGE_SIZE = 25

TABS = {
    'paid': {'label': "To'langan (qo'ng'iroq qilinishi kk)", 'statuses': ['paid']},
    'in_progress': {'label': "Jarayonda (yakunlamagan)", 'statuses': ['draft']},
    'awaiting_payment': {'label': "To'lov qilinmagan (oxirigacha bormagan)", 'statuses': ['confirmed', 'payment_pending']},
    'confirmed': {'label': "✅ Tasdiqlangan (yuborishga tayyor)", 'statuses': ['operator_verified']},
    'delivered': {'label': "📦 Yetkazildi", 'statuses': ['delivered']},
    'archive': {'label': "Arxiv (bekor qilingan)", 'statuses': ['operator_failed', 'cancelled']},
}

# Bu tablarda "Holat" va "Pochta" ustunlari ko'rsatiladi
STATUS_COLUMN_TABS = {'confirmed', 'delivered', 'archive'}

# Bu tablarda "Ko'ndirgan operator" ustuni ko'rsatiladi — to'lov qilingandan keyingi bosqichlar
CONVERTED_COLUMN_TABS = {'paid', 'confirmed', 'delivered'}


def _filter_by_book(qs, book_id):
    """'' — hammasi, 'none' — kitob tanlanmagan, aks holda kitob id'si."""
    if book_id == 'none':
        return qs.filter(book__isnull=True)
    return qs.filter(book_id=book_id) if book_id else qs


def _filtered_orders_for_bulk(request, statuses):
    """order_list bilan bir xil kitob/qidiruv filtrlarini qo'llaydi — 'hammasini tanlash' (barcha sahifalar) uchun."""
    book_id = request.POST.get('book_id', '')
    search_q = request.POST.get('q', '').strip().lower()
    search_q_digits = ''.join(ch for ch in search_q if ch.isdigit())

    qs = Order.objects.select_related('book', 'region', 'district').filter(status__in=statuses)
    qs = _filter_by_book(qs, book_id)

    if not search_q:
        return list(qs)

    orders = []
    for order in qs:
        name_match = search_q in order.full_name().lower()
        phone_match = search_q_digits and (
            search_q_digits in ''.join(ch for ch in order.phone if ch.isdigit())
            or search_q_digits in ''.join(ch for ch in order.phone2 if ch.isdigit())
        )
        if name_match or phone_match:
            orders.append(order)
    return orders


def _staff_required(func):
    @wraps(func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated or not (request.user.is_staff or request.user.is_superuser):
            return redirect_to_login(request.get_full_path())
        return func(request, *args, **kwargs)
    return wrapper


def _superuser_required(func):
    @wraps(func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.is_superuser:
            return redirect_to_login(request.get_full_path())
        return func(request, *args, **kwargs)
    return wrapper


DELIVERY_MESSAGES = {
    'bts': (
        "📦 Kitobingiz BTS pochta bo'limiga yetkazildi. "
        "Manzilingizdagi bo'limga borganingizda SMS orqali xabar olasiz."
    ),
    'post': (
        "📦 Kitobingiz pochta orqali yo'lga chiqarildi. "
        "Manzilingizga yetib borgach, aloqa qilinadi."
    ),
    '': "📦 Kitobingiz yetkazib berish uchun jo'natildi. Tez orada siz bilan bog'lanishadi.",
}


@_staff_required
def order_list(request):
    tab = request.GET.get('tab', 'paid')
    if tab not in TABS:
        tab = 'paid'
    book_id = request.GET.get('book_id', '')
    search_q = request.GET.get('q', '').strip().lower()
    search_q_digits = ''.join(ch for ch in search_q if ch.isdigit())
    page_num = request.GET.get('page', 1)

    qs = Order.objects.select_related('book', 'region', 'district', 'converted_by', 'call_locked_by').filter(
        status__in=TABS[tab]['statuses']
    ).order_by('-updated_at').annotate(
        has_payme=Exists(PaymeTransaction.objects.filter(order=OuterRef('pk'), state=PaymeTransaction.STATE_PERFORMED)),
        has_click=Exists(ClickTelegramPayment.objects.filter(order=OuterRef('pk')))
        | Exists(ClickMerchantTransaction.objects.filter(order=OuterRef('pk'), state=ClickMerchantTransaction.STATE_CONFIRMED)),
    )
    qs = _filter_by_book(qs, book_id)

    orders = []
    for order in qs:
        if search_q:
            name_match = search_q in order.full_name().lower()
            phone_match = search_q_digits and (
                search_q_digits in ''.join(ch for ch in order.phone if ch.isdigit())
                or search_q_digits in ''.join(ch for ch in order.phone2 if ch.isdigit())
            )
            if not (name_match or phone_match):
                continue
        if order.has_payme:
            order.payment_method = 'Payme'
        elif order.has_click:
            order.payment_method = 'Click'
        else:
            order.payment_method = '—'
        orders.append(order)

    paginator = Paginator(orders, PAGE_SIZE)
    page = paginator.get_page(page_num)

    # Bosqichlardagi sonlar ham tanlangan kitob bo'yicha hisoblanadi
    counted = _filter_by_book(Order.objects.all(), book_id)

    tab_list = [
        {
            'key': key,
            'label': cfg['label'],
            'count': counted.filter(status__in=cfg['statuses']).count(),
            'active': key == tab,
        }
        for key, cfg in TABS.items()
    ]

    total_paid_count = counted.filter(
        status__in=['paid', 'operator_verified', 'delivered']
    ).count()

    return render(request, 'book_orders/list.html', {
        'page': page,
        'paginator': paginator,
        'page_numbers': paginator.get_elided_page_range(page.number, on_each_side=2, on_ends=1),
        'tab_list': tab_list,
        'tab': tab,
        'books': Book.objects.all().order_by('title'),
        'selected_book_id': book_id,
        'search_q': request.GET.get('q', ''),
        'total_paid_count': total_paid_count,
        'show_status_columns': tab in STATUS_COLUMN_TABS,
        'show_converted_column': tab in CONVERTED_COLUMN_TABS,
        'show_call_lock_column': tab == 'awaiting_payment',
        'show_checkboxes': tab == 'confirmed',
    })


def _call_locked_for(order, user):
    """Order boshqa operator tomonidan 'ko'ndirildi' deb bloklangan bo'lsa True qaytaradi
    (bloklagan operatorning o'zi va superuser uchun bloklanmagan hisoblanadi)."""
    if not order.call_locked_by_id:
        return False
    if user.is_superuser:
        return False
    return order.call_locked_by_id != user.id


@_staff_required
def order_detail(request, order_id):
    order = get_object_or_404(
        Order.objects.select_related('book', 'region', 'district', 'verified_by', 'converted_by', 'call_locked_by')
        .prefetch_related('changes', 'calls__operator'),
        id=order_id,
    )
    can_set_shipping = order.status == 'operator_verified'
    call_locked = _call_locked_for(order, request.user)
    can_log_call = order.status in ('draft', 'confirmed', 'payment_pending') and not call_locked
    regions = Region.objects.prefetch_related('districts').order_by('name')
    districts_json = json.dumps([
        {'id': d.id, 'region_id': d.region_id, 'name': d.name}
        for d in District.objects.all().order_by('name')
    ])
    return render(request, 'book_orders/detail.html', {
        'order': order,
        'can_set_shipping': can_set_shipping,
        'can_log_call': can_log_call,
        'call_locked': call_locked,
        'call_outcomes': OrderCallLog.OUTCOME_CHOICES,
        'regions': regions,
        'districts_json': districts_json,
    })


@_staff_required
@require_POST
def order_log_call(request, order_id):
    """Operator to'lov qilmagan mijozga qo'ng'iroq qilgani va natijasini yozadi.
    Agar buyurtma boshqa operator tomonidan 'ko'ndirildi' deb bloklangan bo'lsa — rad etiladi."""
    order = get_object_or_404(Order, id=order_id)

    if _call_locked_for(order, request.user):
        locked_by = order.call_locked_by.get_full_name() or order.call_locked_by.username
        return JsonResponse(
            {'ok': False, 'error': f"Bu mijozni allaqachon {locked_by} ko'ndirgan deb belgilagan"},
            status=403,
        )

    try:
        body = json.loads(request.body)
        outcome = body.get('outcome', '')
        note = (body.get('note') or '').strip()
    except Exception:
        return JsonResponse({'ok': False, 'error': "Noto'g'ri ma'lumot"}, status=400)

    if outcome not in dict(OrderCallLog.OUTCOME_CHOICES):
        return JsonResponse({'ok': False, 'error': "Noto'g'ri natija"}, status=400)

    OrderCallLog.objects.create(order=order, operator=request.user, outcome=outcome, note=note)

    if outcome == 'convinced' and not order.call_locked_by_id:
        order.call_locked_by = request.user
        order.call_locked_at = timezone.now()
        order.save(update_fields=['call_locked_by', 'call_locked_at'])

    return JsonResponse({'ok': True})


@_superuser_required
@require_POST
def order_unlock_call(request, order_id):
    """Superadmin 'ko'ndirildi' blokini bekor qiladi — boshqa operatorlar yana qo'ng'iroq yoza oladi."""
    order = get_object_or_404(Order, id=order_id)
    order.call_locked_by = None
    order.call_locked_at = None
    order.save(update_fields=['call_locked_by', 'call_locked_at'])
    return JsonResponse({'ok': True})


@_staff_required
@require_POST
def order_verify(request, order_id):
    order = get_object_or_404(Order, id=order_id)
    try:
        body = json.loads(request.body)
        note = body.get('note', '').strip()
    except Exception:
        note = ''

    order.status = 'operator_verified'
    order.verified_by = request.user
    order.verified_at = timezone.now()
    order.verify_note = note
    order.save(update_fields=['status', 'verified_by', 'verified_at', 'verify_note'])

    return JsonResponse({'ok': True})


@_staff_required
@require_POST
def order_mark_failed(request, order_id):
    order = get_object_or_404(Order, id=order_id)
    try:
        body = json.loads(request.body)
        note = body.get('note', '').strip()
    except Exception:
        note = ''

    order.status = 'operator_failed'
    order.verified_by = request.user
    order.verified_at = timezone.now()
    order.verify_note = note
    order.save(update_fields=['status', 'verified_by', 'verified_at', 'verify_note'])

    return JsonResponse({'ok': True})


@_staff_required
@require_POST
def order_set_shipping(request, order_id):
    order = get_object_or_404(Order, id=order_id)
    try:
        body = json.loads(request.body)
        method = body.get('shipping_method', '')
    except Exception:
        method = ''

    if method not in dict(Order.SHIPPING_METHOD_CHOICES):
        return JsonResponse({'ok': False, 'error': "Noto'g'ri pochta turi"}, status=400)

    order.shipping_method = method
    order.save(update_fields=['shipping_method'])

    return JsonResponse({'ok': True, 'shipping_method': order.get_shipping_method_display()})


@_staff_required
@require_POST
def order_edit(request, order_id):
    """Operator/admin mijoz ma'lumotlarini (ism, telefon, manzil) tuzatadi — har bir o'zgarish tarixga yoziladi."""
    order = get_object_or_404(Order, id=order_id)
    try:
        body = json.loads(request.body)
    except Exception:
        return JsonResponse({'ok': False, 'error': "Noto'g'ri ma'lumot"}, status=400)

    changed_fields = []

    for field in ('first_name', 'last_name', 'phone', 'phone2'):
        if field in body:
            new_val = (body.get(field) or '').strip()
            old_val = getattr(order, field)
            if new_val != old_val:
                OrderChangeLog.objects.create(
                    order=order, field_name=field, old_value=old_val, new_value=new_val,
                )
                setattr(order, field, new_val)
                changed_fields.append(field)

    if 'region_id' in body:
        new_region_id = body.get('region_id') or None
        old_region = order.region
        if str(old_region.id if old_region else '') != str(new_region_id or ''):
            new_region = Region.objects.filter(id=new_region_id).first() if new_region_id else None
            OrderChangeLog.objects.create(
                order=order, field_name='region',
                old_value=old_region.name if old_region else '',
                new_value=new_region.name if new_region else '',
            )
            order.region = new_region
            # Viloyat o'zgarsa, eski tumanni ham tozalaymiz (agar yangi tuman berilmagan bo'lsa)
            if 'district_id' not in body:
                old_district = order.district
                if old_district:
                    OrderChangeLog.objects.create(
                        order=order, field_name='district',
                        old_value=old_district.name, new_value='',
                    )
                    order.district = None
                    changed_fields.append('district')
            changed_fields.append('region')

    if 'district_id' in body:
        new_district_id = body.get('district_id') or None
        old_district = order.district
        if str(old_district.id if old_district else '') != str(new_district_id or ''):
            new_district = District.objects.filter(id=new_district_id).first() if new_district_id else None
            OrderChangeLog.objects.create(
                order=order, field_name='district',
                old_value=old_district.name if old_district else '',
                new_value=new_district.name if new_district else '',
            )
            order.district = new_district
            changed_fields.append('district')

    if changed_fields:
        order.save()

    return JsonResponse({'ok': True, 'changed': changed_fields})


@_staff_required
@require_POST
def order_bulk_deliver(request):
    """Tanlangan (yoki filtrga mos barcha) 'tasdiqlangan' buyurtmalarni 'Yetkazildi' holatiga o'tkazadi
    va har biriga botdan yetkazib berilgani haqida xabar yuboradi."""
    if request.POST.get('select_all') == '1':
        orders = _filtered_orders_for_bulk(request, statuses=['operator_verified'])
    else:
        ids = request.POST.getlist('order_ids')
        orders = list(Order.objects.filter(id__in=ids, status='operator_verified'))

    updated = 0
    for order in orders:
        order.status = 'delivered'
        order.save(update_fields=['status', 'updated_at'])
        updated += 1
        _notify_telegram(
            order.telegram_id,
            DELIVERY_MESSAGES.get(order.shipping_method, DELIVERY_MESSAGES['']),
        )

    return JsonResponse({'ok': True, 'updated': updated})


@_staff_required
@require_POST
def order_bulk_pdf(request):
    """Tanlangan (yoki filtrga mos barcha) 'tasdiqlangan' buyurtmalar ro'yxatini PDF jadval qilib chiqaradi."""
    if request.POST.get('select_all') == '1':
        orders = _filtered_orders_for_bulk(request, statuses=['operator_verified'])
        orders.sort(key=lambda o: (o.region.name if o.region else '', o.district.name if o.district else '', o.id))
    else:
        ids = request.POST.getlist('order_ids')
        orders = list(Order.objects.select_related('book', 'region', 'district').filter(
            id__in=ids, status='operator_verified',
        ).order_by('region__name', 'district__name', 'id'))

    if not orders:
        return HttpResponse("Buyurtmalar tanlanmagan", status=400)

    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib import colors
    from reportlab.pdfbase.pdfmetrics import registerFont
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfbase import pdfmetrics

    try:
        pdfmetrics.registerFont(TTFont('DejaVuSans', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'))
        pdfmetrics.registerFont(TTFont('DejaVuSans-Bold', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'))
        font_name, font_name_bold = 'DejaVuSans', 'DejaVuSans-Bold'
    except Exception:
        font_name, font_name_bold = 'Helvetica', 'Helvetica-Bold'

    cell_style = ParagraphStyle('Cell', fontName=font_name, fontSize=8, leading=10, alignment=TA_LEFT)
    header_style = ParagraphStyle('Hdr', fontName=font_name_bold, fontSize=8, alignment=TA_CENTER, textColor=colors.white)
    title_style = ParagraphStyle(
        'Title', fontName=font_name_bold, fontSize=14, alignment=TA_CENTER,
        textColor=colors.HexColor("#1A3A6E"), spaceAfter=10,
    )

    today_str = timezone.localtime(timezone.now()).strftime('%d.%m.%Y')

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="buyurtmalar_{today_str}.pdf"'

    doc = SimpleDocTemplate(
        response, pagesize=landscape(A4),
        leftMargin=20, rightMargin=20, topMargin=20, bottomMargin=20,
    )

    header = [Paragraph(h, header_style) for h in
              ["№", "F.I.Sh", "Telefon", "Viloyat / Tuman", "Kitob", "Miqdor", "Pochta", "Izoh"]]
    data = [header]
    for i, order in enumerate(orders, 1):
        phone_text = order.phone or "—"
        if order.phone2:
            phone_text += f" / {order.phone2}"
        address_text = order.region.name if order.region else "—"
        if order.district:
            address_text += f" / {order.district.name}"
        data.append([
            Paragraph(str(i), cell_style),
            Paragraph(order.full_name() or "—", cell_style),
            Paragraph(phone_text, cell_style),
            Paragraph(address_text, cell_style),
            Paragraph(order.book.title if order.book else "—", cell_style),
            Paragraph(str(order.quantity), cell_style),
            Paragraph(order.get_shipping_method_display() or "—", cell_style),
            Paragraph(order.verify_note or "—", cell_style),
        ])

    page_width = landscape(A4)[0] - 40
    col_widths = [page_width * w for w in [0.03, 0.16, 0.14, 0.20, 0.16, 0.05, 0.08, 0.18]]
    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#1a237e")),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6f9")]),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))

    elements = [
        Paragraph(f"Tasdiqlangan buyurtmalar — {today_str} ({len(orders)} ta)", title_style),
        table,
    ]
    doc.build(elements)
    return response


@_superuser_required
def operator_stats(request):
    """Har bir operator qancha mijozga qo'ng'iroq qilgani va qanchasini
    to'lovga ko'ndirgani bo'yicha statistika (faqat superadmin uchun).
    ?operator_id= bilan bitta operatorni tanlab, u ko'ndirgan mijozlar ro'yxatini ko'rish mumkin."""
    User = get_user_model()
    operators = (
        User.objects.filter(Q(order_calls__isnull=False) | Q(converted_orders__isnull=False))
        .distinct()
        .annotate(
            calls_count=Count('order_calls', distinct=True),
            orders_called=Count('order_calls__order', distinct=True),
            convinced_count=Count(
                'order_calls', filter=Q(order_calls__outcome='convinced'), distinct=True,
            ),
            converted_count=Count('converted_orders', distinct=True),
        )
        .order_by('-converted_count', '-calls_count')
    )

    for op in operators:
        op.conversion_rate = round(100 * op.converted_count / op.orders_called, 1) if op.orders_called else 0

    selected_operator_id = request.GET.get('operator_id', '')
    list_view = request.GET.get('list', 'paid')
    if list_view not in ('paid', 'convinced'):
        list_view = 'paid'

    converted_orders = []
    selected_operator = None
    if selected_operator_id:
        selected_operator = User.objects.filter(id=selected_operator_id).first()
        if selected_operator:
            if list_view == 'paid':
                # Haqiqatda to'lov qilib yakunlangan buyurtmalar
                converted_orders = list(
                    Order.objects.select_related('book', 'region', 'district')
                    .filter(converted_by_id=selected_operator_id)
                    .order_by('-converted_at')
                )
            else:
                # Operator "Ko'ndirildi" deb belgilagan barcha buyurtmalar (to'lov qilgan-qilmaganidan qat'i nazar)
                converted_orders = list(
                    Order.objects.select_related('book', 'region', 'district')
                    .filter(calls__operator_id=selected_operator_id, calls__outcome='convinced')
                    .distinct()
                    .order_by('-updated_at')
                )

    return render(request, 'book_orders/operator_stats.html', {
        'operators': operators,
        'selected_operator_id': str(selected_operator_id),
        'selected_operator': selected_operator,
        'list_view': list_view,
        'converted_orders': converted_orders,
    })
