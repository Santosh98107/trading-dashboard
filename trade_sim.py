"""Replays a blocked signal as a REAL paper trade, with the dashboard's own exit rules. DISPLAY / TEST ONLY: it never places or changes anything.

Rules copied from the live auto-exit (risk_manager.auto_paper_trade_exit), default settings:
  * stop = 1R (R = max(ATR, 0.1% of price)); targets T1 / T2 / T3 = 2R / 3R / 4R
  * scale out 34% at T1, 33% at T2, the rest at T3
  * after T1 the stop moves to entry, after T2 to T1, and from T1 a trailing stop follows the best price at a gap of 1 ATR
  * a candle that touches the stop and a target: the stop wins (conservative); a gap through the stop fills at the open
  * the trade is held until it is stopped, reaches T3, or the trading day ends (then closed at the last candle's close)
Options use the same shape on the real premium candles with the option plan's stop / targets (trailing gap = 1/1.5 of the stop distance).
Pure functions; the app wraps every call in try/except."""
import pandas as pd

FRACS = (0.34, 0.33)            # T1, T2 scale-out shares; the remainder leaves at T3
NEW_COLUMNS = ["FullR", "FullRes", "FullExit", "FullStopFrac", "OptT2", "OptT3", "OptFullR", "OptFullRes", "OptFullExit", "OptStopFrac",
               "FullCfg", "FullEntry", "FullRunit", "FullLegs", "OptFullCfg", "OptFullEntry", "OptFullRunit", "OptFullLegs", "OptLot"]


def _txt(v):
    t = "" if v is None else str(v)
    return "" if t.lower() in ("nan", "none", "nat") else t


def _num(v):
    return pd.to_numeric(v, errors="coerce")


def _ts(v):
    t = pd.Timestamp(v)
    return t.tz_convert("Asia/Kolkata").tz_localize(None) if t.tzinfo is not None else t


def _naive(idx):
    idx = pd.DatetimeIndex(idx)
    return idx.tz_convert("Asia/Kolkata").tz_localize(None) if idx.tz is not None else idx


def simulate_trade(sign, entry, stop, targets, trail_gap, opens, highs, lows, closes):
    """Walk the candles after the entry. sign +1 long / -1 short (options are always +1). Returns
    {'gross_r': result in R before costs, 'res': STOP | TRAIL | T3 | DAY END, 'exit_pos': candle position of the last exit, 'stop_frac': share that left on a stop}."""
    R = abs(float(entry) - float(stop))
    if not (R > 0) or len(closes) == 0:
        return None
    t1, t2, t3 = (float(x) for x in targets[:3])
    rem, pnl, stop_frac = 1.0, 0.0, 0.0
    legs = []                                                              # (share, price) of every executed exit order
    trail, t1_hit, t2_hit = float(stop), False, False
    res, exit_pos = "DAY END", len(closes) - 1
    n = len(closes)
    for k in range(n):
        o, h, l = float(opens[k]), float(highs[k]), float(lows[k])
        eff = max(float(stop), trail) if sign > 0 else min(float(stop), trail)
        hit = (l <= eff) if sign > 0 else (h >= eff)
        if hit:                                                            # stop is checked first: the conservative order inside one candle
            fill = min(eff, o) if sign > 0 else max(eff, o)                # a gap through the stop fills at the open
            pnl += rem * sign * (fill - entry)
            legs.append((rem, fill))
            stop_frac += rem
            rem, res, exit_pos = 0.0, ("TRAIL" if t1_hit else "STOP"), k
            break
        fav = h if sign > 0 else l
        for flag, tgt, frac in (("t1", t1, FRACS[0]), ("t2", t2, FRACS[1]), ("t3", t3, None)):
            if flag == "t1" and t1_hit or flag == "t2" and t2_hit:
                continue
            if (fav >= tgt) if sign > 0 else (fav <= tgt):
                q = rem if frac is None else min(frac, rem)
                pnl += q * sign * (tgt - entry)
                legs.append((q, tgt))
                rem -= q
                if flag == "t1":
                    t1_hit = True
                    trail = max(trail, entry) if sign > 0 else min(trail, entry)        # protect the rest at entry
                elif flag == "t2":
                    t2_hit = True
                    trail = max(trail, t1) if sign > 0 else min(trail, t1)              # then at T1
                else:
                    rem, res, exit_pos = 0.0, "T3", k
        if rem <= 1e-9:
            rem, res, exit_pos = 0.0, "T3", k
            break
        if t1_hit:                                                         # trailing stop follows the best price reached, from the next candle on
            cand = fav - trail_gap if sign > 0 else fav + trail_gap
            trail = max(trail, cand) if sign > 0 else min(trail, cand)
    if rem > 1e-9:
        pnl += rem * sign * (float(closes[-1]) - entry)
        legs.append((rem, float(closes[-1])))
        res, exit_pos = "DAY END", n - 1
    return {"gross_r": pnl / R, "res": res, "exit_pos": exit_pos, "stop_frac": stop_frac, "legs": legs, "runit": R}


