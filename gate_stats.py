"""Counts which entry rule (gate) blocked a directional signal, candle by candle. LOGGING / DISPLAY ONLY: it never changes a signal.
Rows are one per (candle, blocker). Pure functions; the app wraps every call in try/except."""
import re
import pandas as pd

COLUMNS = ["Time", "Symbol", "TF", "Candle", "Lean", "Gate", "NBlockers", "Text", "Price", "ATR", "Fwd12", "MFE", "MAE", "Result", "RealR", "RealRes",
           "OptKey", "OptLabel", "OptEntry", "OptSL", "OptT1", "OptExp", "OptR", "OptRes", "OptBid", "OptAsk",
           "FullR", "FullRes", "FullExit", "FullStopFrac", "OptT2", "OptT3", "OptFullR", "OptFullRes", "OptFullExit", "OptStopFrac"]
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


def _opt_fields(opt):
    """Option contract the blocked signal would have bought (premium paper simulation). Empty when not logged in to Upstox."""
    o = opt or {}
    return {"OptKey": o.get("key", ""), "OptLabel": o.get("label", ""), "OptEntry": o.get("entry"), "OptSL": o.get("sl"), "OptT1": o.get("t1"),
            "OptExp": str(o.get("expiry", "") or ""), "OptR": None, "OptRes": "", "OptBid": o.get("bid"), "OptAsk": o.get("ask"),
            "FullR": None, "FullRes": "", "FullExit": "", "FullStopFrac": None, "OptT2": o.get("t2"), "OptT3": o.get("t3"),
            "OptFullR": None, "OptFullRes": "", "OptFullExit": "", "OptStopFrac": None}


def rows_for(symbol, tf, candle, lean, reasons, now, price=None, atr=None, opt=None):
    """Rows for one candle. Only when there is a directional lean and at least one blocker. `price` / `atr` are what the engine saw at that candle."""
    reasons = [r for r in (reasons or []) if str(r).strip()]
    if not reasons or str(lean) not in ("Bullish", "Bearish"):
        return []
    return [{"Time": str(now), "Symbol": symbol, "TF": tf, "Candle": str(candle), "Lean": lean,
             "Gate": classify(r)[0], "NBlockers": len(reasons), "Text": str(r)[:160],
             "Price": price, "ATR": atr, "Fwd12": None, "MFE": None, "MAE": None, "Result": "", "RealR": None, "RealRes": "", **_opt_fields(opt)} for r in reasons]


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
        d["RealR"] = pd.to_numeric(d["RealR"], errors="coerce")
        d["Price"] = pd.to_numeric(d["Price"], errors="coerce")
        d["ATR"] = pd.to_numeric(d["ATR"], errors="coerce")
        d["RealRes"] = d["RealRes"].fillna("").astype(str)
        pend = d[(d["Symbol"].astype(str) == str(symbol)) & (d["TF"].astype(str) == str(tf)) & ((d["Result"] == "") | d["RealR"].isna() | d["Price"].isna() | d["ATR"].isna())]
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
            # The app's REAL plan: risk R = max(ATR, 0.1% of price); stop = 1R, first target T1 = 2R (same formula as the live signal levels).
            R = max(atr, price * 0.001, 0.01)
            real_r, real_res = None, "TIME"
            for k in range(1, horizon + 1):
                fav_r = (hi[i + k] - price) / R if sign > 0 else (price - lo[i + k]) / R
                adv_r = (price - lo[i + k]) / R if sign > 0 else (hi[i + k] - price) / R
                if adv_r >= 1.0:
                    real_r, real_res = -1.0, "STOP"             # stop first, also when one candle touches both (conservative)
                    break
                if fav_r >= 2.0:
                    real_r, real_res = 2.0, "T1"
                    break
            if real_r is None:
                real_r = sign * (cl[i + horizon] - price) / R   # neither hit: closed at the end of the window
            d.at[ix, "RealR"], d.at[ix, "RealRes"] = round(float(real_r), 3), real_res
            if pd.isna(pd.to_numeric(r.get("Price"), errors="coerce")):
                d.at[ix, "Price"] = round(price, 2)             # rows saved before price / ATR were logged: store what was used, so costs can be worked out
            if pd.isna(pd.to_numeric(r.get("ATR"), errors="coerce")):
                d.at[ix, "ATR"] = round(atr, 4)
            d.at[ix, "Fwd12"] = round(sign * (cl[i + horizon] - price) / atr, 2)
            d.at[ix, "MFE"], d.at[ix, "MAE"], d.at[ix, "Result"] = round(mfe, 2), round(mae, 2), res
            n += 1
        return d, n
    except Exception:
        return df, 0


