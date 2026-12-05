"""Money flow indicators (display only). Run: python -m pytest tests/test_money_flow.py -q"""
import os, sys
import numpy as np
import pandas as pd
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = HERE if os.path.exists(os.path.join(HERE, "app.py")) else os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import money_flow as mf


def _frame(close, vol=None, spread=2.0, pos=0.5):
    close = np.asarray(close, float)
    n = len(close)
    low = close - spread * pos
    high = low + spread
    return pd.DataFrame({"High": high, "Low": low, "Close": close, "Volume": vol if vol is not None else np.full(n, 1000.0)},
                        index=pd.date_range("2026-12-04 09:15", periods=n, freq="min"))


def test_mfi_bounds_and_direction():
    up = _frame(np.linspace(100, 130, 60))
    dn = _frame(np.linspace(130, 100, 60))
    assert mf.mfi(up).iloc[-1] == 100.0 and mf.mfi(dn).iloc[-1] == 0.0
    mixed = _frame(100 + np.sin(np.arange(80) / 3.0) * 5)
    v = mf.mfi(mixed).dropna()
    assert ((v >= 0) & (v <= 100)).all()


def test_cmf_follows_where_candles_close():
    top = _frame(np.full(40, 100.0), pos=0.95)          # close sits 95% of the way up the candle range: buying
    bot = _frame(np.full(40, 100.0), pos=0.05)          # close sits near the low of the candle: selling
    assert mf.cmf(top).iloc[-1] > 0.5 and mf.cmf(bot).iloc[-1] < -0.5
    flat = _frame(np.full(40, 100.0), pos=0.5)
    assert abs(mf.cmf(flat).iloc[-1]) < 1e-9


def test_chaikin_oscillator_sign_when_buying_builds():
    c = np.r_[np.full(30, 100.0), np.full(20, 100.0)]
    f = _frame(c, pos=0.5)
    f.iloc[30:, f.columns.get_loc("Close")] = f["High"].iloc[30:]            # last 20 candles close at their highs: accumulation
    assert mf.chaikin_osc(f).iloc[-1] > 0


def test_summary_states_divergence_and_safe_failures():
    n = 60
    close = np.linspace(100, 110, n)                                           # price rising
    f = _frame(close, pos=0.5)
    f.iloc[-25:, f.columns.get_loc("Close")] = f["Low"].iloc[-25:] + 0.2      # but candles close near their lows: distribution
    s = mf.summary(f)
    assert s["available"] and s["cmf"] < 0 and s["cmf_state"] == "Selling pressure"
    assert s["divergence"] and "Bearish divergence" in s["divergence"]
    assert mf.summary(None)["available"] is False
    assert mf.summary(_frame(close[:10]))["available"] is False
    z = _frame(close, vol=np.zeros(n))
    assert mf.summary(z)["available"] is False
    assert mf.summary(pd.DataFrame({"Close": [1, 2, 3]}))["available"] is False


def test_app_has_the_switch_default_on_and_never_feeds_the_score():
    src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    assert 'value=True, key="mf_on"' in src and 'info["money_flow"] = mfl.summary(fut)' in src
    import re
    # the score code must not read the money-flow values
    assert not re.search(r"net_score[^\n]*(mfi|cmf|chaikin)", src, re.I)
