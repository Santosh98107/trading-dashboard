"""Indian F&O trading charges for one round trip (paper-trade replay only). Rates are the ones published by brokers for 2026 and CHANGE: they are editable in Settings.
Defaults (checked December 2026 against broker calculators; confirm with your broker): brokerage Rs 20 per executed order, options STT 0.15% of premium on the sell side,
NSE options transaction charge 0.03553% of premium, futures STT 0.05% on sell, futures transaction charge 0.00183%, SEBI Rs 10 per crore, stamp duty 0.003% (options) /
0.002% (futures) on buy, GST 18% on brokerage + transaction + SEBI charges."""

DEFAULT_RATES = {
    "brokerage_flat": 20.0,        # Rs per executed order
    "fut_brokerage_pct_cap": 0.03, # futures: the lower of the flat fee and this % of the order value
    "opt_stt_sell_pct": 0.15, "opt_exch_pct": 0.03553, "opt_stamp_buy_pct": 0.003,
    "fut_stt_sell_pct": 0.05, "fut_exch_pct": 0.00183, "fut_stamp_buy_pct": 0.002,
    "sebi_per_crore": 10.0, "gst_pct": 18.0,
}


def round_trip_charges(kind, buy_value, sell_values, rates=None):
    """Total Rs charges for ONE buy order and one SELL order per entry in `sell_values` (a scale-out is a separate executed order, so it pays brokerage again).
    kind: 'option' or 'future'. Values are the order values in Rs (price x quantity)."""
    r = dict(DEFAULT_RATES)
    r.update(rates or {})
    buy_value = max(float(buy_value), 0.0)
    sells = [max(float(v), 0.0) for v in sell_values if float(v) > 0]
    orders = [buy_value] + sells
    if kind == "option":
        brokerage = r["brokerage_flat"] * len(orders)
        stt, exch, stamp = r["opt_stt_sell_pct"], r["opt_exch_pct"], r["opt_stamp_buy_pct"]
    else:
        brokerage = sum(min(r["brokerage_flat"], v * r["fut_brokerage_pct_cap"] / 100.0) for v in orders)
        stt, exch, stamp = r["fut_stt_sell_pct"], r["fut_exch_pct"], r["fut_stamp_buy_pct"]
    turnover = buy_value + sum(sells)
    exch_c = turnover * exch / 100.0
    sebi_c = turnover * r["sebi_per_crore"] / 1e7
    gst_c = (brokerage + exch_c + sebi_c) * r["gst_pct"] / 100.0
    return brokerage + sum(sells) * stt / 100.0 + exch_c + sebi_c + buy_value * stamp / 100.0 + gst_c