def _txt(v):
    t = "" if v is None else str(v)
    return "" if t.lower() in ("nan", "none", "nat") else t


def _naive_ist_ts(v):
    t = pd.Timestamp(v)
    return t.tz_convert("Asia/Kolkata").tz_localize(None) if t.tzinfo is not None else t


def pending_option_keys(df, symbol, tf, limit=6):
    """Option contracts whose premium path still has to be fetched for this symbol / timeframe (most recent first)."""
    try:
        if df is None or df.empty or "OptKey" not in df.columns:
            return []
        d = df[(df["Symbol"].astype(str) == str(symbol)) & (df["TF"].astype(str) == str(tf))]
        d = d[d["OptKey"].map(_txt) != ""]
        _full_pending = (d["OptFullRes"].map(_txt) == "") if "OptFullRes" in d.columns else False
        d = d[(d["OptRes"].map(_txt) == "") | _full_pending]
        keys = list(dict.fromkeys(d.sort_values("Candle", ascending=False)["OptKey"].map(_txt)))
        return keys[:limit]
    except Exception:
        return []


def resolve_option(df, frames, symbol, tf, horizon=12, today=None):
    """Premium version of the follow-through test, on the REAL option candles. For each blocked candle that has a logged contract:
    entry = premium at the block, stop = OptSL, first target = OptT1 (the live option plan's own levels), stop first if one candle touches both,
    otherwise closed at the close of the `horizon`-th option candle after the block. OptR is in R (1R = entry - stop). Returns (df, n resolved)."""
    try:
        if df is None or df.empty or "OptKey" not in df.columns:
            return df, 0
        d = df.copy()
        d["OptRes"] = d["OptRes"].map(_txt)
        d["OptR"] = pd.to_numeric(d["OptR"], errors="coerce")
        pend = d[(d["Symbol"].astype(str) == str(symbol)) & (d["TF"].astype(str) == str(tf)) & (d["OptKey"].map(_txt) != "") & (d["OptRes"] == "")]
        n = 0
        today = pd.Timestamp(today or pd.Timestamp.now(tz="Asia/Kolkata").date()).normalize().tz_localize(None)
        for ix, r in pend.iterrows():
            key = _txt(r["OptKey"])
            fr = (frames or {}).get(key)
            entry, sl, t1 = (pd.to_numeric(r.get(c), errors="coerce") for c in ("OptEntry", "OptSL", "OptT1"))
            if not (pd.notna(entry) and pd.notna(sl) and pd.notna(t1) and entry > sl > 0 and t1 > entry):
                d.at[ix, "OptRes"] = "NA"
                continue
            if fr is None or getattr(fr, "empty", True) or not {"High", "Low", "Close"}.issubset(fr.columns):
                exp = pd.to_datetime(_txt(r.get("OptExp")) or None, errors="coerce")
                if pd.notna(exp) and exp.normalize() < today:
                    d.at[ix, "OptRes"] = "NA"                      # contract expired and its candles are no longer available
                continue
            t = _naive_ist_ts(r["Candle"])
            idx = _ist_naive(fr.index)
            fwd = fr.loc[idx > t]
            if len(fwd) < horizon:
                continue                                           # not enough option candles after the block yet
            fwd = fwd.iloc[:horizon]
            R = float(entry - sl)
            res, gross = "TIME", None
            for hi, lo in zip(fwd["High"].astype(float), fwd["Low"].astype(float)):
                if lo <= sl:
                    res, gross = "STOP", -1.0
                    break
                if hi >= t1:
                    res, gross = "T1", float((t1 - entry) / R)
                    break
            if gross is None:
                gross = float((float(fwd["Close"].iloc[-1]) - entry) / R)
            d.at[ix, "OptR"], d.at[ix, "OptRes"] = round(gross, 3), res
            n += 1
        return d, n
    except Exception:
        return df, 0


