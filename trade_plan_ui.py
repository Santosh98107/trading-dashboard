"""Dashboard card for the trade plan: open-trade alert, chase check on the live signal, and the buy/sell plan prepared before the signal.
Display only. The maths is in trade_plan.py; the app passes in everything this file needs (no imports from app.py).
"""
import pandas as pd

import trade_plan as tpl

try:
    import option_plan as opl        # optional file: index plan -> option premium levels
except Exception:
    opl = None


def render(st, selected, timeframe, analysis, data, load_journal=None, log_error=None, clock=None, live_quotes=None, live_debug=None):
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
        kw = dict(resistance=analysis.get("resistance"), support=analysis.get("support"),
                  or_minutes=int(st.session_state.get("tp_or_minutes", 15)), ext_atr=limit)
        held_note = {}
        if st.session_state.get("tp_freeze", True):
            fkey = f"_tp_frozen_{selected}_{timeframe}"
            try:
                today = str(pd.Timestamp(data.index[-1]).date())
            except Exception:
                today = ""
            fz = st.session_state.get(fkey) or {}
            if fz.get("day") != today:
                fz = {"day": today}
            plan = tpl.build_plan(data, timeframe, frozen={k: fz[k] for k in ("BUY", "SELL") if k in fz}, **kw)
            if plan.get("available"):
                free = tpl.build_plan(data, timeframe, **kw) if any(k in fz for k in ("BUY", "SELL")) else plan
                for side_key, label in (("buy", "BUY"), ("sell", "SELL")):
                    p_ = plan[side_key]
                    if p_["status"] == "WAITING" and p_.get("trigger_raw") is not None:
                        fz[label] = (p_["trigger_level"], p_["trigger_raw"])
                        f_ = free.get(side_key, {})
                        if f_.get("trigger_raw") is not None and abs(f_["trigger_raw"] - p_["trigger_raw"]) > 1e-6:
                            held_note[label] = (p_["trigger_level"], p_["trigger_raw"], f_["trigger_raw"])
                    else:
                        fz.pop(label, None)
                st.session_state[fkey] = fz
        else:
            plan = tpl.build_plan(data, timeframe, **kw)
        fresh = plan
        lock_info = {}
        if st.session_state.get("tp_lock", True) and plan.get("available"):
            lkey = f"_tp_lock_{selected}_{timeframe}"
            try:
                today_l = str(pd.Timestamp(data.index[-1]).date())
            except Exception:
                today_l = ""
            lk = st.session_state.get(lkey) or {}
            if lk.get("day") != today_l:
                lk = {"day": today_l}
            plan = dict(plan)
            for key, label in (("buy", "BUY"), ("sell", "SELL")):
                L = lk.get(label)
                notice = None
                if L:
                    _sg = 1.0 if label == "BUY" else -1.0
                    if _sg * (price - L["plan"]["entry"]) >= 0 or (L["plan"].get("zone") and L["plan"].get("status") != "WAITING"
                                                                     and L["plan"]["zone"]["low"] - 0.1 * plan["atr"] <= price <= L["plan"]["zone"]["high"] + 0.1 * plan["atr"]):
                        L["triggered"] = True                  # the entry has been reached since locking: from now on the stop can cancel the plan
                    state, text, release = tpl.lock_state(L["plan"], price, plan["atr"], price, d0=L.get("d0", 0.0), triggered=L.get("triggered", False))
                    if release:
                        notice = text
                        lk.pop(label, None)
                        L = None
                if not L and fresh[key].get("entry") is not None:
                    import datetime as _dtm
                    L = {"plan": fresh[key], "at": _dtm.datetime.now(_dtm.timezone(_dtm.timedelta(hours=5, minutes=30))).strftime("%H:%M:%S") + " IST", "price": price,
                         "d0": abs(price - fresh[key]["entry"]) / plan["atr"], "triggered": False}
                    lk[label] = L
                if L:
                    state, text, _r = tpl.lock_state(L["plan"], price, plan["atr"], price, d0=L.get("d0", 0.0), triggered=L.get("triggered", False))
                    plan[key] = L["plan"]
                    f = fresh[key]
                    differs = (f.get("entry") is not None and abs(f["entry"] - L["plan"]["entry"]) > 0.1 * plan["atr"]) or f.get("status") != L["plan"].get("status")
                    lock_info[key] = {"state": state, "text": text, "at": L["at"], "price": L["price"], "notice": notice,
                                      "market": (f"Market now says: {f.get('status', '').replace('_', ' ').title()}" + (f", entry {f['entry']:,.2f}" if f.get("entry") is not None else "")) if differs else None}
                elif notice:
                    lock_info[key] = {"state": None, "text": "", "at": "", "price": None, "notice": notice, "market": None}
            st.session_state[lkey] = lk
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
                    li = lock_info.get(key)
                    if li and li.get("notice"):
                        st.caption("Previous plan ended: " + li["notice"])
                    if li and li.get("state"):
                        st.markdown(f"**{title}** (locked at {li['at']}, price was {li['price']:,.2f})")
                        (st.success if li["state"] == "ENTER_NOW" else st.warning if li["state"] in ("PASSED", "BELOW_ZONE") else st.info)(li["text"])
                        if p.get("entry") is not None:
                            t_ = p["targets"]
                            st.markdown(f"**Entry {p['entry']:,.2f} | Stop {p['stop']:,.2f} | T1 {t_[0]:,.2f} · T2 {t_[1]:,.2f} · T3 {t_[2]:,.2f}**")
                        if li.get("market"):
                            st.caption(li["market"] + ". Your locked plan above does not change until it is entered, cancelled, missed or reset.")
                        if st.button("Take the new levels now (reset this plan)", key=f"tp_reset_{selected}_{timeframe}_{key}"):
                            _lk = st.session_state.get(f"_tp_lock_{selected}_{timeframe}") or {}
                            _lk.pop(key.upper(), None)
                            st.session_state[f"_tp_lock_{selected}_{timeframe}"] = _lk
                            st.rerun()
                    else:
                        st.markdown(f"**{title}**: {p['status'].replace('_', ' ').title()}")
                    st.write(tpl.plan_text(p, atr, price))
                    if key.upper() in held_note:
                        nm, held, live_ = held_note[key.upper()]
                        st.caption(f"Trigger held at {held:,.2f}. The live rolling {nm} has moved to {live_:,.2f}, but a level that follows the price can never be pre-placed. "
                                   "It resets when the level is hit, the price moves more than 4 ATR away, or the day changes.")
                    if p.get("note") and p.get("entry") is not None:
                        st.caption(p["note"])
                    if p.get("entry") is not None:
                        st.caption(f"Plan is void if price closes beyond the stop {p['stop']:,.2f}. Targets use the app's own 2R / 3R / 4R.")
            lv = sorted(plan["levels"].items(), key=lambda t: -t[1])
            st.dataframe(pd.DataFrame([{"Level": n, "Price": round(v, 2), "From price (ATR)": round((v - price) / atr, 2)} for n, v in lv]),
                         use_container_width=True, hide_index=True)
            _option_section(st, selected, plan, price, live_quotes, live_debug)
            st.caption("A plan is a preparation, not a prediction. Enter only when price reaches the trigger or the zone, and size the trade by the stop shown. "
                       "Levels come from the app's own support/resistance, last 20 candles, previous day, opening range, VWAP and EMA20.")
    except Exception as exc:
        if log_error:
            try:
                log_error("trade_plan_card", exc)
            except Exception:
                pass


