"""/kitoblar/ — bonus kitob ro'yxati va bosqichlari (admin yuboradi, operator qo'ng'iroq qilib tasdiqlaydi)."""
import csv
import json

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q, Sum
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import books
from .membership import paid_courses
from .models import BookBonus
from .student_views import visible_students
from .support import user_role

STAGE_ORDER = ['eligible', 'sent', 'received', 'not_received']


def _check_role(user):
    if user_role(user) == 'teacher':
        raise PermissionDenied


def _base_qs(user):
    qs = BookBonus.objects.filter(course__support_enabled=True).select_related(
        'student', 'course', 'sent_by', 'confirmed_by')
    if not user.is_superuser:
        qs = qs.filter(student__in=visible_students(user))
    return qs


def _filtered(request):
    qs = _base_qs(request.user)
    course_id = request.GET.get('course', '')
    q = request.GET.get('q', '').strip()
    if course_id.isdigit():
        qs = qs.filter(course_id=int(course_id))
    if q:
        digits = ''.join(ch for ch in q if ch.isdigit())
        cond = Q(student__full_name__icontains=q)
        if digits:
            cond |= Q(student__telegram_id=digits) | Q(student__phone__icontains=digits[-9:]) \
                | Q(student__phone2__icontains=digits[-9:])
        qs = qs.filter(cond)
    return qs, course_id, q


def _paid_map(bonuses):
    from .models import Payment
    rows = Payment.objects.filter(
        plan__student_id__in=[b.student_id for b in bonuses],
        plan__course_id__in=[b.course_id for b in bonuses],
    ).values('plan__student_id', 'plan__course_id', 'plan__total_amount').annotate(s=Sum('amount'))
    return {(r['plan__student_id'], r['plan__course_id']): (r['s'], r['plan__total_amount']) for r in rows}


@login_required
def book_list(request):
    _check_role(request.user)
    qs, course_id, q = _filtered(request)
    counts = books.stage_counts(qs)
    stage = request.GET.get('stage') if request.GET.get('stage') in STAGE_ORDER else 'eligible'
    items_qs = qs.filter(stage=stage).order_by('eligible_at' if stage == 'eligible' else '-sent_at', 'id')
    # 'Yuborilishi kerak' kesilmaydi: PDF/Excel va "Hammasini tanlash" ro'yxatning hammasini qamrab olsin
    items = list(items_qs if stage == 'eligible' else items_qs[:300])
    paid = _paid_map(items)
    for b in items:
        p, t = paid.get((b.student_id, b.course_id), (0, 0))
        b.paid, b.total, b.percent = p, t, (round(p * 100 / t) if t else 0)
    return render(request, 'books/list.html', {
        'until': timezone.now().isoformat(),
        'items': items, 'stage': stage, 'stage_total': counts[stage], 'counts': counts, 'total': sum(counts.values()),
        'stages': [(k, label, counts[k]) for k, label in BookBonus.STAGE_CHOICES],
        'courses': list(paid_courses()), 'course_id': course_id, 'q': q,
        'is_super': request.user.is_superuser, 'percent': books.BOOK_PERCENT,
    })


def _get_bonus(request, bonus_id):
    _check_role(request.user)
    bonus = get_object_or_404(_base_qs(request.user), id=bonus_id)
    return bonus


def _body(request):
    try:
        return json.loads(request.body or b'{}')
    except ValueError:
        return {}


@login_required
@require_POST
def book_mark_sent(request, bonus_id):
    """Faqat superadmin: kitob yuborildi."""
    if not request.user.is_superuser:
        raise PermissionDenied
    bonus = _get_bonus(request, bonus_id)
    if not books.mark_sent(bonus, request.user, _body(request).get('note', '')):
        return JsonResponse({'ok': False, 'error': "Bu bosqichda yuborildi deb belgilab bo'lmaydi."}, status=400)
    return JsonResponse({'ok': True})


def _until(request, src):
    """Eksport/belgilash chegarasi: sahifa ochilgan paytdan keyin ro'yxatga tushganlar aralashmasin."""
    from datetime import datetime
    raw = src.get('until') or ''
    try:
        d = datetime.fromisoformat(raw)
        return d if timezone.is_aware(d) else timezone.make_aware(d)
    except (TypeError, ValueError):
        return timezone.now()