def _day_complete(idx, t):
    """True when the candle list already covers the whole trading day of time t (a later day exists, or the last candle is near the close)."""
    if len(idx) == 0:
        return False
    last = idx.max()
    return last.normalize() > t.normalize() or (last.normalize() == t.normalize() and last.hour * 60 + last.minute >= 15 * 60 + 10)


def _cfg(cfg):
    c = {"next_open": False, "slip_atr": 0.0, "squareoff": ""}
    c.update(cfg or {})
    return c


def cfg_sig(cfg):
    c = _cfg(cfg)
    return f"v2|{int(bool(c['next_open']))}|{float(c['slip_atr']):g}|{c['squareoff']}"


def _forward(frame, t, squareoff=""):
    idx = _naive(frame.index)
    if not _day_complete(idx, t):
        return None, "wait"
    mask = (idx > t) & (idx.normalize() == t.normalize())
    if squareoff:
        try:
            hh, mm = (int(x) for x in str(squareoff).split(":")[:2])
            mask = mask & (idx.hour * 60 + idx.minute < hh * 60 + mm)           # candles that start before the broker's square-off time
        except Exception:
            pass
    fwd = frame.loc[mask]
    return (fwd, "ok") if len(fwd) else (None, "none")


def _legs_text(legs):
    return ";".join(f"{q:.4f}@{p:.4f}" for q, p in legs)


def _legs_parse(txt):
    out = []
    for part in _txt(txt).split(";"):
        if "@" in part:
            q, p = part.split("@")
            out.append((float(q), float(p)))
    return out


def _ensure(d):
    for c in NEW_COLUMNS:
        if c not in d.columns:
            d[c] = None
    return d


def resolve_full(df, frame, symbol, tf, cfg=None):
    """Replay each blocked candle of this symbol / timeframe as a real trade on the index candles. Needs Price and ATR on the row (resolve() fills them
    for old rows). cfg: next_open (the order fills at the open of the NEXT candle, not the signal candle's close), slip_atr (adverse fill slippage in ATR),
    squareoff 'HH:MM' (broker intraday auto square-off). A row is replayed again when cfg changes. Returns (df, rows done). Never raises."""
    try:
        if df is None or df.empty or frame is None or getattr(frame, "empty", True) or not {"Open", "High", "Low", "Close"}.issubset(frame.columns):
            return df, 0
        c, sig = _cfg(cfg), cfg_sig(cfg)
        d = _ensure(df.copy())
        d["FullRes"] = d["FullRes"].map(_txt)
        d["FullCfg"] = d["FullCfg"].map(_txt)
        pend = d[(d["Symbol"].astype(str) == str(symbol)) & (d["TF"].astype(str) == str(tf)) & ((d["FullRes"] == "") | (d["FullCfg"] != sig))]
        n = 0
        for ix, r in pend.iterrows():
            price, atr = _num(r.get("Price")), _num(r.get("ATR"))
            if not (pd.notna(price) and pd.notna(atr) and price > 0 and atr > 0):
                continue
            fwd, why = _forward(frame, _ts(r["Candle"]), c["squareoff"])
            if why == "wait":
                continue
            if fwd is None:
                d.at[ix, "FullRes"], d.at[ix, "FullCfg"] = "NA", sig
                continue
            sign = 1.0 if str(r["Lean"]) == "Bullish" else -1.0
            opens = fwd["Open"].astype(float).to_numpy()
            entry = (float(opens[0]) + sign * float(c["slip_atr"]) * float(atr)) if c["next_open"] else float(price)
            R = max(float(atr), entry * 0.001, 0.01)
            stop = entry - sign * R
            tg = [entry + sign * m * R for m in (2.0, 3.0, 4.0)]
            sim = simulate_trade(sign, entry, float(stop), tg, max(float(atr), entry * 0.0005, 0.01),
                                 opens, fwd["High"].astype(float).to_numpy(), fwd["Low"].astype(float).to_numpy(), fwd["Close"].astype(float).to_numpy())
            if sim is None:
                d.at[ix, "FullRes"], d.at[ix, "FullCfg"] = "NA", sig
                continue
            d.at[ix, "FullR"], d.at[ix, "FullRes"] = round(sim["gross_r"], 3), sim["res"]
            d.at[ix, "FullExit"], d.at[ix, "FullStopFrac"] = str(_naive(fwd.index)[sim["exit_pos"]]), round(sim["stop_frac"], 3)
            d.at[ix, "FullCfg"], d.at[ix, "FullEntry"], d.at[ix, "FullRunit"] = sig, round(entry, 4), round(sim["runit"], 4)
            d.at[ix, "FullLegs"] = _legs_text(sim["legs"])
            n += 1
        return d, n
    except Exception:
        return df, 0