def _option_section(st, selected, plan, price, live_quotes=None, live_debug=None):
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
            if callable(live_debug) and st.checkbox("Show quote debug (what was asked from Upstox and what came back)", value=False, key=f"op_debug_{u}_{side}"):
                try:
                    st.json(live_debug())
                except Exception:
                    st.caption("No debug information yet.")
            for n in r["notes"]:
                st.caption(n)
            st.caption(f"Updated {_clock_text()}. Only the INDEX levels are locked. Every premium number moves with the market: 'Live now' at each refresh, and 'At plan entry', stop and targets "
                       "are re-worked at each refresh from the locked index levels, the live premium and the time left to expiry.")
            _buy_now_table(st, opl, u, side, p, price, kw, expiry, live_quotes, r)
            if lq:
                miss = [x["strike"] for x in r["rows"] if not x.get("live_premium")]
                if miss:
                    st.caption(f"No live quote came back for strike(s) {', '.join(str(m) for m in miss)} (Upstox answered for {len(r['rows']) - len(miss)} of {len(r['rows'])}). "
                               "Those rows are estimated with the volatility implied by the quotes that did arrive. If it keeps happening, check 'option_card_ltp' in the error log.")
            if expiry is not None and lq:
                _live_exp = next(iter(lq.values())).get("expiry")
                if _live_exp and _live_exp != expiry:
                    st.warning(f"The expiry you typed ({expiry}) is not the nearest live contract ({_live_exp}); the live expiry is used. Clear the expiry box to let the app choose it.")
            if not r.get("used_live"):
                st.caption("No live option quote: connect Upstox (Settings) to see the current premium of each strike. Until then the premiums are a model estimate.")
            else:
                st.caption("'Live now' is the Upstox quote of that strike right now. 'At plan entry' is the premium expected when the index reaches the plan entry.")
            st.caption("Rule: exit when the INDEX hits its stop, even if the premium stop is not reached yet. The premium stop shown is only where the premium is expected to be then.")


