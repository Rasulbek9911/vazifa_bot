"""Panel bo'ylab bitta "joriy kurs": ?course=... berilsa sessiyaga yoziladi, berilmasa sessiyadan,
u ham bo'lmasa — eng yangi operator-tizimi kursi. Qiymat: 'all' | 'none' (faqat xarajat) | kurs id (str)."""
KEY = 'panel_course'


def _default():
    from .models import Course
    c = Course.objects.filter(support_enabled=True, is_active=True).order_by('-id').first()
    return str(c.id) if c else 'all'


def resolve(request, param='course'):
    if param in request.GET:
        raw = request.GET.get(param, '')
        val = 'all' if raw in ('', 'all') else raw
        if val != 'none' and not val.isdigit():
            val = 'all'
        try:
            if val != 'none':
                request.session[KEY] = val
        except Exception:
            pass
        return val
    return request.session.get(KEY) or _default()


def support_course_chips():
    from .models import Course
    return list(Course.objects.filter(support_enabled=True).order_by('-id'))
