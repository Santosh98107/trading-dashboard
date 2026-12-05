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


# ---------- strike choice and plan-based levels for the paper option trade ----------
import option_paper as opp


def _rows(kind):
    exp = int(datetime(2026, 12, 1, 15, 30, tzinfo=op.IST).timestamp() * 1000)
    return [{"segment": "NSE_FO", "instrument_type": kind, "underlying_symbol": "NIFTY", "strike_price": k, "expiry": exp, "lot_size": 65,
             "instrument_key": f"NSE_FO|{kind}{k}", "trading_symbol": f"NIFTY{k}{kind}"} for k in range(25400, 26001, 50)]


def test_pick_contract_default_is_unchanged_and_moneyness_moves_the_right_way():
    today = date(2026, 11, 29)
    ce, pe = _rows("CE"), _rows("PE")
    assert opp.pick_contract(ce, "NIFTY", 25701, "BUY", today=today)["strike"] == 25700
    assert opp.pick_contract(ce, "NIFTY", 25701, "BUY", today=today, moneyness="ATM")["strike"] == 25700
    assert opp.pick_contract(ce, "NIFTY", 25701, "BUY", today=today, moneyness="ITM-1")["strike"] == 25650
    assert opp.pick_contract(ce, "NIFTY", 25701, "BUY", today=today, moneyness="OTM-1")["strike"] == 25750
    assert opp.pick_contract(ce, "NIFTY", 25701, "BUY", today=today, moneyness="OTM-2")["strike"] == 25800
    assert opp.pick_contract(pe, "NIFTY", 25701, "SELL", today=today, moneyness="ITM-1")["strike"] == 25750
    assert opp.pick_contract(pe, "NIFTY", 25701, "SELL", today=today, moneyness="OTM-2")["strike"] == 25600


def test_levels_for_contract_anchor_on_real_premium_and_refuse_bad_input():
    exp = date(2026, 12, 1)
    lv = op.levels_for_contract("NIFTY", "BUY", 25700, exp, 65, 25701, 25674, [25730, 25745, 25760], 128.0, now=NOW)
    assert lv and lv["stop_loss"] < 128.0 < lv["target1"] < lv["target2"] < lv["target3"]
    lv2 = op.levels_for_contract("NIFTY", "BUY", 25700, exp, 65, 25701, 25674, [25730, 25745, 25760], 148.0, now=NOW)
    assert abs((lv2["target1"] - 148.0) - (lv["target1"] - 128.0)) < 0.05          # same move, shifted onto the real premium
    pe = op.levels_for_contract("NIFTY", "SELL", 25700, exp, 65, 25701, 25728, [25672, 25658, 25644], 120.0, now=NOW)
    assert pe and pe["stop_loss"] < 120.0 < pe["target1"]
    assert op.levels_for_contract("NIFTY", "BUY", 25700, exp, 65, 25701, 25730, [25674, 25660, 25640], 128.0, now=NOW) is None   # wrong side
    assert op.levels_for_contract("NIFTY", "BUY", 25700, exp, 65, 25701, 25674, [25730, 25745, 25760], 0, now=NOW) is None
    assert op.levels_for_contract("RELIANCE", "BUY", 100, exp, 1, 100, 99, [101, 102, 103], 5.0, now=NOW) is None


def test_index_stop_tags_survive_in_notes_and_the_app_has_the_settings():
    import re
    c = opp.pick_contract(_rows("CE"), "NIFTY", 25701, "BUY", today=date(2026, 11, 29))
    n = opp.make_notes(c, "(index NIFTY 25,701.00, signal BUY) [und=NIFTY] [isl=25674.42] [sd=BUY]")
    assert opp.key_from_notes(n) and opp.is_option_row(n)
    assert re.search(r"\[isl=([0-9.]+)\]", n).group(1) == "25674.42" and re.search(r"\[sd=(BUY|SELL)\]", n).group(1) == "BUY"
    src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    for k in ('key="opt_strike"', 'key="opt_use_plan"', 'key="opt_index_exit"'):
        assert k in src
    assert 'moneyness=st.session_state.get("opt_strike", "ATM")' in src


