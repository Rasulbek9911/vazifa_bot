import json
from datetime import date

from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.core.paginator import Paginator
from django.utils.dateparse import parse_date

from .models import Course, Expense, ExpenseCategory, Employee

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
    employee_id = request.GET.get('employee', '')
    from .course_ctx import resolve
    cv = resolve(request, 'course')
    course_id = '' if cv == 'all' else cv  # '' = hammasi, 'none' = umumiy, <id>
    month = request.GET.get('month', '')  # "YYYY-MM"
    search_q = request.GET.get('q', '').strip().lower()
    page_num = request.GET.get('page', 1)

    qs = Expense.objects.select_related('created_by', 'category', 'employee', 'course')
    if course_id == 'none':
        qs = qs.filter(course__isnull=True)
    elif course_id.isdigit():
        qs = qs.filter(course_id=course_id)
    if category_id:
        qs = qs.filter(category_id=category_id)
    if employee_id:
        qs = qs.filter(employee_id=employee_id)
    if month:
        try:
            year, mon = [int(x) for x in month.split('-')]
            qs = qs.filter(spent_at__year=year, spent_at__month=mon)
        except (ValueError, IndexError):
            month = ''
    if search_q:
        qs = qs.filter(note__icontains=search_q)

    rows = list(qs)

    # Statistika: joriy oy va kategoriya/xodim bo'yicha taqsimot (joriy filtrlardan mustaqil, faqat oy bo'yicha)
    today = date.today()
    scope = Expense.objects.all()
    if course_id == 'none':
        scope = scope.filter(course__isnull=True)
    elif course_id.isdigit():
        scope = scope.filter(course_id=course_id)
    this_month_qs = scope.filter(spent_at__year=today.year, spent_at__month=today.month).select_related('category', 'employee')
    this_month_total = sum(e.amount for e in this_month_qs)

    all_total = sum(e.amount for e in scope)
    course_totals = []
    from django.db.models import Sum
    by_course = {r['course']: r['t'] for r in Expense.objects.values('course').annotate(t=Sum('amount'))}
    for c in Course.objects.filter(id__in=[k for k in by_course if k]).order_by('-id'):
        course_totals.append({'id': c.id, 'name': c.name, 'total': by_course[c.id]})
    if by_course.get(None):
        course_totals.append({'id': 'none', 'name': 'Umumiy (kurssiz)', 'total': by_course[None]})

    base_params = request.GET.copy()
    base_params.pop('category', None)
    base_params.pop('employee', None)
    base_params.pop('course', None)
    if course_id:
        base_params['course'] = course_id
    base_params.pop('page', None)

    def qs_for_category(cat_value):
        params = base_params.copy()
        if cat_value:
            params['category'] = cat_value
        return params.urlencode()

    def qs_for_employee(emp_value):
        params = base_params.copy()
        if emp_value:
            params['employee'] = emp_value
        return params.urlencode()

    totals_by_cat = {}
    totals_by_employee = {}
    for e in this_month_qs:
        totals_by_cat.setdefault(e.category_id, {'label': e.category.name, 'total': 0})
        totals_by_cat[e.category_id]['total'] += e.amount
        if e.employee_id:
            totals_by_employee.setdefault(e.employee_id, {'label': e.employee.full_name, 'total': 0})
            totals_by_employee[e.employee_id]['total'] += e.amount

    category_totals = [
        {'code': cat_id, 'label': v['label'], 'total': v['total'], 'qs': qs_for_category(cat_id)}
        for cat_id, v in totals_by_cat.items()
    ]
    category_totals.sort(key=lambda c: -c['total'])

    employee_totals = [
        {'code': emp_id, 'label': v['label'], 'total': v['total'], 'qs': qs_for_employee(emp_id)}
        for emp_id, v in totals_by_employee.items()
    ]
    employee_totals.sort(key=lambda c: -c['total'])
    employee_month_total = sum(e['total'] for e in employee_totals)

    total_filtered = sum(e.amount for e in rows)

    paginator = Paginator(rows, PAGE_SIZE)
    page = paginator.get_page(page_num)

    category_links = {'all': qs_for_category(None)}
    employee_links = {'all': qs_for_employee(None)}

    return render(request, 'expense/list.html', {
        'rows': page.object_list,
        'page': page,
        'paginator': paginator,
        'categories': ExpenseCategory.objects.all(),
        'employees': Employee.objects.filter(is_active=True),
        'selected_category': category_id,
        'selected_employee': employee_id,
        'selected_course': course_id,
        'courses': Course.objects.order_by('-id'),
        'course_totals': course_totals,
        'selected_month': month,
        'total_filtered': total_filtered,
        'this_month_total': this_month_total,
        'all_total': all_total,
        'category_totals': category_totals,
        'category_links': category_links,
        'employee_totals': employee_totals,
        'employee_links': employee_links,
        'employee_month_total': employee_month_total,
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
        employee_id = body.get('employee_id') or None
        course_id = body.get('course_id') or None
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

    employee = None
    if employee_id:
        employee = Employee.objects.filter(id=employee_id).first()
        if not employee:
            return JsonResponse({'ok': False, 'error': "Noto'g'ri xodim"}, status=400)

    course = Course.objects.filter(id=course_id).first() if course_id else None
    expense = Expense.objects.create(
        category=category, employee=employee, course=course, amount=amount, spent_at=parsed_date,
        note=note, created_by=request.user,
    )
    return JsonResponse({
        'ok': True,
        'id': expense.id,
        'category_display': category.name,
        'employee_display': employee.full_name if employee else '',
        'amount': expense.amount,
        'spent_at': expense.spent_at.strftime('%d.%m.%Y'),
        'note': expense.note,
    })


@_superadmin_required
def employee_add(request):
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    try:
        body = json.loads(request.body)
        full_name = body['full_name'].strip()
    except Exception:
        return JsonResponse({'ok': False, 'error': "Noto'g'ri ma'lumot"}, status=400)

    if not full_name:
        return JsonResponse({'ok': False, 'error': "Ism-familyani kiriting"}, status=400)

    employee = Employee.objects.create(full_name=full_name)
    return JsonResponse({'ok': True, 'id': employee.id, 'full_name': employee.full_name})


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
