"""/admin menyusidagi yangi bo'limlar (faqat superadmin): 📡 Guruh va kanallar, 📖 Bonus kitoblar,
📋 Talabalar holati. Veb-panelning `/guruhlar/`, `/kitoblar/` va talabalar bosqich filtrlari bilan
bir xil mantiq (base_app.books / membership / chats_views) — ikkalasi bir ma'lumotdan foydalanadi.

DIQQAT: base_app importlari funksiya ichida, ORM faqat asyncio.to_thread ichida."""
import asyncio
import csv
import html
import io
import logging

from aiogram import types
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.db import close_old_connections

from loader import dp
from utils.permissions import is_superadmin

logger = logging.getLogger(__name__)
PAGE = 6


async def _guard(callback: types.CallbackQuery) -> bool:
    if not is_superadmin(callback.from_user.id):
        await callback.answer("❌ Ruxsat yo'q.", show_alert=True)
        return False
    return True


async def _show(callback, text, kb):
    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception:
        await callback.message.answer(text, parse_mode="HTML", reply_markup=kb)


def _back(kb, cb="admin_back", label="🔙 Admin menyu"):
    kb.add(InlineKeyboardButton(label, callback_data=cb))
    return kb


def _fmt(n):
    return f"{int(n or 0):,}".replace(",", " ")


# ── 📡 Guruh va kanallar ────────────────────────────────────────────────────

def _chats_sync():
    close_old_connections()
    from base_app.chats_views import _bot_id, _course_rows, _live
    bot_id = _bot_id()
    lines = []
    for r in _course_rows():
        c = r['course']
        lines.append(f"📚 <b>{html.escape(c.name)}</b>{'' if c.is_active else ' (nofaol)'}\n"
                     f"   Yozilgan: <b>{r['total']}</b> · Guruhda: <b>{r['in_group']}</b>"
                     f"{' · Kanalda: <b>%d</b>' % r['in_channel'] if r['has_channel'] else ''}"
                     f" · Guruhga kirmagan: <b>{r['not_group']}</b>")
        for ch in r['chats']:
            icon = '👥' if ch['kind'] == 'group' else '📢'
            if not ch['chat_id']:
                lines.append(f"   {icon} {html.escape(ch['name'])}: ❌ ulanmagan")
                continue
            live = _live(ch['chat_id'], bot_id)
            if not live['ok']:
                lines.append(f"   {icon} {html.escape(ch['name'])}: ⚠️ {html.escape(live.get('error', 'xatolik'))}")
            else:
                adm = ("🤖 holat aniqlanmadi" if live['bot_admin'] is None
                       else "🤖 admin" if live['bot_admin'] else f"🤖 admin EMAS ({live.get('bot_status')})")
                lines.append(f"   {icon} {html.escape(ch['name'])}: <b>{live.get('count', '?')}</b> a'zo · {adm}")
        lines.append("")
    return "\n".join(lines) or "Operator tizimi yoqilgan kurs yo'q."


@dp.callback_query_handler(lambda c: c.data == "admtool:chats", state="*")
async def tool_chats(callback: types.CallbackQuery):
    if not await _guard(callback):
        return
    await callback.answer("Tekshirilmoqda...")
    text = await asyncio.to_thread(_chats_sync)
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("🔄 Yangilash", callback_data="admtool:chats"))
    await _show(callback, "📡 <b>Guruh va kanallar</b>\n\n" + text, _back(kb))


# ── 📖 Bonus kitoblar ───────────────────────────────────────────────────────

def _book_counts_sync():
    close_old_connections()
    from base_app import books
    from base_app.models import BookBonus
    return books.stage_counts(BookBonus.objects.filter(course__support_enabled=True)), dict(BookBonus.STAGE_CHOICES)


@dp.callback_query_handler(lambda c: c.data == "admtool:books", state="*")
async def tool_books(callback: types.CallbackQuery):
    if not await _guard(callback):
        return
    await callback.answer()
    counts, labels = await asyncio.to_thread(_book_counts_sync)
    kb = InlineKeyboardMarkup(row_width=1)
    for k in ('eligible', 'sent', 'received', 'not_received'):
        kb.add(InlineKeyboardButton(f"{labels[k]} — {counts[k]}", callback_data=f"admtool:bk:{k}:0"))
    kb.add(InlineKeyboardButton("📥 CSV hisobot", callback_data="admtool:bkcsv"))
    await _show(callback,
                "📖 <b>Bonus kitoblar</b>\n\nKurs narxining 50% va undan ko'pini to'lagan talabalar.\n"
                "Yuborilishi kerak → Yuborildi (siz belgilaysiz) → Oldi/Olmadi (operator qo'ng'iroq qilib belgilaydi; "
                "siz ham belgilay olasiz).", _back(kb))


