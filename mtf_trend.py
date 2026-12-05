"""Multi-timeframe trend label that also looks at where PRICE is, not only EMA20 vs EMA50.

Old rule (still used when the switch is OFF): EMA20 > EMA50 = Bullish. EMA lines lag, so after a sharp fall the table kept
saying Bullish on every timeframe while price was already below EMA20, EMA50 and EMA200.
New rule: a timeframe counts as Bullish only if EMA20 > EMA50 AND price is above EMA20 (mirror for Bearish).
If the two disagree it is "Neutral" (turning) and adds NO point to either side.
Pure functions, never raise into the app.
"""
import math

BULL, BEAR, NEUT, NA = "🟢 Bullish", "🔴 Bearish", "⚪ Neutral", "⚪ N/A"


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def classify(ema20, ema50, close, price_check=True):
    """Return (label, note). label always contains Bullish / Bearish / Neutral / N/A so the app's counters keep working."""
    e20, e50, c = _f(ema20), _f(ema50), _f(close)
    if e20 is None or e50 is None:
        return NA, ""
    base = BULL if e20 > e50 else BEAR if e20 < e50 else NEUT
    if c is None or e20 == 0:
        return base, ""
    gap = (c - e20) / e20 * 100.0
    side = "above" if c > e20 else "below" if c < e20 else "on"
    note = f"price {side} EMA20 ({gap:+.2f}%)"
    if not price_check:
        return base, note
    if base == BULL and c < e20:
        return NEUT, note + "; EMA says up but price has fallen under EMA20"
    if base == BEAR and c > e20:
        return NEUT, note + "; EMA says down but price has risen over EMA20"
    return base, note
