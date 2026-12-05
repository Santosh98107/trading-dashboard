"""Option plan: turns the index trade plan (entry / stop / T1-T3 in INDEX points) into OPTION PREMIUM levels for ATM, ITM and OTM strikes.
Buy-side only (BUY signal -> buy CE, SELL signal -> buy PE). Pure functions, no network, never raises into the app.

HOW THE PREMIUMS ARE ESTIMATED (read this before trusting a number):
  Black-Scholes with an ASSUMED implied volatility (default NIFTY 14%, BANKNIFTY 16%, SENSEX 14%), r = 6.5%, no dividend.
  The model premium at the entry is only a guide. If you type the real premium (LTP) from your broker, every level is shifted onto it:
  real premium + (model move between entry and level). Real IV changes during the day, so treat the output as +-15-25% accurate, not exact.
  Time decay is charged for `hold_minutes` (default 30) on both the target and the stop.
Fallback expiry weekdays and lot sizes below are from public exchange notices (checked Nov 2026) and may change: when you have the real
contract (Upstox instrument master) pass its expiry and lot size and they win over the fallbacks.
"""
import math
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
STEP = {"NIFTY": 50, "BANKNIFTY": 100, "SENSEX": 100, "FINNIFTY": 50}
LOT_FALLBACK = {"NIFTY": 65, "BANKNIFTY": 30, "SENSEX": 20, "FINNIFTY": 60}
IV_DEFAULT = {"NIFTY": 0.14, "BANKNIFTY": 0.16, "SENSEX": 0.14, "FINNIFTY": 0.15}
# NIFTY weekly: Tuesday (NSE), SENSEX weekly: Thursday (BSE). BANKNIFTY has NO weekly contract (monthly only, last Tuesday).
WEEKLY_WEEKDAY = {"NIFTY": 1, "SENSEX": 3}          # Monday = 0
MONTHLY_WEEKDAY = {"BANKNIFTY": 1, "FINNIFTY": 1, "NIFTY": 1}
RATE = 0.065
MARKET_CLOSE = (15, 30)
MIN_PREMIUM = 0.05


def _ncdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_price(spot, strike, years, sigma, is_call, rate=RATE):
    spot, strike = float(spot), float(strike)
    years = max(float(years), 1e-6)
    sigma = max(float(sigma), 1e-4)
    d1 = (math.log(spot / strike) + (rate + 0.5 * sigma * sigma) * years) / (sigma * math.sqrt(years))
    d2 = d1 - sigma * math.sqrt(years)
    disc = math.exp(-rate * years)
    if is_call:
        return spot * _ncdf(d1) - strike * disc * _ncdf(d2)
    return strike * disc * _ncdf(-d2) - spot * _ncdf(-d1)


def bs_delta(spot, strike, years, sigma, is_call, rate=RATE):
    """Absolute delta (0..1) of the option being bought."""
    years = max(float(years), 1e-6)
    d1 = (math.log(float(spot) / float(strike)) + (rate + 0.5 * sigma * sigma) * years) / (sigma * math.sqrt(years))
    return _ncdf(d1) if is_call else _ncdf(-d1)


def implied_vol(price, spot, strike, years, is_call, rate=RATE):
    """Volatility that makes the model premium equal a real premium (bisection). None if the price is not reachable by the model."""
    try:
        lo, hi = 0.02, 2.5
        if not (bs_price(spot, strike, years, lo, is_call, rate) <= price <= bs_price(spot, strike, years, hi, is_call, rate)):
            return None
        for _ in range(60):
            mid = (lo + hi) / 2.0
            if bs_price(spot, strike, years, mid, is_call, rate) < price:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2.0
    except Exception:
        return None


def _last_weekday_of_month(y, m, weekday):
    d = date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)
    while d.weekday() != weekday:
        d -= timedelta(days=1)
    return d


