"""Kursning bir nechta kanali: qo'shish/olib tashlash va talabaning kanal a'zoligi.

CourseMembership.channel_joined_at/left_at — kanallar bo'yicha umumiy: talaba kurs kanallaridan
BIRORTASIDA bo'lsa "kanalda" hisoblanadi (hammasida bo'lishi shart emas; eski filtrlar/holatlar shu bilan
ishlayveradi). Har kanal bo'yicha tafsilot — ChannelMembership."""
from django.utils import timezone

INSIDE = {'member', 'administrator', 'creator', 'restricted'}


def course_channels(course, stream=None):
    """Kursning asosiy kanallari (stream=None) yoki berilgan oqimning kanallari."""
    return list(course.channels.filter(stream=stream).order_by('id'))


def _sync_legacy(course):
    """Course.channel_telegram_id/invite_link = birinchi kanal (eski kod uchun)."""
    first = course.channels.filter(stream=None).order_by('id').first()
    course.channel_telegram_id = first.telegram_id if first else ''
    course.channel_invite_link = (first.invite_link if first else '') or ''
    course.save(update_fields=['channel_telegram_id', 'channel_invite_link'])


def add_channel(course, telegram_id, invite_link='', title='', stream=None):
    """Kanal qo'shadi. Boshqa kursga ulangan bo'lsa ValueError. Mavjud bo'lsa yangilaydi."""
    from .models import CourseChannel
    telegram_id = str(telegram_id)
    existing = CourseChannel.objects.filter(telegram_id=telegram_id).first()
    if existing and existing.course_id != course.id:
        raise ValueError(f"Bu kanal boshqa kursga ulangan: {existing.course.name}")
    if existing and existing.stream_id != (stream.id if stream else None):
        where = existing.stream.name if existing.stream_id else "kursning asosiy kanallari"
        raise ValueError(f"Bu kanal allaqachon ulangan: {where}")
    if existing:
        existing.invite_link = invite_link or existing.invite_link
        existing.title = title or existing.title
        existing.save()
        ch = existing
    else:
        n = course.channels.filter(stream=stream).count() + 1
        ch = CourseChannel.objects.create(course=course, stream=stream, telegram_id=telegram_id,
                                          invite_link=invite_link or '', title=title or f"Kanal {n}")
    _sync_legacy(course)
    recompute_course(course)
    return ch


def remove_channel(channel):
    course = channel.course
    channel.delete()
    _sync_legacy(course)
    recompute_course(course)


def recompute_aggregate(student, course):
    """CourseMembership.channel_* ni qayta hisoblaydi: birorta kanalda bor => joined; hech birida
    qolmagan => left (agar ilgari kanalda bo'lgan bo'lsa)."""
    from .models import ChannelMembership, CourseMembership
    chans = list(course.channels.all())
    if not chans:
        return
    rows = {m.channel_id: m for m in ChannelMembership.objects.filter(student=student, channel__in=chans)}
    all_in = any(rows.get(c.id) and rows[c.id].joined_at and not rows[c.id].left_at for c in chans)
    m, _ = CourseMembership.objects.get_or_create(student=student, course=course)
    now = timezone.now()
    if all_in:
        m.channel_joined_at = m.channel_joined_at or now
        m.channel_left_at = None
    elif m.channel_joined_at and not m.channel_left_at:
        m.channel_left_at = now
    m.save(update_fields=['channel_joined_at', 'channel_left_at', 'updated_at'])


def recompute_course(course):
    from .models import Student
    for s in Student.objects.filter(course_memberships__course=course).distinct():
        recompute_aggregate(s, course)


def set_channel_member(student, channel, is_member: bool):
    """Bitta kanal bo'yicha a'zolikni yozadi va umumiy holatni yangilaydi."""
    from .models import ChannelMembership
    now = timezone.now()
    cm, _ = ChannelMembership.objects.get_or_create(student=student, channel=channel)
    if is_member:
        cm.joined_at = cm.joined_at or now
        cm.left_at = None
    elif cm.joined_at and not cm.left_at:
        cm.left_at = now
    else:
        return
    cm.save()
    recompute_aggregate(student, channel.course)


def channel_states(student, course, stream=None):
    """[(CourseChannel, bor_mi)] — profil/bot ko'rsatishi uchun (bazadagi holat)."""
    from .models import ChannelMembership
    chans = course_channels(course, stream)
    rows = {m.channel_id: m for m in ChannelMembership.objects.filter(student=student, channel__in=chans)}
    return [(c, bool(rows.get(c.id) and rows[c.id].joined_at and not rows[c.id].left_at)) for c in chans]