def resolve_option_full(df, frames, symbol, tf, today=None, cfg=None):
    """Same replay on the REAL option premium candles of the contract logged at the block (stop / T1 / T2 / T3 from the option plan, kept parallel to the fill price).
    next_open: the order fills at the open of the next option candle instead of the premium seen at the block. Old rows without T2 / T3 use
    T2 = entry + 1.5 x (T1 - entry), T3 = entry + 2 x (T1 - entry). Returns (df, rows done). Never raises."""
    try:
        if df is None or df.empty or "OptKey" not in df.columns:
            return df, 0
        c, sig = _cfg(cfg), cfg_sig(cfg)
        d = _ensure(df.copy())
        d["OptFullRes"] = d["OptFullRes"].map(_txt)
        d["OptFullCfg"] = d["OptFullCfg"].map(_txt)
        pend = d[(d["Symbol"].astype(str) == str(symbol)) & (d["TF"].astype(str) == str(tf)) & (d["OptKey"].map(_txt) != "")
                 & ((d["OptFullRes"] == "") | (d["OptFullCfg"] != sig))]
        today = pd.Timestamp(today or pd.Timestamp.now(tz="Asia/Kolkata").date()).normalize().tz_localize(None)
        n = 0
        for ix, r in pend.iterrows():
            fr = (frames or {}).get(_txt(r["OptKey"]))
            e, sl, t1 = _num(r.get("OptEntry")), _num(r.get("OptSL")), _num(r.get("OptT1"))
            if not (pd.notna(e) and pd.notna(sl) and pd.notna(t1) and e > sl > 0 and t1 > e):
                d.at[ix, "OptFullRes"], d.at[ix, "OptFullCfg"] = "NA", sig
                continue
            t2, t3 = _num(r.get("OptT2")), _num(r.get("OptT3"))
            if not (pd.notna(t2) and pd.notna(t3) and t1 < t2 < t3):
                t2, t3 = e + 1.5 * (t1 - e), e + 2.0 * (t1 - e)
            if fr is None or getattr(fr, "empty", True) or not {"Open", "High", "Low", "Close"}.issubset(fr.columns):
                exp = pd.to_datetime(_txt(r.get("OptExp")) or None, errors="coerce")
                if pd.notna(exp) and exp.normalize() < today:
                    d.at[ix, "OptFullRes"], d.at[ix, "OptFullCfg"] = "NA", sig
                continue
            fwd, why = _forward(fr, _ts(r["Candle"]), c["squareoff"])
            if why == "wait":
                continue
            if fwd is None:
                d.at[ix, "OptFullRes"], d.at[ix, "OptFullCfg"] = "NA", sig
                continue
            opens = fwd["Open"].astype(float).to_numpy()
            shift = (float(opens[0]) - float(e)) if c["next_open"] else 0.0       # levels stay parallel to the actual fill
            e2, sl2, lv = float(e) + shift, float(sl) + shift, [float(t1) + shift, float(t2) + shift, float(t3) + shift]
            if not (e2 > sl2 > 0):
                d.at[ix, "OptFullRes"], d.at[ix, "OptFullCfg"] = "NA", sig
                continue
            sim = simulate_trade(1.0, e2, sl2, lv, max((e2 - sl2) / 1.5, e2 * 0.0005),
                                 opens, fwd["High"].astype(float).to_numpy(), fwd["Low"].astype(float).to_numpy(), fwd["Close"].astype(float).to_numpy())
            if sim is None:
                d.at[ix, "OptFullRes"], d.at[ix, "OptFullCfg"] = "NA", sig
                continue
            d.at[ix, "OptFullR"], d.at[ix, "OptFullRes"] = round(sim["gross_r"], 3), sim["res"]
            d.at[ix, "OptFullExit"], d.at[ix, "OptStopFrac"] = str(_naive(fwd.index)[sim["exit_pos"]]), round(sim["stop_frac"], 3)
            d.at[ix, "OptFullCfg"], d.at[ix, "OptFullEntry"], d.at[ix, "OptFullRunit"] = sig, round(e2, 4), round(sim["runit"], 4)
            d.at[ix, "OptFullLegs"] = _legs_text(sim["legs"])
            n += 1
        return d, n
    except Exception:
        return df, 0