def next_expiry(underlying, today=None, has_weekly=None):
    """Nearest expiry on or after `today`. Weekly for NIFTY / SENSEX, monthly for BANKNIFTY / FINNIFTY (fallback only: prefer the real contract)."""
    u = str(underlying).upper()
    today = today or datetime.now(IST).date()
    wd = WEEKLY_WEEKDAY.get(u) if has_weekly in (None, True) else None
    if wd is not None:
        return today + timedelta(days=(wd - today.weekday()) % 7)
    wd = MONTHLY_WEEKDAY.get(u, 1)
    e = _last_weekday_of_month(today.year, today.month, wd)
    if e < today:
        y, m = (today.year + (today.month == 12), (today.month % 12) + 1)
        e = _last_weekday_of_month(y, m, wd)
    return e


def years_to_expiry(expiry, now=None, extra_minutes=0.0):
    """Calendar time left until 15:30 IST on the expiry day, in years, after `extra_minutes` have passed. Never below ~3 minutes."""
    now = now or datetime.now(IST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=IST)
    end = datetime(expiry.year, expiry.month, expiry.day, MARKET_CLOSE[0], MARKET_CLOSE[1], tzinfo=IST)
    mins = (end - now).total_seconds() / 60.0 - float(extra_minutes)
    return max(mins, 3.0) / (365.0 * 24.0 * 60.0)


def strike_ladder(underlying, spot, is_call):
    """ATM, 1 ITM, 1 OTM, 2 OTM strikes. CE: ITM = lower strike. PE: ITM = higher strike."""
    step = STEP.get(str(underlying).upper(), 50)
    atm = round(float(spot) / step) * step
    s = 1 if is_call else -1
    return [("ITM-1", atm - s * step), ("ATM", atm), ("OTM-1", atm + s * step), ("OTM-2", atm + 2 * s * step)]


def _warn(row, dte_days, side_word):
    w = []
    if dte_days < 1.0:
        w.append("Expiry day: theta and gamma are extreme. The premium can lose most of its value in an hour even if the index does not move against you.")
    elif dte_days < 2.0:
        w.append("Expiry is within 2 days: time decay is fast.")
    if row["delta"] < 0.30:
        w.append(f"Far OTM (delta {row['delta']:.2f}): the index must move a lot just to reach break-even; many such options expire worthless.")
    if row["stop_loss_pct"] > 45:
        w.append(f"The index stop costs about {row['stop_loss_pct']:.0f}% of this premium. That is a big part of what you pay.")
    if row["rr_t1"] is not None and row["rr_t1"] < 1.0:
        w.append(f"At T1 the premium gain is only {row['rr_t1']:.2f}x the premium risk, after time decay. This strike is a poor fit for this plan.")
    return w