def _book_page_sync(stage, page):
    close_old_connections()
    from base_app.models import BookBonus, Payment
    from django.db.models import Sum
    qs = BookBonus.objects.filter(course__support_enabled=True, stage=stage).select_related('student', 'course') \
        .order_by('eligible_at', 'id')
    total = qs.count()
    items = []
    for b in qs[page * PAGE:(page + 1) * PAGE]:
        paid = Payment.objects.filter(plan__student=b.student, plan__course=b.course).aggregate(s=Sum('amount'))['s'] or 0
        plan = b.student.payment_plans.filter(course=b.course).first()
        items.append({'id': b.id, 'name': b.student.full_name, 'phone': b.student.phone, 'phone2': b.student.phone2,
                      'course': b.course.name, 'paid': paid, 'total': plan.total_amount if plan else 0,
                      'note': b.sent_note, 'sent_at': b.sent_at, 'tg': b.student.telegram_id})
    return total, items


async def _render_books(callback, stage, page):
    total, items = await asyncio.to_thread(_book_page_sync, stage, page)
    _, labels = await asyncio.to_thread(_book_counts_sync)
    lines = [f"📖 <b>{labels[stage]}</b> — {total} ta\n"]
    kb = InlineKeyboardMarkup(row_width=2)
    for i, it in enumerate(items, 1):
        pct = round(it['paid'] * 100 / it['total']) if it['total'] else 0
        lines.append(f"<b>{page * PAGE + i}. {html.escape(it['name'])}</b>\n"
                     f"   📞 {html.escape(it['phone'] or '—')}"
                     f"{' / ' + html.escape(it['phone2']) if it['phone2'] else ''}\n"
                     f"   💰 {_fmt(it['paid'])} / {_fmt(it['total'])} ({pct}%) · {html.escape(it['course'])}"
                     + (f"\n   📦 {html.escape(it['note'])}" if it['note'] else ""))
        short = it['name'][:18]
        if stage in ('eligible', 'not_received'):
            kb.add(InlineKeyboardButton(f"📦 Yuborildi: {short}", callback_data=f"admtool:bks:{it['id']}:{stage}"))
        else:
            kb.row(InlineKeyboardButton(f"✅ Oldi: {short}", callback_data=f"admtool:bkc:{it['id']}:1:{stage}"),
                   InlineKeyboardButton("❌ Olmadi", callback_data=f"admtool:bkc:{it['id']}:0:{stage}"))
            if stage == 'sent':
                pass
    if not items:
        lines.append("Bu bosqichda talaba yo'q.")
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀", callback_data=f"admtool:bk:{stage}:{page - 1}"))
    if (page + 1) * PAGE < total:
        nav.append(InlineKeyboardButton("▶", callback_data=f"admtool:bk:{stage}:{page + 1}"))
    if nav:
        kb.row(*nav)
    await _show(callback, "\n".join(lines), _back(kb, "admtool:books", "🔙 Kitoblar"))


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("admtool:bk:"), state="*")
async def tool_book_list(callback: types.CallbackQuery):
    if not await _guard(callback):
        return
    await callback.answer()
    _, _, stage, page = callback.data.split(":")
    await _render_books(callback, stage, int(page))


def _staff_user_sync(telegram_id):
    close_old_connections()
    from base_app.models import StaffTelegram
    link = StaffTelegram.objects.filter(telegram_id=str(telegram_id)).select_related('user').first()
    return link.user if link else None


def _book_mark_sync(bonus_id, kind, received, tg_id):
    close_old_connections()
    from base_app import books
    from base_app.models import BookBonus
    b = BookBonus.objects.get(id=bonus_id)
    user = _staff_user_sync(tg_id)
    if kind == 'sent':
        return books.mark_sent(b, user, "bot orqali")
    return books.mark_confirmed(b, user, received, "bot orqali (admin)")


@dp.callback_query_handler(lambda c: c.data and (c.data.startswith("admtool:bks:") or c.data.startswith("admtool:bkc:")),
                           state="*")
async def tool_book_mark(callback: types.CallbackQuery):
    if not await _guard(callback):
        return
    parts = callback.data.split(":")
    if parts[1] == 'bks':
        _, _, bid, stage = parts
        ok = await asyncio.to_thread(_book_mark_sync, int(bid), 'sent', None, callback.from_user.id)
        await callback.answer("📦 Yuborildi deb belgilandi" if ok else "Bu bosqichda mumkin emas", show_alert=not ok)
    else:
        _, _, bid, rec, stage = parts
        ok = await asyncio.to_thread(_book_mark_sync, int(bid), 'confirm', rec == '1', callback.from_user.id)
        await callback.answer(("✅ Oldi" if rec == '1' else "❌ Olmadi") + " deb belgilandi" if ok else "Mumkin emas",
                              show_alert=not ok)
    await _render_books(callback, stage, 0)


