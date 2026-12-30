"""To'lov toifalari (hamma sahifada bir xil): 50% dan kam / 50% va undan ko'p / to'liq."""

BAND_LABELS = {
    'under50': "50% dan kam",
    'over50': "50% va undan ko'p",
    'full': "To'liq",
}


def percent(paid, total) -> float:
    return (paid or 0) * 100 / total if total else 0.0


def band(paid, total):
    """→ 'under50' | 'over50' | 'full' (reja yo'q / narx 0 bo'lsa None)."""
    if not total:
        return None
    if paid >= total:
        return 'full'
    if paid * 2 >= total:
        return 'over50'
    return 'under50'


def is_overpaid(paid, total) -> bool:
    return bool(total) and paid > total