def _clock_text():
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%H:%M:%S IST")


def _buy_now_table(st, opl, u, side, p, price, kw, expiry, live_quotes, r_plan):
    """'If you buy NOW': the same locked index stop / targets, but measured from the CURRENT index price and the live premium.
    Shown only while the index is between the stop and T1 (otherwise buying now makes no sense for this plan)."""
    try:
        sg = 1.0 if side == "BUY" else -1.0
        if not (sg * (price - p["stop"]) > 0 and sg * (p["targets"][0] - price) > 0):
            return
        r0 = opl.option_plan(u, side, price, price, p["stop"], p["targets"], expiry=expiry, **kw)
        if not r0.get("available"):
            return
        lq0 = {}
        if callable(live_quotes):
            try:
                lq0 = live_quotes(u, side, r0["strikes"]) or {}
            except Exception:
                lq0 = {}
        if lq0:
            first = next(iter(lq0.values()))
            r1 = opl.option_plan(u, side, price, price, p["stop"], p["targets"], expiry=first.get("expiry") or expiry, lot=first.get("lot") or None,
                                 live={k: v["ltp"] for k, v in lq0.items()}, **kw)
            if r1.get("available"):
                r0 = r1
        st.markdown(f"**If you buy NOW (index {price:,.2f}):** same locked index stop {p['stop']:,.2f} and targets, premiums measured from the live price"
                    + ("" if r0.get("used_live") else " (model estimate: no live quote)"))
        st.dataframe(pd.DataFrame([{"Strike": f"{x['strike']} {x['type']} ({x['label']})", "Buy at (now)": x["premium"], "Stop at": x["stop_premium"],
                                    "T1": x["t1"], "T2": x["t2"], "T3": x["t3"], "Loss % at stop": x["stop_loss_pct"], "T1 reward : risk": x["rr_t1"],
                                    "Risk / lot Rs": x["risk_per_lot"], "Risk total Rs": x["risk_total"]} for x in r0["rows"]]),
                     use_container_width=True, hide_index=True)
        if abs(price - p["entry"]) > 0.1 * 1.0:
            st.caption(f"The plan entry is {p['entry']:,.2f}. If the plan state above says WAITING, this table is only for reference: the plan wants you to wait for that level.")
    except Exception:
        pass