# ---------- live premium on the card ----------
def test_live_premium_anchors_each_strike_and_keeps_levels_ordered():
    base = _buy()
    strikes = base["strikes"]
    live = {k: 100.0 + i * 10 for i, k in enumerate(strikes)}
    r = _buy(live=live)
    assert r["used_live"] and not base["used_live"]
    for x in r["rows"]:
        assert x["live_premium"] == live[x["strike"]]
        assert abs(x["premium"] - x["live_premium"]) < 0.01                  # plan entry == spot here, so entry premium == live premium
        assert x["stop_premium"] < x["premium"] < x["t1"] < x["t2"] < x["t3"]
    part = _buy(live={strikes[1]: 120.0})                                      # only one strike has a quote: others stay on the model
    assert [x["live_premium"] for x in part["rows"]].count(None) == len(part["rows"]) - 1


def test_live_premium_entry_further_away_is_shifted_by_model_move():
    # plan entry 40 points above spot (a pullback/breakout plan): premium at entry is live + the model move, not the live price itself
    r = op.option_plan("NIFTY", "BUY", 25600, 25640, 25610, [25670, 25685, 25700], now=NOW, live={25650: 100.0, 25600: 140.0, 25700: 60.0, 25550: 170.0})
    atm = [x for x in r["rows"] if x["strike"] == 25650][0]
    assert atm["live_premium"] == 100.0 and atm["premium"] > 100.0


def test_card_passes_strikes_to_live_quote_callback_and_survives_its_failure():
    import trade_plan_ui as tpu
    from unittest.mock import MagicMock
    st = MagicMock(); st.session_state = {}
    st.columns = lambda n: [MagicMock(**{"number_input.return_value": 0.0, "text_input.return_value": ""}) for _ in range(n)]
    st.tabs = lambda labels: [MagicMock() for _ in labels]
    plan = {"buy": {"entry": 25700.0, "stop": 25674.0, "targets": [25730.0, 25745.0, 25760.0]}, "sell": {"entry": None}}
    seen = {}

    def lq(u, side, strikes):
        seen.update(u=u, side=side, strikes=list(strikes))
        return {k: {"ltp": 100.0, "expiry": date(2026, 12, 1), "lot": 65} for k in strikes}
    tpu._option_section(st, "NIFTY", plan, 25700.0, lq)
    assert seen["u"] == "NIFTY" and seen["side"] == "BUY" and len(seen["strikes"]) == 4 and st.dataframe.called
    st2 = MagicMock(); st2.session_state = {}
    st2.columns = st.columns; st2.tabs = st.tabs

    def boom(*a):
        raise RuntimeError("quote down")
    tpu._option_section(st2, "NIFTY", plan, 25700.0, boom)                       # falls back to the model, no crash
    assert st2.dataframe.called


def test_implied_vol_round_trip_and_missing_live_strikes_use_it():
    S, K, T = 25600.0, 25650.0, 2.0 / 365
    for iv in (0.10, 0.14, 0.22, 0.35):
        p = op.bs_price(S, K, T, iv, True)
        assert abs(op.implied_vol(p, S, K, T, True) - iv) < 1e-4
    assert op.implied_vol(0.01, S, K, T, True) is None                       # below what the model can produce
    base = _buy()
    ks = base["strikes"]
    # market is pricing 25% vol: live quotes for the first two strikes only
    t = op.years_to_expiry(base["expiry"], NOW)
    live = {ks[0]: op.bs_price(25600, ks[0], t, 0.25, True), ks[1]: op.bs_price(25600, ks[1], t, 0.25, True)}
    r = _buy(live=live)
    assert abs(r["iv"] - 0.25) < 0.005
    far = r["rows"][3]
    assert far["live_premium"] is None
    assert abs(far["premium"] - op.bs_price(25600, ks[3], t, 0.25, True)) < 0.2     # estimated with the market's volatility, not the 14% default
    assert far["premium"] > base["rows"][3]["premium"]                              # and so higher than the old default-vol estimate
    assert any("Volatility taken from the live quotes" in n for n in r["notes"])