@login_required
@require_POST
def book_bulk_sent(request):
    """Faqat superadmin: ro'yxatdagi (yoki tanlangan) 'Yuborilishi kerak' talabalarni birdan 'Yuborildi' qiladi."""
    if not request.user.is_superuser:
        raise PermissionDenied
    body = _body(request)
    qs = _base_qs(request.user).filter(stage='eligible', eligible_at__lte=_until(request, body))
    if str(body.get('course') or '').isdigit():
        qs = qs.filter(course_id=int(body['course']))
    ids = body.get('ids')
    if isinstance(ids, list):
        qs = qs.filter(id__in=[i for i in ids if isinstance(i, int)])
    elif not body.get('all'):
        return JsonResponse({'ok': False, 'error': "Hech narsa tanlanmagan."}, status=400)
    done = sum(1 for b in qs if books.mark_sent(b, request.user, body.get('note', '')))
    return JsonResponse({'ok': True, 'count': done})


def _export_rows(request):
    """Faqat 'Yuborilishi kerak' bosqichi (yoki ?stage=), sahifa vaqtigacha tushganlar."""
    qs, _, _ = _filtered(request)
    stage = request.GET.get('stage')
    stage_name = stage if stage in STAGE_ORDER else 'eligible'
    qs = qs.filter(stage=stage_name)
    items = list(qs.filter(eligible_at__lte=_until(request, request.GET)).order_by('course__name', 'eligible_at', 'id'))
    paid = _paid_map(items)
    rows = []
    sent_cols = stage_name != 'eligible'
    for i, b in enumerate(items, 1):
        p, t = paid.get((b.student_id, b.course_id), (0, 0))
        place = ', '.join(x for x in (b.student.viloyat, b.student.tuman) if x)
        phones = ' / '.join(x for x in (b.student.phone, b.student.phone2) if x)
        rows.append([str(i), b.student.full_name, phones, place, b.course.name,
                     f"{p:,}".replace(',', ' ') + ' / ' + f"{t:,}".replace(',', ' '),
                     f"{round(p * 100 / t)}%" if t else ''] +
                    ([timezone.localtime(b.sent_at).strftime('%d.%m.%Y %H:%M') if b.sent_at else '',
                      b.sent_by.username if b.sent_by else '', b.sent_note] if sent_cols else []))
    return rows


EXPORT_HEAD = ['№', 'F.I.Sh', 'Telefon', 'Manzil', 'Kurs', "To'langan / Narx", 'Foiz']
SENT_HEAD = EXPORT_HEAD + ['Yuborilgan sana', 'Kim yubordi', 'Izoh']


