"""Hududlar statistikasi va reytingi (viloyat/tuman) — faqat superadmin.

Ballar matematikapro.uz markaziy ball tizimidan olinadi (/api/ball/admin-report/),
hudud va o'quvchilar ro'yxati shu serverdagi Student'dan."""
import csv
import json
import logging
import os
import urllib.request
from datetime import date, timedelta

from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from . import dashboard_data as data
from .adaptive_top import _API_HOST, _API_URL, _SSL_CTX
from .models import Student

logger = logging.getLogger(__name__)

# 14 rasmiy viloyat/shahar nomi (ro'yxatdan o'tish klaviaturasidagi — REGIONS,
# mukammal-bot-paid/handlers/users/user_registration.py bilan bir xil).
_VILOYAT_CANON = [
    "Toshkent shahri", "Toshkent viloyati", "Samarqand viloyati", "Buxoro viloyati",
    "Farg'ona viloyati", "Andijon viloyati", "Namangan viloyati", "Qashqadaryo viloyati",
    "Surxondaryo viloyati", "Xorazm viloyati", "Jizzax viloyati", "Sirdaryo viloyati",
    "Navoiy viloyati", "Qoraqalpog'iston",
]
# Eski/qo'lda kiritilgan yozuvlardagi imlo xatolar/qisqartmalar → rasmiy nom.
# (masalan "Fargona", "Farğona", "Toshkent shahar", "Toshkent" ga suffikssiz).
_VILOYAT_ALIASES = {
    "toshkent shahar": "Toshkent shahri",
    "toshkent": "Toshkent shahri",
    "samarqand shahar": "Samarqand viloyati",
    "surxondaryo": "Surxondaryo viloyati",
    "fargona": "Farg'ona viloyati",
    "farğona": "Farg'ona viloyati",
    "farg'ona": "Farg'ona viloyati",
    "qashqadaryo": "Qashqadaryo viloyati",
    "namangan": "Namangan viloyati",
    "buxoro": "Buxoro viloyati",
    "navoiy": "Navoiy viloyati",
    "xorazm viloyatih": "Xorazm viloyati",
    "qoraqalpoğiston": "Qoraqalpog'iston",
}
_APOSTROPHE_CHARS = ("'", "’", "ʻ", "‘", "`")


def _normalize_viloyat(raw):
    """Turli apostrof belgisi/imlo xatosi bilan kiritilgan viloyat nomlarini
    bitta rasmiy nomga birlashtiradi (statistikada takrorlanib chiqmasligi uchun)."""
    v = " ".join((raw or "").strip().split())
    if not v:
        return "Noma'lum"
    key = v.lower()
    for ch in _APOSTROPHE_CHARS:
        key = key.replace(ch, "'")
    for canon in _VILOYAT_CANON:
        canon_key = canon.lower()
        for ch in _APOSTROPHE_CHARS:
            canon_key = canon_key.replace(ch, "'")
        if key == canon_key:
            return canon
    if key in _VILOYAT_ALIASES:
        return _VILOYAT_ALIASES[key]
    return v  # noma'lum/yangi variant — o'zgarishsiz ko'rsatiladi


# Tuman yozuvlari juda erkin kiritilgan (qo'lda, turli davrlarda) — "tumani"/"tuman"/
# "shahri"/"shahar"/"shaxar" suffikslari, turli apostrof/diakritika belgilari
# (Ko'kdala / Kõkdala / Kökdala / Kòkdala) bor. Rasmiy 150+ tuman ro'yxati bilan
# to'liq moslashtirish ishonchsiz (ba'zi haqiqiy shaharlar — masalan Zarafshon —
# botning eski ro'yxatida umuman yo'q edi). Shuning uchun CHASTOTAGA asoslangan
# klasterlash qilinadi: tozalangandan keyin bir xil bo'lgan yozuvlar birlashtiriladi,
# juda kam uchraydigan (demak ehtimol noyob xato/manzil) variantlar "Boshqa"ga tushadi.
_VOWEL_DIACRITIC_MAP = {"ò": "o'", "õ": "o'", "ö": "o'", "ô": "o'", "ő": "o'"}
_TUMAN_SUFFIXES = {"tumani", "tuman", "shahri", "shahar", "shaxar"}
_TUMAN_MIN_CLUSTER = 3  # shundan kam uchraydigan klaster "Boshqa"ga qo'shiladi


def _clean_tuman_key(raw):
    s = (raw or "").strip().lower()
    for a, b in _VOWEL_DIACRITIC_MAP.items():
        s = s.replace(a, b)
    for ch in _APOSTROPHE_CHARS:
        s = s.replace(ch, "'")
    s = " ".join(s.split())
    words = s.split(" ")
    if len(words) > 1 and words[-1].rstrip(".,") in _TUMAN_SUFFIXES:
        words = words[:-1]
    return " ".join(words).strip()


