"""Real-trade readiness check. READ-ONLY: it looks at facts the dashboard already has and says what is missing before real money. It never changes a setting or places an order.
evaluate(facts) -> list of (area, check, status, detail); status is PASS / WARN / FAIL. Items that cannot exist without a broker connection or a server are listed as
FAIL (BLOCKER) on purpose, so the score cannot look better than reality. Pure functions."""

BLOCKER = "BLOCKER"


def _f(facts, key, default=None):
    v = facts.get(key, default)
    return default if v is None else v


def evaluate(facts):
    f = facts or {}
    out = []

    def add(area, check, status, detail, blocker=False):
        out.append({"Area": area, "Check": check, "Status": status, "Detail": detail, "Blocks real money": bool(blocker and status != "PASS")})

    # ---- data and infrastructure
    add("Data", "Permanent storage", "PASS" if f.get("storage_permanent") else "FAIL",
        "Journal and logs survive a restart." if f.get("storage_permanent") else "Data can vanish on restart. Turn on the cloud database or a data folder.", True)
    feed = f.get("feed_ok")
    add("Data", "Live price feed", "PASS" if feed else ("WARN" if feed is None else "FAIL"), "Candles are loading." if feed else "No candles right now.")
    age = f.get("candle_age_min")
    if age is not None:
        add("Data", "Candle freshness", "PASS" if age <= 5 else ("WARN" if age <= 20 else "FAIL"), f"Latest candle is {age:.0f} min old (during market hours).")
    tok = f.get("upstox_token")
    add("Data", "Upstox login (option premiums)", "PASS" if tok else "WARN", "Token present for this session." if tok else "Not logged in: option premium tests and live premiums are off. Token expires every day.")
    errs = f.get("errors_last_hour")
    if errs is not None:
        add("Data", "Errors in the last hour", "PASS" if errs == 0 else ("WARN" if errs < 10 else "FAIL"), f"{errs} logged errors." + (f" Main sources: {f['errors_top']}." if f.get("errors_top") else ""))

    # ---- execution
    alive = f.get("worker_alive")
    add("Execution", "Background exit worker", "PASS" if alive else "WARN",
        "Running; checks Auto-Exit trades about every 15 s." if alive else "Not running right now. Stops are only checked when the page is open or the worker is awake.")
    add("Execution", "Stop-loss enforced while your computer / app is off", "FAIL",
        "The stop lives inside this app. If the app sleeps or is closed, nothing stops the loss. Real trading needs a stop order at the broker/exchange or an always-on server.", True)
    add("Execution", "Real order placement through a broker", "FAIL", "Not built. The dashboard is paper only: no order, no rejection handling, no partial fills.", True)
    add("Execution", "Day-end square-off", "PASS" if f.get("squareoff_on") else "WARN",
        "ON: open paper trades are closed at the set time while the page is open." if f.get("squareoff_on") else "OFF: open trades can carry overnight (a broker would close intraday positions itself).")
    stale = f.get("open_older_than_1d")
    if stale is not None:
        add("Execution", "Trades left open overnight", "PASS" if stale == 0 else "WARN", f"{stale} open trade(s) older than a day.")

    # ---- risk
    dl, mt, rp = f.get("risk_daily_limit"), f.get("risk_max_trades"), f.get("risk_pct")
    add("Risk", "Daily loss limit set", "PASS" if dl and dl > 0 else "FAIL", f"Rs {dl:,.0f} per day." if dl else "No daily loss limit.", True)
    add("Risk", "Max trades per day set", "PASS" if mt and mt > 0 else "WARN", f"{mt} trades per day." if mt else "No limit.")
    if rp is not None:
        add("Risk", "Risk per trade", "PASS" if rp <= 1.0 else ("WARN" if rp <= 2.0 else "FAIL"), f"{rp:g}% of capital per trade (1% or less is the usual starting point).")
    add("Risk", "Kill switch (close all and halt)", "PASS" if f.get("kill_switch", True) else "FAIL", "Available on the risk panel.")

    # ---- paper track record (what the dashboard really took)
    n = f.get("valid_closed_trades", f.get("closed_trades"))
    if n is not None:
        add("Track record", "Closed paper trades (without instant exits)", "PASS" if n >= 30 else ("WARN" if n >= 10 else "FAIL"), f"{n} trades (30 or more before trusting any win rate).", True)
    ex = f.get("journal_expectancy_r")
    if ex is not None and (n or 0) >= 10:
        add("Track record", "Paper expectancy after costs (without instant exits)", "PASS" if ex > 0.1 else ("WARN" if ex > 0 else "FAIL"),
            f"{ex:+.2f} R per closed trade (R = the planned loss of each trade). It has to be clearly above zero before real money.", True)
    gt = f.get("gap_trades")
    if gt is not None:
        gr, tl = f.get("gap_rupees", 0.0), f.get("valid_loss_rupees", 0.0)
        add("Execution", "Losses much bigger than the planned stop", "PASS" if gt == 0 else "WARN",
            "None." if gt == 0 else f"{gt} loss(es) were more than 1.5x the planned risk; Rs {gr:,.0f} of the Rs {tl:,.0f} total losses is execution gap (stop checked late, app closed, gap), not strategy.")
    sus = f.get("suspect_fast_exits")
    if sus is not None:
        add("Track record", "Trades closed within 2 minutes of entry", "PASS" if sus == 0 else "WARN",
            "None." if sus == 0 else f"{sus} trade(s) closed almost instantly: most likely the old option price-mismatch bug, not a real result. They are left out of the numbers above.")

    # ---- the rules (blocked signals traded anyway). A loss here is GOOD: it means the blocks protect the account.
    sc = f.get("replay")
    if not sc:
        add("Rules check", "Blocked signals traded anyway", "WARN", "Not enough replayed trades yet (needs the whole trading day loaded, one timeframe at a time).")
    else:
        t, avg = sc.get("trades", 0), sc.get("avg_r", 0)
        add("Rules check", "Number of replayed trades", "PASS" if t >= 30 else "WARN", f"{t} trades over {sc.get('days', 0)} day(s); 30 or more before trusting the result.")
        add("Rules check", "Do the blocks protect the account?", "PASS" if avg <= -0.1 else ("WARN" if avg < 0.1 else "FAIL"),
            f"Blocked signals taken anyway would have made {avg:+.2f} R per trade (profit factor {sc.get('profit_factor') if sc.get('profit_factor') is not None else 'n/a'}, "
            f"worst drawdown {sc.get('max_dd_r', 0):.1f} R). Negative = the blocks save you from losers; clearly positive = the rules are too strict.")
    return out


def score(checks):
    """(percent for the paper dashboard, number of blockers for real money). PASS = 1, WARN = 0.5, FAIL = 0."""
    if not checks:
        return 0, 0
    pts = sum(1.0 if c["Status"] == "PASS" else 0.5 if c["Status"] == "WARN" else 0.0 for c in checks)
    return round(100.0 * pts / len(checks)), sum(1 for c in checks if c["Blocks real money"])
