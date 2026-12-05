"""Counts which entry rule (gate) blocked a directional signal, candle by candle. LOGGING / DISPLAY ONLY: it never changes a signal.
Rows are one per (candle, blocker). Pure functions; the app wraps every call in try/except."""
import re
import pandas as pd

COLUMNS = ["Time", "Symbol", "TF", "Candle", "Lean", "Gate", "NBlockers", "Text"]
MAX_ROWS = 6000

# (gate name, regex, depends on EMA20 / EMA lines?)
GATES = [
    ("MTF alignment (needs 2 timeframes)", r"MTF alignment", True),
    ("MTF / higher-timeframe conflict", r"Higher-timeframe/MTF direction conflicts", True),
    ("Anti-chase (price far from EMA20)", r"Anti-chase", True),
    ("Trend structure votes", r"Trend structure incomplete", True),
    ("Score not separated enough", r"Directional score is not sufficiently separated|mixed; no directional edge", False),
    ("Momentum missing", r"Momentum confirmation missing", False),
    ("ADX too low", r"ADX .* below mandatory", False),
    ("Liquidity sweep trap", r"Liquidity sweep", False),
    ("Futures OI (covering / unwinding)", r"Short covering|Long unwinding", False),
    ("Sideways without breakout", r"Sideways regime", False),
    ("Session / gap / news filter", r"Session|session|gap filter|news|News", False),
    ("Macro backdrop", r"macro backdrop", False),
    ("Too close to support / resistance", r"too close to the prior", False),
    ("Live edge / meta / learning gate", r"Live edge gate|Meta|meta|similar|loss rate", False),
]


def classify(text):
    t = str(text or "")
    for name, rx, ema in GATES:
        if re.search(rx, t):
            return name, ema
    return "Other", False


def rows_for(symbol, tf, candle, lean, reasons, now):
    """Rows for one candle. Only when there is a directional lean and at least one blocker."""
    reasons = [r for r in (reasons or []) if str(r).strip()]
    if not reasons or str(lean) not in ("Bullish", "Bearish"):
        return []
    return [{"Time": str(now), "Symbol": symbol, "TF": tf, "Candle": str(candle), "Lean": lean,
             "Gate": classify(r)[0], "NBlockers": len(reasons), "Text": str(r)[:160]} for r in reasons]


def append(existing, new_rows):
    """Add rows (de-duplicated per symbol / tf / candle / gate text) and keep the file bounded."""
    base = existing if isinstance(existing, pd.DataFrame) and not existing.empty else pd.DataFrame(columns=COLUMNS)
    if not new_rows:
        return base, False
    add = pd.DataFrame(new_rows, columns=COLUMNS)
    key = ["Symbol", "TF", "Candle", "Text"]
    if not base.empty and not base.merge(add[key].drop_duplicates(), on=key, how="inner").empty:
        keep = ~add.set_index(key).index.isin(base.set_index(key).index)
        add = add[keep]
        if add.empty:
            return base, False
    out = pd.concat([base, add], ignore_index=True).tail(MAX_ROWS)
    return out, True


def summary(df):
    """Per gate: candles blocked, share of blocked candles, candles where it was the ONLY blocker, EMA-dependent flag."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["Gate", "Candles blocked", "Share %", "Only blocker", "Uses EMA lines"])
    d = df.copy()
    d["NBlockers"] = pd.to_numeric(d["NBlockers"], errors="coerce").fillna(0)
    d["cid"] = d["Symbol"].astype(str) + "|" + d["TF"].astype(str) + "|" + d["Candle"].astype(str)
    total = d["cid"].nunique()
    rows = []
    for gate, g in d.groupby("Gate"):
        n = g["cid"].nunique()
        only = g[g["NBlockers"] == 1]["cid"].nunique()
        ema = any(name == gate and flag for name, _, flag in GATES)
        rows.append({"Gate": gate, "Candles blocked": n, "Share %": round(100.0 * n / max(total, 1), 1), "Only blocker": only, "Uses EMA lines": "Yes" if ema else "No"})
    return pd.DataFrame(rows).sort_values(["Candles blocked", "Only blocker"], ascending=False).reset_index(drop=True)


def ema_share(df):
    """Share of blocked candles where an EMA-based gate was the only blocker (the 'EMA is killing my trades' number)."""
    if df is None or df.empty:
        return None
    d = df.copy()
    d["NBlockers"] = pd.to_numeric(d["NBlockers"], errors="coerce").fillna(0)
    d["cid"] = d["Symbol"].astype(str) + "|" + d["TF"].astype(str) + "|" + d["Candle"].astype(str)
    ema_names = {n for n, _, f in GATES if f}
    only = d[d["NBlockers"] == 1]
    return round(100.0 * only[only["Gate"].isin(ema_names)]["cid"].nunique() / max(d["cid"].nunique(), 1), 1)
