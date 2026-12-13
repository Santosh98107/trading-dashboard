"""Counts which entry rule (gate) blocked a directional signal, candle by candle. LOGGING / DISPLAY ONLY: it never changes a signal.
Rows are one per (candle, blocker). Pure functions; the app wraps every call in try/except."""
import re
import pandas as pd

COLUMNS = ["Time", "Symbol", "TF", "Candle", "Lean", "Gate", "NBlockers", "Text", "Price", "ATR", "Fwd12", "MFE", "MAE", "Result"]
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


def rows_for(symbol, tf, candle, lean, reasons, now, price=None, atr=None):
    """Rows for one candle. Only when there is a directional lean and at least one blocker. `price` / `atr` are what the engine saw at that candle."""
    reasons = [r for r in (reasons or []) if str(r).strip()]
    if not reasons or str(lean) not in ("Bullish", "Bearish"):
        return []
    return [{"Time": str(now), "Symbol": symbol, "TF": tf, "Candle": str(candle), "Lean": lean,
             "Gate": classify(r)[0], "NBlockers": len(reasons), "Text": str(r)[:160],
             "Price": price, "ATR": atr, "Fwd12": None, "MFE": None, "MAE": None, "Result": ""} for r in reasons]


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


# ---------------------------------------------------------------------------------------------------------------------------------
# What did price do AFTER a block?  (display / logging only)
# For each blocked candle with a lean, look at the next `horizon` candles of the same symbol / timeframe:
#   Fwd12 = move of the close after `horizon` candles, in ATR, counted positive when it went the way of the lean
#   MFE / MAE = best / worst move inside the window, in ATR (high / low based)
#   Result = WORKED if +target_atr was touched before -stop_atr, FAILED if the stop came first (or both in one candle), NEITHER otherwise.
# It ignores costs, slippage and the app's real stop placement, so read it as "did price follow through", not as P&L.
# ---------------------------------------------------------------------------------------------------------------------------------
def _ist_naive(idx):
    idx = pd.DatetimeIndex(idx)
    return idx.tz_convert("Asia/Kolkata").tz_localize(None) if idx.tz is not None else idx


def _atr14(frame):
    h, l, c = frame["High"].astype(float), frame["Low"].astype(float), frame["Close"].astype(float)
    pc = c.shift(1)
    tr = pd.concat([(h - l), (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(14, min_periods=5).mean()


def resolve(df, frame, symbol, tf, horizon=12, target_atr=2.0, stop_atr=1.0):
    """Fill Fwd12 / MFE / MAE / Result for pending rows of this symbol and timeframe. Returns (df, number resolved). Never raises."""
    try:
        if df is None or df.empty or frame is None or getattr(frame, "empty", True) or not {"High", "Low", "Close"}.issubset(frame.columns):
            return df, 0
        d = df.copy()
        for col in COLUMNS:
            if col not in d.columns:
                d[col] = None
        d["Result"] = d["Result"].fillna("").astype(str)
        pend = d[(d["Symbol"].astype(str) == str(symbol)) & (d["TF"].astype(str) == str(tf)) & (d["Result"] == "")]
        if pend.empty:
            return d, 0
        pos_of = {str(t): i for i, t in enumerate(frame.index)}
        hi, lo, cl = frame["High"].astype(float).to_numpy(), frame["Low"].astype(float).to_numpy(), frame["Close"].astype(float).to_numpy()
        atr_s = _atr14(frame).to_numpy()
        n = 0
        for ix, r in pend.iterrows():
            i = pos_of.get(str(r["Candle"]))
            if i is None:
                continue                                        # candle is not in the loaded frame (older / other session): stays pending
            if i + horizon >= len(cl):
                continue                                        # not enough candles after it yet
            price = pd.to_numeric(r.get("Price"), errors="coerce")
            price = float(price) if pd.notna(price) else float(cl[i])
            atr = pd.to_numeric(r.get("ATR"), errors="coerce")
            atr = float(atr) if pd.notna(atr) and float(atr) > 0 else float(atr_s[i])
            if not (atr > 0):
                continue
            sign = 1.0 if str(r["Lean"]) == "Bullish" else -1.0
            res = "NEITHER"
            mfe = mae = 0.0
            for k in range(1, horizon + 1):
                fav = (hi[i + k] - price) / atr if sign > 0 else (price - lo[i + k]) / atr
                adv = (price - lo[i + k]) / atr if sign > 0 else (hi[i + k] - price) / atr
                mfe, mae = max(mfe, fav), max(mae, adv)
                if res == "NEITHER":
                    if adv >= stop_atr:
                        res = "FAILED"                          # stop first, also when one candle touches both (conservative)
                    elif fav >= target_atr:
                        res = "WORKED"
            d.at[ix, "Fwd12"] = round(sign * (cl[i + horizon] - price) / atr, 2)
            d.at[ix, "MFE"], d.at[ix, "MAE"], d.at[ix, "Result"] = round(mfe, 2), round(mae, 2), res
            n += 1
        return d, n
    except Exception:
        return df, 0


def forward_summary(df, min_n=20):
    """Per gate: resolved blocks, average follow-through, worked / failed share, and the same for blocks where that gate was the ONLY blocker."""
    cols = ["Gate", "Resolved", "Avg move (ATR)", "Worked %", "Failed %", "Only-blocker resolved", "Only-blocker avg move", "Only-blocker worked %", "Read"]
    try:
        if df is None or df.empty or "Result" not in df.columns:
            return pd.DataFrame(columns=cols)
        d = df[df["Result"].astype(str).isin(["WORKED", "FAILED", "NEITHER"])].copy()
        if d.empty:
            return pd.DataFrame(columns=cols)
        d["Fwd12"] = pd.to_numeric(d["Fwd12"], errors="coerce")
        d["NBlockers"] = pd.to_numeric(d["NBlockers"], errors="coerce").fillna(0)
        rows = []
        for gate, g in d.groupby("Gate"):
            o = g[g["NBlockers"] == 1]
            w, f = (g["Result"] == "WORKED").mean() * 100, (g["Result"] == "FAILED").mean() * 100
            avg = g["Fwd12"].mean()
            use = o if len(o) >= min_n else g
            uw, uf, ua = (use["Result"] == "WORKED").mean() * 100, (use["Result"] == "FAILED").mean() * 100, use["Fwd12"].mean()
            if len(use) < min_n:
                read = f"Too few ({len(use)} < {min_n})"
            elif ua >= 0.5 and uw > uf:
                read = "Price followed through: this block may be too strict"
            elif ua <= -0.3 or uf > uw + 10:
                read = "Price went against the lean: this block helped"
            else:
                read = "Unclear"
            rows.append({"Gate": gate, "Resolved": int(len(g)), "Avg move (ATR)": round(float(avg), 2), "Worked %": round(w, 1), "Failed %": round(f, 1),
                         "Only-blocker resolved": int(len(o)), "Only-blocker avg move": round(float(o["Fwd12"].mean()), 2) if len(o) else None,
                         "Only-blocker worked %": round((o["Result"] == "WORKED").mean() * 100, 1) if len(o) else None, "Read": read})
        return pd.DataFrame(rows).sort_values("Resolved", ascending=False).reset_index(drop=True)[cols]
    except Exception:
        return pd.DataFrame(columns=cols)