def net_r(df, cost_bps=2.0, stop_slip_atr=0.0, mode="auto", opt_cost_pct=1.0, opt_stop_slip_pct=1.0, opt_fee_pct=0.35):
    """Per row: result in R AFTER costs.
    Index basis: 1R = the real stop distance; cost_bps per leg (entry + exit) of price; stop_slip_atr extra slippage (ATR) when the stop is hit.
    Premium basis (rows that carry a real option contract): 1R = entry premium - stop premium; opt_cost_pct per leg of the premium; opt_stop_slip_pct extra slippage when the stop is hit.
    Real spread: when the contract's bid and ask were logged (and look sane), the cost is the real bid-ask spread (buy at ask, sell at bid, relative to the LTP path)
    plus opt_fee_pct per leg for brokerage / STT / charges; otherwise the flat opt_cost_pct per leg is used (it includes an assumed spread).
    mode: 'index' = index only, 'premium' = premium only (others NaN), 'auto' = premium where a contract was logged, else index."""
    try:
        price = pd.to_numeric(df["Price"], errors="coerce")
        atr = pd.to_numeric(df["ATR"], errors="coerce")
        R = pd.concat([atr.fillna(0), price * 0.001, pd.Series(0.01, index=df.index)], axis=1).max(axis=1)
        gross = pd.to_numeric(df["RealR"], errors="coerce")
        cost_r = 2.0 * price * float(cost_bps) / 1e4 / R
        slip_r = (df["RealRes"].astype(str) == "STOP").astype(float) * float(stop_slip_atr) * atr.fillna(0) / R
        idx_net = gross - cost_r - slip_r
        if "OptR" not in df.columns or mode == "index":
            return idx_net
        entry = pd.to_numeric(df["OptEntry"], errors="coerce")
        sl = pd.to_numeric(df["OptSL"], errors="coerce")
        r1 = (entry - sl).where((entry - sl) > 0)
        og = pd.to_numeric(df["OptR"], errors="coerce")
        nan = pd.Series(float("nan"), index=df.index)
        bid = pd.to_numeric(df["OptBid"], errors="coerce") if "OptBid" in df.columns else nan
        ask = pd.to_numeric(df["OptAsk"], errors="coerce") if "OptAsk" in df.columns else nan
        real_sp = (bid > 0) & (ask >= bid) & ((ask - bid) <= 0.25 * entry)          # a 25%+ wide quote is not a usable fill price
        o_cost = (2.0 * entry * float(opt_cost_pct) / 100.0).where(~real_sp, (ask - bid) + 2.0 * entry * float(opt_fee_pct) / 100.0) / r1
        o_slip = (df["OptRes"].astype(str) == "STOP").astype(float) * entry * float(opt_stop_slip_pct) / 100.0 / r1
        opt_net = og - o_cost - o_slip
        if mode == "premium":
            return opt_net
        return opt_net.where(opt_net.notna(), idx_net)
    except Exception:
        return pd.Series(float("nan"), index=getattr(df, "index", None))


