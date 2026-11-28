"""Upstox option chain -> the same shape the app already reads from NSE, so PCR / OI / volume / live flow work unchanged
(and also for SENSEX and BANKNIFTY, which the NSE route does not give).

Endpoint (Upstox "Put/Call Option Chain", GET /v2/option/chain?instrument_key=<index key>&expiry_date=YYYY-MM-DD) and its response fields
(call_options / put_options -> market_data: volume, oi, prev_oi, ltp) follow the public Upstox documentation. It could NOT be called from the
build sandbox, so the first live run is the real test: on ANY problem this module returns None and the app falls back to NSE exactly as before.
"""
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
SEGMENT = {"NIFTY": "NSE_FO", "BANKNIFTY": "NSE_FO", "FINNIFTY": "NSE_FO", "SENSEX": "BSE_FO"}


def _expiry_date(v):
    try:
        x = float(v)
        if x > 1e11:
            x /= 1000.0
        return datetime.fromtimestamp(x, IST).date()
    except Exception:
        return None


def nearest_expiry(rows, underlying, today=None):
    """Nearest expiry date (>= today) among the underlying's CE/PE rows of the Upstox instrument master, or None."""
    u = str(underlying).upper()
    today = today or datetime.now(IST).date()
    best = None
    for r in rows or []:
        try:
            if str(r.get("instrument_type", "")).upper() not in ("CE", "PE") or str(r.get("segment", "")).upper() != SEGMENT.get(u):
                continue
            if str(r.get("underlying_symbol", r.get("name", ""))).strip().upper() != u:
                continue
            e = _expiry_date(r.get("expiry"))
            if e is not None and e >= today and (best is None or e < best):
                best = e
        except Exception:
            continue
    return best


def fetch_chain(requests_mod, headers, base_url, index_key, expiry, timeout=6):
    """(json or None, http status or None). Never raises."""
    try:
        resp = requests_mod.get(f"{base_url}/v2/option/chain", headers=headers, timeout=timeout,
                                params={"instrument_key": index_key, "expiry_date": expiry.strftime("%Y-%m-%d")})
        if resp.status_code != 200:
            return None, resp.status_code
        return resp.json(), 200
    except Exception:
        return None, None


def to_nse_shape(payload, now=None):
    """Upstox payload -> {"records": {"timestamp", "data": [{expiryDate, strikePrice, CE{...}, PE{...}}]}}, or None if it holds no usable rows."""
    try:
        data = (payload or {}).get("data")
        if not isinstance(data, list) or not data:
            return None
        now = now or datetime.now(IST)
        out = []
        for it in data:
            ce = ((it.get("call_options") or {}).get("market_data")) or {}
            pe = ((it.get("put_options") or {}).get("market_data")) or {}
            exp = datetime.strptime(str(it.get("expiry")), "%Y-%m-%d").strftime("%d-%b-%Y")

            def leg(md):
                oi, prev = float(md.get("oi") or 0), float(md.get("prev_oi") or 0)
                return {"openInterest": oi, "changeinOpenInterest": oi - prev, "totalTradedVolume": float(md.get("volume") or 0),
                        "lastPrice": float(md.get("ltp") or 0)}
            out.append({"expiryDate": exp, "strikePrice": it.get("strike_price"), "CE": leg(ce), "PE": leg(pe)})
        if not any(o["CE"]["openInterest"] or o["PE"]["openInterest"] or o["CE"]["totalTradedVolume"] or o["PE"]["totalTradedVolume"] for o in out):
            return None                      # an all-zero chain (closed market / empty reply) is not data
        return {"records": {"timestamp": now.astimezone(IST).strftime("%d-%b-%Y %H:%M:%S"), "data": out}}
    except Exception:
        return None