_UNRANKED = ("Boshqa", "Noma'lum")
_MIN_RANKED = 5  # o'rtacha/foiz bo'yicha saralashda shundan kam qatnashchili hudud pastga tushadi
_BATCH = 200  # admin-report bitta javobda ko'pi bilan 200 qator qaytaradi
SORTS = {'total': "Jami ball", 'avg': "O'rtacha ball", 'percent': "Qatnashish %", 'students': "O'quvchilar soni"}


def _fetch_scores(telegram_ids, date_from=None, date_to=None):
    """{telegram_id: ball}. Sayt javob bermasa exception — chala reyting ko'rsatilmaydi."""
    key = os.environ.get("VAZIFA_BOT_API_KEY", "").strip()
    if not key:
        raise RuntimeError("VAZIFA_BOT_API_KEY sozlanmagan")
    scores = {}
    for i in range(0, len(telegram_ids), _BATCH):
        body = {"telegram_ids": telegram_ids[i:i + _BATCH], "limit": _BATCH}
        if date_from:
            body.update({"from": date_from.isoformat(), "to": date_to.isoformat()})
        req = urllib.request.Request(
            f"{_API_URL}/ball/admin-report/", data=json.dumps(body).encode(),
            headers={"Host": _API_HOST, "X-Api-Key": key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15, context=_SSL_CTX) as r:
            for row in json.load(r)["results"]:
                scores[row["telegram_id"]] = row["jami_ball"]
    return scores


def _scores(course, students, period):
    """{student_id: ball}. period="YYYY-MM" yoki "" (butun davr). 5 daqiqa keshlanadi."""
    ids = {int(s['telegram_id']): s['id'] for s in students if str(s['telegram_id'] or '').isdigit()}
    cache_key = f'region_ball:{course.id}:{period}'
    cached = cache.get(cache_key)
    if cached is None or not set(ids) <= cached[0]:
        date_from = date_to = None
        if period:
            date_from = date.fromisoformat(period + '-01')
            date_to = (date_from + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        cached = (set(ids), _fetch_scores(sorted(ids), date_from, date_to))
        cache.set(cache_key, cached, 300)
    return {ids[tg]: ball for tg, ball in cached[1].items() if tg in ids}


def _months(course):
    """Kurs ochilgan oydan shu oygacha, yangisi birinchi."""
    start = timezone.localtime(course.created_at).date().replace(day=1)
    day = timezone.localdate().replace(day=1)
    out = []
    while day >= start:
        out.append(f'{day.year}-{day.month:02d}')
        day = (day - timedelta(days=1)).replace(day=1)
    return out


def _locate(students):
    """{student_id: (viloyat, tuman)} — yaqin yozilgan tuman nomlari birlashtiriladi."""
    parsed, labels = {}, {}
    for s in students:
        v = _normalize_viloyat(s['viloyat'])
        label = " ".join((s['tuman'] or '').split())
        key = _clean_tuman_key(label)
        parsed[s['id']] = (v, key)
        if key:
            c = labels.setdefault((v, key), {})
            c[label] = c.get(label, 0) + 1
    names = {k: (max(c, key=c.get) if sum(c.values()) >= _TUMAN_MIN_CLUSTER else "Boshqa")
             for k, c in labels.items()}
    return {sid: (v, names[(v, key)] if key else "Noma'lum") for sid, (v, key) in parsed.items()}


def _aggregate(where, scores, key):
    """Hudud bo'yicha qatorlar. key: (viloyat, tuman) → guruhlash kaliti."""
    out = {}
    for sid, place in where.items():
        row = out.setdefault(key(place), {'students': 0, 'active': 0, 'total': 0})
        row['students'] += 1
        ball = scores.get(sid, 0)
        if ball > 0:
            row['active'] += 1
            row['total'] += ball
    for row in out.values():
        row['avg'] = round(row['total'] / row['active'], 1) if row['active'] else 0
        row['percent'] = round(row['active'] * 100 / row['students'])
    return out


def _rank(rows, sort):
    """Saralab o'rin beradi; "Boshqa"/"Noma'lum" o'rinsiz, eng pastda."""
    def order(r):
        small = sort in ('avg', 'percent') and r['active'] < _MIN_RANKED
        return (r['name'] in _UNRANKED, small, -r[sort], -r['total'], r['name'])

    rows.sort(key=order)
    place = 0
    for r in rows:
        r['place'] = None
        if r['name'] not in _UNRANKED:
            place += 1
            r['place'] = place
    return rows


def _safe(v):  # Excel formula sifatida bajarmasin
    return "'" + v if v[:1] in ('=', '@', '-', '+') else v


@login_required
def region_rating(request):
    from .dashboard_views import _pick_course

    if not request.user.is_superuser:
        raise Http404
    course, courses = _pick_course(request)
    if not course:
        raise Http404

    groups = list(data.scope_groups(request.user, course))
    qs = data.course_students(course)
    group_id = request.GET.get('group', '')
    if group_id.isdigit() and any(g.id == int(group_id) for g in groups):
        qs = qs.filter(groups__id=int(group_id))
    else:
        group_id = ''
    students = list(Student.objects.filter(id__in=qs.values('id'))
                    .values('id', 'telegram_id', 'viloyat', 'tuman'))
    where = _locate(students)

    months = _months(course)
    period = request.GET.get('month', '')
    period = period if period in months else ''
    error = ''
    try:
        scores = _scores(course, students, period)
    except Exception:
        logger.exception("hudud reytingi: ballarni olib bo'lmadi")
        scores = {}
        error = "matematikapro.uz dan ballarni olib bo'lmadi. Birozdan keyin sahifani yangilang."
    sort = request.GET.get('sort')
    sort = sort if sort in SORTS else 'total'

    viloyatlar = _aggregate(where, scores, lambda p: p[0])
    tumanlar = _aggregate(where, scores, lambda p: p)
    viloyat_rows = _rank([{'name': v, **r} for v, r in viloyatlar.items()], sort)

    viloyat = request.GET.get('viloyat', '')
    viloyat = viloyat if viloyat in viloyatlar else ''
    tuman = request.GET.get('tuman', '')
    tuman = tuman if (viloyat, tuman) in tumanlar else ''
    tuman_rows = _rank([{'name': t, 'viloyat': v, **r} for (v, t), r in tumanlar.items()
                        if not viloyat or v == viloyat], sort)

    # Tanlangan hudud ichidagi o'quvchilar reytingi
    top = sorted(((sid, b) for sid, b in scores.items()
                  if b > 0 and sid in where
                  and (not viloyat or where[sid][0] == viloyat) and (not tuman or where[sid][1] == tuman)),
                 key=lambda x: (-x[1], x[0]))

    def student_rows(items, start):
        info = Student.objects.in_bulk([sid for sid, _ in items])
        return [{'place': start + i, 's': info[sid], 'viloyat': where[sid][0], 'tuman': where[sid][1], 'ball': b}
                for i, (sid, b) in enumerate(items)]

    if request.GET.get('export') and not error:
        resp = HttpResponse(content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="hudud_reytingi.csv"'
        resp.write('\ufeff')
        w = csv.writer(resp)
        w.writerow(["O'rin", 'F.I.Sh', 'Telefon', 'Viloyat', 'Tuman', 'Ball'])
        for r in student_rows(top, 1):
            w.writerow([r['place'], _safe(r['s'].full_name), r['s'].phone,
                        _safe(r['viloyat']), _safe(r['tuman']), r['ball']])
        return resp

    page = Paginator(top, 50).get_page(request.GET.get('page'))

    # Ustunli grafik: o'quvchilar soni
    by_count = sorted(viloyatlar.items(), key=lambda kv: -kv[1]['students'])
    max_n = by_count[0][1]['students'] if by_count else 1
    chart = []
    for i, (v, r) in enumerate(by_count):
        subs = sorted(({'tuman': t, 'n': x['students']} for (vv, t), x in tumanlar.items() if vv == v),
                      key=lambda x: -x['n'])
        chart.append({'viloyat': v, 'n': r['students'], 'bar_h': max(8, round(r['students'] * 140 / max_n)),
                      'tumanlar': subs, 'tumanlar_id': f'tumanlar-{i}'})

    params = request.GET.copy()
    params['course'] = course.id
    for k in ('page', 'export'):
        params.pop(k, None)
    qs_all = params.urlencode()
    params.pop('viloyat', None)
    params.pop('tuman', None)

    return render(request, 'dashboard/regions.html', {
        'is_super': True, 'course': course, 'courses': courses, 'groups': groups, 'group_id': group_id,
        'months': months, 'period': period, 'error': error,
        'sorts': SORTS.items(), 'sort': sort, 'viloyat': viloyat, 'tuman': tuman,
        'region_rows': chart, 'viloyat_rows': viloyat_rows, 'tuman_rows': tuman_rows,
        'page': page, 'students': student_rows(list(page), page.start_index()) if top else [],
        'n_students': len(where), 'n_active': sum(r['active'] for r in viloyatlar.values()),
        'qs': qs_all, 'base_qs': params.urlencode(), 'min_ranked': _MIN_RANKED,
    })
