from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def region_keyboard(regions) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(*[InlineKeyboardButton(text=r.name, callback_data=f"reg:{r.id}") for r in regions])
    return kb


def district_keyboard(districts) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(*[InlineKeyboardButton(text=d.name, callback_data=f"dist:{d.id}") for d in districts])
    kb.add(InlineKeyboardButton(text="⬅️ Orqaga", callback_data="dist:back"))
    return kb


def book_pick_keyboard(book, qty: int = 1) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=1)
    if book.is_sold_out:
        # style="danger" — qizil tugma (Bot API); bosilsa step_book ogohlantirish chiqaradi
        kb.row(InlineKeyboardButton(text="❌ Kitob tugagan", callback_data=f"book:{book.id}", style="danger"))
        return kb
    kb.row(
        InlineKeyboardButton(text="➖", callback_data=f"qty:{book.id}:dec"),
        InlineKeyboardButton(text=f"{qty} dona", callback_data="qty:noop"),
        InlineKeyboardButton(text="➕", callback_data=f"qty:{book.id}:inc"),
    )
    kb.row(InlineKeyboardButton(text="✅ Shu kitobni tanlash", callback_data=f"book:{book.id}"))
    return kb


def profile_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton(text="🗺 Viloyat", callback_data="edit:region"),
        InlineKeyboardButton(text="🏘 Tuman", callback_data="edit:district"),
        InlineKeyboardButton(text="👤 Ism", callback_data="edit:first_name"),
        InlineKeyboardButton(text="👤 Familya", callback_data="edit:last_name"),
        InlineKeyboardButton(text="📱 Telefon", callback_data="edit:phone"),
        InlineKeyboardButton(text="📱 Zahira telefon", callback_data="edit:phone2"),
    )
    return kb


def payment_keyboard(checkout_url: str, click_url: str, order_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton(text="💳 To'lash (Click)", url=click_url))
    kb.add(InlineKeyboardButton(text="💳 To'lash (Payme)", url=checkout_url))
    kb.add(InlineKeyboardButton(text="📚 Boshqa kitob tanlash", callback_data=f"newbook:{order_id}"))
    return kb
