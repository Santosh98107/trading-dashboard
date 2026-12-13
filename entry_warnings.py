"""Heads-up when an entry is stretched (overbought BUY / oversold SELL, or price far from EMA20). WARNING TEXT ONLY: it never blocks or changes a signal.
Pure function, never raises into the app."""
import math


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def stretch_warnings(side, rsi, price, ema20, atr, rsi_hi=68.0, rsi_lo=32.0, stretch_atr=3.0):
    """List of short warning strings for a BUY or SELL entry (empty list = nothing stretched)."""
    out = []
    try:
        side = str(side).upper()
        r, p, e, a = _f(rsi), _f(price), _f(ema20), _f(atr)
        if side == "BUY":
            if r is not None and r >= rsi_hi:
                out.append(f"RSI is {r:.0f} (overbought, {rsi_hi:.0f} or more): buying after a run-up has often ended as a fake breakout or late entry. Consider waiting for a pullback.")
            if None not in (p, e, a) and a > 0 and (p - e) / a >= stretch_atr:
                out.append(f"Price is {(p - e) / a:.1f} ATR above EMA20 (stretched, {stretch_atr:.1f} or more): the entry is far from its average.")
        elif side == "SELL":
            if r is not None and r <= rsi_lo:
                out.append(f"RSI is {r:.0f} (oversold, {rsi_lo:.0f} or less): selling after a fall risks a bounce. Consider waiting for a pullback.")
            if None not in (p, e, a) and a > 0 and (e - p) / a >= stretch_atr:
                out.append(f"Price is {(e - p) / a:.1f} ATR below EMA20 (stretched, {stretch_atr:.1f} or more): the entry is far from its average.")
    except Exception:
        return []
    return out
