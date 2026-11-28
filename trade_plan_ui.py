"""Dashboard card for the trade plan: open-trade alert, chase check on the live signal, and the buy/sell plan prepared before the signal.
Display only. The maths is in trade_plan.py; the app passes in everything this file needs (no imports from app.py).
"""
import pandas as pd

import trade_plan as tpl

try:
    import option_plan as opl        # optional file: index plan -> option premium levels
except Exception:
    opl = None


def render(st, selected, timeframe, analysis, data, load_journal=None, log_error=None, clock=None, live_quotes=None):
    """Never raises: any failure is passed to log_error and the card is skipped."""
    if not st.session_state.get("tp_on", True) or not isinstance(data, pd.DataFrame) or data.empty or not isinstance(analysis, dict):
        return
    try:
        import time as _time
        clock = clock or _time.time
        price = float(data["Close"].iloc[-1])
        sig_text = analysis.get("signal_text", "NO TRADE")
        if st.session_state.get("flip_on", True):
            rows = []
            try:
                j = load_journal() if load_journal else None
                if j is not None and not j.empty and "Status" in j.columns:
                    rows = j[j["Status"].astype(str).str.upper() == "OPEN"].to_dict("records")
            except Exception:
                rows = []
            for a in tpl.flip_alerts(rows, selected, sig_text):
                (st.error if a["level"] == "error" else st.warning)(a["text"])
        age, p0 = tpl.track_signal(st.session_state, f"_tp_seen_{selected}_{timeframe}", sig_text, price, clock())
        side = "BUY" if analysis.get("signal_type") == "buy" else "SELL" if analysis.get("signal_type") == "sell" else None
        limit = float(st.session_state.get("chase_atr", 2.0))
        if side:
            ci = tpl.chase_info(data, side, ext_limit=limit)
            (st.warning if ci["late"] else st.info)(f"{sig_text}: {ci['text']}")
            if age is not None and p0:
                moved = (price - p0) / p0 * 100.0 * (1 if side == "BUY" else -1)
                st.caption(f"This page first saw the {side} signal {age:.0f} s ago at {p0:,.2f}; price has moved {moved:+.2f}% in your favour since then.")
        plan = tpl.build_plan(data, timeframe, resistance=analysis.get("resistance"), support=analysis.get("support"),
                              or_minutes=int(st.session_state.get("tp_or_minutes", 15)), ext_atr=limit)
        with st.expander("🧭 Trade plan: levels prepared before the signal", expanded=True):
            if not plan.get("available"):
                st.caption(plan.get("reason", "Plan not available"))
                return
            atr = plan["atr"]
            if plan.get("low_vol"):
                st.warning(f"ATR is only {atr:,.2f} points ({plan['atr_pct']:.4f}% of price). This usually means the market is closed or the data is flat, "
                           "so the stop and targets below are far too tight to trade. Use this plan only while the market is live.")
            c1, c2 = st.columns(2)
            for col, key, title in ((c1, "buy", "BUY plan"), (c2, "sell", "SELL plan")):
                p = plan[key]
                with col:
                    st.markdown(f"**{title}**: {p['status'].replace('_', ' ').title()}")
                    st.write(tpl.plan_text(p, atr, price))
                    if p.get("note") and p.get("entry") is not None:
                        st.caption(p["note"])
                    if p.get("entry") is not None:
                        st.caption(f"Plan is void if price closes beyond the stop {p['stop']:,.2f}. Targets use the app's own 2R / 3R / 4R.")
            lv = sorted(plan["levels"].items(), key=lambda t: -t[1])
            st.dataframe(pd.DataFrame([{"Level": n, "Price": round(v, 2), "From price (ATR)": round((v - price) / atr, 2)} for n, v in lv]),
                         use_container_width=True, hide_index=True)
            _option_section(st, selected, plan, price, live_quotes)
            st.caption("A plan is a preparation, not a prediction. Enter only when price reaches the trigger or the zone, and size the trade by the stop shown. "
                       "Levels come from the app's own support/resistance, last 20 candles, previous day, opening range, VWAP and EMA20.")
    except Exception as exc:
        if log_error:
            try:
                log_error("trade_plan_card", exc)
            except Exception:
                pass


