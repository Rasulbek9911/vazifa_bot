import json
from datetime import date

from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.core.paginator import Paginator
from django.utils.dateparse import parse_date

from .models import Expense, ExpenseCategory

PAGE_SIZE = 25


def _superadmin_required(func):
    from functools import wraps
    @wraps(func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.is_superuser:
            from django.contrib.auth.views import redirect_to_login
            return redirect_to_login(request.get_full_path())
        return func(request, *args, **kwargs)
    return wrapper


@_superadmin_required
def expense_list(request):
    category_id = request.GET.get('category', '')
    month = request.GET.get('month', '')  # "YYYY-MM"
    search_q = request.GET.get('q', '').strip().lower()
    page_num = request.GET.get('page', 1)

    qs = Expense.objects.select_related('created_by', 'category')
    if category_id:
        qs = qs.filter(category_id=category_id)
    if month:
        try:
            year, mon = [int(x) for x in month.split('-')]
            qs = qs.filter(spent_at__year=year, spent_at__month=mon)
        except (ValueError, IndexError):
            month = ''
    if search_q:
        qs = qs.filter(note__icontains=search_q)

    rows = list(qs)

    # Statistika: joriy oy va kategoriya bo'yicha taqsimot (joriy filtrlardan mustaqil, faqat oy bo'yicha)
    today = date.today()
    this_month_qs = Expense.objects.filter(spent_at__year=today.year, spent_at__month=today.month).select_related('category')
    this_month_total = sum(e.amount for e in this_month_qs)

    all_total = sum(e.amount for e in Expense.objects.all())

    base_params = request.GET.copy()
    base_params.pop('category', None)
    base_params.pop('page', None)

    def qs_for_category(cat_value):
        params = base_params.copy()
        if cat_value:
            params['category'] = cat_value
        return params.urlencode()

    totals_by_cat = {}
    for e in this_month_qs:
        totals_by_cat.setdefault(e.category_id, {'label': e.category.name, 'total': 0})
        totals_by_cat[e.category_id]['total'] += e.amount

    category_totals = [
        {'code': cat_id, 'label': v['label'], 'total': v['total'], 'qs': qs_for_category(cat_id)}
        for cat_id, v in totals_by_cat.items()
    ]
    category_totals.sort(key=lambda c: -c['total'])

    total_filtered = sum(e.amount for e in rows)

    paginator = Paginator(rows, PAGE_SIZE)
    page = paginator.get_page(page_num)

    category_links = {'all': qs_for_category(None)}

    return render(request, 'expense/list.html', {
        'rows': page.object_list,
        'page': page,
        'paginator': paginator,
        'categories': ExpenseCategory.objects.all(),
        'selected_category': category_id,
        'selected_month': month,
        'total_filtered': total_filtered,
        'this_month_total': this_month_total,
        'all_total': all_total,
        'category_totals': category_totals,
        'category_links': category_links,
        'today': today,
    })


@_superadmin_required
def expense_add(request):
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    try:
        body = json.loads(request.body)
        category_id = int(body['category_id'])
        amount = int(body['amount'])
        spent_at = body['spent_at']
        note = body.get('note', '').strip()
    except Exception:
        return JsonResponse({'ok': False, 'error': "Noto'g'ri ma'lumot"}, status=400)

    category = ExpenseCategory.objects.filter(id=category_id).first()
    if not category:
        return JsonResponse({'ok': False, 'error': "Noto'g'ri kategoriya"}, status=400)
    if amount <= 0:
        return JsonResponse({'ok': False, 'error': "Summa noto'g'ri"}, status=400)

    parsed_date = parse_date(spent_at)
    if not parsed_date:
        return JsonResponse({'ok': False, 'error': "Sana noto'g'ri"}, status=400)

    expense = Expense.objects.create(
        category=category, amount=amount, spent_at=parsed_date,
        note=note, created_by=request.user,
    )
    return JsonResponse({
        'ok': True,
        'id': expense.id,
        'category_display': category.name,
        'amount': expense.amount,
        'spent_at': expense.spent_at.strftime('%d.%m.%Y'),
        'note': expense.note,
    })


@_superadmin_required
def expense_delete(request, expense_id):
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    expense = get_object_or_404(Expense, id=expense_id)
    expense.delete()
    return JsonResponse({'ok': True})


@_superadmin_required
def expense_category_add(request):
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    try:
        body = json.loads(request.body)
        name = body['name'].strip()
    except Exception:
        return JsonResponse({'ok': False, 'error': "Noto'g'ri ma'lumot"}, status=400)

    if not name:
        return JsonResponse({'ok': False, 'error': "Kategoriya nomini kiriting"}, status=400)

    category, created = ExpenseCategory.objects.get_or_create(name=name)
    if not created:
        return JsonResponse({'ok': False, 'error': "Bu kategoriya allaqachon mavjud"}, status=400)

    return JsonResponse({'ok': True, 'id': category.id, 'name': category.name})
