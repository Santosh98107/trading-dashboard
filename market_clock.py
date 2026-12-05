"""Opening price, previous close, gap and market state for the Dashboard. DISPLAY ONLY. Pure functions, never raise into the app."""
import math
import pandas as pd


def _num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def _ist_naive_index(data):
    idx = pd.DatetimeIndex(data.index)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
    return idx


def day_summary(data):
    """From the candle frame: the latest trading day's open / high / low, the previous day's close and the gap.
    Returns {"available": False, "reason": ...} when the frame cannot answer."""
    try:
        if data is None or getattr(data, "empty", True) or not {"Open", "High", "Low", "Close"}.issubset(data.columns):
            return {"available": False, "reason": "no candles"}
        idx = _ist_naive_index(data)
        dates = pd.Series(idx.normalize(), index=range(len(idx)))
        last_day = dates.iloc[-1]
        today = (dates == last_day).to_numpy()
        day = data.iloc[today]
        prev_mask = (dates < last_day).to_numpy()
        prev_close = _num(data["Close"].iloc[prev_mask].iloc[-1]) if prev_mask.any() else None
        op = _num(day["Open"].iloc[0])
        gap = gap_pct = None
        if op is not None and prev_close:
            gap = op - prev_close
            gap_pct = gap / prev_close * 100.0
        return {"available": True, "date": last_day.date(), "open": op, "high": _num(day["High"].max()), "low": _num(day["Low"].min()),
                "prev_close": prev_close, "gap": gap, "gap_pct": gap_pct, "first_candle": str(idx[today][0]), "candles_today": int(today.sum())}
    except Exception as exc:
        return {"available": False, "reason": type(exc).__name__}


def state_text(session, data, now):
    """Plain label: 'LIVE', 'PRE-OPEN', 'CLOSED' plus a delay warning when the market is open but the newest candle is old.
    `session` is the app's market_session_status() dict; `now` is IST naive."""
    try:
        code = str((session or {}).get("code", "closed"))
        label = str((session or {}).get("label", ""))
        if code == "open":
            try:
                last = _ist_naive_index(data)[-1]
                late = (now - last).total_seconds() / 60.0
                if late > 6:
                    return "LIVE (data delayed)", f"{label}. Newest candle is {late:.0f} min old."
            except Exception:
                pass
            return "LIVE", label
        if code == "pre_open":
            return "PRE-OPEN", label
        return "CLOSED", label
    except Exception:
        return "UNKNOWN", ""