def _option_section(st, selected, plan, price, live_quotes=None):
    """Option premium levels (buy CE / buy PE) for ATM / ITM / OTM, built from the index plan above. Display only."""
    if opl is None or not st.session_state.get("op_on", True):
        return
    u = opl.underlying_from_symbol(selected)
    if u is None:
        return
    st.markdown("---")
    st.markdown(f"**Option plan ({u}): premium levels for the same trade**")
    c1, c2 = st.columns(2)
    actual = c1.number_input("Real ATM premium from your broker (0 = use the model)", min_value=0.0, value=0.0, step=0.5, key=f"op_actual_{u}",
                             help="Type the live price of the ATM option you would buy. All levels are then shifted onto it, which is much more accurate than the model alone.")
    expiry_txt = c2.text_input("Expiry date YYYY-MM-DD (blank = usual weekday)", value="", key=f"op_exp_{u}")
    expiry = None
    if expiry_txt.strip():
        try:
            from datetime import datetime as _dt
            expiry = _dt.strptime(expiry_txt.strip(), "%Y-%m-%d").date()
        except Exception:
            st.caption("Expiry date not understood; using the usual weekday.")
    tabs = st.tabs(["BUY plan: buy CE", "SELL plan: buy PE"])
    for tab, key, side in ((tabs[0], "buy", "BUY"), (tabs[1], "sell", "SELL")):
        with tab:
            p = plan.get(key, {})
            if p.get("entry") is None:
                st.caption("No entry level yet for this side (see the index plan above).")
                continue
            kw = dict(lots=int(st.session_state.get("op_lots", 1)), iv=(float(st.session_state.get("op_iv", 0)) / 100.0) or None,
                      hold_minutes=float(st.session_state.get("op_hold", 30)), actual_premium=(actual or None))
            r = opl.option_plan(u, side, price, p["entry"], p["stop"], p["targets"], expiry=expiry, **kw)
            lq = {}
            if r.get("available") and callable(live_quotes):
                try:
                    lq = live_quotes(u, side, r["strikes"]) or {}
                except Exception:
                    lq = {}
            if lq:                                                  # second pass: anchor every strike on its real premium, with the real expiry and lot
                first = next(iter(lq.values()))
                r2 = opl.option_plan(u, side, price, p["entry"], p["stop"], p["targets"], expiry=first.get("expiry") or expiry,
                                     lot=first.get("lot") or None, live={k: v["ltp"] for k, v in lq.items()}, **kw)
                if r2.get("available"):
                    r = r2
            if not r.get("available"):
                st.caption(r.get("reason", "Option plan not available"))
                continue
            st.caption(f"{r['type']} | expiry {r['expiry']} ({r['dte_days']:.1f} days) | lot {r['lot']} x {r['lots']} | "
                       f"{'LIVE premium from Upstox' if r.get('used_live') else 'real premium used' if r['used_actual_premium'] else 'model premium (IV ' + format(r['iv'] * 100, '.0f') + '%), no live quote'} | "
                       f"index entry {p['entry']:,.2f}, stop {p['stop']:,.2f}")
            import pandas as _pd
            st.dataframe(_pd.DataFrame([{"Strike": f"{x['strike']} {x['type']} ({x['label']})", "Live now": x.get("live_premium"), "At plan entry": x["premium"], "Delta": x["delta"],
                                          "Stop at": x["stop_premium"], "T1": x["t1"], "T2": x["t2"], "T3": x["t3"],
                                          "Loss % at stop": x["stop_loss_pct"], "T1 reward : risk": x["rr_t1"],
                                          "Theta / hour": x["theta_per_hour"], "Cost / lot Rs": x["cost_per_lot"],
                                          "Risk / lot Rs": x["risk_per_lot"], "Risk total Rs": x["risk_total"]} for x in r["rows"]]),
                         use_container_width=True, hide_index=True)
            if r["best"]:
                st.caption(f"Best reward to risk at T1 among strikes with delta of 0.30 or more: {r['best']}.")
            seen = set()
            for x in r["rows"]:
                for w in x["warnings"]:
                    if w not in seen and (x["label"] in ("ATM", "ITM-1") or "Far OTM" in w):
                        seen.add(w)
                        (st.warning if "Expiry day" in w else st.caption)(f"{x['label']}: {w}")
            for n in r["notes"]:
                st.caption(n)
            if not r.get("used_live"):
                st.caption("No live option quote: connect Upstox (Settings) to see the current premium of each strike. Until then the premiums are a model estimate.")
            else:
                st.caption("'Live now' is the Upstox quote of that strike right now. 'At plan entry' is the premium expected when the index reaches the plan entry.")
            st.caption("Rule: exit when the INDEX hits its stop, even if the premium stop is not reached yet. The premium stop shown is only where the premium is expected to be then.")
