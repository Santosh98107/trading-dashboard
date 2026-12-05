"""Money-flow indicators from FUTURES candles (the index itself has no volume): Money Flow Index, Chaikin Money Flow, Chaikin oscillator.
DISPLAY ONLY: nothing here touches the BUY / SELL score. Pure functions, never raise into the app.
"""
import numpy as np
import pandas as pd


def _num(df, col):
    return pd.to_numeric(df[col], errors="coerce")


def mfi(df, n=14):
    """Money Flow Index 0-100: RSI-like, but weighted by volume. Needs High, Low, Close, Volume."""
    tp = (_num(df, "High") + _num(df, "Low") + _num(df, "Close")) / 3.0
    raw = tp * _num(df, "Volume")
    up = raw.where(tp > tp.shift(1), 0.0)
    dn = raw.where(tp < tp.shift(1), 0.0)
    pos, neg = up.rolling(n).sum(), dn.rolling(n).sum()
    out = 100.0 - 100.0 / (1.0 + pos / neg.replace(0, np.nan))
    return out.where(neg > 0, np.where(pos > 0, 100.0, np.nan))


def _adl(df):
    h, l, c, v = _num(df, "High"), _num(df, "Low"), _num(df, "Close"), _num(df, "Volume")
    rng = (h - l).replace(0, np.nan)
    mfm = ((c - l) - (h - c)) / rng                   # +1 close at the high ... -1 close at the low
    return mfm.fillna(0.0) * v, v


def cmf(df, n=20):
    """Chaikin Money Flow -1..+1: share of volume that closed near the high (buying) minus near the low (selling) over n candles."""
    mfv, v = _adl(df)
    return mfv.rolling(n).sum() / v.rolling(n).sum().replace(0, np.nan)


def chaikin_osc(df, fast=3, slow=10):
    """Chaikin oscillator: EMA(fast) - EMA(slow) of the accumulation / distribution line. Above 0 and rising = buying is building."""
    mfv, _ = _adl(df)
    adl = mfv.cumsum()
    return adl.ewm(span=fast, adjust=False).mean() - adl.ewm(span=slow, adjust=False).mean()


def summary(fut, n_mfi=14, n_cmf=20, look=10):
    """Latest readings and a plain-language line, from a futures frame. {"available": False, "reason": ...} when it cannot be computed."""
    try:
        need = {"High", "Low", "Close", "Volume"}
        if fut is None or not isinstance(fut, pd.DataFrame) or not need <= set(fut.columns):
            return {"available": False, "reason": "No futures candles with volume"}
        f = fut.dropna(subset=["High", "Low", "Close"]).copy()
        f["Volume"] = _num(f, "Volume").fillna(0).clip(lower=0)
        if len(f) < max(n_cmf, n_mfi) + look or (f["Volume"] > 0).sum() < n_cmf:
            return {"available": False, "reason": "Not enough futures candles with volume yet"}
        m, c, o = mfi(f, n_mfi), cmf(f, n_cmf), chaikin_osc(f)
        mv, cv, ov = float(m.iloc[-1]), float(c.iloc[-1]), float(o.iloc[-1])
        if not (np.isfinite(mv) and np.isfinite(cv) and np.isfinite(ov)):
            return {"available": False, "reason": "Indicators are not defined for this data yet"}
        mfi_state = "Overbought (80+)" if mv >= 80 else "Oversold (20-)" if mv <= 20 else "Neutral"
        cmf_state = "Buying pressure" if cv >= 0.05 else "Selling pressure" if cv <= -0.05 else "Balanced"
        osc_rising = bool(ov > float(o.iloc[-4])) if len(o) > 4 else None
        osc_state = ("Buying building" if ov > 0 and osc_rising else "Buying fading" if ov > 0 else "Selling building" if not osc_rising else "Selling fading")
        pchg = float(f["Close"].iloc[-1] - f["Close"].iloc[-1 - look])
        cchg = float(c.iloc[-1] - c.iloc[-1 - look])
        div = None
        if pchg > 0 and cchg < 0 and cv < 0.05:
            div = "Bearish divergence: price is higher than %d candles ago but money flow is falling. The rise may not be backed by volume." % look
        elif pchg < 0 and cchg > 0 and cv > -0.05:
            div = "Bullish divergence: price is lower than %d candles ago but money flow is rising. The fall may not be backed by volume." % look
        votes = (1 if cv >= 0.05 else -1 if cv <= -0.05 else 0) + (1 if ov > 0 else -1) + (1 if mv >= 55 else -1 if mv <= 45 else 0)
        lean = "Buying side" if votes >= 2 else "Selling side" if votes <= -2 else "Mixed"
        return {"available": True, "mfi": mv, "cmf": cv, "chaikin": ov, "mfi_state": mfi_state, "cmf_state": cmf_state, "osc_state": osc_state,
                "divergence": div, "lean": lean, "bars": int(len(f))}
    except Exception as exc:
        return {"available": False, "reason": f"Money flow failed: {type(exc).__name__}"}