def option_plan(underlying, side, spot, entry, stop, targets, now=None, expiry=None, lot=None, lots=1, iv=None,
                hold_minutes=30.0, actual_premium=None, rate=RATE, live=None):
    """underlying: NIFTY / BANKNIFTY / SENSEX. side: BUY (buy CE) or SELL (buy PE). entry / stop / targets are INDEX levels.
    actual_premium: optional real LTP of the ATM option; if given, ATM levels use it, others are scaled from the model.
    live: optional {strike: real LTP now}. A strike found here is anchored on its own real premium (model move added to it), which beats `actual_premium`.
    Returns {"available": bool, ...}. Never raises."""
    try:
        u = str(underlying).upper()
        if side not in ("BUY", "SELL") or u not in STEP:
            return {"available": False, "reason": "Option plan supports NIFTY, BANKNIFTY, SENSEX and a BUY or SELL side."}
        vals = [spot, entry, stop] + list(targets or [])
        if len(targets or []) < 3 or any(v is None or not math.isfinite(float(v)) or float(v) <= 0 for v in vals):
            return {"available": False, "reason": "Index plan has no entry / stop / targets yet (price is extended or no clear level)."}
        spot, entry, stop = float(spot), float(entry), float(stop)
        targets = [float(t) for t in targets[:3]]
        is_call = side == "BUY"
        if (is_call and not (stop < entry < targets[0])) or ((not is_call) and not (targets[0] < entry < stop)):
            return {"available": False, "reason": "Stop and targets are on the wrong side of the entry."}
        now = now or datetime.now(IST)
        today = now.astimezone(IST).date() if now.tzinfo else now.date()
        notes = []
        if expiry is None:
            expiry = next_expiry(u, today)
            notes.append("Expiry date is estimated from the usual weekday; replace it with the real contract expiry when you have it.")
        if u == "BANKNIFTY" and WEEKLY_WEEKDAY.get(u) is None:
            notes.append("BANKNIFTY has no weekly options (monthly only), so the nearest expiry can be up to a month away and time decay is slower.")
        lot_size = int(lot) if lot else LOT_FALLBACK[u]
        if not lot:
            notes.append(f"Lot size {lot_size} is a fallback; confirm it with your broker.")
        sigma = float(iv) if iv else IV_DEFAULT[u]
        hold = max(float(hold_minutes), 0.0)
        t_entry = years_to_expiry(expiry, now)
        t_after = years_to_expiry(expiry, now, hold)
        t_hour = years_to_expiry(expiry, now, 60.0)
        dte_days = max(0.0, (datetime(expiry.year, expiry.month, expiry.day, 15, 30, tzinfo=IST) - now.astimezone(IST)).total_seconds() / 86400.0)
        ladder = strike_ladder(u, entry, is_call)
        iv_note = None
        if live:                              # volatility the market is actually pricing: from the live quotes we have, used for strikes without one
            ivs = []
            for _l, _k in ladder:
                _q = live.get(int(_k))
                _v = implied_vol(float(_q), spot, _k, t_entry, is_call, rate) if _q and float(_q) > 0 else None
                if _v:
                    ivs.append(_v)
            if ivs:
                ivs.sort()
                sigma = ivs[len(ivs) // 2]
                iv_note = f"Volatility taken from the live quotes: {sigma * 100:.1f}% (not the {IV_DEFAULT[u] * 100:.0f}% default). Strikes without a live quote use it."
        rows = []
        for label, k in ladder:
            p0 = bs_price(entry, k, t_entry, sigma, is_call, rate)
            if p0 < MIN_PREMIUM:
                continue
            shift = 0.0
            live_now = None
            if live and int(k) in live and live[int(k)] and float(live[int(k)]) > 0:
                live_now = float(live[int(k)])
                shift = live_now - bs_price(spot, k, t_entry, sigma, is_call, rate)        # real premium now minus the model premium at today's index
            elif actual_premium and label == "ATM":
                shift = float(actual_premium) - p0
            elif actual_premium:
                atm_k = [kk for ll, kk in ladder if ll == "ATM"][0]
                ratio = float(actual_premium) / max(bs_price(entry, atm_k, t_entry, sigma, is_call, rate), MIN_PREMIUM)
                shift = p0 * ratio - p0                      # keep the model's relative level, scaled onto the real ATM quote
            p0r = max(p0 + shift, MIN_PREMIUM)

            def level(ix):
                return max(bs_price(ix, k, t_after, sigma, is_call, rate) + shift, MIN_PREMIUM)
            ps = level(stop)
            pt = [level(t) for t in targets]
            risk = p0r - ps
            theta_h = p0r - max(bs_price(entry, k, t_hour, sigma, is_call, rate) + shift, MIN_PREMIUM)
            delta = bs_delta(entry, k, t_entry, sigma, is_call, rate)
            row = {"label": label, "strike": int(k), "type": "CE" if is_call else "PE", "premium": round(p0r, 2), "delta": round(delta, 2),
                   "live_premium": round(live_now, 2) if live_now else None,
                   "stop_premium": round(ps, 2), "t1": round(pt[0], 2), "t2": round(pt[1], 2), "t3": round(pt[2], 2),
                   "risk_pts": round(risk, 2), "stop_loss_pct": round(risk / p0r * 100.0, 1) if p0r > 0 else None,
                   "rr_t1": round((pt[0] - p0r) / risk, 2) if risk > 0 else None,
                   "rr_t2": round((pt[1] - p0r) / risk, 2) if risk > 0 else None,
                   "theta_per_hour": round(theta_h, 2),
                   "cost_per_lot": round(p0r * lot_size, 0), "risk_per_lot": round(risk * lot_size, 0),
                   "reward_t1_per_lot": round((pt[0] - p0r) * lot_size, 0)}
            row["risk_total"] = round(row["risk_per_lot"] * int(lots), 0)
            row["cost_total"] = round(row["cost_per_lot"] * int(lots), 0)
            row["warnings"] = _warn(row, dte_days, "CE" if is_call else "PE")
            rows.append(row)
        if not rows:
            return {"available": False, "reason": "Model premium is below the minimum for every strike; check the inputs."}
        # far-OTM strikes always show the biggest % gain, so they are not eligible for "best" (delta below 0.30)
        ok = [r for r in rows if r["rr_t1"] is not None and r["risk_pts"] > 0 and r["delta"] >= 0.30]
        best = max(ok, key=lambda r: r["rr_t1"])["label"] if ok else None
        return {"available": True, "underlying": u, "side": side, "type": "CE" if is_call else "PE", "expiry": expiry, "lot": lot_size,
                "lots": int(lots), "iv": sigma, "hold_minutes": hold, "dte_days": round(dte_days, 2), "rows": rows, "best": best,
                "notes": notes + ([iv_note] if iv_note else []), "used_actual_premium": bool(actual_premium),
                "used_live": bool(live) and any(r["live_premium"] for r in rows), "strikes": [r["strike"] for r in rows]}
    except Exception as exc:                       # never break the dashboard
        return {"available": False, "reason": f"Option plan error: {exc}"}


def underlying_from_symbol(symbol):
    """'NIFTY 50' / '^NSEI' / 'BANKNIFTY' / 'SENSEX' -> NIFTY / BANKNIFTY / SENSEX, or None for anything else."""
    s = str(symbol or "").upper().replace(" ", "")
    if "BANK" in s or s in ("^NSEBANK", "NIFTYBANK"):
        return "BANKNIFTY"
    if "SENSEX" in s or s == "^BSESN":
        return "SENSEX"
    if "FIN" in s and "NIFTY" in s:
        return "FINNIFTY"
    if s.startswith("NIFTY") or s == "^NSEI":
        return "NIFTY"
    return None


def levels_for_contract(underlying, side, strike, expiry, lot, entry_index, stop_index, targets_index, ltp, now=None, hold_minutes=30.0, iv=None):
    """Premium stop / T1-T3 for ONE real contract that is about to be bought, anchored on its REAL premium (`ltp`).
    The move from the model premium at the index entry to the model premium at each index level is added to the real premium.
    Returns None if anything is invalid or the levels are not in order (the caller then keeps its own fixed-percent levels)."""
    try:
        u = str(underlying).upper()
        is_call = side == "BUY"
        ltp = float(ltp)
        if u not in STEP or ltp <= 0 or len(targets_index) < 3:
            return None
        now = now or datetime.now(IST)
        sigma = float(iv) if iv else IV_DEFAULT[u]
        t0 = years_to_expiry(expiry, now)
        t1 = years_to_expiry(expiry, now, max(float(hold_minutes), 0.0))
        base = bs_price(float(entry_index), float(strike), t0, sigma, is_call)

        def lvl(ix):
            return max(ltp + bs_price(float(ix), float(strike), t1, sigma, is_call) - base, MIN_PREMIUM)
        stop = lvl(stop_index)
        t = [lvl(x) for x in targets_index[:3]]
        if not (stop < ltp < t[0] < t[1] < t[2]):
            return None
        return {"stop_loss": round(stop, 2), "target1": round(t[0], 2), "target2": round(t[1], 2), "target3": round(t[2], 2),
                "trailing_stop": round(stop, 2), "atr": round(max((ltp - stop) / 1.5, 0.05), 2)}
    except Exception:
        return None