def _xlsx_bytes(title, head, rows):
    """Bog'liqliksiz minimal .xlsx (openpyxl yo'q): bitta varaq, sarlavha qalin."""
    import io
    import zipfile
    from xml.sax.saxutils import escape

    def col(i):
        return chr(65 + i)

    def c(ref, v, style=0):
        return f'<c r="{ref}" t="inlineStr" s="{style}"><is><t xml:space="preserve">{escape(str(v))}</t></is></c>'

    sheet = [f'<row r="1">{c("A1", title, 1)}</row>']
    sheet.append('<row r="2">' + ''.join(c(f'{col(i)}2', h, 1) for i, h in enumerate(head)) + '</row>')
    for n, r in enumerate(rows, 3):
        sheet.append(f'<row r="{n}">' + ''.join(c(f'{col(i)}{n}', v) for i, v in enumerate(r)) + '</row>')
    widths = [6, 34, 30, 30, 26, 22, 8, 18, 14, 30]
    cols = ''.join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    files = {
        '[Content_Types].xml': '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        '_rels/.rels': '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml': f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Kitoblar" sheetId="1" r:id="rId1"/></sheets></workbook>',
        'xl/_rels/workbook.xml.rels': '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
        'xl/styles.xml': f'<?xml version="1.0" encoding="UTF-8"?><styleSheet xmlns="{ns}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="2"><xf fontId="0"/><xf fontId="1" applyFont="1"/></cellXfs></styleSheet>',
        'xl/worksheets/sheet1.xml': f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{ns}"><cols>{cols}</cols><sheetData>{"".join(sheet)}</sheetData></worksheet>',
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


@login_required
def book_export_doc(request):
    """Superadmin: kitob yuboriladigan talabalar ro'yxati — PDF yoki Word."""
    if not request.user.is_superuser:
        raise PermissionDenied
    rows = _export_rows(request)
    st = request.GET.get('stage')
    is_eligible = st not in STAGE_ORDER or st == 'eligible'
    label = 'yuboriladiganlar' if is_eligible else dict(BookBonus.STAGE_CHOICES)[st].split(' (')[0].lower()
    title = f"Bonus kitob — {label} ({timezone.localdate():%d.%m.%Y}), jami {len(rows)} ta"
    EXPORT_HEAD_ = EXPORT_HEAD if is_eligible else SENT_HEAD
    fname = f"kitob_royxat_{timezone.localdate():%Y%m%d}"
    if request.GET.get('fmt') == 'xlsx':
        resp = HttpResponse(_xlsx_bytes(title, EXPORT_HEAD_, rows), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        resp['Content-Disposition'] = f'attachment; filename="{fname}.xlsx"'
        return resp
    if request.GET.get('fmt') == 'docx':
        import io
        from docx import Document
        from docx.shared import Pt
        doc = Document()
        doc.add_heading(title, level=2)
        table = doc.add_table(rows=1, cols=len(EXPORT_HEAD))
        table.style = 'Table Grid'
        for c, h in zip(table.rows[0].cells, EXPORT_HEAD):
            c.text = h
            for r in c.paragraphs[0].runs:
                r.bold = True
        for row in rows:
            for c, v in zip(table.add_row().cells, row):
                c.text = v
        for r in table.rows:
            for c in r.cells:
                for p in c.paragraphs:
                    for run in p.runs:
                        run.font.size = Pt(9)
        buf = io.BytesIO()
        doc.save(buf)
        resp = HttpResponse(buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document')
        resp['Content-Disposition'] = f'attachment; filename="{fname}.docx"'
        return resp

    import io
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    if 'DejaVuBk' not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont('DejaVuBk', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'))
        pdfmetrics.registerFont(TTFont('DejaVuBk-Bold', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'))
    cell = ParagraphStyle('c', fontName='DejaVuBk', fontSize=8, leading=10)
    head = ParagraphStyle('h', fontName='DejaVuBk-Bold', fontSize=8, leading=10, textColor=colors.white)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=10 * mm, bottomMargin=10 * mm)
    data = [[Paragraph(h, head) for h in EXPORT_HEAD]] + [[Paragraph(v.replace('&', '&amp;').replace('<', '&lt;'), cell) for v in r] for r in rows]
    t = Table(data, repeatRows=1, colWidths=[10 * mm, 55 * mm, 42 * mm, 45 * mm, 40 * mm, 45 * mm, 20 * mm])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1a237e')),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f3f4fa')]),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    doc.build([Paragraph(title, ParagraphStyle('t', fontName='DejaVuBk-Bold', fontSize=12)), Spacer(1, 4 * mm), t])
    resp = HttpResponse(buf.getvalue(), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="{fname}.pdf"'
    return resp


@login_required
@require_POST
def book_confirm(request, bonus_id):
    """Operator/superadmin: talabaga qo'ng'iroq qilib — kitobni oldi yoki olmadi."""
    bonus = _get_bonus(request, bonus_id)
    body = _body(request)
    if not books.mark_confirmed(bonus, request.user, bool(body.get('received')), body.get('note', '')):
        return JsonResponse({'ok': False, 'error': "Kitob hali yuborilmagan."}, status=400)
    return JsonResponse({'ok': True})


@login_required
def book_export(request):
    """CSV: tanlangan bosqich (yoki hammasi) bo'yicha to'liq hisobot."""
    _check_role(request.user)
    qs, _, _ = _filtered(request)
    stage = request.GET.get('stage')
    if stage in STAGE_ORDER:
        qs = qs.filter(stage=stage)
    items = list(qs.order_by('stage', 'eligible_at'))
    paid = _paid_map(items)
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="kitoblar_{timezone.localdate():%Y%m%d}.csv"'
    resp.write('﻿')
    w = csv.writer(resp)
    w.writerow(['Talaba', 'Telefon', "Qo'shimcha telefon", 'Telegram ID', 'Kurs', "To'langan", 'Narx', 'Foiz',
                'Bosqich', "Ro'yxatga tushgan", 'Yuborilgan', 'Kim yubordi', 'Yuborish izohi',
                'Operator tasdig\'i', 'Kim tasdiqladi', 'Tasdiq izohi'])
    fmt = lambda d: timezone.localtime(d).strftime('%d.%m.%Y %H:%M') if d else ''
    for b in items:
        p, t = paid.get((b.student_id, b.course_id), (0, 0))
        w.writerow([b.student.full_name, b.student.phone, b.student.phone2, b.student.telegram_id, b.course.name,
                    p, t, f'{round(p * 100 / t)}%' if t else '', b.get_stage_display(), fmt(b.eligible_at),
                    fmt(b.sent_at), b.sent_by.username if b.sent_by else '', b.sent_note,
                    fmt(b.confirmed_at), b.confirmed_by.username if b.confirmed_by else '', b.confirm_note])
    return resp
