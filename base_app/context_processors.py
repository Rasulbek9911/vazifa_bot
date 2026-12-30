HOME_BY_ROLE = {'super': '/dashboard/', 'teacher': '/vazifalar/', 'operator': '/dashboard/'}


def home_url(user) -> str:
    from .support import user_role
    return HOME_BY_ROLE[user_role(user)]


def support_nav(request):
    """Navbar'dagi "Talabalar" tugmasi: superadmin — support kurs mavjud bo'lsa;
    operator — o'ziga support kurs guruhi biriktirilgan bo'lsa.
    panel_role/panel_home — WebApp BackButton va rolga qarab menyular uchun."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {}
    from .models import Course, Group
    from .support import user_role
    role = user_role(user)
    if role == 'super':
        has = Course.objects.filter(support_enabled=True).exists()
    elif role == 'operator':
        has = Group.objects.filter(course__support_enabled=True, operators__user=user).exists()
    else:
        has = False
    from .models import CallHistory
    return {'has_support_course': has, 'panel_role': role, 'panel_home': HOME_BY_ROLE[role],
            'call_reasons': CallHistory.REASON_CHOICES}


# Bo'limlar (hub): bir mavzudagi sahifalar bitta tab-panelda — superadmin/operator adashmasligi uchun.
# (url, nom, ikonka, ruxsat: 'all' | 'staff' (ustozdan tashqari) | 'super')
HUBS = [
    ('students', [
        ('/talabalar/', 'Talabalar', 'people-fill', 'all'),
        ('/baza/', 'Talabalar bazasi', 'database-fill', 'super'),
        ('/lidlar/', 'Lidlar', 'person-plus-fill', 'staff'),
        ('/vazifalar/', 'Ustoz vazifalari', 'mortarboard-fill', 'all'),
        ('/guruhlar/', 'Guruh va kanallar', 'broadcast', 'staff'),
    ]),
    ('books', [
        ('/kitoblar/', 'Kursdagilarga (bonus) kitoblar', 'book-fill', 'staff'),
        ('/kitob-buyurtmalar/', 'Kitob bot buyurtmalari', 'cart-check-fill', 'super'),
    ]),
    ('calls', [
        ('/followup/', "Qo'ng'iroqlar", 'telephone-fill', 'operator'),
        ('/calls/', 'Call tarixi', 'clock-history', 'super'),
    ]),
    ('money', [
        ('/payments/', "To'lovlar", 'credit-card-fill', 'super'),
        ('/xarajatlar/', 'Xarajatlar', 'receipt', 'super'),
        ('/statistika/xodimlar/', 'Xodimlar oyligi', 'cash-coin', 'super'),
        ('/xodimlar/', 'Xodimlar', 'person-badge-fill', 'super'),
    ]),
]


def hub_tabs(request):
    """Joriy sahifa tegishli bo'limning tablari: [{url,label,icon,active}]. Rolga qarab filtrlanadi."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {}
    path = request.path
    from .support import user_role
    role = user_role(user)
    for _name, tabs in HUBS:
        if not any(path.startswith(t[0]) for t in tabs):
            continue
        out = []
        for url, label, icon, perm in tabs:
            if perm == 'super' and role != 'super':
                continue
            if perm == 'operator' and role != 'operator':
                continue
            if perm == 'staff' and role == 'teacher':
                continue
            out.append({'url': url, 'label': label, 'icon': icon, 'active': path.startswith(url)})
        return {'hub_tabs': out if len(out) > 1 else []}
    return {}
