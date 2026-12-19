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
        add("Data", "Errors in the last hour", "PASS" if errs == 0 else ("WARN" if errs < 10 else "FAIL"), f"{errs} logged errors.")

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

    # ---- paper track record (what the dashboard really did)
    n = f.get("closed_trades")
    if n is not None:
        add("Track record", "Closed paper trades", "PASS" if n >= 30 else ("WARN" if n >= 10 else "FAIL"), f"{n} closed trades (30 or more before trusting any win rate).", True)
    ex = f.get("journal_expectancy_r")
    if ex is not None and (n or 0) >= 10:
        add("Track record", "Paper expectancy after costs", "PASS" if ex > 0.1 else ("WARN" if ex > 0 else "FAIL"), f"{ex:+.2f} R per closed trade.", True)
    sus = f.get("suspect_fast_exits")
    if sus is not None:
        add("Track record", "Trades closed within 2 minutes of entry", "PASS" if sus == 0 else "FAIL",
            "None." if sus == 0 else f"{sus} trade(s) closed almost instantly: likely a price-mismatch exit, not a real result. VOID them before judging the record.")

    # ---- replay of blocked signals as real trades (rules and costs as in Settings)
    sc = f.get("replay")
    if not sc:
        add("Replay test", "Replay of blocked signals as real trades", "WARN", "Not enough replayed trades yet (needs the whole trading day loaded, one timeframe at a time).", True)
    else:
        t = sc.get("trades", 0)
        add("Replay test", "Number of replayed trades", "PASS" if t >= 30 else ("WARN" if t >= 10 else "FAIL"), f"{t} trades over {sc.get('days', 0)} day(s).", True)
        add("Replay test", "Average result after real charges", "PASS" if sc.get("avg_r", 0) > 0.1 else ("WARN" if sc.get("avg_r", 0) > 0 else "FAIL"),
            f"{sc.get('avg_r', 0):+.2f} R per trade.", True)
        pf = sc.get("profit_factor")
        add("Replay test", "Profit factor", "PASS" if pf and pf >= 1.3 else ("WARN" if pf and pf >= 1.0 else "FAIL"), "n/a" if pf is None else f"{pf:.2f} (above 1.3 is the usual bar).")
        add("Replay test", "Worst drawdown", "PASS" if sc.get("max_dd_r", 0) <= 8 else ("WARN" if sc.get("max_dd_r", 0) <= 15 else "FAIL"),
            f"{sc.get('max_dd_r', 0):.1f} R (about Rs {sc.get('max_dd_rupees', 0):,.0f} at the set risk).")
        add("Replay test", "Longest losing streak", "PASS" if sc.get("max_losing_streak", 0) <= 6 else "WARN", f"{sc.get('max_losing_streak', 0)} trades in a row.")
    return out


def score(checks):
    """(percent for the paper dashboard, number of blockers for real money). PASS = 1, WARN = 0.5, FAIL = 0."""
    if not checks:
        return 0, 0
    pts = sum(1.0 if c["Status"] == "PASS" else 0.5 if c["Status"] == "WARN" else 0.0 for c in checks)
    return round(100.0 * pts / len(checks)), sum(1 for c in checks if c["Blocks real money"])