def _csv_sync():
    close_old_connections()
    from base_app.models import BookBonus, Payment
    from django.db.models import Sum
    from django.utils import timezone
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['Talaba', 'Telefon', "Qo'shimcha telefon", 'Telegram ID', 'Kurs', "To'langan", 'Bosqich',
                'Yuborilgan', 'Yuborish izohi', "Operator tasdig'i", 'Tasdiq izohi'])
    fmt = lambda d: timezone.localtime(d).strftime('%d.%m.%Y %H:%M') if d else ''
    for b in BookBonus.objects.filter(course__support_enabled=True).select_related('student', 'course').order_by('stage', 'eligible_at'):
        paid = Payment.objects.filter(plan__student=b.student, plan__course=b.course).aggregate(s=Sum('amount'))['s'] or 0
        w.writerow([b.student.full_name, b.student.phone, b.student.phone2, b.student.telegram_id, b.course.name, paid,
                    b.get_stage_display(), fmt(b.sent_at), b.sent_note, fmt(b.confirmed_at), b.confirm_note])
    return ('﻿' + buf.getvalue()).encode('utf-8')


@dp.callback_query_handler(lambda c: c.data == "admtool:bkcsv", state="*")
async def tool_book_csv(callback: types.CallbackQuery):
    if not await _guard(callback):
        return
    await callback.answer()
    data = await asyncio.to_thread(_csv_sync)
    await callback.message.answer_document(types.InputFile(io.BytesIO(data), filename="kitoblar.csv"),
                                           caption="📖 Bonus kitoblar hisoboti")


# ── 📋 Talabalar holati ─────────────────────────────────────────────────────

def _stage_counts_sync():
    close_old_connections()
    from base_app.membership import STAGE_LABELS, filter_by_stage
    from base_app.support import support_students
    qs = support_students()
    return {k: (label, filter_by_stage(qs, k).count()) for k, label in STAGE_LABELS.items()}


@dp.callback_query_handler(lambda c: c.data == "admtool:st", state="*")
async def tool_stages(callback: types.CallbackQuery):
    if not await _guard(callback):
        return
    await callback.answer()
    stages = await asyncio.to_thread(_stage_counts_sync)
    kb = InlineKeyboardMarkup(row_width=1)
    for k, (label, cnt) in stages.items():
        kb.add(InlineKeyboardButton(f"{label} — {cnt}", callback_data=f"admtool:stl:{k}:0"))
    await _show(callback, "📋 <b>Talabalar holati</b>\n\nOperator qo'ng'iroq qilib yo'naltiradigan bosqichlar:", _back(kb))


def _stage_page_sync(stage, page):
    close_old_connections()
    from base_app.membership import filter_by_stage
    from base_app.support import support_students
    qs = filter_by_stage(support_students(), stage).order_by('full_name')
    total = qs.count()
    return total, [(s.full_name, s.phone, s.phone2) for s in qs[page * 15:(page + 1) * 15]]


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("admtool:stl:"), state="*")
async def tool_stage_list(callback: types.CallbackQuery):
    if not await _guard(callback):
        return
    await callback.answer()
    _, _, stage, page = callback.data.split(":")
    page = int(page)
    from base_app.membership import STAGE_LABELS
    total, rows = await asyncio.to_thread(_stage_page_sync, stage, page)
    lines = [f"📋 <b>{STAGE_LABELS[stage]}</b> — {total} ta\n"]
    for i, (name, ph, ph2) in enumerate(rows, 1):
        lines.append(f"{page * 15 + i}. {html.escape(name)} — {html.escape(ph or '—')}"
                     f"{' / ' + html.escape(ph2) if ph2 else ''}")
    if not rows:
        lines.append("Bu bosqichda talaba yo'q.")
    kb = InlineKeyboardMarkup(row_width=2)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀", callback_data=f"admtool:stl:{stage}:{page - 1}"))
    if (page + 1) * 15 < total:
        nav.append(InlineKeyboardButton("▶", callback_data=f"admtool:stl:{stage}:{page + 1}"))
    if nav:
        kb.row(*nav)
    await _show(callback, "\n".join(lines), _back(kb, "admtool:st", "🔙 Holatlar"))