def test_batch_quote_matches_by_token_then_by_symbol_and_records_debug():
    import ast, types
    src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    fdef = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_opt_batch_ltp"][0]
    fdef.decorator_list = []                                                   # run the plain function (st.cache_data is not needed here)

    class Resp:
        status_code = 200
        text = ""
        def json(self):
            return {"data": {"NSE_FO:NIFTY25DEC25750CE": {"last_price": 169.5, "instrument_token": "NSE_FO|111"},
                             "NSE_FO:NIFTY25DEC25800CE": {"last_price": 140.0, "instrument_token": "SOMETHING|ELSE"},
                             "NSE_FO:NIFTY25DEC25850CE": {"last_price": 0, "instrument_token": "NSE_FO|333"}}}
    ns = {"requests": types.SimpleNamespace(get=lambda *a, **k: Resp()), "upstox_headers": lambda t: {}, "UPSTOX_API_BASE": "http://x",
          "log_app_error": lambda *a: None, "_OPT_QUOTE_DEBUG": {}}
    exec(compile(ast.Module(body=[fdef], type_ignores=[]), "app_fn", "exec"), ns)
    out = ns["_opt_batch_ltp"]("tok", (("NSE_FO|111", "NIFTY25DEC25750CE"), ("NSE_FO|222", "NIFTY25DEC25800CE"), ("NSE_FO|333", "NIFTY25DEC25850CE")))
    assert out == {"NSE_FO|111": 169.5, "NSE_FO|222": 140.0}                  # 2nd matched by symbol, 3rd has no price
    d = ns["_OPT_QUOTE_DEBUG"]
    assert d["status"] == 200 and len(d["reply_tokens"]) == 3 and d["unmatched"][0]["token"] == "NSE_FO|333"


def test_buy_now_table_appears_only_between_stop_and_t1_and_uses_live_price():
    import trade_plan_ui as tpu
    from unittest.mock import MagicMock
    p = {"entry": 25720.0, "stop": 25690.0, "targets": [25780.0, 25800.0, 25820.0]}
    kw = dict(lots=1, iv=None, hold_minutes=30, actual_premium=None)
    st = MagicMock()
    tpu._buy_now_table(st, op, "NIFTY", "BUY", p, 25735.0, kw, None, None, None)           # between stop and T1: shown
    assert st.dataframe.called
    st2 = MagicMock()
    tpu._buy_now_table(st2, op, "NIFTY", "BUY", p, 25800.0, kw, None, None, None)          # already beyond T1: not shown
    assert not st2.dataframe.called
    st3 = MagicMock()
    tpu._buy_now_table(st3, op, "NIFTY", "BUY", p, 25680.0, kw, None, None, None)          # already beyond the stop: not shown
    assert not st3.dataframe.called
    seen = {}

    def lq(u, side, strikes):
        seen["strikes"] = list(strikes)
        return {k: {"ltp": 100.0 + i, "expiry": date(2026, 12, 8), "lot": 65} for i, k in enumerate(strikes)}
    st4 = MagicMock()
    tpu._buy_now_table(st4, op, "NIFTY", "BUY", p, 25735.0, kw, None, lq, None)
    rows = st4.dataframe.call_args[0][0]
    assert list(rows["Buy at (now)"])[:2] == [100.0, 101.0] and "strikes" in seen         # the live premium IS the buy price now
    sp = {"entry": 25690.0, "stop": 25720.0, "targets": [25630.0, 25610.0, 25590.0]}
    st5 = MagicMock()
    tpu._buy_now_table(st5, op, "NIFTY", "SELL", sp, 25705.0, kw, None, None, None)
    assert st5.dataframe.called
