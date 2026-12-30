"""Superadmin (bot /admin → 👤 Xodimlar): xodim qo'shish, guruh biriktirish, ustoz tayinlash.

Guruh biriktirish faqat support_enabled kurs guruhlariga — OperatorProfile.assigned_groups
eski kurslar followup sahifasida ham ishlatiladi, u yerdagi taqsimotga tegilmaydi.
Hozircha bitta guruhda bitta operator: boshqa operatorga biriktirilsa, guruh ko'chiriladi."""
import re
import secrets

from django.contrib.auth.models import User
from django.db import transaction

ROLE_LABELS = {
    'operator': "📞 Operator",
    'teacher': "🎓 Yordamchi ustoz",
    'admin': "👑 Admin (superadmin)",
}


def support_groups():
    from .models import Group
    return (
        Group.objects.filter(course__support_enabled=True)
        .select_related('course').prefetch_related('operators__user').order_by('course__name', 'name')
    )


def group_operator(group):
    """Guruhning (birinchi) operatori yoki None."""
    profile = next(iter(group.operators.all()), None)
    return profile.user if profile else None


def _username(role: str, telegram_id: int) -> str:
    base = {'operator': 'op', 'teacher': 'ustoz', 'admin': 'admin'}[role] + f"_{telegram_id}"
    name, n = base, 1
    while User.objects.filter(username=name).exists():
        n += 1
        name = f"{base}_{n}"
    return name


def create_staff(role: str, full_name: str, telegram_id: int, created_by=None):
    """Yangi xodim → (user, parol, link, xato). Parol faqat brauzerdan kirish uchun —
    bot ichida Panel tugmasi parolsiz ishlaydi."""
    from .models import OperatorProfile, StaffTelegram, TeacherProfile
    from .staff_telegram import link_staff

    if role not in ROLE_LABELS:
        return None, None, None, "Noto'g'ri rol."
    taken = StaffTelegram.objects.filter(telegram_id=telegram_id).select_related('user').first()
    if taken:
        return None, None, None, f"Bu Telegram ID allaqachon {taken.user.username} ga bog'langan."

    parts = re.sub(r'\s+', ' ', full_name).strip().split(' ', 1)
    password = secrets.token_urlsafe(9)
    with transaction.atomic():
        user = User(
            username=_username(role, telegram_id),
            first_name=parts[0][:150], last_name=(parts[1] if len(parts) > 1 else '')[:150],
            is_staff=True, is_superuser=(role == 'admin'),
        )
        user.set_password(password)
        user.save()
        if role == 'operator':
            OperatorProfile.objects.create(user=user)
        elif role == 'teacher':
            TeacherProfile.objects.create(user=user)
    link, error = link_staff(user, telegram_id, linked_by=created_by)
    return user, password, link, error


def toggle_group(operator, group):
    """Guruhni operatorga biriktiradi yoki undan oladi → (biriktirildimi, oldingi_egasi)."""
    from .models import OperatorProfile
    profile, _ = OperatorProfile.objects.get_or_create(user=operator)
    if profile.assigned_groups.filter(id=group.id).exists():
        profile.assigned_groups.remove(group)
        return False, None
    previous = None
    with transaction.atomic():
        for other in OperatorProfile.objects.filter(assigned_groups=group).exclude(id=profile.id).select_related('user'):
            other.assigned_groups.remove(group)
            previous = other.user
        profile.assigned_groups.add(group)
    return True, previous


def toggle_teacher(operator, teacher):
    """Ustozni operatorga tayinlaydi yoki olib tashlaydi → tayinlandimi."""
    from .models import TeacherProfile
    profile, _ = TeacherProfile.objects.get_or_create(user=teacher)
    if profile.operators.filter(id=operator.id).exists():
        profile.operators.remove(operator)
        return False
    profile.operators.add(operator)
    return True


def operators():
    return User.objects.filter(is_active=True, operator_profile__isnull=False, is_superuser=False) \
        .order_by('first_name', 'username')


def teachers():
    return User.objects.filter(is_active=True, teacher_profile__isnull=False).order_by('first_name', 'username')


def deactivate_staff(user):
    """Xodimni o'chiradi (faolsizlantiradi): panel tugmasi olinadi, guruhlari bo'shaydi.
    Ish tarixi (WorkLog, yozishmalar) saqlanib qoladi."""
    from .models import OperatorProfile
    from .staff_telegram import unlink_staff
    unlink_staff(user.id)
    profile = OperatorProfile.objects.filter(user=user).first()
    if profile:
        profile.assigned_groups.remove(*support_groups())
    user.is_active = False
    user.save(update_fields=['is_active'])


def display_name(user) -> str:
    full = f"{user.first_name} {user.last_name}".strip()
    return full or user.username