def _exact_cost_r(df, prefix, kind, exact):
    """Charges in R for each row: qty = risk_rupees / (stop distance per unit), then real_costs on the buy order and every sell order (scale-outs pay brokerage each)."""
    import real_costs as rc
    risk = float(exact.get("risk_rupees", 1000.0))
    rates = exact.get("rates")
    out = []
    for _, r in df.iterrows():
        try:
            entry, runit = float(_num(r.get(prefix + "Entry"))), float(_num(r.get(prefix + "Runit")))
            legs = _legs_parse(r.get(prefix + "Legs"))
            if not (entry > 0 and runit > 0 and legs):
                out.append(float("nan"))
                continue
            qty = risk / runit
            out.append(rc.round_trip_charges(kind, entry * qty, [q * qty * p for q, p in legs], rates) / risk)
        except Exception:
            out.append(float("nan"))
    return pd.Series(out, index=df.index)


def net_full(df, mode="auto", cost_bps=2.0, stop_slip_atr=0.1, opt_cost_pct=1.0, opt_stop_slip_pct=1.0, opt_fee_pct=0.35, exact=None, sig=None):
    """Per row, the real-trade result in R after costs. Returns (net R, uses_premium flag, exit time).
    Index: cost_bps on each leg of the price, plus stop_slip_atr (in ATR) on the share that left on a stop.
    Premium: real bid-ask spread + opt_fee_pct per leg when logged and sane, else opt_cost_pct per leg; plus opt_stop_slip_pct on the stop share.
    mode: 'index', 'premium' (rows without a contract stay empty) or 'auto' (premium where available, else index).
    exact: {'rates': real_costs rates, 'risk_rupees': Rs risked per trade, 'spread_pct': assumed full bid-ask spread in % of premium} replaces the flat costs with the real
    Indian charges (brokerage per executed order, STT, exchange, SEBI, stamp, GST) for a position sized so that 1R = risk_rupees. Index trades are costed as futures."""
    nan = pd.Series(float("nan"), index=df.index)

    def col(name):
        return _num(df[name]) if name in df.columns else nan
    price, atr = col("Price"), col("ATR")
    R = pd.concat([atr.fillna(0), price * 0.001, pd.Series(0.01, index=df.index)], axis=1).max(axis=1)
    idx_net = col("FullR") - 2.0 * price * float(cost_bps) / 1e4 / R - col("FullStopFrac").fillna(0) * float(stop_slip_atr) * atr.fillna(0) / R
    if exact:
        idx_net = col("FullR") - _exact_cost_r(df, "Full", "future", exact) - col("FullStopFrac").fillna(0) * float(stop_slip_atr) * atr.fillna(0) / R
    if sig is not None:                                                 # only rows replayed with the CURRENT realism settings count
        same = (df["FullCfg"].map(_txt) == sig) if "FullCfg" in df.columns else pd.Series(False, index=df.index)
        idx_net = idx_net.where(same)
    idx_exit = pd.to_datetime(df["FullExit"].map(_txt).replace("", None), errors="coerce") if "FullExit" in df.columns else pd.Series(pd.NaT, index=df.index)
    prem = pd.Series(False, index=df.index)
    if mode == "index" or "OptFullR" not in df.columns:
        return idx_net, prem, idx_exit
    e, sl = col("OptEntry"), col("OptSL")
    r1 = (e - sl).where((e - sl) > 0)
    bid, ask = col("OptBid"), col("OptAsk")
    real_sp = (bid > 0) & (ask >= bid) & ((ask - bid) <= 0.25 * e)
    o_cost = (2.0 * e * float(opt_cost_pct) / 100.0).where(~real_sp, (ask - bid) + 2.0 * e * float(opt_fee_pct) / 100.0) / r1
    opt_net = col("OptFullR") - o_cost - col("OptStopFrac").fillna(0) * e * float(opt_stop_slip_pct) / 100.0 / r1
    if exact:
        spread_r = pd.Series(float("nan"), index=df.index)
        asm = float(exact.get("spread_pct", 1.0))
        full_sp = pd.Series(float("nan"), index=df.index).where(~real_sp, ask - bid)
        spread_r = (full_sp.fillna(e * asm / 100.0)) / r1                       # real quote spread when logged, else the assumed % of premium
        opt_net = (col("OptFullR") - _exact_cost_r(df, "OptFull", "option", exact) - spread_r
                   - col("OptStopFrac").fillna(0) * e * float(opt_stop_slip_pct) / 100.0 / r1)
    if sig is not None:
        opt_net = opt_net.where((df["OptFullCfg"].map(_txt) == sig) if "OptFullCfg" in df.columns else pd.Series(False, index=df.index))
    opt_exit = pd.to_datetime(df["OptFullExit"].map(_txt).replace("", None), errors="coerce")
    prem = opt_net.notna()
    if mode == "premium":
        return opt_net, prem, opt_exit
    return opt_net.where(prem, idx_net), prem, opt_exit.where(prem, idx_exit)


