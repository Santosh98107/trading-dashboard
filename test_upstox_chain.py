"""Upstox option chain adapter + live-flow window setting. Run: python -m pytest tests/test_upstox_chain.py -q"""
import os, sys
from datetime import date, datetime
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = HERE if os.path.exists(os.path.join(HERE, "app.py")) else os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import _appns
import upstox_chain as uc

NS = _appns.load()


def _payload(vol_scale=1):
    def row(k, cv, pv, coi, poi, cprev, pprev):
        return {"expiry": "2026-12-01", "strike_price": k, "underlying_key": "NSE_INDEX|Nifty 50", "underlying_spot_price": 25600.0,
                "call_options": {"instrument_key": f"NSE_FO|C{k}", "market_data": {"ltp": 100, "volume": cv * vol_scale, "oi": coi, "prev_oi": cprev}},
                "put_options": {"instrument_key": f"NSE_FO|P{k}", "market_data": {"ltp": 90, "volume": pv * vol_scale, "oi": poi, "prev_oi": pprev}}}
    return {"status": "success", "data": [row(25500, 1000, 3000, 5000, 9000, 4000, 8000), row(25600, 2000, 2500, 7000, 6000, 7500, 5000),
                                         row(25700, 3000, 500, 9000, 2000, 8000, 2500)]}


def test_shape_and_values():
    d = uc.to_nse_shape(_payload(), now=datetime(2026, 12, 1, 11, 0, tzinfo=uc.IST))
    recs = d["records"]["data"]
    assert len(recs) == 3 and recs[0]["expiryDate"] == "01-Dec-2026" and d["records"]["timestamp"].startswith("01-Dec-2026 11:00")
    assert recs[0]["CE"]["totalTradedVolume"] == 1000 and recs[0]["CE"]["changeinOpenInterest"] == 1000 and recs[2]["PE"]["changeinOpenInterest"] == -500


def test_bad_or_empty_payloads_return_none():
    for bad in (None, {}, {"data": []}, {"data": "x"}, {"data": [{"expiry": "bad"}]},
                {"data": [{"expiry": "2026-12-01", "strike_price": 1, "call_options": {"market_data": {}}, "put_options": {"market_data": {}}}]}):
        assert uc.to_nse_shape(bad) is None


def test_existing_parser_reads_it_unchanged_and_gives_the_right_totals():
    d = uc.to_nse_shape(_payload())
    d["_ec_meta"] = {"stale": False, "saved_at": "x", "source": "Upstox"}
    NS["get_option_chain_snapshot"] = lambda sym: d
    om = NS["parse_option_chain_metrics"]("SENSEX")
    assert om["call_volume"] == 6000 and om["put_volume"] == 6000 and om["volume_pcr"] == 1.0
    assert om["call_oi"] == 21000 and om["put_oi"] == 17000 and om["pcr"] == round(17000 / 21000, 2)
    assert om["chain_source"] == "Upstox" and not om["chain_stale"]


def test_nearest_expiry_picks_first_future_date_for_the_right_underlying():
    ms = lambda y, m, dd: int(datetime(y, m, dd, 15, 30, tzinfo=uc.IST).timestamp() * 1000)
    rows = [{"segment": "NSE_FO", "instrument_type": "CE", "underlying_symbol": "NIFTY", "expiry": ms(2026, 12, 8)},
            {"segment": "NSE_FO", "instrument_type": "PE", "underlying_symbol": "NIFTY", "expiry": ms(2026, 12, 1)},
            {"segment": "NSE_FO", "instrument_type": "PE", "underlying_symbol": "NIFTY", "expiry": ms(2026, 11, 24)},
            {"segment": "BSE_FO", "instrument_type": "CE", "underlying_symbol": "SENSEX", "expiry": ms(2026, 12, 3)},
            {"segment": "NSE_FO", "instrument_type": "FUT", "underlying_symbol": "NIFTY", "expiry": ms(2026, 11, 30)}]
    assert uc.nearest_expiry(rows, "NIFTY", date(2026, 11, 29)) == date(2026, 12, 1)
    assert uc.nearest_expiry(rows, "SENSEX", date(2026, 11, 29)) == date(2026, 12, 3)
    assert uc.nearest_expiry(rows, "BANKNIFTY", date(2026, 11, 29)) is None


def test_fetch_chain_never_raises_and_reports_status():
    class R:
        status_code = 200
        def json(self): return {"ok": 1}
    class Q:
        def __init__(self, r): self.r = r
        def get(self, *a, **k):
            if isinstance(self.r, Exception): raise self.r
            return self.r
    assert uc.fetch_chain(Q(R()), {}, "http://x", "k", date(2026, 12, 1)) == ({"ok": 1}, 200)
    bad = R(); bad.status_code = 401
    assert uc.fetch_chain(Q(bad), {}, "http://x", "k", date(2026, 12, 1)) == (None, 401)
    assert uc.fetch_chain(Q(RuntimeError("down")), {}, "http://x", "k", date(2026, 12, 1)) == (None, None)


def test_switch_and_window_exist_default_off_and_15():
    src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    assert 'value=False, key="uoc_on"' in src and '[5, 10, 15, 30], index=2, key="ovf_window"' in src
    assert 'option_volume_live_flow(_oc_sym, 15)' not in src and 'dynamic_oc_symbol, 15)' not in src
    # switch OFF => SENSEX still has no chain (old behaviour)
    NS["st"].session_state.clear()
    assert NS["get_dynamic_option_chain_symbol"]("SENSEX") is None
    assert NS["get_dynamic_option_chain_symbol"]("NIFTY") == "NIFTY" and NS["get_dynamic_option_chain_symbol"]("BANKNIFTY") == "BANKNIFTY"
    NS["st"].session_state.update({"uoc_on": True, "upstox_access_token": "t"})
    assert NS["get_dynamic_option_chain_symbol"]("SENSEX") == "SENSEX"
    NS["st"].session_state.clear()