def forward_summary(df, min_n=20, cost_bps=None, stop_slip_atr=0.0, mode="auto", opt_cost_pct=1.0, opt_stop_slip_pct=1.0, opt_fee_pct=0.35,
                    method="simple", independent=False, exact=None, sig=None):
    """Per gate: resolved blocks, average follow-through, worked / failed share, and the same for blocks where that gate was the ONLY blocker."""
    cols = ["Gate", "Resolved", "Avg move (ATR)", "Worked %", "Failed %", "Only-blocker resolved", "Only-blocker avg move", "Only-blocker worked %", "Read"]
    net_cols = ["Net basis", "Net trades", "Net R per trade", "Net win %", "Only-blocker net R", "Net read"]
    if cost_bps is not None:
        cols = cols + net_cols
    try:
        if df is None or df.empty or "Result" not in df.columns:
            return pd.DataFrame(columns=cols)
        _has_opt = "OptR" in df.columns
        _ok = df["Result"].astype(str).isin(["WORKED", "FAILED", "NEITHER"])
        if _has_opt and cost_bps is not None:
            _ok = _ok | pd.to_numeric(df["OptR"], errors="coerce").notna()
        if cost_bps is not None and method == "real":
            for _c in ("FullR", "OptFullR"):
                if _c in df.columns:
                    _ok = _ok | pd.to_numeric(df[_c], errors="coerce").notna()
        d = df[_ok].copy()
        if d.empty:
            return pd.DataFrame(columns=cols)
        d["Fwd12"] = pd.to_numeric(d["Fwd12"], errors="coerce")
        d["NBlockers"] = pd.to_numeric(d["NBlockers"], errors="coerce").fillna(0)
        if cost_bps is not None:
            for _c, _dflt in (("RealR", None), ("RealRes", "")):
                if _c not in d.columns:
                    d[_c] = _dflt
            if method == "real":
                import trade_sim as _ts
                d["NetR"], d["_prem"], d["_exit"] = _ts.net_full(d, mode, cost_bps, stop_slip_atr, opt_cost_pct, opt_stop_slip_pct, opt_fee_pct, exact, sig)
            else:
                d["NetR"] = net_r(d, cost_bps, stop_slip_atr, mode, opt_cost_pct, opt_stop_slip_pct, opt_fee_pct)
                d["_prem"] = pd.to_numeric(d["OptR"], errors="coerce").notna() if "OptR" in d.columns else False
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
            row = {"Gate": gate, "Resolved": int(len(g)), "Avg move (ATR)": round(float(avg), 2), "Worked %": round(w, 1), "Failed %": round(f, 1),
                   "Only-blocker resolved": int(len(o)), "Only-blocker avg move": round(float(o["Fwd12"].mean()), 2) if len(o) else None,
                   "Only-blocker worked %": round((o["Result"] == "WORKED").mean() * 100, 1) if len(o) else None, "Read": read}
            if cost_bps is not None:
                gsel = g[g["NetR"].notna()]
                if method == "real" and independent and not gsel.empty:
                    import trade_sim as _ts
                    gsel = _ts.pick_independent(gsel)                        # one position at a time: overlapping blocks are not separate trades
                gn = gsel["NetR"]
                on = gsel[gsel["NBlockers"] == 1]["NetR"]
                npm = int(gsel["_prem"].sum())
                basis = f"Premium {npm} / Index {len(gn) - npm}" if mode != "index" else f"Index {len(gn)}"
                un = on if len(on) >= min_n else gn
                if gn.empty:
                    row.update({"Net basis": "-", "Net trades": 0, "Net R per trade": None, "Net win %": None, "Only-blocker net R": None, "Net read": "Not simulated yet (needs the candles loaded)"})
                else:
                    ua2 = float(un.mean())
                    if len(un) < min_n:
                        nread = f"Too few ({len(un)} < {min_n})"
                    elif ua2 >= 0.15:
                        nread = "Profitable after costs: this block may be too strict"
                    elif ua2 <= -0.05:
                        nread = "Loses after costs: this block helped"
                    else:
                        nread = "About break-even after costs"
                    row.update({"Net basis": basis, "Net trades": int(len(gn)), "Net R per trade": round(float(gn.mean()), 2), "Net win %": round(float((gn > 0).mean() * 100), 1),
                                "Only-blocker net R": round(float(on.mean()), 2) if len(on) else None, "Net read": nread})
            rows.append(row)
        return pd.DataFrame(rows).sort_values("Resolved", ascending=False).reset_index(drop=True)[cols]
    except Exception:
        return pd.DataFrame(columns=cols)