def pick_trades(rows, one_at_a_time=True, max_per_day=0, daily_loss_r=0.0, cooldown_min=0.0, net_col="NetR", exit_col="_exit"):
    """Walk the replayed trades in time order and keep only those the dashboard's own risk rules would have allowed:
    one position at a time per symbol / timeframe, a cooldown after each exit, a maximum number of trades per day, and no new trade once the day's closed trades
    have lost `daily_loss_r` R. 0 = that rule is off. Needs Symbol, TF, Candle, the net result and the exit time."""
    if rows is None or rows.empty:
        return rows
    r = rows.copy()
    r["_t"] = r["Candle"].map(_ts)
    keep, last_exit, taken = [], {}, []                       # taken: (day, exit time, net R)
    per_day = {}
    for ix, row in r.sort_values("_t").iterrows():
        t, key, day = row["_t"], (row["Symbol"], row["TF"]), row["_t"].normalize()
        le = last_exit.get(key)
        if one_at_a_time and le is not None and t < le:
            continue
        if cooldown_min and le is not None and t < le + pd.Timedelta(minutes=float(cooldown_min)):
            continue
        if max_per_day and per_day.get(day, 0) >= int(max_per_day):
            continue
        if daily_loss_r and sum(x[2] for x in taken if x[0] == day and x[1] <= t) <= -float(daily_loss_r):
            continue
        keep.append(ix)
        ex = row[exit_col]
        last_exit[key] = ex if pd.notna(ex) else t
        per_day[day] = per_day.get(day, 0) + 1
        try:
            nv = float(row[net_col])
        except Exception:
            nv = 0.0                                        # no result column (one-at-a-time use only)
        taken.append((day, ex if pd.notna(ex) else t, nv))
    return rows.loc[keep]


def pick_independent(rows, exit_col="_exit"):
    """One position at a time only (no other rule)."""
    return pick_trades(rows, True, 0, 0.0, 0.0, "NetR", exit_col)


def _unique_candles(df):
    d = df.copy()
    d["_cid"] = d["Symbol"].astype(str) + "|" + d["TF"].astype(str) + "|" + d["Candle"].astype(str)
    return d.drop_duplicates("_cid")


