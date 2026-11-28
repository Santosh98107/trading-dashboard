"""Option plan (index plan -> option premium levels). Run: python -m pytest tests/test_option_plan.py -q"""
import os, sys
from datetime import datetime, date
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = HERE if os.path.exists(os.path.join(HERE, "app.py")) else os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import option_plan as op

NOW = datetime(2026, 11, 26, 11, 0, tzinfo=op.IST)       # Thursday


def _buy(**kw):
    return op.option_plan("NIFTY", "BUY", 25600, 25600, 25570, [25630, 25645, 25660], now=NOW, **kw)


def _sell(**kw):
    return op.option_plan("NIFTY", "SELL", 25600, 25600, 25630, [25570, 25555, 25540], now=NOW, **kw)


def test_black_scholes_put_call_parity_and_delta_bounds():
    S, K, T, s = 25600.0, 25600.0, 5 / 365, 0.14
    c, p = op.bs_price(S, K, T, s, True), op.bs_price(S, K, T, s, False)
    assert abs((c - p) - (S - K * np.exp(-op.RATE * T))) < 1e-6
    assert 0.45 < op.bs_delta(S, K, T, s, True) < 0.55
    assert op.bs_delta(S, K + 500, T, s, True) < op.bs_delta(S, K, T, s, True) < op.bs_delta(S, K - 500, T, s, True)


def test_buy_plan_ce_levels_are_ordered_and_strikes_are_right():
    r = _buy()
    assert r["available"] and r["type"] == "CE"
    labels = {x["label"]: x for x in r["rows"]}
    assert labels["ATM"]["strike"] == 25600 and labels["ITM-1"]["strike"] == 25550 and labels["OTM-1"]["strike"] == 25650
    for x in r["rows"]:
        assert x["stop_premium"] < x["premium"] < x["t1"] < x["t2"] < x["t3"]
    assert labels["ITM-1"]["delta"] > labels["ATM"]["delta"] > labels["OTM-1"]["delta"]
    assert r["expiry"] == date(2026, 11, 26) or r["expiry"] >= NOW.date()


def test_sell_plan_pe_mirrors_buy_and_itm_is_higher_strike():
    r = _sell()
    assert r["available"] and r["type"] == "PE"
    labels = {x["label"]: x for x in r["rows"]}
    assert labels["ITM-1"]["strike"] == 25650 and labels["OTM-1"]["strike"] == 25550
    for x in r["rows"]:
        assert x["stop_premium"] < x["premium"] < x["t1"] < x["t2"] < x["t3"]
    b = _buy()
    assert abs(b["rows"][1]["premium"] - r["rows"][1]["premium"]) / b["rows"][1]["premium"] < 0.20     # ATM CE and PE differ only by the carry (interest) term


def test_real_premium_shifts_levels_and_wrong_side_or_bad_input_is_refused():
    base = _buy()
    real = _buy(actual_premium=base["rows"][1]["premium"] + 10)
    atm0, atm1 = base["rows"][1], real["rows"][1]
    assert abs(atm1["premium"] - (atm0["premium"] + 10)) < 0.01
    assert abs((atm1["t1"] - atm1["premium"]) - (atm0["t1"] - atm0["premium"])) < 0.02       # same move, shifted
    assert not op.option_plan("NIFTY", "BUY", 25600, 25600, 25630, [25570, 25555, 25540], now=NOW)["available"]
    assert not op.option_plan("RELIANCE", "BUY", 100, 100, 99, [101, 102, 103], now=NOW)["available"]
    assert not op.option_plan("NIFTY", "BUY", 25600, None, None, [], now=NOW)["available"]
    assert not op.option_plan("NIFTY", "BUY", float("nan"), 1, 1, [1, 2, 3], now=NOW)["available"]


def test_expiry_day_far_otm_and_banknifty_notes():
    r = op.option_plan("NIFTY", "BUY", 25600, 25600, 25570, [25630, 25645, 25660], now=datetime(2026, 12, 1, 11, 0, tzinfo=op.IST))
    assert r["dte_days"] < 1 and any("Expiry day" in w for x in r["rows"] for w in x["warnings"])
    assert any("Far OTM" in w for x in r["rows"] for w in x["warnings"])
    assert r["best"] is None or [x for x in r["rows"] if x["label"] == r["best"]][0]["delta"] >= 0.30
    b = op.option_plan("BANKNIFTY", "BUY", 58000, 58000, 57900, [58200, 58300, 58400], now=NOW)
    assert b["available"] and any("no weekly" in n.lower() for n in b["notes"])
    assert op.next_expiry("SENSEX", date(2026, 11, 29)) == date(2026, 12, 3) and op.next_expiry("NIFTY", date(2026, 12, 1)) == date(2026, 12, 1)
    assert op.next_expiry("BANKNIFTY", date(2026, 11, 29)).weekday() == 1


def test_theta_cost_and_lots_scale_and_symbol_mapping():
    short, long_ = _buy(hold_minutes=5), _buy(hold_minutes=120)
    assert short["rows"][1]["t1"] > long_["rows"][1]["t1"]                  # waiting longer costs premium
    two = _buy(lots=2)
    assert two["rows"][1]["risk_total"] == 2 * two["rows"][1]["risk_per_lot"]
    assert [op.underlying_from_symbol(x) for x in ("NIFTY 50", "BANK NIFTY", "SENSEX", "RELIANCE", "NIFTY")] == ["NIFTY", "BANKNIFTY", "SENSEX", None, "NIFTY"]


def test_card_renders_option_section_and_can_be_switched_off():
    import trade_plan_ui as tpu
    from unittest.mock import MagicMock
    idx = pd.date_range("2026-11-26 09:15", periods=60, freq="3min")
    c = 25500 + np.cumsum(np.random.default_rng(1).normal(0, 6, 60))
    d = pd.DataFrame({"Open": c, "High": c + 8, "Low": c - 8, "Close": c, "ATR": 8.0, "EMA20": c - 5, "VWAP": c - 40}, index=idx)
    st = MagicMock(); st.session_state = {}
    st.columns = lambda n: [MagicMock(**{"number_input.return_value": 0.0, "text_input.return_value": ""}) for _ in range(n)]
    st.tabs = lambda labels: [MagicMock() for _ in labels]
    errs = []
    tpu._option_section(st, "NIFTY", {"buy": {"entry": float(c[-1]), "stop": float(c[-1] - 20), "targets": [float(c[-1] + 40), float(c[-1] + 60), float(c[-1] + 80)]},
                                       "sell": {"entry": None}}, float(c[-1]))
    assert st.dataframe.called
    st2 = MagicMock(); st2.session_state = {"op_on": False}
    tpu._option_section(st2, "NIFTY", {}, 100.0)
    assert not st2.markdown.called
    st3 = MagicMock(); st3.session_state = {}
    tpu._option_section(st3, "RELIANCE", {}, 100.0)                          # stocks are not covered
    assert not st3.markdown.called