def _read(n, avg, min_n):
    if n < min_n:
        return f"Too few ({n} < {min_n})"
    return "Profitable after costs" if avg >= 0.15 else ("Loses after costs" if avg <= -0.05 else "About break-even")


def trade_tables(df, kind, independent=True, min_n=20, rules=None, **kw):
    """kind 'hour' or 'basis': a table over EVERY blocked candle once (not per rule), replayed as a real trade.
    hour  = by the hour the block happened (IST); basis = Premium vs Index. `rules` = pick_trades risk rules (max_per_day, daily_loss_r, cooldown_min)."""
    cols = ["Time of day" if kind == "hour" else "Basis", "Trades", "Net R per trade", "Net win %", "Total net R", "Read"]
    try:
        d = _replayed(df, independent, rules, **kw)
        if d is None or d.empty:
            return pd.DataFrame(columns=cols)
        rows = []
        if kind == "hour":
            d["_h"] = d["Candle"].map(lambda v: _ts(v).hour)
            groups = [(f"{int(h):02d}:00-{int(h) + 1:02d}:00", g) for h, g in sorted(d.groupby("_h"), key=lambda x: x[0])]
        else:
            groups = [(name, g) for name, g in (("Option premium (real contract)", d[d["_prem"]]), ("Index price", d[~d["_prem"]])) if len(g)]
        groups.append(("All", d))
        for name, g in groups:
            avg = float(g["NetR"].mean())
            rows.append({cols[0]: name, "Trades": int(len(g)), "Net R per trade": round(avg, 2), "Net win %": round(float((g["NetR"] > 0).mean() * 100), 1),
                         "Total net R": round(float(g["NetR"].sum()), 1), "Read": _read(len(g), avg, min_n)})
        return pd.DataFrame(rows, columns=cols)
    except Exception:
        return pd.DataFrame(columns=cols)


def _replayed(df, independent=True, rules=None, **kw):
    if df is None or df.empty:
        return None
    d = _unique_candles(df)
    d["NetR"], d["_prem"], d["_exit"] = net_full(d, **kw)
    d = d[d["NetR"].notna()]
    if d.empty:
        return d
    if independent:
        d = pick_trades(d, True, **(rules or {}))
    return d


def scorecard(df, independent=True, rules=None, capital=100000.0, risk_pct=1.0, **kw):
    """The replayed trades as an account: trades, win rate, expectancy, profit factor, max drawdown, losing streak, worst day, and the Rs result when every trade
    risks risk_pct of capital. Returns (dict or None, equity DataFrame with Exit and Cumulative R)."""
    try:
        d = _replayed(df, independent, rules, **kw)
        if d is None or d.empty:
            return None, pd.DataFrame()
        d = d.assign(_ex=d["_exit"].where(d["_exit"].notna(), d["Candle"].map(_ts))).sort_values("_ex")
        r = d["NetR"].astype(float).to_numpy()
        cum = r.cumsum()
        peak = pd.Series(cum).cummax().clip(lower=0).to_numpy()
        dd = float((peak - cum).max())
        wins, losses = r[r > 0].sum(), -r[r < 0].sum()
        streak = best = 0
        for x in r:
            streak = streak + 1 if x < 0 else 0
            best = max(best, streak)
        by_day = d.groupby(d["_ex"].dt.normalize())["NetR"].sum()
        risk_rs = float(capital) * float(risk_pct) / 100.0
        out = {"trades": int(len(r)), "win_pct": round(float((r > 0).mean() * 100), 1), "avg_r": round(float(r.mean()), 3), "total_r": round(float(r.sum()), 2),
               "profit_factor": round(float(wins / losses), 2) if losses > 0 else None, "max_dd_r": round(dd, 2), "max_losing_streak": int(best),
               "worst_day_r": round(float(by_day.min()), 2), "days": int(by_day.size), "risk_rupees": round(risk_rs, 2),
               "total_rupees": round(float(r.sum()) * risk_rs, 0), "max_dd_rupees": round(dd * risk_rs, 0),
               "return_pct": round(float(r.sum()) * risk_pct, 2)}
        return out, pd.DataFrame({"Exit": d["_ex"].to_numpy(), "Cumulative R": cum})
    except Exception:
        return None, pd.DataFrame()
