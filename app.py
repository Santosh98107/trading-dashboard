import os
import re
import json
import math
import shutil
import hashlib
import hmac
import gzip
from urllib.parse import quote, urlencode
from datetime import datetime, timedelta, time, timezone
import threading
import time as pytime

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st


def _ec_preflight():
    """Startup self-check, run BEFORE the project modules are imported.

    The app is split into several files that must all sit next to app.py. If one of them is missing, empty (a blank file
    created by mistake in the GitHub editor), truncated, or was uploaded with a doubled extension (database.py.py), Python
    used to fail deep inside an import with a cryptic NameError. This turns that into a plain message naming the file."""
    try:
        here = os.path.dirname(os.path.abspath(__file__))
    except Exception:
        here = os.getcwd()
    # file -> (text that must be inside it, minimum size in bytes, approximate size of the correct file)
    expected = {
        "database.py": ("DATA_DIR = os.environ.get", 15000, "30 KB"),
        "risk_manager.py": ("def auto_paper_trade_exit", 12000, "25 KB"),
        "ai_engine.py": ("def render_ai_lab", 50000, "99 KB"),
        "runtime_state.py": ("WS_SHARED_STATE", 1500, "3 KB"),
        "institutional_upgrades.py": (None, 0, "your existing file"),   # existence only: its content is yours, never judged
    }
    problems = []
    for fname, (marker, min_size, good_size) in expected.items():
        path = os.path.join(here, fname)
        if not os.path.exists(path):
            problems.append((fname, "MISSING from the repository root", "-", good_size))
            continue
        try:
            size = os.path.getsize(path)
            with open(path, "r", encoding="utf-8", errors="ignore") as _fh:
                text = _fh.read()
        except Exception as exc:
            problems.append((fname, f"cannot be read ({type(exc).__name__})", "-", good_size))
            continue
        if size < min_size or (marker is not None and marker not in text):
            problems.append((fname, "EMPTY or INCOMPLETE (wrong content was uploaded)", f"{size / 1024:.1f} KB", good_size))
    try:
        stray = sorted(f for f in os.listdir(here) if f.endswith(".py.py") or f.endswith(".txt.txt"))
    except Exception:
        stray = []
    if not problems:
        return
    st.set_page_config(page_title="Setup problem", layout="wide")
    st.error("The app cannot start: one or more of its code files is missing or wrong in your GitHub repository.")
    lines = ["| File | Problem | Size now | Correct size |", "|---|---|---|---|"]
    lines += [f"| `{f}` | {why} | {now} | about {good} |" for f, why, now, good in problems]
    st.markdown("\n".join(lines))
    st.markdown(
        "**How to fix:** open each file listed above on GitHub and compare its size with the 'Correct size'. "
        "Then use **Add file > Upload files**, drag in the real file with exactly that name (for example `database.py`), "
        "commit, and press **Reboot app**. Do not create the file with an empty 'Name your file' box."
    )
    if stray:
        st.warning("Files with a doubled extension were found (they are ignored by Python): " + ", ".join(stray) +
                   ". Rename them or delete them.")
    st.stop()


_ec_preflight()
import yfinance as yf
import institutional_upgrades as inst
import runtime_state as rs   # state that must survive Streamlit reruns
try:
    import background_jobs as bgj   # slow scanner / ranking work runs here, off the page
except Exception:
    bgj = None
try:
    import exit_worker as exw       # background Auto-Exit executor (paper trades); optional file
except Exception:
    exw = None
try:
    import trade_health as thl      # Exit Score / Trend Health (optional file)
except Exception:
    thl = None
try:
    import trendlines as tlines     # automatic trendlines (optional file)
except Exception:
    tlines = None
try:
    import advanced_features as afe  # VWAP/OBV/CMF/chop/CPR/opening range/divergence (optional file, shadow mode)
except Exception:
    afe = None
try:
    import market_structure as msb   # dated, non-repainting BOS / CHOCH engine (optional file)
except Exception:
    msb = None
try:
    import futures_oi as foi         # Upstox futures open-interest analysis (optional file)
except Exception:
    foi = None
try:
    import trade_plan as tpl         # trade plan, chase check, open-trade alert maths (optional file)
except Exception:
    tpl = None
try:
    import trade_plan_ui as tpu      # the Dashboard card that shows it (optional file)
except Exception:
    tpu = None
try:
    import data_freshness as dfr     # "newest candle is N min old" line / late warning (optional file)
except Exception:
    dfr = None
try:
    import loss_autopsy as lau       # loss autopsy + approved lessons (optional file)
except Exception:
    lau = None
try:
    import money_flow as mfl         # MFI / Chaikin Money Flow / Chaikin oscillator from futures candles, display only (optional file)
except Exception:
    mfl = None
try:
    import entry_warnings as ewn     # heads-up text for stretched entries (overbought BUY / oversold SELL), warning only (optional file)
except Exception:
    ewn = None
try:
    import market_clock as mck       # opening price / previous close / gap / market state on the Dashboard (optional file)
except Exception:
    mck = None
try:
    import gate_stats as gst         # counts which entry rule blocked signals, display / logging only (optional file)
except Exception:
    gst = None
try:
    import trade_sim as tsm          # replays blocked signals as real trades (T1/T2/T3, trailing stop, day end), test only (optional file)
except Exception:
    tsm = None
try:
    import factor_view as fvw        # shows bullish reasons with + and bearish reasons with -, in separate lists (display only; optional file)
except Exception:
    fvw = None
try:
    import real_costs as rcs         # Indian F&O charges for the replay of blocked signals (optional file)
except Exception:
    rcs = None
try:
    import readiness as rdy          # real-trade readiness checklist (optional file)
except Exception:
    rdy = None
try:
    import mtf_trend as mtt          # MTF label that also checks price vs EMA20 (optional file)
except Exception:
    mtt = None
try:
    import upstox_chain as uoc       # Upstox option chain in the NSE shape (optional file)
except Exception:
    uoc = None
try:
    import option_plan as opl        # index plan -> option premium levels (optional file)
except Exception:
    opl = None
try:
    import option_paper as opp       # option premium paper trading helpers (optional file)
except Exception:
    opp = None
try:
    import order_gateway as ogw      # pre-trade sanity checks + dry-run broker (optional file)
except Exception:
    ogw = None
import inspect as _inspect


def _install_streamlit_compat():
    """Newer Streamlit releases removed `use_container_width`; translate it to width="stretch"
    so the same code runs on old and new Streamlit versions."""
    for _name in ("dataframe", "plotly_chart", "button", "form_submit_button", "download_button", "data_editor", "table"):
        _fn = getattr(st, _name, None)
        if _fn is None or getattr(_fn, "_compat_wrapped", False):
            continue
        try:
            _params = _inspect.signature(_fn).parameters
        except (TypeError, ValueError):
            continue
        if "use_container_width" in _params or "width" not in _params:
            continue

        def _make(fn):
            def _wrapped(*args, **kwargs):
                if "use_container_width" in kwargs:
                    _stretch = kwargs.pop("use_container_width")
                    kwargs.setdefault("width", "stretch" if _stretch else "content")
                return fn(*args, **kwargs)
            _wrapped._compat_wrapped = True
            return _wrapped
        try:
            setattr(st, _name, _make(_fn))
        except Exception:
            pass




def _ec_export(mod):
    """Copy everything a split-out module defines (functions, constants, private helpers) into this
    file's namespace so the rest of the app keeps using the same names as before."""
    for _k, _v in vars(mod).items():
        if _k.startswith("__") or isinstance(_v, type(os)):
            continue
        globals()[_k] = _v


_install_streamlit_compat()
# Visible deployment marker: confirms which source file Streamlit Cloud is running.
APP_BUILD_ID = "2026-11-21-FINAL"
# Optional integrations: Yahoo mode must still start if Angel SDK/TOTP or
# the auto-refresh helper is not installed.
try:
    import pyotp
except ImportError:
    pyotp = None

try:
    from SmartApi import SmartConnect
except ImportError:
    SmartConnect = None

try:
    from streamlit_autorefresh import st_autorefresh
except ImportError:
    st_autorefresh = None

SMART_API_AVAILABLE = SmartConnect is not None and pyotp is not None
AUTO_REFRESH_AVAILABLE = st_autorefresh is not None

SMART_WS_AVAILABLE = False
try:
    from SmartApi.smartWebSocketV2 import SmartWebSocketV2
    SMART_WS_AVAILABLE = True
except Exception:
    SMART_WS_AVAILABLE = False

st.set_page_config(page_title="Elite Trading Dashboard Final Ultimate", layout="wide")

# Permanent storage: bring the saved database back BEFORE anything opens it (a redeploy/reboot wipes the disk).
# Optional: if durable_store.py was not uploaded, or nothing is configured, the app runs exactly as before.
try:
    import durable_store
    durable_store.restore_if_needed()
except Exception as _durable_err:
    durable_store = None
    _DURABLE_IMPORT_ERROR = str(_durable_err)

# FILES / CONFIG constants, IST helpers, auth helpers and journal I/O now come from database.py
import database
if not hasattr(database, "DATA_DIR"):
    st.error("Python loaded a 'database' module that is not this app's database.py (loaded from: "
             f"{getattr(database, '__file__', 'unknown location')}). Make sure database.py from the latest upload is in the repository "
             "root next to app.py, then press Reboot app.")
    st.stop()
_ec_export(database)

MAX_WS_RETRIES = 5
WS_RETRY_DELAY_SEC = 5

MIN_RR_REQUIRED = 2.0
IDEAL_RR = 3.0
STRICT_TRADE_ONLY_STRONG = False
# Configurable group weights applied to the signal engine (1.0 = unchanged).
# Defaults tuned for intraday option BUYING (were all 1.0). The Settings > Signal Engine Weights boxes can still override them per session.
SIGNAL_WEIGHTS = {"trend": 1.5, "momentum": 1.8, "price_action": 1.2,
                  "mtf": 1.5, "options": 0.7, "institutional": 1.2, "macro": 0.4, "smart_money": 0.2, "option_flow": 1.8}
DISABLE_BUY_BIAS_TRADING = False
DISABLE_SELL_BIAS_TRADING = False
MANDATORY_ADX = 20
MANDATORY_MTF_ALIGN_COUNT = 2
SIGNAL_EXPIRY_MINUTES = 3
HIGH_QUALITY_SIGNAL_MIN_SCORE = 75
MAX_SIGNAL_DUPLICATE_WINDOW_MIN = 10
NO_TRADE_NEAR_SR_PCT = 0.08  # legacy display threshold; engine uses an ATR-aware level buffer
GAP_FILTER_PCT = 0.75
HIGH_VOL_ATR_PCT = 1.8
SIDEWAYS_ADX_MAX = 18
TRENDING_ADX_MIN = 25
MIN_VALIDATION_SCORE_FOR_ALERT = 70
DEFAULT_INITIAL_BALANCE = 100000.0
DATA_INTEGRITY_MIN_ROWS = 30
BACKUP_RETENTION_COUNT = 30
USE_POLLING_AS_PRIMARY = False  # WebSocket is primary for Angel live LTP; REST polling is fallback.

WS_STATE_LOCK = rs.WS_STATE_LOCK          # persistent objects (see runtime_state.py)
WS_SHARED_STATE = rs.WS_SHARED_STATE

# =========================================================
# BASIC UTILITIES
# =========================================================
# IST_OFFSET, ist_now(), now_str() now come from database.py


IST_TZ_NAME = "Asia/Kolkata"


def to_ist_naive_index(frame):
    """Return a copy of an OHLCV frame whose DatetimeIndex is naive Indian Standard Time.

    Yahoo returns UTC (or exchange-local) timestamps; broker feeds (Angel/Upstox) are already
    naive IST. Normalising everything to naive IST keeps charts, VWAP day-grouping, session
    filters and 'last candle' labels consistent and correct for Indian users.
    """
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        return frame
    out = frame.copy()
    idx = pd.to_datetime(out.index, errors="coerce")
    try:
        if getattr(idx, "tz", None) is not None:
            idx = idx.tz_convert(IST_TZ_NAME).tz_localize(None)
    except Exception:
        pass
    out.index = idx
    out.index.name = frame.index.name
    return out[~out.index.isna()]


def ts_to_ist_text(ts, with_seconds=True):
    """Format a timestamp as Indian time. tz-aware values are converted; naive values are assumed IST."""
    try:
        stamp = pd.Timestamp(ts)
        if stamp.tzinfo is not None:
            stamp = stamp.tz_convert(IST_TZ_NAME).tz_localize(None)
        return stamp.strftime("%Y-%m-%d %H:%M:%S" if with_seconds else "%Y-%m-%d %H:%M") + " IST"
    except Exception:
        return str(ts)


def market_session_status(now=None):
    """NSE cash-market session in IST: pre-open 09:00-09:15, regular 09:15-15:30 (Mon-Fri).
    Exchange holidays are not detected."""
    now = now or ist_now()
    t = now.time()
    if now.weekday() >= 5:
        return {"code": "closed", "label": "Market closed (weekend)"}
    if t < time(9, 0):
        return {"code": "closed", "label": "Market closed (before pre-open 09:00 IST)"}
    if t < time(9, 8):
        return {"code": "pre_open", "label": "NSE pre-open: order collection (09:00-09:08 IST)"}
    if t < time(9, 15):
        return {"code": "pre_open", "label": "NSE pre-open: matching / buffer (09:08-09:15 IST)"}
    if t <= time(15, 30):
        return {"code": "open", "label": "Market open (09:15-15:30 IST)"}
    return {"code": "closed", "label": "Market closed (after 15:30 IST)"}


def _storage_is_permanent():
    """True when data survives a restart: either ELITE_DATA_DIR is set, or the cloud (Supabase) copy of the database is connected.
    Same test the sidebar uses, so the Health page and the sidebar cannot disagree. Never raises."""
    try:
        if STORAGE_IS_CONFIGURED:
            return True
    except Exception:
        pass
    try:
        return bool(durable_store is not None and durable_store.status().get("configured"))
    except Exception:
        return False


def _gs_replay_settings():
    """Everything the blocked-signal replay needs, from Settings and the dashboard's own risk state. Never raises."""
    ss = st.session_state
    sq = str(ss.get("gs_squareoff", "15:15"))
    cfg = {"next_open": bool(ss.get("gs_next_open", True)), "slip_atr": float(ss.get("gs_entry_slip_atr", 0.05)), "squareoff": sq if sq[:1].isdigit() else ""}
    try:
        rs_ = load_risk_state()
        risk_pct = float(rs_.loc[0, "RiskPerTradePct"])
        daily_loss = float(rs_.loc[0, "DailyLossLimit"])
        max_tr = int(rs_.loc[0, "MaxTradesPerDay"])
    except Exception:
        risk_pct, daily_loss, max_tr = 1.0, 2000.0, 5
    capital = float(ss.get("gs_capital", 100000.0))
    risk_rs = max(capital * risk_pct / 100.0, 1.0)
    rates = None
    if rcs is not None:
        rates = {k: float(ss.get("gs_rate_" + k, v)) for k, v in rcs.DEFAULT_RATES.items()}
    exact = {"rates": rates, "risk_rupees": risk_rs, "spread_pct": float(ss.get("gs_spread_pct", 1.0))} if (rcs is not None and bool(ss.get("gs_exact", True))) else None
    rules = {}
    if bool(ss.get("gs_use_risk", True)):
        rules = {"max_per_day": max_tr, "daily_loss_r": round(daily_loss / risk_rs, 2), "cooldown_min": float(ss.get("cooldown_min", 0) or 0)}
    mode = {"Index only": "index", "Option premium only": "premium"}.get(str(ss.get("gs_basis", "Auto")), "auto")
    kw = dict(mode=mode, cost_bps=float(ss.get("gs_cost_bps", ss.get("paper_cost_bps", 2.0))), stop_slip_atr=float(ss.get("gs_stop_slip_atr", 0.1)),
              opt_cost_pct=float(ss.get("gs_opt_cost_pct", 1.0)), opt_stop_slip_pct=float(ss.get("gs_opt_stop_slip_pct", 1.0)),
              opt_fee_pct=float(ss.get("gs_opt_fee_pct", 0.35)), exact=exact)
    kw["sig"] = tsm.cfg_sig(cfg) if tsm is not None else None
    return {"cfg": cfg, "kw": kw, "rules": rules, "capital": capital, "risk_pct": risk_pct, "risk_rs": risk_rs, "independent": bool(ss.get("gs_indep", True))}


def _opt_repair_open_symbols():
    """An option paper trade must carry its own contract name in the Symbol column. The feature snapshot used to overwrite it with the bare index
    name ("NIFTY"), so the index price was compared with option premium levels and the trade 'hit' T3 within seconds (fake win). This renames any OPEN
    option row that still says just the index name, so the index auto-exit ignores it. Never raises; returns the number of rows renamed."""
    try:
        import re as _re
        jj = load_journal()
        if jj is None or jj.empty or "Notes" not in jj.columns:
            return 0
        m = (jj["Status"].astype(str).str.upper().eq("OPEN") & jj["Notes"].astype(str).str.contains("[ikey=", regex=False)
             & jj["Symbol"].astype(str).str.upper().isin(["NIFTY", "BANKNIFTY", "SENSEX", "FINNIFTY"]))
        if not m.any():
            return 0
        for _ix in jj.index[m]:
            _n = str(jj.at[_ix, "Notes"])
            _t = _re.search(r"\b(CE|PE)\b", _n)
            _k = _re.search(r"\[ikey=[A-Z_]+\|([^\]]+)\]", _n)
            _e = _re.search(r"\[exp=([0-9-]+)\]", _n)
            jj.at[_ix, "Symbol"] = f"{jj.at[_ix, 'Symbol']} OPT {_t.group(1) if _t else ''} {_e.group(1) if _e else ''} #{_k.group(1) if _k else ''}".replace("  ", " ")
        save_journal(jj)
        return int(m.sum())
    except Exception as exc:
        log_app_error("opt_repair_symbols", exc)
        return 0


# Password hashing, backups, CSV safety, journal / paper / risk state now live in database.py

# =========================================================
# AUTH
# =========================================================
def login_panel():
    init_users()
    if "logged_in" not in st.session_state:
        st.session_state.logged_in = False
    if "username" not in st.session_state:
        st.session_state.username = ""

    if not st.session_state.logged_in:
        st.sidebar.subheader("Login")
        username = st.sidebar.text_input("Username", value=DEFAULT_ADMIN_USERNAME)
        password = st.sidebar.text_input("Password", type="password")

        if st.sidebar.button("Login"):
            try:
                _u_in, _p_in = username.strip(), password.strip()
                if ALWAYS_ALLOW_DEFAULT_LOGIN and _u_in == DEFAULT_ADMIN_USERNAME and _p_in == DEFAULT_ADMIN_PASSWORD:
                    # Default login always works; also repair users.csv so it stays consistent.
                    try:
                        _users = safe_read_csv(USERS_FILE, pd.DataFrame(columns=["username", "password"]))
                        if _users.empty or not {"username", "password"}.issubset(_users.columns):
                            _users = pd.DataFrame(columns=["username", "password"])
                        _m = _users["username"].astype(str).str.strip() == DEFAULT_ADMIN_USERNAME
                        if _m.any():
                            if not verify_password(_p_in, str(_users.loc[_m, "password"].iloc[0])):
                                _users.loc[_m, "password"] = hash_password(_p_in)
                        else:
                            _users = pd.concat([_users, pd.DataFrame([{"username": _u_in, "password": hash_password(_p_in)}])], ignore_index=True)
                        safe_write_csv(_users, USERS_FILE)
                    except Exception:
                        pass
                    st.session_state.logged_in = True
                    st.session_state.username = _u_in
                    st.session_state.pop("login_failures", None)
                    st.rerun()
                users = db_read(USERS_FILE)
                rows = users[users["username"].astype(str).str.strip() == _u_in]
                stored = str(rows["password"].iloc[0]).strip() if not rows.empty else ""
                password_ok = verify_password(_p_in, stored if stored else hash_password("x"))
                if not rows.empty and password_ok:
                    if needs_password_upgrade(stored):
                        users.loc[rows.index[0], "password"] = hash_password(_p_in)
                        safe_write_csv(users, USERS_FILE)
                    st.session_state.logged_in = True
                    st.session_state.username = _u_in
                    st.session_state.pop("login_failures", None)
                    st.rerun()
                else:
                    st.sidebar.error("Invalid username or password")
            except Exception as e:
                st.sidebar.error(f"Login error: {e}")

        # Forgot password: reset with the owner's RESET_KEY (st.secrets / environment).
        with st.sidebar.expander("Forgot password?", expanded=False):
            if not _reset_key():
                st.caption("To enable resets, add RESET_KEY = \"your-secret\" in Streamlit "
                           "App settings > Secrets (or as an environment variable), then reboot the app. "
                           f"Until then, the default login {DEFAULT_ADMIN_USERNAME} / {DEFAULT_ADMIN_PASSWORD} still works.")
            with st.form("forgot_password_form", clear_on_submit=True):
                fp_user = st.text_input("Username", value=DEFAULT_ADMIN_USERNAME, key="fp_user")
                fp_key = st.text_input("Reset key", type="password", key="fp_key")
                fp_new = st.text_input("New password (minimum 6 characters)", type="password", key="fp_new")
                fp_conf = st.text_input("Confirm new password", type="password", key="fp_conf")
                fp_submit = st.form_submit_button("Reset Password", use_container_width=True)
            if fp_submit:
                try:
                    _ok, _msg = reset_password_with_key(fp_user, fp_key, fp_new, fp_conf)
                except Exception as _e:
                    _ok, _msg = False, f"Reset failed: {_e}"
                (st.success if _ok else st.error)(_msg)
        st.stop()

    st.sidebar.success(f"Logged in as: {st.session_state.username}")
    try:   # warn if the old default credential is still active
        _u = db_read(USERS_FILE)
        _row = _u[_u["username"].astype(str).str.strip() == st.session_state.username]
        st.session_state["pwd_is_default"] = bool(not _row.empty and verify_password(DEFAULT_ADMIN_PASSWORD, str(_row["password"].iloc[0])))
        if not _row.empty and verify_password("admin123", str(_row["password"].iloc[0])):
            st.sidebar.warning("Default password (admin123) is active. Open 'Change / Reset Password' below to set your own.")
    except Exception:
        pass
    try:
        _durable_on = bool(durable_store is not None and durable_store.status().get("configured"))
    except Exception:
        _durable_on = False
    if not STORAGE_IS_CONFIGURED and os.path.exists("/mount/src"):
        if _durable_on:
            st.sidebar.caption("☁ Permanent storage is ON: your journal and paper account are saved to the cloud and restored after a restart.")
        else:
            st.sidebar.warning("Journal and paper account are stored on temporary disk and will be erased on restart. "
                               "Set up Permanent storage in Settings (or ELITE_DATA_DIR on a persistent volume).")

    # Password reset/change is available only inside an authenticated session.
    # The current password is verified before the stored hash is replaced.
    with st.sidebar.expander("Change / Reset Password", expanded=bool(st.session_state.get("pwd_is_default", False))):
        with st.form("change_logged_in_password_form", clear_on_submit=True):
            current_password = st.text_input("Current password", type="password", key="pwd_reset_current")
            new_password = st.text_input("New password (minimum 6 characters)", type="password", key="pwd_reset_new")
            confirm_password = st.text_input("Confirm new password", type="password", key="pwd_reset_confirm")
            submit_password_change = st.form_submit_button("Update Password", use_container_width=True)
        if submit_password_change:
            changed, message = update_logged_in_password(
                st.session_state.username, current_password, new_password, confirm_password
            )
            if changed:
                st.success(message)
            else:
                st.error(message)
        st.caption("For account security, the current password is required. Passwords are stored as hashes, not plain text.")

    if st.sidebar.button("Logout", key="logout_button"):
        st.session_state.logged_in = False
        st.session_state.username = ""
        st.rerun()


# =========================================================
# DATA FETCH
# =========================================================




def _yahoo_chart_api_frame(ticker, interval, period, use_breaker=True):
    """Fetch actual Yahoo chart OHLCV directly, avoiding yfinance schema drift.

    use_breaker=False is used by the parallel scanner so that a couple of slow requests cannot
    make every remaining stock be skipped."""
    if use_breaker and pytime.time() < rs.YAHOO_NET_DOWN_UNTIL:
        return pd.DataFrame(), "Yahoo temporarily skipped after a recent network failure (retrying shortly)"
    range_value = str(period or "7d").lower()
    allowed_ranges = {"1d", "5d", "7d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max",
                      "30d", "60d", "90d", "180d", "3y"}
    if range_value not in allowed_ranges:
        range_value = "7d"
    # Yahoo chart API accepts common range tokens; normalize day-count aliases.
    # (Previously "180d" and "3y" were not recognised and silently became "7d", so the 1h and 1d
    #  charts received only a handful of candles and never produced a usable price/indicators.)
    range_value = {"30d": "1mo", "60d": "3mo", "90d": "3mo", "180d": "6mo", "3y": "5y"}.get(range_value, range_value)
    params = {
        "range": range_value,
        "interval": str(interval),
        "includePrePost": "false" if str(interval) in ("1d", "5d", "1wk", "1mo") else "true",
        "events": "div,splits",
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
        "Accept": "application/json,text/plain,*/*",
    }
    last_error = None
    _net_failures = 0
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        url = f"https://{host}/v8/finance/chart/{quote(str(ticker), safe='^.-')}"
        try:
            _t0 = pytime.time()
            response = requests.get(url, params=params, headers=headers, timeout=(3, 6))
            if response.status_code == 429 and (pytime.time() - _t0) < 3:   # rate limited: one quick retry
                pytime.sleep(0.8)
                response = requests.get(url, params=params, headers=headers, timeout=(3, 6))
            response.raise_for_status()
            payload = response.json()
            chart = payload.get("chart", {})
            if chart.get("error"):
                err = chart["error"]
                raise RuntimeError(str(err.get("description") or err.get("code") or err))
            results = chart.get("result") or []
            if not results:
                raise RuntimeError("Yahoo chart API returned no result")
            item = results[0]
            stamps = item.get("timestamp") or []
            quote_rows = ((item.get("indicators") or {}).get("quote") or [{}])[0]
            if not stamps or not quote_rows:
                raise RuntimeError("Yahoo chart response has no timestamps or OHLCV quote")
            frame = pd.DataFrame({
                "Open": quote_rows.get("open", []),
                "High": quote_rows.get("high", []),
                "Low": quote_rows.get("low", []),
                "Close": quote_rows.get("close", []),
                "Volume": quote_rows.get("volume", []),
            }, index=pd.to_datetime(stamps, unit="s", utc=True))
            frame.index.name = "Datetime"
            frame = frame.dropna(subset=["Open", "High", "Low", "Close"])
            if frame.empty:
                raise RuntimeError("Yahoo chart response contained no complete OHLC candles")
            frame["Volume"] = pd.to_numeric(frame["Volume"], errors="coerce").fillna(0)
            for col in ("Open", "High", "Low", "Close"):
                frame[col] = pd.to_numeric(frame[col], errors="coerce")
            frame = frame.dropna(subset=["Open", "High", "Low", "Close"])
            frame = frame.loc[~frame.index.duplicated(keep="last")].sort_index()
            rs.YAHOO_LAST_ERRORS.pop(str(ticker), None)
            return to_ist_naive_index(frame), None
        except Exception as exc:
            last_error = f"{host}: {type(exc).__name__}: {exc}"
            if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
                _net_failures += 1
    if _net_failures >= 2 and use_breaker:
        rs.YAHOO_NET_DOWN_UNTIL = pytime.time() + 45
    rs.YAHOO_LAST_ERRORS[str(ticker)] = str(last_error)[:300]
    return pd.DataFrame(), last_error


@st.cache_data(max_entries=32, ttl=8, show_spinner=False)
def _fetch_data_raw(ticker, interval, period):
    """Reliable Yahoo OHLCV loader: chart endpoint first, yfinance as fallback."""
    needed = ["Open", "High", "Low", "Close", "Volume"]
    errors = []
    try:
        frame, direct_error = _yahoo_chart_api_frame(ticker, interval, period)
        if not frame.empty:
            rs.YAHOO_FETCH_DIAGNOSTICS = {
                "status": "success", "source": "Yahoo Chart API", "rows": int(len(frame)), "error": None,
                "last_candle": str(frame.index[-1]),
            }
            return frame[needed].copy()
        if direct_error:
            errors.append("Yahoo Chart API: " + direct_error)

        # Compatibility fallback for installations where Yahoo's chart host is blocked.
        raw = pd.DataFrame()
        _yf_t0 = pytime.time()
        if pytime.time() < rs.YF_NET_DOWN_UNTIL:
            errors.append("yfinance skipped: recent failure (retrying shortly)")
        else:
            try:
                raw = yf.download(
                    ticker, interval=interval, period=period, progress=False,
                    auto_adjust=False, threads=False, timeout=6,
                    multi_level_index=False,
                )
            except TypeError:
                try:
                    raw = yf.download(
                        ticker, interval=interval, period=period, progress=False,
                        auto_adjust=False, threads=False, timeout=6,
                    )
                except Exception as exc:
                    raw = pd.DataFrame()
                    errors.append(f"yfinance download compatibility fallback: {type(exc).__name__}: {exc}")
            except Exception as exc:
                raw = pd.DataFrame()
                errors.append(f"yfinance download: {type(exc).__name__}: {exc}")
            if (raw is None or getattr(raw, "empty", True)) and (pytime.time() - _yf_t0) > 4.0:
                rs.YF_NET_DOWN_UNTIL = pytime.time() + 45       # slow + empty = dead network: stop re-waiting

        if isinstance(raw, pd.DataFrame) and isinstance(raw.columns, pd.MultiIndex):
            selected_level = None
            selected_count = -1
            for level in range(raw.columns.nlevels):
                values = [str(value) for value in raw.columns.get_level_values(level)]
                count = sum(name in values for name in needed)
                if count > selected_count:
                    selected_level, selected_count = level, count
            if selected_level is not None:
                raw.columns = raw.columns.get_level_values(selected_level)
        if isinstance(raw, pd.DataFrame):
            raw = raw.loc[:, ~pd.Index(raw.columns).duplicated()].copy()
            if all(name in raw.columns for name in needed):
                frame = raw[needed].copy()
            else:
                frame = pd.DataFrame()
        else:
            frame = pd.DataFrame()

        if frame.empty:
            try:
                hist = yf.Ticker(ticker).history(
                    period=period, interval=interval, auto_adjust=False,
                    prepost=True, timeout=10,
                )
                if isinstance(hist, pd.DataFrame) and all(name in hist.columns for name in needed):
                    frame = hist[needed].copy()
            except Exception as exc:
                errors.append(f"yfinance history: {type(exc).__name__}: {exc}")

        if frame.empty:
            message = " | ".join(errors) or "Yahoo returned an empty OHLCV response"
            rs.YAHOO_FETCH_DIAGNOSTICS = {"status": "failed", "source": None, "rows": 0, "error": message}
            log_app_error("fetch_data", message)
            return pd.DataFrame()

        frame.index = pd.to_datetime(frame.index, errors="coerce")
        frame = frame[~frame.index.isna()].copy()
        for col in needed:
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
        frame = frame.dropna(subset=["Open", "High", "Low", "Close"])
        frame["Volume"] = frame["Volume"].fillna(0)
        frame = frame[~frame.index.duplicated(keep="last")].sort_index()
        frame = to_ist_naive_index(frame)
        rs.YAHOO_FETCH_DIAGNOSTICS = {
            "status": "success", "source": "yfinance fallback", "rows": int(len(frame)),
            "error": " | ".join(errors) if errors else None,
            "last_candle": str(frame.index[-1]) if not frame.empty else None,
        }
        return frame
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        rs.YAHOO_FETCH_DIAGNOSTICS = {"status": "failed", "source": None, "rows": 0, "error": message}
        log_app_error("fetch_data", message)
        return pd.DataFrame()




_FETCH_BUDGET_SEC = 7.0        # longest single wait for candles
_RUN_WAIT_BUDGET_SEC = 9.0     # ALL waits for background network work in one refresh share this budget


def _ec_wait_for(fut, want):
    """Wait for a background network job, but never let one refresh spend more than _RUN_WAIT_BUDGET_SEC waiting in total
    (candles + 7 timeframes + option chain + FII/DII used to add up to a minute when the network was slow). Once the budget is
    used, later jobs only report whether they have already finished; their results appear on the next refresh."""
    used = float(st.session_state.get("_ec_wait_used", 0.0))
    allow = max(0.0, min(float(want), _RUN_WAIT_BUDGET_SEC - used))
    t0 = pytime.time()
    try:
        return fut.result(timeout=allow)
    finally:
        st.session_state["_ec_wait_used"] = used + (pytime.time() - t0)


def fetch_data(ticker, interval, period):
    """Time-boxed candle loader. The real (possibly slow) fetch runs in a background thread; this call waits at most
    _FETCH_BUDGET_SEC and otherwise returns the last good candles (marked stale) while the fetch keeps going. The
    next refresh picks up the finished result. A blocked or slow Yahoo can therefore no longer freeze the app."""
    from concurrent.futures import TimeoutError as _FutTimeout
    key = (str(ticker), str(interval), str(period))
    fut = rs.FETCH_PENDING.get(key)
    if fut is None:
        fut = rs.FETCH_POOL.submit(_fetch_data_blocking, ticker, interval, period)
        rs.FETCH_PENDING[key] = fut
    try:
        frame = _ec_wait_for(fut, _FETCH_BUDGET_SEC)
        rs.FETCH_PENDING.pop(key, None)
        return frame
    except _FutTimeout:
        stale = rs.LAST_GOOD_FRAMES.get(key)
        rs.YAHOO_DIAG_BY_KEY[key] = {"status": "slow", "source": "Yahoo (still loading in the background)",
                                     "rows": int(len(stale)) if stale is not None else 0,
                                     "last_candle": str(stale.index[-1]) if stale is not None and len(stale) else None,
                                     "error": "no answer within this refresh's wait budget (still loading in the background)"}
        return stale.copy() if stale is not None and not stale.empty else pd.DataFrame()
    except Exception as exc:
        rs.FETCH_PENDING.pop(key, None)
        log_app_error("fetch_data", exc)
        stale = rs.LAST_GOOD_FRAMES.get(key)
        return stale.copy() if stale is not None and not stale.empty else pd.DataFrame()


def _fetch_data_blocking(ticker, interval, period):
    """Resilient wrapper: retries wider ranges when Yahoo returns nothing, and falls back to the
    last good candles (clearly labelled stale) so the app never goes blank on a temporary Yahoo failure."""
    key = (str(ticker), str(interval), str(period))
    _t_start = pytime.time()
    frame = _fetch_data_raw(ticker, interval, period)
    diag = dict(rs.YAHOO_FETCH_DIAGNOSTICS)
    _fast_empty = (pytime.time() - _t_start) < 6.0     # a dead/blocked network is slow: do not multiply the wait
    if (frame is None or frame.empty) and _fast_empty and str(interval) in ("1m", "2m", "5m"):
        for alt_period in ("5d", "1mo"):
            if alt_period == str(period):
                continue
            alt = _fetch_data_raw(ticker, interval, alt_period)
            if alt is not None and not alt.empty:
                frame, diag = alt, dict(rs.YAHOO_FETCH_DIAGNOSTICS)
                break
    rs.LAST_FETCH_SECONDS[key] = round(pytime.time() - _t_start, 1)
    if frame is not None and not frame.empty:
        rs.LAST_GOOD_FRAMES[key] = frame.copy()
        diag["rows"] = int(len(frame))
        diag["last_candle"] = str(frame.index[-1])
        diag["source"] = diag.get("source") or "Yahoo Finance"
        rs.YAHOO_DIAG_BY_KEY[key] = diag
        return frame
    stale = rs.LAST_GOOD_FRAMES.get(key)
    if stale is not None and not stale.empty:
        rs.YAHOO_DIAG_BY_KEY[key] = {
            "status": "stale", "source": "Yahoo (last good data, live refresh failed)",
            "rows": int(len(stale)), "last_candle": str(stale.index[-1]), "error": diag.get("error"),
        }
        return stale.copy()
    rs.YAHOO_DIAG_BY_KEY[key] = diag
    return pd.DataFrame()


fetch_data.clear = _fetch_data_raw.clear


@st.cache_data(max_entries=32, ttl=5, show_spinner=False)
def fetch_yahoo_ltp(ticker):
    """Return Yahoo's latest quote, or latest real intraday bar if quote metadata is absent.

    A candle close is never described as exchange-real-time LTP. The result
    includes source, timestamp and status so the UI can distinguish them.
    """
    try:
        # Prefer the direct Yahoo chart endpoint; fast_info may be empty or stale
        # for index symbols such as ^NSEI in some yfinance releases.
        for quote_interval, quote_period in (("1m", "1d"), ("5m", "5d")):
            quote_frame, _quote_error = _yahoo_chart_api_frame(ticker, quote_interval, quote_period)
            if quote_frame is not None and not quote_frame.empty:
                last_stamp = pd.Timestamp(quote_frame.index[-1])
                last_price = float(quote_frame["Close"].iloc[-1])
                now = pd.Timestamp.now(tz=last_stamp.tz) if last_stamp.tz is not None else pd.Timestamp(ist_now())
                age = max(0, int((now - last_stamp).total_seconds()))
                return {
                    "price": last_price,
                    "source": f"Yahoo Chart API latest {quote_interval} candle close (not exchange LTP)",
                    "timestamp": ts_to_ist_text(last_stamp),
                    "status": "latest_intraday_bar",
                    "age_seconds": age,
                }
        instrument = yf.Ticker(ticker)
        try:
            info = instrument.fast_info
        except Exception:
            info = None

        # yfinance FastInfo differs across releases; support mapping and attributes.
        for key in ("last_price", "regular_market_price", "lastPrice"):
            try:
                value = info.get(key) if hasattr(info, "get") else None
                if value is None:
                    value = getattr(info, key, None)
                if value is None:
                    try:
                        value = info[key]
                    except Exception:
                        value = None
                value = float(value)
                if np.isfinite(value) and value > 0:
                    return {
                        "price": value,
                        "source": "Yahoo Finance fast_info (latest available quote)",
                        "timestamp": now_str(),
                        "status": "quote_received",
                        "age_seconds": None,
                    }
            except Exception:
                continue

        # Some symbols/releases omit last_price. Use a genuine latest intraday
        # bar, but label it as a candle close—not a real-time exchange LTP.
        for interval in ("1m", "5m"):
            try:
                history = instrument.history(
                    period="1d", interval=interval, auto_adjust=False,
                    prepost=True, timeout=8
                )
                if history is None or history.empty or "Close" not in history.columns:
                    continue
                closes = pd.to_numeric(history["Close"], errors="coerce").dropna()
                if closes.empty:
                    continue
                stamp = pd.Timestamp(closes.index[-1])
                age_seconds = None
                try:
                    now = pd.Timestamp.now(tz=stamp.tz) if stamp.tz is not None else pd.Timestamp.now()
                    age_seconds = max(0, int((now - stamp).total_seconds()))
                    stamp_text = ts_to_ist_text(stamp)
                except Exception:
                    stamp_text = str(stamp)
                price = float(closes.iloc[-1])
                if np.isfinite(price) and price > 0:
                    return {
                        "price": price,
                        "source": f"Yahoo Finance latest {interval} candle close (not exchange LTP)",
                        "timestamp": stamp_text,
                        "status": "latest_intraday_bar",
                        "age_seconds": age_seconds,
                    }
            except Exception:
                continue
    except Exception as exc:
        log_app_error("fetch_yahoo_ltp", exc)

    return {
        "price": None,
        "source": "Yahoo quote and intraday bar unavailable",
        "timestamp": None,
        "status": "no_quote",
        "age_seconds": None,
    }


def resample_ohlcv(df, rule):
    try:
        df = df.copy()
        df.index = pd.to_datetime(df.index, errors="coerce")
        df = df[~df.index.isna()].copy()
        if df.empty:
            return df
        return df.resample(rule).agg({
            "Open": "first",
            "High": "max",
            "Low": "min",
            "Close": "last",
            "Volume": "sum"
        }).dropna()
    except Exception as e:
        log_app_error("resample_ohlcv", e)
        return pd.DataFrame()


def map_angel_interval(timeframe):
    mapping = {
        "1m": "ONE_MINUTE",
        "3m": "ONE_MINUTE",
        "5m": "FIVE_MINUTE",
        "10m": "FIVE_MINUTE",
        "15m": "FIFTEEN_MINUTE",
        "30m": "THIRTY_MINUTE",
        "1h": "ONE_HOUR",
        "1d": "ONE_DAY"
    }
    return mapping.get(timeframe, "FIVE_MINUTE")


def install_smartapi_http_timeout(api):
    """Set the timeout used by SmartAPI's own requests.request call."""
    try:
        # Current smartapi-python uses self.timeout in SmartConnect._request.
        # Patching reqsession.request does not affect that code path.
        api.timeout = 10
        return True
    except Exception as exc:
        log_app_error("install_smartapi_http_timeout", exc)
        return False


_ANGEL_AUTH_CODES = {"AG8001", "AG8002", "AG8003", "AB8050", "AB8051", "AB1010", "AB1011", "AG8004"}


def _angel_resp_text(resp):
    if not isinstance(resp, dict):
        return "", ""
    code = str(resp.get("errorcode") or resp.get("errorCode") or "").upper()
    msg = str(resp.get("message") or resp.get("error") or "")
    return code, msg


def angel_is_auth_error(resp):
    """Expired / invalid Angel JWT (they expire daily): the cached session must be replaced by a fresh login."""
    code, msg = _angel_resp_text(resp)
    low = msg.lower()
    return code in _ANGEL_AUTH_CODES or any(x in low for x in ("invalid token", "token expired", "token has expired", "session expired", "unauthor", "invalid session"))


def angel_is_rate_limited(resp):
    code, msg = _angel_resp_text(resp)
    low = msg.lower()
    return any(x in low for x in ("exceeding access rate", "access rate", "too many request", "rate limit", "try after sometime"))


def angel_reset_session():
    for key in ("angel_api", "angel_session", "angel_cache_key", "angel_connected"):
        st.session_state.pop(key, None)


def angel_login(api_key, client_code, pin, totp_secret, force_refresh=False):
    """Return a matching authenticated session; only request PIN/TOTP for fresh login."""
    try:
        if not SMART_API_AVAILABLE:
            log_app_error("angel_login", "Angel One SDK/pyotp missing. Install smartapi-python and pyotp.")
            return None, None
        api_key = str(api_key or "").strip()
        client_code = str(client_code or "").strip()
        pin = str(pin or "").strip()
        totp_secret = str(totp_secret or "").strip()
        cache_key = f"{client_code}_{api_key}"

        cached_api = st.session_state.get("angel_api")
        cached_session = st.session_state.get("angel_session")
        cached_data = (cached_session or {}).get("data") if isinstance(cached_session, dict) else None
        cache_matches = (
            cached_api is not None
            and isinstance(cached_session, dict)
            and bool(cached_data)
            and st.session_state.get("angel_cache_key") == cache_key
        )
        # Password widgets can be empty after Streamlit reruns. Reuse only the
        # authenticated session belonging to the same API key/client code.
        if cache_matches and (not force_refresh or not pin):
            return cached_api, cached_session

        if not all((api_key, client_code, pin, totp_secret)):
            return None, None

        try:
            smart_api = SmartConnect(api_key=api_key, timeout=10)
        except TypeError:
            smart_api = SmartConnect(api_key=api_key)
        install_smartapi_http_timeout(smart_api)
        totp = pyotp.TOTP(totp_secret).now()
        session = smart_api.generateSession(client_code, pin, totp)

        if session and session.get("status") and session.get("data"):
            st.session_state.pop("angel_last_login_error", None)
            st.session_state["angel_api"] = smart_api
            st.session_state["angel_session"] = session
            st.session_state["angel_cache_key"] = cache_key
            st.session_state["angel_connected"] = True
            return smart_api, session
        _lm = str((session or {}).get("message") or "Angel rejected the login") if isinstance(session, dict) else "Angel rejected the login"
        st.session_state["angel_last_login_error"] = f"Angel login failed: {_lm[:200]} (check client code, PIN, API key and TOTP secret)"
        log_app_error("angel_login", st.session_state["angel_last_login_error"])
        return None, None
    except Exception as e:
        st.session_state["angel_last_login_error"] = f"Angel login error: {type(e).__name__}: {str(e)[:160]}"
        log_app_error("angel_login", e)
        return None, None


@st.cache_data(max_entries=32, ttl=86400, show_spinner=False)
def get_angel_instrument_master():
    """Download and normalize Angel One's public instrument master once per day."""
    url = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
    try:
        response = requests.get(url, timeout=8)
        response.raise_for_status()
        payload = response.json()
        frame = pd.DataFrame(payload)
        if frame.empty:
            return pd.DataFrame()
        lower = {str(col).strip().lower(): col for col in frame.columns}
        def pick(*names):
            for name in names:
                if name in lower:
                    return lower[name]
            return None
        col_map = {
            "Token": pick("token", "symboltoken"),
            "TradingSymbol": pick("symbol", "tradingsymbol", "trading_symbol"),
            "Name": pick("name", "underlying"),
            "Exchange": pick("exch_seg", "exchange"),
            "InstrumentType": pick("instrumenttype", "instrument_type"),
            "Expiry": pick("expiry"),
        }
        if not all(col_map[k] for k in ("Token", "TradingSymbol", "Exchange")):
            log_app_error("get_angel_instrument_master", f"Unexpected master columns: {list(frame.columns)[:30]}")
            return pd.DataFrame()
        out = pd.DataFrame({
            key: frame[src] for key, src in col_map.items() if src is not None
        })
        for key in ("Name", "Expiry", "InstrumentType"):
            if key not in out:
                out[key] = ""
        out["Token"] = out["Token"].astype(str).str.strip()
        out["TradingSymbol"] = out["TradingSymbol"].astype(str).str.strip()
        out["Name"] = out["Name"].astype(str).str.strip().str.upper()
        out["Exchange"] = out["Exchange"].astype(str).str.strip().str.upper()
        out["Exchange"] = out["Exchange"].replace({
            "NSE_CM": "NSE", "BSE_CM": "BSE", "NSECM": "NSE", "BSECM": "BSE"
        })
        out["InstrumentType"] = out["InstrumentType"].astype(str).str.strip().str.upper()
        out["Expiry"] = out["Expiry"].astype(str).str.strip()
        out = out[(out["Token"] != "") & (out["TradingSymbol"] != "")]
        return out.reset_index(drop=True)
    except Exception as exc:
        log_app_error("get_angel_instrument_master", exc)
        return pd.DataFrame()


def resolve_angel_instrument(symbol_name):
    """Resolve exchange, trading symbol and token from master; use known safe fallbacks."""
    symbol_name = str(symbol_name or "").strip().upper()
    fallback_token = ANGEL_TOKENS.get(symbol_name)
    fallback_symbol = ANGEL_TRADING_SYMBOLS.get(symbol_name)
    fallback_exchange = ANGEL_EXCHANGES.get(symbol_name, "NSE")

    # Avoid an unnecessary public-master download for the verified built-in
    # NIFTY/BankNIFTY and core-stock mappings. Less-common instruments (including
    # SENSEX and the wider watchlist) are resolved from the live public master.
    if fallback_token and fallback_symbol:
        resolved = {
            "exchange": fallback_exchange,
            "trading_symbol": fallback_symbol,
            "token": str(fallback_token),
            "source": "Built-in verified fallback mapping",
        }
        st.session_state["angel_last_instrument"] = resolved
        return resolved

    master = get_angel_instrument_master()
    if master is not None and not master.empty:
        aliases = ANGEL_NAME_ALIASES.get(symbol_name, [symbol_name])
        aliases = [str(x).strip().upper() for x in aliases]
        exchange_preference = "BSE" if symbol_name == "SENSEX" else "NSE"
        candidates = master[master["Exchange"].isin([exchange_preference])].copy()
        if symbol_name in {"NIFTY", "BANKNIFTY", "SENSEX"}:
            candidates = candidates[
                candidates["Name"].isin(aliases)
                | candidates["TradingSymbol"].str.upper().isin(aliases)
            ]
            if "InstrumentType" in candidates:
                idx = candidates[candidates["InstrumentType"].str.contains("AMXIDX", na=False)]
                if not idx.empty:
                    candidates = idx
        else:
            target_symbols = {f"{alias}-EQ" for alias in aliases}
            candidates["_symbol_upper"] = candidates["TradingSymbol"].str.upper()
            exact = candidates[candidates["_symbol_upper"].isin(target_symbols)]
            if not exact.empty:
                candidates = exact
            else:
                candidates = candidates[candidates["Name"].isin(aliases)]
                if not candidates.empty:
                    equity = candidates[candidates["TradingSymbol"].str.upper().str.endswith("-EQ")]
                    if not equity.empty:
                        candidates = equity
        if not candidates.empty:
            row = candidates.iloc[0]
            resolved = {
                "exchange": str(row["Exchange"]).upper(),
                "trading_symbol": str(row["TradingSymbol"]),
                "token": str(row["Token"]),
                "source": "Angel instrument master",
            }
            st.session_state["angel_last_instrument"] = resolved
            return resolved

    if fallback_token and fallback_symbol:
        resolved = {
            "exchange": fallback_exchange,
            "trading_symbol": fallback_symbol,
            "token": str(fallback_token),
            "source": "Built-in fallback mapping",
        }
        st.session_state["angel_last_instrument"] = resolved
        return resolved
    st.session_state["angel_last_instrument"] = None
    return None


def get_angel_candles(api_key, client_code, pin, totp_secret, symbol_name, interval="FIVE_MINUTE"):
    """Angel historical candles with self-healing: re-login on expired tokens, back-off on rate limits,
    smaller date windows when the broker rejects a range, and an explicit reason when nothing comes back."""
    try:
        angel, session = angel_login(api_key, client_code, pin, totp_secret)
        if angel is None or not session or not session.get("data"):
            return {"status": False, "errorcode": "LOGIN",
                    "message": st.session_state.get("angel_last_login_error")
                    or "Angel login unavailable: enter API key, client code, PIN and TOTP secret (and install smartapi-python + pyotp)."}

        instrument = resolve_angel_instrument(symbol_name)
        if not instrument:
            return {"status": False, "message": f"Angel instrument master did not resolve {symbol_name}; check master connectivity and symbol spelling"}

        # Angel's documented per-request maximums differ by interval; stay inside them.
        lookback = {
            "ONE_MINUTE": 20, "THREE_MINUTE": 45, "FIVE_MINUTE": 75, "TEN_MINUTE": 75,
            "FIFTEEN_MINUTE": 120, "THIRTY_MINUTE": 120, "ONE_HOUR": 180, "ONE_DAY": 365,
        }.get(interval, 20)
        last_resp, relogged = None, False
        _deadline = pytime.time() + 20          # never let broker retries stall the whole page
        for attempt in range(1, 4):
            if attempt > 1 and pytime.time() > _deadline:
                break
            to_date = datetime.now(IST_OFFSET)
            from_date = to_date - timedelta(days=lookback)
            params = {
                "exchange": instrument["exchange"], "symboltoken": instrument["token"], "interval": interval,
                "fromdate": from_date.strftime("%Y-%m-%d %H:%M"), "todate": to_date.strftime("%Y-%m-%d %H:%M"),
            }
            try:
                resp = angel.getCandleData(params)
            except Exception as call_err:
                resp = {"status": False, "message": f"{type(call_err).__name__}: {str(call_err)[:200]}"}
            last_resp = resp
            if isinstance(resp, dict) and resp.get("status") and resp.get("data"):
                return resp
            if angel_is_auth_error(resp) and not relogged:
                relogged = True
                angel_reset_session()
                angel, session = angel_login(api_key, client_code, pin, totp_secret, force_refresh=True)
                if angel is None or not session or not session.get("data"):
                    return {"status": False, "errorcode": "LOGIN",
                            "message": st.session_state.get("angel_last_login_error") or "Angel session expired and re-login failed."}
                continue
            if angel_is_rate_limited(resp):
                pytime.sleep(min(1.2 * attempt, 2.0))
                continue
            if isinstance(resp, dict) and resp.get("status") is False:
                lookback = max(3, lookback // 2)      # range rejected: retry with a smaller window
                continue
            if isinstance(resp, dict) and resp.get("status") and not resp.get("data"):
                lookback = max(3, lookback // 2)
                continue
            break
        return last_resp if last_resp is not None else {"status": False, "message": "Angel returned no response"}
    except Exception as e:
        log_app_error("get_angel_candles", e)
        return {"status": False, "message": str(e)}


def get_angel_candles_cached(api_key, client_code, pin, totp_secret, symbol_name,
                              interval="FIVE_MINUTE", force_refresh=False):
    """Session-scoped short cache to avoid duplicate MTF calls and broker rate bursts."""
    try:
        cache = st.session_state.get("angel_history_cache")
        if not isinstance(cache, dict):
            cache = {}
        cache_key = hashlib.sha256(
            f"{api_key}|{client_code}|{symbol_name}|{interval}".encode("utf-8")
        ).hexdigest()
        now = pytime.time()
        entry = cache.get(cache_key)
        if not force_refresh and isinstance(entry, dict):
            age = now - float(entry.get("fetched_at", 0))
            ttl = 15 if entry.get("usable") else 5
            if age <= ttl:
                return entry.get("response")

        response = get_angel_candles(
            api_key, client_code, pin, totp_secret, symbol_name, interval
        )
        payload = response.get("data") if isinstance(response, dict) else None
        usable = bool(isinstance(response, dict) and response.get("status") and payload)
        cache[cache_key] = {
            "fetched_at": now,
            "usable": usable,
            "response": response,
        }
        # Bound session cache growth when the user changes instruments/timeframes.
        if len(cache) > 80:
            cache = dict(list(cache.items())[-60:])
        st.session_state["angel_history_cache"] = cache
        return response
    except Exception as exc:
        log_app_error("get_angel_candles_cached", exc)
        return get_angel_candles(api_key, client_code, pin, totp_secret, symbol_name, interval)


def candles_to_df(candles):
    """Normalize SmartAPI candle responses without hiding broker error messages."""
    try:
        if isinstance(candles, pd.DataFrame):
            raw = candles.copy()
            if "Datetime" in raw.columns:
                raw = raw.set_index("Datetime")
            elif "timestamp" in raw.columns:
                raw = raw.set_index("timestamp")
            df = raw
        else:
            payload = candles.get("data") if isinstance(candles, dict) else candles
            if isinstance(payload, dict):
                payload = payload.get("candles") or payload.get("data")
            if not isinstance(payload, (list, tuple)) or len(payload) == 0:
                return pd.DataFrame()
            if isinstance(payload[0], dict):
                df = pd.DataFrame(payload).rename(columns={
                    "timestamp": "Datetime", "time": "Datetime",
                    "open": "Open", "high": "High", "low": "Low",
                    "close": "Close", "volume": "Volume"
                })
                if "Datetime" in df.columns:
                    df = df.set_index("Datetime")
            else:
                df = pd.DataFrame(payload)
                if df.shape[1] < 5:
                    return pd.DataFrame()
                cols = ["Datetime", "Open", "High", "Low", "Close", "Volume"][:df.shape[1]]
                df.columns = cols
                df = df.set_index("Datetime")
        try:
            _parsed = pd.to_datetime(df.index, errors="coerce")
            if _parsed.isna().all() or _parsed.dtype == object:
                _parsed = pd.to_datetime(df.index, errors="coerce", utc=True)
        except Exception:
            _parsed = pd.to_datetime(df.index, errors="coerce", utc=True)
        if getattr(_parsed, "tz", None) is not None:      # Angel stamps carry +05:30; keep naive IST like every other feed
            _parsed = _parsed.tz_convert(IST_TZ_NAME).tz_localize(None)
        df.index = _parsed
        df = df[~df.index.isna()].copy()
        df.columns = [str(c).strip().title() for c in df.columns]
        required = ["Open", "High", "Low", "Close"]
        if not all(c in df.columns for c in required):
            return pd.DataFrame()
        if "Volume" not in df.columns:
            df["Volume"] = 0
        for col in required + ["Volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna(subset=required)
        df["Volume"] = df["Volume"].fillna(0)
        return df[required + ["Volume"]].sort_index()
    except Exception as e:
        log_app_error("candles_to_df", e)
        return pd.DataFrame()


def summarize_angel_candle_response(response):
    """Return safe, compact broker-response diagnostics (never credentials)."""
    if response is None:
        return {"response_type": "None", "status": None, "message": "No response object returned", "bars_received": 0}
    if isinstance(response, dict):
        payload = response.get("data")
        if isinstance(payload, (list, tuple, pd.DataFrame)):
            count = len(payload)
            payload_type = type(payload).__name__
        elif isinstance(payload, dict):
            count = len(payload.get("candles", [])) if isinstance(payload.get("candles"), list) else 0
            payload_type = "dict"
        else:
            count = 0
            payload_type = type(payload).__name__ if payload is not None else "None"
        return {
            "response_type": "dict",
            "status": response.get("status"),
            "message": str(response.get("message") or response.get("error") or "")[:500],
            "error_code": response.get("errorcode") or response.get("errorCode"),
            "payload_type": payload_type,
            "bars_received": count,
            "response_keys": list(response.keys())[:20],
        }
    if isinstance(response, (list, tuple, pd.DataFrame)):
        return {"response_type": type(response).__name__, "status": None,
                "message": "", "bars_received": len(response)}
    return {"response_type": type(response).__name__, "status": None,
            "message": str(response)[:500], "bars_received": 0}


def get_angel_ltp_polling(api_key, client_code, pin, totp_secret, symbol_name):
    """Fetch Angel LTP with bounded REST timeout and retain safe diagnostic details."""
    diagnostic = {"status": "not_requested", "symbol": str(symbol_name)}
    try:
        angel, session = angel_login(api_key, client_code, pin, totp_secret)
        if angel is None or not session or not session.get("data"):
            diagnostic.update(status="not_authenticated", message="No matching authenticated Angel session")
            st.session_state["angel_last_ltp_diagnostic"] = diagnostic
            return None

        instrument = resolve_angel_instrument(symbol_name)
        if not instrument:
            diagnostic.update(status="mapping_missing", message=f"Angel instrument master did not resolve {symbol_name}")
            st.session_state["angel_last_ltp_diagnostic"] = diagnostic
            log_app_error("get_angel_ltp_polling", diagnostic["message"])
            return None
        token = instrument["token"]
        trading_symbol = instrument["trading_symbol"]
        exchange = instrument["exchange"]
        diagnostic.update(status="request_sent", exchange=exchange, trading_symbol=trading_symbol, token=str(token), instrument_source=instrument["source"])
        # Official smartapi-python method is ltpData(exchange, tradingsymbol, token).
        # Keep getLTPData as a compatibility fallback for wrappers that expose it.
        ltp_method = getattr(angel, "ltpData", None)
        if not callable(ltp_method):
            ltp_method = getattr(angel, "getLTPData", None)
        if not callable(ltp_method):
            diagnostic.update(status="sdk_method_missing", message="SmartAPI client exposes neither ltpData nor getLTPData")
            st.session_state["angel_last_ltp_diagnostic"] = diagnostic
            log_app_error("get_angel_ltp_polling", diagnostic["message"])
            return None
        response = ltp_method(exchange, trading_symbol, str(token))
        if angel_is_auth_error(response):
            angel_reset_session()
            angel, session = angel_login(api_key, client_code, pin, totp_secret, force_refresh=True)
            if angel is not None and session and session.get("data"):
                ltp_method = getattr(angel, "ltpData", None) or getattr(angel, "getLTPData", None)
                if callable(ltp_method):
                    response = ltp_method(exchange, trading_symbol, str(token))
        elif angel_is_rate_limited(response):
            pytime.sleep(1.2)
            response = ltp_method(exchange, trading_symbol, str(token))
        if not isinstance(response, dict):
            diagnostic.update(status="invalid_response", response_type=type(response).__name__, message=str(response)[:300])
            st.session_state["angel_last_ltp_diagnostic"] = diagnostic
            log_app_error("get_angel_ltp_polling", response)
            return None
        if response.get("status") is False:
            diagnostic.update(status="broker_error", message=str(response.get("message") or response.get("error") or "Angel quote request failed")[:400], error_code=response.get("errorcode") or response.get("errorCode"))
            st.session_state["angel_last_ltp_diagnostic"] = diagnostic
            log_app_error("get_angel_ltp_polling", diagnostic)
            return None
        quote_payload = response.get("data") or {}
        quote = None
        if isinstance(quote_payload, dict):
            # Some SDK/API responses wrap the quote inside data.fetched.
            fetched = quote_payload.get("fetched")
            if isinstance(fetched, list):
                quote = next((item for item in fetched if isinstance(item, dict)), None)
            else:
                quote = quote_payload
        elif isinstance(quote_payload, list):
            quote = next((item for item in quote_payload if isinstance(item, dict)), None)

        value = None
        if isinstance(quote, dict):
            for key in ("ltp", "LTP", "last_traded_price", "lastTradedPrice"):
                if quote.get(key) not in (None, ""):
                    value = quote.get(key)
                    break
        try:
            price = float(value) if value is not None else None
        except (TypeError, ValueError):
            price = None
        if price is not None and np.isfinite(price) and price > 0:
            diagnostic.update(status="received", price=price, quote_shape=type(quote_payload).__name__)
            st.session_state["angel_last_ltp_diagnostic"] = diagnostic
            return price
        diagnostic.update(
            status="empty_quote",
            message="Successful response did not contain a usable LTP",
            response_keys=list(response.keys())[:20],
            quote_shape=type(quote_payload).__name__,
        )
        st.session_state["angel_last_ltp_diagnostic"] = diagnostic
        return None
    except Exception as e:
        diagnostic.update(status="exception_or_timeout", message=str(e)[:500])
        st.session_state["angel_last_ltp_diagnostic"] = diagnostic
        log_app_error("get_angel_ltp_polling", e)
        return None


# =========================================================
# OPTIONAL WEBSOCKET
# =========================================================
def ws_log(msg):
    with WS_STATE_LOCK:
        ts = ist_now().strftime("%H:%M:%S")
        WS_SHARED_STATE["log"].append(f"[{ts}] {msg}")
        WS_SHARED_STATE["log"] = WS_SHARED_STATE["log"][-100:]


def ws_set_state(**kwargs):
    with WS_STATE_LOCK:
        for k, v in kwargs.items():
            WS_SHARED_STATE[k] = v


def ws_get_state():
    with WS_STATE_LOCK:
        return dict(WS_SHARED_STATE)


def sync_ws_state_to_session():
    state = ws_get_state()
    for k, v in {
        "ws_running": state["running"],
        "ws_connected": state["connected"],
        "ws_error": state["error"],
        "ws_last_tick": state["last_tick"],
        "ws_last_tick_epoch": state.get("last_tick_epoch"),
        "live_price": state["live_price"],
        "ws_retries": state["retries"],
        "ws_should_run": state["should_run"],
        "ws_thread_started": state["thread_started"],
        "ws_symbol": state.get("symbol"),
        "ws_retry_exhausted": state.get("retry_exhausted", False),
        "ws_log": state["log"]
    }.items():
        st.session_state[k] = v


def init_ws_state():
    defaults = {
        "ws_running": False,
        "ws_connected": False,
        "ws_error": "",
        "ws_last_tick": None,
        "ws_last_tick_epoch": None,
        "ws_thread_started": False,
        "live_price": None,
        "ws_retries": 0,
        "ws_should_run": False,
        "ws_retry_exhausted": False,
        "ws_log": []
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v
    sync_ws_state_to_session()


def ws_live_quote(max_age_seconds=20, symbol_name=None):
    """Return a fresh WebSocket LTP only while its socket is connected."""
    state = ws_get_state()
    if symbol_name and str(state.get("symbol")) != str(symbol_name):
        return None
    price = state.get("live_price")
    received_at = state.get("last_tick_epoch")
    if not state.get("connected") or price is None or received_at is None:
        return None
    try:
        age = pytime.time() - float(received_at)
        price = float(price)
        if age < 0 or age > float(max_age_seconds) or not np.isfinite(price) or price <= 0:
            return None
        return price
    except Exception:
        return None


def stop_angel_websocket():
    """Invalidate the worker generation before closing the active socket."""
    try:
        state = ws_get_state()
        socket_obj = state.get("socket")
        next_generation = int(state.get("generation", 0)) + 1
        ws_set_state(
            generation=next_generation, should_run=False, connected=False,
            running=False, thread_started=False, socket=None,
            live_price=None, last_tick=None, last_tick_epoch=None,
            retry_exhausted=False, error="WebSocket stopped"
        )
        if socket_obj is not None:
            try:
                if hasattr(socket_obj, "close_connection"):
                    socket_obj.close_connection()
                elif hasattr(socket_obj, "close"):
                    socket_obj.close()
            except Exception as exc:
                ws_log(f"Socket close error: {exc}")
        sync_ws_state_to_session()
    except Exception as exc:
        ws_set_state(error=f"Stop error: {exc}")
        log_app_error("stop_angel_websocket", exc)


def extract_ltp_from_message(message):
    if not isinstance(message, dict):
        return None
    keys = ["last_traded_price", "ltp", "lastTradedPrice", "last_traded_price_int", "close"]
    for key in keys:
        if key in message and message.get(key) is not None:
            try:
                val = float(message[key])
                # SmartAPI WebSocket v2 binary last_traded_price is in paise.
                # Alternate wrapper keys (ltp/lastTradedPrice/close) are already
                # expressed in rupees and must not be divided merely because an
                # index value is greater than 10,000.
                if key in {"last_traded_price", "last_traded_price_int"} and val > 0:
                    val /= 100.0
                return val if np.isfinite(val) and val > 0 else None
            except Exception:
                return None
    return None


def start_angel_websocket(api_key, client_code, pin, totp_secret, symbol_name):
    """Start SmartWebSocketV2 as the live-LTP primary without using Streamlit state in its worker."""
    init_ws_state()
    if not SMART_WS_AVAILABLE or not SMART_API_AVAILABLE:
        ws_set_state(error="SmartAPI WebSocket/TOTP dependencies are unavailable", connected=False, running=False)
        sync_ws_state_to_session()
        return

    instrument = resolve_angel_instrument(symbol_name)
    if not instrument:
        ws_set_state(error=f"Angel instrument master did not resolve {symbol_name}", connected=False, running=False)
        sync_ws_state_to_session()
        return
    exchange_type = 1 if instrument["exchange"] == "NSE" else 3 if instrument["exchange"] == "BSE" else None
    if exchange_type is None:
        ws_set_state(error=f"WebSocket exchange mapping unsupported: {instrument['exchange']}", connected=False, running=False)
        sync_ws_state_to_session()
        return

    current = ws_get_state()
    if (current.get("thread_started") and current.get("symbol") == symbol_name
            and current.get("should_run")):
        sync_ws_state_to_session()
        return

    # Reuse the already-authenticated Streamlit session for the first socket
    # connection. This avoids generating a second Angel login just to obtain a
    # WebSocket token, which could invalidate the REST polling fallback session.
    try:
        _angel_api_for_ws = st.session_state.get("angel_api")
        _angel_session_for_ws = st.session_state.get("angel_session") or {}
        _angel_auth_data_for_ws = _angel_session_for_ws.get("data") or {}
        initial_auth_token = _angel_auth_data_for_ws.get("jwtToken") or _angel_auth_data_for_ws.get("jwt_token")
        if _angel_api_for_ws is None or not initial_auth_token:
            raise RuntimeError("No authenticated Angel API session is available for WebSocket startup")
        _feed_response_for_ws = _angel_api_for_ws.getfeedToken()
        if isinstance(_feed_response_for_ws, dict):
            initial_feed_token = (_feed_response_for_ws.get("data") or {}).get("feedToken") or _feed_response_for_ws.get("feedToken")
        else:
            initial_feed_token = _feed_response_for_ws
        if not initial_feed_token:
            raise RuntimeError("Authenticated Angel session did not return a WebSocket feed token")
    except Exception as exc:
        ws_set_state(error=f"Could not prepare authenticated WebSocket tokens: {str(exc)[:250]}", connected=False, running=False)
        log_app_error("prepare_angel_websocket_tokens", exc)
        sync_ws_state_to_session()
        return

    old_socket = current.get("socket")
    generation = int(current.get("generation", 0)) + 1
    ws_set_state(
        generation=generation, should_run=True, thread_started=True,
        symbol=symbol_name, error="Connecting to Angel One WebSocket…",
        retries=0, retry_exhausted=False, running=False, connected=False, socket=None,
        live_price=None, last_tick=None, last_tick_epoch=None, last_data_time=None
    )
    if old_socket is not None:
        try:
            old_socket.close_connection()
        except Exception:
            pass

    def generation_is_current():
        snapshot = ws_get_state()
        return snapshot.get("generation") == generation and snapshot.get("should_run")

    def create_worker_session():
        # Use the authenticated tokens captured on the Streamlit main thread.
        # The worker never reads st.session_state or creates a duplicate login.
        return initial_auth_token, initial_feed_token

    def run_socket():
        retry_count = 0
        while generation_is_current():
            sws = None
            try:
                auth_token, feed_token = create_worker_session()
                if not generation_is_current():
                    break
                sws = SmartWebSocketV2(auth_token, str(api_key).strip(), str(client_code).strip(), feed_token, max_retry_attempt=0)
                ws_set_state(socket=sws, running=True, connected=False, error="WebSocket authenticated; waiting for market ticks…")
                correlation_id = f"EL{generation:08d}"[-10:]
                token_list = [{"exchangeType": exchange_type, "tokens": [str(instrument["token"])]}]

                def on_data(wsapp, message):
                    if not generation_is_current():
                        return
                    ltp = extract_ltp_from_message(message)
                    if ltp is not None:
                        ws_set_state(
                            last_tick=message, connected=True, running=True, error="",
                            live_price=ltp, last_data_time=now_str(), last_tick_epoch=pytime.time()
                        )

                def on_open(wsapp):
                    if not generation_is_current():
                        return
                    try:
                        ws_set_state(connected=True, running=True, error="WebSocket connected; subscription sent")
                        sws.subscribe(correlation_id, 1, token_list)
                    except Exception as exc:
                        ws_set_state(error=f"WebSocket subscribe error: {exc}", connected=False)

                def on_error(wsapp, error):
                    if generation_is_current():
                        ws_set_state(error=f"WebSocket error: {error}", connected=False, running=False)

                def on_close(wsapp, *args):
                    if generation_is_current():
                        reason = " | ".join(str(item) for item in args if item is not None)
                        ws_set_state(connected=False, running=False, error=f"WebSocket closed {reason}".strip())

                sws.on_open = on_open
                sws.on_data = on_data
                sws.on_error = on_error
                sws.on_close = on_close
                sws.connect()
                if generation_is_current():
                    ws_set_state(connected=False, running=False, socket=None, error="WebSocket connection ended; retrying")
            except Exception as exc:
                if generation_is_current():
                    ws_set_state(error=f"WebSocket attempt {retry_count + 1}: {str(exc)[:350]}", connected=False, running=False, socket=None)
                log_app_error("start_angel_websocket", exc)
            finally:
                if sws is not None and not generation_is_current():
                    try:
                        sws.close_connection()
                    except Exception:
                        pass

            if not generation_is_current():
                break
            retry_count += 1
            ws_set_state(retries=retry_count)
            if retry_count >= MAX_WS_RETRIES:
                ws_set_state(
                    should_run=False, running=False, connected=False,
                    thread_started=False, socket=None, retry_exhausted=True,
                    error=f"WebSocket stopped after {MAX_WS_RETRIES} reconnect attempts; REST polling fallback remains available"
                )
                break
            pytime.sleep(WS_RETRY_DELAY_SEC)

        final_state = ws_get_state()
        if final_state.get("generation") == generation:
            ws_set_state(running=False, connected=False, thread_started=False, socket=None)

    threading.Thread(target=run_socket, name=f"AngelWS-{symbol_name}-{generation}", daemon=True).start()
    sync_ws_state_to_session()


# =========================================================
# INDICATORS
# =========================================================
def compute_rsi(series, window=14):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    # Zero average loss with positive gains is RSI 100 (not "unknown"); zero/zero is neutral.
    rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100.0)
    rsi = rsi.mask((avg_loss == 0) & (avg_gain == 0), 50.0)
    return rsi.fillna(50).clip(1, 99)


def compute_stochastic(df, k_window=14, d_window=3):
    low_min = df["Low"].rolling(k_window).min()
    high_max = df["High"].rolling(k_window).max()
    denom = (high_max - low_min).replace(0, 1e-10)
    k = 100 * ((df["Close"] - low_min) / denom)
    d = k.rolling(d_window).mean()
    return k, d


def compute_adx(df, period=14):
    high = df["High"]
    low = df["Low"]
    close = df["Close"]

    plus_dm_raw = high.diff()
    minus_dm_raw = -low.diff()

    plus_dm = np.where((plus_dm_raw > minus_dm_raw) & (plus_dm_raw > 0), plus_dm_raw, 0.0)
    minus_dm = np.where((minus_dm_raw > plus_dm_raw) & (minus_dm_raw > 0), minus_dm_raw, 0.0)

    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

    atr = tr.ewm(alpha=1 / period, min_periods=period, adjust=False).mean().replace(0, 1e-10)
    plus_di = 100 * (pd.Series(plus_dm, index=df.index).ewm(alpha=1 / period, min_periods=period, adjust=False).mean() / atr)
    minus_di = 100 * (pd.Series(minus_dm, index=df.index).ewm(alpha=1 / period, min_periods=period, adjust=False).mean() / atr)
    dx = ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, 1e-10)) * 100
    adx = dx.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    return adx, plus_di, minus_di


def compute_vwap(df):
    df = df.copy()
    if df.empty:
        df["VWAP"] = np.nan
        return df

    df.index = pd.to_datetime(df.index, errors="coerce")
    df = df[~df.index.isna()].copy()
    for col in ["High", "Low", "Close", "Volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["Volume"] = df["Volume"].fillna(0)

    tp = (df["High"] + df["Low"] + df["Close"]) / 3
    trade_date = pd.Series(df.index.date, index=df.index)
    # Index candles (NIFTY, BANKNIFTY, SENSEX) carry NO volume. The old fallback averaged the typical price over ALL loaded days, so the "VWAP" was a multi-day
    # average hundreds of points away from price. VWAP restarts every session, so the fallback is the same-session running average of the typical price.
    _cnt = tp.notna().groupby(trade_date).cumsum().replace(0, np.nan)
    session_avg = tp.fillna(0).groupby(trade_date).cumsum() / _cnt
    if df["Volume"].sum() <= 0:
        df["VWAP"] = pd.to_numeric(session_avg, errors="coerce").replace([np.inf, -np.inf], np.nan).bfill().ffill()
        return df

    cum_pv = (tp * df["Volume"]).groupby(trade_date).cumsum()
    cum_vol = df["Volume"].groupby(trade_date).cumsum()
    df["VWAP"] = np.where(cum_vol > 0, cum_pv / cum_vol, session_avg)
    df["VWAP"] = pd.to_numeric(df["VWAP"], errors="coerce").replace([np.inf, -np.inf], np.nan).bfill().ffill()
    return df


def compute_chop(df, period=14):
    """Choppiness Index (0-100): above 61.8 = choppy / range, below 38.2 = trending. Returns the latest value or NaN. Never raises."""
    try:
        if df is None or len(df) < period + 1:
            return float("nan")
        d = df.tail(period + 1)
        h, l, c = d["High"].astype(float), d["Low"].astype(float), d["Close"].astype(float)
        tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1).iloc[1:]
        rng = float(h.iloc[1:].max() - l.iloc[1:].min())
        if not np.isfinite(rng) or rng <= 0:
            return float("nan")
        return float(100.0 * np.log10(tr.sum() / rng) / np.log10(period))
    except Exception:
        return float("nan")


def convert_to_heikin_ashi(df):
    ha = df.copy()
    if ha.empty:
        return ha
    ha["HA_Close"] = (ha["Open"] + ha["High"] + ha["Low"] + ha["Close"]) / 4
    # Same recursion as before, on plain Python floats instead of thousands of pandas .iloc reads (this ran once per
    # backtest bar and was the single biggest cost of the page).
    _o0, _c0 = float(ha["Open"].iloc[0]), float(ha["Close"].iloc[0])
    _hc = ha["HA_Close"].to_numpy(dtype=float).tolist()
    ha_open = [(_o0 + _c0) / 2]
    for i in range(1, len(_hc)):
        ha_open.append((ha_open[i - 1] + _hc[i - 1]) / 2)
    ha["HA_Open"] = ha_open
    # fmax / fmin skip NaN exactly like DataFrame.max/min(axis=1) did, without building a transposed frame per call.
    _ho = np.asarray(ha_open, dtype=float)
    _hcn = ha["HA_Close"].to_numpy(dtype=float)
    ha["HA_High"] = np.fmax(np.fmax(ha["High"].to_numpy(dtype=float), _ho), _hcn)
    ha["HA_Low"] = np.fmin(np.fmin(ha["Low"].to_numpy(dtype=float), _ho), _hcn)
    return ha


def compute_supertrend(df, period=10, multiplier=3):
    data = df.copy()
    if data.empty:
        data["SuperTrend"] = np.nan
        data["SuperTrendDirection"] = 0
        return data

    high = data["High"]
    low = data["Low"]
    close = data["Close"]

    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(period).mean()

    hl2 = (high + low) / 2
    upperband = hl2 + (multiplier * atr)
    lowerband = hl2 - (multiplier * atr)

    # Same algorithm as before, but run on plain Python lists instead of thousands of
    # pandas .iloc reads/writes (that was one of the main causes of the slow page).
    n = len(data)
    c_l = close.to_numpy(dtype=float).tolist()
    up_l = upperband.to_numpy(dtype=float).tolist()
    lo_l = lowerband.to_numpy(dtype=float).tolist()
    fu = list(up_l)
    fl = list(lo_l)

    for i in range(1, n):
        c_prev = c_l[i - 1]
        if c_prev == c_prev:  # not NaN
            if fu[i - 1] == fu[i - 1]:
                if c_prev <= fu[i - 1]:
                    fu[i] = fu[i - 1] if fu[i - 1] < up_l[i] else up_l[i]
                else:
                    fu[i] = up_l[i]
            if fl[i - 1] == fl[i - 1]:
                if c_prev >= fl[i - 1]:
                    fl[i] = fl[i - 1] if fl[i - 1] > lo_l[i] else lo_l[i]
                else:
                    fl[i] = lo_l[i]

    st_l = [float("nan")] * n
    dir_l = [0.0] * n
    st_l[0] = fu[0]
    dir_l[0] = -1.0
    for i in range(1, n):
        prev_upper = fu[i - 1]
        prev_lower = fl[i - 1]
        curr_close = c_l[i]
        if prev_upper == prev_upper and curr_close > prev_upper:
            dir_l[i] = 1.0
        elif prev_lower == prev_lower and curr_close < prev_lower:
            dir_l[i] = -1.0
        else:
            dir_l[i] = dir_l[i - 1]
        st_l[i] = fl[i] if dir_l[i] == 1.0 else fu[i]

    supertrend = pd.Series(st_l, index=data.index, dtype=float)
    direction = pd.Series(dir_l, index=data.index, dtype=float)

    data["SuperTrend"] = supertrend
    data["SuperTrendDirection"] = direction.fillna(0).astype(int)
    return data


def detect_candlestick_patterns(df):
    """Vectorized OHLC candlestick library. Patterns are heuristic confirmations, not standalone trade signals."""
    out = df.copy()
    o, h, l, c = [pd.to_numeric(out[k], errors="coerce") for k in ("Open", "High", "Low", "Close")]
    body = (c - o).abs()
    rng = (h - l).replace(0, np.nan)
    upper = h - pd.concat([o, c], axis=1).max(axis=1)
    lower = pd.concat([o, c], axis=1).min(axis=1) - l
    small = body <= rng * 0.30
    long_body = body >= rng * 0.60
    bull = c > o
    bear = c < o
    prev_bull, prev_bear = bull.shift(1).fillna(False), bear.shift(1).fillna(False)
    prev_body = body.shift(1)
    prev_mid = (o.shift(1) + c.shift(1)) / 2

    # Single-candle patterns
    out["Hammer"] = (lower >= body * 2.0) & (upper <= body * 0.6) & (body > 0)
    out["HangingMan"] = out["Hammer"]  # Context (preceding uptrend) is shown separately as a heuristic.
    out["InvertedHammer"] = (upper >= body * 2.0) & (lower <= body * 0.6) & (body > 0) & bear
    out["ShootingStar"] = (upper >= body * 2.0) & (lower <= body * 0.6) & (body > 0) & bear
    out["Doji"] = body <= rng * 0.10
    out["SpinningTop"] = (body <= rng * 0.30) & (upper >= body * 0.5) & (lower >= body * 0.5) & (~out["Doji"])
    out["MarubozuBull"] = bull & (upper <= rng * 0.05) & (lower <= rng * 0.05) & long_body
    out["MarubozuBear"] = bear & (upper <= rng * 0.05) & (lower <= rng * 0.05) & long_body

    # Two-candle patterns
    out["BullishEngulfing"] = bull & prev_bear & (o <= c.shift(1)) & (c >= o.shift(1)) & (body >= prev_body)
    out["BearishEngulfing"] = bear & prev_bull & (o >= c.shift(1)) & (c <= o.shift(1)) & (body >= prev_body)
    out["PiercingLine"] = bear.shift(1).fillna(False) & bull & (o < l.shift(1)) & (c > prev_mid) & (c < o.shift(1))
    out["DarkCloudCover"] = bull.shift(1).fillna(False) & bear & (o > h.shift(1)) & (c < prev_mid) & (c > o.shift(1))
    prev_high = h.shift(1)
    prev_low = l.shift(1)
    out["TweezerBottom"] = bear.shift(1).fillna(False) & bull & ((l - prev_low).abs() <= (rng * 0.10))
    out["TweezerTop"] = bull.shift(1).fillna(False) & bear & ((h - prev_high).abs() <= (rng * 0.10))
    out["InsideBar"] = (h < prev_high) & (l > prev_low)
    out["OutsideBar"] = (h > prev_high) & (l < prev_low)

    # Three-candle patterns (middle candle small; final close confirms direction)
    o1, c1 = o.shift(2), c.shift(2)
    o2, c2 = o.shift(1), c.shift(1)
    mid_small = (c2 - o2).abs() <= (h.shift(1) - l.shift(1)).replace(0, np.nan) * 0.30
    out["MorningStar"] = (c1 < o1) & mid_small & bull & (c > (o1 + c1) / 2)
    out["EveningStar"] = (c1 > o1) & mid_small & bear & (c < (o1 + c1) / 2)
    out["ThreeWhiteSoldiers"] = bull & bull.shift(1).fillna(False) & bull.shift(2).fillna(False) & (c > c.shift(1)) & (c.shift(1) > c.shift(2)) & (o < c.shift(1)) & (o.shift(1) < c.shift(2))
    out["ThreeBlackCrows"] = bear & bear.shift(1).fillna(False) & bear.shift(2).fillna(False) & (c < c.shift(1)) & (c.shift(1) < c.shift(2)) & (o > c.shift(1)) & (o.shift(1) > c.shift(2))

    # Trend-context approximations to avoid presenting every long lower wick as a reversal.
    prior_up = c.shift(1) > c.shift(5)
    prior_down = c.shift(1) < c.shift(5)
    out["HangingMan"] = out["HangingMan"] & prior_up
    out["Hammer"] = out["Hammer"] & prior_down
    out["InvertedHammer"] = out["InvertedHammer"] & prior_down
    out["ShootingStar"] = out["ShootingStar"] & prior_up

    bullish_cols = ["Hammer", "InvertedHammer", "BullishEngulfing", "PiercingLine", "MorningStar", "ThreeWhiteSoldiers", "TweezerBottom", "MarubozuBull"]
    bearish_cols = ["HangingMan", "ShootingStar", "BearishEngulfing", "DarkCloudCover", "EveningStar", "ThreeBlackCrows", "TweezerTop", "MarubozuBear"]
    for col in bullish_cols + bearish_cols + ["Doji", "SpinningTop", "InsideBar", "OutsideBar"]:
        out[col] = out[col].fillna(False).astype(bool)

    # Vectorized: the old version did ~40 pandas .at lookups per candle (very slow on 1m data).
    _all_pattern_cols = bullish_cols + bearish_cols + ["Doji", "SpinningTop", "InsideBar", "OutsideBar"]
    _flags = out[_all_pattern_cols].to_numpy(dtype=bool)
    _b_cnt = out[bullish_cols].to_numpy(dtype=bool).sum(axis=1)
    _s_cnt = out[bearish_cols].to_numpy(dtype=bool).sum(axis=1)
    _name_arr = np.array(_all_pattern_cols, dtype=object)
    names = [", ".join(_name_arr[row]) if row.any() else "No clear pattern" for row in _flags]
    directions = np.where(_b_cnt > _s_cnt, "Bullish", np.where(_s_cnt > _b_cnt, "Bearish", "Neutral")).tolist()
    scores = np.clip((_b_cnt - _s_cnt) * 2, -6, 6).astype(int).tolist()
    out["CandlePattern"] = names
    out["CandlePatternBias"] = directions
    out["CandlePatternScore"] = scores
    return out


def add_indicators(df):
    df = df.copy()

    df["EMA9"] = df["Close"].ewm(span=9, adjust=False).mean()
    df["EMA21"] = df["Close"].ewm(span=21, adjust=False).mean()
    df["EMA20"] = df["Close"].ewm(span=20, adjust=False).mean()
    df["EMA50"] = df["Close"].ewm(span=50, adjust=False).mean()
    df["EMA200"] = df["Close"].ewm(span=200, adjust=False).mean()

    df = compute_vwap(df)
    df["RSI"] = compute_rsi(df["Close"], 14)

    ema12 = df["Close"].ewm(span=12, adjust=False).mean()
    ema26 = df["Close"].ewm(span=26, adjust=False).mean()
    df["MACD"] = ema12 - ema26
    df["SignalLine"] = df["MACD"].ewm(span=9, adjust=False).mean()
    df["MACD_Hist"] = df["MACD"] - df["SignalLine"]

    high_low = df["High"] - df["Low"]
    high_close = (df["High"] - df["Close"].shift(1)).abs()
    low_close = (df["Low"] - df["Close"].shift(1)).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df["ATR"] = tr.rolling(14).mean()

    df = compute_supertrend(df, period=10, multiplier=3)

    df["SMA20"] = df["Close"].rolling(20).mean()
    std20 = df["Close"].rolling(20).std()
    df["BB_Upper"] = df["SMA20"] + 2 * std20
    df["BB_Lower"] = df["SMA20"] - 2 * std20

    df["Volume_MA20"] = df["Volume"].rolling(20).mean()
    df["RelativeVolume"] = (df["Volume"] / df["Volume_MA20"].replace(0, np.nan)).replace([np.inf, -np.inf], np.nan)
    df["VolumeDelta"] = np.sign(df["Close"].diff()).fillna(0) * df["Volume"].fillna(0)
    df["TrendSlope"] = df["EMA9"].diff(3) / 3.0
    df["DistanceEMA20Pct"] = ((df["Close"] - df["EMA20"]) / df["EMA20"].replace(0, np.nan)) * 100
    df["DistanceEMA50Pct"] = ((df["Close"] - df["EMA50"]) / df["EMA50"].replace(0, np.nan)) * 100
    df["DistanceVWAPPct"] = ((df["Close"] - df["VWAP"]) / df["VWAP"].replace(0, np.nan)) * 100 if "VWAP" in df.columns else np.nan
    df["Volume_Spike"] = df["Volume"] > (1.5 * df["Volume_MA20"])

    df["PivotHigh"] = df["High"].rolling(20).max()
    df["PivotLow"] = df["Low"].rolling(20).min()
    df["Breakout"] = df["Close"] > df["PivotHigh"].shift(1)
    df["Breakdown"] = df["Close"] < df["PivotLow"].shift(1)

    df["RetestBull"] = (
        df["Breakout"].shift(1) &
        (df["Low"] <= df["PivotHigh"].shift(1)) &
        (df["Close"] > df["PivotHigh"].shift(1))
    )

    df["RetestBear"] = (
        df["Breakdown"].shift(1) &
        (df["High"] >= df["PivotLow"].shift(1)) &
        (df["Close"] < df["PivotLow"].shift(1))
    )

    k, d = compute_stochastic(df)
    df["StochK"] = k.rolling(3).mean()
    df["StochD"] = d.rolling(3).mean()
    df["ADX"], df["PlusDI"], df["MinusDI"] = compute_adx(df)

    candle_body = (df["Close"] - df["Open"]).abs()
    candle_range = (df["High"] - df["Low"]).replace(0, 1e-10)
    upper_shadow = df["High"] - df[["Open", "Close"]].max(axis=1)
    lower_shadow = df[["Open", "Close"]].min(axis=1) - df["Low"]

    df["Hammer"] = ((lower_shadow > candle_body * 2) & (upper_shadow < candle_body))
    df["ShootingStar"] = ((upper_shadow > candle_body * 2) & (lower_shadow < candle_body))
    df["BullishEngulfing"] = (
        (df["Close"] > df["Open"]) &
        (df["Close"].shift(1) < df["Open"].shift(1)) &
        (df["Open"] <= df["Close"].shift(1)) &
        (df["Close"] >= df["Open"].shift(1))
    )
    df["BearishEngulfing"] = (
        (df["Close"] < df["Open"]) &
        (df["Close"].shift(1) > df["Open"].shift(1)) &
        (df["Open"] >= df["Close"].shift(1)) &
        (df["Close"] <= df["Open"].shift(1))
    )
    df["Doji"] = candle_body <= (candle_range * 0.1)
    df["BodyStrength"] = candle_body / candle_range
    df = detect_candlestick_patterns(df)
    return df


# =========================================================
# NIFTY TOP 30 MULTI-TIMEFRAME SCANNER
# =========================================================
NIFTY_TOP30 = {
    "RELIANCE": "RELIANCE.NS", "HDFC BANK": "HDFCBANK.NS", "ICICI BANK": "ICICIBANK.NS",
    "BHARTI AIRTEL": "BHARTIARTL.NS", "TCS": "TCS.NS", "SBI": "SBIN.NS",
    "INFOSYS": "INFY.NS", "BAJAJ FINANCE": "BAJFINANCE.NS", "LIC": "LICI.NS",
    "HINDUSTAN UNILEVER": "HINDUNILVR.NS", "ITC": "ITC.NS", "L&T": "LT.NS",
    "MARUTI": "MARUTI.NS", "HCL TECH": "HCLTECH.NS", "KOTAK BANK": "KOTAKBANK.NS",
    "SUN PHARMA": "SUNPHARMA.NS", "AXIS BANK": "AXISBANK.NS", "M&M": "M&M.NS",
    "ULTRATECH CEMENT": "ULTRACEMCO.NS", "TITAN": "TITAN.NS", "ONGC": "ONGC.NS",
    "NTPC": "NTPC.NS", "BEL": "BEL.NS", "ADANI PORTS": "ADANIPORTS.NS",
    "POWER GRID": "POWERGRID.NS", "TATA MOTORS": "TMPV.NS", "WIPRO": "WIPRO.NS",
    "TRENT": "TRENT.NS", "JSW STEEL": "JSWSTEEL.NS", "TATA STEEL": "TATASTEEL.NS"
}


# Global/macro and major Indian share-board. Yahoo Finance is intentionally an
# independent feed so this information remains visible even when the selected
# primary Angel/Yahoo OHLC chart feed is unavailable.
GLOBAL_MACRO_ASSETS = [
    {"name": "S&P 500", "tickers": ("^GSPC",)},
    {"name": "Hang Seng", "tickers": ("^HSI",)},
    {"name": "GIFT Nifty", "tickers": ("^NSEI",), "fallback_name": "NIFTY spot proxy (not GIFT futures)", "always_fallback_label": True},
    {"name": "India VIX", "tickers": ("^INDIAVIX",)},
    {"name": "NASDAQ", "tickers": ("^IXIC",)},
    {"name": "Shanghai Composite", "tickers": ("000001.SS", "^SSEC")},
    {"name": "USD/INR", "tickers": ("INR=X",)},
    {"name": "Dow Jones", "tickers": ("^DJI",)},
    {"name": "FTSE 100", "tickers": ("^FTSE",)},
    {"name": "Brent Crude", "tickers": ("BZ=F",)},
    {"name": "Nikkei 225", "tickers": ("^N225",)},
    {"name": "DAX", "tickers": ("^GDAXI",)},
    {"name": "Gold", "tickers": ("GC=F",)},
]

MAJOR_INDIAN_MARKET_STOCKS = [
    {"name": "Reliance", "tickers": ("RELIANCE.NS",)},
    {"name": "Axis Bank", "tickers": ("AXISBANK.NS",)},
    {"name": "HCL Tech", "tickers": ("HCLTECH.NS",)},
    {"name": "Maruti", "tickers": ("MARUTI.NS",)},
    {"name": "ITC", "tickers": ("ITC.NS",)},
    {"name": "HDFC Bank", "tickers": ("HDFCBANK.NS",)},
    {"name": "Kotak Bank", "tickers": ("KOTAKBANK.NS",)},
    {"name": "Wipro", "tickers": ("WIPRO.NS",)},
    {"name": "Mahindra & Mahindra", "tickers": ("M&M.NS",)},
    {"name": "Larsen & Toubro", "tickers": ("LT.NS",)},
    {"name": "ICICI Bank", "tickers": ("ICICIBANK.NS",)},
    {"name": "TCS", "tickers": ("TCS.NS",)},
    {"name": "Tech Mahindra", "tickers": ("TECHM.NS",)},
    {"name": "Bajaj Auto", "tickers": ("BAJAJ-AUTO.NS",)},
    {"name": "Bharti Airtel", "tickers": ("BHARTIARTL.NS",)},
]


def classify_stock_timeframe(frame):
    """Return a transparent trend classification using EMA, MACD, RSI and HA direction."""
    if frame is None or frame.empty or len(frame) < 55:
        return "N/A", 0
    try:
        x = add_indicators(frame).replace([np.inf, -np.inf], np.nan).dropna(subset=["EMA20", "EMA50", "MACD", "SignalLine", "RSI"])
        if len(x) < 2:
            return "N/A", 0
        a, b = x.iloc[-1], x.iloc[-2]
        ha = convert_to_heikin_ashi(x.tail(2))
        ha_up = bool(ha.iloc[-1]["HA_Close"] > ha.iloc[-1]["HA_Open"])
        score = 0
        score += 2 if a["EMA20"] > a["EMA50"] else -2 if a["EMA20"] < a["EMA50"] else 0
        score += 1 if a["Close"] > a["EMA20"] else -1
        score += 1 if a["MACD"] > a["SignalLine"] else -1
        score += 1 if a["MACD_Hist"] > b["MACD_Hist"] else -1
        score += 1 if a["RSI"] >= 52 else -1 if a["RSI"] <= 48 else 0
        score += 1 if ha_up else -1
        if score >= 2:
            return "Bullish", score
        if score <= -2:
            return "Bearish", score
        return "Neutral", score
    except Exception:
        return "N/A", 0


def _normalize_yahoo_frame(frame):
    """Normalize one Yahoo OHLCV frame, including either MultiIndex layout."""
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        return pd.DataFrame()
    df = frame.copy()
    needed = ["Open", "High", "Low", "Close"]
    if isinstance(df.columns, pd.MultiIndex):
        best_level = None
        best_count = -1
        for level in range(df.columns.nlevels):
            vals = [str(v).strip() for v in df.columns.get_level_values(level)]
            count = sum(col in vals for col in needed)
            if count > best_count:
                best_count, best_level = count, level
        if best_level is not None and best_count >= 4:
            df.columns = df.columns.get_level_values(best_level)
    # Case-insensitive normalization protects against provider/schema changes.
    rename = {}
    for col in df.columns:
        key = str(col).strip().lower()
        if key in {"open", "high", "low", "close", "volume"}:
            rename[col] = key.title()
    df = df.rename(columns=rename)
    if not all(col in df.columns for col in needed):
        return pd.DataFrame()
    df = df.loc[:, ~pd.Index(df.columns).duplicated()].copy()
    if "Volume" not in df.columns:
        df["Volume"] = 0
    df.index = pd.to_datetime(df.index, errors="coerce")
    df = df[~df.index.isna()].copy()
    for col in needed + ["Volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=needed)
    df["Volume"] = df["Volume"].fillna(0)
    return df[needed + ["Volume"]].loc[~df.index.duplicated(keep="last")].sort_index()


def _fetch_yahoo_batch_yfinance(tickers, interval, period):
    """yfinance batch download (now only the FALLBACK path; see fetch_yahoo_batch below).

    Fetch many Yahoo tickers in one HTTP batch and return {ticker: OHLCV}.

    This replaces 60 serial downloads in the NIFTY-30 scanner with two batch
    requests (one intraday, one daily). Failed symbols stay empty; no values are
    fabricated or copied from another ticker.
    """
    ticker_list = tuple(str(t).strip() for t in tickers if str(t).strip())
    empty_result = {ticker: pd.DataFrame() for ticker in ticker_list}
    if not ticker_list:
        return empty_result
    try:
        try:
            raw = yf.download(
                tickers=list(ticker_list), period=period, interval=interval,
                group_by="ticker", auto_adjust=False, progress=False,
                threads=True, timeout=8, multi_level_index=True
            )
        except TypeError:
            raw = yf.download(
                tickers=list(ticker_list), period=period, interval=interval,
                group_by="ticker", auto_adjust=False, progress=False,
                threads=True, timeout=8
            )
        if raw is None or not isinstance(raw, pd.DataFrame) or raw.empty:
            log_app_error("fetch_yahoo_batch", f"Yahoo batch returned no rows for {len(ticker_list)} tickers at {interval}/{period}.")
            return empty_result

        results = {}
        if isinstance(raw.columns, pd.MultiIndex):
            for ticker in ticker_list:
                subset = None
                for level in range(raw.columns.nlevels):
                    values = [str(v) for v in raw.columns.get_level_values(level)]
                    if ticker in values:
                        try:
                            actual = raw.columns.get_level_values(level)[values.index(ticker)]
                            subset = raw.xs(actual, axis=1, level=level, drop_level=True)
                            break
                        except Exception:
                            continue
                results[ticker] = _normalize_yahoo_frame(subset) if subset is not None else pd.DataFrame()
        elif len(ticker_list) == 1:
            results[ticker_list[0]] = _normalize_yahoo_frame(raw)
        else:
            # Some provider responses flatten a batch unexpectedly. Do not map
            # one combined series to every company; leave symbols explicitly N/A.
            log_app_error("fetch_yahoo_batch", f"Unexpected single-level columns for multi-ticker request ({interval}).")
            results = dict(empty_result)
        return results
    except Exception as exc:
        log_app_error("fetch_yahoo_batch", exc)
        return empty_result


def _fetch_yahoo_batch_direct(tickers, interval, period, max_workers=4):
    """Fetch each ticker from Yahoo's chart endpoint in parallel threads.

    This is the same endpoint the main chart uses successfully. yfinance's batch download
    often returns nothing on cloud hosts (cookie/crumb or rate-limit blocks), which is why the
    scanner / market board / macro snapshot stayed empty even when single-symbol charts worked."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    ticker_list = [str(t).strip() for t in tickers if str(t).strip()]
    results = {t: pd.DataFrame() for t in ticker_list}
    if not ticker_list:
        return results

    def _one(tk):
        frame, err = _yahoo_chart_api_frame(tk, interval, period, use_breaker=False)
        attempt = 0
        while (frame is None or frame.empty) and err and attempt < 2:
            attempt += 1
            # Back off longer when Yahoo says "too many requests"; short pause for other glitches.
            pytime.sleep(1.0 * attempt if ("429" in str(err) or "Too Many" in str(err)) else 0.3)
            frame, err = _yahoo_chart_api_frame(tk, interval, period, use_breaker=False)
        return tk, frame

    try:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_one, tk) for tk in ticker_list]
            for fut in as_completed(futures, timeout=20):
                try:
                    tk, frame = fut.result()
                    if frame is not None and not frame.empty:
                        results[tk] = _normalize_yahoo_frame(frame)
                except Exception as exc:
                    log_app_error("fetch_yahoo_batch_direct", f"{type(exc).__name__}: {exc}")
    except Exception as exc:
        log_app_error("fetch_yahoo_batch_direct", f"{type(exc).__name__}: {exc}")
    return results


@st.cache_data(max_entries=32, ttl=30, show_spinner=False)
def _fetch_yahoo_batch_cached(tickers, interval, period):
    ticker_list = tuple(str(t).strip() for t in tickers if str(t).strip())
    results = _fetch_yahoo_batch_direct(ticker_list, interval, period)
    missing = tuple(t for t in ticker_list if results.get(t) is None or results[t].empty)
    # yfinance only for symbols the direct endpoint could not supply (and only when the
    # direct path is not completely down, to avoid doubling the wait on a dead network).
    if missing and len(missing) < len(ticker_list):
        fallback = _fetch_yahoo_batch_yfinance(missing, interval, period)
        for t in missing:
            if fallback.get(t) is not None and not fallback[t].empty:
                results[t] = fallback[t]
    elif missing and len(missing) == len(ticker_list):
        results = _fetch_yahoo_batch_yfinance(ticker_list, interval, period)
    return results


def fetch_yahoo_batch(tickers, interval, period):
    """Return {ticker: OHLCV}. Direct Yahoo chart API first, yfinance as fallback.

    A completely empty result is NOT kept in the cache (it used to be cached for 30 s, so a
    single blocked request made the scanner look dead even after pressing refresh)."""
    ticker_list = tuple(str(t).strip() for t in tickers if str(t).strip())
    _key = (ticker_list, str(interval), str(period))
    # Speed: after a fully failed batch, do not re-hammer Yahoo on every 15 s rerun.
    # A short pause (25 s) keeps the page responsive; manual refresh clears it via .clear().
    if pytime.time() < rs.BATCH_FAIL_UNTIL.get(_key, 0):
        return {t: pd.DataFrame() for t in ticker_list}
    result = _fetch_yahoo_batch_cached(ticker_list, str(interval), str(period))
    if ticker_list and all((result.get(t) is None or result[t].empty) for t in ticker_list):
        rs.BATCH_FAIL_UNTIL[_key] = pytime.time() + 25
        try:
            _fetch_yahoo_batch_cached.clear()
        except Exception:
            pass
    else:
        rs.BATCH_FAIL_UNTIL.pop(_key, None)
    return result




def _clear_batch_cache():
    rs.BATCH_FAIL_UNTIL.clear()
    _fetch_yahoo_batch_cached.clear()


fetch_yahoo_batch.clear = _clear_batch_cache


def _yahoo_spark_quotes(tickers):
    """Last-resort quotes for many symbols in ONE request (Yahoo 'spark' endpoint).

    Returns {ticker: {"price": float, "prev": float|None}}. Gives CMP and % change even when the
    per-symbol OHLC requests are rate-limited; no trend data (needs candles)."""
    out = {}
    tks = [str(t).strip() for t in tickers if str(t).strip()]
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
               "Accept": "application/json,text/plain,*/*"}
    for i in range(0, len(tks), 20):
        chunk = tks[i:i + 20]
        for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
            try:
                resp = requests.get(f"https://{host}/v8/finance/spark",
                                    params={"symbols": ",".join(chunk), "range": "5d", "interval": "1d"},
                                    headers=headers, timeout=(3, 8))
                resp.raise_for_status()
                payload = resp.json()
                items = []
                spark = payload.get("spark") if isinstance(payload, dict) else None
                if isinstance(spark, dict) and isinstance(spark.get("result"), list):
                    for it in spark["result"]:
                        r0 = ((it or {}).get("response") or [{}])[0] or {}
                        closes = ((((r0.get("indicators") or {}).get("quote")) or [{}])[0] or {}).get("close") or []
                        items.append(((it or {}).get("symbol"), closes, r0.get("meta") or {}))
                elif isinstance(payload, dict):
                    for sym, val in payload.items():
                        if isinstance(val, dict) and "close" in val:
                            items.append((sym, val.get("close") or [], {"previousClose": val.get("previousClose")}))
                for sym, closes, meta in items:
                    vals = [float(x) for x in closes if x is not None and np.isfinite(float(x))]
                    if not sym or not vals:
                        continue
                    prev = meta.get("previousClose")
                    if prev is None and len(vals) >= 2:
                        prev = vals[-2]
                    out[str(sym)] = {"price": vals[-1], "prev": float(prev) if prev else None}
                rs.YAHOO_LAST_ERRORS.pop("spark", None)
                break
            except Exception as exc:
                rs.YAHOO_LAST_ERRORS["spark"] = f"{host}: {type(exc).__name__}: {str(exc)[:200]}"
    return out


def render_scanner_diagnostics():
    """Shows exactly what Yahoo returned for the scanner so a failure can be diagnosed in seconds."""
    with st.expander("Scanner data diagnostics (open this if prices are N/A)", expanded=False):
        st.caption("Press the test to see what Yahoo answers from THIS server. HTTP 200 = reachable; 429 = rate-limited; "
                   "403 = server IP blocked; connection error = no outbound access to Yahoo.")
        if st.button("Test Yahoo connection now", key="scanner_yahoo_diag_test"):
            rows = []
            hdr = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
                   "Accept": "application/json,text/plain,*/*"}
            for label, url, prm in (
                ("Chart API (query1)", "https://query1.finance.yahoo.com/v8/finance/chart/RELIANCE.NS", {"range": "5d", "interval": "1d"}),
                ("Chart API (query2)", "https://query2.finance.yahoo.com/v8/finance/chart/RELIANCE.NS", {"range": "5d", "interval": "1d"}),
                ("Spark API", "https://query1.finance.yahoo.com/v8/finance/spark", {"symbols": "RELIANCE.NS,TCS.NS", "range": "5d", "interval": "1d"}),
            ):
                t0 = pytime.time()
                try:
                    r = requests.get(url, params=prm, headers=hdr, timeout=(4, 8))
                    rows.append({"Test": label, "Result": f"HTTP {r.status_code}", "Seconds": round(pytime.time() - t0, 2),
                                 "Response start": r.text[:160].replace("\n", " ")})
                except Exception as exc:
                    rows.append({"Test": label, "Result": f"{type(exc).__name__}", "Seconds": round(pytime.time() - t0, 2),
                                 "Response start": str(exc)[:160]})
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        errs = [{"Ticker": t, "Last Yahoo error": rs.YAHOO_LAST_ERRORS[t]} for t in list(NIFTY_TOP30.values()) + ["spark"]
                if t in rs.YAHOO_LAST_ERRORS]
        if errs:
            st.markdown("**Last recorded errors**")
            st.dataframe(pd.DataFrame(errs), use_container_width=True, hide_index=True)
        else:
            st.caption("No fetch errors recorded for the scanner symbols since the app started.")


def _market_quote_from_frames(name, ticker_used, intraday_frame, daily_frame, fallback_label=None):
    """Build one market quote using the newest 5-minute bar, else latest daily close.

    Daily % change is calculated against the last completed daily bar before the
    current quote date. Missing quotes remain NaN; values are never copied from
    other indices or companies.
    """
    empty = {
        "Name": name, "Ticker": ticker_used, "Price": np.nan,
        "ChangePct": np.nan, "Status": "No data returned", "AsOf": "N/A",
        "DisplayName": fallback_label or name,
    }
    try:
        intraday = _normalize_yahoo_frame(intraday_frame)
        daily = _normalize_yahoo_frame(daily_frame)
        intraday = intraday.dropna(subset=["Close"]) if not intraday.empty else intraday
        daily = daily.dropna(subset=["Close"]) if not daily.empty else daily

        use_intraday = not intraday.empty
        if use_intraday and not daily.empty:
            try:
                intraday_date = pd.Timestamp(intraday.index[-1]).date()
                daily_latest_date = pd.Timestamp(daily.index[-1]).date()
                # If the latest intraday bar is older than a newer EOD bar,
                # show the newer EOD value instead of a stale intraday quote.
                if daily_latest_date > intraday_date:
                    use_intraday = False
            except Exception:
                pass

        if use_intraday:
            price = float(intraday["Close"].iloc[-1])
            quote_timestamp = pd.Timestamp(intraday.index[-1])
            quote_date = quote_timestamp.date()
            previous_close = np.nan
            if not daily.empty:
                older_daily = daily[[pd.Timestamp(x).date() < quote_date for x in daily.index]]
                if not older_daily.empty:
                    previous_close = float(older_daily["Close"].iloc[-1])
                elif len(daily) >= 2:
                    previous_close = float(daily["Close"].iloc[-2])
            status = "Latest 5m bar"
        elif not daily.empty:
            price = float(daily["Close"].iloc[-1])
            quote_timestamp = pd.Timestamp(daily.index[-1])
            previous_close = float(daily["Close"].iloc[-2]) if len(daily) >= 2 else np.nan
            status = "Latest daily close"
        else:
            return empty

        change_pct = np.nan
        if pd.notna(previous_close) and previous_close != 0:
            change_pct = ((price - previous_close) / previous_close) * 100.0

        try:
            as_of = ts_to_ist_text(quote_timestamp, with_seconds=False)
        except Exception:
            as_of = str(quote_timestamp)
        return {
            "Name": name,
            "Ticker": ticker_used,
            "Price": round(price, 4),
            "ChangePct": round(float(change_pct), 2) if pd.notna(change_pct) else np.nan,
            "Status": status,
            "AsOf": as_of,
            "DisplayName": fallback_label or name,
        }
    except Exception as exc:
        log_app_error("market_board_quote", f"{name} ({ticker_used}): {exc}")
        return empty


def build_live_market_board_rows():
    """Fetch global/macro + major Indian quotes in two batched Yahoo requests.

    5-minute bars provide the newest available quote when the market/provider
    supplies them. Latest daily close is a clearly marked fallback outside
    market hours or where an intraday instrument is unsupported.
    """
    instruments = GLOBAL_MACRO_ASSETS + MAJOR_INDIAN_MARKET_STOCKS
    tickers = tuple(dict.fromkeys(
        ticker for item in instruments for ticker in item.get("tickers", ())
    ))
    intraday_data = fetch_yahoo_batch(tickers, "5m", "5d")
    daily_data = fetch_yahoo_batch(tickers, "1d", "5d")

    global_rows = []
    indian_rows = []
    for item in instruments:
        chosen_ticker = None
        chosen_row = None
        candidates = item.get("tickers", ())
        for candidate_index, candidate in enumerate(candidates):
            intraday = intraday_data.get(candidate, pd.DataFrame())
            daily = daily_data.get(candidate, pd.DataFrame())
            if (isinstance(intraday, pd.DataFrame) and not intraday.empty) or (isinstance(daily, pd.DataFrame) and not daily.empty):
                chosen_ticker = candidate
                label_override = None
                if item.get("fallback_name") and (candidate_index > 0 or item.get("always_fallback_label")):
                    label_override = item["fallback_name"]
                chosen_row = _market_quote_from_frames(
                    item["name"], candidate, intraday, daily, fallback_label=label_override
                )
                break
        if chosen_row is None:
            chosen_row = _market_quote_from_frames(
                item["name"], candidates[0] if candidates else "N/A",
                pd.DataFrame(), pd.DataFrame()
            )
        (global_rows if item in GLOBAL_MACRO_ASSETS else indian_rows).append(chosen_row)
    return global_rows, indian_rows


# =========================================================
# MACRO / GEO-POLITICAL BIAS + PRE-OPEN OUTLOOK
# =========================================================
# USD/INR, crude oil, dollar index, US yields, India VIX, overnight US/Asia cues and
# geo-political headlines all move Indian indices. This block turns them into a transparent,
# capped score that (a) is added to the live signal as its own audited group ("macro") and
# (b) produces a model-based pre-open gap estimate. It is NOT replayed in backtests (no
# historical macro/news archive), so backtest results keep strict parity with the base engine.
MACRO_TICKERS = (
    ("USDINR", "USD/INR", "INR=X"),
    ("BRENT", "Brent Crude", "BZ=F"),
    ("WTI", "WTI Crude", "CL=F"),
    ("DXY", "Dollar Index", "DX-Y.NYB"),
    ("US10Y", "US 10Y Yield", "^TNX"),
    ("INDIAVIX", "India VIX", "^INDIAVIX"),
    ("ES", "S&P 500 Futures", "ES=F"),
    ("NQ", "Nasdaq Futures", "NQ=F"),
    ("SPX", "S&P 500", "^GSPC"),
    ("NIKKEI", "Nikkei 225", "^N225"),
    ("HSI", "Hang Seng", "^HSI"),
    ("GOLD", "Gold", "GC=F"),
    ("NIFTY", "NIFTY 50", "^NSEI"),
    ("BANKNIFTY", "BANK NIFTY", "^NSEBANK"),
    ("SENSEX", "SENSEX", "^BSESN"),
)
MACRO_SIGNAL_POINT_CAP = 2.0      # max bullish/bearish points the macro group may add to the live score
MACRO_HARD_BLOCK_RAW = 6.0        # raw macro score beyond which an opposite-direction entry can be blocked
# (key, label, sign, moderate %, strong %, points moderate, points strong, why it matters)
MACRO_RULES = (
    ("USDINR", "USD/INR (rupee)", -1, 0.15, 0.40, 1.0, 2.0,
     "Rupee weakness (USD/INR rising) signals FII outflow pressure; a firmer rupee is supportive."),
    ("BRENT", "Brent crude", -1, 1.5, 3.0, 1.0, 2.0,
     "India imports most of its oil: higher crude hurts inflation, the current-account deficit and margins."),
    ("DXY", "Dollar index", -1, 0.30, 0.70, 0.5, 1.0,
     "A stronger dollar drains emerging-market equity flows."),
    ("US10Y", "US 10Y yield", -1, 1.5, 3.5, 0.5, 1.0,
     "Rising US yields pull money out of emerging-market equities."),
    ("INDIAVIX", "India VIX (fear gauge)", -1, 4.0, 9.0, 1.0, 1.5,
     "A rising VIX means rising hedging demand and weaker upside follow-through."),
    ("US", "US overnight (S&P futures)", 1, 0.40, 1.00, 1.0, 2.0,
     "US equities lead global risk appetite and gap Indian markets at the open."),
    ("ASIA", "Asia (Nikkei + Hang Seng)", 1, 0.50, 1.20, 0.5, 1.0,
     "Asian markets trade before India opens and set the regional tone."),
)
# Pre-open gap model: expected NIFTY gap % per 1% move in each driver (heuristic betas, not a guarantee)
PREOPEN_BETAS = {"ES": 0.25, "NQ": 0.10, "ASIA": 0.15, "USDINR": -0.40, "BRENT": -0.06, "DXY": -0.10, "INDIAVIX": -0.02}
PREOPEN_INDEX_BETA = {"NIFTY": 1.0, "BANKNIFTY": 1.15, "SENSEX": 0.95}

_GEO_NEG_TERMS = (
    "war", "attack", "missile", "airstrike", "air strike", "invasion", "escalat", "sanction", "tariff", "blockade",
    "tension", "crash", "plunge", "selloff", "sell-off", "tumble", "recession", "default", "rate hike", "hawkish",
    "outflow", "downgrade", "crisis", "panic", "shutdown", "retaliat", "strike on", "conflict", "terror", "ban on",
    "hormuz", "supply disruption", "inflation surge", "bank run", "slump",
)
_GEO_POS_TERMS = (
    "ceasefire", "cease-fire", "truce", "peace talks", "peace deal", "de-escalat", "rate cut", "dovish", "stimulus",
    "rally", "record high", "inflow", "upgrade", "easing", "trade deal", "optimism", "rebound", "recovers",
    "eases", "relief", "soft landing", "boost",
)


def _headline_score(title):
    """Keyword score for one headline from an Indian-equity viewpoint (-2..+2)."""
    import re as _re
    text = str(title or "").lower()
    score = 0.0
    for term in _GEO_NEG_TERMS:
        if term in text:
            score -= 1.0
    for term in _GEO_POS_TERMS:
        if term in text:
            score += 1.0
    # Oil direction matters more than the generic words: higher crude is negative for India.
    if _re.search(r"(oil|crude|brent).{0,30}(rise|rises|jump|jumps|surge|surges|spike|spikes|soar|soars|climb|climbs|gain|gains|hit)", text):
        score -= 1.0
    if _re.search(r"(oil|crude|brent).{0,30}(fall|falls|drop|drops|slip|slips|slide|slides|tumble|tumbles|decline|declines|ease|eases|retreat|retreats)", text):
        score += 1.0
    return float(np.clip(score, -2.0, 2.0))


@st.cache_data(max_entries=32, ttl=300, show_spinner=False)
def fetch_geo_news():
    """Keyless geo-political / macro headline scan (Google News RSS, last 24h). Titles only."""
    import xml.etree.ElementTree as _ET
    from email.utils import parsedate_to_datetime as _pdt
    queries = (
        ("Geo-political", "war OR ceasefire OR sanctions OR Iran OR Israel OR Russia OR Ukraine OR Taiwan markets"),
        ("Crude / energy", "crude oil prices OPEC Brent"),
        ("Rates / central banks", "RBI OR Fed OR ECB interest rate decision"),
        ("India markets", "Nifty Sensex FII DII flows"),
    )
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/rss+xml,application/xml,text/xml,*/*"}
    seen, rows, errors = set(), [], []

    def _pull(topic_query):
        topic, query = topic_query
        url = "https://news.google.com/rss/search?q=" + quote(query + " when:1d") + "&hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, headers=headers, timeout=(3, 4))
        resp.raise_for_status()
        return topic, _ET.fromstring(resp.content)

    from concurrent.futures import ThreadPoolExecutor as _TPE
    with _TPE(max_workers=4) as pool:
        futures = [pool.submit(_pull, q) for q in queries]
        for fut in futures:
            try:
                topic, root = fut.result(timeout=7)
            except Exception as exc:
                errors.append(type(exc).__name__)
                continue
            taken = 0
            for item in root.iter("item"):
                title = (item.findtext("title") or "").strip()
                if not title or title.lower() in seen:
                    continue
                seen.add(title.lower())
                published = ""
                try:
                    published = ts_to_ist_text(_pdt(item.findtext("pubDate")), with_seconds=False)
                except Exception:
                    pass
                rows.append({"Topic": topic, "Headline": title, "Published": published,
                             "Source": (item.findtext("source") or "").strip(), "Score": _headline_score(title)})
                taken += 1
                if taken >= 8:
                    break
    if not rows:
        return {"available": False, "score": 0.0, "count": 0, "headlines": [], "error": "; ".join(errors) or "no headlines"}
    total = sum(r["Score"] for r in rows)
    score = float(np.clip(total / max(6.0, len(rows)) * 3.0, -3.0, 3.0))
    return {"available": True, "score": round(score, 2), "count": len(rows), "headlines": rows, "error": "; ".join(errors) or None}


@st.cache_data(max_entries=32, ttl=20, show_spinner=False)
def fetch_nse_preopen_nifty():
    """Official NSE pre-open indicative NIFTY value when NSE serves it (best effort, often blocked on cloud IPs)."""
    try:
        headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json,text/plain,*/*",
                   "Referer": "https://www.nseindia.com/market-data/pre-open-market-cm-and-emerge-market",
                   "Accept-Language": "en-US,en;q=0.9"}
        session = requests.Session()
        session.get("https://www.nseindia.com", headers=headers, timeout=4)
        resp = session.get("https://www.nseindia.com/api/market-data-pre-open?key=NIFTY", headers=headers, timeout=4)
        if resp.status_code != 200:
            return None
        status = (resp.json() or {}).get("niftyPreopenStatus") or {}
        price = float(status.get("lastPrice"))
        if not np.isfinite(price) or price <= 0:
            return None
        pct = status.get("pChange")
        return {"price": price, "change_pct": float(pct) if pct is not None else None,
                "source": "NSE official pre-open indicative value"}
    except Exception:
        return None


@st.cache_data(max_entries=32, ttl=60, show_spinner=False)
def fetch_macro_snapshot():
    """Latest quote + % change vs previous close for every macro driver (Yahoo, batched)."""
    tickers = tuple(t for _, _, t in MACRO_TICKERS)
    intraday = fetch_yahoo_batch(tickers, "5m", "5d")
    daily = fetch_yahoo_batch(tickers, "1d", "10d")
    out = {}
    for key, label, tk in MACRO_TICKERS:
        out[key] = _market_quote_from_frames(label, tk, intraday.get(tk, pd.DataFrame()), daily.get(tk, pd.DataFrame()))
    return out


def _macro_change(snapshot, key):
    row = (snapshot or {}).get(key) or {}
    try:
        value = float(row.get("ChangePct"))
        return value if np.isfinite(value) else None
    except Exception:
        return None


def _macro_price(snapshot, key):
    row = (snapshot or {}).get(key) or {}
    try:
        value = float(row.get("Price"))
        return value if np.isfinite(value) else None
    except Exception:
        return None


def _macro_driver_change(snapshot, key):
    """Resolve a composite driver (US / ASIA) to one % change."""
    if key == "US":
        value = _macro_change(snapshot, "ES")
        return value if value is not None else _macro_change(snapshot, "SPX")
    if key == "ASIA":
        vals = [v for v in (_macro_change(snapshot, "NIKKEI"), _macro_change(snapshot, "HSI")) if v is not None]
        return float(np.mean(vals)) if vals else None
    return _macro_change(snapshot, key)


def score_macro_bias(snapshot, geo=None, news_info=None):
    """Combine macro drivers into a bullish/bearish bias for Indian equities.

    Returns raw_score (about -12..+12), signal_points (capped +/-MACRO_SIGNAL_POINT_CAP, what the
    live signal engine receives), a label, per-factor audit rows and a pre-open estimate.
    """
    components, raw, used = [], 0.0, 0
    for key, label, sign, mod, strong, pts_mod, pts_strong, why in MACRO_RULES:
        change = _macro_driver_change(snapshot, key)
        if change is None:
            components.append({"Factor": label, "Move %": "N/A", "Reading": "No data", "Points": 0.0, "Why it matters": why})
            continue
        used += 1
        move = abs(change)
        pts = pts_strong if move >= strong else pts_mod if move >= mod else 0.0
        points = float(np.sign(change) * sign * pts)
        reading = "Neutral"
        if points > 0:
            reading = "Bullish for India"
        elif points < 0:
            reading = "Bearish for India"
        note = why
        if key == "INDIAVIX":
            vix_level = _macro_price(snapshot, "INDIAVIX")
            if vix_level is not None:
                if vix_level >= 22:
                    points -= 1.0
                    reading = "Bearish for India"
                    note = f"VIX level {vix_level:.1f} is elevated (>=22): fear regime. " + why
                elif vix_level >= 18:
                    points -= 0.5
                    note = f"VIX level {vix_level:.1f} is above 18: caution. " + why
        raw += points
        components.append({"Factor": label, "Move %": f"{change:+.2f}", "Reading": reading, "Points": round(points, 2), "Why it matters": note})

    if isinstance(geo, dict) and geo.get("available"):
        used += 1
        geo_points = float(np.clip(geo.get("score", 0.0) * 0.67, -2.0, 2.0))
        raw += geo_points
        components.append({"Factor": "Geo-political / macro headlines", "Move %": f"score {geo['score']:+.1f}/3",
                           "Reading": "Bullish for India" if geo_points > 0.3 else "Bearish for India" if geo_points < -0.3 else "Neutral",
                           "Points": round(geo_points, 2),
                           "Why it matters": f"Keyword scan of {geo.get('count', 0)} recent headlines (titles only; war, sanctions, ceasefire, oil, rates)."})
    if isinstance(news_info, dict) and news_info.get("status") == "ok" and int(news_info.get("article_count") or 0) >= 3 \
            and news_info.get("average_sentiment") is not None:
        avg = float(news_info["average_sentiment"])
        news_points = 0.5 if avg >= 0.25 else -0.5 if avg <= -0.25 else 0.0
        raw += news_points
        components.append({"Factor": "Symbol news sentiment (your provider)", "Move %": f"avg {avg:+.2f}",
                           "Reading": "Bullish for India" if news_points > 0 else "Bearish for India" if news_points < 0 else "Neutral",
                           "Points": news_points, "Why it matters": "Average sentiment of the articles your news provider returned."})

    raw = float(np.clip(raw, -12.0, 12.0))
    signal_points = round(float(np.clip(raw / 3.0, -MACRO_SIGNAL_POINT_CAP, MACRO_SIGNAL_POINT_CAP)), 2)
    if raw >= MACRO_HARD_BLOCK_RAW:
        label = "Strongly Bullish"
    elif raw >= 3.0:
        label = "Bullish"
    elif raw <= -MACRO_HARD_BLOCK_RAW:
        label = "Strongly Bearish"
    elif raw <= -3.0:
        label = "Bearish"
    else:
        label = "Neutral / Mixed"

    # ---- pre-open model ----
    gap_inputs = {}
    for key, beta in PREOPEN_BETAS.items():
        change = _macro_driver_change(snapshot, "ASIA" if key == "ASIA" else key)
        if change is not None:
            gap_inputs[key] = (change, beta)
    pre_open = {"available": False}
    if len(gap_inputs) >= 3:
        gap_pct = float(np.clip(sum(change * beta for change, beta in gap_inputs.values()), -2.0, 2.0))
        session = market_session_status()
        rows = []
        for key, name in (("NIFTY", "NIFTY 50"), ("BANKNIFTY", "BANK NIFTY"), ("SENSEX", "SENSEX")):
            row = (snapshot or {}).get(key) or {}
            price, pct = row.get("Price"), row.get("ChangePct")
            if price is None or not np.isfinite(price):
                continue
            if session["code"] == "open" and pct is not None and np.isfinite(pct) and (1 + pct / 100.0) != 0:
                ref_close = float(price) / (1 + float(pct) / 100.0)   # previous session close
                basis = "previous close"
            else:
                ref_close = float(price)                              # last completed close
                basis = "last close"
            idx_gap = gap_pct * PREOPEN_INDEX_BETA[key]
            rows.append({"Index": name, "Reference close": round(ref_close, 2), "Basis": basis,
                         "Expected gap %": round(idx_gap, 2), "Indicative open": round(ref_close * (1 + idx_gap / 100.0), 2)})
        pre_open = {"available": bool(rows), "gap_pct": round(gap_pct, 2), "rows": rows, "inputs": len(gap_inputs),
                    "direction": "Gap-up" if gap_pct >= 0.15 else "Gap-down" if gap_pct <= -0.15 else "Flat open"}

    return {
        "available": used >= 3, "raw_score": round(raw, 2), "signal_points": signal_points if used >= 3 else 0.0,
        "label": label, "components": components, "pre_open": pre_open, "factors_used": used,
        "block_buy": bool(raw <= -MACRO_HARD_BLOCK_RAW), "block_sell": bool(raw >= MACRO_HARD_BLOCK_RAW),
        "as_of": now_str() + " IST",
        "summary": f"{label} (score {raw:+.1f}, signal {signal_points:+.1f} pts from {used} factors)",
    }


_MACRO_BG = rs.MACRO_BG              # persistent (see runtime_state.py); a per-run copy made every refresh wait for the macro thread again
_MACRO_BG_LOCK = rs.MACRO_BG_LOCK


def _macro_bg_worker(news_info, use_geo_news):
    try:
        ctx = _build_macro_context_blocking(news_info, use_geo_news)
        with _MACRO_BG_LOCK:
            _MACRO_BG.update(ctx=ctx, ts=pytime.time(), geo=use_geo_news)
    finally:
        with _MACRO_BG_LOCK:
            _MACRO_BG["running"] = False


def build_macro_context(news_info=None, use_geo_news=True, wait_seconds=2.5):
    """Non-blocking macro context: refreshes in a background thread and returns the latest finished result.

    Slow/blocked Yahoo or news requests can never freeze the chart; the first load waits at most
    `wait_seconds`, later runs reuse the last good context (refreshed every ~60 s)."""
    with _MACRO_BG_LOCK:
        fresh = _MACRO_BG["ctx"] is not None and (pytime.time() - _MACRO_BG["ts"]) < 60 and _MACRO_BG["geo"] == use_geo_news
        start = (not fresh) and (not _MACRO_BG["running"])
        if start:
            _MACRO_BG["running"] = True
    if start:
        worker = threading.Thread(target=_macro_bg_worker, args=(news_info, use_geo_news), daemon=True)
        worker.start()
        if _MACRO_BG["ctx"] is None:
            worker.join(timeout=wait_seconds)
    with _MACRO_BG_LOCK:
        ctx = _MACRO_BG["ctx"]
    if ctx is None:
        return {"available": False, "raw_score": 0.0, "signal_points": 0.0, "label": "Loading", "components": [],
                "pre_open": {"available": False}, "factors_used": 0, "block_buy": False, "block_sell": False,
                "summary": "Macro data is loading in the background (refresh in a few seconds)", "snapshot": {}, "geo": None}
    return ctx


def _build_macro_context_blocking(news_info=None, use_geo_news=True):
    """Fetch (cached) macro + geo news and return the scored macro context; never raises."""
    try:
        snapshot = fetch_macro_snapshot()
        geo = fetch_geo_news() if use_geo_news else None
        ctx = score_macro_bias(snapshot, geo, news_info)
        ctx["snapshot"], ctx["geo"] = snapshot, geo
        return ctx
    except Exception as exc:
        log_app_error("macro_context", exc)
        return {"available": False, "raw_score": 0.0, "signal_points": 0.0, "label": "Unavailable", "components": [],
                "pre_open": {"available": False}, "factors_used": 0, "block_buy": False, "block_sell": False,
                "summary": f"Macro data unavailable ({type(exc).__name__})", "snapshot": {}, "geo": None}


def render_macro_outlook(macro, show_headlines=True):
    """UI: macro bias, pre-open estimate, per-factor audit and geo-political headlines (all IST)."""
    st.divider()
    st.header("Macro, Pre-Open & Geo-political Outlook")
    session = market_session_status()
    st.caption(f"Indian time now: {now_str()} IST | {session['label']}")
    if not isinstance(macro, dict) or not macro.get("available"):
        st.info("Macro data is not available right now (Yahoo/news request failed). The live signal is using its base score only.")
        return
    pre = macro.get("pre_open") or {}
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Macro bias", macro["label"], delta=f"{macro['raw_score']:+.1f} raw")
    c2.metric("Points added to live signal", f"{macro['signal_points']:+.1f}", help=f"Capped at +/-{MACRO_SIGNAL_POINT_CAP}")
    if pre.get("available"):
        c3.metric("Expected NIFTY gap", f"{pre['gap_pct']:+.2f}%", delta=pre["direction"])
        first = (pre.get("rows") or [{}])[0]
        c4.metric("Indicative NIFTY open (model)", f"{first.get('Indicative open', 'N/A'):,}" if first.get("Indicative open") else "N/A")
    else:
        c3.metric("Expected NIFTY gap", "N/A")
        c4.metric("Indicative NIFTY open (model)", "N/A")
    if macro.get("block_buy"):
        st.warning("Macro headwind is extreme: new BUY entries are blocked while 'Hard-block against extreme macro' is ON.")
    if macro.get("block_sell"):
        st.warning("Macro tailwind is extreme: new SELL entries are blocked while 'Hard-block against extreme macro' is ON.")
    official = fetch_nse_preopen_nifty() if session["code"] == "pre_open" or (session["code"] == "open" and ist_now().time() < time(9, 30)) else None
    if official:
        st.success(f"{official['source']}: NIFTY {official['price']:,.2f}"
                   + (f" ({official['change_pct']:+.2f}%)" if official.get("change_pct") is not None else ""))
    if pre.get("available"):
        st.markdown("**Pre-open estimate (model, not an exchange price)**")
        st.dataframe(pd.DataFrame(pre["rows"]), use_container_width=True, hide_index=True)
        st.caption(f"Estimated from {pre['inputs']} overnight drivers (US futures, Asia, USD/INR, crude, dollar index, VIX) with fixed heuristic "
                   "sensitivities. The official NSE pre-open call-auction price (09:00-09:08 IST) can differ; when NSE serves it, it is shown above.")
    st.markdown("**Factor audit**")
    st.dataframe(pd.DataFrame(macro["components"]), use_container_width=True, hide_index=True)
    geo = macro.get("geo")
    if show_headlines and isinstance(geo, dict):
        if geo.get("available"):
            with st.expander(f"Geo-political / macro headlines ({geo.get('count', 0)}, last 24h)"):
                st.dataframe(pd.DataFrame(geo["headlines"])[["Topic", "Headline", "Source", "Published", "Score"]],
                             use_container_width=True, hide_index=True)
                st.caption("Headlines are scored with a simple keyword model from the viewpoint of Indian equities. Treat it as a context signal, not a verdict.")
        else:
            st.caption(f"Geo-political headline feed unavailable ({geo.get('error')}). Macro score uses market data only.")
    st.caption(f"As of {macro.get('as_of')}. Macro points are added to the live score only; backtests exclude them because historical macro/news is not replayed.")


def _render_market_quote_grid(rows, columns_per_row=5):
    """Render compact market metric cards with per-instrument freshness labels."""
    if not rows:
        st.info("No instruments are configured for this market board.")
        return
    for start in range(0, len(rows), columns_per_row):
        chunk = rows[start:start + columns_per_row]
        cols = st.columns(columns_per_row)
        for col, item in zip(cols, chunk):
            with col:
                price = item.get("Price", np.nan)
                pct = item.get("ChangePct", np.nan)
                price_text = f"{float(price):,.2f}" if pd.notna(price) else "N/A"
                delta_text = f"{float(pct):+.2f}%" if pd.notna(pct) else None
                st.metric(str(item.get("DisplayName") or item.get("Name")), price_text, delta=delta_text)
                st.caption(
                    f"{item.get('Ticker', 'N/A')} · {item.get('Status', 'N/A')}\n"
                    f"As of: {item.get('AsOf', 'N/A')}"
                )


def render_live_global_india_market_board():
    """Render cached market board; network fetches are explicit or at 60s cadence.

    Previously this function fetched two large Yahoo batches on every Streamlit
    rerun before the main chart. A slow Yahoo response could make the entire app
    look frozen. Now the board never blocks initial dashboard rendering.
    """
    st.divider()
    st.header("Global / Macro Performance")
    st.caption(
        "Latest available Yahoo quote: 5-minute bars where available, otherwise latest daily close. "
        "This independent board does not block the selected Angel/Yahoo chart feed."
    )
    refresh_clicked = st.button("Refresh Global + Indian Market Data", key="refresh_global_india_market_board")
    auto_on = bool(st.session_state.get("auto_refresh_enabled", False))
    now_epoch = pytime.time()
    last_fetch_epoch = float(st.session_state.get("market_board_last_fetch_epoch", 0) or 0)
    auto_due = auto_on and (now_epoch - last_fetch_epoch >= 60)
    should_fetch = refresh_clicked or auto_due

    if should_fetch:
        try:
            fetch_yahoo_batch.clear()
            with st.spinner("Loading global indices and Indian stocks (bounded Yahoo requests)…"):
                global_rows, indian_rows = build_live_market_board_rows()
            st.session_state["market_board_cache"] = {
                "global": global_rows, "indian": indian_rows,
                "checked_at": ist_now().strftime("%d-%b-%Y %H:%M:%S"),
            }
            st.session_state["market_board_last_fetch_epoch"] = now_epoch
        except Exception as exc:
            log_app_error("render_live_global_india_market_board", exc)
            st.warning(f"Market board refresh failed: {type(exc).__name__}. Main chart and scanner remain independent.")

    cached = st.session_state.get("market_board_cache")
    if not isinstance(cached, dict):
        st.info("Market overview has not been fetched yet. Press Refresh Global + Indian Market Data. The main dashboard will continue loading without waiting for this optional board.")
        global_rows, indian_rows = [], []
    else:
        global_rows = cached.get("global", [])
        indian_rows = cached.get("indian", [])
        st.caption(f"Last successful board refresh: {cached.get('checked_at', 'N/A')} | Auto refresh checks this board at most once per 60 seconds.")

    if global_rows:
        _render_market_quote_grid(global_rows, columns_per_row=5)
        unavailable_global = sum(pd.isna(row.get("Price", np.nan)) for row in global_rows)
        if unavailable_global:
            st.warning(f"{unavailable_global} global/macro instruments returned no quote. They remain N/A.")
    st.subheader("🇮🇳 Major Indian Stocks — Banks, IT, Auto and Index Leaders")
    if indian_rows:
        _render_market_quote_grid(indian_rows, columns_per_row=5)
        unavailable_indian = sum(pd.isna(row.get("Price", np.nan)) for row in indian_rows)
        if unavailable_indian:
            st.warning(f"{unavailable_indian} Indian stocks returned no quote in this Yahoo batch.")
    else:
        st.caption("Indian stock board will appear after the first manual refresh.")
    st.caption("Source: Yahoo Finance. Yahoo latency varies by instrument. GIFT Nifty proxy is labelled separately and is not represented as a futures quote.")


def build_nifty_top30_scanner():
    """Cached scanner. A result with no prices at all is dropped from the cache so the next
    press of the refresh button really re-fetches instead of replaying the failure."""
    result = _build_nifty_top30_scanner_cached()
    try:
        if result is None or result.empty or result["CMP"].notna().sum() == 0:
            _build_nifty_top30_scanner_cached.clear()
    except Exception:
        pass
    return result


@st.cache_data(max_entries=32, ttl=60, show_spinner=False)
def _build_nifty_top30_scanner_cached():
    rows = []
    intervals = {"3m": "3min", "5m": "5min", "10m": "10min", "15m": "15min"}
    symbols = tuple(NIFTY_TOP30.values())

    # Two batched requests instead of 60 sequential requests.
    intraday_data = fetch_yahoo_batch(symbols, "1m", "7d")
    daily_data = fetch_yahoo_batch(symbols, "1d", "5d")

    # One-request quote fallback for symbols that have neither intraday nor daily candles.
    _no_candles = [t for t in symbols
                   if (intraday_data.get(t) is None or intraday_data[t].empty)
                   and (daily_data.get(t) is None or daily_data[t].empty)]
    spark_quotes = _yahoo_spark_quotes(_no_candles) if _no_candles else {}

    for company, ticker_symbol in NIFTY_TOP30.items():
        try:
            intraday = intraday_data.get(ticker_symbol, pd.DataFrame())
            daily = daily_data.get(ticker_symbol, pd.DataFrame())
            cmp = np.nan
            pct = np.nan
            status = "N/A"
            if intraday.empty and daily.empty and ticker_symbol in spark_quotes:
                _sq = spark_quotes[ticker_symbol]
                cmp = float(_sq["price"])
                if _sq.get("prev"):
                    pct = (cmp - float(_sq["prev"])) / float(_sq["prev"]) * 100.0
                status = "Quote only (Yahoo spark; no candles for trend)"

            if not intraday.empty:
                cmp = float(intraday["Close"].iloc[-1])
                if len(daily) >= 2:
                    previous_close = float(daily["Close"].iloc[-2])
                    if previous_close:
                        pct = (cmp - previous_close) / previous_close * 100.0
                status = "Intraday OHLC"
            elif not daily.empty:
                # Daily close is a transparent last-known CMP fallback. Trend
                # votes remain N/A because intraday bars were not available.
                daily_close = daily["Close"].dropna()
                if len(daily_close) >= 1:
                    cmp = float(daily_close.iloc[-1])
                    if len(daily_close) >= 2 and float(daily_close.iloc[-2]) != 0:
                        pct = (cmp - float(daily_close.iloc[-2])) / float(daily_close.iloc[-2]) * 100.0
                    status = "Daily close only"

            item = {
                "Company": company,
                "CMP": round(cmp, 2) if pd.notna(cmp) else np.nan,
                "% Change": round(pct, 2) if pd.notna(pct) else np.nan,
                "3m": "N/A", "5m": "N/A", "10m": "N/A", "15m": "N/A",
                "Overall": "N/A", "Score": 0, "Data Status": status,
            }
            if not intraday.empty:
                scores = []
                for label, rule in intervals.items():
                    tf_data = resample_ohlcv(intraday, rule)
                    trend, score = classify_stock_timeframe(tf_data)
                    item[label] = trend
                    scores.append(score if trend != "N/A" else 0)
                item["Score"] = int(sum(scores))
                valid = [item[k] for k in intervals if item[k] in ("Bullish", "Bearish", "Neutral")]
                bulls = valid.count("Bullish")
                bears = valid.count("Bearish")
                item["Overall"] = "Bullish" if bulls > bears else "Bearish" if bears > bulls else "Neutral"
            rows.append(item)
        except Exception as exc:
            log_app_error("nifty_top30_scanner", f"{company}: {exc}")
            rows.append({
                "Company": company, "CMP": np.nan, "% Change": np.nan,
                "3m": "N/A", "5m": "N/A", "10m": "N/A", "15m": "N/A",
                "Overall": "N/A", "Score": 0, "Data Status": f"Error: {str(exc)[:100]}"
            })
    return pd.DataFrame(rows)


build_nifty_top30_scanner.clear = _build_nifty_top30_scanner_cached.clear


def scanner_breadth_summary(scanner_df):
    if scanner_df is None or scanner_df.empty:
        return pd.DataFrame()
    result=[]
    for tf in ["3m","5m","10m","15m"]:
        vals=scanner_df[tf].astype(str)
        bull=int((vals=="Bullish").sum()); bear=int((vals=="Bearish").sum()); neutral=int((vals=="Neutral").sum())
        covered=bull+bear+neutral
        result.append({"Timeframe":tf,"Bullish":bull,"Bearish":bear,"Neutral":neutral,
                       "Bullish %":round(100*bull/covered,1) if covered else 0.0,
                       "Bearish %":round(100*bear/covered,1) if covered else 0.0,
                       "Coverage":covered})
    all_vals=scanner_df[["3m","5m","10m","15m"]].values.ravel().tolist()
    valid=[v for v in all_vals if v in ("Bullish","Bearish","Neutral")]
    bull=valid.count("Bullish"); bear=valid.count("Bearish"); neutral=valid.count("Neutral"); total=len(valid)
    result.append({"Timeframe":"Overall (all 4 TF votes)","Bullish":bull,"Bearish":bear,"Neutral":neutral,
                   "Bullish %":round(100*bull/total,1) if total else 0.0,
                   "Bearish %":round(100*bear/total,1) if total else 0.0,"Coverage":total})
    return pd.DataFrame(result)



def _ec_auto_scan_nifty30():
    """Scanner page: the NIFTY Top 30 table is built by a background worker and only READ here, so the page never waits
    and a timer rerun cannot cancel it. Falls back to the old direct load if the worker module is missing."""
    try:
        if _ec_active != "Scanner" or not bool(st.session_state.get("auto_load_pages", True)):
            return
        if bgj is None:
            now_ts = pytime.time()
            res = st.session_state.get("nifty30_scanner_result")
            have = isinstance(res, pd.DataFrame) and not res.empty and "CMP" in res.columns and bool(res["CMP"].notna().any())
            age = now_ts - float(st.session_state.get("_nifty30_auto_ts", 0))
            if (not have and age > 60) or (have and age > 180):
                st.session_state["_nifty30_auto_ts"] = now_ts
                with st.spinner("Loading NIFTY Top 30 (3m / 5m / 10m / 15m)…"):
                    st.session_state["nifty30_scanner_result"] = build_nifty_top30_scanner()
                st.session_state["nifty30_scanner_last_run"] = now_str()
            return
        st_ = bgj.request("nifty30", build_nifty_top30_scanner, max_age=180, retry_after=45)
        val = st_["value"]
        if isinstance(val, pd.DataFrame) and not val.empty and st_["age"] is not None:
            cur = st.session_state.get("_nifty30_bg_stamp")
            stamp = round(pytime.time() - st_["age"], 0)
            if cur != stamp:
                st.session_state["_nifty30_bg_stamp"] = stamp
                st.session_state["nifty30_scanner_result"] = val
                st.session_state["nifty30_scanner_last_run"] = now_str()
        if st_["running"] and st_["value"] is None:
            st.info("⏳ Loading NIFTY Top 30 in the background (about 20-60 s). The page stays usable and fills in by itself.")
        elif st_["error"] and st_["value"] is None:
            st.warning(f"Scanner load failed ({st_['error']}). It retries automatically; you can also press the button.")
    except Exception as exc:
        log_app_error("nifty30_auto_scan", exc)


def blank_nifty_scanner_frame():
    """Show all 30 requested constituents before a network scan is started."""
    return pd.DataFrame([
        {
            "Company": company, "CMP": np.nan, "% Change": np.nan,
            "3m": "N/A", "5m": "N/A", "10m": "N/A", "15m": "N/A",
            "Overall": "N/A", "Score": 0, "Data Status": "Not fetched — press Run Scanner",
        }
        for company in NIFTY_TOP30
    ])


def render_nifty_scanner_result(scanner_df):
    """Render a scanner table only from real provider values; missing values stay N/A."""
    if scanner_df is None or scanner_df.empty:
        st.warning("Yahoo Finance did not return scanner rows. Check network access, provider availability and instrument symbols.")
        return
    breadth = scanner_breadth_summary(scanner_df)
    st.markdown("**NIFTY market breadth by timeframe**")
    st.dataframe(breadth, use_container_width=True, hide_index=True)
    overall_row = breadth[breadth["Timeframe"] == "Overall (all 4 TF votes)"]
    if not overall_row.empty:
        br = overall_row.iloc[0]
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Overall Bullish %", f"{br['Bullish %']:.1f}%", f"{int(br['Bullish'])} bullish votes")
        k2.metric("Overall Bearish %", f"{br['Bearish %']:.1f}%", f"{int(br['Bearish'])} bearish votes")
        k3.metric("Neutral Votes", int(br["Neutral"]))
        k4.metric("Total Valid TF Votes", int(br["Coverage"]))
    display_cols = ["Company", "CMP", "% Change", "3m", "5m", "10m", "15m", "Overall", "Score", "Data Status"]
    st.markdown("**Company-wise CMP, daily % change and 3m / 5m / 10m / 15m trend**")
    st.dataframe(scanner_df[display_cols].sort_values("Score", ascending=False), use_container_width=True, hide_index=True)
    bull_tab, bear_tab, neutral_tab = st.tabs(["Bullish Companies", "Bearish Companies", "Neutral / N/A"])
    with bull_tab:
        bullish = scanner_df[scanner_df["Overall"] == "Bullish"].sort_values("Score", ascending=False)
        if bullish.empty:
            st.info("No bullish companies confirmed across the selected timeframes.")
        else:
            st.dataframe(bullish[display_cols], use_container_width=True, hide_index=True)
    with bear_tab:
        bearish = scanner_df[scanner_df["Overall"] == "Bearish"].sort_values("Score", ascending=True)
        if bearish.empty:
            st.info("No bearish companies confirmed across the selected timeframes.")
        else:
            st.dataframe(bearish[display_cols], use_container_width=True, hide_index=True)
    with neutral_tab:
        neutral = scanner_df[scanner_df["Overall"].isin(["Neutral", "N/A"])]
        if neutral.empty:
            st.info("No neutral / unavailable companies.")
        else:
            st.dataframe(neutral[display_cols], use_container_width=True, hide_index=True)
    top_bull = scanner_df[scanner_df["Overall"] == "Bullish"].sort_values("Score", ascending=False).head(5)
    top_bear = scanner_df[scanner_df["Overall"] == "Bearish"].sort_values("Score", ascending=True).head(5)
    top_b1, top_b2 = st.columns(2)
    with top_b1:
        st.markdown("**Top Bullish Companies**")
        if not top_bull.empty:
            st.dataframe(top_bull[["Company", "CMP", "% Change", "3m", "5m", "10m", "15m", "Score"]], use_container_width=True, hide_index=True)
        else:
            st.info("No top bullish candidate currently.")
    with top_b2:
        st.markdown("**Top Bearish Companies**")
        if not top_bear.empty:
            st.dataframe(top_bear[["Company", "CMP", "% Change", "3m", "5m", "10m", "15m", "Score"]], use_container_width=True, hide_index=True)
        else:
            st.info("No top bearish candidate currently.")
    if scanner_df["CMP"].notna().sum() == 0:
        st.warning("Scanner ran, but Yahoo returned no valid prices for any constituent. The table shows N/A rather than invented values. "
                   "Open 'Scanner data diagnostics' below and press 'Test Yahoo connection now' to see why.")
    render_scanner_diagnostics()


# =========================================================
# NEWS FILTER API — MARKETaux PRIMARY, NEWSAPI LEGACY
# =========================================================
MARKETAUX_NEWS_URL = "https://api.marketaux.com/v1/news/all"

NEWS_SEARCH_ALIASES = {
    "NIFTY": '"NIFTY 50"|NIFTY|"Indian stock market"|"NSE India"|RBI',
    "BANKNIFTY": '"Bank Nifty"|"NIFTY Bank"|BANKNIFTY|"Indian banks"',
    "SENSEX": 'SENSEX|"BSE Sensex"|"Bombay Stock Exchange"|"Indian stock market"',
    "RELIANCE": '"Reliance Industries"|RELIANCE',
    "HDFCBANK": '"HDFC Bank"|HDFCBANK',
    "ICICIBANK": '"ICICI Bank"|ICICIBANK',
    "SBIN": '"State Bank of India"|SBIN|"SBI Bank"',
    "AXISBANK": '"Axis Bank"|AXISBANK',
    "KOTAKBANK": '"Kotak Mahindra Bank"|KOTAKBANK|"Kotak Bank"',
    "TCS": '"Tata Consultancy Services"|TCS',
    "INFY": '"Infosys Limited"|INFY|Infosys',
    "HCLTECH": '"HCL Technologies"|HCLTECH',
    "WIPRO": 'Wipro|WIPRO',
    "TECHM": '"Tech Mahindra"|TECHM',
    "TMPV": '"Tata Motors"|TMPV',
    "MARUTI": '"Maruti Suzuki"|MARUTI',
    "M&M": '"Mahindra and Mahindra"|"Mahindra & Mahindra"|M&M',
    "BAJAJ-AUTO": '"Bajaj Auto"|BAJAJ-AUTO',
    "HEROMOTOCO": '"Hero MotoCorp"|HEROMOTOCO',
    "ITC": '"ITC Limited"|ITC India',
    "LT": '"Larsen and Toubro"|"Larsen & Toubro"',
    "BHARTIARTL": '"Bharti Airtel"|BHARTIARTL',
    "SUNPHARMA": '"Sun Pharmaceutical"|SUNPHARMA|"Sun Pharma"',
    "TITAN": '"Titan Company"|TITAN',
    "NTPC": 'NTPC|"National Thermal Power Corporation"',
    "BEL": '"Bharat Electronics"|BEL India',
    "ONGC": 'ONGC|"Oil and Natural Gas Corporation"',
    "ADANIPORTS": '"Adani Ports"|ADANIPORTS',
    "POWERGRID": '"Power Grid Corporation"|POWERGRID',
    "TRENT": 'Trent Limited|TRENT India',
    "JSWSTEEL": '"JSW Steel"|JSWSTEEL',
    "TATASTEEL": '"Tata Steel"|TATASTEEL',
}

NEWS_ENTITY_MATCH_ALIASES = {
    "NIFTY": ("NIFTY", "NIFTY 50"),
    "BANKNIFTY": ("BANKNIFTY", "BANK NIFTY", "NIFTY BANK"),
    "SENSEX": ("SENSEX", "BSE SENSEX"),
    "RELIANCE": ("RELIANCE", "RELIANCE INDUSTRIES"),
    "HDFCBANK": ("HDFCBANK", "HDFC BANK"),
    "ICICIBANK": ("ICICIBANK", "ICICI BANK"),
    "SBIN": ("SBIN", "STATE BANK OF INDIA"),
    "AXISBANK": ("AXISBANK", "AXIS BANK"),
    "KOTAKBANK": ("KOTAKBANK", "KOTAK MAHINDRA BANK", "KOTAK BANK"),
    "TCS": ("TCS", "TATA CONSULTANCY SERVICES"),
    "INFY": ("INFY", "INFOSYS"),
    "HCLTECH": ("HCLTECH", "HCL TECHNOLOGIES"),
    "WIPRO": ("WIPRO",),
    "TECHM": ("TECHM", "TECH MAHINDRA"),
    "TMPV": ("TMPV", "TATA MOTORS"),
    "MARUTI": ("MARUTI", "MARUTI SUZUKI"),
    "M&M": ("M&M", "MAHINDRA AND MAHINDRA", "MAHINDRA & MAHINDRA"),
    "BAJAJ-AUTO": ("BAJAJ-AUTO", "BAJAJ AUTO"),
    "HEROMOTOCO": ("HEROMOTOCO", "HERO MOTOCORP"),
    "ITC": ("ITC", "ITC LIMITED"),
    "LT": ("LARSEN AND TOUBRO", "LARSEN & TOUBRO"),
    "BHARTIARTL": ("BHARTIARTL", "BHARTI AIRTEL"),
    "SUNPHARMA": ("SUNPHARMA", "SUN PHARMACEUTICAL", "SUN PHARMA"),
    "TITAN": ("TITAN", "TITAN COMPANY"),
    "NTPC": ("NTPC",),
    "BEL": ("BEL", "BHARAT ELECTRONICS"),
    "ONGC": ("ONGC", "OIL AND NATURAL GAS CORPORATION"),
    "ADANIPORTS": ("ADANIPORTS", "ADANI PORTS"),
    "POWERGRID": ("POWERGRID", "POWER GRID CORPORATION"),
    "TRENT": ("TRENT", "TRENT LIMITED"),
    "JSWSTEEL": ("JSWSTEEL", "JSW STEEL"),
    "TATASTEEL": ("TATASTEEL", "TATA STEEL"),
}

NEWS_HIGH_IMPACT_TERMS = (
    "rbi policy", "reserve bank", "monetary policy", "interest rate", "rate hike",
    "rate cut", "inflation", "quarterly results", "earnings", "profit warning",
    "revenue warning", "guidance", "sebi", "regulatory action", "investigation",
    "fraud", "default", "bankruptcy", "downgrade", "credit rating", "merger",
    "acquisition", "sanction", "tariff", "war", "geopolitical", "terror attack",
    "market crash", "trading halt", "trading suspension", "liquidity crisis",
    "government budget", "union budget", "fomc", "federal reserve", "ceasefire",
)


def _read_news_secret(secret_name):
    """Read optional deployment secret without exposing it in the UI or logs."""
    value = os.getenv(secret_name, "")
    if value:
        return str(value).strip()
    try:
        value = st.secrets.get(secret_name, "")
    except Exception:
        value = ""
    return str(value or "").strip()


def _news_failure(provider, message):
    # Fail closed when the news filter is explicitly enabled but the provider
    # cannot be checked. This prevents silently bypassing the selected filter.
    return {
        "allow_trade": False,
        "message": str(message),
        "events": [],
        "provider": provider,
        "status": "error",
        "article_count": 0,
        "sentiment_bias": "N/A",
        "average_sentiment": None,
    }


def _news_parse_datetime(value):
    if not value:
        return None
    try:
        parsed = pd.to_datetime(value, utc=True, errors="coerce")
        if pd.isna(parsed):
            return None
        return parsed.to_pydatetime()
    except Exception:
        return None


def test_news_provider_connection(api_key, provider="Marketaux"):
    """Make one uncached, minimal authenticated request to verify a news API token.

    A successful HTTP 200 with the expected response shape means the token was
    accepted even when the provider currently has zero matching articles.
    Never return or log the token or a request URL containing it.
    """
    provider_name = str(provider or "Marketaux").strip()
    provider_key = provider_name.lower()
    token = str(api_key or "").strip()
    if not token:
        return {
            "ok": False,
            "provider": provider_name,
            "http_status": None,
            "message": "Enter the API token first, then press Test API Connection.",
            "articles": None,
        }

    try:
        if provider_key == "marketaux":
            response = requests.get(
                MARKETAUX_NEWS_URL,
                params={
                    "api_token": token,
                    "search": "NIFTY",
                    "language": "en",
                    "limit": 1,
                },
                timeout=10,
            )
            expected_list_key = "data"
        elif provider_key in ("newsapi", "newsapi (legacy)"):
            response = requests.get(
                "https://newsapi.org/v2/everything",
                params={
                    "apiKey": token,
                    "q": "NIFTY",
                    "language": "en",
                    "sortBy": "publishedAt",
                    "pageSize": 1,
                },
                timeout=10,
            )
            expected_list_key = "articles"
        else:
            return {
                "ok": False,
                "provider": provider_name,
                "http_status": None,
                "message": "Unsupported news provider selected.",
                "articles": None,
            }

        status_code = int(response.status_code)
        try:
            payload = response.json()
        except Exception:
            payload = None

        if status_code == 200:
            if not isinstance(payload, dict):
                return {
                    "ok": False, "provider": provider_name,
                    "http_status": status_code,
                    "message": "Provider returned HTTP 200 but the response was not valid JSON.",
                    "articles": None,
                }
            if provider_key == "marketaux":
                items = payload.get("data")
                valid_shape = isinstance(items, list)
            else:
                valid_shape = payload.get("status") == "ok" and isinstance(payload.get("articles"), list)
                items = payload.get("articles") if isinstance(payload.get("articles"), list) else None
            if not valid_shape:
                return {
                    "ok": False, "provider": provider_name,
                    "http_status": status_code,
                    "message": "Provider accepted the HTTP request but returned an unexpected response format.",
                    "articles": None,
                }
            count = len(items or [])
            return {
                "ok": True,
                "provider": provider_name,
                "http_status": status_code,
                "message": (
                    f"{provider_name} connection successful — API token accepted (HTTP 200). "
                    f"Test query returned {count} article(s). Zero articles can still mean the token is valid."
                ),
                "articles": count,
            }

        if status_code == 401:
            message = "HTTP 401 — API token is invalid or not authorized. Check the token in your provider account."
        elif status_code == 402:
            message = "HTTP 402 — provider usage limit or plan quota reached. Check your account plan/usage."
        elif status_code == 403:
            message = "HTTP 403 — this endpoint or feature is not allowed by the current provider plan."
        elif status_code == 429:
            message = "HTTP 429 — provider rate limit reached. Wait before testing again."
        elif status_code == 400:
            message = "HTTP 400 — provider rejected the test query parameters. Check the API response and plan."
        elif status_code >= 500:
            message = f"HTTP {status_code} — provider server is temporarily unavailable. Try again later."
        else:
            message = f"Provider returned HTTP {status_code}. Check the API token, plan and provider status."

        # Include only a short provider message; redact the token defensively.
        if isinstance(payload, dict):
            err = payload.get("error") or payload.get("message")
            if isinstance(err, dict):
                detail = str(err.get("message") or err.get("code") or "")
            else:
                detail = str(err or "")
            detail = detail.replace(token, "[redacted]").strip()[:180]
            if detail:
                message += " Provider detail: " + detail
        return {
            "ok": False,
            "provider": provider_name,
            "http_status": status_code,
            "message": message,
            "articles": None,
        }
    except requests.Timeout:
        return {
            "ok": False, "provider": provider_name, "http_status": None,
            "message": "Connection test timed out. Check hosting network access and try again.",
            "articles": None,
        }
    except requests.RequestException as exc:
        # Do not display str(exc): request exceptions may contain the full URL/token.
        return {
            "ok": False, "provider": provider_name, "http_status": None,
            "message": f"Network error during connection test ({type(exc).__name__}). Check internet access and retry.",
            "articles": None,
        }
    except Exception as exc:
        return {
            "ok": False, "provider": provider_name, "http_status": None,
            "message": f"Connection test could not be completed ({type(exc).__name__}).",
            "articles": None,
        }


def _news_terms_in(text, terms, word_match=False):
    """Terms found in text. word_match=False is the original plain substring test (so 'war' also hits 'warning', 'software').
    word_match=True only counts whole words (a plural 's'/'es' is allowed), so 'war' no longer fires on 'software'."""
    if not word_match:
        return [term for term in terms if term in text]
    import re as _re
    return [term for term in terms if _re.search(r"(?<![a-z0-9])" + _re.escape(term) + r"(?:s|es)?(?![a-z0-9])", text)]


@st.cache_data(max_entries=32, ttl=300, show_spinner=False)
def get_news_events(api_key, symbol, provider="Marketaux", lookback_hours=6, article_limit=10, word_match=False):
    """Fetch recent financial news and derive a transparent event-risk summary.

    Marketaux is the preferred provider. NewsAPI remains available as a legacy
    option. API tokens are only request parameters and are never written to disk.
    """
    provider = str(provider or "Marketaux").strip()
    provider_key = provider.lower()
    symbol = str(symbol or "NIFTY").strip().upper()
    try:
        lookback_hours = max(1, min(int(lookback_hours), 72))
    except Exception:
        lookback_hours = 6
    try:
        article_limit = max(1, min(int(article_limit), 50))
    except Exception:
        article_limit = 10

    if not str(api_key or "").strip():
        return _news_failure(provider, f"{provider} API token is missing. Enter the key in News Filter API settings or configure it in Streamlit secrets.")

    now_utc = datetime.now(timezone.utc)
    after_utc = now_utc - timedelta(hours=lookback_hours)
    articles = []

    try:
        if provider_key == "marketaux":
            search_terms = NEWS_SEARCH_ALIASES.get(symbol, f'"{symbol}"|{symbol}')
            # Marketaux /v1/news/all accepts api_token, search, country,
            # language, published_after, group_similar and limit parameters.
            params = {
                "api_token": str(api_key).strip(),
                "search": search_terms,
                "countries": "in",
                "language": "en",
                "published_after": after_utc.strftime("%Y-%m-%dT%H:%M"),
                "group_similar": "true",
                "limit": article_limit,
            }
            response = requests.get(MARKETAUX_NEWS_URL, params=params, timeout=6)
            if response.status_code != 200:
                detail = ""
                try:
                    payload = response.json()
                    err = payload.get("error") or payload.get("errors") or payload.get("message")
                    if isinstance(err, (dict, list)):
                        detail = json.dumps(err, ensure_ascii=False)[:240]
                    elif err:
                        detail = str(err)[:240]
                except Exception:
                    detail = ""
                if detail and str(api_key).strip():
                    detail = detail.replace(str(api_key).strip(), "[redacted]")
                suffix = f": {detail}" if detail else ""
                return _news_failure("Marketaux", f"Marketaux API returned HTTP {response.status_code}{suffix}. Check the token, plan limit and API availability.")
            payload = response.json()
            if not isinstance(payload, dict):
                return _news_failure("Marketaux", "Marketaux returned an unexpected response format.")
            articles = payload.get("data") or []
            if not isinstance(articles, list):
                return _news_failure("Marketaux", "Marketaux response did not contain a valid article list.")

        elif provider_key in ("newsapi", "newsapi (legacy)"):
            params = {
                "q": symbol,
                "sortBy": "publishedAt",
                "pageSize": min(article_limit, 100),
                "language": "en",
                "from": after_utc.strftime("%Y-%m-%dT%H:%M:%S"),
                "apiKey": str(api_key).strip(),
            }
            response = requests.get("https://newsapi.org/v2/everything", params=params, timeout=6)
            if response.status_code != 200:
                try:
                    payload = response.json()
                    detail = str(payload.get("message") or payload.get("code") or "")[:240]
                except Exception:
                    detail = ""
                suffix = f": {detail}" if detail else ""
                return _news_failure("NewsAPI", f"NewsAPI returned HTTP {response.status_code}{suffix}.")
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("status") != "ok":
                return _news_failure("NewsAPI", "NewsAPI returned an unsuccessful or unexpected response.")
            articles = payload.get("articles") or []
        else:
            return _news_failure(provider, "Unsupported news provider selected.")

        events = []
        sentiment_values = []
        high_impact_count = 0
        strong_negative_count = 0
        for article in articles[:article_limit]:
            title = str(article.get("title") or "Untitled news article").strip()
            description = str(article.get("description") or article.get("snippet") or "").strip()
            published = article.get("published_at") or article.get("publishedAt")
            published_dt = _news_parse_datetime(published)
            is_recent = bool(published_dt and after_utc <= published_dt <= now_utc + timedelta(minutes=5))

            if provider_key == "marketaux":
                source = str(article.get("source") or "Marketaux")
                article_url = str(article.get("url") or "")
                entity_rows = article.get("entities") or []
                entity_labels = []
                selected_scores = []
                relevant_aliases = NEWS_ENTITY_MATCH_ALIASES.get(symbol, (symbol,))
                for entity in entity_rows:
                    if not isinstance(entity, dict):
                        continue
                    entity_symbol = str(entity.get("symbol") or "").upper()
                    entity_name = str(entity.get("name") or "")
                    entity_labels.append(entity_symbol or entity_name)
                    entity_identity = f"{entity_symbol} {entity_name}".upper()
                    is_selected_entity = any(alias.upper() in entity_identity for alias in relevant_aliases)
                    raw_score = entity.get("sentiment_score")
                    try:
                        score = float(raw_score)
                        if is_selected_entity and math.isfinite(score) and -1.0 <= score <= 1.0:
                            selected_scores.append(score)
                    except (TypeError, ValueError):
                        pass
                sentiment_score = float(np.mean(selected_scores)) if selected_scores else None
            else:
                source_obj = article.get("source") or {}
                source = str(source_obj.get("name") or "NewsAPI") if isinstance(source_obj, dict) else "NewsAPI"
                article_url = str(article.get("url") or "")
                entity_labels = []
                sentiment_score = None

            combined_text = f"{title} {description}".lower()
            matched_terms = _news_terms_in(combined_text, NEWS_HIGH_IMPACT_TERMS, word_match)
            negative_sentiment = sentiment_score is not None and sentiment_score <= -0.55
            high_impact = bool(is_recent and matched_terms)
            strong_negative = bool(is_recent and negative_sentiment)
            risk_flag = high_impact or strong_negative
            if high_impact:
                high_impact_count += 1
            if strong_negative:
                strong_negative_count += 1
            if is_recent and sentiment_score is not None:
                sentiment_values.append(sentiment_score)

            events.append({
                "Title": title,
                "Source": source,
                "Published (UTC)": published or "N/A",
                "Sentiment": round(sentiment_score, 3) if sentiment_score is not None else "N/A",
                "Entities": ", ".join(dict.fromkeys([x for x in entity_labels if x])) or "N/A",
                "Risk Flag": "HIGH IMPACT / NEGATIVE" if risk_flag else "Normal",
                "Risk Reason": (", ".join(matched_terms) if high_impact else ("Strong negative entity sentiment" if strong_negative else "")),
                "Article": article_url,
                "Description": description[:500],
                "_recent": is_recent,
            })

        # Keep the visible event list recent; the API already filters by time,
        # but this extra check avoids provider-side date boundary surprises.
        recent_events = [event for event in events if event.get("_recent")]
        for event in recent_events:
            event.pop("_recent", None)
        average_sentiment = float(np.mean(sentiment_values)) if sentiment_values else None
        if average_sentiment is None:
            sentiment_bias = "N/A"
        elif average_sentiment >= 0.15:
            sentiment_bias = "Positive"
        elif average_sentiment <= -0.15:
            sentiment_bias = "Negative"
        else:
            sentiment_bias = "Neutral"

        allow_trade = not any(
            str(event.get("Risk Flag", "Normal")) != "Normal" for event in recent_events
        )
        if high_impact_count or strong_negative_count:
            message = f"News risk detected: {high_impact_count} high-impact headline(s), {strong_negative_count} strongly negative sentiment item(s) within {lookback_hours}h. New signal entries are blocked by the news filter."
        elif recent_events:
            message = f"{len(recent_events)} recent relevant article(s); no configured high-impact or strong-negative risk flag detected."
        else:
            message = f"No recent relevant articles returned for {symbol} in the last {lookback_hours}h."

        return {
            "allow_trade": allow_trade,
            "message": message,
            "events": recent_events,
            "provider": "Marketaux" if provider_key == "marketaux" else "NewsAPI",
            "status": "ok",
            "article_count": len(recent_events),
            "sentiment_bias": sentiment_bias,
            "average_sentiment": round(average_sentiment, 3) if average_sentiment is not None else None,
        }
    except requests.Timeout:
        log_app_error("get_news_events", f"{provider} request timed out")
        return _news_failure(provider, f"{provider} request timed out. News filter is unavailable; new signal entries are paused.")
    except requests.RequestException as exc:
        # Avoid logging request URLs: providers receive API tokens in query params.
        log_app_error("get_news_events", f"{provider} network error: {type(exc).__name__}")
        return _news_failure(provider, f"{provider} network error ({type(exc).__name__}). News filter is unavailable; new signal entries are paused.")
    except Exception as exc:
        log_app_error("get_news_events", f"{provider} parsing error: {type(exc).__name__}")
        return _news_failure(provider, f"{provider} response could not be processed ({type(exc).__name__}). News filter is unavailable; new signal entries are paused.")


# =========================================================
# OPTION CHAIN / PCR / OI
# =========================================================


_NSE_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
    "Referer": "https://www.nseindia.com/option-chain",
}


def _nse_option_chain_download(symbol):
    """Download an option chain from NSE. Tries the classic endpoint, then the newer v3 endpoint
    (needs the nearest expiry). Returns the JSON dict or None. NSE blocks many cloud IPs, so every
    step has a short timeout."""
    sess = requests.Session()
    page_headers = dict(_NSE_BROWSER_HEADERS, Accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")
    for warm in ("https://www.nseindia.com", "https://www.nseindia.com/option-chain"):   # cookies NSE expects
        try:
            sess.get(warm, headers=page_headers, timeout=(3, 4))
        except Exception:
            pass

    def _ok(payload):
        try:
            return bool(payload and payload.get("records", {}).get("data"))
        except Exception:
            return False

    try:   # 1) classic endpoint
        resp = sess.get(f"https://www.nseindia.com/api/option-chain-indices?symbol={symbol}", headers=_NSE_BROWSER_HEADERS, timeout=(3, 5))
        if resp.status_code == 200 and _ok(resp.json()):
            return resp.json()
    except Exception:
        pass
    try:   # 2) v3 endpoint: contract-info gives the expiries
        info = sess.get(f"https://www.nseindia.com/api/option-chain-contract-info?symbol={symbol}", headers=_NSE_BROWSER_HEADERS, timeout=(3, 5)).json()
        expiries = list(info.get("expiryDates") or [])
        if expiries:
            resp = sess.get("https://www.nseindia.com/api/option-chain-v3",
                            params={"type": "Indices", "symbol": symbol, "expiry": expiries[0]},
                            headers=_NSE_BROWSER_HEADERS, timeout=(3, 6))
            if resp.status_code == 200 and _ok(resp.json()):
                return resp.json()
    except Exception:
        pass
    return None


def _option_chain_worker(symbol="NIFTY", up=None):
    """Live option chain, else the last good snapshot (marked stale), else None.
    `up` (optional, set only when the Upstox-chain switch is ON and a token exists): {"token", "index_key", "expiry"} -> Upstox is tried first, NSE is the fallback."""

    def _last_good():
        try:
            if os.path.exists(OPTION_CHAIN_FILE):
                with open(OPTION_CHAIN_FILE, "r") as f:
                    cache = json.load(f)
                if cache.get("symbol") == symbol and cache.get("data"):
                    data = cache["data"]
                    data["_ec_meta"] = {"stale": True, "saved_at": cache.get("saved_at")}
                    return data
        except Exception:
            pass
        return None

    if up and uoc is not None:
        try:
            _pl, _st = uoc.fetch_chain(requests, upstox_headers(up["token"]), UPSTOX_API_BASE, up["index_key"], up["expiry"])
            _shaped = uoc.to_nse_shape(_pl, now=datetime.now(uoc.IST))
            if _shaped:
                try:
                    with open(OPTION_CHAIN_FILE, "w") as f:
                        json.dump({"symbol": symbol, "saved_at": now_str(), "data": _shaped}, f)
                except Exception:
                    pass
                _shaped["_ec_meta"] = {"stale": False, "saved_at": now_str(), "source": "Upstox"}
                return _shaped
            log_app_error("upstox_option_chain", f"no usable chain for {symbol} (HTTP {_st}); falling back" + (" to NSE" if symbol in ("NIFTY", "BANKNIFTY") else ""))
        except Exception as _ue:
            log_app_error("upstox_option_chain", f"{type(_ue).__name__}: {_ue}")
    if symbol not in ("NIFTY", "BANKNIFTY"):
        return _last_good()                      # NSE has nothing usable for this symbol (e.g. SENSEX)
    if pytime.time() < rs.NSE_DOWN_UNTIL:
        return _last_good()
    try:
        data = _nse_option_chain_download(symbol)
        if not data:
            rs.NSE_DOWN_UNTIL = pytime.time() + 120      # NSE refused / blocked this server; retry in 2 minutes
            log_app_error("get_option_chain_snapshot", "NSE returned no option chain (blocked or empty)")
            return _last_good()
        try:
            with open(OPTION_CHAIN_FILE, "w") as f:
                json.dump({"symbol": symbol, "saved_at": now_str(), "data": data}, f)
        except Exception:
            pass
        data["_ec_meta"] = {"stale": False, "saved_at": now_str()}
        return data
    except Exception as e:
        rs.NSE_DOWN_UNTIL = pytime.time() + 120
        log_app_error("get_option_chain_snapshot", e)
        return _last_good()


def get_option_chain_snapshot(symbol="NIFTY"):
    """Option chain without ever blocking the page: fresh copy (< 2 min) from memory, else the download runs in the
    background and we wait only what is left of this refresh's budget; otherwise the last good snapshot is returned."""
    from concurrent.futures import TimeoutError as _FutTimeout
    now = pytime.time()
    ent = rs.OPTION_CHAIN.get(symbol)
    if ent and now - ent["ts"] < 120:
        return ent["data"]
    fkey = ("option_chain", symbol)
    fut = rs.FETCH_PENDING.get(fkey)
    _up = None
    try:
        _tok = st.session_state.get("upstox_access_token", "")
        if uoc is not None and _tok and bool(st.session_state.get("uoc_on", False)):
            _ik = resolve_upstox_instrument_key(symbol)
            _ex = uoc.nearest_expiry(_opt_rows_for_card(), symbol, ist_now().date())
            if _ik and _ex:
                _up = {"token": _tok, "index_key": _ik, "expiry": _ex}
    except Exception as _ue:
        log_app_error("upstox_option_chain_setup", _ue)
    if fut is None and (now >= rs.NSE_DOWN_UNTIL or _up) and (symbol in ("NIFTY", "BANKNIFTY") or _up):
        fut = rs.FETCH_POOL.submit(_option_chain_worker, symbol, _up)
        rs.FETCH_PENDING[fkey] = fut
    if fut is not None:
        try:
            data = _ec_wait_for(fut, 3.0)
            rs.FETCH_PENDING.pop(fkey, None)
            rs.OPTION_CHAIN[symbol] = {"ts": pytime.time(), "data": data}
            return data
        except _FutTimeout:
            pass
        except Exception as exc:
            rs.FETCH_PENDING.pop(fkey, None)
            log_app_error("get_option_chain_snapshot", exc)
    return ent["data"] if ent else None


get_option_chain_snapshot.clear = lambda: rs.OPTION_CHAIN.clear()


def get_dynamic_option_chain_symbol(selected_symbol):
    if selected_symbol == "BANKNIFTY":
        return "BANKNIFTY"
    if selected_symbol == "SENSEX":
        try:   # only the optional Upstox chain can give a real SENSEX chain; NSE's NIFTY chain is not a SENSEX value
            if uoc is not None and bool(st.session_state.get("uoc_on", False)) and st.session_state.get("upstox_access_token", ""):
                return "SENSEX"
        except Exception:
            pass
        return None  # NSE's NIFTY option-chain PCR is not a SENSEX option-chain value.
    return "NIFTY"


def parse_option_chain_metrics(symbol="NIFTY"):
    data = get_option_chain_snapshot(symbol)
    empty = {"pcr": None, "oi_bias": "N/A", "long_unwinding": False, "short_covering": False,
             "call_oi": 0, "put_oi": 0, "call_change_oi": 0, "put_change_oi": 0}
    if not data:
        return empty
    try:
        total_ce = total_pe = ce_change_oi = pe_change_oi = 0.0
        records = data.get("records", {}).get("data", [])
        for item in records:
            ce = item.get("CE") or {}
            pe = item.get("PE") or {}
            total_ce += float(ce.get("openInterest") or 0)
            total_pe += float(pe.get("openInterest") or 0)
            ce_change_oi += float(ce.get("changeinOpenInterest") or 0)
            pe_change_oi += float(pe.get("changeinOpenInterest") or 0)
        pcr = round(total_pe / total_ce, 2) if total_ce > 0 else None
        # Current traded volume of calls / puts for the NEAREST expiry (what the NSE option-chain page shows).
        call_vol = put_vol = 0.0
        try:
            _today = ist_now().date()
            _exp = {}
            for item in records:
                _d = pd.to_datetime(item.get("expiryDate") or item.get("expiryDates"), format="%d-%b-%Y", errors="coerce")
                if pd.notna(_d) and _d.date() >= _today:
                    _exp[id(item)] = _d
            _near = min(_exp.values()) if _exp else None
            for item in records:
                if _near is not None and _exp.get(id(item)) != _near:
                    continue
                call_vol += float((item.get("CE") or {}).get("totalTradedVolume") or 0)
                put_vol += float((item.get("PE") or {}).get("totalTradedVolume") or 0)
            _near_txt = _near.strftime("%d-%b-%Y") if _near is not None else "all expiries"
        except Exception:
            _near_txt = "n/a"
        _meta = data.get("_ec_meta") or {}
        # The old version called Put OI > Call OI "Bullish" and then scored both
        # PCR and OI, double-counting the same information. Keep OI as a descriptive
        # change-in-OI comparison and do not turn it into a directional score.
        oi_total_change = abs(ce_change_oi) + abs(pe_change_oi)
        if oi_total_change <= 0 or abs(pe_change_oi - ce_change_oi) < 0.20 * oi_total_change:
            oi_bias = "Neutral"
        elif pe_change_oi > ce_change_oi:
            oi_bias = "Put OI change higher"
        else:
            oi_bias = "Call OI change higher"
        return {"pcr": pcr, "oi_bias": oi_bias, "long_unwinding": False, "short_covering": False,
                "call_oi": int(total_ce), "put_oi": int(total_pe),
                "call_change_oi": int(ce_change_oi), "put_change_oi": int(pe_change_oi),
                "call_volume": int(call_vol), "put_volume": int(put_vol),
                "volume_pcr": round(put_vol / call_vol, 2) if call_vol > 0 else None,
                "chain_expiry": _near_txt, "chain_stale": bool(_meta.get("stale")),
                "chain_saved_at": _meta.get("saved_at"), "chain_source": _meta.get("source", "NSE"),
                "chain_time": (data.get("records", {}) or {}).get("timestamp")}
    except Exception as exc:
        log_app_error("parse_option_chain_metrics", exc)
        return empty


# =========================================================
# SIGNAL ANALYSIS HELPERS
# =========================================================
def detect_gap_filter(df):
    """Detect an actual session gap, not the open-to-previous-close noise of every intraday candle."""
    neutral = {"gap_up": False, "gap_down": False, "gap_pct": 0.0, "allow_trade": True}
    try:
        if df is None or len(df) < 2 or not {"Open", "Close"}.issubset(df.columns):
            return neutral
        idx = pd.to_datetime(df.index, errors="coerce")
        work = df.loc[~idx.isna(), ["Open", "Close"]].copy()
        work.index = idx[~idx.isna()]
        if len(work) < 2:
            return neutral
        # One calendar-day code per candle, in order of first appearance (vectorised; was a Python loop of x.date()).
        _day_codes, _day_uniques = pd.factorize(work.index.normalize())
        unique_dates = list(range(len(_day_uniques)))
        if len(unique_dates) >= 2:
            current_session = work.loc[_day_codes == (len(_day_uniques) - 1)]
            previous_session = work.loc[_day_codes == (len(_day_uniques) - 2)]
            current_open = float(current_session["Open"].iloc[0])
            previous_close = float(previous_session["Close"].iloc[-1])
        else:
            # With only one intraday session in the sample, there is no reliable
            # previous-session close. Do not misclassify an ordinary candle as a gap.
            if len(work) >= 2 and (work.index[-1] - work.index[0]).total_seconds() >= 20 * 3600:
                current_open = float(work["Open"].iloc[-1])
                previous_close = float(work["Close"].iloc[-2])
            else:
                return neutral
        if not np.isfinite(previous_close) or previous_close <= 0 or not np.isfinite(current_open):
            return neutral
        gap_pct = ((current_open - previous_close) / previous_close) * 100.0
        return {
            "gap_up": gap_pct >= GAP_FILTER_PCT,
            "gap_down": gap_pct <= -GAP_FILTER_PCT,
            "gap_pct": round(float(gap_pct), 2),
            "allow_trade": abs(gap_pct) < 2.5,
        }
    except Exception as exc:
        log_app_error("detect_gap_filter", exc)
        return neutral


def detect_market_regime(df):
    try:
        latest = df.iloc[-1]
        close_price = float(latest["Close"])
        adx = float(latest["ADX"]) if pd.notna(latest["ADX"]) else 0.0
        atr = float(latest["ATR"]) if pd.notna(latest["ATR"]) else 0.0
        ema20 = float(latest["EMA20"])
        ema50 = float(latest["EMA50"])

        atr_pct = (atr / close_price) * 100 if close_price else 0.0
        ema_spread_pct = (abs(ema20 - ema50) / close_price) * 100 if close_price else 0.0

        # The old rule also demanded |EMA20-EMA50| >= 0.3% of price, which on 1m-5m candles is 50-75 points, so a strong trend (ADX 35-50, SuperTrend up)
        # was still reported as "Trending Market: No". ADX >= 25 is the standard trend test; the old extra condition can be switched back on in Settings.
        try:
            _adx_only = bool(st.session_state.get("trend_adx_only", True))
        except Exception:
            _adx_only = True
        trending = adx >= TRENDING_ADX_MIN and (_adx_only or ema_spread_pct >= 0.3)
        sideways = adx <= SIDEWAYS_ADX_MAX and ema_spread_pct < 0.3
        high_volatility = atr_pct >= HIGH_VOL_ATR_PCT

        is_breakout = bool(latest.get("Breakout", False)) if pd.notna(latest.get("Breakout", False)) else False
        is_breakdown = bool(latest.get("Breakdown", False)) if pd.notna(latest.get("Breakdown", False)) else False
        if is_breakout:
            regime = "Breakout"
        elif is_breakdown:
            regime = "Breakdown"
        elif trending and high_volatility:
            regime = "Trending High Volatility"
        elif trending:
            regime = "Trending Up" if ema20 >= ema50 else "Trending Down"
        elif sideways:
            regime = "Range Bound"
        elif high_volatility:
            regime = "High Volatility"
        elif atr_pct < 0.5:
            regime = "Low Volatility"
        else:
            regime = "Balanced"

        return {
            "regime": regime,
            "trending": trending,
            "sideways": sideways,
            "high_volatility": high_volatility,
            "atr_pct": round(atr_pct, 2),
            "ema_spread_pct": round(ema_spread_pct, 2)
        }
    except Exception as e:
        log_app_error("detect_market_regime", e)
        return {
            "regime": "Unknown",
            "trending": False,
            "sideways": False,
            "high_volatility": False,
            "atr_pct": 0.0,
            "ema_spread_pct": 0.0
        }


def classify_strategy_grade(score):
    if score >= 90:
        return "A+"
    if score >= 80:
        return "A"
    if score >= 70:
        return "B"
    if score >= 55:
        return "C"
    return "D"


def strategy_health_monitor(validation_score, win_rate, profit_factor, max_drawdown):
    health = 50
    if validation_score >= 80:
        health += 20
    elif validation_score >= 65:
        health += 10
    if win_rate >= 60:
        health += 15
    elif win_rate < 45:
        health -= 10
    if profit_factor >= 1.8:
        health += 10
    elif profit_factor < 1.2:
        health -= 10
    if max_drawdown <= 5:
        health += 10
    elif max_drawdown > 15:
        health -= 15

    health = max(0, min(100, health))
    if health >= 85:
        label = "Excellent"
    elif health >= 70:
        label = "Healthy"
    elif health >= 55:
        label = "Average"
    elif health >= 40:
        label = "Weak"
    else:
        label = "Critical"
    return health, label


def get_higher_timeframe(tf):
    if tf == "1m":
        return "3m", "7d"
    if tf == "3m":
        return "5m", "30d"
    if tf == "5m":
        return "15m", "30d"
    if tf == "10m":
        return "30m", "60d"
    if tf == "15m":
        return "30m", "60d"
    if tf == "30m":
        return "1h", "90d"
    if tf == "1h":
        return "1d", "1y"
    return "1d", "1y"


def session_filter(df, tf):
    if tf == "1d":
        return {"valid": True, "message": "Daily timeframe - session filter skipped"}
    try:
        if df is None or df.empty:
            return {"valid": False, "message": "No candle timestamp available"}
        last_ts = pd.Timestamp(df.index[-1])
        if last_ts.tzinfo is not None:
            last_ts = last_ts.tz_convert("Asia/Kolkata")
        current_t = last_ts.time()
        if current_t < time(9, 20):
            return {"valid": False, "message": "Avoid first 5-10 minutes after open"}
        if time(12, 15) <= current_t <= time(13, 15):
            return {"valid": False, "message": "Lunch low-momentum window"}
        return {"valid": True, "message": "Session timing okay"}
    except Exception:
        return {"valid": True, "message": "Session filter unavailable; not used as a blocker"}


DEFAULT_BACKTEST_COST_BPS = 2.0   # per side, covers brokerage + STT/charges + slippage


def _backtest_cost_bps():
    """Per-side trading cost used by the backtest (Settings -> Backtest costs). 0 turns costs off."""
    try:
        return max(0.0, float(st.session_state.get("backtest_cost_bps", DEFAULT_BACKTEST_COST_BPS)))
    except Exception:
        return DEFAULT_BACKTEST_COST_BPS


def _wilson_interval(win_pct, n, z=1.96):
    """95% Wilson interval (in %) for a measured win rate. Shows how uncertain a small sample is."""
    try:
        n = int(n or 0)
        if n <= 0 or win_pct is None:
            return None
        p = float(win_pct) / 100.0
        den = 1 + z * z / n
        centre = (p + z * z / (2 * n)) / den
        half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / den
        return round(max(0.0, centre - half) * 100, 1), round(min(1.0, centre + half) * 100, 1)
    except Exception:
        return None


def _call_compat(fn, *args, **kwargs):
    """Call fn with the newer keyword arguments; if an older risk_manager.py is deployed beside this app.py (a file was not
    uploaded), retry without the keywords the old version does not know, instead of crashing the page."""
    try:
        return fn(*args, **kwargs)
    except TypeError as exc:
        if "unexpected keyword" in str(exc):
            return fn(*args)
        raise


def _exposure_group(symbol):
    """Instruments that move together share a group: all three indices are one bet, other names group by sector."""
    sym = str(symbol).upper()
    if sym in ("NIFTY", "BANKNIFTY", "SENSEX", "FINNIFTY") or (sym.split(" ")[0] in ("NIFTY", "BANKNIFTY", "SENSEX", "FINNIFTY") and ("CE" in sym.split(" ") or "PE" in sym.split(" "))):
        return "Indices"
    try:
        return ai_engine.AL_SECTOR_MAP.get(str(symbol), "Other")
    except Exception:
        return "Other"


def _exposure_guard(journal, symbol, side):
    """Correlated-position check for a NEW paper order. Returns {"warning": str, "block": str}.
    Counts open positions in the same group AND the same direction (BUY+BUY in two banks is one bet, not two).
    Warns by default; only refuses when Settings -> Correlated exposure -> 'Refuse' is on. Never raises."""
    out = {"warning": "", "block": ""}
    try:
        if not bool(st.session_state.get("exposure_guard_on", True)):
            return out
        limit = int(st.session_state.get("exposure_guard_max", 2))
        pos = ai_engine.ai_lab_open_positions(journal)
        if pos is None or pos.empty:
            return out
        grp = _exposure_group(symbol)
        side = str(side).upper()
        same = pos[(pos["Symbol"].map(_exposure_group) == grp) & (pos["Side"].astype(str).str.upper() == side)]
        n = len(same)
        if n >= limit:
            names = ", ".join(sorted(set(same["Symbol"].astype(str))))
            msg = (f"You already hold {n} open {side} position(s) in the same group '{grp}' ({names}). "
                   f"These move together, so a new one adds risk without adding diversification.")
            out["warning"] = msg
            if bool(st.session_state.get("exposure_guard_block", False)):
                out["block"] = msg
    except Exception as exc:
        log_app_error("exposure_guard", exc)
    return out


def _timing_guard(journal, timeframe, now_dt):
    """Trade-timing guard for manual paper orders.
    Returns {"warnings": [...], "block": message or None}.
    1) Data-driven: if YOUR closed paper trades in this timeframe and this clock hour have >= 15 samples and a
       non-positive average net P&L, that slot is a proven loser -> block (Settings: "Trade timing guard").
    2) Fixed windows: first 15 min and last 20 min of the NSE session are noisy -> warn always, block only if enabled."""
    out = {"warnings": [], "block": None}
    try:
        data_on = bool(st.session_state.get("timing_guard_data", True))
        windows_block = bool(st.session_state.get("timing_guard_windows", False))
        minutes = now_dt.hour * 60 + now_dt.minute
        if 9 * 60 + 15 <= minutes < 9 * 60 + 30:
            msg = "Opening 15 minutes (09:15-09:30): spreads and whipsaws are largest."
            out["warnings"].append(msg)
            if windows_block:
                out["block"] = msg + " Blocked by the timing guard."
        elif 15 * 60 + 10 <= minutes <= 15 * 60 + 30:
            msg = "Last 20 minutes (15:10-15:30): fast, erratic closing moves."
            out["warnings"].append(msg)
            if windows_block:
                out["block"] = msg + " Blocked by the timing guard."
        if data_on and journal is not None and not journal.empty and {"Status", "PnL", "Timeframe", "DateTime"}.issubset(journal.columns):
            closed = journal[journal["Status"].astype(str).str.upper() == "CLOSED"].copy()
            closed = closed[closed["Timeframe"].astype(str) == str(timeframe)]
            when = pd.to_datetime(closed["DateTime"], format="%d-%m-%Y %H:%M:%S", errors="coerce")
            pnl = pd.to_numeric(closed["PnL"], errors="coerce")
            ok = when.notna() & pnl.notna()
            same_hour = ok & (when.dt.hour == now_dt.hour)
            n = int(same_hour.sum())
            if n >= 15:
                avg = float(pnl[same_hour].mean())
                if avg <= 0:
                    msg = (f"Your {n} closed {timeframe} paper trades entered around {now_dt.hour:02d}:00 average "
                           f"₹{avg:,.2f} per trade (net of costs). This time slot has not paid.")
                    out["warnings"].append(msg)
                    out["block"] = out["block"] or (msg + " Blocked by the timing guard.")
    except Exception as exc:
        log_app_error("timing_guard", exc)
    return out


def calculate_win_chance(backtest_win_rate, backtest_trade_count=0, backtest_is_comparable=False):
    """Return only a measured same-strategy historical rate; never a heuristic probability."""
    try:
        count = int(backtest_trade_count or 0)
        rate = float(backtest_win_rate)
        if not backtest_is_comparable or count < 30 or not np.isfinite(rate):
            return None
        return round(float(np.clip(rate, 0.0, 100.0)), 1)
    except Exception:
        return None


def analyze_signal(
    df,
    htf_bias=None,
    timeframe_label="1d",
    backtest_win_rate=0.0,
    mtf_bull_count=0,
    mtf_bear_count=0,
    mtf_available_count=0,
    option_metrics=None,
    news_info=None,
    backtest_trade_count=0,
    backtest_is_comparable=False,
    use_institutional=True,
    benchmark_df=None,
    signal_weights=None,
    macro_info=None,
    macro_hard_block=False,
    smart_money_info=None,
    option_flow_info=None,
):
    """Explainable multi-factor signal engine.

    Scores are directional evidence, not probabilities. MTF/volume/option data
    are treated as unavailable rather than bearish when providers do not return them.
    """
    empty = df is None or not isinstance(df, pd.DataFrame) or len(df) < 2
    if empty:
        return {
            "close_price": 0.0, "ema20": 0.0, "ema50": 0.0, "ema200": 0.0,
            "vwap": None, "rsi": 50.0, "macd": 0.0, "macd_signal": 0.0,
            "macd_hist": 0.0, "candle_pattern": "N/A", "candle_pattern_bias": "Neutral",
            "candle_pattern_score": 0, "atr": 0.0, "stoch_k": 50.0, "stoch_d": 50.0,
            "adx": 0.0, "support": 0.0, "resistance": 0.0, "volume_spike": False,
            "breakout": False, "breakdown": False, "body_strength": 0.0, "sideways": False,
            "signal_text": "NO TRADE", "signal_type": "neutral", "strength": "Low",
            "confidence": None, "win_chance": None, "win_chance_sample_size": 0,
            "stop_loss": None, "partial_exit": None, "target1": None, "target2": None,
            "target3": None, "trailing_stop": None, "rr_ratio": None, "reasons": ["At least two valid candles are required"],
            "no_trade_reason": "At least two valid candles are required", "no_trade_reasons": ["At least two valid candles are required"],
            "bullish_score": 0, "bearish_score": 0, "directional_bias": "Neutral",
            "session_message": "N/A", "supertrend_direction": 0, "ha_bullish": False,
            "ha_bearish": False, "ha_trend_up": False, "ha_trend_down": False,
            "validation_score": 0, "strategy_grade": "D", "trade_quality_score": 0,
            "market_regime": "Unknown", "trending_market": False, "sideways_market": False,
            "high_volatility_market": False, "atr_pct": 0.0, "gap_up": False, "gap_down": False,
            "gap_pct": 0.0, "mtf_bull_ok": False, "mtf_bear_ok": False, "no_trade_zone": False,
            "oi_bias": "N/A", "pcr": None, "long_unwinding": False, "short_covering": False,
            "news_message": "No analysis available", "trade_allowed": False,
            "setup_confidence_label": "Unavailable", "volume_data_available": False,
            "mtf_available_count": 0, "directional_edge": 0, "ema200_available": False,
        }

    latest = df.iloc[-1]
    prev = df.iloc[-2]

    def num(row, key, default=0.0):
        try:
            value = float(row.get(key, default))
            return value if np.isfinite(value) else float(default)
        except Exception:
            return float(default)

    close_price = num(latest, "Close")
    ema20 = num(latest, "EMA20", close_price)
    ema50 = num(latest, "EMA50", close_price)
    ema200 = num(latest, "EMA200", close_price)
    # EMA200 is not treated as a confirmed long-term trend until 200 real bars exist.
    ema200_available = len(df) >= 200 and pd.notna(latest.get("EMA200", np.nan)) and np.isfinite(ema200)
    prev_ema20 = num(prev, "EMA20", ema20)
    prev_ema50 = num(prev, "EMA50", ema50)
    vwap_value = num(latest, "VWAP", close_price)
    rsi = num(latest, "RSI", 50.0)
    prev_rsi = num(prev, "RSI", 50.0)
    macd = num(latest, "MACD", 0.0)
    macd_signal = num(latest, "SignalLine", 0.0)
    macd_hist = num(latest, "MACD_Hist", macd - macd_signal)
    prev_macd_hist = num(prev, "MACD_Hist", macd_hist)
    atr = max(0.0, num(latest, "ATR", 0.0))
    stoch_k = num(latest, "StochK", 50.0)
    stoch_d = num(latest, "StochD", 50.0)
    adx = max(0.0, num(latest, "ADX", 0.0))
    plus_di = num(latest, "PlusDI", 0.0)
    minus_di = num(latest, "MinusDI", 0.0)
    supertrend_dir = int(num(latest, "SuperTrendDirection", 0))
    volume_spike = bool(latest.get("Volume_Spike", False)) if pd.notna(latest.get("Volume_Spike", False)) else False
    breakout = bool(latest.get("Breakout", False)) if pd.notna(latest.get("Breakout", False)) else False
    breakdown = bool(latest.get("Breakdown", False)) if pd.notna(latest.get("Breakdown", False)) else False
    retest_bull = bool(latest.get("RetestBull", False)) if pd.notna(latest.get("RetestBull", False)) else False
    retest_bear = bool(latest.get("RetestBear", False)) if pd.notna(latest.get("RetestBear", False)) else False
    body_strength = max(0.0, min(1.0, num(latest, "BodyStrength", 0.0)))

    recent_volume = pd.to_numeric(df.get("Volume", pd.Series(0, index=df.index)).tail(20), errors="coerce").fillna(0)
    volume_data_available = bool((recent_volume > 0).sum() >= max(5, int(len(recent_volume) * 0.6)))

    ha_df = convert_to_heikin_ashi(df.tail(10))
    ha_latest = ha_df.iloc[-1]
    ha_prev = ha_df.iloc[-2]
    ha_bullish = bool(ha_latest["HA_Close"] > ha_latest["HA_Open"])
    ha_bearish = bool(ha_latest["HA_Close"] < ha_latest["HA_Open"])
    ha_trend_up = ha_bullish and bool(ha_prev["HA_Close"] > ha_prev["HA_Open"])
    ha_trend_down = ha_bearish and bool(ha_prev["HA_Close"] < ha_prev["HA_Open"])

    # Use completed prior bars for S/R so the current candle cannot define its own level.
    prior_window = df.iloc[max(0, len(df) - 21):-1]
    resistance = float(pd.to_numeric(prior_window["High"], errors="coerce").max()) if not prior_window.empty else close_price
    support = float(pd.to_numeric(prior_window["Low"], errors="coerce").min()) if not prior_window.empty else close_price
    if not np.isfinite(resistance):
        resistance = close_price
    if not np.isfinite(support):
        support = close_price
    distance_to_resistance = ((resistance - close_price) / close_price) * 100 if close_price > 0 else 0.0
    distance_to_support = ((close_price - support) / close_price) * 100 if close_price > 0 else 0.0

    bullish = 0.0
    bearish = 0.0
    reasons = []
    _w = dict(SIGNAL_WEIGHTS)
    if isinstance(signal_weights, dict):
        _w.update({k: float(v) for k, v in signal_weights.items() if k in _w})
    score_audit = []
    _mark_state = {"b": 0.0, "r": 0.0}

    def _mark(group, label, bull, bear, available=True, reason=""):
        """Close a scoring segment: apply the configurable group weight to the points
        added since the previous mark and record exactly what was added."""
        raw_b = bull - _mark_state["b"]
        raw_r = bear - _mark_state["r"]
        w = _w.get(group, 1.0)
        fin_b, fin_r = raw_b * w, raw_r * w
        new_b, new_r = _mark_state["b"] + fin_b, _mark_state["r"] + fin_r
        _mark_state["b"], _mark_state["r"] = new_b, new_r
        score_audit.append({"Indicator": label, "Group": group, "Weight": w,
                            "Bullish": round(fin_b, 2), "Bearish": round(fin_r, 2),
                            "Net": round(fin_b - fin_r, 2),
                            "Data available": "Yes" if available else "No",
                            "Status": ("Bullish" if fin_b > fin_r else "Bearish" if fin_r > fin_b else "Neutral"),
                            "Reason": reason})
        return new_b, new_r

    # Trend structure: intentionally separate, modest weights to limit correlated double-counting.
    if ema20 > ema50:
        bullish += 2; reasons.append("EMA20 above EMA50 (+2 bullish)")
    elif ema20 < ema50:
        bearish += 2; reasons.append("EMA20 below EMA50 (+2 bearish)")
    if close_price > ema20:
        bullish += 1; reasons.append("Price above EMA20 (+1 bullish)")
    elif close_price < ema20:
        bearish += 1; reasons.append("Price below EMA20 (+1 bearish)")
    if ema200_available:
        if close_price > ema200:
            bullish += 2; reasons.append("Price above mature EMA200 (+2 bullish)")
        elif close_price < ema200:
            bearish += 2; reasons.append("Price below mature EMA200 (+2 bearish)")
    else:
        reasons.append(f"EMA200 not mature ({len(df)}/200 bars); excluded from score and trend votes")
    if close_price > vwap_value:
        bullish += 1; reasons.append("Price above VWAP (+1 bullish)")
    elif close_price < vwap_value:
        bearish += 1; reasons.append("Price below VWAP (+1 bearish)")
    if supertrend_dir == 1:
        bullish += 2; reasons.append("SuperTrend bullish (+2)")
    elif supertrend_dir == -1:
        bearish += 2; reasons.append("SuperTrend bearish (+2)")

    bullish, bearish = _mark("trend", "Trend structure (EMA20/50/200, VWAP, SuperTrend)", bullish, bearish,
                              True, "EMA200 included only when mature" if ema200_available else "EMA200 immature; excluded")
    # Momentum: RSI zones avoid the old 55/45 cliff; MACD is a separate confirmation.
    if rsi >= 55:
        bullish += 2; reasons.append("RSI bullish zone (+2)")
    elif rsi >= 51:
        bullish += 1; reasons.append("RSI mildly bullish (+1)")
    elif rsi <= 45:
        bearish += 2; reasons.append("RSI bearish zone (+2)")
    elif rsi <= 49:
        bearish += 1; reasons.append("RSI mildly bearish (+1)")
    if rsi > prev_rsi + 0.25:
        bullish += 1; reasons.append("RSI rising (+1)")
    elif rsi < prev_rsi - 0.25:
        bearish += 1; reasons.append("RSI falling (+1)")
    if macd > macd_signal:
        bullish += 2; reasons.append("MACD above signal (+2)")
    elif macd < macd_signal:
        bearish += 2; reasons.append("MACD below signal (+2)")
    if macd_hist > prev_macd_hist:
        bullish += 1; reasons.append("MACD histogram improving (+1)")
    elif macd_hist < prev_macd_hist:
        bearish += 1; reasons.append("MACD histogram weakening (+1)")
    if ema20 > prev_ema20:
        bullish += 1; reasons.append("EMA20 slope rising (+1)")
    elif ema20 < prev_ema20:
        bearish += 1; reasons.append("EMA20 slope falling (+1)")
    if adx >= 18:
        if plus_di > minus_di:
            bullish += 2; reasons.append("Directional index +DI dominant (+2)")
        elif minus_di > plus_di:
            bearish += 2; reasons.append("Directional index -DI dominant (+2)")
    else:
        reasons.append("ADX below 18: trend-strength confirmation is weak")
    if stoch_k > stoch_d and stoch_k < 80:
        bullish += 1; reasons.append("Stochastic bullish crossover (+1)")
    elif stoch_k < stoch_d and stoch_k > 20:
        bearish += 1; reasons.append("Stochastic bearish crossover (+1)")

    bullish, bearish = _mark("momentum", "Momentum (RSI, MACD, ADX/DI, Stochastic, EMA slope)", bullish, bearish,
                              True, f"ADX {adx:.1f}")
    # Price-action confirmation. Patterns are capped and do not override trend/momentum.
    candle_pattern = str(latest.get("CandlePattern", "No clear pattern"))
    candle_bias = str(latest.get("CandlePatternBias", "Neutral"))
    try:
        candle_pattern_score = int(num(latest, "CandlePatternScore", 0))
    except Exception:
        candle_pattern_score = 0
    if candle_pattern_score > 0:
        pattern_weight = min(abs(candle_pattern_score), 3)
    
        bullish += pattern_weight
        reasons.append(
            f"Bullish candle pattern: {candle_pattern} (+{pattern_weight})"
        )
    
    elif candle_pattern_score < 0:
        pattern_weight = min(abs(candle_pattern_score), 3)
    
        bearish += pattern_weight
        reasons.append(
            f"Bearish candle pattern: {candle_pattern} (+{pattern_weight})"
        )
    if ha_trend_up:
        bullish += 1; reasons.append("Two-candle Heikin-Ashi bullish trend (+1)")
    elif ha_trend_down:
        bearish += 1; reasons.append("Two-candle Heikin-Ashi bearish trend (+1)")
    if breakout or retest_bull:
        bullish += 2; reasons.append("Bullish breakout/retest (+2)")
    if breakdown or retest_bear:
        bearish += 2; reasons.append("Bearish breakdown/retest (+2)")
    if volume_data_available and volume_spike:
        if close_price >= num(latest, "Open", close_price):
            bullish += 1; reasons.append("Above-average volume on up candle (+1)")
        else:
            bearish += 1; reasons.append("Above-average volume on down candle (+1)")
    elif not volume_data_available:
        reasons.append("Volume unavailable/non-representative for this instrument; volume is not used as a veto")

    # Optional trendline evidence (Settings -> Trendlines, default OFF): confirmed lines only, capped at 0.75 points per side.
    _tl_note = ""
    try:
        if tlines is not None and st.session_state.get("tl_score_on", False):      # nothing is computed here while the switch is OFF
            _tl_res = tlines.detect_trendlines(df, lookback=int(st.session_state.get("tl_lookback", 120)), pivot=int(st.session_state.get("tl_pivot", 4)))
            _tl_note = "; ".join(tlines.describe(_tl_res)[:2])
            _tb, _tr, _tw = tlines.trendline_evidence(_tl_res)
            bullish += _tb
            bearish += _tr
            reasons.extend(["Trendline: " + x for x in _tw])
    except Exception as _tl_err:
        log_app_error("trendline_score", _tl_err)
    # Advanced context (shadow mode): shown in the analysis, scoring only if Settings switch is ON (default OFF).
    _af_note = ""
    try:
        if afe is not None and st.session_state.get("af_score_on", False) and len(df) >= 30:   # nothing computed while the switch is OFF (keeps scanner/reruns fast)
            _af_df = afe.add_advanced(df)
            _af_note = "; ".join(afe.summarize(_af_df)[:4])
            if True:
                _afs = afe.score_adjust(_af_df, "BUY", True)
                if _afs > 0: bullish += _afs; reasons.append(f"Advanced context (+{_afs:.1f} bullish)")
                elif _afs < 0: bearish += -_afs; reasons.append(f"Advanced context (+{-_afs:.1f} bearish)")
    except Exception as _af_err:
        log_app_error("advanced_features", _af_err)
    bullish, bearish = _mark("price_action", "Price action (candlestick patterns, Heikin-Ashi, breakout/retest, volume)", bullish, bearish,
                              True, f"pattern: {candle_pattern}" + ("" if volume_data_available else "; volume unavailable"))
    # Higher timeframe and MTF are confirmations, not duplicated fake counts.
    mtf_available_count = max(0, int(mtf_available_count or 0))
    mtf_bull_count = max(0, int(mtf_bull_count or 0))
    mtf_bear_count = max(0, int(mtf_bear_count or 0))
    if htf_bias == "bullish":
        bullish += 2; reasons.append("Higher timeframe EMA trend bullish (+2)")
    elif htf_bias == "bearish":
        bearish += 2; reasons.append("Higher timeframe EMA trend bearish (+2)")
    if mtf_available_count > 0:
        if mtf_bull_count > mtf_bear_count:
            bullish += min(2, mtf_bull_count - mtf_bear_count); reasons.append(f"MTF majority bullish ({mtf_bull_count}/{mtf_available_count})")
        elif mtf_bear_count > mtf_bull_count:
            bearish += min(2, mtf_bear_count - mtf_bull_count); reasons.append(f"MTF majority bearish ({mtf_bear_count}/{mtf_available_count})")
        else:
            reasons.append("MTF alignment is mixed")
    else:
        reasons.append("MTF feed unavailable; no directional points or penalty applied")

    bullish, bearish = _mark("mtf", "Higher timeframe + multi-timeframe alignment", bullish, bearish,
                              mtf_available_count > 0 or htf_bias is not None,
                              f"MTF {mtf_bull_count}B/{mtf_bear_count}S of {mtf_available_count}; HTF {htf_bias}")
    option_metrics = option_metrics if isinstance(option_metrics, dict) else {}
    pcr = option_metrics.get("pcr")
    try:
        pcr = float(pcr) if pcr is not None and np.isfinite(float(pcr)) and float(pcr) > 0 else None
    except Exception:
        pcr = None
    oi_bias = str(option_metrics.get("oi_bias", "N/A"))
    long_unwinding = bool(option_metrics.get("long_unwinding", False))
    short_covering = bool(option_metrics.get("short_covering", False))
    if pcr is not None:
        if pcr >= 1.20:
            bullish += 1; reasons.append(f"PCR supportive of bullish bias ({pcr:.2f}; +1)")
        elif pcr <= 0.80:
            bearish += 1; reasons.append(f"PCR supportive of bearish bias ({pcr:.2f}; +1)")
        else:
            reasons.append(f"PCR neutral band ({pcr:.2f})")
    else:
        reasons.append("PCR unavailable; excluded from scoring")
    # Avoid double-counting OI bias where it is derived from the same total CE/PE OI as PCR.
    bullish, bearish = _mark("options", "Options PCR", bullish, bearish, pcr is not None,
                              f"PCR {pcr:.2f}" if pcr is not None else "Option-chain unavailable; contributes 0")

    try:
        _sb_on = msb is not None and bool(st.session_state.get("sb_on", True))
        _foi_on = foi is not None and bool(st.session_state.get("foi_on", True))
    except Exception:
        _sb_on, _foi_on = msb is not None, foi is not None
    try:
        _chase_on = tpl is not None and bool(st.session_state.get("chase_guard_on", False))
        _chase_thr = float(st.session_state.get("chase_atr", 2.0))
    except Exception:
        _chase_on, _chase_thr = False, 2.0
    # ================= INSTITUTIONAL ANALYSIS (part of the real score) =================
    institutional_score = 0.0
    inst_components = []
    liquidity_block_buy = liquidity_block_sell = False
    inst_status = "disabled"
    _fvp_used = False
    # Same 250-bar window in live use and backtests keeps structure/volume-profile parity.
    if use_institutional and max(bullish, bearish) >= 4:
        try:
            _inst_diag = inst.collect_institutional_diagnostics(df.tail(250), benchmark_df=benchmark_df) or {}
            # Optional (Settings, default OFF): an index has no volume, so build the Volume Profile from the futures volume instead.
            if foi is not None and st.session_state.get("fvp_on", False) and _inst_diag.get("available") \
                    and not (_inst_diag.get("volume_profile") or {}).get("available") and "FutVolume" in df.columns:
                _fvp = foi.futures_volume_profile(df.tail(250), inst.calculate_volume_profile)
                if _fvp and _fvp.get("available"):
                    _inst_diag["volume_profile"] = _fvp
                    _fvp_used = True
            inst_components, institutional_score, liquidity_block_buy, liquidity_block_sell = \
                inst.institutional_score_components(_inst_diag, cap=inst.INSTITUTIONAL_SCORE_CAP)
            inst_status = "ok" if inst_components else "unavailable"
            if _fvp_used:
                for _c in inst_components:
                    if _c.get("name") == "Volume Profile":
                        _c["reason"] = str(_c.get("reason", "")) + " (futures volume)"
            if _sb_on and inst_components:
                # The dated BOS/CHOCH engine below owns the break credit; keep only the plain trend part here (no double counting).
                inst_components = msb.dedupe_institutional(inst_components, inst.INSTITUTIONAL_WEIGHTS.get("market_structure", 0.6))
                institutional_score = float(max(-inst.INSTITUTIONAL_SCORE_CAP, min(inst.INSTITUTIONAL_SCORE_CAP, sum(c["net"] for c in inst_components))))
        except Exception as _inst_err:
            log_app_error("institutional_score", _inst_err)
            inst_status = f"error: {type(_inst_err).__name__}"
        for _c in inst_components:
            _b, _r = _c["bullish"], _c["bearish"]
            bullish += _b
            bearish += _r
            if _b or _r:
                reasons.append(f"Institutional {_c['name']}: {_c['reason']} ({'+%.1f bullish' % _b if _b else '+%.1f bearish' % _r})")
        # keep the capped net consistent with the amounts actually added
        _added_net = sum(_c["net"] for _c in inst_components)
        _overflow = _added_net - institutional_score
        if abs(_overflow) > 1e-9:
            if _overflow > 0:
                bullish -= _overflow
            else:
                bearish -= abs(_overflow)
        bullish, bearish = _mark("institutional", "Institutional (structure, liquidity, OB, FVG, volume profile, premium/discount, RS)",
                                  bullish, bearish, inst_status == "ok",
                                  f"net {institutional_score:+.1f}; RS benchmark {'available' if benchmark_df is not None else 'unavailable'}")
        if liquidity_block_buy:
            reasons.append("Liquidity sweep above recent highs: BUY entries blocked")
        if liquidity_block_sell:
            reasons.append("Liquidity sweep below recent lows: SELL entries blocked")
    elif use_institutional:
        reasons.append("Institutional analysis skipped (directional evidence below 4 points)")
        bullish, bearish = _mark("institutional", "Institutional", bullish, bearish, False, "Skipped: low pre-score")

    # ================= STRUCTURE BREAK: BOS +2.0 / CHOCH +2.5 (confirmed swings only, last 5 candles) =================
    sb_info = {"available": False, "active": False, "kind": None, "direction": None, "level": None, "bars_ago": None, "time": None,
               "points": 0.0, "bullish": 0.0, "bearish": 0.0, "reason": "Structure-break engine is OFF"}
    if _sb_on:
        try:
            sb_info = msb.current_break(df.tail(250))
        except Exception as _sb_err:
            log_app_error("structure_break", _sb_err)
        if sb_info.get("active"):
            bullish += sb_info["bullish"]
            bearish += sb_info["bearish"]
            reasons.append(f"{sb_info['reason']} (+{sb_info['points']:.1f} {'bullish' if sb_info['bullish'] else 'bearish'})")
        bullish, bearish = _mark("structure_break", "Structure break (BOS / CHOCH, confirmed swings, last 5 candles)", bullish, bearish,
                                  bool(sb_info.get("available")), sb_info.get("reason", ""))

    # ================= FUTURES OPEN INTEREST (Upstox): buildup / covering / unwinding =================
    foi_info = {"available": False, "state": "Unavailable", "bullish": 0.0, "bearish": 0.0, "block_buy_breakout": False,
                "block_sell_breakdown": False, "reason": "Futures OI is OFF"}
    if _foi_on:
        try:
            foi_info = foi.analyze_df(df.tail(120), window=int(st.session_state.get("foi_window", 5)))
        except Exception as _foi_err:
            log_app_error("futures_oi", _foi_err)
        if foi_info.get("available") and (foi_info["bullish"] or foi_info["bearish"]):
            bullish += foi_info["bullish"]
            bearish += foi_info["bearish"]
            reasons.append(f"Futures OI {foi_info['reason']} (+{max(foi_info['bullish'], foi_info['bearish']):.1f} {'bullish' if foi_info['bullish'] else 'bearish'})")
        bullish, bearish = _mark("futures_oi", "Futures open interest (Upstox futures: buildup / covering / unwinding)", bullish, bearish,
                                  bool(foi_info.get("available")), foi_info.get("reason", ""))
    foi_block_buy = bool(foi_info.get("block_buy_breakout"))
    foi_block_sell = bool(foi_info.get("block_sell_breakdown"))

    # ================= MACRO / GEO-POLITICAL (USD-INR, crude, DXY, yields, VIX, global cues, headlines) =================
    macro_points = 0.0
    macro_block_buy = macro_block_sell = False
    if isinstance(macro_info, dict) and macro_info.get("available"):
        macro_points = float(macro_info.get("signal_points", 0.0) or 0.0)
        if macro_points > 0:
            bullish += macro_points
            reasons.append(f"Macro/geo-political backdrop {macro_info.get('label')} (+{macro_points:.1f} bullish)")
        elif macro_points < 0:
            bearish += -macro_points
            reasons.append(f"Macro/geo-political backdrop {macro_info.get('label')} (+{-macro_points:.1f} bearish)")
        else:
            reasons.append("Macro/geo-political backdrop neutral")
        if macro_hard_block:
            macro_block_buy = bool(macro_info.get("block_buy"))
            macro_block_sell = bool(macro_info.get("block_sell"))
        bullish, bearish = _mark("macro", "Macro / geo-political (USD-INR, crude, DXY, US yields, VIX, global cues, headlines)",
                                  bullish, bearish, True, str(macro_info.get("summary", "")))
    else:
        bullish, bearish = _mark("macro", "Macro / geo-political", bullish, bearish, False, "Macro data unavailable or disabled; contributes 0")

    # ================= SMART MONEY (FII / DII cash-market flows; live only, max +/-1 point) =================
    smart_points = 0.0
    if isinstance(smart_money_info, dict) and smart_money_info.get("available"):
        smart_points = float(smart_money_info.get("signal_points", 0.0) or 0.0)
        if smart_points > 0:
            bullish += smart_points
            reasons.append(f"Smart money {smart_money_info.get('label')} (+{smart_points:.2f} bullish)")
        elif smart_points < 0:
            bearish += -smart_points
            reasons.append(f"Smart money {smart_money_info.get('label')} (+{-smart_points:.2f} bearish)")
        else:
            reasons.append("Smart money (FII/DII) neutral")
        bullish, bearish = _mark("smart_money", "Smart Money (FII / DII cash flows)",
                                  bullish, bearish, True, str(smart_money_info.get("summary", "")))
    else:
        bullish, bearish = _mark("smart_money", "Smart Money (FII / DII cash flows)", bullish, bearish, False,
                                  "FII/DII data unavailable or disabled; contributes 0")

    # ================= OPTION FLOW (day OI change + live Put/Call volume flow; live only, max +/-1 point) =================
    flow_points = 0.0
    if isinstance(option_flow_info, dict) and option_flow_info.get("available"):
        flow_points = float(option_flow_info.get("signal_points", 0.0) or 0.0)
        if flow_points > 0:
            bullish += flow_points
            reasons.append(f"Option flow {option_flow_info.get('label')} (+{flow_points:.2f} bullish)")
        elif flow_points < 0:
            bearish += -flow_points
            reasons.append(f"Option flow {option_flow_info.get('label')} (+{-flow_points:.2f} bearish)")
        else:
            reasons.append("Option flow neutral")
        bullish, bearish = _mark("option_flow", "Option flow (OI change + live Put/Call volume)",
                                  bullish, bearish, True, str(option_flow_info.get("summary", "")))
    else:
        bullish, bearish = _mark("option_flow", "Option flow (OI change + live Put/Call volume)", bullish, bearish, False,
                                  "Option-chain flow unavailable or disabled; contributes 0")

    regime = detect_market_regime(df)
    _news_message_for_regime = str((news_info or {}).get("message", ""))
    if (news_info or {}).get("status") == "ok" and "News risk detected" in _news_message_for_regime:
        regime["regime"] = "News Driven"
    gap_info = detect_gap_filter(df)
    session_info = session_filter(df, timeframe_label)
    news_info = news_info if isinstance(news_info, dict) else {"allow_trade": True, "message": "News filter unavailable", "events": []}
    if "allow_trade" not in news_info:
        news_info = {**news_info, "allow_trade": True}

    sideways = bool(regime.get("sideways", False))
    atr_pct = float(regime.get("atr_pct", 0.0))
    gap_allowed = bool(gap_info.get("allow_trade", True))
    session_allowed = bool(session_info.get("valid", True))
    news_allowed = bool(news_info.get("allow_trade", True))


    # Candidate direction requires both score advantage and price/trend structure.
    directional_edge = abs(bullish - bearish)
    directional_bias = "Bullish" if bullish > bearish else "Bearish" if bearish > bullish else "Neutral"
    is_buy_candidate = bullish >= 7 and bullish - bearish >= 3
    is_sell_candidate = bearish >= 7 and bearish - bullish >= 3

    trend_vote_count = 4 if ema200_available else 3
    buy_trend_votes = sum([close_price > ema20, ema20 > ema50, (close_price > ema200) if ema200_available else False, supertrend_dir == 1])
    sell_trend_votes = sum([close_price < ema20, ema20 < ema50, (close_price < ema200) if ema200_available else False, supertrend_dir == -1])
    buy_momentum_ok = (macd > macd_signal) or (rsi >= 52) or breakout or retest_bull
    sell_momentum_ok = (macd < macd_signal) or (rsi <= 48) or breakdown or retest_bear
    adx_ok = adx >= MANDATORY_ADX or breakout or breakdown or retest_bull or retest_bear

    # Prior-bar S/R and ATR-aware buffer: 0.5% was far too wide for NIFTY intraday.
    sr_buffer = max(0.20 * atr, close_price * 0.0005, 0.01)
    buy_near_resistance = (resistance >= close_price) and ((resistance - close_price) <= sr_buffer) and not breakout and not retest_bull
    sell_near_support = (support <= close_price) and ((close_price - support) <= sr_buffer) and not breakdown and not retest_bear
    candidate_no_trade_zone = bool((is_buy_candidate and buy_near_resistance) or (is_sell_candidate and sell_near_support))

    mtf_buy_conflict = mtf_available_count >= 2 and mtf_bear_count >= mtf_bull_count + 2
    mtf_sell_conflict = mtf_available_count >= 2 and mtf_bull_count >= mtf_bear_count + 2
    htf_buy_conflict = htf_bias == "bearish" and mtf_available_count >= 2 and mtf_bear_count > mtf_bull_count
    htf_sell_conflict = htf_bias == "bullish" and mtf_available_count >= 2 and mtf_bull_count > mtf_bear_count

    _mtf_relaxed = set()

    def _mtf_relax_ok(side):
        """Optional (Settings, default OFF): the lagging EMA alignment alone may not stop a trade when structure, SuperTrend and EMA200 all agree
        and no timeframe or higher timeframe points the other way. Never raises."""
        try:
            if not bool(st.session_state.get("mtf_relax_on", False)):
                return False
            want = "bear" if side == "SELL" else "bull"
            opposite_tf = mtf_bull_count if side == "SELL" else mtf_bear_count
            if opposite_tf > 0 or htf_bias == ("bullish" if side == "SELL" else "bearish"):
                return False
            if not (sb_info.get("active") and sb_info.get("direction") == want):
                return False
            if side == "SELL":
                return bool(supertrend_dir == -1 and ema200_available and close_price < ema200)
            return bool(supertrend_dir == 1 and ema200_available and close_price > ema200)
        except Exception:
            return False

    def blockers(side):
        out = []
        if side == "BUY":
            score_ok = is_buy_candidate
            votes = buy_trend_votes
            momentum_ok = buy_momentum_ok
            conflict = mtf_buy_conflict or htf_buy_conflict
            near_level = buy_near_resistance
        else:
            score_ok = is_sell_candidate
            votes = sell_trend_votes
            momentum_ok = sell_momentum_ok
            conflict = mtf_sell_conflict or htf_sell_conflict
            near_level = sell_near_support
        if not score_ok:
            out.append("Directional score is not sufficiently separated (need score >= 7 and edge >= 3)")
        if votes < 2:
            out.append(f"Trend structure incomplete ({votes}/{trend_vote_count} available confirmations; need at least 2)")
        if not momentum_ok:
            out.append("Momentum confirmation missing (MACD/RSI/breakout)")
        if not adx_ok:
            out.append(f"ADX {adx:.1f} below mandatory {MANDATORY_ADX}; no breakout/retest override")
        if conflict:
            out.append("Higher-timeframe/MTF direction conflicts with this setup")
        aligned = mtf_bull_count if side == "BUY" else mtf_bear_count
        if mtf_available_count >= MANDATORY_MTF_ALIGN_COUNT and aligned < MANDATORY_MTF_ALIGN_COUNT:
            if _mtf_relax_ok(side):
                _mtf_relaxed.add(side)   # allowed through; the reason is added to the explanation if this side is picked
            else:
                out.append(f"MTF alignment {aligned}/{mtf_available_count} below the mandatory {MANDATORY_MTF_ALIGN_COUNT}")
        if side == "BUY" and liquidity_block_buy:
            out.append("Liquidity sweep above recent highs (BUY trap risk)")
        if side == "SELL" and liquidity_block_sell:
            out.append("Liquidity sweep below recent lows (SELL trap risk)")
        if _chase_on and atr and atr > 0 and ema20 is not None and np.isfinite(ema20):
            _ext = ((close_price - ema20) if side == "BUY" else (ema20 - close_price)) / atr
            if _ext >= _chase_thr:
                out.append(f"Anti-chase guard: price is {_ext:.1f} ATR past EMA20 (limit {_chase_thr:.1f}). Wait for a pullback")
        if side == "BUY" and foi_block_buy and breakout:
            out.append("Short covering (futures OI falling while price rises): fresh breakout BUY not trusted")
        if side == "SELL" and foi_block_sell and breakdown:
            out.append("Long unwinding (futures OI falling while price drops): fresh breakdown SELL not trusted")
        if sideways and not (breakout or breakdown or retest_bull or retest_bear) and votes < 3:
            out.append("Sideways regime without a confirmed range breakout")
        if not session_allowed:
            out.append(session_info.get("message", "Session filter blocked entry"))
        if not gap_allowed:
            out.append(f"Large session gap filter blocked entry ({gap_info.get('gap_pct', 0):.2f}%)")
        if not news_allowed:
            out.append(news_info.get("message", "News risk filter blocked entry"))
        if side == "BUY" and macro_block_buy:
            out.append("Extreme bearish macro backdrop (rupee/crude/global risk-off) blocks BUY")
        if side == "SELL" and macro_block_sell:
            out.append("Extreme bullish macro backdrop blocks SELL")
        if near_level:
            out.append("Price is too close to the prior resistance/support level")
        return out

    buy_blockers = blockers("BUY")
    sell_blockers = blockers("SELL")
    buy_allowed = is_buy_candidate and not buy_blockers
    sell_allowed = is_sell_candidate and not sell_blockers

    signal_type = "neutral"
    signal_text = "NO TRADE"
    strength = "Low"
    stop_loss = target1 = target2 = target3 = partial_exit = trailing_stop = rr_ratio = None
    selected_blockers = []
    
    selected_side = None
    is_strong = False
    # Optional strict "STRONG" rule (Settings). It only applies when higher-timeframe information exists,
    # so the backtest (which has none) keeps its old behaviour and stays comparable.
    try:
        _strict_strong_on = bool(st.session_state.get("strict_strong_htf", False))
    except Exception:
        _strict_strong_on = False
    _htf_known = (htf_bias in ("bullish", "bearish")) or int(mtf_available_count or 0) > 0
    if buy_allowed and (not sell_allowed or bullish - bearish >= bearish - bullish):
        selected_side = "BUY"
    elif sell_allowed:
        selected_side = "SELL"
    if selected_side and selected_side in _mtf_relaxed:
        reasons.append(f"MTF alignment rule relaxed (Settings): {'Bearish' if selected_side == 'SELL' else 'Bullish'} structure break + SuperTrend + EMA200 agree and no timeframe disagrees")
    if selected_side:
        risk = max(atr, close_price * 0.001, 0.01)
        if selected_side == "BUY":
            signal_type = "buy"
            stop_loss = close_price - risk
            target1, target2, target3 = close_price + 2*risk, close_price + 3*risk, close_price + 4*risk
            trailing_stop = close_price - 0.75*risk
            strong = bullish >= 25 and (bullish - bearish) >= 6 and buy_trend_votes >= 3 and adx >= 20 and (htf_bias == "bullish" or mtf_bull_count > mtf_bear_count or breakout or volume_spike)
            if _strict_strong_on and _htf_known:
                # Strict mode: higher-timeframe agreement is mandatory, plus a breakout or volume confirmation.
                strong = bool(strong and (htf_bias == "bullish" or mtf_bull_count > mtf_bear_count) and (breakout or volume_spike))
            is_strong = bool(strong)
            signal_text = "STRONG BUY" if strong else "BUY"
            strength = "High" if strong else "Medium"
            selected_blockers = []
        else:
            signal_type = "sell"
            stop_loss = close_price + risk
            target1, target2, target3 = close_price - 2*risk, close_price - 3*risk, close_price - 4*risk
            trailing_stop = close_price + 0.75*risk
            strong = bearish >= 25 and (bearish - bullish) >= 6 and sell_trend_votes >= 3 and adx >= 20 and (htf_bias == "bearish" or mtf_bear_count > mtf_bull_count or breakdown or volume_spike)
            if _strict_strong_on and _htf_known:
                strong = bool(strong and (htf_bias == "bearish" or mtf_bear_count > mtf_bull_count) and (breakdown or volume_spike))
            is_strong = bool(strong)
            signal_text = "STRONG SELL" if strong else "SELL"
            strength = "High" if strong else "Medium"
        partial_exit = target1
        rr_ratio = round(abs(target1 - close_price) / abs(close_price - stop_loss), 2) if stop_loss != close_price else None
    else:
        if is_buy_candidate and (not is_sell_candidate or bullish - bearish >= bearish - bullish):
            selected_blockers = buy_blockers
        elif is_sell_candidate:
            selected_blockers = sell_blockers
        else:
            selected_blockers = ["Bullish and bearish evidence is mixed; no directional edge"]
        if not selected_blockers:
            selected_blockers = ["No valid entry setup after confirmation checks"]

    # Setup confidence is a structural score, not a probability of winning.
    if signal_type in ("buy", "sell"):
        selected_score = bullish if signal_type == "buy" else bearish
        selected_votes = buy_trend_votes if signal_type == "buy" else sell_trend_votes
        mtf_aligned = (mtf_bull_count > mtf_bear_count) if signal_type == "buy" else (mtf_bear_count > mtf_bull_count)
        confidence = int(min(92, 52 + min(18, directional_edge * 1.5) + selected_votes * 3 + (4 if mtf_aligned else 0) + (3 if htf_bias == ("bullish" if signal_type == "buy" else "bearish") else 0)))
        setup_confidence_label = "Structural setup score; not a probability"
    else:
        confidence = None
        setup_confidence_label = "No approved setup"

    # A measured historical win rate is shown only for 30+ completed trades from this exact engine.
    win_chance = calculate_win_chance(backtest_win_rate, backtest_trade_count, backtest_is_comparable)
    validation_score = 0
    chosen_score = bullish if directional_bias == "Bullish" else bearish if directional_bias == "Bearish" else 0
    chosen_votes = buy_trend_votes if directional_bias == "Bullish" else sell_trend_votes if directional_bias == "Bearish" else 0
    validation_score += min(25, int(chosen_score * 1.5))
    validation_score += min(20, chosen_votes * 5)
    validation_score += 15 if ((macd > macd_signal and directional_bias == "Bullish") or (macd < macd_signal and directional_bias == "Bearish")) else 0
    validation_score += 10 if adx >= 18 else 0
    validation_score += 10 if session_allowed and gap_allowed and news_allowed else 0
    mtf_supports_bias = ((directional_bias == "Bullish" and mtf_bull_count > mtf_bear_count) or (directional_bias == "Bearish" and mtf_bear_count > mtf_bull_count))
    validation_score += 10 if (mtf_available_count >= 2 and mtf_supports_bias) else 0
    validation_score += 5 if volume_data_available and volume_spike else 0
    validation_score += 5 if atr > 0 else 0
    validation_score = int(max(0, min(100, validation_score)))
    strategy_grade = classify_strategy_grade(validation_score) if signal_type != "neutral" else "NO SETUP"
    # =====================================================
    # HARD VALIDATION FILTER
    # =====================================================
    
    if signal_type != "neutral" and validation_score < 60:
        signal_text = "NO TRADE"
        signal_type = "neutral"
        strategy_grade = "FAILED VALIDATION"
        selected_blockers.append(
            f"Validation Score Too Low ({validation_score}/100)"
        )
    trade_quality_score = int(round(0.65 * validation_score + 0.35 * (confidence or 0))) if signal_type != "neutral" else 0
    # =====================================================
    # TRADE QUALITY FILTER
    # =====================================================
    
    if signal_type != "neutral" and trade_quality_score < 70:
        signal_text = "NO TRADE"
        signal_type = "neutral"
        selected_blockers.append(
            f"Trade Quality Too Low ({trade_quality_score}/100)"
        )
    # Mandatory settings applied consistently after scoring.
    if signal_type != "neutral" and STRICT_TRADE_ONLY_STRONG and not is_strong:
        signal_text, signal_type = "NO TRADE", "neutral"
        selected_blockers.append("STRICT_TRADE_ONLY_STRONG is on and this setup is not STRONG")
    if signal_type != "neutral" and (rr_ratio is None or rr_ratio < MIN_RR_REQUIRED):
        signal_text, signal_type = "NO TRADE", "neutral"
        selected_blockers.append(f"Risk/reward {rr_ratio} below MIN_RR_REQUIRED {MIN_RR_REQUIRED}")
    if signal_type == "neutral":
        # A rejected setup must not leave stale levels behind.
        stop_loss = target1 = target2 = target3 = partial_exit = trailing_stop = rr_ratio = None
        strength = "Low"
        confidence = None
        trade_quality_score = 0
    no_trade_zone = candidate_no_trade_zone
    no_trade_reason = "; ".join(selected_blockers) if selected_blockers else None
    reasons.extend(selected_blockers if signal_type == "neutral" else [f"Entry approved: {signal_text}"])
    net_score = round(bullish - bearish, 1)
    return {
        "close_price": close_price, "ema20": ema20, "ema50": ema50, "ema200": ema200,
        "vwap": vwap_value, "rsi": rsi, "macd": macd, "macd_signal": macd_signal,
        "macd_hist": macd_hist, "candle_pattern": candle_pattern, "candle_pattern_bias": candle_bias,
        "candle_pattern_score": candle_pattern_score, "atr": atr, "stoch_k": stoch_k, "stoch_d": stoch_d,
        "adx": adx, "support": support, "resistance": resistance, "volume_spike": volume_spike,
        "breakout": breakout, "breakdown": breakdown, "body_strength": body_strength,
        "sideways": sideways, "signal_text": signal_text, "signal_type": signal_type,
        "strength": strength, "confidence": confidence, "win_chance": win_chance,
        "win_chance_sample_size": int(backtest_trade_count or 0) if win_chance is not None else 0,
        "setup_confidence_label": setup_confidence_label,
        "stop_loss": stop_loss, "partial_exit": partial_exit, "target1": target1,
        "target2": target2, "target3": target3, "trailing_stop": trailing_stop,
        "rr_ratio": rr_ratio, "reasons": reasons, "no_trade_reason": no_trade_reason,
        "no_trade_reasons": selected_blockers, "bullish_score": round(bullish, 1),
        "bearish_score": round(bearish, 1),"institutional_score": round(institutional_score, 1), "directional_bias": directional_bias,
        "net_score": net_score, "score_audit": score_audit, "structure_break": sb_info, "futures_oi": foi_info, "futures_volume_profile_used": bool(_fvp_used), "institutional_components": inst_components,
        "institutional_status": inst_status, "macro_points": round(macro_points, 2),
        "macro_label": (macro_info or {}).get("label", "N/A") if isinstance(macro_info, dict) else "N/A",
        "macro_summary": (macro_info or {}).get("summary", "") if isinstance(macro_info, dict) else "",
        "smart_money_points": round(smart_points, 2),
        "smart_money_label": (smart_money_info or {}).get("label", "N/A") if isinstance(smart_money_info, dict) else "N/A",
        "smart_money_summary": (smart_money_info or {}).get("summary", "") if isinstance(smart_money_info, dict) else "",
        "option_flow_points": round(flow_points, 2),
        "option_flow_label": (option_flow_info or {}).get("label", "N/A") if isinstance(option_flow_info, dict) else "N/A",
        "option_flow_summary": (option_flow_info or {}).get("summary", "") if isinstance(option_flow_info, dict) else "",
        "liquidity_block_buy": liquidity_block_buy,
        "liquidity_block_sell": liquidity_block_sell, "signal_weights": _w,
        "liquidity_block_entry": bool(liquidity_block_buy or liquidity_block_sell),
        "institutional_participation_audit": {c["name"]: {"status": "ACTIVE" if c["available"] else "UNAVAILABLE / NEUTRAL", "score": round(c["net"], 2), "reason": c["reason"]} for c in inst_components},
        "directional_edge": round(directional_edge, 1), "session_message": session_info["message"],
        "supertrend_direction": supertrend_dir, "ha_bullish": ha_bullish, "ha_bearish": ha_bearish,
        "ha_trend_up": ha_trend_up, "ha_trend_down": ha_trend_down,
        "validation_score": validation_score, "strategy_grade": strategy_grade,
        "trade_quality_score": trade_quality_score, "market_regime": regime["regime"],
        "trending_market": regime["trending"], "sideways_market": regime["sideways"],
        "high_volatility_market": regime["high_volatility"], "atr_pct": regime["atr_pct"],
        "gap_up": gap_info["gap_up"], "gap_down": gap_info["gap_down"], "gap_pct": gap_info["gap_pct"],
        "mtf_bull_ok": mtf_available_count >= 2 and mtf_bull_count > mtf_bear_count,
        "mtf_bear_ok": mtf_available_count >= 2 and mtf_bear_count > mtf_bull_count,
        "no_trade_zone": no_trade_zone, "oi_bias": oi_bias, "pcr": pcr,
        "long_unwinding": long_unwinding, "short_covering": short_covering,
        "news_message": news_info.get("message", ""), "trade_allowed": signal_type in ("buy", "sell"),
        "volume_data_available": volume_data_available, "mtf_available_count": mtf_available_count,
        "ema200_available": ema200_available, "trend_vote_count": trend_vote_count,
        "buy_trend_votes": int(buy_trend_votes), "sell_trend_votes": int(sell_trend_votes),
        "trendline_note": _tl_note,
        "advanced_note": _af_note,
    }


# =========================================================
# LOSS INTELLIGENCE / SIMILAR SETUPS / SIGNAL ENGINE V2
# =========================================================
LOSS_FEATURE_COLUMNS = [
    "EMA9", "EMA21", "EMA20", "EMA50", "EMA200", "RSI", "MACD", "ADX",
    "ATR", "VWAP", "Volume", "RelativeVolume", "VolumeDelta", "TrendSlope",
    "SupportDistancePct", "ResistanceDistancePct", "DistanceEMA20Pct",
    "DistanceEMA50Pct", "DistanceVWAPPct", "RiskRewardRatio"
]


def _safe_num(value, default=np.nan):
    try:
        value = float(value)
        return value if np.isfinite(value) else default
    except Exception:
        return default


def build_trade_feature_snapshot(df, analysis, mtf_bull_count=0, mtf_bear_count=0, mtf_available_count=0):
    """Capture a point-in-time feature snapshot; missing values stay NaN, never fabricated."""
    row = df.iloc[-1] if isinstance(df, pd.DataFrame) and not df.empty else pd.Series(dtype=object)
    close = _safe_num(row.get("Close"))
    support = _safe_num(analysis.get("support"))
    resistance = _safe_num(analysis.get("resistance"))
    vwap = _safe_num(row.get("VWAP", analysis.get("vwap")))
    def pct_distance(level):
        return ((close - level) / close * 100.0) if np.isfinite(close) and close > 0 and np.isfinite(level) else np.nan
    if mtf_available_count <= 0:
        mtf_status = "Unavailable"
    elif mtf_bull_count > mtf_bear_count:
        mtf_status = "Bullish alignment"
    elif mtf_bear_count > mtf_bull_count:
        mtf_status = "Bearish alignment"
    else:
        mtf_status = "Mixed"
    snap = {
        "EMA9": _safe_num(row.get("EMA9")), "EMA21": _safe_num(row.get("EMA21")),
        "EMA20": _safe_num(row.get("EMA20", analysis.get("ema20"))),
        "EMA50": _safe_num(row.get("EMA50", analysis.get("ema50"))),
        "EMA200": _safe_num(row.get("EMA200", analysis.get("ema200"))),
        "RSI": _safe_num(row.get("RSI", analysis.get("rsi"))),
        "MACD": _safe_num(row.get("MACD", analysis.get("macd"))),
        "ADX": _safe_num(row.get("ADX", analysis.get("adx"))),
        "ATR": _safe_num(row.get("ATR", analysis.get("atr"))),
        "VWAP": vwap, "Volume": _safe_num(row.get("Volume")),
        "RelativeVolume": _safe_num(row.get("RelativeVolume")),
        "VolumeDelta": _safe_num(row.get("VolumeDelta")),
        "TrendSlope": _safe_num(row.get("TrendSlope")),
        "SupportDistancePct": pct_distance(support),
        "ResistanceDistancePct": pct_distance(resistance),
        "DistanceEMA20Pct": _safe_num(row.get("DistanceEMA20Pct")),
        "DistanceEMA50Pct": _safe_num(row.get("DistanceEMA50Pct")),
        "DistanceVWAPPct": _safe_num(row.get("DistanceVWAPPct")),
        "RiskRewardRatio": _safe_num(analysis.get("rr_ratio")),
        "MarketRegime": str(analysis.get("market_regime", "Unknown")),
        "MTFTrendStatus": mtf_status,
        "ConfidenceAtEntry": _safe_num(analysis.get("confidence")),
        "HistoricalWinRateAtEntry": _safe_num(analysis.get("historical_win_rate")),
        "SimilarTradesAtEntry": int(analysis.get("similar_trades_found", 0) or 0),
        "SignalStage": str(analysis.get("signal_stage", "")),
        "Symbol": str(analysis.get("symbol", "") or ""),
        "Timeframe": str(analysis.get("timeframe", "") or ""),
    }
    return snap


def classify_trade_loss(snapshot, pnl, side="BUY", exit_price=None, entry_price=None):
    """Heuristic diagnosis for review; returns a probable cause, not a proven cause."""
    if _safe_num(pnl, 0.0) >= 0:
        return ""
    s = snapshot if isinstance(snapshot, dict) else {}
    rsi = _safe_num(s.get("RSI")); adx = _safe_num(s.get("ADX")); relvol = _safe_num(s.get("RelativeVolume"))
    rr = _safe_num(s.get("RiskRewardRatio")); regime = str(s.get("MarketRegime", "")).lower()
    mtf = str(s.get("MTFTrendStatus", "")).lower()
    slope = _safe_num(s.get("TrendSlope")); dist20 = _safe_num(s.get("DistanceEMA20Pct"))
    if "range" in regime or "sideways" in regime or (np.isfinite(adx) and adx < 18): return "Sideways Market / Weak Trend"
    if np.isfinite(relvol) and relvol < 0.8: return "Low Volume"
    if "conflict" in mtf or "mixed" in mtf: return "Multi-Timeframe Conflict"
    if np.isfinite(rr) and rr < 1.5: return "Poor Risk Reward"
    if str(side).upper() == "BUY" and np.isfinite(rsi) and rsi > 75: return "Overbought Entry / Trend Exhaustion"
    if str(side).upper() == "SELL" and np.isfinite(rsi) and rsi < 25: return "Oversold Entry / Trend Exhaustion"
    if np.isfinite(slope) and ((str(side).upper() == "BUY" and slope < 0) or (str(side).upper() == "SELL" and slope > 0)):
        return "Trend Exhaustion / Late Entry"
    if np.isfinite(dist20) and abs(dist20) > 1.5: return "Late Entry"
    if "breakout" in regime or "breakdown" in regime: return "Fake Breakout / Volatility Trap"
    return "Unclassified Loss - Review News, Entry Timing and Execution"


def _similarity_score(current, historical, min_features=5):
    """Robust similarity using every captured numeric feature that is comparable.

    Price/volume scale features are compared relatively; oscillator, ratio and
    percentage-distance features use bounded absolute tolerances. Sparse rows
    are rejected instead of being treated as convincing matches.
    """
    if not isinstance(current, dict) or not isinstance(historical, dict):
        return 0.0
    # Absolute tolerances for dimensionless indicators and percentage distances.
    absolute_tolerances = {
        "RSI": 12.0, "ADX": 12.0, "RelativeVolume": 0.9,
        "RiskRewardRatio": 1.5, "TrendSlope": 0.15,
        "SupportDistancePct": 1.0, "ResistanceDistancePct": 1.0,
        "DistanceEMA20Pct": 0.8, "DistanceEMA50Pct": 1.2,
        "DistanceVWAPPct": 0.8,
    }
    # Relative tolerances avoid raw price/volume levels dominating the score.
    relative_tolerances = {
        "EMA9": 0.015, "EMA21": 0.015, "EMA20": 0.015,
        "EMA50": 0.02, "EMA200": 0.025, "VWAP": 0.015,
        "ATR": 0.35, "MACD": 0.50, "Volume": 0.75,
        "VolumeDelta": 1.0,
    }
    pairs = []
    for key in LOSS_FEATURE_COLUMNS:
        a, b = _safe_num(current.get(key)), _safe_num(historical.get(key))
        if not (np.isfinite(a) and np.isfinite(b)):
            continue
        if key in absolute_tolerances:
            distance = abs(a - b) / max(absolute_tolerances[key], 1e-9)
        else:
            scale = max(abs(a), abs(b), 1e-9)
            distance = (abs(a - b) / scale) / relative_tolerances.get(key, 0.25)
        pairs.append(max(0.0, 1.0 - min(distance, 1.0)))
    if len(pairs) < min_features:
        return 0.0
    score = float(np.mean(pairs))
    # Context features add only a small tie-breaker after numeric coverage passes.
    if current.get("MarketRegime") and historical.get("MarketRegime") and str(current.get("MarketRegime")).strip().lower() == str(historical.get("MarketRegime")).strip().lower():
        score = min(1.0, score + 0.025)
    if current.get("MTFTrendStatus") and historical.get("MTFTrendStatus") and str(current.get("MTFTrendStatus")).strip().lower() == str(historical.get("MTFTrendStatus")).strip().lower():
        score = min(1.0, score + 0.025)
    return score


def get_similar_trade_intelligence(snapshot, side, min_similarity=0.68, min_features=5):
    """Compare only closed trades with the same directional side and sufficient feature coverage."""
    empty = {"matches": pd.DataFrame(), "count": 0, "win_rate": None, "loss_rate": None,
             "avg_profit": None, "avg_loss": None, "expected_value": None,
             "loser_match_rate": None, "reason": "No sufficiently comparable closed trades found.",
             "min_features": min_features}
    side = str(side or "").strip().upper()
    if side not in ("BUY", "SELL"):
        empty["reason"] = "Neutral / NO TRADE signal: directional similarity matching skipped."
        return empty
    if not isinstance(snapshot, dict) or not snapshot:
        empty["reason"] = "Current feature snapshot is unavailable."
        return empty
    journal = load_journal()
    if journal.empty or not {"Status", "Result"}.issubset(journal.columns):
        empty["reason"] = "Journal is empty or lacks Status/Result fields."
        return empty
    closed = journal[journal["Status"].astype(str).str.upper().eq("CLOSED")].copy()
    if "Side" in closed.columns:
        closed = closed[closed["Side"].astype(str).str.upper().eq(side)]
    # When timeframe metadata exists on both sides, do not mix unlike timeframes.
    current_tf = str(snapshot.get("Timeframe", "") or "").strip().lower()
    if current_tf and "Timeframe" in closed.columns:
        hist_tf = closed["Timeframe"].astype(str).str.strip().str.lower()
        closed = closed[hist_tf.eq(current_tf) | hist_tf.eq("") | hist_tf.eq("nan")]
    if closed.empty:
        empty["reason"] = f"No closed {side} journal trades available for this timeframe."
        return empty
    scores = []
    for idx, row in closed.iterrows():
        hist = {k: row.get(k) for k in LOSS_FEATURE_COLUMNS + ["MarketRegime", "MTFTrendStatus"]}
        score = _similarity_score(snapshot, hist, min_features=min_features)
        if score >= min_similarity:
            scores.append((idx, score))
    if not scores:
        empty["reason"] = f"No {side} trades met {min_features}-feature coverage and {min_similarity:.0%} similarity."
        return empty
    matches = closed.loc[[x[0] for x in scores]].copy()
    matches["Similarity"] = [x[1] for x in scores]
    pnl = pd.to_numeric(matches.get("PnL", pd.Series(0, index=matches.index)), errors="coerce").fillna(0)
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    count = len(matches)
    result = {"matches": matches.sort_values("Similarity", ascending=False), "count": count,
              "win_rate": float((pnl > 0).mean() * 100), "loss_rate": float((pnl < 0).mean() * 100),
              "avg_profit": float(wins.mean()) if len(wins) else 0.0,
              "avg_loss": float(losses.mean()) if len(losses) else 0.0,
              "expected_value": float(pnl.mean()), "loser_match_rate": float((pnl < 0).mean() * 100),
              "reason": f"{count} closed {side} trades matched using at least {min_features} comparable features.",
              "min_features": min_features}
    return result


def apply_adaptive_signal_intelligence(df, analysis, symbol, timeframe, mtf_bull_count=0, mtf_bear_count=0, mtf_available_count=0):
    """Add similar-trade learning, conservative confidence adjustment and staged signal labels."""
    side = "BUY" if analysis.get("signal_type") == "buy" else "SELL" if analysis.get("signal_type") == "sell" else None
    analysis["symbol"] = symbol
    analysis["timeframe"] = timeframe
    snapshot = build_trade_feature_snapshot(df, analysis, mtf_bull_count, mtf_bear_count, mtf_available_count)
    intelligence = get_similar_trade_intelligence(snapshot, side)
    analysis["similar_trades_found"] = intelligence["count"]
    analysis["historical_win_rate"] = intelligence["win_rate"]
    analysis["historical_loss_rate"] = intelligence["loss_rate"]
    analysis["historical_avg_profit"] = intelligence["avg_profit"]
    analysis["historical_avg_loss"] = intelligence["avg_loss"]
    analysis["historical_expected_value"] = intelligence["expected_value"]
    analysis["historical_loser_match_rate"] = intelligence["loser_match_rate"]
    analysis["feature_snapshot"] = snapshot
    ema9 = snapshot.get("EMA9"); ema21 = snapshot.get("EMA21")
    rsi = _safe_num(snapshot.get("RSI"), 50); slope = _safe_num(snapshot.get("TrendSlope"), 0)
    hist = _safe_num(df.iloc[-1].get("MACD_Hist")) if isinstance(df, pd.DataFrame) and not df.empty else 0
    prev_hist = _safe_num(df.iloc[-2].get("MACD_Hist")) if isinstance(df, pd.DataFrame) and len(df) > 1 else 0
    volume_ok = _safe_num(snapshot.get("RelativeVolume"), 0) >= 1.2
    mtf_bull = mtf_available_count >= 2 and mtf_bull_count > mtf_bear_count
    mtf_bear = mtf_available_count >= 2 and mtf_bear_count > mtf_bull_count
    ema_bull = np.isfinite(_safe_num(ema9)) and np.isfinite(_safe_num(ema21)) and ema9 > ema21
    ema_bear = np.isfinite(_safe_num(ema9)) and np.isfinite(_safe_num(ema21)) and ema9 < ema21
    if rsi > 75 and hist < prev_hist: stage = "TREND EXHAUSTION"
    elif ema_bull and hist > 0 and rsi > 50 and analysis.get("ema20", 0) > analysis.get("ema50", 0) and mtf_bull:
        stage = "STRONG BUY" if _safe_num(snapshot.get("ADX"), 0) > 20 and volume_ok else "BUY"
    elif ema_bear and hist < 0 and rsi < 50 and analysis.get("ema20", 0) < analysis.get("ema50", 0) and mtf_bear:
        stage = "STRONG SELL" if _safe_num(snapshot.get("ADX"), 0) > 20 and volume_ok else "SELL"
    elif ema_bull and hist > 0 and rsi > 50: stage = "EARLY BUY WATCH"
    elif ema_bear and hist < 0 and rsi < 50: stage = "EARLY SELL WATCH"
    elif slope > 0 and hist >= prev_hist and rsi > 48: stage = "TREND FORMING UP"
    elif slope < 0 and hist <= prev_hist and rsi < 52: stage = "TREND FORMING DOWN"
    else: stage = "NO CLEAR STAGE"
    analysis["signal_stage"] = stage
    # Confidence remains a score, not a calibrated probability. Historical evidence is blended only with 30+ matches.
    base = _safe_num(analysis.get("confidence"), 50)
    if intelligence["count"] >= 30 and intelligence["win_rate"] is not None:
        hist_component = float(intelligence["win_rate"])
        adjusted = 0.65 * base + 0.35 * hist_component
    else:
        adjusted = base
    risk_penalty = 0
    if intelligence["count"] >= 10 and intelligence["loser_match_rate"] is not None and intelligence["loser_match_rate"] >= 65:
        risk_penalty = 12
        analysis["repeat_loss_warning"] = True
    else:
        analysis["repeat_loss_warning"] = False
    if "RANGE" in str(analysis.get("market_regime", "")).upper() or analysis.get("sideways_market"):
        risk_penalty += 5
    if not volume_ok and _safe_num(snapshot.get("Volume"), 0) > 0:
        risk_penalty += 3
    rr_value = _safe_num(snapshot.get("RiskRewardRatio"), np.nan)
    adx_value = _safe_num(snapshot.get("ADX"), np.nan)
    confidence_bonus = 0
    if np.isfinite(rr_value):
        confidence_bonus += 3 if rr_value >= 2.0 else (-5 if rr_value < 1.5 else 0)
    if np.isfinite(adx_value):
        confidence_bonus += 2 if adx_value >= 25 else (-4 if adx_value < 18 else 0)
    if volume_ok:
        confidence_bonus += 3
    if analysis.get("trending_market"):
        confidence_bonus += 2
    if analysis.get("high_volatility_market"):
        risk_penalty += 3
    analysis["confidence"] = int(max(0, min(100, round(adjusted - risk_penalty + confidence_bonus)))) if analysis.get("signal_type") in ("buy", "sell") else None
    if analysis.get("confidence") is not None:
        analysis["trade_quality_score"] = int(round(0.65 * _safe_num(analysis.get("validation_score"), 0) + 0.35 * analysis["confidence"]))
    analysis["adaptive_confidence_label"] = "Historical blend active" if intelligence["count"] >= 30 else "Indicator-led; historical sample insufficient"
    analysis["repeat_loss_penalty"] = risk_penalty
    analysis["similar_trade_block_suggested"] = bool(intelligence["count"] >= 10 and (intelligence["loser_match_rate"] or 0) >= 75)
    # =====================================================
    # AI SIGNAL OVERRIDE ENGINE
    # =====================================================
    
    historical_win_rate = analysis.get("historical_win_rate")
    historical_loss_rate = analysis.get("historical_loss_rate")
    similar_trades = analysis.get("similar_trades_found", 0)
    repeat_loss_warning = analysis.get("repeat_loss_warning", False)
    
    def _clear_levels(a):
        for k in ("stop_loss", "target1", "target2", "target3", "partial_exit", "trailing_stop", "rr_ratio"):
            a[k] = None
        a["strength"] = "Low"
        a["confidence"] = None
        a["trade_quality_score"] = 0
        a["trade_allowed"] = False

    is_live_signal = analysis.get("signal_type") in ("buy", "sell")
    if is_live_signal and similar_trades >= 20 and historical_loss_rate is not None:
        if historical_loss_rate >= 80:
            analysis["signal_text"] = "NO TRADE"
            analysis["signal_type"] = "neutral"
            analysis.setdefault("no_trade_reasons", []).append(
                f"AI Block: {historical_loss_rate:.1f}% of similar setups were losing trades")
            _clear_levels(analysis)
            is_live_signal = False
        elif historical_loss_rate >= 65:
            if analysis["signal_text"] == "STRONG BUY":
                analysis["signal_text"] = "BUY"
            elif analysis["signal_text"] == "STRONG SELL":
                analysis["signal_text"] = "SELL"
            if analysis.get("confidence") is not None:
                analysis["confidence"] = max(0, int(analysis["confidence"] - 15))
    # The repeat-loss penalty is already inside the adaptive confidence above; it is not subtracted twice.
    # The learning layer may only tighten a signal; it can never relax a risk blocker.
    if analysis.get("confidence") is not None:
        analysis["confidence"] = max(0, min(100, int(analysis["confidence"])))
    analysis["ai_override_applied"] = bool(similar_trades >= 20 and historical_loss_rate is not None and historical_loss_rate >= 65)
    return analysis


def train_trade_success_model(min_trades=30):
    """Evaluate journal readiness immediately; fit a research-only model after 30 usable trades."""
    journal = load_journal()
    if journal.empty:
        return {"ok": False, "trained": False, "message": "No completed journal trades yet.", "trades": 0}
    closed = journal[journal.get("Status", pd.Series("", index=journal.index)).astype(str).str.upper().eq("CLOSED")].copy()
    total_closed = len(closed)
    if total_closed == 0:
        return {"ok": False, "trained": False, "message": "No completed journal trades yet.", "trades": 0}

    features = [c for c in ["EMA9", "EMA21", "EMA20", "EMA50", "EMA200", "RSI", "MACD", "ADX", "ATR", "VWAP", "Volume", "RelativeVolume", "VolumeDelta", "TrendSlope", "SupportDistancePct", "ResistanceDistancePct", "DistanceEMA20Pct", "DistanceEMA50Pct", "DistanceVWAPPct", "RiskRewardRatio", "TradeQualityScore", "ValidationScore"] if c in closed.columns]
    if len(features) < 6 or "PnL" not in closed.columns:
        return {"ok": False, "trained": False, "message": "Dataset evaluation complete: insufficient captured numeric feature columns or PnL field. Ensure new closed trades save setup snapshots.", "trades": total_closed, "features_found": len(features)}

    X = closed[features].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan)
    y_raw = pd.to_numeric(closed["PnL"], errors="coerce")
    valid = X.notna().sum(axis=1) >= 6
    valid &= y_raw.notna()
    X, y = X.loc[valid], (y_raw.loc[valid] > 0).astype(int)
    wins = int((y == 1).sum()); losses = int((y == 0).sum())
    coverage = float(valid.mean() * 100) if len(valid) else 0.0
    readiness = {"trades": int(len(X)), "total_closed": int(total_closed), "wins": wins,
                 "losses": losses, "win_rate": float(wins / len(y) * 100) if len(y) else None,
                 "feature_count": len(features), "features": features, "coverage_pct": coverage}
    if len(X) < int(min_trades):
        return {"ok": True, "trained": False, "readiness": readiness,
                "message": f"Dataset evaluation completed. {len(X)}/{min_trades} usable closed trades collected; model training remains locked until {min_trades}. Add more completed trades with captured setup metrics."}
    if y.nunique() < 2 or min(wins, losses) < 5:
        return {"ok": True, "trained": False, "readiness": readiness,
                "message": "Dataset evaluation completed, but both win and loss classes need at least 5 examples before a meaningful model evaluation."}

    X = X.fillna(X.median()).fillna(0)
    # Preserve chronological order: older trades train the model, newer trades test it.
    split_at = int(len(X) * 0.70)
    X_train, X_test = X.iloc[:split_at], X.iloc[split_at:]
    y_train, y_test = y.iloc[:split_at], y.iloc[split_at:]
    if y_train.nunique() < 2 or y_test.nunique() < 2:
        return {"ok": True, "trained": False, "readiness": readiness,
                "message": "Dataset is large enough, but the chronological train/test windows do not both contain wins and losses. Collect more varied trades before fitting."}
    try:
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.metrics import accuracy_score, roc_auc_score, balanced_accuracy_score
        model_name = "Random Forest"
        model = RandomForestClassifier(n_estimators=250, max_depth=5, min_samples_leaf=2,
                                       class_weight="balanced", random_state=42)
        try:
            from xgboost import XGBClassifier
            model = XGBClassifier(n_estimators=180, max_depth=3, learning_rate=0.04,
                                  subsample=0.85, colsample_bytree=0.85,
                                  eval_metric="logloss", random_state=42)
            model_name = "XGBoost"
        except Exception:
            try:
                from lightgbm import LGBMClassifier
                model = LGBMClassifier(n_estimators=180, max_depth=4, learning_rate=0.04,
                                       class_weight="balanced", verbosity=-1, random_state=42)
                model_name = "LightGBM"
            except Exception:
                pass
        model.fit(X_train, y_train)
        predictions = model.predict(X_test)
        probabilities = model.predict_proba(X_test)[:, 1]
        try: auc = float(roc_auc_score(y_test, probabilities))
        except Exception: auc = None
        return {"ok": True, "trained": True, "model": model_name, "trades": int(len(X)),
                "train_trades": int(len(X_train)), "test_trades": int(len(X_test)),
                "accuracy": float(accuracy_score(y_test, predictions)),
                "balanced_accuracy": float(balanced_accuracy_score(y_test, predictions)),
                "auc": auc, "features": features, "readiness": readiness,
                "warning": "Research-only chronological holdout evaluation. This model is not connected to live signals and is not a profitability guarantee. Validate with more out-of-sample trades and realistic fees/slippage."}
    except Exception as exc:
        return {"ok": False, "trained": False, "readiness": readiness,
                "message": f"ML dependencies or training unavailable: {type(exc).__name__}: {exc}"}


# =========================================================
# SIGNAL AUDIT / DUPLICATE / EXPIRY
# =========================================================
def _strategy_version(analysis=None):
    """Short fingerprint of everything that changes what a signal means (weights, strict switches, costs, code build).
    Two signals with the same fingerprint came from the same rules, so results can be compared and rolled back."""
    try:
        parts = {
            "weights": (analysis or {}).get("signal_weights"),
            "strict_strong": bool(st.session_state.get("strict_strong_htf", False)),
            "strict_early": bool(st.session_state.get("strict_early_alert", True)),
            "only_strong": bool(globals().get("STRICT_TRADE_ONLY_STRONG", False)),
            "build": str(globals().get("APP_BUILD_ID", "")),
        }
        return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:8]
    except Exception:
        return ""


def resolve_signal_audit_outcomes(symbol, timeframe, data):
    """Check logged signals of this symbol/timeframe against the candles that followed (at most once a minute)."""
    try:
        key = f"_audit_resolve_ts_{symbol}_{timeframe}"
        if pytime.time() - float(st.session_state.get(key, 0)) < 60:
            return
        st.session_state[key] = pytime.time()
        audit = load_signal_audit()
        updated, n = ai_lab_resolve_audit(audit, data, symbol, timeframe, horizon=12, cost_bps=_backtest_cost_bps())
        changed = n > 0 or (isinstance(updated, pd.DataFrame) and "Outcome" in updated.columns and
                            (audit is None or "Outcome" not in audit.columns or
                             not updated["Outcome"].fillna("").astype(str).equals(audit["Outcome"].fillna("").astype(str))))
        if changed:
            save_signal_audit(updated)
    except Exception as exc:
        log_app_error("resolve_signal_audit_outcomes", exc)


def get_backtest_result(symbol, timeframe, backtest_data, cache_key, option_metrics, news_info):
    """Backtest with stale-while-revalidate.
    * Same candles as last time -> cached result, instantly.
    * New candle and an older result for this symbol/timeframe exists -> show that result NOW and recompute in the
      background (it needs ~5-10 s, which used to freeze the whole page at every new candle). The fresh result is
      picked up on a later refresh.
    * Nothing cached yet -> compute once, with a spinner (first visit only).
    Returns (result_tuple, is_stale)."""
    cache = st.session_state.get("backtest_result_cache")
    if isinstance(cache, dict) and cache.get("key") == cache_key and "result" in cache:
        return cache["result"], False
    pending = getattr(rs, "BACKTEST_PENDING", None)
    if pending is None:
        pending = rs.BACKTEST_PENDING = {}
    pkey = (symbol, timeframe)
    cost = _backtest_cost_bps()
    job = pending.get(pkey)
    if job is not None and job["future"].done():
        pending.pop(pkey, None)
        try:
            res = job["future"].result()
            cache = {"key": job["key"], "result": res, "calculated_at": now_str(), "symbol": symbol, "timeframe": timeframe, "cost": job["cost"]}
            st.session_state["backtest_result_cache"] = cache
            if job["key"] == cache_key:
                return res, False
        except Exception as exc:
            log_app_error("background_backtest", exc)
            cooldown = getattr(rs, "BACKTEST_FAIL_UNTIL", None)
            if cooldown is None:
                cooldown = rs.BACKTEST_FAIL_UNTIL = {}
            cooldown[pkey] = pytime.time() + 120          # do not retry a failing backtest on every refresh
        job = None
    have_prev = (isinstance(cache, dict) and "result" in cache and cache.get("symbol") == symbol
                 and cache.get("timeframe") == timeframe and cache.get("cost", cost) == cost)
    if have_prev:
        if job is None and pytime.time() >= getattr(rs, "BACKTEST_FAIL_UNTIL", {}).get(pkey, 0):
            fut = rs.FETCH_POOL.submit(simple_backtest, backtest_data.copy(), symbol=symbol, timeframe_label=timeframe,
                                       option_metrics=dict(option_metrics) if isinstance(option_metrics, dict) else option_metrics,
                                       news_info=news_info, cost_bps=cost)
            pending[pkey] = {"future": fut, "key": cache_key, "cost": cost}
        return cache["result"], True
    with st.spinner("Calculating recent-history backtest…"):
        res = simple_backtest(backtest_data, symbol=symbol, timeframe_label=timeframe,
                              option_metrics=option_metrics, news_info=news_info, cost_bps=cost)
    st.session_state["backtest_result_cache"] = {"key": cache_key, "result": res, "calculated_at": now_str(),
                                                  "symbol": symbol, "timeframe": timeframe, "cost": cost}
    return res, False


def resolve_pending_audit_all(max_pairs=6):
    """Resolve waiting signals of EVERY symbol/timeframe in the audit, not just the one on screen, by loading their candles
    (Yahoo). Each load is time-boxed by the app's normal fetch budget. Returns (signals_resolved, pairs_checked, pairs_without_data)."""
    audit = load_signal_audit()
    if audit is None or audit.empty or "Outcome" not in audit.columns:
        return 0, 0, 0
    audit = audit.copy()
    audit["Outcome"] = audit["Outcome"].fillna("").astype(str)
    pend = audit[(audit["Outcome"] == "") & audit["SignalType"].astype(str).str.lower().isin(["buy", "sell"])]
    pairs = list(dict.fromkeys(zip(pend["Symbol"].astype(str), pend["Timeframe"].astype(str))))[:max_pairs]
    total, no_data = 0, 0
    for sym, tf in pairs:
        ticker = stocks.get(sym)
        if not ticker:
            continue
        try:
            frame = get_data_for_timeframe("Yahoo", sym, ticker, tf, None)
        except Exception as exc:
            log_app_error("resolve_pending_audit_all", exc)
            frame = None
        if frame is None or frame.empty:
            no_data += 1
            continue
        audit, n = ai_lab_resolve_audit(audit, frame, sym, tf, horizon=12, cost_bps=_backtest_cost_bps())
        total += n
    save_signal_audit(audit)
    return total, len(pairs), no_data


def _ec_render_signal_audit_report():
    st.subheader("📒 Signal audit — forward results")
    st.caption("Every BUY/SELL signal is logged the moment it appears, together with the numbers the engine saw. Later the candles "
               "that followed decide whether target 1 or the stop came first (stop first if one bar touched both), net of your backtest "
               "cost setting. This is the honest record of how the live engine really performs; it grows as you use the app.")
    _rc1, _rc2 = st.columns([1, 2])
    with _rc1:
        _force_resolve = st.button("🔄 Resolve waiting signals (all symbols)", key="ec_audit_resolve_all_btn", use_container_width=True)
    with _rc2:
        st.caption("Opens the candles of every symbol that has waiting signals, so results do not depend on which symbol you happen to be viewing. "
                   "Also runs by itself when this page opens (every 10 minutes at most). Signals older than the available candle history "
                   "(about 7 days on 3m, 30 days on 5m) can no longer be resolved and are marked NO_DATA.")
    try:
        if _force_resolve or (bool(st.session_state.get("auto_load_pages", True)) and
                              pytime.time() - float(st.session_state.get("_audit_resolve_all_ts", 0)) > 600):
            st.session_state["_audit_resolve_all_ts"] = pytime.time()
            with st.spinner("Checking waiting signals against their candles…"):
                _done, _pairs, _nodata = resolve_pending_audit_all()
            if _force_resolve:
                st.success(f"Resolved {_done} signal(s) from {_pairs} symbol/timeframe pair(s)."
                           + (f" {_nodata} pair(s) had no candles right now." if _nodata else ""))
    except Exception as exc:
        log_app_error("resolve_pending_audit_all_ui", exc)
    audit = load_signal_audit()
    if audit is not None and "Outcome" in audit.columns:
        audit = audit.copy()
        audit["Outcome"] = audit["Outcome"].fillna("").astype(str)
    if audit is None or audit.empty or "Outcome" not in audit.columns:
        st.info("No signals have been resolved yet. Keep the app open on a symbol; results appear once enough candles have formed after a signal.")
        return
    n_all = int(audit["SignalType"].astype(str).str.lower().isin(["buy", "sell"]).sum())
    audit["Outcome"] = audit["Outcome"].astype(str)
    resolved = audit[audit["Outcome"].astype(str).isin(["T1", "STOP", "TIMEOUT"])]
    c = st.columns(3)
    c[0].metric("Signals logged", n_all)
    c[1].metric("Resolved", len(resolved))
    c[2].metric("Waiting for candles", max(0, n_all - len(resolved) - int(audit["Outcome"].astype(str).isin(["SKIPPED", "NO_DATA"]).sum())))
    overall = ai_lab_audit_summary(audit)
    if overall.empty:
        st.info("Nothing resolved yet.")
        return
    st.dataframe(overall, use_container_width=True, hide_index=True)
    if int(overall["Signals"].iloc[0]) < 30:
        st.warning("Fewer than 30 resolved signals: the win rate and its 95% range are still very uncertain. Do not trade real money on this yet.")
    for label, col in (("By signal", "Signal"), ("By regime", "Regime"), ("By grade", "StrategyGrade"),
                       ("By time of day", "TimeBucket"), ("By symbol", "Symbol"), ("By rule version", "StrategyVersion")):
        if col in resolved.columns:
            tab = ai_lab_audit_summary(audit, by=col)
            if not tab.empty:
                with st.expander(label):
                    st.dataframe(tab.rename(columns={"Group": col}), use_container_width=True, hide_index=True)

    # ---- exit fitting (report only; nothing here changes a live stop or target) ----
    try:
        with st.expander("Exit fitting — would a different stop / target have paid better? (report only)"):
            fit = ai_lab_fit_exits(audit, cost_bps=_backtest_cost_bps(), min_n=50, by="Timeframe")
            if not fit:
                st.info("No path data yet. Each resolved signal gets its best / worst move once 12 candles have formed after it; this table fills from then on.")
            else:
                st.dataframe(pd.DataFrame(fit), use_container_width=True, hide_index=True)
                st.caption("Stop and target are in multiples of the engine's own stop distance (1.0 = the stop as it is now). The best pair is picked on the "
                           "older 60% of signals and re-tested on the newer 40%. Only 'worth a paper test' means the gain survived that test, and even then "
                           "try it in paper first. Needs 50+ signals with path data per timeframe. Nothing is applied automatically.")
    except Exception as _fit_err:
        log_app_error("exit_fit_report", _fit_err)


def apply_live_edge_gate(analysis, symbol, timeframe):
    """Link the forward-tested signal record to the live signal.
    * Always attaches analysis["live_edge"]: how similar past signals really turned out (needs 30+ resolved ones).
    * If the gate is ON and the record is NEGATIVE (average net R <= 0) the BUY/SELL becomes NO TRADE, exactly like the
      existing 'AI Block'. The blocked signal is kept as a SHADOW row so it still gets resolved and the record can
      recover; otherwise a blocked setup could never prove itself again.
    It can only tighten a signal, never relax one."""
    try:
        side = analysis.get("signal_type")
        if side not in ("buy", "sell"):
            analysis["live_edge"] = None
            return analysis
        min_n = int(st.session_state.get("live_edge_min_n", 30))
        edge = ai_lab_live_edge(load_signal_audit(), symbol, timeframe, side, analysis.get("market_regime"), min_n=min_n)
        analysis["live_edge"] = edge
        if edge.get("status") == "ready" and edge.get("verdict") == "NEGATIVE" and bool(st.session_state.get("live_edge_gate", True)):
            analysis["_edge_shadow"] = dict(analysis)          # original signal + levels, for the shadow audit row
            reason = (f"Forward record: {edge['n']} similar signals ({edge['level']}) averaged {edge['avg_r']:+.2f}R "
                      f"with a {edge['win_pct']:.0f}% win rate (95% range {edge['lo']:.0f}-{edge['hi']:.0f}%)")
            analysis["signal_text"], analysis["signal_type"] = "NO TRADE", "neutral"
            analysis.setdefault("no_trade_reasons", []).append("Live edge gate: " + reason)
            analysis["no_trade_reason"] = "; ".join(analysis["no_trade_reasons"])
            for k in ("stop_loss", "target1", "target2", "target3", "partial_exit", "trailing_stop", "rr_ratio"):
                analysis[k] = None
            analysis["strength"], analysis["confidence"], analysis["trade_quality_score"] = "Low", None, 0
            analysis["trade_allowed"] = False
            analysis["live_edge_blocked"] = True
    except Exception as exc:
        log_app_error("live_edge_gate", exc)
    return analysis


def _meta_row_from_analysis(analysis):
    """The live signal in the same column names the audit log uses, so the meta model sees train and live values alike."""
    side_buy = analysis.get("signal_type") == "buy"
    vw, cp = _safe_num(analysis.get("vwap")), _safe_num(analysis.get("close_price"))
    return {
        "SignalType": analysis.get("signal_type"), "ValidationScore": analysis.get("validation_score", 0),
        "TradeQualityScore": analysis.get("trade_quality_score", 0),
        "Confidence": analysis.get("confidence") if analysis.get("confidence") is not None else np.nan,
        "ADX": _safe_num(analysis.get("adx")), "RSI": _safe_num(analysis.get("rsi")),
        "VWAPDistPct": ((cp - vw) / vw * 100) if (np.isfinite(vw) and vw != 0 and np.isfinite(cp)) else np.nan,
        "Bullish": _safe_num(analysis.get("bullish_score")), "Bearish": _safe_num(analysis.get("bearish_score")),
        "DirectionalEdge": _safe_num(analysis.get("directional_edge")),
        "TrendVotes": int(analysis.get("buy_trend_votes", 0) if side_buy else analysis.get("sell_trend_votes", 0)),
        "MTFAvailable": int(analysis.get("mtf_available_count", 0) or 0),
        "MTFAligned": bool(analysis.get("mtf_bull_ok") if side_buy else analysis.get("mtf_bear_ok")),
        "VolumeSpike": bool(analysis.get("volume_spike")), "Breakout": bool(analysis.get("breakout") or analysis.get("breakdown")),
        "SmartMoneyPts": _safe_num(analysis.get("smart_money_points")), "OptionFlowPts": _safe_num(analysis.get("option_flow_points")),
        "MacroPts": _safe_num(analysis.get("macro_points")), "InstitutionalScore": _safe_num(analysis.get("institutional_score")),
        "TimeBucket": f"{ist_now().hour:02d}:00",
    }


def _meta_model_cached():
    """Retrain only when the audit has grown by 10+ rows (training takes a moment; the record changes slowly)."""
    audit = load_signal_audit()
    n = 0 if audit is None else len(audit)
    box = getattr(rs, "META_MODEL_BOX", None)
    if box is None:
        box = rs.META_MODEL_BOX = {"n": -999, "model": None}
    if abs(n - box["n"]) >= 10 or box["model"] is None:
        box["model"] = ai_lab_train_meta(audit)
        box["n"] = n
    return box["model"]


def apply_meta_gate(analysis):
    """Attach P(win) from the meta-label model to a live BUY/SELL. Display only, unless Settings -> Meta-label model -> Gate is ON
    AND the model proved (walk-forward) that its lowest-scored third lost money; then those signals become NO TRADE (and are kept as
    shadow rows). It can only tighten a signal. Inactive or untrained = does nothing."""
    try:
        if analysis.get("signal_type") not in ("buy", "sell") or not bool(st.session_state.get("meta_model_on", True)):
            return analysis
        model = _meta_model_cached()
        analysis["meta_model"] = {k: model.get(k) for k in ("status", "n", "need", "why")}
        if model.get("status") == "active":
            analysis["meta_model"]["preq"] = model.get("preq")
        p = ai_lab_meta_predict(model, _meta_row_from_analysis(analysis))
        if p is None:
            return analysis
        analysis["meta_prob"] = p
        if bool(st.session_state.get("meta_model_gate", False)) and model.get("gate_ok") and p < float(model.get("cut", 0.0)):
            analysis["_edge_shadow"] = dict(analysis)
            analysis["_shadow_tag"] = "META"
            analysis["signal_text"], analysis["signal_type"] = "NO TRADE", "neutral"
            analysis.setdefault("no_trade_reasons", []).append(
                f"Meta-label model: win chance {p * 100:.0f}% is in the model's weakest third (those lost money on newer signals)")
            analysis["no_trade_reason"] = "; ".join(analysis["no_trade_reasons"])
            for k in ("stop_loss", "target1", "target2", "target3", "partial_exit", "trailing_stop", "rr_ratio"):
                analysis[k] = None
            analysis["strength"], analysis["confidence"], analysis["trade_quality_score"] = "Low", None, 0
            analysis["trade_allowed"] = False
            analysis["meta_blocked"] = True
    except Exception as exc:
        log_app_error("meta_gate", exc)
    return analysis


def _ec_render_meta_card(analysis):
    with st.expander("🤖 Meta-label model — learned win chance of this signal"):
        mm = analysis.get("meta_model") if isinstance(analysis, dict) else None
        if not mm:
            st.caption("Shown when a BUY or SELL signal is active. Learns from your resolved signal record; needs "
                       f"{globals().get('META_MIN_SIGNALS', 200)}+ resolved signals and must beat a plain win-rate baseline on newer signals before it is used.")
            return
        if mm.get("status") == "learning":
            st.info(f"Collecting data: {mm.get('n', 0)} of {mm.get('need', 200)} resolved signals. Until then it shows nothing and blocks nothing.")
        elif mm.get("status") == "no_edge":
            st.warning("The model was trained but does not beat the plain win-rate baseline on newer signals, so it is switched off. " + str(mm.get("why", "")))
        elif analysis.get("meta_prob") is not None:
            pq = mm.get("preq") or {}
            c = st.columns(3)
            c[0].metric("Learned win chance", f"{analysis['meta_prob'] * 100:.0f}%")
            c[1].metric("Ranking skill (AUC)", f"{pq.get('auc', float('nan')):.2f}", "0.5 = no skill", delta_color="off")
            c[2].metric("Trained on", f"{mm.get('n', 0)} signals")
            if analysis.get("meta_blocked"):
                st.error("Turned into NO TRADE by the meta-label gate (Settings → Meta-label model). It is still logged as a shadow signal.")


def _ec_render_live_edge_card(analysis):
    edge = analysis.get("live_edge") if isinstance(analysis, dict) else None
    shadow = analysis.get("_edge_shadow") if isinstance(analysis, dict) else None
    with st.expander("🧪 Live edge check — how similar signals really turned out", expanded=bool(analysis.get("live_edge_blocked"))):
        if edge is None and not shadow:
            st.caption("Shown when a BUY or SELL signal is active. It compares it with your own forward-tested signal record.")
            return
        if edge and edge.get("status") != "ready":
            st.info(f"Collecting data: {edge.get('n', 0)} of {edge.get('needed', 30)} resolved similar signals so far. "
                    "Until then this check only displays and does not block anything.")
            return
        if edge:
            icon = {"POSITIVE": "✅", "WEAK": "⚠️", "NEGATIVE": "⛔"}.get(edge["verdict"], "")
            c = st.columns(4)
            c[0].metric("Verdict", f"{icon} {edge['verdict'].title()}")
            c[1].metric("Similar signals", edge["n"])
            c[2].metric("Win rate", f"{edge['win_pct']:.0f}%", f"95% range {edge['lo']:.0f}-{edge['hi']:.0f}%", delta_color="off")
            c[3].metric("Average R (net)", f"{edge['avg_r']:+.2f}", f"total {edge['total_r']:+.1f}R", delta_color="off")
            st.caption(f"Based on {edge['level']}. R is measured in units of the planned stop distance, after your backtest cost setting.")
        if analysis.get("live_edge_blocked"):
            st.error("This signal was turned into NO TRADE by the live edge gate. It is still logged as a shadow signal and resolved, "
                     "so the record can recover. Turn the gate off in Settings → Live edge gate to see the original signal.")


def add_signal_audit(symbol, timeframe, analysis, blocked=""):
    try:
        audit = load_signal_audit()
        expiry_time = ist_now() + timedelta(minutes=SIGNAL_EXPIRY_MINUTES)
        row = {
            "DateTime": now_str(),
            "Symbol": symbol,
            "Timeframe": timeframe,
            "Signal": analysis["signal_text"],
            "SignalType": analysis["signal_type"],
            "Price": round(float(analysis["close_price"]), 2),
            "ValidationScore": analysis.get("validation_score", 0),
            "TradeQualityScore": analysis.get("trade_quality_score", 0),
            "StrategyGrade": analysis.get("strategy_grade", "D"),
            "Confidence": analysis.get("confidence") if analysis.get("confidence") is not None else np.nan,
            "WinChance": analysis.get("win_chance") if analysis.get("win_chance") is not None else np.nan,
            "ReasonCount": len(analysis.get("reasons", [])),
            "ExpiryTime": expiry_time.strftime("%d-%m-%Y %H:%M:%S"),
            # extra columns so the AI Lab can judge magnitude later (older rows simply lack them)
            "ATR": round(float(analysis["atr"]), 4) if analysis.get("atr") is not None else np.nan,
            "Target1": round(float(analysis["target1"]), 2) if analysis.get("target1") is not None else np.nan,
            "StopLoss": round(float(analysis["stop_loss"]), 2) if analysis.get("stop_loss") is not None else np.nan,
            "Regime": analysis.get("market_regime", ""),
            # point-in-time context for forward testing (every value is what the engine saw at this moment)
            "StrategyVersion": _strategy_version(analysis),
            "ADX": _safe_num(analysis.get("adx")), "RSI": _safe_num(analysis.get("rsi")),
            "VWAPDistPct": (round((float(analysis["close_price"]) - float(analysis["vwap"])) / float(analysis["vwap"]) * 100, 3)
                            if _safe_num(analysis.get("vwap")) not in (0, np.nan) and np.isfinite(_safe_num(analysis.get("vwap"))) else np.nan),
            "Bullish": _safe_num(analysis.get("bullish_score")), "Bearish": _safe_num(analysis.get("bearish_score")),
            "DirectionalEdge": _safe_num(analysis.get("directional_edge")),
            "TrendVotes": int(analysis.get("buy_trend_votes", 0) if analysis.get("signal_type") == "buy" else analysis.get("sell_trend_votes", 0)),
            "MTFAvailable": int(analysis.get("mtf_available_count", 0) or 0),
            "MTFAligned": bool(analysis.get("mtf_bull_ok") if analysis.get("signal_type") == "buy" else analysis.get("mtf_bear_ok")),
            "VolumeSpike": bool(analysis.get("volume_spike")), "Breakout": bool(analysis.get("breakout") or analysis.get("breakdown")),
            "SmartMoneyPts": _safe_num(analysis.get("smart_money_points")), "OptionFlowPts": _safe_num(analysis.get("option_flow_points")),
            "MacroPts": _safe_num(analysis.get("macro_points")), "InstitutionalScore": _safe_num(analysis.get("institutional_score")),
            "OIBias": str(analysis.get("oi_bias", "")), "TimeBucket": f"{ist_now().hour:02d}:00",
            "DataSource": str(globals().get("data_source", "")),
            "Outcome": "", "OutcomeR": np.nan, "BarsToOutcome": np.nan, "ResolvedAt": "",
            "Blocked": str(blocked or ""),
        }
        audit = pd.concat([audit, pd.DataFrame([row])], ignore_index=True)
        save_signal_audit(audit)
    except Exception as e:
        log_app_error("add_signal_audit", e)


def is_duplicate_signal(symbol, timeframe, analysis):
    try:
        audit = load_signal_audit()
        if audit.empty:
            return False
        audit["DateTimeParsed"] = pd.to_datetime(audit["DateTime"], format="%d-%m-%Y %H:%M:%S", errors="coerce")
        cutoff = ist_now() - timedelta(minutes=MAX_SIGNAL_DUPLICATE_WINDOW_MIN)
        recent = audit[
            (audit["DateTimeParsed"] >= cutoff) &
            (audit["Symbol"] == symbol) &
            (audit["Timeframe"] == timeframe) &
            (audit["Signal"] == analysis["signal_text"])
        ]
        return not recent.empty
    except Exception as e:
        log_app_error("is_duplicate_signal", e)
        return False


def get_signal_expiry_remaining(symbol, timeframe, signal_text):
    try:
        audit = load_signal_audit()
        if audit.empty:
            return None
        rows = audit[
            (audit["Symbol"] == symbol) &
            (audit["Timeframe"] == timeframe) &
            (audit["Signal"] == signal_text)
        ].copy()
        if rows.empty:
            return None
        rows["ExpiryParsed"] = pd.to_datetime(rows["ExpiryTime"], format="%d-%m-%Y %H:%M:%S", errors="coerce")
        expiry = rows["ExpiryParsed"].max()
        if pd.isna(expiry):
            return None
        diff = expiry - ist_now()
        return max(0, int(diff.total_seconds()))
    except Exception as e:
        log_app_error("get_signal_expiry_remaining", e)
        return None


# Risk manager / paper trading now lives in risk_manager.py
import risk_manager
_ec_export(risk_manager)
# AI Lab now lives in ai_engine.py
import ai_engine
_ec_export(ai_engine)


# =========================================================
# AI BACKTEST TRAINER: explainable alerts + train/holdout parameter search

def _trainer_metrics(frame):
    if frame is None or frame.empty or "PnL" not in frame:
        return {"trades": 0, "win_rate": None, "profit_factor": None, "expectancy": None}
    pnl = pd.to_numeric(frame["PnL"], errors="coerce").dropna()
    if pnl.empty:
        return {"trades": 0, "win_rate": None, "profit_factor": None, "expectancy": None}
    gp = float(pnl[pnl > 0].sum())
    gl = float(abs(pnl[pnl < 0].sum()))
    pf = gp / gl if gl > 0 else (999.0 if gp > 0 else 0.0)
    return {"trades": int(len(pnl)), "win_rate": round(float((pnl > 0).mean() * 100), 2),
            "profit_factor": round(float(pf), 2), "expectancy": round(float(pnl.mean()), 4)}


def analyze_backtest_for_training(trades_df):
    """Create evidence-based alerts and test one simple filter on chronological holdout.

    The optimizer chooses a single candidate using only the first 70% of trades;
    the last 30% is untouched holdout. It never changes the strategy automatically.
    """
    empty = {"ready": False, "message": "No completed backtest trades available.", "baseline": _trainer_metrics(pd.DataFrame()),
             "alerts": [], "candidates": pd.DataFrame(), "best_candidate": None, "holdout": None}
    if trades_df is None or trades_df.empty or "PnL" not in trades_df:
        return empty
    df = trades_df.copy().reset_index(drop=True)
    df["PnL"] = pd.to_numeric(df["PnL"], errors="coerce")
    df = df.dropna(subset=["PnL"]).reset_index(drop=True)
    if "Result" not in df:
        df["Result"] = np.where(df["PnL"] > 0, "WIN", np.where(df["PnL"] < 0, "LOSS", "BREAKEVEN"))
    baseline = _trainer_metrics(df)
    alerts = []
    # Descriptive buckets are alerts, not causal claims or guaranteed filters.
    if "Signal" in df:
        for side in ("BUY", "SELL"):
            part = df[df["Signal"].astype(str).str.upper() == side]
            m = _trainer_metrics(part)
            if m["trades"] >= 8 and baseline["win_rate"] is not None and m["win_rate"] <= baseline["win_rate"] - 5:
                alerts.append({"Priority": "Review", "Finding": f"{side} side underperforms overall", "Evidence": f"{m['trades']} trades; {m['win_rate']:.1f}% win rate", "Suggestion": f"Audit {side} entry conditions separately; do not disable it without holdout validation."})
    for col, label in (("ADX", "ADX"), ("RSI", "RSI")):
        if col in df:
            vals = pd.to_numeric(df[col], errors="coerce")
            valid = df[vals.notna()].copy()
            valid[col] = vals[vals.notna()]
            if len(valid) >= 20:
                try:
                    valid["_bucket"] = pd.qcut(valid[col], q=3, duplicates="drop")
                    bucket_rows = []
                    for bucket, part in valid.groupby("_bucket", observed=False):
                        m = _trainer_metrics(part)
                        if m["trades"] >= 6:
                            bucket_rows.append((str(bucket), m))
                    if len(bucket_rows) >= 2:
                        weakest = min(bucket_rows, key=lambda x: (x[1]["expectancy"] if x[1]["expectancy"] is not None else -1e9))
                        strongest = max(bucket_rows, key=lambda x: (x[1]["expectancy"] if x[1]["expectancy"] is not None else -1e9))
                        if weakest[1]["expectancy"] is not None and strongest[1]["expectancy"] is not None and weakest[1]["expectancy"] < 0 < strongest[1]["expectancy"]:
                            alerts.append({"Priority": "Investigate", "Finding": f"{label} ranges show different expectancy", "Evidence": f"Weakest {weakest[0]}: {weakest[1]['expectancy']:.3f}; strongest {strongest[0]}: {strongest[1]['expectancy']:.3f}", "Suggestion": f"Test a {label}-based filter on unseen data before changing the entry rules."})
                except Exception:
                    pass
    if baseline["trades"] < 30:
        return {"ready": False, "message": f"Only {baseline['trades']} completed trades. Need at least 30 for a cautious trainer review; no optimization proposal generated.",
                "baseline": baseline, "alerts": alerts, "candidates": pd.DataFrame(), "best_candidate": None, "holdout": None}
    split = max(1, min(len(df)-1, int(len(df) * 0.70)))
    train, holdout = df.iloc[:split].copy(), df.iloc[split:].copy()
    if len(train) < 15 or len(holdout) < 8:
        return {"ready": False, "message": "Not enough chronological train/holdout trades for optimization.", "baseline": baseline,
                "alerts": alerts, "candidates": pd.DataFrame(), "best_candidate": None, "holdout": None}
    base_test = _trainer_metrics(holdout)
    candidates = []
    # Each candidate is selected using TRAIN only. Test metrics are reported once on holdout.
    candidate_specs = []
    if "ADX" in df:
        candidate_specs += [("ADX minimum", "ADX", threshold, ">=") for threshold in (15, 20, 25)]
    if "RSI" in df:
        candidate_specs += [("BUY RSI minimum", "RSI_BUY", threshold, "side-aware") for threshold in (50, 55, 60)]
        candidate_specs += [("SELL RSI maximum", "RSI_SELL", threshold, "side-aware") for threshold in (50, 45, 40)]
    for name, feature, threshold, rule in candidate_specs:
        def apply_rule(frame):
            if feature == "ADX":
                v = pd.to_numeric(frame.get("ADX"), errors="coerce")
                return frame[v >= threshold]
            side = frame.get("Signal", pd.Series("", index=frame.index)).astype(str).str.upper()
            rsi = pd.to_numeric(frame.get("RSI"), errors="coerce")
            mask = ((side == "BUY") & (rsi >= threshold)) if feature == "RSI_BUY" else ((side == "SELL") & (rsi <= threshold))
            # Keep opposite-side trades unchanged; candidate is a selective gate for one side.
            return frame[mask | (~side.isin(["BUY"] if feature == "RSI_BUY" else ["SELL"]))]
        tr = apply_rule(train)
        hm = apply_rule(holdout)
        tm, testm = _trainer_metrics(tr), _trainer_metrics(hm)
        if tm["trades"] >= 15 and hm.shape[0] >= 8 and tm["expectancy"] is not None:
            candidates.append({"Rule": name, "Threshold": threshold, "Train Trades": tm["trades"],
                               "Train Win Rate %": tm["win_rate"], "Train Expectancy": tm["expectancy"],
                               "Holdout Trades": testm["trades"], "Holdout Win Rate %": testm["win_rate"],
                               "Holdout Expectancy": testm["expectancy"], "Holdout Profit Factor": testm["profit_factor"]})
    cand_df = pd.DataFrame(candidates)
    best = None
    if not cand_df.empty:
        # Rank using training expectancy only, never holdout performance.
        ranked = cand_df.sort_values(["Train Expectancy", "Train Win Rate %"], ascending=False)
        best_row = ranked.iloc[0].to_dict()
        best = {"rule": str(best_row["Rule"]), "threshold": float(best_row["Threshold"]),
                "holdout": {"trades": int(best_row["Holdout Trades"]), "win_rate": float(best_row["Holdout Win Rate %"]),
                            "expectancy": float(best_row["Holdout Expectancy"]), "profit_factor": float(best_row["Holdout Profit Factor"])},
                "baseline_holdout": base_test}
        if best["holdout"]["expectancy"] is not None and base_test["expectancy"] is not None and best["holdout"]["expectancy"] > base_test["expectancy"]:
            alerts.append({"Priority": "Candidate", "Finding": f"{best['rule']} = {best['threshold']:g} improved holdout expectancy", "Evidence": f"Baseline {base_test['expectancy']:.3f}; filtered {best['holdout']['expectancy']:.3f} over {best['holdout']['trades']} trades", "Suggestion": "Review and approve for paper-only testing. This is not proof of future performance."})
        else:
            alerts.append({"Priority": "No improvement", "Finding": "No tested filter improved holdout expectancy", "Evidence": f"Baseline holdout expectancy {base_test['expectancy']}", "Suggestion": "Keep the existing scoring and entry rules unchanged."})
    else:
        alerts.append({"Priority": "Insufficient data", "Finding": "No candidate met minimum sample requirements", "Evidence": "Need at least 15 training and 8 holdout trades per candidate", "Suggestion": "Collect more completed backtest trades; do not optimize from a small sample."})
    return {"ready": True, "message": "Chronological trainer review complete. Candidate selection used training trades only; holdout was kept separate.",
            "baseline": baseline, "alerts": alerts, "candidates": cand_df, "best_candidate": best,
            "holdout": {"baseline": base_test, "split_train": len(train), "split_holdout": len(holdout)}}


def trainer_filter_allows(analysis, profile):
    """Apply an explicitly approved trainer filter to paper eligibility only; never edits scores."""
    if not isinstance(profile, dict) or not profile.get("approved"):
        return True, ""
    rule, threshold = profile.get("rule"), float(profile.get("threshold", 0))
    side = str(analysis.get("signal_type", "")).lower()
    rsi = _safe_num(analysis.get("rsi"), np.nan)
    adx = _safe_num(analysis.get("adx"), np.nan)
    if rule == "ADX minimum" and (not np.isfinite(adx) or adx < threshold):
        return False, f"Approved AI Trainer paper filter: ADX {adx if np.isfinite(adx) else 'N/A'} is below {threshold:g}."
    if rule == "BUY RSI minimum" and side == "buy" and (not np.isfinite(rsi) or rsi < threshold):
        return False, f"Approved AI Trainer paper filter: BUY RSI {rsi if np.isfinite(rsi) else 'N/A'} is below {threshold:g}."
    if rule == "SELL RSI maximum" and side == "sell" and (not np.isfinite(rsi) or rsi > threshold):
        return False, f"Approved AI Trainer paper filter: SELL RSI {rsi if np.isfinite(rsi) else 'N/A'} is above {threshold:g}."
    return True, ""


# BACKTEST / WALK FORWARD / SHARPE
# =========================================================

def render_paper_trading_no_data_controls(selected, timeframe, current_price=None):
    """Keep virtual paper controls usable when the provider has no valid OHLC quote."""
    st.subheader("Paper Trading — Manual / Auto Exit | Market Feed Unavailable")
    st.caption("Virtual orders only; no broker orders are sent. Signal scores/PCR need provider data. Auto Exit can use a valid Angel LTP when available; otherwise it waits for the market feed. Enter a manual price only when you know the current traded price.")
    state = load_paper_state()
    journal = load_journal()
    auto_enabled = render_paper_exit_mode_selector()
    journal = sync_open_position_auto_exit(auto_enabled, journal)

    # In the no-OHLC branch, a valid Angel LTP can still manage the selected
    # symbol. If no live quote exists, Auto Exit stays armed and waits safely.
    if auto_enabled:
        try:
            valid_price = float(current_price) if current_price is not None else 0.0
        except Exception:
            valid_price = 0.0
        if np.isfinite(valid_price) and valid_price > 0:
            _opt_repair_open_symbols()
            auto_result = auto_paper_trade_exit(valid_price, symbol=selected, atr=None)
            if auto_result.get("closed", 0) or auto_result.get("partial", 0):
                st.success(
                    f"Auto Exit: {auto_result.get('closed', 0)} position(s) closed; "
                    f"{auto_result.get('partial', 0)} target scale-out(s) completed."
                )
        else:
            st.warning("Auto Exit is ENABLED but waiting for a valid selected-symbol market price. It will manage this symbol on the next refresh after a price is available.")

    # Re-read the account after any automatic partial/full exit before showing balances.
    state = load_paper_state()
    journal = load_journal()
    balance = float(state.loc[0, "Balance"])
    used = float(state.loc[0, "UsedMargin"])
    open_rows = journal[journal.get("Status", pd.Series(dtype=str)).astype(str).str.upper().eq("OPEN")].copy() if not journal.empty else pd.DataFrame()
    realized = 0.0
    if not journal.empty:
        if "RealizedPnL" in journal.columns:
            realized += pd.to_numeric(journal["RealizedPnL"], errors="coerce").fillna(0).sum()
        if "PnL" in journal.columns:
            closed_mask = journal.get("Status", pd.Series("", index=journal.index)).astype(str).str.upper().eq("CLOSED")
            zero_realized = pd.to_numeric(journal.get("RealizedPnL", pd.Series(0, index=journal.index)), errors="coerce").fillna(0).eq(0)
            realized += pd.to_numeric(journal.loc[closed_mask & zero_realized, "PnL"], errors="coerce").fillna(0).sum()
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("Paper Cash", f"₹{balance:,.2f}")
    with c2:
        st.metric("Used Virtual Margin", f"₹{used:,.2f}")
    with c3:
        st.metric("Realized Paper P&L", f"₹{realized:,.2f}")
    with c4:
        st.metric("Open Positions", int(len(open_rows)))
    st.write("Bullish Score: N/A  |  Bearish Score: N/A  |  PCR: N/A — valid candles/option-chain data are unavailable.")
    with st.expander("Open a manual paper position", expanded=True):
        entry_price = st.number_input("Manual paper entry price (₹)", min_value=0.0, value=0.0, step=0.05, key="paper_no_data_entry_price")
        atr_value = st.number_input("ATR estimate (optional; zero uses a small percentage fallback)", min_value=0.0, value=0.0, step=0.05, key="paper_no_data_atr")
        qty = st.number_input("Quantity", min_value=1, max_value=1000000, value=1, step=1, key="paper_no_data_qty")
        if entry_price > 0:
            buy_plan = get_suggested_paper_levels({"atr": atr_value, "signal_type": "neutral"}, "BUY", entry_price)
            sell_plan = get_suggested_paper_levels({"atr": atr_value, "signal_type": "neutral"}, "SELL", entry_price)
            st.write({"BUY": {"Entry": round(buy_plan["entry"], 2), "SL": round(buy_plan["stop_loss"], 2), "T1": round(buy_plan["target1"], 2), "T2": round(buy_plan["target2"], 2), "T3": round(buy_plan["target3"], 2), "Trailing SL": round(buy_plan["trailing_stop"], 2)}, "SELL": {"Entry": round(sell_plan["entry"], 2), "SL": round(sell_plan["stop_loss"], 2), "T1": round(sell_plan["target1"], 2), "T2": round(sell_plan["target2"], 2), "T3": round(sell_plan["target3"], 2), "Trailing SL": round(sell_plan["trailing_stop"], 2)}})
        b1, b2 = st.columns(2)
        with b1:
            buy_manual = st.button("BUY / LONG", key="paper_no_data_buy", use_container_width=True)
        with b2:
            sell_manual = st.button("SELL / SHORT", key="paper_no_data_sell", use_container_width=True)
        if buy_manual or sell_manual:
            side = "BUY" if buy_manual else "SELL"
            no_data_risk_ok, no_data_risk_message = risk_check_before_trade()
            if entry_price <= 0:
                st.error("Enter a valid manual entry price first.")
            elif not no_data_risk_ok:
                st.error(f"Paper order blocked by risk controls: {no_data_risk_message}")
            elif entry_price * int(qty) > balance:
                st.error("Insufficient virtual cash for the requested quantity.")
            else:
                analysis_stub = {"atr": atr_value, "signal_type": "neutral", "trade_quality_score": 0, "validation_score": 0, "strategy_grade": "N/A"}
                plan = get_suggested_paper_levels(analysis_stub, side, entry_price)
                if paper_trade_entry(entry_price, int(qty), side=side):
                    add_trade_to_journal(selected, timeframe, side, entry_price, int(qty), plan["stop_loss"], plan["target1"], plan["target2"], plan["target3"], plan["trailing_stop"], analysis_stub, notes="Manual price paper entry while market feed unavailable", auto_exit=auto_enabled, atr=plan["atr"])
                    st.success(f"Manual paper {side} position opened. No real order was sent.")
                    st.rerun()
                else:
                    st.error("Paper account could not reserve the required virtual cash.")
    st.markdown("**Open paper positions — manual close**")
    if open_rows.empty:
        st.info("No open paper positions.")
    else:
        for idx, pos in open_rows.iterrows():
            entry = float(pos["EntryPrice"])
            try:
                last = float(pos.get("LastPrice", entry))
                if not np.isfinite(last) or last <= 0:
                    last = entry
            except Exception:
                last = entry
            with st.container(border=True):
                st.write(f"**{pos.get('Symbol', 'N/A')} — {pos.get('Side', pos.get('Signal', 'N/A'))}** · Remaining {int(float(pos.get('RemainingQty', pos.get('Quantity', 0))))} · Entry ₹{entry:,.2f}")
                exit_price = st.number_input("Manual exit price (₹)", min_value=0.01, value=float(last), step=0.05, key=f"paper_no_data_close_price_{idx}")
                if st.button("CLOSE PAPER POSITION", key=f"paper_no_data_close_{idx}"):
                    closed, message = close_paper_position(idx, exit_price, "Manual close without feed")
                    if closed:
                        st.success(message)
                        st.rerun()
                    else:
                        st.error(message)
    st.markdown("**Paper journal**")
    if journal.empty:
        st.caption("No paper trades recorded.")
    else:
        cols = [c for c in ["DateTime", "Symbol", "Side", "EntryPrice", "Quantity", "RemainingQty", "ExitPrice", "Status", "RealizedPnL", "PnL", "Result"] if c in journal.columns]
        st.dataframe(journal[cols].tail(100), use_container_width=True, hide_index=True)


def compute_equity_curve_from_trades(trades_df, initial_capital=100000):
    if trades_df.empty or "PnL" not in trades_df.columns:
        return pd.DataFrame(columns=["TradeNo", "Equity", "DrawdownPct", "ReturnPct"]), 0.0

    pnl_series = pd.to_numeric(trades_df["PnL"], errors="coerce").fillna(0)
    equity = initial_capital + pnl_series.cumsum()
    peak = equity.cummax()
    drawdown_pct = ((peak - equity) / peak.replace(0, np.nan)) * 100

    prev_equity = equity.shift(1).fillna(initial_capital)
    return_pct = np.where(prev_equity != 0, ((equity - prev_equity) / prev_equity) * 100, 0)

    curve = pd.DataFrame({
        "TradeNo": range(1, len(pnl_series) + 1),
        "Equity": equity.values,
        "DrawdownPct": pd.Series(drawdown_pct).fillna(0).values,
        "ReturnPct": pd.Series(return_pct).fillna(0).values
    })
    max_dd = float(curve["DrawdownPct"].max()) if not curve.empty else 0.0
    return curve, round(max_dd, 2)


def compute_streaks(results):
    max_win_streak = 0
    max_loss_streak = 0
    current_win = 0
    current_loss = 0

    for r in results:
        if r == "WIN":
            current_win += 1
            current_loss = 0
        elif r == "LOSS":
            current_loss += 1
            current_win = 0
        else:
            current_win = 0
            current_loss = 0
        max_win_streak = max(max_win_streak, current_win)
        max_loss_streak = max(max_loss_streak, current_loss)

    return max_win_streak, max_loss_streak


def compute_trade_statistics(trades_df, initial_capital=100000):
    if trades_df.empty:
        return {
            "profit_factor": 0.0,
            "avg_win": 0.0,
            "avg_loss": 0.0,
            "expectancy": 0.0,
            "winning_streak": 0,
            "losing_streak": 0,
            "t1_hit_rate": 0.0,
            "t2_hit_rate": 0.0,
            "t3_hit_rate": 0.0,
            "profitability_score": 0,
            "sharpe_ratio": 0.0
        }

    pnl = pd.to_numeric(trades_df["PnL"], errors="coerce").fillna(0)
    gross_profit = pnl[pnl > 0].sum()
    gross_loss = abs(pnl[pnl < 0].sum())
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (999.0 if gross_profit > 0 else 0.0)

    wins = pnl[pnl > 0]
    losses = pnl[pnl < 0]
    avg_win = wins.mean() if not wins.empty else 0.0
    avg_loss = abs(losses.mean()) if not losses.empty else 0.0

    win_rate = (len(wins) / len(pnl)) * 100 if len(pnl) else 0.0
    expectancy = ((win_rate / 100) * avg_win) - (((100 - win_rate) / 100) * avg_loss)

    results = trades_df["Result"].astype(str).tolist() if "Result" in trades_df.columns else []
    winning_streak, losing_streak = compute_streaks(results)

    t1_hit_rate = float((trades_df.get("T1_Hit", pd.Series(dtype=bool)) == True).mean() * 100) if "T1_Hit" in trades_df.columns else 0.0
    t2_hit_rate = float((trades_df.get("T2_Hit", pd.Series(dtype=bool)) == True).mean() * 100) if "T2_Hit" in trades_df.columns else 0.0
    t3_hit_rate = float((trades_df.get("T3_Hit", pd.Series(dtype=bool)) == True).mean() * 100) if "T3_Hit" in trades_df.columns else 0.0

    equity_curve_df, _ = compute_equity_curve_from_trades(trades_df, initial_capital=initial_capital)
    sharpe_ratio = 0.0
    if not equity_curve_df.empty and "ReturnPct" in equity_curve_df.columns:
        returns = pd.to_numeric(equity_curve_df["ReturnPct"], errors="coerce").fillna(0)
        if returns.std() and returns.std() > 0:
            sharpe_ratio = float((returns.mean() / returns.std()) * np.sqrt(len(returns)))

    profitability_score = 50
    if profit_factor >= 2:
        profitability_score += 20
    elif profit_factor >= 1.5:
        profitability_score += 10
    elif profit_factor < 1.2:
        profitability_score -= 10
    if expectancy > 0:
        profitability_score += 15
    if win_rate >= 55:
        profitability_score += 10
    if avg_win > avg_loss:
        profitability_score += 10

    profitability_score = max(0, min(100, profitability_score))

    return {
        "profit_factor": round(profit_factor, 2) if profit_factor != 999.0 else 999.0,
        "avg_win": round(float(avg_win), 2),
        "avg_loss": round(float(avg_loss), 2),
        "expectancy": round(float(expectancy), 2),
        "winning_streak": int(winning_streak),
        "losing_streak": int(losing_streak),
        "t1_hit_rate": round(t1_hit_rate, 2),
        "t2_hit_rate": round(t2_hit_rate, 2),
        "t3_hit_rate": round(t3_hit_rate, 2),
        "profitability_score": int(profitability_score),
        "sharpe_ratio": round(sharpe_ratio, 2)
    }


def fallback_ema_backtest(df, symbol="", timeframe_label="", cost_bps=5.0):
    """Transparent fallback when the strict signal engine produces no trades.

    Uses closed-bar EMA trend/pullback signals with ATR-based exits. This is
    explicitly labelled as a fallback in the trade log; it never fabricates data.
    """
    if df is None or df.empty or not {"Open", "High", "Low", "Close"}.issubset(df.columns):
        return pd.DataFrame()
    work = df.copy()
    if not {"EMA20", "EMA50", "RSI", "ATR"}.issubset(work.columns):
        work = add_indicators(work)
    work.index = pd.to_datetime(work.index, errors="coerce")
    work = work[~work.index.isna()].replace([np.inf, -np.inf], np.nan)
    needed = ["Open", "High", "Low", "Close", "EMA20", "EMA50", "RSI", "ATR"]
    work = work.dropna(subset=needed)
    if len(work) < 35:
        return pd.DataFrame()

    trades = []
    i = 1
    while i < len(work) - 2:
        prev, cur = work.iloc[i - 1], work.iloc[i]
        bullish_cross = prev["EMA20"] <= prev["EMA50"] and cur["EMA20"] > cur["EMA50"]
        bearish_cross = prev["EMA20"] >= prev["EMA50"] and cur["EMA20"] < cur["EMA50"]
        bullish_pullback = (cur["EMA20"] > cur["EMA50"] and prev["Close"] < prev["EMA20"] and cur["Close"] >= cur["EMA20"] and 45 <= cur["RSI"] <= 70)
        bearish_pullback = (cur["EMA20"] < cur["EMA50"] and prev["Close"] > prev["EMA20"] and cur["Close"] <= cur["EMA20"] and 30 <= cur["RSI"] <= 55)
        side = "BUY" if (bullish_cross or bullish_pullback) else ("SELL" if (bearish_cross or bearish_pullback) else None)
        if side is None:
            i += 1
            continue

        entry_i = i + 1
        entry = float(work.iloc[entry_i]["Open"])
        atr = float(cur["ATR"])
        if not np.isfinite(atr) or atr <= 0 or not np.isfinite(entry):
            i += 1
            continue
        risk = 1.5 * atr
        target = 2.0 * atr
        sl = entry - risk if side == "BUY" else entry + risk
        tp = entry + target if side == "BUY" else entry - target
        future = work.iloc[entry_i:min(entry_i + 11, len(work))]
        if future.empty:
            break
        exit_price, result, exit_i = None, "TIME EXIT", entry_i
        for j, (_, bar) in enumerate(future.iterrows()):
            exit_i = entry_i + j
            if side == "BUY":
                if float(bar["Low"]) <= sl:
                    exit_price, result = sl, "LOSS"
                    break
                if float(bar["High"]) >= tp:
                    exit_price, result = tp, "WIN"
                    break
            else:
                if float(bar["High"]) >= sl:
                    exit_price, result = sl, "LOSS"
                    break
                if float(bar["Low"]) <= tp:
                    exit_price, result = tp, "WIN"
                    break
        if exit_price is None:
            exit_price = float(future.iloc[-1]["Close"])
            result = "WIN" if ((exit_price > entry) if side == "BUY" else (exit_price < entry)) else "LOSS"
        gross = (exit_price - entry) if side == "BUY" else (entry - exit_price)
        cost = (abs(entry) + abs(exit_price)) * (float(cost_bps) / 10000.0)
        pnl = round(gross - cost, 2)
        trades.append({
            "Date": pd.to_datetime(work.index[i]).strftime("%d-%m-%Y"),
            "Time": pd.to_datetime(work.index[i]).strftime("%H:%M:%S"),
            "Symbol": symbol, "Timeframe": timeframe_label,
            "Signal": side, "Entry": round(entry, 2), "SL": round(sl, 2),
            "T1": round(tp, 2), "T2": np.nan, "T3": np.nan,
            "Exit": round(exit_price, 2), "Result": result, "PnL": pnl,
            "T1_Hit": result == "WIN", "T2_Hit": False, "T3_Hit": False,
            "Method": "EMA trend/pullback fallback",
            "RSI": round(float(cur.get("RSI", np.nan)), 2),
            "ADX": round(float(cur.get("ADX", np.nan)), 2) if pd.notna(cur.get("ADX", np.nan)) else np.nan,
            "EMA_Aligned": bool((cur.get("EMA20", 0) > cur.get("EMA50", 0)) if side == "BUY" else (cur.get("EMA20", 0) < cur.get("EMA50", 0)))
        })
        i = max(i + 1, exit_i + 1)
    return pd.DataFrame(trades)


def simple_backtest(df, symbol="", timeframe_label="", option_metrics=None, news_info=None, cost_bps=None):
    """Causal same-timeframe backtest with next-bar fills and staged ATR exits.

    Current-day PCR/option-chain values and fabricated MTF alignment are never
    passed into historical candles. Stop is checked before targets when OHLC
    cannot reveal intrabar order; this is the conservative assumption.
    """
    if df is None or df.empty or not {"Open", "High", "Low", "Close"}.issubset(df.columns):
        return 0, 0, 0, 0.0, pd.DataFrame()
    work = df.copy()
    required_cols = [
        "Open", "High", "Low", "Close", "EMA20", "EMA50", "EMA200", "VWAP", "RSI",
        "MACD", "SignalLine", "ATR", "ADX", "SuperTrendDirection", "Volume_Spike"
    ]
    if any(col not in work.columns for col in required_cols):
        try:
            work = add_indicators(work)
        except Exception as exc:
            log_app_error("backtest_indicator_rebuild", exc)
            return 0, 0, 0, 0.0, pd.DataFrame()
    if any(col not in work.columns for col in required_cols):
        return 0, 0, 0, 0.0, pd.DataFrame()

    work.index = pd.to_datetime(work.index, errors="coerce")
    work = work[~work.index.isna()].copy()
    work = work.replace([np.inf, -np.inf], np.nan)
    work = work.dropna(subset=["Open", "High", "Low", "Close", "EMA20", "EMA50", "EMA200", "RSI", "MACD", "SignalLine", "ATR", "ADX"])
    if len(work) < 70:
        return 0, 0, 0, 0.0, pd.DataFrame()

    _cost_bps = _backtest_cost_bps() if cost_bps is None else max(0.0, float(cost_bps))
    trades = []
    # EMA50 and the signal structure need a meaningful warm-up window.
    for i in range(55, len(work) - 10):
        # analyze_signal only needs the current/prior bar, recent 20-bar levels,
        # recent HA candles and already-computed indicators. A rolling 250-bar
        # view avoids repeatedly copying an ever-growing history (O(n^2)).
        mini_df = work.iloc[max(0, i - 249):i + 1]
        latest = mini_df.iloc[-1]
        # Do not inject the current option chain or synthetic 4/4 MTF alignment
        # into historical observations; those values were not known then.
        historical_news = news_info if isinstance(news_info, dict) else {"allow_trade": True, "message": "No historical news replay"}
        analysis = analyze_signal(
            mini_df,
            htf_bias=None,
            timeframe_label=timeframe_label if timeframe_label else "1d",
            backtest_win_rate=0.0,
            mtf_bull_count=0,
            mtf_bear_count=0,
            mtf_available_count=0,
            option_metrics=None,
            news_info=historical_news,
            backtest_trade_count=0,
            backtest_is_comparable=False,
            use_institutional=True,
            benchmark_df=None,
        )
        if analysis["signal_text"] not in ("STRONG BUY", "STRONG SELL") and not (
                not STRICT_TRADE_ONLY_STRONG and analysis["signal_text"] in ("BUY", "SELL")):
            continue

        future = work.iloc[i + 1:i + 11]
        if future.empty:
            continue
        # A completed-bar signal is filled at the next candle OPEN.
        entry = float(future.iloc[0]["Open"])
        atr_value = float(analysis.get("atr") or 0.0)
        if not np.isfinite(entry) or entry <= 0 or not np.isfinite(atr_value) or atr_value <= 0:
            continue
        risk = max(atr_value, entry * 0.001, 0.01)
        side = "BUY" if analysis["signal_type"] == "buy" else "SELL"
        is_long = side == "BUY"
        sl = entry - risk if is_long else entry + risk
        t1 = entry + 2*risk if is_long else entry - 2*risk
        t2 = entry + 3*risk if is_long else entry - 3*risk
        t3 = entry + 4*risk if is_long else entry - 4*risk
        trail = sl
        trail_gap = max(1.0 * atr_value, entry * 0.0005, 0.01)
        remaining = 1.0
        realized_points = 0.0
        t1_hit = t2_hit = t3_hit = False
        exit_reason = "TIME EXIT"
        exit_time = future.index[-1]
        final_exit_price = float(future.iloc[-1]["Close"])

        for bar_time, bar in future.iterrows():
            op = float(bar["Open"]); hi = float(bar["High"]); lo = float(bar["Low"]); cl = float(bar["Close"])
            effective_stop = max(sl, trail) if is_long else min(sl, trail)
            stop_hit = (lo <= effective_stop) if is_long else (hi >= effective_stop)
            if stop_hit:
                # If a candle gaps through the stop, assume the worse OPEN fill.
                fill = min(op, effective_stop) if is_long else max(op, effective_stop)
                realized_points += ((fill - entry) if is_long else (entry - fill)) * remaining
                final_exit_price = float(fill)
                remaining = 0.0
                exit_reason = "STOP / TRAILING STOP"
                exit_time = bar_time
                break

            # Process targets in sequence. If several are crossed in one candle,
            # stop has priority; the scale-outs are applied at their target prices.
            target_sequence = [
                ("T1", t1, 0.34),
                ("T2", t2, 0.33),
                ("T3", t3, 1.00),
            ]
            for label, target, fraction in target_sequence:
                flag_already_hit = {"T1": t1_hit, "T2": t2_hit, "T3": t3_hit}[label]
                target_hit = (hi >= target) if is_long else (lo <= target)
                if flag_already_hit or not target_hit or remaining <= 0:
                    continue
                qty_exit = remaining if label == "T3" else min(remaining, fraction)
                realized_points += ((target - entry) if is_long else (entry - target)) * qty_exit
                remaining -= qty_exit
                if label == "T1":
                    t1_hit = True
                    trail = max(trail, entry) if is_long else min(trail, entry)
                elif label == "T2":
                    t2_hit = True
                    trail = max(trail, t1) if is_long else min(trail, t1)
                else:
                    t3_hit = True
                    final_exit_price = float(target)
                    exit_reason = "T3 FINAL EXIT"
                    exit_time = bar_time
                if remaining <= 1e-9:
                    remaining = 0.0
                    break
            if remaining <= 0:
                break

            # Close-based dynamic trailing is applied for the NEXT bar, avoiding
            # using a bar's final close to stop out earlier inside that same bar.
            if t1_hit:   # trail only after T1, consistent with the live paper engine
                dynamic_trail = cl - trail_gap if is_long else cl + trail_gap
                trail = max(trail, dynamic_trail) if is_long else min(trail, dynamic_trail)

        if remaining > 0:
            last_bar = future.iloc[-1]
            last_close = float(last_bar["Close"])
            realized_points += ((last_close - entry) if is_long else (entry - last_close)) * remaining
            final_exit_price = last_close
            exit_time = future.index[-1]
            exit_reason = "TIME EXIT"
            remaining = 0.0

        gross_points = realized_points
        # Round-trip cost: entry + exit, each side charged _cost_bps of the traded price.
        cost_points = (entry + float(final_exit_price)) * _cost_bps / 1e4
        realized_points = gross_points - cost_points
        result = "WIN" if realized_points > 0 else "LOSS" if realized_points < 0 else "BREAKEVEN"
        trades.append({
            "Date": pd.to_datetime(work.index[i]).strftime("%d-%m-%Y"),
            "Time": pd.to_datetime(work.index[i]).strftime("%H:%M:%S"),
            "Symbol": symbol, "Timeframe": timeframe_label,
            "Signal": side, "Entry": round(entry, 2), "SL": round(sl, 2),
            "T1": round(t1, 2), "T2": round(t2, 2), "T3": round(t3, 2),
            "Exit": round(float(final_exit_price), 2),
            "Result": result, "PnL": round(realized_points, 2),
            "GrossPnL": round(gross_points, 2), "CostPoints": round(cost_points, 2),
            "T1_Hit": t1_hit, "T2_Hit": t2_hit, "T3_Hit": t3_hit,
            "ExitReason": exit_reason,
            "ExitTime": pd.to_datetime(exit_time).strftime("%d-%m-%Y %H:%M:%S") if pd.notna(exit_time) else "",
            "ExitModel": "Next-open fill; 34/33/remainder scale-out; conservative stop-first OHLC",
            # Entry-bar diagnostics are retained for the AI trainer. These are
            # historical features known at signal time, not post-entry values.
            "RSI": round(float(latest.get("RSI", np.nan)), 2),
            "ADX": round(float(latest.get("ADX", np.nan)), 2),
            "EMA_Aligned": bool((latest.get("EMA20", 0) > latest.get("EMA50", 0)) if side == "BUY" else (latest.get("EMA20", 0) < latest.get("EMA50", 0))),
            "MACD_Hist": round(float(latest.get("MACD", 0) - latest.get("SignalLine", 0)), 5),
            "Volume_Spike": bool(latest.get("Volume_Spike", False))
        })

    trades_df = pd.DataFrame(trades)
    # If the composite engine has no completed sample, expose a separate,
    # explicitly labelled EMA fallback. The UI does not call that its win chance.
    if trades_df.empty:
        trades_df = fallback_ema_backtest(work, symbol, timeframe_label)
    total = len(trades_df)
    wins = int((trades_df["Result"] == "WIN").sum()) if total else 0
    losses = int((trades_df["Result"] == "LOSS").sum()) if total else 0
    win_rate = (wins / total * 100.0) if total else 0.0
    return wins, losses, total, round(win_rate, 2), trades_df


def walk_forward_validation(df, symbol="", timeframe_label="", option_metrics=None, news_info=None):
    """Chronological walk-forward report; fallback EMA folds are labelled and excluded from composite averages."""
    try:
        if df.empty or len(df) < 150:
            return {"folds": 0, "validated_folds": 0, "avg_win_rate": None, "avg_profit_factor": None, "avg_expectancy": None,
                    "table": pd.DataFrame(),
                    "message": f"Walk-forward needs at least 150 candles; only {0 if df is None else len(df)} are available for this symbol/timeframe."}
        # Walk-forward is an interactive report, not a full-history batch job.
        # Bound its workload so long 1m histories cannot freeze the Streamlit run.
        df = df.tail(1200).copy()

        fold_results = []
        total_len = len(df)
        train_size = int(total_len * 0.6)
        test_size = max(int(total_len * 0.2), 60)      # a test window needs enough bars to contain signals
        if train_size + test_size > total_len:
            train_size = max(55, total_len - test_size)
        start = 0
        fold_no = 1
        while (start + train_size + test_size) <= total_len:
            test_start = start + train_size
            test_end = test_start + test_size
            # Include 55 prior candles only as indicator/warm-up context. The
            # evaluator starts at index 55, so its first eligible signal is the
            # first candle in this fold's test window, not in the warm-up window.
            warmup_start = max(0, test_start - 55)
            test_with_warmup = df.iloc[warmup_start:test_end].copy()
            wins, losses, total, win_rate, trades_df = simple_backtest(
                test_with_warmup, symbol=symbol, timeframe_label=timeframe_label,
                option_metrics=None,
                news_info={"allow_trade": True, "message": "Historical news not replayed", "events": []},
            )
            stats = compute_trade_statistics(trades_df)
            is_fallback = not trades_df.empty and "Method" in trades_df.columns
            fold_results.append({
                "Fold": fold_no,
                "TestStart": str(test_with_warmup.index[55].date()) if len(test_with_warmup) > 55 else "N/A",
                "TestEnd": str(test_with_warmup.index[-1].date()) if not test_with_warmup.empty else "N/A",
                "Trades": total,
                "Wins": wins,
                "Losses": losses,
                "WinRate": win_rate if total else np.nan,
                "ProfitFactor": stats["profit_factor"] if total else np.nan,
                "Expectancy": stats["expectancy"] if total else np.nan,
                "Method": "EMA fallback — not comparable" if is_fallback else "Composite signal engine" if total else "No completed trades",
            })
            fold_no += 1
            start += test_size

        result_df = pd.DataFrame(fold_results)
        valid = result_df[result_df["Method"] == "Composite signal engine"].copy()
        if valid.empty:
            return {"folds": len(result_df), "validated_folds": 0, "avg_win_rate": None,
                    "avg_profit_factor": None, "avg_expectancy": None, "table": result_df,
                    "message": "The composite engine produced no completed trades inside the test windows "
                               f"({total_len} bars analysed). Use a lower timeframe or more history; "
                               "EMA-fallback folds are shown but excluded from the averages."}
        return {
            "folds": len(result_df),
            "validated_folds": len(valid),
            "avg_win_rate": round(float(valid["WinRate"].mean()), 2),
            "avg_profit_factor": round(float(valid["ProfitFactor"].replace(999.0, 5.0).mean()), 2),
            "avg_expectancy": round(float(valid["Expectancy"].mean()), 2),
            "table": result_df,
        }
    except Exception as exc:
        log_app_error("walk_forward_validation", exc)
        return {"folds": 0, "validated_folds": 0, "avg_win_rate": None,
                "avg_profit_factor": None, "avg_expectancy": None, "table": pd.DataFrame()}


# =========================================================
# REPORTS / ANALYTICS
# =========================================================
def _period_summary(closed, key_name, key_series):
    """Aggregate closed paper trades into one row per period (full history, not just 'now')."""
    cols = [key_name, "TotalTrades", "Wins", "Losses", "RealizedPnL", "WinRate"]
    if closed is None or closed.empty:
        return pd.DataFrame(columns=cols)
    work = closed.copy()
    work["_k"] = key_series
    work["_pnl"] = pd.to_numeric(work["PnL"], errors="coerce").fillna(0.0)
    work = work[work["_k"].notna()]
    rows = []
    for k, g in work.groupby("_k"):
        total = len(g)
        wins = int((g["_pnl"] > 0).sum())
        losses = int((g["_pnl"] < 0).sum())
        rows.append({key_name: k, "TotalTrades": total, "Wins": wins, "Losses": losses,
                     "RealizedPnL": round(float(g["_pnl"].sum()), 2),
                     "WinRate": round(wins / total * 100, 2) if total else 0.0})
    out = pd.DataFrame(rows, columns=cols)
    return out.sort_values(key_name, ascending=False).reset_index(drop=True)


def _write_if_changed(df, path):
    try:
        if db_exists(path):
            old = db_read(path)
            if list(old.columns) == list(df.columns) and len(old) == len(df) and \
               old.astype(str).reset_index(drop=True).equals(df.astype(str).reset_index(drop=True)):
                return   # nothing changed: do not rewrite on every Streamlit rerun
    except Exception:
        pass
    safe_write_csv(df, path)


def update_daily_summary():
    init_daily_summary()
    closed = _closed_with_exit_dt(load_journal())
    key = closed["ExitDT"].dt.strftime("%Y-%m-%d") if not closed.empty else None
    _write_if_changed(_period_summary(closed, "Date", key), DAILY_SUMMARY_FILE)


def update_weekly_summary():
    init_weekly_summary()
    closed = _closed_with_exit_dt(load_journal())
    key = closed["ExitDT"].dt.strftime("%G-W%V") if not closed.empty else None
    _write_if_changed(_period_summary(closed, "WeekKey", key), WEEKLY_SUMMARY_FILE)


def update_monthly_summary():
    init_monthly_summary()
    closed = _closed_with_exit_dt(load_journal())
    key = closed["ExitDT"].dt.strftime("%Y-%m") if not closed.empty else None
    _write_if_changed(_period_summary(closed, "MonthKey", key), MONTHLY_SUMMARY_FILE)


def backtest_period_summary(trades_df, freq):
    """Simulated P&L by day / ISO week / month from the backtest log (clearly NOT the paper account)."""
    cols = ["Period", "Trades", "Wins", "Losses", "PnL (points)", "WinRate"]
    if trades_df is None or trades_df.empty or "PnL" not in trades_df.columns or "Date" not in trades_df.columns:
        return pd.DataFrame(columns=cols)
    d = pd.to_datetime(trades_df["Date"], format="%d-%m-%Y", errors="coerce")
    fmt = {"D": "%Y-%m-%d", "W": "%G-W%V", "M": "%Y-%m"}[freq]
    pnl = pd.to_numeric(trades_df["PnL"], errors="coerce").fillna(0.0)
    tmp = pd.DataFrame({"Period": d.dt.strftime(fmt), "PnL": pnl}).dropna()
    rows = []
    for k, g in tmp.groupby("Period"):
        wins = int((g["PnL"] > 0).sum()); losses = int((g["PnL"] < 0).sum())
        rows.append({"Period": k, "Trades": len(g), "Wins": wins, "Losses": losses,
                     "PnL (points)": round(float(g["PnL"].sum()), 2), "WinRate": round(wins / len(g) * 100, 2)})
    return pd.DataFrame(rows, columns=cols).sort_values("Period", ascending=False).reset_index(drop=True)


def csv_download_button(label, df, file_name, key):
    """Always-visible CSV export; disabled with an explanation when there is nothing to export."""
    has_rows = isinstance(df, pd.DataFrame) and not df.empty
    st.download_button(label, data=(df.to_csv(index=False).encode("utf-8") if has_rows else b""),
                       file_name=file_name, mime="text/csv", key=key, disabled=not has_rows,
                       use_container_width=True, help=None if has_rows else "Nothing to export yet.")


def symbol_wise_performance(journal_df):
    if journal_df.empty:
        return pd.DataFrame()
    df = journal_df[journal_df["Status"] == "CLOSED"].copy()
    if df.empty:
        return pd.DataFrame()
    df["PnL"] = pd.to_numeric(df["PnL"], errors="coerce").fillna(0)
    grouped = df.groupby("Symbol").agg(
        Trades=("Symbol", "count"),
        TotalPnL=("PnL", "sum"),
        Wins=("PnL", lambda x: (x > 0).sum()),
        Losses=("PnL", lambda x: (x <= 0).sum())
    ).reset_index()
    grouped["WinRate"] = np.where(grouped["Trades"] > 0, grouped["Wins"] / grouped["Trades"] * 100, 0)
    return grouped.sort_values("TotalPnL", ascending=False)


def timeframe_wise_performance(journal_df):
    if journal_df.empty:
        return pd.DataFrame()
    df = journal_df[journal_df["Status"] == "CLOSED"].copy()
    if df.empty:
        return pd.DataFrame()
    df["PnL"] = pd.to_numeric(df["PnL"], errors="coerce").fillna(0)
    grouped = df.groupby("Timeframe").agg(
        Trades=("Timeframe", "count"),
        TotalPnL=("PnL", "sum"),
        Wins=("PnL", lambda x: (x > 0).sum()),
        Losses=("PnL", lambda x: (x <= 0).sum())
    ).reset_index()
    grouped["WinRate"] = np.where(grouped["Trades"] > 0, grouped["Wins"] / grouped["Trades"] * 100, 0)
    return grouped.sort_values("WinRate", ascending=False)


def best_worst_time_of_day(backtest_trades_df):
    if backtest_trades_df.empty or "Time" not in backtest_trades_df.columns:
        return None, None, pd.DataFrame()
    df = backtest_trades_df.copy()
    df["Hour"] = pd.to_datetime(df["Time"], format="%H:%M:%S", errors="coerce").dt.hour
    df["PnL"] = pd.to_numeric(df["PnL"], errors="coerce").fillna(0)
    grp = df.groupby("Hour").agg(Trades=("Hour", "count"), AvgPnL=("PnL", "mean"), TotalPnL=("PnL", "sum")).reset_index()
    if grp.empty:
        return None, None, grp
    best = grp.sort_values("AvgPnL", ascending=False).iloc[0]
    worst = grp.sort_values("AvgPnL", ascending=True).iloc[0]
    return best, worst, grp


# =========================================================
# UPSTOX MARKET-DATA PROVIDER (OAuth + V3 REST; no order placement)
# =========================================================
UPSTOX_API_BASE = "https://api.upstox.com"
UPSTOX_INSTRUMENT_MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"


def upstox_exchange_authorization_code(client_id, client_secret, redirect_uri, auth_code):
    """Exchange a single-use Upstox OAuth authorization code for a session token."""
    payload = {
        "code": str(auth_code or "").strip(),
        "client_id": str(client_id or "").strip(),
        "client_secret": str(client_secret or "").strip(),
        "redirect_uri": str(redirect_uri or "").strip(),
        "grant_type": "authorization_code",
    }
    if not all(payload.values()):
        return None, "Client ID, Client Secret, Redirect URI and authorization code are required."
    try:
        response = requests.post(
            f"{UPSTOX_API_BASE}/v2/login/authorization/token",
            headers={"accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
            data=payload, timeout=15,
        )
        body = response.json() if response.content else {}
        if response.status_code != 200 or not body.get("access_token"):
            message = body.get("errors") or body.get("message") or f"HTTP {response.status_code}"
            return None, f"Upstox token exchange failed: {message}"
        return str(body["access_token"]), "Upstox authorization successful. Token is held in this app session only."
    except Exception as exc:
        return None, f"Upstox authorization request failed: {type(exc).__name__}: {exc}"


@st.cache_data(max_entries=32, ttl=86400, show_spinner=False)
def fetch_upstox_instrument_master():
    """Load Upstox's official daily BOD JSON instrument master; no manual upload."""
    response = requests.get(UPSTOX_INSTRUMENT_MASTER_URL, timeout=25)
    response.raise_for_status()
    raw = response.content
    if raw[:2] == bytes((0x1f, 0x8b)):
        raw = gzip.decompress(raw)
    rows = json.loads(raw.decode("utf-8"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("Upstox instrument master was empty or had an unexpected format")
    return rows


def resolve_upstox_instrument_key(symbol_name):
    """Resolve selected dashboard symbol against Upstox instrument_key master."""
    symbol = str(symbol_name or "").strip().upper()
    index_aliases = {
        "NIFTY": ("NSE_INDEX", {"NIFTY 50", "NIFTY"}),
        "BANKNIFTY": ("NSE_INDEX", {"NIFTY BANK", "BANK NIFTY"}),
        "SENSEX": ("BSE_INDEX", {"SENSEX", "S&P BSE SENSEX"}),
    }
    try:
        rows = fetch_upstox_instrument_master()
        if symbol in index_aliases:
            segment, aliases = index_aliases[symbol]
            for row in rows:
                if str(row.get("segment", "")).upper() == segment and str(row.get("instrument_type", "")).upper() == "INDEX":
                    candidates = {str(row.get(k, "")).strip().upper() for k in ("trading_symbol", "short_name", "name")}
                    if candidates & aliases:
                        return str(row.get("instrument_key") or "") or None
        else:
            for row in rows:
                if (str(row.get("segment", "")).upper() == "NSE_EQ"
                        and str(row.get("instrument_type", "")).upper() == "EQ"
                        and str(row.get("trading_symbol", "")).strip().upper() == symbol):
                    return str(row.get("instrument_key") or "") or None
    except Exception as exc:
        log_app_error("upstox_instrument_master", f"{type(exc).__name__}: {exc}")
    return None


def upstox_headers(access_token):
    return {"Accept": "application/json", "Content-Type": "application/json",
            "Authorization": f"Bearer {str(access_token or '').strip()}"}


def _upstox_candles_to_frame(candles):
    """Normalize Upstox V3 candle arrays into the dashboard's OHLCV schema."""
    if not candles:
        return pd.DataFrame()
    frame = pd.DataFrame(candles)
    if frame.shape[1] < 6:
        return pd.DataFrame()
    frame = frame.iloc[:, :7]
    frame.columns = ["Datetime", "Open", "High", "Low", "Close", "Volume", "OpenInterest"][:frame.shape[1]]
    frame["Datetime"] = pd.to_datetime(frame["Datetime"], errors="coerce")
    if getattr(frame["Datetime"].dt, "tz", None) is not None:
        frame["Datetime"] = frame["Datetime"].dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    frame = frame.dropna(subset=["Datetime"]).set_index("Datetime").sort_index()
    for col in ("Open", "High", "Low", "Close", "Volume"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.dropna(subset=["Open", "High", "Low", "Close"])
    frame["Volume"] = frame["Volume"].fillna(0)
    if "OpenInterest" in frame.columns:
        frame["OpenInterest"] = pd.to_numeric(frame["OpenInterest"], errors="coerce")
    return frame[~frame.index.duplicated(keep="last")]


def _upstox_flag_auth_failure(response):
    """Upstox access tokens expire daily; a 401 must surface as 'log in again', not as empty data."""
    if getattr(response, "status_code", None) == 401:
        st.session_state.pop("upstox_access_token", None)
        st.session_state["upstox_token_expired"] = True
        return True
    return False


def fetch_upstox_candles(access_token, instrument_key, timeframe):
    """Fetch prior history plus today's candles using Upstox Historical/Intraday V3."""
    if not str(access_token or "").strip() or not str(instrument_key or "").strip():
        return pd.DataFrame()
    tf = str(timeframe).lower()
    if tf in ("1m", "3m", "5m", "10m", "15m", "30m"):
        unit, interval = "minutes", {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15, "30m": 30}[tf]
        days = 28 if interval <= 15 else 85
    elif tf == "1h":
        unit, interval, days = "hours", 1, 85
    else:
        unit, interval, days = "days", 1, 365
    today = pd.Timestamp.now(tz="Asia/Kolkata").date()
    yesterday = today - pd.Timedelta(days=1)
    from_date = today - pd.Timedelta(days=days)
    encoded_key = quote(str(instrument_key), safe="")
    headers = upstox_headers(access_token)
    frames = []
    # Historical endpoint supplies completed prior sessions. The V3 docs specify
    # the separate intraday endpoint for the current trading day.
    historical_url = (f"{UPSTOX_API_BASE}/v3/historical-candle/{encoded_key}/"
                      f"{unit}/{interval}/{yesterday.isoformat()}/{from_date.isoformat()}")
    try:
        hist_response = requests.get(historical_url, headers=headers, timeout=18)
        if hist_response.status_code == 200:
            hist_candles = (hist_response.json().get("data") or {}).get("candles") or []
            hist_frame = _upstox_candles_to_frame(hist_candles)
            if not hist_frame.empty:
                frames.append(hist_frame)
        else:
            _upstox_flag_auth_failure(hist_response)
            log_app_error("upstox_historical_candles", f"HTTP {hist_response.status_code}: {hist_response.text[:300]}")
    except Exception as exc:
        log_app_error("upstox_historical_candles", f"{type(exc).__name__}: {exc}")

    intraday_url = (f"{UPSTOX_API_BASE}/v3/historical-candle/intraday/{encoded_key}/"
                    f"{unit}/{interval}")
    try:
        live_response = requests.get(intraday_url, headers=headers, timeout=12)
        if live_response.status_code == 200:
            live_candles = (live_response.json().get("data") or {}).get("candles") or []
            live_frame = _upstox_candles_to_frame(live_candles)
            if not live_frame.empty:
                frames.append(live_frame)
        else:
            _upstox_flag_auth_failure(live_response)
            log_app_error("upstox_intraday_candles", f"HTTP {live_response.status_code}: {live_response.text[:300]}")
    except Exception as exc:
        log_app_error("upstox_intraday_candles", f"{type(exc).__name__}: {exc}")

    if not frames:
        return pd.DataFrame()
    combined = pd.concat(frames).sort_index()
    return combined[~combined.index.duplicated(keep="last")]


def fetch_upstox_ltp(access_token, instrument_key):
    """Fetch current LTP snapshot from Upstox Market Quote V3."""
    if not str(access_token or "").strip() or not str(instrument_key or "").strip():
        return None
    try:
        response = requests.get(
            f"{UPSTOX_API_BASE}/v3/market-quote/ltp",
            headers=upstox_headers(access_token), params={"instrument_key": instrument_key}, timeout=8,
        )
        if response.status_code != 200:
            _upstox_flag_auth_failure(response)
            log_app_error("upstox_ltp", f"HTTP {response.status_code}: {response.text[:250]}")
            return None
        data = (response.json().get("data") or {})
        for item in data.values():
            value = item.get("last_price") if isinstance(item, dict) else None
            if value is not None and float(value) > 0:
                return float(value)
    except Exception as exc:
        log_app_error("upstox_ltp", f"{type(exc).__name__}: {exc}")
    return None


@st.cache_data(ttl=60, show_spinner=False)
def fetch_india_vix():
    """India VIX from Yahoo (^INDIAVIX, no login needed): latest value and % change against the previous close. Returns dict or None. Never raises."""
    try:
        fr, err = _yahoo_chart_api_frame("^INDIAVIX", "1d", "10d")
        if fr is None or fr.empty or len(fr) < 2:
            return None
        c = pd.to_numeric(fr["Close"], errors="coerce").dropna()
        if len(c) < 2:
            return None
        last, prev = float(c.iloc[-1]), float(c.iloc[-2])
        if not (last > 0 and prev > 0):
            return None
        return {"ltp": last, "prev": prev, "pct": (last / prev - 1.0) * 100.0, "asof": ts_to_ist_text(pd.Timestamp(c.index[-1])), "source": "Yahoo ^INDIAVIX (daily bar vs previous close)"}
    except Exception as exc:
        log_app_error("india_vix", f"{type(exc).__name__}: {exc}")
        return None


def iv_crush_active():
    """(True, text) when India VIX is down by more than the set % today (option premiums are deflating: buying options is a bad idea)."""
    try:
        v = fetch_india_vix()
        lim = float(st.session_state.get("vix_crush_pct", 2.5))
        if v and v["pct"] <= -lim:
            return True, f"IV Crush - Avoid Buying: India VIX {v['ltp']:.2f} is {v['pct']:+.2f}% today (limit -{lim:g}%)."
    except Exception:
        pass
    return False, ""


# =========================================================
# TELEGRAM
# =========================================================
def send_telegram_alert(token, chat_id, message):
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {"chat_id": chat_id, "text": message}
        response = requests.post(url, data=payload, timeout=10)
        return response.status_code == 200
    except Exception as e:
        log_app_error("send_telegram_alert", e)
        return False


# =========================================================
# MTF HELPERS
# =========================================================
def get_data_for_timeframe(data_source, selected, ticker, tf, angel_creds):
    if data_source == "Upstox":
        token = st.session_state.get("upstox_access_token", "")
        instrument_key = resolve_upstox_instrument_key(selected)
        if not instrument_key:
            return pd.DataFrame()
        return fetch_upstox_candles(token, instrument_key, tf)
    if data_source == "Yahoo":
        if tf == "1m":
            data = fetch_data(ticker, "1m", "7d")
        elif tf == "3m":
            data = fetch_data(ticker, "1m", "7d")
            if not data.empty:
                data = resample_ohlcv(data, "3min")
        elif tf == "5m":
            data = fetch_data(ticker, "5m", "30d")
        elif tf == "10m":
            data = fetch_data(ticker, "5m", "30d")
            if not data.empty:
                data = resample_ohlcv(data, "10min")
        elif tf == "15m":
            data = fetch_data(ticker, "15m", "30d")
        elif tf == "30m":
            data = fetch_data(ticker, "30m", "60d")
        elif tf == "1h":
            data = fetch_data(ticker, "60m", "90d")
        else:
            data = fetch_data(ticker, "1d", "1y")
        return data

    api_key, client_code, pin, totp_secret = angel_creds
    interval = map_angel_interval(tf)
    candles = get_angel_candles_cached(api_key, client_code, pin, totp_secret, selected, interval)
    data = candles_to_df(candles)
    if data.empty:
        return data
    if tf == "3m":
        data = resample_ohlcv(data, "3min")
    elif tf == "10m":
        data = resample_ohlcv(data, "10min")
    return data


_TF_FRAME_CACHE_TTL_SEC = 25


def get_tf_indicator_frame(data_source, selected, ticker, tf, angel_creds):
    """Fetch + add indicators for one timeframe, cached briefly in the session.

    The same 1m/3m/5m/15m frames were previously downloaded and re-indicated up to twice per
    refresh (once for the MTF table and again for the tiered alerts). One shared cached copy
    removes that duplicated work. Failed/empty fetches are cached only for a few seconds."""
    cache = st.session_state.get("tf_frame_cache")
    if not isinstance(cache, dict):
        cache = {}
        st.session_state["tf_frame_cache"] = cache
    key = (str(data_source), str(selected), str(tf), str(angel_creds[1]) if angel_creds else "")
    entry = cache.get(key)
    now_ts = pytime.time()
    if entry is not None:
        ttl = _TF_FRAME_CACHE_TTL_SEC if entry["frame"] is not None else 6
        if now_ts - entry["t"] <= ttl:
            return entry["frame"]
    frame = get_data_for_timeframe(data_source, selected, ticker, tf, angel_creds)
    if frame is None or frame.empty:
        result = None
    else:
        result = add_indicators(frame)
    cache[key] = {"t": now_ts, "frame": result}
    if len(cache) > 40:
        for old_key in sorted(cache, key=lambda k: cache[k]["t"])[:20]:
            cache.pop(old_key, None)
    return result


def get_mtf_setup_metrics(data_source, selected, ticker, tf, angel_creds):
    """Return real timeframe-specific EMA/RSI/ADX/relative-volume metrics."""
    result = {"timeframe": tf, "available": False, "ema9": np.nan, "ema21": np.nan,
              "ema50": np.nan, "rsi": np.nan, "adx": np.nan, "relative_volume": np.nan,
              "trend": "Unavailable"}
    try:
        frame = get_tf_indicator_frame(data_source, selected, ticker, tf, angel_creds)
        if frame is None or frame.empty:
            return result
        frame = frame.replace([np.inf, -np.inf], np.nan)
        if len(frame) < 25:
            return result
        row = frame.iloc[-1]
        for out_key, col in (("ema9", "EMA9"), ("ema21", "EMA21"), ("ema50", "EMA50"),
                             ("rsi", "RSI"), ("adx", "ADX"), ("relative_volume", "RelativeVolume")):
            result[out_key] = _safe_num(row.get(col))
        # Extra context for the stricter early alert (not used by the confirmed / strong tiers).
        result["close"] = _safe_num(row.get("Close"))
        result["vwap"] = _safe_num(row.get("VWAP"))
        try:
            result["adx_prev"] = _safe_num(frame["ADX"].iloc[-4])
        except Exception:
            result["adx_prev"] = np.nan
        result["available"] = all(np.isfinite(result[k]) for k in ("ema9", "ema21", "ema50", "rsi", "adx"))
        if result["available"]:
            result["trend"] = "Bullish" if result["ema9"] > result["ema21"] else "Bearish" if result["ema9"] < result["ema21"] else "Neutral"
        return result
    except Exception:
        return result


def apply_tiered_early_alerts(analysis, metrics_by_tf):
    """Apply user-defined 3m early, 3m+5m confirmed, and 3m+5m+15m strong stages."""
    m3, m5, m15 = (metrics_by_tf.get(tf, {}) for tf in ("3m", "5m", "15m"))
    valid = lambda m: bool(m.get("available"))
    def bullish(m): return valid(m) and m["ema9"] > m["ema21"]
    def bearish(m): return valid(m) and m["ema9"] < m["ema21"]
    def stacked_bull(m): return bullish(m) and m["ema21"] > m["ema50"]
    def stacked_bear(m): return bearish(m) and m["ema21"] < m["ema50"]
    r3 = _safe_num(m3.get("rsi")); a3 = _safe_num(m3.get("adx")); v3 = _safe_num(m3.get("relative_volume"))
    r5 = _safe_num(m5.get("rsi")); a5 = _safe_num(m5.get("adx")); v5 = _safe_num(m5.get("relative_volume"))
    # Early alert is deliberately a watch state, not an entry approval.
    # Stricter early alert (Settings, default ON): EMA9>EMA21 and RSI>50 fire constantly in sideways markets, so also
    # require price on the right side of VWAP and ADX that is rising from a non-flat level. A missing value never blocks.
    def _early_ok(m, side):
        try:
            if not bool(st.session_state.get("strict_early_alert", True)):
                return True
            c, vw = _safe_num(m.get("close")), _safe_num(m.get("vwap"))
            if np.isfinite(c) and np.isfinite(vw) and ((c < vw) if side == "BUY" else (c > vw)):
                return False
            ad, ap = _safe_num(m.get("adx")), _safe_num(m.get("adx_prev"))
            if np.isfinite(ad) and ad < 15:
                return False
            if np.isfinite(ad) and np.isfinite(ap) and ad < ap:
                return False
            return True
        except Exception:
            return True
    buy_early = bullish(m3) and np.isfinite(r3) and r3 > 50 and _early_ok(m3, "BUY")
    buy_confirmed = bullish(m3) and bullish(m5) and r3 > 55 and a3 > 20 and np.isfinite(v3) and v3 > 1.5
    buy_strong = (stacked_bull(m3) and stacked_bull(m5) and stacked_bull(m15)
                  and r3 > 60 and a3 > 25 and np.isfinite(v3) and v3 > 1.8)
    sell_early = bearish(m3) and np.isfinite(r3) and r3 < 50 and _early_ok(m3, "SELL")
    sell_confirmed = bearish(m3) and bearish(m5) and r3 < 45 and a3 > 20 and np.isfinite(v3) and v3 > 1.5
    sell_strong = (stacked_bear(m3) and stacked_bear(m5) and stacked_bear(m15)
                   and r3 < 40 and a3 > 25 and np.isfinite(v3) and v3 > 1.8)
    if buy_strong: stage, direction, tier = "STRONG ENTRY – BUY", "BUY", 3
    elif buy_confirmed: stage, direction, tier = "CONFIRMED ENTRY – BUY", "BUY", 2
    elif buy_early: stage, direction, tier = "EARLY ALERT – TREND START (BUY WATCH)", "BUY", 1
    elif sell_strong: stage, direction, tier = "STRONG ENTRY – SELL", "SELL", 3
    elif sell_confirmed: stage, direction, tier = "CONFIRMED ENTRY – SELL", "SELL", 2
    elif sell_early: stage, direction, tier = "EARLY ALERT – TREND START (SELL WATCH)", "SELL", 1
    else: stage, direction, tier = "NO TIERED ALERT", "NEUTRAL", 0
    analysis["signal_stage"] = stage
    analysis["tiered_alert_direction"] = direction
    analysis["tiered_alert_level"] = tier
    analysis["tiered_alert_metrics"] = metrics_by_tf
    analysis["tiered_alert_rules"] = {
        "3m_trend_start": "EMA9 > EMA21 and RSI > 50",
        "confirmed_buy": "3m + 5m EMA9 > EMA21; 3m RSI > 55; 3m ADX > 20; 3m Relative Volume > 1.5x Volume MA20",
        "strong_buy": "3m + 5m + 15m EMA9 > EMA21 > EMA50; 3m RSI > 60; 3m ADX > 25; 3m Relative Volume > 1.8x Volume MA20",
        "confirmed_sell": "Mirrored bearish conditions; 3m RSI < 45",
        "strong_sell": "Mirrored bearish EMA stack; 3m RSI < 40"
    }
    return analysis


def get_mtf_signal(data_source, selected, ticker, tf, angel_creds):
    data = get_tf_indicator_frame(data_source, selected, ticker, tf, angel_creds)
    if data is None or data.empty:
        return "⚪ N/A"
    data = data.replace([np.inf, -np.inf], np.nan).ffill()
    if len(data) < 55:
        return "⚪ N/A"
    latest = data.iloc[-1]
    if mtt is not None and bool(st.session_state.get("mtf_price_check", True)):
        try:
            return mtt.classify(latest["EMA20"], latest["EMA50"], latest.get("Close"), True)[0]
        except Exception:
            pass   # fall through to the original EMA-only rule
    if latest["EMA20"] > latest["EMA50"]:
        return "🟢 Bullish"
    elif latest["EMA20"] < latest["EMA50"]:
        return "🔴 Bearish"
    return "⚪ Neutral"


def get_mtf_price_note(data_source, selected, ticker, tf, angel_creds):
    """Short text for the MTF table: where price sits against EMA20 on that timeframe (display only, uses the cached frame)."""
    try:
        data = get_tf_indicator_frame(data_source, selected, ticker, tf, angel_creds)
        if data is None or data.empty or len(data) < 55:
            return "N/A"
        latest = data.replace([np.inf, -np.inf], np.nan).ffill().iloc[-1]
        return mtt.classify(latest["EMA20"], latest["EMA50"], latest.get("Close"), bool(st.session_state.get("mtf_price_check", True)))[1] or "N/A"
    except Exception:
        return "N/A"


# =========================================================
# OPTION STRIKE
# =========================================================
def suggest_option_strike(symbol, spot_price, signal_type):
    if symbol == "NIFTY":
        step = 50
    elif symbol == "BANKNIFTY":
        step = 100
    else:
        step = 10

    atm = round(spot_price / step) * step
    if signal_type == "buy":
        return {"type": "CALL", "atm": atm, "otm": atm + step, "text": f"Suggested CALL strikes: ATM {atm} CE, OTM {atm + step} CE"}
    elif signal_type == "sell":
        return {"type": "PUT", "atm": atm, "otm": atm - step, "text": f"Suggested PUT strikes: ATM {atm} PE, OTM {atm - step} PE"}
    return {"type": "NONE", "atm": None, "otm": None, "text": "No option strike suggestion"}


# =========================================================
# APP INIT
# =========================================================
login_panel()
init_journal()
init_paper_state()
init_daily_summary()
init_weekly_summary()
init_monthly_summary()
init_risk_state()
init_weekly_risk()
init_monthly_risk()
init_signal_audit()
init_ws_state()

stocks = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "SENSEX": "^BSESN",
    "FINNIFTY": "NIFTY_FIN_SERVICE.NS",
    "SMALLCAP": "^CNXSC",
    "RELIANCE": "RELIANCE.NS",
    "HDFCBANK": "HDFCBANK.NS",
    "ICICIBANK": "ICICIBANK.NS",
    "SBIN": "SBIN.NS",
    "AXISBANK": "AXISBANK.NS",
    "KOTAKBANK": "KOTAKBANK.NS",
    "TCS": "TCS.NS",
    "INFY": "INFY.NS",
    "HCLTECH": "HCLTECH.NS",
    "WIPRO": "WIPRO.NS",
    "TECHM": "TECHM.NS",
    "TMPV": "TMPV.NS",
    "MARUTI": "MARUTI.NS",
    "M&M": "M&M.NS",
    "BAJAJ-AUTO": "BAJAJ-AUTO.NS",
    "HEROMOTOCO": "HEROMOTOCO.NS",
    "ITC": "ITC.NS",
    "LT": "LT.NS",
    "BHARTIARTL": "BHARTIARTL.NS",
    "SUNPHARMA": "SUNPHARMA.NS",
    "TITAN": "TITAN.NS",
    "NTPC": "NTPC.NS",
    "BEL": "BEL.NS",
    "ONGC": "ONGC.NS",
    "ADANIPORTS": "ADANIPORTS.NS",
    "POWERGRID": "POWERGRID.NS",
    "TRENT": "TRENT.NS",
    "JSWSTEEL": "JSWSTEEL.NS",
    "TATASTEEL": "TATASTEEL.NS"
}

# Hand the few names that still live in this file to the split-out modules.
risk_manager.bind(classify_trade_loss=classify_trade_loss, LOSS_FEATURE_COLUMNS=LOSS_FEATURE_COLUMNS)
ai_engine.bind(add_indicators=add_indicators, fetch_yahoo_batch=fetch_yahoo_batch, stocks=stocks)

ANGEL_TOKENS = {
    "SBIN": "3045", "RELIANCE": "2885", "INFY": "1594", "TCS": "11536",
    "NIFTY": "99926000", "BANKNIFTY": "99926009", "HDFCBANK": "1333",
    "ICICIBANK": "4963", "ITC": "1660"
}

# SmartAPI quote endpoint requires exchange + trading symbol + symbol token.
ANGEL_TRADING_SYMBOLS = {
    "SBIN": "SBIN-EQ", "RELIANCE": "RELIANCE-EQ", "INFY": "INFY-EQ",
    "TCS": "TCS-EQ", "NIFTY": "Nifty 50", "BANKNIFTY": "Nifty Bank",
    "HDFCBANK": "HDFCBANK-EQ", "ICICIBANK": "ICICIBANK-EQ", "ITC": "ITC-EQ"
}
ANGEL_EXCHANGES = {key: "NSE" for key in ANGEL_TOKENS}
ANGEL_EXCHANGES["SENSEX"] = "BSE"
ANGEL_NAME_ALIASES = {
    "NIFTY": ["NIFTY", "NIFTY 50"],
    "BANKNIFTY": ["BANKNIFTY", "NIFTY BANK"],
    "SENSEX": ["SENSEX", "BSE SENSEX", "S&P BSE SENSEX"],
    "TMPV": ["TMPV", "TATA MOTORS"],
    "M&M": ["M&M", "M AND M", "MAHINDRA AND MAHINDRA"],
    "BAJAJ-AUTO": ["BAJAJ-AUTO", "BAJAJ AUTO"],
    "HEROMOTOCO": ["HEROMOTOCO", "HERO MOTOCORP"],
    "LT": ["LT", "LARSEN"],
    "BHARTIARTL": ["BHARTIARTL", "BHARTI AIRTEL"],
    "ADANIPORTS": ["ADANIPORTS", "ADANI PORTS"],
    "POWERGRID": ["POWERGRID", "POWER GRID"],
    "JSWSTEEL": ["JSWSTEEL", "JSW STEEL"],
    "TATASTEEL": ["TATASTEEL", "TATA STEEL"],
}

# (AI Lab now lives in ai_engine.py; it is imported next to risk_manager above)



st.title("Elite Trading Dashboard Final Ultimate")
st.caption("WebSocket Primary | Upstox V3 | REST Fallback | Walk Forward | Auto Exit | News Filter | Dynamic Option Chain")
st.sidebar.caption(f"App build: {APP_BUILD_ID}")

# =========================================================
# APP NAVIGATION - 10 pages. Nothing was removed: every existing section is routed into one of these page
# containers (in its original order) and only the selected page is visible. Widgets on hidden pages keep
# their state, and the live-data / auto-refresh logic keeps running on every page.
# =========================================================
_EC_PAGE_DEFS = [
    ("Dashboard", "🏠 Dashboard", "Live price, signal and headline numbers at a glance."),
    ("Market", "📈 Market", "Global and Indian market board, charts, multi-timeframe view, news and options."),
    ("Signals", "🎯 Signals", "Why the engine says BUY, SELL or WAIT: scoring, validation and institutional checks."),
    ("Scanner", "🔍 Scanner", "NIFTY Top 30 scanner and the AI opportunity ranking."),
    ("Portfolio", "💼 Portfolio", "Risk limits, paper trading, open positions and portfolio risk."),
    ("AI Command Center", "🤖 AI Command Center", "Copilot, trade coach, weaknesses and strengths, self-learning and prediction accuracy."),
    ("Research Lab", "🧪 Research Lab", "Backtests, walk-forward, optimiser, strategy builder and the learning lab."),
    ("Trade Replay", "🎮 Trade Replay", "Replay past trades candle by candle and see what could have been done better."),
    ("Reports", "📊 Reports", "Journal analytics, daily / weekly / monthly reports, exports and the weekly AI report."),
    ("Top Opportunities", "🔥 Top Opportunities", "Ranked watchlist: NIFTY, BANKNIFTY, SENSEX and stocks by opportunity score."),
    ("System Health", "🩺 System Health", "Price feed, Yahoo status, errors, storage and refresh state."),
    ("Validation", "✅ Validation & Readiness", "Daily feature validation tests and the production-readiness score."),
    ("Smart Money", "🏦 Smart Money", "FII / DII cash-market flows from NSE."),
    ("Settings", "⚙ Settings", "Data providers, API keys, alerts, news filters and signal weights."),
]
_EC_LABELS = [d[1] for d in _EC_PAGE_DEFS]
_ec_page_label = st.radio("Navigation", _EC_LABELS, horizontal=True, key="ec_nav_page", label_visibility="collapsed")
_ec_active = next((d[0] for d in _EC_PAGE_DEFS if d[1] == _ec_page_label), "Dashboard")

_ec_css = ["""
.st-key-ec_nav_page div[role="radiogroup"]{gap:.4rem;flex-wrap:wrap;}
.st-key-ec_nav_page label{border:1px solid rgba(128,128,128,.35);border-radius:999px;padding:.25rem .85rem;margin:0 !important;cursor:pointer;}
.st-key-ec_nav_page label > div:first-child{display:none;}
.st-key-ec_nav_page label:has(input:checked){background:rgba(255,75,75,.16);border-color:#ff4b4b;font-weight:600;}
[data-testid="stElementContainer"]:has(> [data-testid="stMarkdown"] .ec-pg){display:none !important;}
.element-container:has(.ec-pg){display:none !important;}
"""]
for _i, _d in enumerate(_EC_PAGE_DEFS):
    if _d[0] != _ec_active:
        _ec_css.append(f".st-key-ec_pg_{_i}{{display:none !important;}}")
        # an error raised while a hidden page is the active container must never be invisible: reveal that page
        _ec_css.append(f'.st-key-ec_pg_{_i}:has([data-testid="stException"]){{display:flex !important;}}')
        _ec_css.append(f'[data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] > [data-testid="stMarkdown"] .ec-pg-{_i}){{display:none !important;}}')
        _ec_css.append(f'[data-testid="stVerticalBlock"]:has(> .element-container .ec-pg-{_i}){{display:none !important;}}')
st.markdown("<style>" + "\n".join(_ec_css) + "</style>", unsafe_allow_html=True)


def _ec_new_container(key):
    try:
        return st.container(key=key)           # keyed containers (newer Streamlit) can be targeted by CSS
    except TypeError:
        return st.container()                  # older Streamlit: the hidden marker below is used instead


_EC_ALWAYS = _ec_new_container("ec_pg_always")  # shown on every page: symbol / source / timeframe and refresh controls
_EC_CONTAINERS = {}
_EC_DASH_TOP = None
_EC_DASH_PRICE = None
_EC_DASH_PROGRESS = None
_EC_RUN_T0 = pytime.time()
st.session_state["_ec_wait_used"] = 0.0   # fresh network-wait budget for this refresh
for _i, (_key, _label, _desc) in enumerate(_EC_PAGE_DEFS):
    _c = _ec_new_container(f"ec_pg_{_i}")
    with _c:
        st.markdown(f'<span class="ec-pg ec-pg-{_i}"></span>', unsafe_allow_html=True)
        st.header(_label)
        st.caption(_desc)
        if _key == "Dashboard":
            _EC_DASH_TOP = st.container()      # headline strip, filled in once the analysis is ready
            _EC_DASH_PRICE = _EC_DASH_TOP.empty()   # live price: filled as soon as candles arrive, before the heavy analysis
            _EC_DASH_PRICE.info("⏳ Loading live price…")
            _EC_DASH_PROGRESS = _EC_DASH_TOP.empty()  # shows which step the refresh is on and how long it took
    _EC_CONTAINERS[_key] = _c
_EC_ACTIVE_CTX = None


def _ec_install_hidden_page_skip():
    """Charts and tables placed on a page you are not looking at used to be built, serialised and sent to
    the browser on every refresh just to stay hidden. They are now skipped; switching page re-runs the app
    and the new page draws everything. The flag lives in session_state so this one-time wrapper never
    depends on a stale script namespace."""
    try:
        from streamlit.delta_generator import DeltaGenerator as _DG
    except Exception:
        return
    names = ("plotly_chart", "dataframe", "table", "line_chart", "bar_chart", "area_chart", "altair_chart", "pyplot")

    def _wrap(orig):
        if getattr(orig, "_ec_wrapped", False):
            return orig

        def wrapper(*a, **k):
            try:
                if not st.session_state.get("_ec_page_visible", True) and k.get("on_select") in (None, "ignore"):
                    return None
            except Exception:
                pass
            return orig(*a, **k)
        wrapper._ec_wrapped = True
        wrapper.__doc__ = getattr(orig, "__doc__", None)
        return wrapper

    for n in names:
        try:
            if hasattr(st, n):
                setattr(st, n, _wrap(getattr(st, n)))
            if hasattr(_DG, n):
                setattr(_DG, n, _wrap(getattr(_DG, n)))
        except Exception:
            pass


_ec_install_hidden_page_skip()
st.session_state["_ec_page_visible"] = True   # every run starts visible; _ec_section() updates it


def _ec_section(name):
    """Route everything rendered from here on into a page. Only ever called between top-level statements."""
    global _EC_ACTIVE_CTX
    st.session_state["_ec_page_visible"] = bool(name == "__always__" or name == _ec_active)
    if _EC_ACTIVE_CTX is not None:
        try:
            _EC_ACTIVE_CTX.__exit__(None, None, None)
        except Exception:
            pass
        _EC_ACTIVE_CTX = None
    target = _EC_ALWAYS if name == "__always__" else _EC_CONTAINERS.get(name)
    if target is not None:
        target.__enter__()
        _EC_ACTIVE_CTX = target


try:                                            # charts drawn while hidden need a resize nudge when their page is shown
    import streamlit.components.v1 as _ec_components
    with _EC_ALWAYS:
        _ec_components.html("<script>setTimeout(function(){try{window.parent.dispatchEvent(new Event('resize'));}catch(e){}},400);</script>", height=0)
except Exception:
    pass


def _ec_stage(label):
    """Dashboard: which step is running and the elapsed time. If a refresh ever stalls, the label shows where."""
    try:
        ph = globals().get("_EC_DASH_PROGRESS")
        if ph is not None and _ec_active == "Dashboard":
            ph.caption(f"⏱ {label} … {pytime.time() - _EC_RUN_T0:.1f}s")
    except Exception:
        pass


def _ec_render_early_price(data):
    """Dashboard: show the price the moment candles are available (the full strip below needs the whole analysis)."""
    ph = globals().get("_EC_DASH_PRICE")
    if ph is None:
        return
    try:
        with ph.container():
            if data is None or getattr(data, "empty", True):
                st.warning("⏳ Price not loaded yet: the data provider is slow or blocked. Showing it as soon as it answers "
                           "(auto refresh retries). 🧹 Clear cache & reset feeds can force a fresh start.")
                return
            last = float(data["Close"].iloc[-1])
            prev = float(data["Close"].iloc[-2]) if len(data) > 1 else last
            live = globals().get("angel_ltp_value")
            if live is None:
                live = globals().get("upstox_ltp_value")
            shown = float(live) if live is not None else last
            _diag = rs.YAHOO_DIAG_BY_KEY.get((str(globals().get("ticker")), str(globals().get("yf_interval")), str(globals().get("yf_period"))), {})
            tag = "STALE (last good data)" if _diag.get("status") in ("stale", "slow") else ("live quote" if live is not None else "latest candle")
            c = st.columns(4)
            c[0].metric(f"{globals().get('selected', '')} price", f"{shown:,.2f}", f"{shown - prev:+,.2f} ({(shown - prev) / prev * 100:+.2f}%)" if prev else None)
            c[1].metric("Price type", tag)
            c[2].metric("Last candle", str(data.index[-1])[:19])
            c[3].metric("Source / candles", f"{globals().get('active_data_source', 'n/a')} / {len(data):,}")
            if mck is not None and bool(st.session_state.get("mc_on", True)):
                _ds = mck.day_summary(data)
                _state, _why = mck.state_text(market_session_status(), data, ist_now())
                r = st.columns(4)
                r[0].metric("Market", _state)
                if _ds.get("available"):
                    _dlabel = "today" if _ds["date"] == ist_now().date() else _ds["date"].strftime("%d-%b")
                    r[1].metric(f"Opening price ({_dlabel})", f"{_ds['open']:,.2f}" if _ds.get("open") is not None else "n/a")
                    r[2].metric("Previous close / gap", f"{_ds['prev_close']:,.2f}" if _ds.get("prev_close") is not None else "n/a",
                                f"{_ds['gap']:+,.2f} ({_ds['gap_pct']:+.2f}%)" if _ds.get("gap") is not None else None, delta_color="off")
                    r[3].metric(f"Day high / low ({_dlabel})", f"{_ds['high']:,.2f} / {_ds['low']:,.2f}")
                    st.caption(f"{_why} Opening price = first candle of that session. "
                               + ("" if _ds["date"] == ist_now().date() else "These numbers are from the last session that has candles, not from today. ")
                               + "Exchange holidays are not detected.")
                else:
                    st.caption(f"{_why} Opening price unavailable: {_ds.get('reason', '')}.")
    except Exception as exc:
        log_app_error("ec_early_price", exc)


@st.cache_data(max_entries=1, ttl=6 * 3600, show_spinner=False)
def _opt_rows_for_card():
    """Option rows from the Upstox instrument master (same filter as the paper-trading list; own cache so it can be used before that list is defined)."""
    keep = []
    for _r in fetch_upstox_instrument_master():
        if str(_r.get("instrument_type", "")).upper() in ("CE", "PE") and str(_r.get("segment", "")).upper() in ("NSE_FO", "BSE_FO") \
                and str(_r.get("underlying_symbol", _r.get("name", ""))).strip().upper() in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"):
            keep.append({k: _r.get(k) for k in ("segment", "instrument_type", "underlying_symbol", "name", "strike_price", "expiry", "lot_size", "instrument_key", "trading_symbol")})
    return keep


_OPT_QUOTE_DEBUG = {}


@st.cache_data(max_entries=64, ttl=8, show_spinner=False)
def _opt_batch_ltp(token, pairs):
    """One Upstox quote request for several option contracts. `pairs` = ((instrument_key, trading_symbol), ...).
    Returns {instrument_key: last price}; a reply item is matched by its instrument_token, else by its symbol. Cached 8 s. Empty dict on any problem."""
    out, dbg = {}, {"requested": [p[0] for p in pairs], "status": None, "reply_tokens": [], "reply_keys": [], "unmatched": []}
    try:
        resp = requests.get(f"{UPSTOX_API_BASE}/v3/market-quote/ltp", headers=upstox_headers(token),
                            params={"instrument_key": ",".join(p[0] for p in pairs)}, timeout=5)
        dbg["status"] = resp.status_code
        if resp.status_code != 200:
            log_app_error("option_card_ltp", f"HTTP {resp.status_code}: {resp.text[:200]}")
            _OPT_QUOTE_DEBUG.update(dbg)
            return out
        by_key = {p[0]: p[0] for p in pairs}
        by_sym = {str(p[1]).strip().upper(): p[0] for p in pairs if p[1]}
        for _k, item in ((resp.json().get("data")) or {}).items():
            if not isinstance(item, dict):
                continue
            tok = str(item.get("instrument_token") or "")
            dbg["reply_tokens"].append(tok)
            dbg["reply_keys"].append(str(_k))
            ik = by_key.get(tok) or by_sym.get(str(_k).split(":")[-1].strip().upper())
            lp = item.get("last_price")
            if ik and lp is not None and float(lp) > 0:
                out[ik] = float(lp)
            else:
                dbg["unmatched"].append({"key": str(_k), "token": tok, "last_price": lp})
    except Exception as exc:
        log_app_error("option_card_ltp", f"{type(exc).__name__}: {exc}")
    _OPT_QUOTE_DEBUG.clear()
    _OPT_QUOTE_DEBUG.update(dbg)
    return out


def _opt_quote_debug():
    return dict(_OPT_QUOTE_DEBUG)


def _opt_live_quotes(sym, side, strikes):
    """For the Option plan card: current Upstox premium of the nearest-expiry CE (BUY) / PE (SELL) at each strike -> {strike: {ltp, expiry, lot}}.
    Needs the Upstox login; returns {} otherwise (the card then shows the model estimate). Display only."""
    token = st.session_state.get("upstox_access_token", "")
    if not token or opp is None or not strikes:
        return {}
    try:
        want = "CE" if side == "BUY" else "PE"
        today = ist_now().date()
        cands = {}
        for r in _opt_rows_for_card():
            try:
                if str(r.get("instrument_type", "")).upper() != want or str(r.get("underlying_symbol", r.get("name", ""))).strip().upper() != sym:
                    continue
                if str(r.get("segment", "")).upper() != opp.SEGMENT.get(sym):
                    continue
                e = opp._expiry_date(r.get("expiry"))
                k = int(float(r.get("strike_price")))
                if e is None or e < today or k not in [int(x) for x in strikes] or not r.get("instrument_key"):
                    continue
                cands.setdefault(k, []).append((e, r))
            except Exception:
                continue
        picks = {k: min(v, key=lambda t: t[0]) for k, v in cands.items()}
        if not picks:
            return {}
        pairs = tuple(sorted((str(r["instrument_key"]), str(r.get("trading_symbol", ""))) for _, r in picks.values()))
        ltps = _opt_batch_ltp(token, pairs)
        return {k: {"ltp": ltps[str(r["instrument_key"])], "expiry": e, "lot": int(float(r.get("lot_size")))}
                for k, (e, r) in picks.items() if str(r["instrument_key"]) in ltps}
    except Exception as exc:
        log_app_error("option_card_quotes", exc)
        return {}


def _ec_render_trade_plan(selected, timeframe, analysis, data):
    """Dashboard card (open-trade alert, chase check, buy/sell plan). The code lives in trade_plan_ui.py. Display only."""
    if tpu is None:
        return
    tpu.render(st, selected, timeframe, analysis, data, load_journal=load_journal, log_error=log_app_error, clock=pytime.time, live_quotes=_opt_live_quotes, live_debug=_opt_quote_debug)


def _ec_render_dashboard_strip(selected, timeframe, analysis, data):
    """Headline numbers at the top of the Dashboard page (additive; reads existing values only)."""
    if _EC_DASH_TOP is None or _ec_active != "Dashboard":
        return
    try:
        with _EC_DASH_TOP:
            journal = load_journal()
            price = globals().get("current_display_price")
            if price is None:
                price = globals().get("_ec_nodata_price")
            if (price is None or not np.isfinite(_al_num(price))) and isinstance(data, pd.DataFrame) and not data.empty:
                price = float(data["Close"].iloc[-1])
            pos = ai_lab_open_positions(journal)
            open_pnl = float(pos["OpenPnL"].fillna(0).sum()) if not pos.empty else 0.0
            today_pnl = 0.0
            if journal is not None and not journal.empty and "Status" in journal.columns and "ExitTime" in journal.columns:
                cl = journal[journal["Status"].astype(str).str.upper() == "CLOSED"]
                if not cl.empty:
                    ex = _al_parse_dt(cl["ExitTime"])
                    today_pnl = float(pd.to_numeric(cl.loc[(ex.dt.date == ist_now().date()).fillna(False), "PnL"], errors="coerce").fillna(0).sum())
            c = st.columns(6)
            c[0].metric("Symbol", f"{selected} · {timeframe}")
            c[1].metric("Price", f"{float(price):,.2f}" if price is not None and np.isfinite(_al_num(price)) else "n/a")
            c[2].metric("Signal", str(analysis.get("signal_text")) if isinstance(analysis, dict) else "No candles")
            conf = analysis.get("confidence") if isinstance(analysis, dict) else None
            c[3].metric("Setup confidence", f"{conf}%" if conf is not None else "n/a")
            c[4].metric("Open positions", int(len(pos)), f"{open_pnl:+,.2f} open P&L" if len(pos) else None)
            c[5].metric("Today's realised P&L", f"{today_pnl:+,.2f}")
            st.caption(f"Data source: {globals().get('active_data_source', 'n/a')} | Page navigation is at the top. "
                       "Everything that was on the single long page is still here, grouped by page.")
            if dfr is not None:
                dfr.render(st, data, timeframe, globals().get('active_data_source', 'n/a'))
            # ---- Put / Call current volume + PCR (NSE option chain; NIFTY / BANKNIFTY) ----
            om = globals().get("option_metrics")
            _oc_sym = get_dynamic_option_chain_symbol(selected)
            if _oc_sym is None:
                st.caption("Put / Call volume: NSE option-chain data is available for NIFTY and BANKNIFTY only (not for this symbol).")
            else:
                if not (isinstance(om, dict) and om.get("call_volume") is not None):
                    om = parse_option_chain_metrics(_oc_sym)            # cached 2 min: same call the signal engine uses
                if isinstance(om, dict) and om.get("call_volume") is not None and (om.get("call_oi") or om.get("call_volume")):
                    o = st.columns(5)
                    o[0].metric("Call volume (current)", f"{int(om['call_volume']):,}")
                    o[1].metric("Put volume (current)", f"{int(om['put_volume']):,}")
                    o[2].metric("Volume PCR (Put/Call)", f"{om['volume_pcr']:.2f}" if om.get("volume_pcr") is not None else "N/A")
                    o[3].metric("PCR (open interest)", f"{om['pcr']:.2f}" if om.get("pcr") is not None else "N/A")
                    o[4].metric("OI: Call / Put", f"{int(om['call_oi']):,} / {int(om['put_oi']):,}")
                    _src = om.get("chain_source", "NSE")
                    _note = (f"{_oc_sym} option chain from {_src}, nearest expiry {om.get('chain_expiry')} (volume); "
                             + ("PCR uses this one expiry. " if _src == "Upstox" else "PCR uses all expiries. ")
                             + f"{_src} time: {om.get('chain_time') or 'n/a'}.")
                    if om.get("chain_stale"):
                        _note += f" ⚠ {_src} is not answering, showing the last good snapshot saved {om.get('chain_saved_at')}."
                    st.caption(_note)
                    record_option_volume(_oc_sym, om)
                    # ---- live flow: volume ADDED in the last 15 minutes (the running total always rises, so look at the change) ----
                    _ovf = int(st.session_state.get("ovf_window", 15))
                    st.markdown(f"**Live Put / Call volume flow (added in the last ~{_ovf} minutes)**")
                    flow = option_volume_live_flow(_oc_sym, _ovf)
                    if flow is None:
                        st.info("Collecting live flow: needs two option-chain snapshots at least 2 minutes apart. It fills in automatically while the app is open "
                                "(NSE updates about every 1-2 minutes in market hours).")
                    else:
                        f = st.columns(4)
                        f[0].metric(f"Call volume added ({flow['minutes']:.0f} min)", f"{flow['d_call']:,}")
                        f[1].metric(f"Put volume added ({flow['minutes']:.0f} min)", f"{flow['d_put']:,}")
                        f[2].metric("Live Put/Call volume ratio", f"{flow['live_pcr']:.2f}" if flow["live_pcr"] is not None else "N/A")
                        f[3].metric("Who is rising faster", flow["dominant"])
                        st.caption("Volume counts every trade, bought or sold. Rising Put volume can be Put buying (bearish) or Put writing (bullish), "
                                   "so read it together with the signal and OI change; it is not a standalone buy/sell instruction.")
                        _h = flow["history"].dropna(subset=["Time"]).set_index("Time")
                        if len(_h) >= 3:
                            st.line_chart(_h[["Call", "Put"]], height=180)
                else:
                    _wait = max(0, int(rs.NSE_DOWN_UNTIL - pytime.time()))
                    st.warning("Put / Call volume and PCR are unavailable: NSE did not return the option chain to this server "
                               "(NSE often blocks cloud IPs). " + (f"Retrying in {_wait}s." if _wait else "Retrying on the next refresh."))
    except Exception as exc:
        log_app_error("ec_dashboard_strip", exc)


# =========================================================
# EXTRA PAGES: Top Opportunities | System Health | Daily Feature Validation |
# Production Readiness | Smart Money Tracker  (additive; every block is isolated)
# =========================================================


def fetch_fii_dii_flows():
    """Non-blocking wrapper: memory copy (10 min, failures 2 min), else the NSE request runs in the background."""
    from concurrent.futures import TimeoutError as _FutTimeout
    now = pytime.time()
    ent = rs.FIIDII.get("v")
    if ent and now - ent["ts"] < (600 if ent["data"].get("ok") else 120):
        return ent["data"]
    fut = rs.FETCH_PENDING.get("fii_dii")
    if fut is None:
        fut = rs.FETCH_POOL.submit(_fii_dii_worker)
        rs.FETCH_PENDING["fii_dii"] = fut
    try:
        data = _ec_wait_for(fut, 2.5)
        rs.FETCH_PENDING.pop("fii_dii", None)
        rs.FIIDII["v"] = {"ts": pytime.time(), "data": data}
        return data
    except _FutTimeout:
        return ent["data"] if ent else {"ok": False, "error": "still loading in the background (shown on the next refresh)"}
    except Exception as exc:
        rs.FETCH_PENDING.pop("fii_dii", None)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


fetch_fii_dii_flows.clear = lambda: rs.FIIDII.clear()


def _fii_dii_worker():
    """Latest FII/FPI and DII cash-market flows (Rs crore) from NSE. Real data only: if NSE blocks the
    request the result says so; nothing is invented."""
    if pytime.time() < rs.FIIDII_DOWN_UNTIL:
        return {"ok": False, "error": "NSE recently blocked the request; retrying shortly."}
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
               "Accept": "application/json,text/plain,*/*", "Referer": "https://www.nseindia.com/reports/fii-dii"}
    try:
        sess = requests.Session()
        sess.get("https://www.nseindia.com", headers=headers, timeout=(2, 3))
        resp = sess.get("https://www.nseindia.com/api/fiidiiTradeReact", headers=headers, timeout=(2, 4))
        resp.raise_for_status()
        rows = resp.json()
        out = {"ok": True, "date": None}
        for r in rows if isinstance(rows, list) else []:
            cat = str(r.get("category", "")).upper()
            key = "DII" if cat.startswith("DII") else ("FII" if cat.startswith("FII") else None)
            if key:
                out[key] = {"buy": float(str(r.get("buyValue", "0")).replace(",", "") or 0),
                            "sell": float(str(r.get("sellValue", "0")).replace(",", "") or 0),
                            "net": float(str(r.get("netValue", "0")).replace(",", "") or 0)}
                out["date"] = r.get("date") or out["date"]
        if "FII" not in out and "DII" not in out:
            raise RuntimeError("NSE response had no FII/DII rows")
        return out
    except Exception as exc:
        rs.FIIDII_DOWN_UNTIL = pytime.time() + 300
        log_app_error("fii_dii", f"{type(exc).__name__}: {exc}")
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def build_option_flow_context(om, flow):
    """Turn the option chain into one explainable signal input (range +/-1.0).

    1) OI-change part (+/-0.5): which side is ADDING open interest today. Put OI building faster than Call OI is
       writing/support under the market (bullish); Call OI building faster is writing/resistance above it (bearish).
       Open-interest change, unlike raw volume, separates writing from squaring-off.
    2) Live-volume part (+/-0.5): volume added in the last ~15 min. When the busier side (Put or Call volume) is the same
       side that is adding OI, the flow is confirmed (full weight); when the opposite side is busier the OI signal is
       dampened. One-sidedness counts: a 2:1 Put:Call (or Call:Put) ratio is full strength. A weak / balanced OI change
       means volume cannot add much on its own.
    Unavailable (stale snapshot / NSE blocked / SENSEX) contributes nothing. Live only: no historical option data to replay."""
    try:
        if not isinstance(om, dict) or not (om.get("call_oi") or om.get("put_oi")):
            return {"available": False, "summary": "option chain unavailable"}
        if om.get("chain_stale"):
            return {"available": False, "summary": f"option chain is a stale snapshot ({om.get('chain_saved_at')})"}
        ce, pe = float(om.get("call_change_oi") or 0), float(om.get("put_change_oi") or 0)
        tot = abs(ce) + abs(pe)
        oi_part = 0.5 * float(np.clip((pe - ce) / tot, -1, 1)) if tot > 0 else 0.0
        vol_part, vol_txt = 0.0, "volume flow still collecting"
        if isinstance(flow, dict) and flow.get("live_pcr") and (flow.get("d_call", 0) + flow.get("d_put", 0)) > 0 and oi_part != 0:
            strength = float(np.clip(abs(np.log(float(flow["live_pcr"]))) / np.log(2.0), 0, 1))
            put_busier = float(flow["live_pcr"]) > 1
            agrees = put_busier == (oi_part > 0)
            clarity = min(1.0, abs(oi_part) / 0.5)      # volume can only confirm / dampen an OI signal that is actually clear
            vol_part = float(np.sign(oi_part)) * 0.5 * strength * clarity * (1.0 if agrees else -0.5)
            vol_txt = (f"volume added {flow['minutes']:.0f}m: Call {flow['d_call']:,} / Put {flow['d_put']:,} "
                       f"({'confirms' if agrees else 'dampens'} the OI signal)")
        elif isinstance(flow, dict):
            vol_txt = "no new volume in the window"
        pts = round(oi_part + vol_part, 2)
        pts = 0.0 if abs(pts) < 0.10 else pts
        label = ("Bullish" if pts >= 0.5 else "Mildly bullish" if pts > 0 else
                 "Bearish" if pts <= -0.5 else "Mildly bearish" if pts < 0 else "Neutral")
        return {"available": True, "signal_points": pts, "label": label, "oi_part": round(oi_part, 2), "vol_part": round(vol_part, 2),
                "summary": f"Day OI change: Call {ce:+,.0f} / Put {pe:+,.0f}; {vol_txt}"}
    except Exception as exc:
        log_app_error("option_flow_context", exc)
        return {"available": False, "summary": f"option flow unavailable ({type(exc).__name__})"}


def build_smart_money_context(max_age_days=4):
    """Turn the latest FII / DII net cash flows into a signal input.

    points = 0.7 * clip(FII net / Rs2000 Cr, -1, 1) + 0.3 * clip(DII net / Rs2000 Cr, -1, 1)   (range +/-1.0)
    FII is weighted more because foreign flows lead index direction. Dead-zone +/-0.10 -> neutral. Stale data
    (older than max_age_days) or an NSE failure gives available=False and contributes nothing."""
    try:
        fl = fetch_fii_dii_flows()
        if not fl.get("ok"):
            return {"available": False, "summary": f"FII/DII data unavailable ({fl.get('error')})"}
        dt = pd.to_datetime(fl.get("date"), format="%d-%b-%Y", errors="coerce")
        if pd.notna(dt) and (ist_now() - dt.to_pydatetime()).days > max_age_days:
            return {"available": False, "summary": f"FII/DII data is stale ({fl.get('date')})"}
        fii = float(fl.get("FII", {}).get("net", 0.0))
        dii = float(fl.get("DII", {}).get("net", 0.0))
        pts = 0.7 * float(np.clip(fii / 2000.0, -1, 1)) + 0.3 * float(np.clip(dii / 2000.0, -1, 1))
        pts = 0.0 if abs(pts) < 0.10 else round(pts, 2)
        label = "Positive" if pts >= 0.25 else "Negative" if pts <= -0.25 else "Mildly positive" if pts > 0 else "Mildly negative" if pts < 0 else "Neutral"
        return {"available": True, "signal_points": pts, "label": label, "fii_net": fii, "dii_net": dii,
                "date": fl.get("date"),
                "summary": f"FII net {fii:+,.0f} Cr, DII net {dii:+,.0f} Cr ({fl.get('date')})"}
    except Exception as exc:
        log_app_error("smart_money_context", exc)
        return {"available": False, "summary": f"Smart money unavailable ({type(exc).__name__})"}


def _ec_run_feature_validation(analysis, data_source):
    """Run real, lightweight checks. Returns list of (name, status, detail); status in PASS/WARN/FAIL."""
    out = []

    def add(name, fn):
        try:
            status, detail = fn()
        except Exception as exc:
            status, detail = "FAIL", f"{type(exc).__name__}: {exc}"
        out.append((name, status, detail))

    def t_yahoo():
        fr, err = _yahoo_chart_api_frame("^NSEI", "5m", "1d", use_breaker=False)
        return ("PASS", f"{len(fr)} candles") if fr is not None and not fr.empty else ("FAIL", str(err)[:120])

    def t_ws():
        if data_source != "Angel":
            return "WARN", "Not in use (data source is not Angel)"
        s = ws_get_state()
        return ("PASS", "connected") if s.get("connected") else ("WARN", str(s.get("error") or "not connected")[:120])

    def t_signal():
        if isinstance(analysis, dict) and analysis.get("signal_text") is not None:
            return "PASS", str(analysis.get("signal_text"))
        return "WARN", "No analysis yet (needs candles)"

    def t_db():
        con = _db_connect()
        try:
            ok = con.execute("PRAGMA integrity_check").fetchone()[0]
            tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        finally:
            con.close()
        if ok != "ok":
            return "FAIL", f"SQLite integrity_check: {ok}"
        probe = pd.DataFrame({"a": [1, 2], "b": ["x", None]})
        db_write(probe, os.path.join(DATA_DIR, "health_probe.csv"))
        back = db_read(os.path.join(DATA_DIR, "health_probe.csv"))
        con = _db_connect()
        try:
            con.execute('DROP TABLE IF EXISTS "health_probe"')
        finally:
            con.close()
        if len(back) != 2:
            return "FAIL", "write/read round trip failed"
        j = load_journal()
        return "PASS", f"SQLite OK, {len(tables)} tables, journal rows {0 if j is None else len(j)}"

    def t_scanner():
        res = st.session_state.get("nifty30_scanner_result")
        if isinstance(res, pd.DataFrame) and not res.empty and res["CMP"].notna().sum() > 0:
            return "PASS", f"{int(res['CMP'].notna().sum())}/{len(res)} prices (last scan)"
        fr = fetch_yahoo_batch(("RELIANCE.NS", "TCS.NS", "SBIN.NS"), "5m", "1d")
        n = sum(1 for v in fr.values() if v is not None and not v.empty)
        return ("PASS", f"{n}/3 symbols") if n == 3 else (("WARN", f"{n}/3 symbols") if n else ("FAIL", "no prices"))

    def t_ai():
        j = load_journal()
        closed = _al_closed_trades(j)
        ai_lab_weakness(closed)
        ai_lab_get_model(j)
        return "PASS", f"engines ran on {len(closed)} closed trades"

    def t_risk():
        lv = get_suggested_paper_levels({"atr": 10.0, "signal_type": "buy"}, "BUY", 100.0)
        lv2 = get_suggested_paper_levels({"atr": 10.0, "signal_type": "sell"}, "SELL", 100.0)
        sl1 = float(lv.get("stop_loss", lv.get("sl", np.nan)))
        sl2 = float(lv2.get("stop_loss", lv2.get("sl", np.nan)))
        return ("PASS", f"BUY SL {sl1:.2f} < entry, SELL SL {sl2:.2f} > entry") if sl1 < 100 < sl2 else ("FAIL", "stop on wrong side of entry")

    for n, f in [("Yahoo Fetch Test", t_yahoo), ("WebSocket Test", t_ws), ("Signal Generation Test", t_signal),
                 ("Database Test", t_db), ("Scanner Test", t_scanner), ("AI Engine Test", t_ai), ("Risk Manager Test", t_risk)]:
        add(n, f)
    # production-configuration checks
    out.append(("Persistent storage (ELITE_DATA_DIR or cloud copy)", "PASS" if _storage_is_permanent() else "WARN",
                (DATA_DIR if STORAGE_IS_CONFIGURED else "Cloud copy (Supabase) is connected: the database is restored after a restart") if _storage_is_permanent()
                else "Not set: journal may reset on restart"))
    out.append(("Auto-refresh component", "PASS" if AUTO_REFRESH_AVAILABLE else "WARN",
                "installed" if AUTO_REFRESH_AVAILABLE else "streamlit-autorefresh missing"))
    out.append(("Password recovery (RESET_KEY)", "PASS" if _reset_key() else "WARN",
                "configured" if _reset_key() else "RESET_KEY not set"))
    try:
        _u = db_read(USERS_FILE)
        _r = _u[_u["username"].astype(str).str.strip() == st.session_state.get("username", "")]
        default_pw = bool(not _r.empty and verify_password(DEFAULT_ADMIN_PASSWORD, str(_r["password"].iloc[0])))
        out.append(("Default password changed", "WARN" if default_pw else "PASS", "admin123 still active" if default_pw else "custom password"))
    except Exception:
        out.append(("Default password changed", "WARN", "could not check"))
    return out


# Market-wide view: the indices only (the stock list stays in the second table). Yahoo codes; an index Yahoo does not
# serve simply shows under "No usable data for".
INDEX_OPP_UNIVERSE = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "SENSEX": "^BSESN",
                      "FINNIFTY": "NIFTY_FIN_SERVICE.NS", "SMALLCAP": "^CNXSC"}
# Yahoo's code for the smallcap index is not confirmed, so alternates are tried when the first one returns nothing.
INDEX_OPP_ALTERNATES = {"SMALLCAP": ("NIFTYSMLCAP100.NS", "NIFTY_SMLCAP_100.NS", "^CNXSMALLCAP")}


def _ec_rank_indices(model, closed, universe):
    """Rank the index universe; any index with no data is retried with its alternate Yahoo codes."""
    df, missing = ai_lab_rank_opportunities(model, closed, dict(universe))
    for sym in list(missing):
        for alt in INDEX_OPP_ALTERNATES.get(sym, ()):
            d2, m2 = ai_lab_rank_opportunities(model, closed, {sym: alt})
            if d2 is not None and not d2.empty:
                df = pd.concat([df, d2.drop(columns=["Rank"], errors="ignore")], ignore_index=True) if df is not None and not df.empty else d2
                missing.remove(sym)
                break
    if df is not None and not df.empty:
        df = df.drop(columns=["Rank"], errors="ignore").sort_values("Score", ascending=False).reset_index(drop=True)
        df.insert(0, "Rank", np.arange(1, len(df) + 1))
    return df, missing


def _ec_opps_table(res, title):
    st.subheader(title)
    if not res:
        return
    df_ = res["df"]
    if df_ is None or df_.empty:
        st.warning("No symbol could be scored (price feed unavailable).")
        return
    st.caption(f"Ranked at {res.get('at')}")
    top = df_[df_["Direction"] != "NEUTRAL"].head(5)
    if not top.empty:
        cols = st.columns(len(top))
        for col, (_, r) in zip(cols, top.iterrows()):
            col.metric(f"#{int(r['Rank'])} {r['Symbol']} - {r['Direction']}", f"Quality {r['Quality']:.0f} ({r['Grade']})",
                       f"RR {r['RR']:.1f}" + (f" | P {r['Probability %']:.0f}%" if pd.notna(r["Probability %"]) else " | P n/a"))
    st.dataframe(df_, use_container_width=True, hide_index=True)
    if res.get("missing"):
        st.caption("No usable data for: " + ", ".join(res["missing"]))


def _ec_opps_pull(key, universe, state_key, force, fn=None):
    """Start/refresh one background ranking and copy a newly finished result into session_state. Returns (res, st_)."""
    res = st.session_state.get(state_key)
    _j = load_journal()
    st_ = bgj.request(key, fn or ai_lab_rank_opportunities, args=(ai_lab_get_model(_j), _al_closed_trades(_j), dict(universe)),
                      max_age=300, retry_after=45, force=force)
    if st_["value"] is not None and st_["age"] is not None:
        _df, _missing = st_["value"]
        _stamp = round(pytime.time() - st_["age"], 0)
        if st.session_state.get(state_key + "_stamp") != _stamp:
            st.session_state[state_key + "_stamp"] = _stamp
            res = {"df": _df, "missing": _missing, "at": now_str()}
            st.session_state[state_key] = res
    return res, st_


def _ec_render_top_opportunities():
    """Top Opportunities: (1) index ranking NIFTY / BANKNIFTY / SENSEX / FINNIFTY / SMALLCAP, (2) stock ranking.
    Both are computed by background workers and only read here, so the page never waits."""
    res = st.session_state.get("al_opps")
    res_idx = st.session_state.get("al_opps_idx")
    _auto = bool(st.session_state.get("auto_load_pages", True))
    _clicked = st.button("Rank / refresh top opportunities", key="ec_top_opp_btn")
    if bgj is not None and (_auto or _clicked):
        try:
            res_idx, st_i = _ec_opps_pull("opps_idx", INDEX_OPP_UNIVERSE, "al_opps_idx", _clicked, fn=_ec_rank_indices)
            res, st_ = _ec_opps_pull("opps", stocks, "al_opps", _clicked)
            if (st_["running"] or st_i["running"]) and not (res and res_idx):
                st.info("⏳ Ranking in the background (about 10-20 s). This page fills in by itself.")
            elif (st_["error"] and not res) or (st_i["error"] and not res_idx):
                st.warning(f"Ranking failed ({st_['error'] or st_i['error']}). It retries automatically.")
        except Exception as exc:
            log_app_error("top_opps_bg", exc)
    elif _clicked:
        with st.spinner("Scoring indices and stocks..."):
            _j = load_journal()
            _m, _c = ai_lab_get_model(_j), _al_closed_trades(_j)
            _df, _missing = _ec_rank_indices(_m, _c, INDEX_OPP_UNIVERSE)
            res_idx = {"df": _df, "missing": _missing, "at": now_str()}
            st.session_state["al_opps_idx"] = res_idx
            _df, _missing = ai_lab_rank_opportunities(_m, _c, dict(stocks))
            res = {"df": _df, "missing": _missing, "at": now_str()}
            st.session_state["al_opps"] = res
    if not res and not res_idx:
        if bgj is None:
            st.info("Press the button to rank (about 10-20 s).")
        return
    _ec_opps_table(res_idx, "Indices — NIFTY, BANKNIFTY, SENSEX, FINNIFTY, SMALLCAP")
    _ec_opps_table(res, "Stocks — watchlist ranking")
    st.caption("Score blends setup quality, risk:reward and learned probability. A screening aid, not a trade instruction.")


def _validate_candles(df, timeframe="5m"):
    """Data-quality checks on the candles the signal engine is using. Read-only: returns [(check, PASS|WARN|FAIL, detail)].
    Bad candles never change a signal here; this only tells you when the data deserves doubt."""
    out = []
    try:
        if df is None or not isinstance(df, pd.DataFrame) or df.empty:
            return [("Candles present", "FAIL", "no data")]
        need = [c for c in ("Open", "High", "Low", "Close") if c in df.columns]
        if len(need) < 4:
            return [("OHLC columns", "FAIL", "missing " + ", ".join(sorted({"Open", "High", "Low", "Close"} - set(df.columns))))]
        o, h, l, c = (pd.to_numeric(df[k], errors="coerce") for k in ("Open", "High", "Low", "Close"))
        n = len(df)
        nan_rows = int(pd.concat([o, h, l, c], axis=1).isna().any(axis=1).sum())
        out.append(("Missing prices", "PASS" if nan_rows == 0 else ("WARN" if nan_rows / n < 0.02 else "FAIL"), f"{nan_rows} of {n} candles have a blank price"))
        nonpos = int(((o <= 0) | (h <= 0) | (l <= 0) | (c <= 0)).sum())
        out.append(("Zero / negative prices", "PASS" if nonpos == 0 else "FAIL", f"{nonpos} candles"))
        bad_hl = int(((h < pd.concat([o, c], axis=1).max(axis=1) - 1e-9) | (l > pd.concat([o, c], axis=1).min(axis=1) + 1e-9)).sum())
        out.append(("High/Low consistent with Open/Close", "PASS" if bad_hl == 0 else ("WARN" if bad_hl / n < 0.02 else "FAIL"), f"{bad_hl} candles break High>=max(O,C) or Low<=min(O,C)"))
        idx = df.index
        if isinstance(idx, pd.DatetimeIndex):
            dups = int(idx.duplicated().sum())
            out.append(("Duplicate timestamps", "PASS" if dups == 0 else "WARN", f"{dups} duplicates"))
            out.append(("Sorted by time", "PASS" if idx.is_monotonic_increasing else "FAIL", "timestamps in order" if idx.is_monotonic_increasing else "timestamps out of order"))
        ret = c.pct_change().abs()
        jumps = int((ret > 0.08).sum())
        out.append(("Extreme 1-candle jumps (>8%)", "PASS" if jumps == 0 else "WARN", f"{jumps} candles (bad tick or a real gap)"))
        if "Volume" in df.columns:
            v = pd.to_numeric(df["Volume"], errors="coerce")
            zero_share = float((v.fillna(0) <= 0).mean())
            out.append(("Volume present", "PASS" if zero_share < 0.5 else "WARN", f"{zero_share * 100:.0f}% of candles have zero volume (normal for indices)"))
        try:
            mins = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "1h": 60, "1d": 1440}.get(str(timeframe), 5)
            if isinstance(idx, pd.DatetimeIndex) and mins < 1440:
                last = idx[-1]
                now = pd.Timestamp(ist_now())
                last_naive = last.tz_localize(None) if getattr(last, "tzinfo", None) else last
                age_min = (now.tz_localize(None) - last_naive).total_seconds() / 60.0
                nowt = ist_now()
                live = nowt.weekday() < 5 and (9 * 60 + 15) <= nowt.hour * 60 + nowt.minute <= (15 * 60 + 30)
                if live:
                    out.append(("Last candle fresh", "PASS" if age_min <= 3 * mins + 2 else "WARN", f"last candle is {age_min:.0f} min old"))
                else:
                    out.append(("Last candle fresh", "PASS", "market closed, age not checked"))
        except Exception:
            pass
    except Exception as exc:
        out.append(("Validation ran", "WARN", f"{type(exc).__name__}: {exc}"))
    return out


def _ec_render_system_health(analysis, data):
    try:
        err = safe_read_csv(ERROR_LOG_FILE, pd.DataFrame(columns=["DateTime", "Source", "Message"]))
    except Exception:
        err = pd.DataFrame()
    recent = 0
    try:
        if not err.empty:
            dt = pd.to_datetime(err["DateTime"], errors="coerce")
            recent = int((dt > (pd.Timestamp(ist_now()).tz_localize(None) - pd.Timedelta(hours=1))).sum())
    except Exception:
        recent = 0
    yd = rs.YAHOO_FETCH_DIAGNOSTICS if isinstance(rs.YAHOO_FETCH_DIAGNOSTICS, dict) else {}
    feed_ok = isinstance(data, pd.DataFrame) and not data.empty
    breaker = max(0, int(rs.YAHOO_NET_DOWN_UNTIL - pytime.time()))
    c = st.columns(5)
    c[0].metric("Price feed", "Online" if feed_ok else "No candles", str(globals().get("active_data_source", "n/a")))
    c[1].metric("Yahoo", str(yd.get("status", "n/a")), f"{yd.get('rows', 0)} rows")
    c[2].metric("Yahoo pause", f"{breaker}s" if breaker else "None")
    c[3].metric("Errors (last hour)", recent, f"{len(err)} logged" if len(err) else None)
    c[4].metric("Build", str(APP_BUILD_ID)[-14:])
    c3 = st.columns(3)
    c3[0].metric("Last full run (s)", st.session_state.get("ec_last_run_secs", "n/a"))
    _fs = list(rs.LAST_FETCH_SECONDS.values())
    c3[1].metric("Slowest data fetch (s)", max(_fs) if _fs else "n/a")
    c3[2].metric("Background fetches running", sum(1 for f in rs.FETCH_PENDING.values() if not f.done()))
    if st.button("🧹 Clear cache & reset feeds", key="ec_clear_cache_btn_health"):
        _ec_clear_everything()
        st.rerun()
    c2 = st.columns(3)
    c2[0].metric("Storage", "Persistent" if _storage_is_permanent() else "Temporary")
    c2[1].metric("Auto-refresh", "On" if (globals().get("auto_refresh") and AUTO_REFRESH_AVAILABLE) else "Off")
    c2[2].metric("Server time (IST)", ist_now().strftime("%H:%M:%S"))
    if not err.empty:
        with st.expander("Last 5 logged errors"):
            st.dataframe(err.tail(5), use_container_width=True, hide_index=True)
    try:
        _dq = _validate_candles(data, globals().get("timeframe", "5m"))
        _bad = sum(1 for r in _dq if r[1] == "FAIL"); _warn = sum(1 for r in _dq if r[1] == "WARN")
        with st.expander(f"Data quality — {'all clear' if not (_bad or _warn) else f'{_bad} fail, {_warn} warn'}", expanded=bool(_bad)):
            st.dataframe(pd.DataFrame(_dq, columns=["Check", "Result", "Detail"]), use_container_width=True, hide_index=True)
            st.caption("Read-only checks on the candles in use. They never change a signal; they tell you when the data deserves doubt.")
    except Exception as _dq_err:
        log_app_error("data_quality_panel", _dq_err)
    try:
        if exw is not None:
            with st.expander("Background exit worker (Auto Exit without refresh)", expanded=False):
                _hb = exw.heartbeat_age()
                _alive = exw.is_alive()
                st.write(f"Thread alive: **{_alive}** · Market hours now: **{exw.market_open()}** · Last check: **{exw.STATUS['last_tick'] or '-'}**"
                         f" ({'-' if _hb is None else str(int(_hb)) + 's ago'}) · Note: {exw.STATUS['last_note']}")
                st.write(f"Checks: {exw.STATUS['ticks']} · Auto exits: {exw.STATUS['exits']} · Scale-outs: {exw.STATUS['partials']}"
                         + (f" · Last error: {exw.STATUS['last_error']}" if exw.STATUS["last_error"] else ""))
                if exw.EVENTS:
                    st.dataframe(pd.DataFrame({"Recent worker events": list(exw.EVENTS)}), use_container_width=True, hide_index=True)
                st.caption("Paper trades only. Runs while the server process is awake; Yahoo price may lag the exchange; exit happens at the price "
                           "the worker saw, which can be beyond the exact stop level in a fast move.")
    except Exception as _wk_panel_err:
        log_app_error("exit_worker_panel", _wk_panel_err)
    try:
        if bgj is not None:
            _bg = [(k, bgj.peek(k)) for k in ("nifty30", "opps", "opps_idx")]
            with st.expander("Background jobs (scanner / opportunities)"):
                st.dataframe(pd.DataFrame([{"Job": k, "Last finished (s ago)": (round(v["age"]) if v["age"] is not None else None),
                                            "Running": v["running"], "Last run took (s)": round(v["seconds"], 1), "Last error": v["error"] or ""}
                                           for k, v in _bg]), use_container_width=True, hide_index=True)
    except Exception as _bg_err:
        log_app_error("bg_status_panel", _bg_err)


def _ec_render_real_readiness():
    """Real-trade readiness: what the dashboard would still lack before real money, plus the blocked-signal replay as an account. Read-only."""
    if rdy is None:
        return
    st.markdown("### Real-trade readiness")
    try:
        _set = _gs_replay_settings()
        _file = os.path.join(DATA_DIR, "gate_blocks.csv")
        _facts = {"storage_permanent": _storage_is_permanent(), "upstox_token": bool(st.session_state.get("upstox_access_token")),
                  "squareoff_on": bool(st.session_state.get("sq_on", False)), "kill_switch": True}
        _d = globals().get("data")
        _facts["feed_ok"] = bool(isinstance(_d, pd.DataFrame) and not _d.empty)
        try:   # candle age only while the market is open
            _n = ist_now().replace(tzinfo=None)
            if _facts["feed_ok"] and _n.weekday() < 5 and 9 * 60 + 25 <= _n.hour * 60 + _n.minute <= 15 * 60 + 30:
                _li = pd.Timestamp(_d.index[-1])
                _li = _li.tz_convert("Asia/Kolkata").tz_localize(None) if _li.tzinfo is not None else _li
                _facts["candle_age_min"] = max((_n - _li).total_seconds() / 60.0, 0.0)
        except Exception:
            pass
        try:
            _err = safe_read_csv(ERROR_LOG_FILE, pd.DataFrame(columns=["DateTime", "Source", "Message"]))
            _dt = pd.to_datetime(_err["DateTime"], errors="coerce")
            _recent = _dt > (pd.Timestamp(ist_now()).tz_localize(None) - pd.Timedelta(hours=1))
            _facts["errors_last_hour"] = int(_recent.sum())
            if int(_recent.sum()):
                _facts["errors_top"] = ", ".join(f"{k} x{v}" for k, v in _err.loc[_recent, "Source"].astype(str).value_counts().head(3).items())
        except Exception:
            pass
        try:
            if exw is not None:
                _facts["worker_alive"] = bool(exw.is_alive())
        except Exception:
            pass
        try:
            _rs = load_risk_state()
            _facts.update({"risk_daily_limit": float(_rs.loc[0, "DailyLossLimit"]), "risk_max_trades": int(_rs.loc[0, "MaxTradesPerDay"]),
                           "risk_pct": float(_rs.loc[0, "RiskPerTradePct"])})
        except Exception:
            pass
        try:
            _j = load_journal()
            if _j is not None and not _j.empty:
                _st = _j["Status"].astype(str).str.upper()
                _cl = _j[_st == "CLOSED"].copy()
                _facts["closed_trades"] = int(len(_cl))
                _op = _j[_st == "OPEN"]
                _t0 = pd.to_datetime(_op["DateTime"], format="%d-%m-%Y %H:%M:%S", errors="coerce")
                _facts["open_older_than_1d"] = int((_t0 < (pd.Timestamp(ist_now()).tz_localize(None) - pd.Timedelta(days=1))).sum())
                if len(_cl):
                    _en = pd.to_datetime(_cl["DateTime"], format="%d-%m-%Y %H:%M:%S", errors="coerce")
                    _ex = pd.to_datetime(_cl["ExitTime"], format="%d-%m-%Y %H:%M:%S", errors="coerce")
                    _fast = (((_ex - _en).dt.total_seconds()) <= 120)
                    _facts["suspect_fast_exits"] = int(_fast.sum())
                    _facts["valid_closed_trades"] = int((~_fast).sum())                       # trades that did not close within 2 minutes of entry
                    _cl = _cl[~_fast.fillna(False)]                                           # the track record leaves the instant exits out
                    _rk = (pd.to_numeric(_cl["EntryPrice"], errors="coerce") - pd.to_numeric(_cl["StopLoss"], errors="coerce")).abs() * pd.to_numeric(_cl["Quantity"], errors="coerce")
                    _rr = (pd.to_numeric(_cl["PnL"], errors="coerce") / _rk.where(_rk > 0)).dropna()
                    if len(_rr):
                        _facts["journal_expectancy_r"] = float(_rr.mean())
                    try:   # losses far beyond the planned stop (stop checked late / app closed / gap): execution, not strategy
                        _pn = pd.to_numeric(_cl["PnL"], errors="coerce")
                        _bad = (_pn < 0) & (-_pn > 1.5 * _rk) & (_rk > 0)
                        _facts["gap_trades"] = int(_bad.sum())
                        _facts["gap_rupees"] = float((-_pn[_bad] - _rk[_bad]).sum())
                        _facts["valid_loss_rupees"] = float(-_pn[_pn < 0].sum())
                    except Exception:
                        pass
        except Exception as _je:
            log_app_error("readiness_journal", _je)
        _sc, _eq = None, pd.DataFrame()
        if tsm is not None:
            try:
                _gdf = db_read(_file)
                _sc, _eq = tsm.scorecard(_gdf, independent=_set["independent"], rules=_set["rules"], capital=_set["capital"], risk_pct=_set["risk_pct"], **_set["kw"])
            except Exception as _se:
                log_app_error("readiness_scorecard", _se)
        _facts["replay"] = _sc
        _chk = rdy.evaluate(_facts)
        _pct, _blk = rdy.score(_chk)
        _c = st.columns(3)
        _c[0].metric("Paper-dashboard readiness", f"{_pct}%")
        _c[1].metric("Blockers for real money", _blk)
        _c[2].metric("Verdict", "NOT ready for real money" if _blk else "No blockers found")
        _icon = {"PASS": "✓", "WARN": "⚠", "FAIL": "✗"}
        st.dataframe(pd.DataFrame([{"": _icon[c["Status"]], "Area": c["Area"], "Check": c["Check"], "Status": c["Status"], "Blocks real money": "YES" if c["Blocks real money"] else "",
                                    "Detail": c["Detail"]} for c in _chk]), use_container_width=True, hide_index=True)
        try:
            _vj = load_journal()
            if _vj is not None and not _vj.empty:
                _vst = _vj["Status"].astype(str).str.upper()
                _ven = pd.to_datetime(_vj["DateTime"], format="%d-%m-%Y %H:%M:%S", errors="coerce")
                _vex = pd.to_datetime(_vj["ExitTime"], format="%d-%m-%Y %H:%M:%S", errors="coerce")
                _vc = _vj[(_vst == "CLOSED") & (((_vex - _ven).dt.total_seconds()) <= 60) & _vj["Notes"].astype(str).str.contains("Option paper", regex=False)]
                if not _vc.empty:
                    with st.expander(f"Suspected fake option trades: {len(_vc)} closed within 1 minute (old premium bug) - review and void"):
                        st.caption("These closed in seconds with huge premium jumps, so they are almost certainly price-mismatch artefacts. Voiding takes them out of P&L, win rate, reports and any "
                                   "learning that reads the journal (a backup copy of the journal is written first). Nothing is deleted.")
                        _vl = {int(i): f"#{int(i)} {r.get('DateTime','')} {r.get('Symbol','')} entry {r.get('EntryPrice','')} exit {r.get('ExitPrice','')} PnL {r.get('PnL','')}" for i, r in _vc.iterrows()}
                        _vp = st.multiselect("Trades to void", list(_vl.keys()), default=list(_vl.keys()), format_func=lambda k: _vl[k], key="rdy_void_pick")
                        if st.button("Void selected trades", key="rdy_void_btn", disabled=not _vp):
                            _vn, _vm = void_trades(_vp, "voided by user: instant-exit option price bug")
                            (st.success if _vn else st.error)(_vm)
                            if _vn:
                                st.rerun()
        except Exception as _ve:
            log_app_error("readiness_void_helper", _ve)
        if _sc:
            st.markdown("**If every blocked signal had been traded anyway (the account you would have had by overriding every block)** (Settings > Rule blocker counter decides the rules, costs and risk limits)")
            _m = st.columns(4)
            _m[0].metric("Trades", _sc["trades"])
            _m[0].caption(f"over {_sc['days']} day(s)")
            _m[1].metric("Win rate", f"{_sc['win_pct']}%")
            _m[2].metric("Avg R per trade", f"{_sc['avg_r']:+.2f}")
            _m[3].metric("Profit factor", "n/a" if _sc["profit_factor"] is None else _sc["profit_factor"])
            _m2 = st.columns(4)
            _sg = lambda v: ("+" if v >= 0 else "-") + f"Rs {abs(v):,.0f}"          # a loss reads as - and shows red/down, a profit as + and green/up
            _m2[0].metric("Total result", f"{_sc['total_r']:+.1f} R", _sg(_sc["total_rupees"]))
            _m2[1].metric("Max drawdown (fall from the peak)", f"-{_sc['max_dd_r']:.1f} R", _sg(-_sc["max_dd_rupees"]))
            _m2[2].metric("Longest losing streak", _sc["max_losing_streak"])
            _m2[3].metric("Worst day", f"{_sc['worst_day_r']:+.1f} R")
            if not _eq.empty:
                st.line_chart(_eq.set_index("Exit")["Cumulative R"])
            st.caption(f"Rs figures assume every trade risks {_set['risk_pct']:g}% of Rs {_set['capital']:,.0f} (Rs {_set['risk_rs']:,.0f} per 1R), lots are not rounded, and charges follow the rates in Settings.")
        st.caption("Read-only. FAIL items marked 'Blocks real money' cannot all be solved inside this dashboard (broker order placement, a stop that works while the app is off). "
                   "The replay trades are signals the dashboard BLOCKED, tested as if taken: a loss there means the blocks protected you. The paper track record (closed trades the dashboard "
                   "really took, without the instant exits) is what says whether its allowed signals have an edge.")
    except Exception as _re:
        log_app_error("real_readiness", _re)
        st.warning(f"Readiness check could not be completed: {type(_re).__name__}: {_re}")


def _ec_render_validation_and_readiness(analysis):
    st.subheader("✅ Daily Feature Validation & Production Readiness")
    _ec_render_real_readiness()
    if st.button("Run validation now", key="ec_validate_btn"):
        with st.spinner("Running checks..."):
            st.session_state["ec_validation"] = {"rows": _ec_run_feature_validation(analysis, globals().get("data_source")), "at": now_str()}
    v = st.session_state.get("ec_validation")
    if not v:
        st.info("Press 'Run validation now' to test the Yahoo feed, WebSocket, signals, database, scanner, AI engine and risk manager.")
        return
    rows = v["rows"]
    passed = sum(1 for r in rows if r[1] == "PASS")
    failed = sum(1 for r in rows if r[1] == "FAIL")
    warn = sum(1 for r in rows if r[1] == "WARN")
    score = round(100 * (passed + 0.5 * warn) / max(1, len(rows)))
    icon = {"PASS": "✓", "WARN": "⚠", "FAIL": "✗"}
    c = st.columns(4)
    c[0].metric("Production Readiness", f"{score}%")
    c[1].metric("Passed", passed)
    c[2].metric("Failed", failed)
    c[3].metric("Warning", warn)
    st.dataframe(pd.DataFrame([{"": icon[s], "Check": n, "Status": s, "Detail": d} for n, s, d in rows]),
                 use_container_width=True, hide_index=True)
    st.caption(f"Run at {v['at']}. Readiness = (passed + half of warnings) / total checks; the first 7 are the daily feature tests.")


def _ec_render_smart_money():
    fl = fetch_fii_dii_flows()
    if not fl.get("ok"):
        st.warning(f"FII/DII flow data is unavailable right now ({fl.get('error')}). NSE often blocks cloud servers; nothing is estimated.")
        return
    c = st.columns(3)
    for col, key, label in ((c[0], "FII", "FII / FPI"), (c[1], "DII", "DII")):
        if key in fl:
            n = fl[key]["net"]
            col.metric(f"{label} {'Buying' if n >= 0 else 'Selling'}", f"₹{abs(n):,.0f} Cr", f"Buy {fl[key]['buy']:,.0f} | Sell {fl[key]['sell']:,.0f}", delta_color="off")
    net = sum(fl[k]["net"] for k in ("FII", "DII") if k in fl)
    c[2].metric("Net", "Positive" if net >= 0 else "Negative", f"₹{net:+,.0f} Cr")
    st.caption(f"NSE cash-market provisional data for {fl.get('date') or 'latest session'}, refreshed every 10 minutes.")


def _ec_render_extra_pages(analysis, data):
    """Top Opportunities / System Health / Validation / Smart Money each have their own page.
    Only the page you are looking at is computed, so the others cost nothing."""
    plan = {"Top Opportunities": ("top_opportunities", lambda: _ec_render_top_opportunities()),
            "System Health": ("system_health", lambda: _ec_render_system_health(analysis, data)),
            "Validation": ("validation", lambda: _ec_render_validation_and_readiness(analysis)),
            "Smart Money": ("smart_money", lambda: _ec_render_smart_money())}
    if _ec_active not in plan:
        return
    name, fn = plan[_ec_active]
    _ec_section(_ec_active)
    try:
        fn()
    except Exception as exc:
        log_app_error(f"ec_extra_{name}", exc)
        st.warning(f"{name.replace('_', ' ').title()} could not be rendered: {type(exc).__name__}: {exc}")


def _ec_render_ai_lab_pages(selected, timeframe, data, analysis, backtest_trades_df):
    """Place each AI Lab tab on its page. Only the visible page's tabs are computed (keeps the app light)."""
    plan = [("AI Command Center", "command"), ("Scanner", "scanner"), ("Research Lab", "research"),
            ("Trade Replay", "replay"), ("Reports", "reports"), ("Portfolio", "portfolio")]
    for page, view in plan:
        if page != _ec_active:
            continue
        _ec_section(page)
        try:
            render_ai_lab(selected, timeframe, data, analysis, backtest_trades_df, view=view, show_header=False)
        except Exception as _lab_err:
            log_app_error(f"ai_lab_{view}", _lab_err)
            st.error(f"AI Lab error: {type(_lab_err).__name__}: {_lab_err}")
        if page == "Reports":
            try:
                _ec_render_signal_audit_report()
            except Exception as _aud_err:
                log_app_error("signal_audit_report", _aud_err)
                st.warning(f"Signal audit report could not be shown: {type(_aud_err).__name__}: {_aud_err}")


_ec_section("__always__")
selected = st.selectbox("Select Stock / Index", list(stocks.keys()))
# FINNIFTY / SMALLCAP: Yahoo's code for these indices has varied, so the first code that returns a price is used (cached for hours).
try:
    if selected in ("FINNIFTY", "SMALLCAP"):
        import price_feed as _pf
        _cands = [stocks[selected]] + [c for c in INDEX_OPP_ALTERNATES.get(selected, ()) if c != stocks[selected]]
        if selected == "FINNIFTY":
            _cands += ["^CNXFIN", "NIFTY_FIN_SERVICE.NS"]
        stocks[selected] = _pf.resolve_ticker(selected, _cands)
except Exception as _rt_err:
    log_app_error("index_ticker_resolve", _rt_err)
data_source = st.radio("Data Source", ["Yahoo", "Angel", "Upstox"], horizontal=True)
timeframe = st.selectbox("Select Time Frame", ["1m", "3m", "5m", "10m", "15m", "30m", "1h", "1d"])

_ec_section("Settings")
with st.expander("Upstox API Settings — market data only", expanded=(data_source == "Upstox")):
    st.caption("OAuth 2.0 connection for Upstox market-data APIs. Access token stays in this Streamlit session; this application does not place broker orders.")
    upstox_client_id = st.text_input("Upstox API Key / Client ID", key="upstox_client_id_input")
    upstox_client_secret = st.text_input("Upstox API Secret", type="password", key="upstox_client_secret_input")
    upstox_redirect_uri = st.text_input("Registered Redirect URI", key="upstox_redirect_uri_input")
    if upstox_client_id.strip() and upstox_redirect_uri.strip():
        _upstox_auth_params = urlencode({"response_type": "code", "client_id": upstox_client_id.strip(), "redirect_uri": upstox_redirect_uri.strip()})
        st.markdown(f"[Open Upstox secure login](https://api.upstox.com/v2/login/authorization/dialog?{_upstox_auth_params})")
    upstox_auth_code = st.text_input("Authorization code returned by Upstox", type="password", key="upstox_auth_code_input")
    if st.button("Connect / Exchange Upstox Authorization Code", key="connect_upstox_button"):
        _token, _message = upstox_exchange_authorization_code(
            upstox_client_id, upstox_client_secret, upstox_redirect_uri, upstox_auth_code
        )
        if _token:
            st.session_state["upstox_access_token"] = _token
            st.session_state["upstox_connected_at"] = now_str()
            st.success(_message)
        else:
            st.error(_message)
    if st.session_state.get("upstox_access_token"):
        st.success("Upstox market-data session token is present in this app session.")
        st.caption("Upstox access tokens expire daily (typically at 3:30 AM IST); reconnect when expired.")
        if st.button("Disconnect Upstox", key="disconnect_upstox_button"):
            st.session_state.pop("upstox_access_token", None)
            st.session_state.pop("upstox_connected_at", None)
            st.rerun()

_ec_section("__always__")
st.subheader("Market Data Refresh Controls")
refresh_col1, refresh_col2, refresh_col3 = st.columns([1.25, 1.0, 1.0])
with refresh_col1:
    refresh_market_now = st.button(
        "🔄 Manual Refresh Now", key="refresh_primary_market_data",
        type="primary", use_container_width=True,
        help="Clear market-data caches and request fresh data from the selected provider."
    )
with refresh_col2:
    auto_refresh = st.toggle(
        "Enable Auto Refresh", value=True, key="auto_refresh_enabled",
        help="Turn automatic page refresh ON or OFF. Manual refresh remains available either way."
    )
with refresh_col3:
    refresh_seconds = st.selectbox(
        "Auto interval (seconds)", [5, 10, 15, 30, 60], index=2,
        key="auto_refresh_interval_seconds", disabled=not auto_refresh
    )

if refresh_market_now:
    # Flush every market-data cache used by the board, scanner, chart and context panels.
    for _cached_fn in (
        fetch_data, fetch_yahoo_ltp, fetch_yahoo_batch, build_nifty_top30_scanner,
        get_news_events, get_option_chain_snapshot
    ):
        try:
            _cached_fn.clear()
        except Exception as _cache_clear_error:
            log_app_error("manual_refresh_cache_clear", _cache_clear_error)
    st.session_state["angel_history_cache"] = {}
    st.session_state["tf_frame_cache"] = {}
    st.session_state["last_manual_refresh_at"] = now_str()
    st.session_state["force_market_refresh"] = True
else:
    st.session_state["force_market_refresh"] = False

def _ec_clear_everything():
    """Manual reset: Streamlit caches, circuit breakers, stale candles, pending background fetches."""
    try:
        st.cache_data.clear()
    except Exception as _e:
        log_app_error("clear_cache_data", _e)
    rs.clear_all()
    for _k in ("angel_history_cache", "tf_frame_cache"):
        st.session_state[_k] = {}
    st.session_state["last_manual_refresh_at"] = now_str() + " (cache cleared)"


if st.button("🧹 Clear cache & reset feeds", key="ec_clear_cache_btn",
             help="Clears every cache, the Yahoo/NSE retry pauses and any stale prices, then reloads. Your login and journal are not touched."):
    _ec_clear_everything()
    st.rerun()

if st.session_state.get("last_manual_refresh_at"):
    st.caption("Last manual refresh: " + str(st.session_state["last_manual_refresh_at"]))
if auto_refresh and AUTO_REFRESH_AVAILABLE:
    st.caption(f"Auto refresh is ON — every {refresh_seconds} seconds. Manual refresh is still available.")
elif auto_refresh and not AUTO_REFRESH_AVAILABLE:
    st.warning("Auto refresh is enabled in the UI, but streamlit-autorefresh is unavailable. Reinstall requirements.txt and redeploy.")
else:
    st.caption("Auto refresh is OFF. Use Manual Refresh Now whenever you want fresh data.")

# Keep this above the OHLC no-data guard: the global/macro and Indian share
# boards must continue to refresh even if the selected primary chart feed fails.
# A timer-driven rerun can cancel a button click that is still being processed (BUY / SELL / CLOSE), and a
# slow rerun makes that very likely. So the timer is paused on pages where you act, not just watch.
_EC_ACTION_PAGES = ("Portfolio", "Trade Replay", "AI Command Center", "Research Lab", "Reports", "Settings")
_ec_pause_on_action = st.checkbox(
    "⏸ Pause auto refresh on Portfolio / action pages (recommended — lets BUY, SELL and CLOSE work)",
    value=True, key="ec_pause_refresh_on_action_pages",
    help="Auto refresh keeps running on Dashboard, Market, Signals, Scanner and the other view pages. "
         "On Portfolio, Trade Replay, AI, Research, Reports and Settings it waits, so a click is never cancelled by the timer."
)
_ec_keep_for_exits = st.checkbox(
    "Keep auto refresh running while Auto Exit has open paper trades (stops and targets need it)", value=True, key="ec_keep_refresh_for_auto_exit",
    help="Auto Exit only checks prices when the page refreshes. If the timer is paused on Portfolio, an open trade is not watched there. "
         "ON (default): the timer keeps running on action pages while Auto Exit has open trades. OFF: the pause above always applies."
)
_ec_bg_exit_on = st.checkbox(
    "🤖 Background exit worker (checks Auto Exit trades every ~15 s, even if no page refreshes)", value=True, key="ec_bg_exit_worker",
    help="A background thread on the server watches open paper trades that have Auto Exit ON and exits them at stop / trailing stop / "
         "targets using the latest Yahoo price, during NSE hours (Mon-Fri 09:10-15:35 IST). It works only while the app server is awake."
)
try:
    if exw is not None:
        _ec_wk_settings = {"paper_cost_bps": float(st.session_state.get("paper_cost_bps", DEFAULT_PAPER_COST_BPS))}
        for _k in LADDER_DEFAULTS:
            if _k in st.session_state:
                _ec_wk_settings[_k] = st.session_state[_k]
        _ec_wk_map = dict(stocks)
        _ec_wk_map.update(globals().get("INDEX_OPP_UNIVERSE", {}) or {})
        exw.update_config(enabled=_ec_bg_exit_on, interval=15, symbol_map=_ec_wk_map, settings=_ec_wk_settings)
        exw.ensure_started()
except Exception as _wk_err:
    log_app_error("exit_worker_config", _wk_err)
_ec_auto_needs_timer = False
try:
    _pa = globals().get("paper_auto_exit_active")
    _ec_auto_needs_timer = bool(_ec_keep_for_exits and _pa is not None and _pa())
except Exception:
    _ec_auto_needs_timer = False
_ec_timer_paused = bool(_ec_pause_on_action and _ec_active in _EC_ACTION_PAGES and not _ec_auto_needs_timer)
if _ec_timer_paused and auto_refresh:
    st.caption("⏸ Auto refresh is paused on this page so your clicks are not interrupted. Stops and targets are re-checked on every click and on the view pages.")
elif _ec_auto_needs_timer and _ec_active in _EC_ACTION_PAGES and auto_refresh:
    st.caption("🔁 Auto refresh keeps running here because Auto Exit has open paper trades. If a button click does not register, press it again, "
               "or switch to Manual Exit.")
if auto_refresh and AUTO_REFRESH_AVAILABLE and not _ec_timer_paused:
    st_autorefresh(interval=refresh_seconds * 1000, key="elite_live_market_board_refresh")

def _ec_render_option_flow_signal_point(analysis):
    """Signals page: the Option-flow point that is part of the live score."""
    try:
        of = st.session_state.get("option_flow_info_latest") or {}
        st.subheader("📊 Option flow point (OI change + live Put/Call volume)")
        if not of.get("available"):
            st.info(f"Option flow is not contributing to this signal: {of.get('summary', 'no data')}.")
            return
        c = st.columns(4)
        c[0].metric("Option flow", str(of.get("label")))
        c[1].metric("Points added to score", f"{float(of.get('signal_points', 0.0)):+.2f}")
        c[2].metric("From OI change", f"{float(of.get('oi_part', 0.0)):+.2f}")
        c[3].metric("From live volume", f"{float(of.get('vol_part', 0.0)):+.2f}")
        pts = float(of.get("signal_points", 0.0))
        side = str((analysis or {}).get("signal_type") or "").lower()
        if pts and side in ("buy", "sell"):
            agrees = (pts > 0 and side == "buy") or (pts < 0 and side == "sell")
            st.caption(("✅ Option flow agrees with" if agrees else "⚠ Option flow is against") + f" the current {side.upper()} signal. {of.get('summary')}")
        else:
            st.caption(str(of.get("summary")))
    except Exception as exc:
        log_app_error("option_flow_signal_point", exc)


def _ec_render_smart_money_signal_point(analysis):
    """Signals page: the Smart Money point that is part of the live score."""
    try:
        sm = st.session_state.get("smart_money_info_latest") or {}
        st.subheader("🏦 Smart Money point (FII / DII)")
        if not sm.get("available"):
            st.info(f"Smart money is not contributing to this signal: {sm.get('summary', 'no data')}. Open the 🏦 Smart Money tab for details.")
            return
        c = st.columns(4)
        c[0].metric("Smart money", str(sm.get("label")))
        c[1].metric("Points added to score", f"{float(sm.get('signal_points', 0.0)):+.2f}")
        c[2].metric("FII net (₹ Cr)", f"{sm.get('fii_net', 0):+,.0f}")
        c[3].metric("DII net (₹ Cr)", f"{sm.get('dii_net', 0):+,.0f}")
        pts = float(sm.get("signal_points", 0.0))
        side = str((analysis or {}).get("signal_type") or "").lower()
        if pts and side in ("buy", "sell"):
            agrees = (pts > 0 and side == "buy") or (pts < 0 and side == "sell")
            st.caption(("✅ Smart money agrees with" if agrees else "⚠ Smart money is against") + f" the current {side.upper()} signal. {sm.get('summary')}")
        else:
            st.caption(str(sm.get("summary")))
    except Exception as exc:
        log_app_error("smart_money_signal_point", exc)


_ec_section("Settings")
with st.expander("Macro / Geo-political Bias Settings"):
    st.checkbox("Use macro bias in live signals (USD/INR, crude, DXY, US yields, VIX, US/Asia cues)", value=True, key="use_macro_bias")
    st.checkbox("Include geo-political headline scan (Google News RSS, no API key)", value=True, key="use_geo_news")
    st.checkbox("Hard-block entries against an extreme macro backdrop", value=False, key="macro_hard_block")
    st.checkbox("Use Smart Money (FII / DII cash flows) in live signals", value=True, key="use_smart_money")
    st.checkbox("Use live option flow (OI change + Put/Call volume) in live signals", value=True, key="use_option_flow")
    st.caption("Option flow adds at most +/-1 point (on top of the PCR point): day OI change decides the side, live Put/Call volume confirms or dampens it. Live only.")
    st.caption("Smart money adds at most +/-1 point to the live score (FII weighted 70%, DII 30%). Live only: not replayed in backtests.")
    st.caption("Macro adds at most +/-2 points to the live score. It is not replayed in backtests (no historical macro/news archive).")

with st.expander("Backtest costs (configurable)"):
    st.number_input(
        "Cost per side (bps of price)", min_value=0.0, max_value=50.0, value=float(DEFAULT_BACKTEST_COST_BPS), step=0.5,
        key="backtest_cost_bps",
        help="Brokerage + STT/charges + slippage, charged on entry and again on exit. 0 = old behaviour (no costs). "
             "Backtest PnL, win rate and AI training then reflect what you would really keep.")
    st.caption("Without costs a short-timeframe backtest looks better than it will trade. Set 0 to compare with the old numbers.")
    st.number_input(
        "Paper trading cost + slippage per side (bps of price)", min_value=0.0, max_value=50.0, value=2.0, step=0.5,
        key="paper_cost_bps",
        help="Charged on every paper exit (entry leg + exit leg of the closed units), so paper P&L is not better than live would be. 0 = old behaviour.")

def _ec_make_db_backup_bytes():
    """Consistent snapshot of elite.db (journal, users, paper account, risk state ...) as bytes, via SQLite's backup API."""
    import sqlite3 as _sq, tempfile as _tf
    src = _db_connect()
    tmp = _tf.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    try:
        dst = _sq.connect(tmp.name)
        with dst:
            src.backup(dst)
        dst.close()
        with open(tmp.name, "rb") as fh:
            return fh.read()
    finally:
        try:
            src.close()
        except Exception:
            pass
        try:
            os.remove(tmp.name)
        except Exception:
            pass


def _ec_restore_db_from_bytes(data):
    """Validate an uploaded elite.db and copy it over the live database. A safety copy of the current one is kept first."""
    import sqlite3 as _sq, tempfile as _tf
    tmp = _tf.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.write(data); tmp.close()
    try:
        chk = _sq.connect(tmp.name)
        ok = chk.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        tables = {r[0] for r in chk.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        chk.close()
        if not ok or not tables:
            return False, "That file is not a healthy Elite database (integrity check failed or no tables)."
        try:
            backup_file(DB_FILE)          # keeps the current database before it is replaced
        except Exception:
            pass
        up = _sq.connect(tmp.name)
        live = _db_connect()
        with _DB_LOCK:
            up.backup(live)
        live.close(); up.close()
        return True, f"Restored {len(tables)} tables. Reloading..."
    except Exception as exc:
        log_app_error("restore_db", exc)
        return False, f"Restore failed: {exc}"
    finally:
        try:
            os.remove(tmp.name)
        except Exception:
            pass


with st.expander("Permanent storage (survives redeploy / reboot)"):
    if durable_store is None:
        st.warning("durable_store.py is missing from the repository, so permanent storage is off. Upload it next to app.py and reboot. "
                   + str(globals().get("_DURABLE_IMPORT_ERROR", "")))
    else:
        _ds = durable_store.status()
        _ds_cfg = durable_store.load_local_config()
        _ds_on = st.toggle("Permanent storage ON", value=bool(_ds_cfg.get("enabled", True)), key="ec_durable_toggle",
                           help="OFF = nothing is saved to or restored from the cloud. The URL and key are kept so you can switch it back ON.")
        if _ds_on != bool(_ds_cfg.get("enabled", True)):
            durable_store.save_local_config(enabled=_ds_on)
            st.rerun()
        with st.expander("Supabase connection (type it here, or put it in Streamlit Secrets)", expanded=not _ds["has_credentials"]):
            _in_url = st.text_input("Supabase Project URL", value=str(_ds_cfg.get("SUPABASE_URL", "")), key="ec_durable_url",
                                    placeholder="https://xxxxxxxx.supabase.co")
            _in_key = st.text_input("Supabase service_role key", value="", type="password", key="ec_durable_key",
                                    placeholder="saved - leave empty to keep it" if _ds_cfg.get("SUPABASE_SERVICE_KEY") else "eyJ...",
                                    help="Project Settings -> API -> service_role. Never share it or put it in GitHub.")
            _in_bucket = st.text_input("Bucket name", value=str(_ds_cfg.get("SUPABASE_BUCKET", "") or "elite-backups"), key="ec_durable_bucket")
            _b1, _b2 = st.columns(2)
            with _b1:
                if st.button("💾 Save connection", key="ec_durable_save_cfg", use_container_width=True):
                    durable_store.save_local_config(url=_in_url, key=_in_key, bucket=_in_bucket)
                    st.success("Saved.")
                    st.rerun()
            with _b2:
                if st.button("🔌 Test connection", key="ec_durable_test_btn", use_container_width=True):
                    durable_store.save_local_config(url=_in_url, key=_in_key, bucket=_in_bucket)
                    _ok, _msg = durable_store.test_connection()
                    (st.success if _ok else st.error)(_msg)
            st.caption("⚠ A connection typed here is stored on this app's temporary disk, so it is lost when the disk is wiped. "
                       "For an automatic restore after every reboot, put the same two values in Streamlit Cloud → Settings → Secrets "
                       "(SUPABASE_URL and SUPABASE_SERVICE_KEY).")
        if not _ds_on:
            st.warning("Permanent storage is OFF. Your data lives only on Streamlit's temporary disk (use the manual backup below).")
        elif not _ds["configured"]:
            st.info("Not connected yet. Fill in the Supabase connection above and press Test connection.")
        else:
            st.success(f"Permanent storage is ON ({_ds['backend']}). The database is saved automatically about every 30 seconds when something changed.")
            if _ds["restored"]:
                st.info("♻ " + _ds["restored"])
            if _ds["blocked"]:
                st.error("The startup restore failed, so saving is paused to protect your saved copy. Press 'Restore from cloud now'. " + _ds["last_error"])
            elif _ds["last_error"]:
                st.warning(_ds["last_error"])
            st.caption("Last save: " + (_ds["last_ok"] or "not yet in this session") + f" | saves this session: {_ds['pushes']}")
            _dc1, _dc2 = st.columns(2)
            with _dc1:
                if st.button("☁ Save to cloud now", key="ec_durable_push_btn", use_container_width=True):
                    _ok, _msg = durable_store.push_now(force=True)
                    (st.success if _ok else st.error)(_msg)
            with _dc2:
                if st.button("♻ Restore from cloud now", key="ec_durable_restore_btn", use_container_width=True,
                             help="Replaces the current journal, paper account and users with the last cloud copy."):
                    _ok, _msg = durable_store.force_restore()
                    (st.success if _ok else st.error)(_msg)
                    if _ok:
                        st.rerun()

with st.expander("Backup & restore (journal, paper account, users)"):
    st.caption("Streamlit Cloud wipes its disk on redeploy or reboot. Download a backup now and then; after a reset, upload it here to get everything back.")
    try:
        st.download_button(
            "⬇ Download backup (elite_backup.db)", data=_ec_make_db_backup_bytes(),
            file_name=f"elite_backup_{ist_now().strftime('%Y%m%d_%H%M')}.db", mime="application/octet-stream",
            key="ec_db_backup_download")
    except Exception as _bk_err:
        log_app_error("backup_download", _bk_err)
        st.warning(f"Could not prepare the backup: {_bk_err}")
    _restore_file = st.file_uploader("Restore from a backup file (.db)", type=["db"], key="ec_db_restore_file")
    if _restore_file is not None:
        st.warning("Restoring replaces the current journal, paper account and users with the backup. A copy of the current data is kept first.")
        if st.button("Restore this backup now", key="ec_db_restore_btn"):
            _ok, _msg = _ec_restore_db_from_bytes(_restore_file.getvalue())
            (st.success if _ok else st.error)(_msg)
            if _ok:
                st.rerun()

with st.expander("Live edge gate (forward-tested record)"):
    st.checkbox("Block BUY / SELL signals whose forward-tested record is negative", value=True, key="live_edge_gate",
                help="Uses the Signal audit results (Reports page). A signal is turned into NO TRADE only when at least the minimum number "
                     "of similar resolved signals exists AND their average net R is zero or negative. Blocked signals are still logged "
                     "as shadow signals, so the record can recover. OFF = display only.")
    st.number_input("Minimum resolved similar signals before the gate may act", min_value=20, max_value=200, value=30, step=5, key="live_edge_min_n")
    st.caption("With fewer similar signals than this, the Signals page only shows 'collecting data' and nothing is blocked.")

with st.expander("Auto-load pages"):
    st.checkbox("Load the NIFTY Top 30 scanner and Top Opportunities automatically when their page opens", value=True,
                key="auto_load_pages",
                help="ON (default): the tables fill themselves (scanner refreshes every 3 min, opportunities every 5 min, only while that page is open). "
                     "OFF: press the Run / Rank button yourself, as before.")
    st.checkbox("Also pre-load them in the background while another page is open (uses CPU; can slow the app)", value=False, key="bg_prewarm",
                help="OFF (default): they load only when you open their page. ON: ~35 stocks are fetched and scored in the background every 5-10 minutes, "
                     "which competes with the live page for the server's CPU.")

with st.expander("Early alert strictness"):
    st.checkbox(
        "Stricter EARLY ALERT: price on the right side of VWAP and ADX rising (above 15)",
        value=True, key="strict_early_alert",
        help="On (default) = fewer false early alerts in sideways markets. Off = old rule (EMA9 vs EMA21 and RSI only). "
             "Confirmed and Strong alerts are unchanged.")

with st.expander("Multi-timeframe (MTF) trend check"):
    st.checkbox("A timeframe counts Bullish / Bearish only if price agrees with the EMA20 vs EMA50 trend (affects the live signal)", value=True, key="mtf_price_check",
                help="ON (default): EMA20 > EMA50 AND price above EMA20 = Bullish (mirror for Bearish). If they disagree the timeframe shows Neutral and adds no point to the score. "
                     "OFF = old rule, EMA20 vs EMA50 only, which lags after a sharp move. The backtest does not use MTF, so its numbers do not change.")

    st.checkbox("Let a confirmed breakdown / breakout pass the MTF alignment rule (needs Bearish/Bullish BOS or CHOCH, SuperTrend and EMA200 all agreeing, and no timeframe against it)", value=False, key="mtf_relax_on",
                help="OFF (default) = the old strict rule: at least 2 timeframes must agree. ON = when the EMA lines are only lagging (Neutral) but structure, SuperTrend and EMA200 all agree, "
                     "that single rule no longer blocks the trade. All other blockers still apply. Live signal only; the backtest has no MTF so it does not change.")

with st.expander("Opening price and market status"):
    st.checkbox("Show market state (LIVE / PRE-OPEN / CLOSED), opening price, previous close, gap and day high / low on the Dashboard", value=True, key="mc_on",
                help="Display only. Opening price is the first candle of the latest session in the loaded data. It never changes a signal.")

with st.expander("Entry stretch warning"):
    st.checkbox("Warn when a BUY is overbought / a SELL is oversold, or price is far from EMA20 (warning only, never blocks)", value=True, key="ew_on",
                help="Shown in 'Why this signal?' and when you press a paper BUY / SELL. It does not change the signal and does not stop the order.")
    _ew1, _ew2, _ew3 = st.columns(3)
    _ew1.number_input("BUY warns at RSI at or above", min_value=55.0, max_value=90.0, value=68.0, step=1.0, key="ew_rsi_hi")
    _ew2.number_input("SELL warns at RSI at or below", min_value=10.0, max_value=45.0, value=32.0, step=1.0, key="ew_rsi_lo")
    _ew3.number_input("Warn when price is this many ATR from EMA20", min_value=1.0, max_value=10.0, value=3.0, step=0.5, key="ew_stretch_atr")

with st.expander("Rule blocker counter"):
    st.checkbox("Record and show which rule blocked each clear bullish / bearish lean (info only, never changes a signal)", value=True, key="gs_on",
                help="Writes one small row per blocked candle to gate_blocks.csv (kept to the last ~6000 rows) and shows the counts on the Signals page.")
    st.checkbox("Also show the result after costs and slippage (using the real stop and target)", value=True, key="gs_net_on",
                help="Adds 'Net R' columns to the 'What price did AFTER the block' table. 1R = your real stop distance (the larger of 1 ATR and 0.1% of price). Display only.")
    st.radio("What to test the blocked signals on", ["Auto", "Index only", "Option premium only"], index=0, key="gs_basis", horizontal=True,
             help="Auto = the option premium (real contract, real stop and T1 from the option plan) when Upstox is logged in, otherwise the index. "
                  "Index only = always the index price. Option premium only = premium results only; rows saved without a login are left out.")
    st.radio("How to replay a blocked signal", ["Real trade rules", "Simple (stop or T1 in 12 candles)"], index=0, key="gs_method", horizontal=True,
             help="Real trade rules = the same exits the dashboard uses on a live paper trade: stop at 1R, scale out 34% at T1 (2R), 33% at T2 (3R), the rest at T3 (4R), "
                  "stop moved to entry after T1 and to T1 after T2, trailing stop after T1, held until stopped or the trading day ends. Simple = the older quick test.")
    st.checkbox("Count one trade at a time only (skip blocked candles that fall inside an earlier replayed trade)", value=True, key="gs_indep",
                help="Neighbouring blocked candles are the same move. ON = a replayed trade has to close before the next one counts, so the number of trades is what you could really have taken. "
                     "Only used with 'Real trade rules'.")
    st.markdown("**Make the replay behave like a real broker account** (replay and tests only)")
    _rr1, _rr2, _rr3 = st.columns(3)
    _rr1.checkbox("Order fills at the NEXT candle's open", value=True, key="gs_next_open",
                  help="A real order is sent after the signal candle closes, so it fills at the next price, not at the signal candle's close.")
    _rr2.number_input("Fill slippage on the index (ATR)", min_value=0.0, max_value=1.0, value=0.05, step=0.01, key="gs_entry_slip_atr",
                      help="Added against you on the entry fill (index only; option fills use the bid-ask spread).")
    _rr3.selectbox("Broker intraday square-off", ["15:15", "15:20", "Off (hold to the last candle)"], index=0, key="gs_squareoff",
                   help="A broker closes intraday positions near the close by itself. The replay closes every open trade at this time.")
    st.checkbox("Use the real Indian charges (brokerage per order, STT, exchange, SEBI, stamp duty, GST)", value=True, key="gs_exact",
                help="Replaces the flat cost percentages. Index trades are costed like futures, option trades like options. Each scale-out is its own order and pays brokerage.")
    _rc1, _rc2, _rc3 = st.columns(3)
    _rc1.number_input("Capital for the replay (Rs)", min_value=10000.0, max_value=100000000.0, value=100000.0, step=10000.0, key="gs_capital")
    _rc2.number_input("Assumed bid-ask spread when not recorded (% of premium)", min_value=0.0, max_value=10.0, value=1.0, step=0.25, key="gs_spread_pct")
    _rc3.checkbox("Apply my dashboard risk rules (max trades per day, daily loss limit, cooldown)", value=True, key="gs_use_risk")
    if rcs is not None:
        st.caption("Charge rates (2026 broker calculators; they change, so check with your broker):")
        _rk = list(rcs.DEFAULT_RATES.items())
        for _i in range(0, len(_rk), 5):
            _cols = st.columns(5)
            for _c, (_k, _v) in zip(_cols, _rk[_i:_i + 5]):
                _c.number_input(_k, min_value=0.0, max_value=1000.0, value=float(_v), step=0.001 if _v < 1 else 1.0, format="%.5f" if _v < 1 else "%.2f", key="gs_rate_" + _k)
    _go1, _go2 = st.columns(2)
    _go1.number_input("Option cost + assumed spread per side (% of premium)", min_value=0.0, max_value=10.0, value=1.0, step=0.25, key="gs_opt_cost_pct",
                      help="Used when the real bid and ask were not recorded for that block. Covers brokerage, STT/charges and an assumed spread on each of entry and exit.")
    _go2.number_input("Extra slippage when the option stop is hit (% of premium)", min_value=0.0, max_value=10.0, value=1.0, step=0.25, key="gs_opt_stop_slip_pct")
    st.number_input("Option brokerage + STT/charges per side (% of premium) when the real bid-ask spread was recorded", min_value=0.0, max_value=5.0, value=0.35, step=0.05, key="gs_opt_fee_pct",
                    help="When the real bid and ask were saved at the block, the cost is the real spread (buy at ask, sell at bid) plus this fee on each leg, instead of the flat % above.")
    _gn1, _gn2 = st.columns(2)
    _gn1.number_input("Cost + slippage per side (bps of price)", min_value=0.0, max_value=50.0, value=float(st.session_state.get("paper_cost_bps", 2.0)), step=0.5, key="gs_cost_bps",
                      help="Charged on entry and again on exit. Default follows the paper-trading cost setting.")
    _gn2.number_input("Extra slippage when the stop is hit (ATR)", min_value=0.0, max_value=2.0, value=0.1, step=0.05, key="gs_stop_slip_atr",
                      help="Stops usually fill a little worse than planned. 0 = exactly at the stop.")

with st.expander("Day-end square-off (paper)"):
    st.checkbox("Close all open paper trades at the time below (like a broker's intraday auto square-off)", value=False, key="sq_on",
                help="OFF (default) = nothing changes: open paper trades can stay open overnight. ON = once per trading day, at or after the time, every OPEN paper trade is closed at the "
                     "latest price the dashboard has. It runs only while the page is open or refreshing; it is not a server job.")
    st.selectbox("Square-off time (IST)", ["15:15", "15:20", "15:25"], index=0, key="sq_time")
    st.caption("Index trades close at the selected symbol's current price; trades in other symbols use their last known price.")

with st.expander("Trade timing guard"):
    st.checkbox(
        "Block paper orders in time slots that have lost money (needs 15+ closed trades in that hour and timeframe)",
        value=True, key="timing_guard_data",
        help="Uses your own closed paper trades, net of costs. Does nothing until enough trades exist, then stops you repeating a losing slot.")
    st.checkbox(
        "Also block entries in the first 15 and last 20 minutes of the session",
        value=False, key="timing_guard_windows",
        help="Off = only a warning is shown in those windows. On = BUY/SELL is refused then.")
    st.number_input("Cooldown after an exit (minutes, same symbol and direction; 0 = off)", 0, 240, 0, 5, key="cooldown_min",
                    help="After a trade closes, a NEW manual entry in the same symbol and direction is refused for this many minutes. "
                         "Stops re-entering at the same level right after an exit. 0 (default) = no cooldown.")
    st.checkbox("Option mode: do not open the same contract again while it is open or just closed", value=True, key="opt_dup_guard",
                help="Stops a second paper entry in the SAME option contract (same strike, expiry, CE/PE) within the minutes below. Two clicks in a few seconds doubled the risk "
                     "on one setup and counted one idea as two losing trades. Off = old behaviour (no check).")
    st.number_input("Same-contract wait (minutes, after the last entry or exit in that contract)", 1, 240, 10, 1, key="opt_dup_min")
    st.caption("The guard only affects manual paper BUY / SELL clicks. Signals, scanner and alerts are not changed. Closing positions is never blocked.")

with st.expander("Option buying guards (chop, IV crush, trend test)"):
    st.checkbox("Refuse new OPTION buys when the market is choppy (Choppiness Index above the limit)", value=True, key="chop_guard_on",
                help="Choppiness Index (14 candles) above 61.8 means a range / whipsaw market, where bought options decay. Only paper OPTION entries are refused; index paper trades and signals are unchanged.")
    st.number_input("Choppiness limit", 40.0, 90.0, 61.8, 0.1, key="chop_limit")
    st.checkbox("Refuse new OPTION buys on IV crush (India VIX falling fast today)", value=True, key="vix_guard_block",
                help="On = option paper entries are refused while India VIX is down by more than the % below versus the previous close. Off = the warning tag still shows, nothing is refused. "
                     "Note: VIX often moves 3-5% in a day, so this can block often.")
    st.number_input("IV crush: VIX fall limit (%)", 0.5, 20.0, 2.5, 0.5, key="vix_crush_pct")
    st.checkbox("Trending Market = ADX >= 25 only (ignore the EMA20/EMA50 spread test)", value=True, key="trend_adx_only",
                help="Off = old rule (ADX >= 25 AND EMA20-EMA50 spread >= 0.3% of price), which said 'No' in many strong trends.")

with st.expander("Meta-label model"):
    st.checkbox("Show the learned win chance on live BUY / SELL signals", value=True, key="meta_model_on",
                help="Learns from your own resolved signal record. Stays silent until 200+ signals are resolved and it beats a plain win-rate baseline on newer signals.")
    st.checkbox("Gate: turn the model's weakest-third signals into NO TRADE", value=False, key="meta_model_gate",
                help="Off (default) = display only. On = only when the model has proved that its weakest third lost money on newer signals. Blocked signals are kept as shadow rows.")
    st.caption("It can only tighten a signal, never create or relax one.")

with st.expander("Profit ladder (stops profit turning into loss)"):
    st.checkbox("Turn the profit ladder ON for auto-exit paper trades", value=False, key="profit_lock_on",
                help="OFF (default) = exits work exactly as before. ON = the trailing stop is raised from each trade's best price, in the steps below. "
                     "It only ever tightens a stop; targets T1/T2/T3 and quantities are unchanged.")
    c1, c2 = st.columns(2)
    c1.number_input("Stop to entry + charges at (R profit)", 0.5, 3.0, 1.25, 0.05, key="pl_be_arm_r")
    c2.number_input("...plus this buffer (R)", 0.0, 0.5, 0.05, 0.01, key="pl_be_buffer_r")
    c1.number_input("Give-back protection starts at (R)", 0.5, 4.0, 1.5, 0.05, key="pl_gb_arm_r")
    c2.number_input("At +2R lock this much profit (R, after charges)", 0.0, 2.0, 0.75, 0.05, key="pl_lock2_r")
    c1.number_input("Allowed give-back below +2R (share of peak profit)", 0.1, 0.9, 0.50, 0.05, key="pl_gb_low")
    c2.number_input("Allowed give-back +2R to +3R", 0.1, 0.9, 0.40, 0.05, key="pl_gb_mid")
    c1.number_input("Allowed give-back above +3R", 0.1, 0.9, 0.30, 0.05, key="pl_gb_high")
    st.checkbox("Strong opposite signal: exit half of what is left", value=False, key="pl_opp_exit_on",
                help="Only for a STRONG signal on the selected symbol. A single unit cannot be halved, so it is protected at entry + charges instead.")
    st.checkbox("Time stop: close a trade that has not reached T1 and has weak profit", value=False, key="pl_time_stop_on",
                help="Candle limits: 1m 20, 3m 15, 5m 12, 10m 10, 15m 8, other 8.")
    st.number_input("Weak profit means below (R)", 0.0, 2.0, 0.5, 0.05, key="pl_weak_r")
    st.caption("Starting numbers are my choices, not tested on your data. Compare ON vs OFF in paper for 1-2 weeks. The background exit worker (if ON) checks the stop about every 15 s "
               "while the app server is awake; otherwise only on page refresh. Applies to auto-exit paper trades only.")

with st.expander("Trend-ride exit (Exit Score, EMA20 trail, SuperTrend)"):
    st.checkbox("Turn Trend-ride mode ON for auto-exit paper trades", value=False, key="tr_ride_on",
                help="OFF (default) = Trend Health and Exit Score are shown as advice only and exits work exactly as before. "
                     "ON = for Auto Exit trades the stop is tightened by the Exit Score reading (EMA20 trail, breakeven, last swing) and the trade is closed on "
                     "Exit Recommended (Exit Score above the limit, structure break or SuperTrend against). Stops only ever tighten. The initial ATR stop is unchanged.")
    st.checkbox("Also skip the fixed T1 / T2 / T3 scale-outs while a fresh reading manages the trade", value=False, key="tr_ride_no_targets",
                help="ON = no partial exits at T1/T2/T3; the trade ends by trailing stop or Exit Recommended. OFF = targets work as before.")
    th1, th2 = st.columns(2)
    th1.number_input("Hold below this Exit Score", 10.0, 60.0, 40.0, 1.0, key="th_hold_max")
    th2.number_input("Exit Recommended at / above", 50.0, 95.0, 70.0, 1.0, key="th_exit_min")
    st.caption("Needs trade_health.py. A reading older than 10 minutes is ignored. The background worker computes its own reading from Yahoo 1-minute candles, "
               "so Trend-ride works without a page open (server awake). Starting numbers are design choices, not tested on your data - compare in paper first.")

with st.expander("Structure break (BOS / CHOCH) and Futures OI (Upstox)"):
    st.checkbox("BOS / CHOCH points (BOS +2.0, CHOCH +2.5 when a break happened in the last 5 candles)", value=True, key="sb_on",
                help="Uses only confirmed swing points (3 candles left and right), so it never repaints. A break must still be holding. Turning it OFF restores the old score exactly.")
    st.checkbox("Futures open-interest read (Upstox): Long/Short Buildup +2.0, Short Covering / Long Unwinding +0.5 and a breakout/breakdown block", value=True, key="foi_on",
                help="Needs the Upstox data source and a logged-in token. With Yahoo/Angel data it contributes 0 points and blocks nothing.")
    st.number_input("Futures OI look-back (candles)", 2, 30, 5, 1, key="foi_window")
    st.checkbox("Volume Profile from FUTURES volume (for indices that have no volume): POC / value area, up to +-1.0", value=False, key="fvp_on",
                help="OFF (default) = Volume Profile stays unavailable for NIFTY/SENSEX exactly as before. ON = the nearest-expiry future's volume is used (Upstox only). "
                     "Stocks with their own volume are not changed. If the futures volume cannot be loaded, it contributes 0.")
    st.caption("These change the BUY/SELL score when active. They are not validated on your data yet: watch a few paper days, and turn them OFF here if the signals look worse.")

with st.expander("Trade plan, chase check and open-trade alert"):
    st.checkbox("Show the Trade plan card on the Dashboard (buy/sell levels prepared BEFORE the signal)", value=True, key="tp_on",
                help="Display only. Shows trigger, pullback zone, stop and targets for both sides, and whether the live signal is already late.")
    st.checkbox("Alert when an open trade no longer matches the live signal", value=True, key="flip_on",
                help="Display only. Nothing is exited automatically.")
    st.checkbox("Lock the whole plan (entry, stop, T1-T3) once shown, so it does not change every refresh", value=True, key="tp_lock",
                help="ON = the first plan shown for each side stays fixed. It is replaced only when price closes beyond its stop, reaches T1, misses the entry by more than 1.5 ATR, "
                     "runs more than 4 ATR away, the day changes, or you press 'Take the new levels now'. The card also says each moment whether to wait, enter or skip. Display only. "
                     "OFF = the old plan that is recalculated at every refresh.")
    st.checkbox("Hold the BUY / SELL trigger level once shown (do not let a rolling high / low run away from the price)", value=True, key="tp_freeze",
                help="Support and Resistance here are the lowest low / highest high of the last 20 candles, so on a falling market the SELL trigger keeps sliding down with the price and never gets reached. "
                     "ON = the level first shown is kept until it is hit, the price moves more than 4 ATR away, or the day changes. Display only. OFF = the old moving trigger.")
    st.number_input("Opening range (minutes)", 5, 60, 15, 5, key="tp_or_minutes")
    st.number_input("Stretch limit: ATR distance from EMA20 that counts as 'late'", 0.5, 6.0, 2.0, 0.1, key="chase_atr")
    st.checkbox("Anti-chase guard: turn BUY / SELL into NO TRADE when price is already stretched past that limit", value=False, key="chase_guard_on",
                help="OFF (default) = signals are exactly as before and the card only warns. ON = a stretched signal becomes NO TRADE with the reason 'wait for a pullback'. "
                     "It also applies inside the backtest. Not validated on your data yet: test it on paper first.")

with st.expander("Option plan (premium levels for ATM / ITM / OTM)"):
    st.checkbox("Show the Option plan inside the Trade plan card (CE for BUY, PE for SELL; NIFTY, BANKNIFTY, SENSEX)", value=True, key="op_on",
                help="Display only. Converts the index stop and targets into estimated option premium levels. Nothing is traded and no signal changes.")
    _op1, _op2, _op3 = st.columns(3)
    _op1.number_input("Lots (for Rs risk figures)", 1, 100, 1, 1, key="op_lots")
    _op2.number_input("Assumed time to reach target (minutes)", 5, 240, 30, 5, key="op_hold")
    _op3.number_input("Assumed IV % (0 = default per index)", 0.0, 80.0, 0.0, 1.0, key="op_iv")
    st.caption("Premiums come from a Black-Scholes model with an assumed IV, so they are estimates (+-15-25%). Type the real ATM premium inside the card for better accuracy. "
               "BANKNIFTY has no weekly options (monthly only); NIFTY weekly is Tuesday, SENSEX weekly is Thursday. Lot size and expiry shown are fallbacks: confirm with your broker.")

with st.expander("Money flow indicators (MFI, Chaikin Money Flow, Chaikin oscillator)"):
    st.checkbox("Show money flow from Upstox futures candles under the signal analytics (info only, not used in the score)", value=True, key="mf_on",
                help="The index has no volume, so the nearest futures contract's candles are used. Needs the Upstox login. It never changes a signal.")

with st.expander("Option chain source and live volume flow"):
    st.checkbox("Take the option chain (Call/Put volume, PCR, OI) from Upstox instead of NSE", value=False, key="uoc_on",
                help="OFF (default) = exactly as before: NSE (works for NIFTY and BANKNIFTY, often blocked on cloud servers). ON = Upstox first (needs the Upstox login), "
                     "and it also gives SENSEX; if Upstox returns nothing the app falls back to NSE. PCR then uses the nearest expiry only. "
                     "This changes the option part of the BUY/SELL score for SENSEX (new) and may shift it slightly for NIFTY/BANKNIFTY, so watch a few paper days.")
    st.selectbox("Live flow window (minutes)", [5, 10, 15, 30], index=2, key="ovf_window",
                 help="Call / Put volume ADDED over this window = latest day-total minus the total this long ago. Shorter = more reactive but noisier. 15 is the old fixed value. "
                     "It also feeds the +-0.5 option-flow point in the signal.")
    st.caption("The Upstox chain was written from Upstox's public documentation and could not be tested against the live service here. If it returns nothing, the error log "
               "shows 'upstox_option_chain' and the app silently uses NSE.")

with st.expander("Option premium paper trading (buy CE / PE) - needs Upstox login"):
    st.checkbox("Trade option premium instead of the index (BUY signal = buy ATM CALL, SELL signal = buy ATM PUT)", value=False, key="opt_on",
                help="OFF (default) = paper trades use the index price exactly as before. ON = the BUY / SELL button opens a paper position in the nearest-expiry ATM option, "
                     "priced from the Upstox live quote, sized in lots. Only buying options (no writing). Works for NIFTY, BANKNIFTY, FINNIFTY, SENSEX when the Upstox token is connected.")
    st.selectbox("Option strike to buy", ["ATM", "ITM-1", "OTM-1", "OTM-2"], index=0, key="opt_strike",
                 help="ATM (default) = the old behaviour. ITM-1 = one strike in the money (higher delta, costs more). OTM-1 / OTM-2 = cheaper but need a bigger move.")
    st.checkbox("Take stop and targets from the index trade plan (premium levels worked out from the index stop / T1-T3 and the REAL premium)", value=True, key="opt_use_plan",
                help="ON = the option stop and T1/T2/T3 follow the index signal's stop and targets, converted to premium with a delta/time-decay model anchored on the live premium. "
                     "OFF = the fixed % levels below. If the conversion fails for any reason, the fixed % levels are used.")
    st.checkbox("Also exit the option when the INDEX hits its stop (while a dashboard page is open)", value=True, key="opt_index_exit",
                help="Your option can lose value even before the premium stop is reached. This closes it as soon as the index crosses the stop level.")
    _oc1, _oc2, _oc3, _oc4 = st.columns(4)
    _oc1.number_input("Lots", 1, 50, 1, 1, key="opt_lots")
    _oc2.number_input("Stop loss % of premium", 5.0, 90.0, 30.0, 5.0, key="opt_sl_pct")
    _oc3.number_input("T1 % gain", 5.0, 300.0, 25.0, 5.0, key="opt_t1_pct")
    _oc4.number_input("T2 % gain", 10.0, 500.0, 50.0, 5.0, key="opt_t2_pct")
    st.number_input("T3 % gain", 20.0, 1000.0, 80.0, 5.0, key="opt_t3_pct")
    st.caption("Starting numbers are design choices, not tested on your data. Option trades are exited by the same stop / T1-T3 / trail engine, using the option premium. "
               "They are managed only while a dashboard page is open (premium comes from your Upstox session); the background worker cannot fetch option premiums on its own. "
               "Square off before expiry - expired contracts have no quote.")

with st.expander("Advanced context (VWAP, money flow, choppiness, opening range, divergence)"):
    st.checkbox("Let advanced context nudge the BUY/SELL score (max ±1.0)", value=False, key="af_score_on",
                help="OFF (default) = shown only, signal unchanged (shadow mode). Like Smart Money, this is live-only and is not replayed in backtests. Not validated on your data.")
    st.caption("Values use only data up to each bar (no look-ahead). Compare a few weeks in paper before switching scoring on.")

with st.expander("Trendlines (auto)"):
    st.checkbox("Draw automatic trendlines on the chart", value=True, key="tl_show",
                help="Rising support and falling resistance from confirmed swing points. Solid = 3+ touches, dotted = 2 touches (provisional).")
    st.checkbox("Let confirmed trendlines add to the BUY/SELL score (small, capped)", value=False, key="tl_score_on",
                help="OFF (default) = lines are shown only and the signal is unchanged. ON = at most +0.75 points per side from lines with 3+ touches "
                     "(bounce off support, break of support / resistance, retest). Starting values, not tested on your data.")
    tl1, tl2 = st.columns(2)
    tl1.number_input("Swing strength (bars each side)", 2, 8, 4, 1, key="tl_pivot")
    tl2.number_input("Bars looked back", 60, 300, 120, 10, key="tl_lookback")
    st.caption("A swing point is confirmed only after that many later bars, so a new swing shows with a delay. A line breaks when a close is beyond it by 0.25 ATR.")

with st.expander("Paper stop distance"):
    st.checkbox("Use a timeframe-aware minimum stop for manual paper orders", value=True, key="paper_tf_floor",
                help="ON (default): when the live signal does not give its own levels, the fallback stop is at least 0.1% (1m), 0.15% (3m), 0.2% (5m), "
                     "0.25% (10m) or 0.3% (15m and up) of price. OFF: the old flat 0.3% for every timeframe.")
    st.caption("Applies only to the fallback plan (manual BUY/SELL when the live signal is not that side). The signal's own stop and targets are unchanged.")

with st.expander("Correlated exposure"):
    st.checkbox("Warn when a new paper order would stack on open positions that move together", value=True, key="exposure_guard_on",
                help="Same direction + same group (all indices are one group; stocks group by sector). Warning only, unless 'Refuse' below is on.")
    st.number_input("Warn at this many open positions in the same group and direction", 1, 10, 2, key="exposure_guard_max")
    st.checkbox("Refuse the order instead of only warning", value=False, key="exposure_guard_block",
                help="Off (default) = warning only. On = BUY/SELL is refused when the limit is reached. Closing is never blocked.")
    st.caption("Only affects manual paper BUY / SELL clicks. Signals, scanner and alerts are unchanged.")

with st.expander("Strict STRONG signal rule (optional)"):
    st.checkbox(
        "Require higher-timeframe agreement for STRONG BUY / STRONG SELL", value=False, key="strict_strong_htf",
        help="Off (default) = old rule: any one of higher-timeframe bias, MTF majority, breakout or volume spike is enough. "
             "On = higher-timeframe agreement is mandatory AND a breakout/volume confirmation is needed. Fewer STRONG signals, stronger ones. "
             "Only applies to live signals; the backtest has no higher-timeframe data so it is unchanged.")
    st.caption("Normal BUY / SELL signals are not affected, only the upgrade to STRONG.")

with st.expander("Signal Engine Weights (configurable)"):
    st.caption("Multipliers applied to each scoring group before the BUY/SELL decision. 1.0 = default. Mandatory thresholds (ADX 20, MTF 2, min R:R 2.0) are applied separately and are not weight-dependent.")
    _wcols = st.columns(3)
    _cur_w = dict(st.session_state.get("signal_weights") or SIGNAL_WEIGHTS)
    _new_w = {}
    for _i, _g in enumerate(SIGNAL_WEIGHTS):
        with _wcols[_i % 3]:
            _new_w[_g] = st.number_input(f"{_g} weight", 0.0, 3.0, float(_cur_w.get(_g, 1.0)), 0.1, key=f"weight_{_g}")
    st.session_state["signal_weights"] = _new_w
    st.caption(f"Settings: MANDATORY_ADX={MANDATORY_ADX} | MANDATORY_MTF_ALIGN_COUNT={MANDATORY_MTF_ALIGN_COUNT} | MIN_RR_REQUIRED={MIN_RR_REQUIRED} | STRICT_TRADE_ONLY_STRONG={STRICT_TRADE_ONLY_STRONG}")

with st.expander("Telegram Alert Settings"):
    telegram_enabled = st.checkbox("Enable Telegram Alerts", value=False)
    telegram_bot_token = st.text_input("Telegram Bot Token", type="password")
    telegram_chat_id = st.text_input("Telegram Chat ID")
    try:
        if exw is not None:
            exw.update_config(enabled=bool(st.session_state.get("ec_bg_exit_worker", True)),
                              notify=({"token": telegram_bot_token, "chat_id": telegram_chat_id} if (telegram_enabled and telegram_bot_token and telegram_chat_id) else None))
    except Exception as _nt_err:
        log_app_error("exit_worker_notify", _nt_err)
    auto_send_telegram = st.checkbox("Auto-send only High Quality New Signals", value=False)

with st.expander("News Filter API"):
    news_provider = st.selectbox(
        "News Provider", ["Marketaux", "NewsAPI (legacy)"], index=0,
        key="news_provider_selection",
        help="Marketaux is the primary financial-news provider. NewsAPI is retained as a legacy fallback option."
    )
    st.caption(
        "There is no separate provider login popup inside this dashboard. "
        "Marketaux authenticates with the API token from your Marketaux account dashboard."
    )
    if news_provider == "Marketaux":
        if "marketaux_api_token_input" not in st.session_state:
            st.session_state["marketaux_api_token_input"] = (
                st.session_state.get("marketaux_api_token_saved") or _read_news_secret("MARKETAUX_API_TOKEN")
            )
        marketaux_api_token = st.text_input(
            "Marketaux API Token", type="password", key="marketaux_api_token_input",
            help="Paste the API token from your Marketaux account dashboard. It stays in this app session only."
        )
        news_api_key = str(
            marketaux_api_token or st.session_state.get("marketaux_api_token_saved") or ""
        ).strip()
        if marketaux_api_token:
            st.session_state["marketaux_api_token_saved"] = news_api_key
    else:
        if "newsapi_legacy_key_input" not in st.session_state:
            st.session_state["newsapi_legacy_key_input"] = (
                st.session_state.get("newsapi_legacy_key_saved") or _read_news_secret("NEWSAPI_API_KEY")
            )
        newsapi_legacy_key = st.text_input(
            "NewsAPI Key (legacy provider)", type="password", key="newsapi_legacy_key_input"
        )
        news_api_key = str(
            newsapi_legacy_key or st.session_state.get("newsapi_legacy_key_saved") or ""
        ).strip()
        if newsapi_legacy_key:
            st.session_state["newsapi_legacy_key_saved"] = news_api_key

    # Bind the visible test result to a hash of the token, so changing the token
    # automatically invalidates an old green success indicator without exposing it.
    _news_token_fingerprint = hashlib.sha256(news_api_key.encode("utf-8")).hexdigest() if news_api_key else ""
    _stored_news_test_fingerprint = st.session_state.get("news_api_test_token_fingerprint", "")
    if _stored_news_test_fingerprint and _stored_news_test_fingerprint != _news_token_fingerprint:
        st.session_state.pop("news_api_test_result", None)
        st.session_state.pop("news_api_test_token_fingerprint", None)

    if st.button(
        f"Test {news_provider} API Connection",
        key="test_news_api_connection_button",
        use_container_width=True,
        disabled=not bool(news_api_key),
    ):
        with st.spinner(f"Checking {news_provider} API token…"):
            _test_result = test_news_provider_connection(news_api_key, news_provider)
        st.session_state["news_api_test_result"] = _test_result
        st.session_state["news_api_test_token_fingerprint"] = _news_token_fingerprint

    _visible_news_test = st.session_state.get("news_api_test_result")
    if _visible_news_test and st.session_state.get("news_api_test_token_fingerprint") == _news_token_fingerprint:
        if _visible_news_test.get("ok"):
            st.success(_visible_news_test.get("message", "News API connection successful."))
        else:
            st.error(_visible_news_test.get("message", "News API connection failed."))
    else:
        st.info("Enter your API token and press Test API Connection. The result will show whether the provider accepted the token.")

    news_filter_enabled = st.checkbox(
        "Enable News Filter", value=False, key="news_filter_enabled"
    )
    news_lookback_hours = st.selectbox(
        "News risk lookback (hours)", [3, 6, 12, 24], index=1,
        key="news_lookback_hours"
    )
    news_article_limit = st.selectbox(
        "Maximum articles", [5, 10, 15, 20], index=1,
        key="news_article_limit"
    )
    st.checkbox("Match whole words only (so 'war' does not fire on 'software' or 'warning')", value=True, key="news_wordmatch",
                help="ON = fewer false blocks. OFF = the original plain text match (any text containing a risk word blocks new entries). The risk-word list itself is unchanged.")
    if news_filter_enabled:
        if news_api_key:
            st.caption(f"{news_provider} news filter is enabled. Token is masked and is not saved to a CSV file.")
        else:
            st.warning(f"Enter your {news_provider} API key. The news filter will pause new signal entries until the provider can be checked.")

with st.expander("Economic News Keyword Filter", expanded=False):
    st.caption("Filters fetched news headlines using the economic event keywords listed below. This is a keyword-based news filter, not an official economic calendar.")
    economic_keyword_text = st.text_input(
        "Economic event keywords (comma-separated)",
        value=st.session_state.get("economic_keyword_text", "RBI, CPI, GDP, NFP, FOMC"),
        key="economic_keyword_text",
        help="Edit the plain-text list. Matching is case-insensitive against available headline, source and entity text."
    )
    economic_calendar_filter_enabled = st.checkbox(
        "Enable economic keyword filter", value=True, key="economic_calendar_filter_enabled"
    )
    economic_keywords = [
        item.strip().casefold() for item in str(economic_keyword_text).split(",") if item.strip()
    ]
    st.caption("Active keywords: " + (", ".join(item.upper() for item in economic_keywords) if economic_keywords else "None"))
    st.markdown("**Important:** This filter only searches fetched news headlines and related text for matching keywords. It does not confirm event dates, release times, or whether an announcement is scheduled. Verify official schedules separately.")

with st.expander("Angel One API Settings"):
    # Submit the four credentials together. A Streamlit form prevents partial
    # reruns while a password field is being edited and avoids stale widget reads.
    with st.form("angel_connect_form", clear_on_submit=False):
        angel_api_key = st.text_input(
            "Angel API Key", type="password", key="angel_api_key_input"
        )
        angel_client_code = st.text_input(
            "Angel Client Code", key="angel_client_code_input"
        )
        angel_pin = st.text_input(
            "Angel PIN", type="password", key="angel_pin_input"
        )
        angel_totp_secret = st.text_input(
            "Angel TOTP Secret", type="password", key="angel_totp_secret_input"
        )
        connect_angel = st.form_submit_button("Test Angel Login", use_container_width=True)

    ws_enable = st.checkbox(
        "Use Angel WebSocket as Primary Live Feed", value=True,
        key="angel_ws_primary_enable_v17",
        help="WebSocket is used first for live LTP. If it is disconnected or stale, REST LTP polling is used as fallback. Historical OHLC candles still come from the broker REST candle API."
    )
    polling_mode = st.checkbox(
        "Enable Angel LTP Polling Fallback", value=True,
        key="angel_ltp_polling_fallback_v17",
        help="Automatically use Angel REST LTP if the WebSocket is not connected or its last tick is stale."
    )
    st.caption("WebSocket is primary for live LTP. REST polling is the automatic fallback. Historical OHLC candles continue to come from the broker REST Candle API. Turn the dashboard Auto Refresh ON to repaint incoming WebSocket ticks on screen; manual refresh remains available.")

    if connect_angel:
        # Use the values submitted by the form directly; do not depend on a
        # subsequent rerun to populate password-widget session state.
        _submitted_api = str(angel_api_key or "").strip()
        _submitted_client = str(angel_client_code or "").strip()
        _submitted_pin = str(angel_pin or "").strip()
        _submitted_totp = str(angel_totp_secret or "").strip()
        _submitted_missing = []
        if not _submitted_api:
            _submitted_missing.append("API Key")
        if not _submitted_client:
            _submitted_missing.append("Client Code")
        if not _submitted_pin:
            _submitted_missing.append("PIN")
        if not _submitted_totp:
            _submitted_missing.append("TOTP Secret")

        if _submitted_missing:
            st.session_state["angel_credentials_login_ok"] = False
            st.error("Angel login was not attempted. Missing: " + ", ".join(_submitted_missing))
        else:
            # Keep the credentials only in this Streamlit server session.
            # They are never written to CSV, logs, or displayed in diagnostics.
            st.session_state["angel_saved_api_key"] = _submitted_api
            st.session_state["angel_saved_client_code"] = _submitted_client
            st.session_state["angel_saved_pin"] = _submitted_pin
            st.session_state["angel_saved_totp_secret"] = _submitted_totp
            angel, session = angel_login(
                _submitted_api, _submitted_client, _submitted_pin,
                _submitted_totp, force_refresh=True
            )
            if angel and session:
                st.session_state["angel_credentials_login_ok"] = True
                st.success("Angel One Login Successful. Authenticated session is ready.")
            else:
                st.session_state["angel_credentials_login_ok"] = False
                st.error("Angel login failed. Check API key, Client Code, PIN and TOTP Secret, and review the app error log.")

    ws_action_col1, ws_action_col2 = st.columns(2)
    with ws_action_col1:
        if st.button("Stop WebSocket"):
            st.session_state["ws_manual_pause_requested"] = True
            stop_angel_websocket()
            sync_ws_state_to_session()
            st.warning("WebSocket stopped. REST LTP polling fallback will remain available.")
    with ws_action_col2:
        if st.button("Reconnect / Resume WebSocket"):
            st.session_state["ws_manual_pause_requested"] = False
            ws_set_state(retry_exhausted=False, retries=0)
            st.success("WebSocket reconnect requested. It will start on this rerun.")

# Resolve credentials from the visible widgets first, then the independent
# server-session copy saved during Test Angel Login. This avoids losing them
# when Streamlit cleans up widget state during reruns/auto-refresh.
angel_api_key = str(
    st.session_state.get("angel_api_key_input")
    or st.session_state.get("angel_saved_api_key")
    or angel_api_key or ""
).strip()
angel_client_code = str(
    st.session_state.get("angel_client_code_input")
    or st.session_state.get("angel_saved_client_code")
    or angel_client_code or ""
).strip()
angel_pin = str(
    st.session_state.get("angel_pin_input")
    or st.session_state.get("angel_saved_pin")
    or angel_pin or ""
).strip()
angel_totp_secret = str(
    st.session_state.get("angel_totp_secret_input")
    or st.session_state.get("angel_saved_totp_secret")
    or angel_totp_secret or ""
).strip()

# Mirror any currently entered widget values into the session copy as well.
# Nothing is written to disk; these values live only in the Streamlit session.
if all((angel_api_key, angel_client_code, angel_pin, angel_totp_secret)):
    st.session_state["angel_saved_api_key"] = angel_api_key
    st.session_state["angel_saved_client_code"] = angel_client_code
    st.session_state["angel_saved_pin"] = angel_pin
    st.session_state["angel_saved_totp_secret"] = angel_totp_secret

_ec_section("Market")
# This board intentionally renders before the selected OHLC pipeline. It remains
# visible if Angel/Yahoo chart candles are unavailable later in the script.
if _ec_active == "Market":      # display-only; skipped on other pages to save a few seconds per refresh
    render_live_global_india_market_board()
    try:
        if st.session_state.get("use_macro_bias", True):
            render_macro_outlook(build_macro_context(None, use_geo_news=st.session_state.get("use_geo_news", True)))
    except Exception as _macro_ui_err:
        log_app_error("macro_outlook_render", _macro_ui_err)


ticker = stocks[selected]

if timeframe == "1m":
    yf_interval, yf_period = "1m", "7d"
elif timeframe == "3m":
    yf_interval, yf_period = "1m", "7d"
elif timeframe == "5m":
    yf_interval, yf_period = "5m", "30d"
elif timeframe == "10m":
    yf_interval, yf_period = "5m", "30d"
elif timeframe == "15m":
    yf_interval, yf_period = "15m", "30d"
elif timeframe == "30m":
    yf_interval, yf_period = "30m", "60d"
elif timeframe == "1h":
    yf_interval, yf_period = "60m", "180d"
else:
    yf_interval, yf_period = "1d", "3y"

data = pd.DataFrame()
yahoo_primary_rows = 0
yahoo_fallback_rows = 0
active_data_source = data_source
angel_candles_response = None
angel_candle_diagnostics = {"status": "not_requested"}
angel_ltp_value = None
angel_ltp_status = "not_requested"
angel_ltp_source = "Not requested"
upstox_ltp_value = None
upstox_instrument_key = None
angel_session_ready = False

if "last_good_candles_by_key" not in st.session_state:
    st.session_state["last_good_candles_by_key"] = {}

# A successful login stores the authenticated SmartAPI object/session.  Use
# this same session for both candle history and LTP polling.
_angel_cache_key = f"{angel_client_code}_{angel_api_key}"
_angel_cached_session = st.session_state.get("angel_session")
_angel_session_ready = bool(
    st.session_state.get("angel_api") is not None
    and isinstance(_angel_cached_session, dict)
    and _angel_cached_session.get("data")
    and st.session_state.get("angel_cache_key") == _angel_cache_key
)
# Distinguish missing inputs from an authenticated-session cache. After a Cloud
# redeploy/restart, in-memory SmartAPI sessions are reset and the user must log in
# again in this running app session. A prior successful login from an older build
# is not proof that this new session is authenticated.
_angel_missing_fields = []
if not str(angel_api_key).strip():
    _angel_missing_fields.append("API Key")
if not str(angel_client_code).strip():
    _angel_missing_fields.append("Client Code")
if not _angel_session_ready:
    if not str(angel_pin).strip():
        _angel_missing_fields.append("PIN")
    if not str(angel_totp_secret).strip():
        _angel_missing_fields.append("TOTP Secret")
# Credentials typed into widgets are NOT proof of authentication. Only a
# successful SmartAPI session for this exact client/API key counts as logged in.
# Until Test Angel Login succeeds, use Yahoo rather than attempting broker data.
_angel_credentials_ready = bool(_angel_session_ready)

_ec_section("__always__")   # data-feed status / price messages must be visible on every page, not only Market
st.info(
    f"Market data request: {data_source} | {selected} | {timeframe}. "
    "Angel live LTP priority: WebSocket primary with REST polling fallback. Upstox uses V3 LTP and Historical Candle REST APIs. "
    "Network requests use bounded timeouts; optional market-board and walk-forward jobs no longer block initial page load."
)

if data_source != "Angel":
    _ws_snapshot = ws_get_state()
    if _ws_snapshot.get("should_run"):
        stop_angel_websocket()

if data_source == "Upstox":
    _upstox_token = str(st.session_state.get("upstox_access_token", "")).strip()
    if st.session_state.pop("upstox_token_expired", False):
        st.error("Your Upstox session expired (tokens expire daily). Reconnect under Settings. Using Yahoo Finance meanwhile.")
    if not _upstox_token:
        st.warning("Upstox is not logged in. Automatically switching to Yahoo Finance for market data.")
        with st.spinner(f"Yahoo Finance fallback: loading {ticker} ({yf_interval})…"):
            data = fetch_data(ticker, yf_interval, yf_period)
        yahoo_fallback_rows = int(len(data))
        if not data.empty:
            active_data_source = "Yahoo"
    else:
        with st.spinner(f"Upstox: resolving {selected} and loading {timeframe} candles…"):
            upstox_instrument_key = resolve_upstox_instrument_key(selected)
            if upstox_instrument_key:
                data = fetch_upstox_candles(_upstox_token, upstox_instrument_key, timeframe)
                upstox_ltp_value = fetch_upstox_ltp(_upstox_token, upstox_instrument_key)
            else:
                data = pd.DataFrame()
                st.error(f"Upstox instrument master could not resolve {selected}. No candles or quote were fabricated.")
        if data.empty:
            with st.spinner(f"Upstox candles unavailable; trying Yahoo Finance fallback for {selected}…"):
                _upstox_yahoo_fallback = fetch_data(ticker, yf_interval, yf_period)
            if not _upstox_yahoo_fallback.empty:
                data = _upstox_yahoo_fallback
                active_data_source = "Yahoo"
                st.warning("Upstox historical candles unavailable. Using clearly-labelled Yahoo Finance OHLC fallback; Upstox LTP remains separate if available.")
        else:
            st.caption(f"Upstox instrument: {upstox_instrument_key} | Historical candles: Upstox V3")

elif data_source == "Angel":
    if not _angel_credentials_ready:
        _ws_snapshot = ws_get_state()
        if _ws_snapshot.get("should_run"):
            stop_angel_websocket()
        missing_text = ", ".join(_angel_missing_fields) or "authenticated Angel session"
        angel_ltp_status = "not_requested_missing_credentials"
        angel_candle_diagnostics = {
            "status": "not_requested",
            "reason": f"Required fields/session missing: {missing_text}",
        }
        st.warning(
            f"Angel One is not logged in (missing: {missing_text}). Automatically switching to Yahoo Finance for market data."
        )
        with st.spinner(f"Yahoo Finance fallback: loading {ticker} ({yf_interval})…"):
            data = fetch_data(ticker, yf_interval, yf_period)
        yahoo_fallback_rows = int(len(data))
        if not data.empty:
            active_data_source = "Yahoo"
    else:
        # WebSocket is the primary live-LTP source. REST polling is requested
        # only when the socket is not connected, has no tick yet, or its tick is stale.
        _ws_manual_paused = bool(st.session_state.get("ws_manual_pause_requested", False))
        _ws_snapshot = ws_get_state()
        _ws_retry_blocked_for_same_symbol = bool(
            _ws_snapshot.get("retry_exhausted", False)
            and str(_ws_snapshot.get("symbol")) == str(selected)
        )
        if ws_enable and not _ws_manual_paused and not _ws_retry_blocked_for_same_symbol:
            start_angel_websocket(angel_api_key, angel_client_code, angel_pin, angel_totp_secret, selected)
        elif (not ws_enable or _ws_manual_paused) and _ws_snapshot.get("should_run"):
            stop_angel_websocket()

        _ws_quote = ws_live_quote(
            max_age_seconds=max(20, int(refresh_seconds) * 2 if auto_refresh else 20),
            symbol_name=selected
        ) if ws_enable else None
        if _ws_quote is not None:
            angel_ltp_value = _ws_quote
            angel_ltp_status = "received_websocket_primary"
            angel_ltp_source = "Angel WebSocket (Primary)"
        elif polling_mode:
            with st.spinner(f"Angel One: WebSocket unavailable/stale; requesting REST LTP fallback for {selected}…"):
                angel_ltp_value = get_angel_ltp_polling(
                    angel_api_key, angel_client_code, angel_pin,
                    angel_totp_secret, selected
                )
            angel_ltp_status = "received_polling_fallback" if angel_ltp_value is not None else "polling_fallback_no_quote"
            angel_ltp_source = "Angel REST Polling (Fallback)" if angel_ltp_value is not None else "No live quote"
        else:
            if ws_enable and st.session_state.get("ws_manual_pause_requested", False):
                angel_ltp_status = "websocket_manually_paused"
                angel_ltp_source = "WebSocket paused; no polling quote"
            elif ws_enable and ws_get_state().get("retry_exhausted", False):
                angel_ltp_status = "websocket_retry_limit_reached"
                angel_ltp_source = "WebSocket reconnect required"
            else:
                angel_ltp_status = "websocket_waiting_no_polling_fallback" if ws_enable else "all_live_quote_sources_disabled"
                angel_ltp_source = "Waiting for WebSocket tick" if ws_enable else "Live quote disabled"

        angel_interval = map_angel_interval(timeframe)
        with st.spinner(f"Angel One: requesting {angel_interval} historical candles for {selected}…"):
            angel_candles_response = get_angel_candles_cached(
                angel_api_key, angel_client_code, angel_pin,
                angel_totp_secret, selected, angel_interval,
                force_refresh=bool(refresh_market_now or st.session_state.get("force_market_refresh", False))
            )
        angel_candle_diagnostics = summarize_angel_candle_response(angel_candles_response)
        data = candles_to_df(angel_candles_response)

        angel_history_key = f"{selected}|{angel_interval}"
        if not data.empty:
            last_good_map = st.session_state.get("last_good_candles_by_key", {})
            last_good_map[angel_history_key] = angel_candles_response
            st.session_state["last_good_candles_by_key"] = last_good_map
        else:
            last_good_map = st.session_state.get("last_good_candles_by_key", {})
            last_good = last_good_map.get(angel_history_key)
            data = candles_to_df(last_good)
            if not data.empty:
                st.warning(f"Angel One returned no usable new candles for {selected} / {angel_interval}; showing only the last successful history for this same instrument/timeframe.")

        # Transparent secondary OHLC fallback: keep Angel as the selected broker
        # for LTP, but use Yahoo history if Angel's candle endpoint is empty.
        if data.empty:
            with st.spinner(f"Angel candles unavailable; trying Yahoo Finance fallback for {selected}…"):
                yahoo_fallback = fetch_data(ticker, yf_interval, yf_period)
            yahoo_fallback_rows = int(len(yahoo_fallback))
            if not yahoo_fallback.empty:
                data = yahoo_fallback
                active_data_source = "Yahoo"
                _why = (angel_candle_diagnostics or {}).get("message") or "empty response"
                _code = (angel_candle_diagnostics or {}).get("error_code")
                st.warning("Angel One candle history is unavailable "
                           f"(reason: {_why}{' | code ' + str(_code) if _code else ''}). "
                           "Using Yahoo Finance OHLC as a clearly-labelled fallback; Angel LTP polling remains separate.")

else:
    with st.spinner(f"Yahoo Finance: loading {ticker} ({yf_interval})…"):
        data = fetch_data(ticker, yf_interval, yf_period)
    yahoo_primary_rows = int(len(data))
    _yahoo_diag = dict(rs.YAHOO_DIAG_BY_KEY.get((str(ticker), str(yf_interval), str(yf_period)), rs.YAHOO_FETCH_DIAGNOSTICS))
    if data.empty:
        st.error(
            f"Yahoo OHLC fetch failed for {ticker} / {yf_interval}. "
            f"Status: {_yahoo_diag.get('status', 'unknown')}. "
            f"Reason: {_yahoo_diag.get('error') or 'No candles returned'}. "
            "Check Streamlit Cloud network access and Yahoo availability; no candles are fabricated."
        )
    else:
        st.caption(
            f"Yahoo data: {_yahoo_diag.get('source') or 'Yahoo Finance'} | "
            f"{len(data)} candles | "
            f"Last candle: {data.index[-1]}"
            + (" | STALE: live refresh failed, showing last good data" if _yahoo_diag.get("status") == "stale" else "")
        )
    if data.empty and _angel_credentials_ready:
        # Optional failover if Yahoo is temporarily unavailable but the user has
        # already connected Angel One in this same session.
        angel_interval = map_angel_interval(timeframe)
        angel_candles_response = get_angel_candles_cached(
            angel_api_key, angel_client_code, angel_pin,
            angel_totp_secret, selected, angel_interval,
            force_refresh=bool(refresh_market_now or st.session_state.get("force_market_refresh", False))
        )
        angel_candle_diagnostics = summarize_angel_candle_response(angel_candles_response)
        angel_fallback = candles_to_df(angel_candles_response)
        if not angel_fallback.empty:
            data = angel_fallback
            active_data_source = "Angel"
            st.warning("Yahoo Finance returned no OHLC rows. Using connected Angel One candle history as a clearly-labelled fallback.")

if data.empty:
    _ec_section("Dashboard")   # price / feed status belongs on the Dashboard (was landing on the hidden Market page)
    _ec_render_early_price(data)   # replaces the "Loading live price" placeholder with the reason
    # Quote retrieval is independent of OHLC history: even if Yahoo candles fail,
    # show a clearly-labelled latest quote/bar when Yahoo can provide one.
    if data_source == "Yahoo":
        _yahoo_empty_quote = fetch_yahoo_ltp(ticker)
        if _yahoo_empty_quote.get("price") is None:
            try:   # last resort: one lightweight spark request (skipped while Yahoo is in its retry pause)
                _sp = (_yahoo_spark_quotes([ticker]).get(ticker) or {}) if pytime.time() >= rs.YAHOO_NET_DOWN_UNTIL else {}
                if _sp.get("price") is not None:
                    _yahoo_empty_quote = {"price": _sp["price"], "source": "Yahoo spark quote", "status": "spark_fallback", "timestamp": None}
            except Exception as _sp_err:
                log_app_error("dashboard_spark_quote", _sp_err)
        if _yahoo_empty_quote.get("price") is not None:
            _ec_nodata_price = float(_yahoo_empty_quote["price"])
            st.metric(
                f"Yahoo latest available price — {_yahoo_empty_quote.get('source', 'Yahoo')}",
                f"{float(_yahoo_empty_quote['price']):,.2f}",
            )
            st.caption(
                f"Yahoo quote/bar timestamp: {_yahoo_empty_quote.get('timestamp') or 'N/A'} | "
                f"Status: {_yahoo_empty_quote.get('status')} | "
                "This is not guaranteed exchange-real-time LTP."
            )
        else:
            st.warning("Yahoo quote and intraday candles are both unavailable. Check the Yahoo fetch diagnostic above and the deployment network/logs.")
            try:
                _why = {k: v for k, v in dict(rs.YAHOO_LAST_ERRORS).items() if str(k) == str(ticker)} or dict(list(rs.YAHOO_LAST_ERRORS.items())[-3:])
                st.caption(f"Yahoo diagnostics: {rs.YAHOO_FETCH_DIAGNOSTICS} | last errors: {_why}")
            except Exception:
                pass
    if data_source == "Angel" and (polling_mode or ws_enable):
        if angel_ltp_value is not None:
            st.metric(f"Angel One Latest Traded Price — {angel_ltp_source}", f"{angel_ltp_value:,.2f}")
        elif angel_ltp_status == "not_requested_missing_credentials":
            st.warning(
                "Angel LTP polling was skipped because the current app session is not authenticated. "
                f"Missing: {', '.join(_angel_missing_fields) or 'Angel session'}."
            )
        elif angel_ltp_status == "no_quote":
            st.warning("Angel LTP request was attempted but returned no usable quote. Check the broker response, exchange/symbol mapping and token.")
        else:
            st.caption(f"Angel LTP polling status: {angel_ltp_status}")
    st.warning("No usable OHLC candles were returned by the selected source or its available fallback. The chart and indicator calculations are paused rather than displaying invented candles.")
    st.subheader("Market Data Status")
    st.info(
        f"{data_source} did not return usable historical candles for {selected} ({timeframe}). "
        "Charts and indicator calculations are paused until a valid provider response is available. "
        "The market overview, paper journal and manual paper controls remain available."
    )
    st.subheader("Market Dashboard — awaiting valid OHLC candles")
    st.info("Angel login and quote polling are separate from historical candles. The dashboard will not invent OHLC bars or indicator values when both sources return no usable history.")
    _ec_section("Scanner")
    st.subheader("Major Stocks Scanner — NIFTY Top 30")
    st.caption("Yahoo Finance scanner: 30 constituents across 3m / 5m / 10m / 15m. It runs separately from the primary candle feed.")
    st.info("The scanner is deliberately not auto-started on a failed main feed. This prevents slow bulk requests from making the whole page appear blank.")
    if st.button("Run / refresh NIFTY Top 30 scanner", key="run_scanner_no_main_data"):
        fetch_yahoo_batch.clear()
        build_nifty_top30_scanner.clear()
        try:
            with st.spinner("Fetching NIFTY Top 30 in two Yahoo Finance batch requests…"):
                st.session_state["nifty30_scanner_result"] = build_nifty_top30_scanner()
            st.session_state["nifty30_scanner_last_run"] = now_str()
        except Exception as scanner_error:
            st.error(f"Scanner error: {scanner_error}")
            log_app_error("nifty_top30_scanner_ui", scanner_error)
    scanner_result = st.session_state.get("nifty30_scanner_result")
    if isinstance(scanner_result, pd.DataFrame) and not scanner_result.empty:
        st.caption("Last scanner run: " + str(st.session_state.get("nifty30_scanner_last_run", "unknown")))
        render_nifty_scanner_result(scanner_result)
    else:
        st.dataframe(blank_nifty_scanner_frame(), use_container_width=True, hide_index=True)
        st.caption("Press Run / refresh NIFTY Top 30 scanner to retrieve market data. Prices and trends are not fabricated.")
    _ec_section("Market")
    st.subheader("Charts and analytics")
    st.info("Heikin-Ashi candles, MACD, RSI, VWAP, ADX, MTF, signal scoring and backtest are paused until a real OHLC history response is received.")
    _ec_section("Reports")
    st.subheader("Saved Trade Journal")
    try:
        saved_journal = load_journal()
        st.dataframe(saved_journal.tail(100), use_container_width=True, hide_index=True)
    except Exception as journal_error:
        st.error(f"Journal error: {journal_error}")
    _ec_section("Portfolio")
    st.info("Live ticks may be unavailable outside market hours. Historical candles and live quotes depend on the selected provider and instrument permissions.")
    render_paper_trading_no_data_controls(
        selected, timeframe,
        current_price=(angel_ltp_value if data_source == "Angel" else None)
    )
    _ec_section("__always__")
    if auto_refresh and AUTO_REFRESH_AVAILABLE:
        st.caption("Auto-refresh remains active for the Global/Macro and Major Indian Stocks market board. The chart waits for valid OHLC candles.")
    elif auto_refresh and not AUTO_REFRESH_AVAILABLE:
        st.warning("Auto-refresh is enabled but streamlit-autorefresh is not installed. Install requirements.txt and redeploy.")
    _ec_section("AI Command Center")
    # Institutional Analysis, FVG, Relative Strength and the AI Trainer need candles, so they resume
    # automatically once data returns. The journal-based AI Coach does not need candles, so keep it visible.
    st.divider()
    st.header("Institutional Analysis / AI Coach")
    st.info("Institutional Analysis (structure, liquidity, order blocks, FVG, volume profile, relative strength), the ML view and the "
            "AI Backtest Trainer need valid OHLC candles. They are not removed; they appear here again as soon as data loads.")
    try:
        _coach_df = inst.ai_loss_analysis(load_journal())
        st.subheader("AI Coach (from your trade journal)")
        if _coach_df is not None and not _coach_df.empty:
            st.dataframe(_coach_df, use_container_width=True, hide_index=True)
        else:
            st.info("No losing trades found in the journal for coaching.")
    except Exception as _coach_err:
        log_app_error("ai_coach_no_data", _coach_err)
    # The journal-based AI Lab features do not need candles, so they stay available while data is down.
    _ec_render_dashboard_strip(selected, timeframe, None, None)
    _ec_render_ai_lab_pages(selected, timeframe, None, None, pd.DataFrame())
    _ec_render_extra_pages(None, None)
    st.stop()

if active_data_source != data_source:
    st.info(f"Selected source: {data_source} | Actual OHLC candle source: {active_data_source}. The data source is labelled separately so fallback data is not mistaken for broker data.")

_ec_render_early_price(data)   # price appears now, not after the whole analysis has run
_ec_section("Market")   # from here the charts / analytics belong to the Market page

if timeframe == "3m":
    data = resample_ohlcv(data, "3min")
elif timeframe == "10m":
    data = resample_ohlcv(data, "10min")

ok, msg = data_integrity_check(data, ["Open", "High", "Low", "Close", "Volume"], min_rows=2)
if not ok:
    _ec_section("__always__")   # visible on every page (it used to land on the hidden Market page)
    st.error(f"Data integrity failed: {msg}")
    st.stop()

@st.cache_data(max_entries=1, ttl=6 * 3600, show_spinner=False)
def _fut_master_rows():
    """Only the FUT rows we need from Upstox's daily instrument master."""
    keep = []
    for _r in fetch_upstox_instrument_master():
        if str(_r.get("instrument_type", "")).upper() == "FUT" and str(_r.get("segment", "")).upper() in ("NSE_FO", "BSE_FO"):
            keep.append({k: _r.get(k) for k in ("segment", "instrument_type", "underlying_symbol", "name", "expiry", "instrument_key", "trading_symbol")})
    return keep


def _foi_attach(data, selected, tf):
    """Add futures OI to the main candle frame (Upstox only). Never raises. Returns (data, info)."""
    info = {"ok": False, "message": "Futures OI needs the Upstox data source", "label": ""}
    try:
        _want_oi = bool(st.session_state.get("foi_on", True))
        _want_vp = bool(st.session_state.get("fvp_on", False))
        if foi is None or not (_want_oi or _want_vp) or data_source != "Upstox" or active_data_source != "Upstox":
            return data, info
        token = st.session_state.get("upstox_access_token", "")
        if not token:
            info["message"] = "Futures OI: Upstox token missing"
            return data, info
        cache = st.session_state.setdefault("foi_cache", {})
        key = (selected, tf)
        hit = cache.get(key)
        if hit and pytime.time() - hit["t"] <= 25:
            fut, contract, msg = hit["fut"], hit["contract"], hit["msg"]
        else:
            fut, contract, msg = foi.fetch_future_frame(_fut_master_rows(), selected, tf, lambda k, t: fetch_upstox_candles(token, k, t))
            cache[key] = {"t": pytime.time(), "fut": fut, "contract": contract, "msg": msg}
        if fut is None:
            info["message"] = msg
            return data, info
        if mfl is not None and bool(st.session_state.get("mf_on", True)):
            info["money_flow"] = mfl.summary(fut)
        out, ok, amsg = foi.align_oi(data, fut) if _want_oi else (data, False, "Futures OI is OFF")
        info.update(ok=ok, message=("Futures OI from " + contract["label"]) if ok else amsg, label=contract["label"] if contract else "")
        if _want_vp:
            out, vok, vmsg = foi.align_volume(out, fut)
            info["vp_ok"], info["vp_message"] = vok, ("Futures volume from " + contract["label"]) if vok else vmsg
        return out, info
    except Exception as exc:
        log_app_error("futures_oi_attach", exc)
        info["message"] = f"Futures OI unavailable: {type(exc).__name__}"
        return data, info


data, _foi_info = _foi_attach(data, selected, timeframe)
_ec_stage("Indicators")
data = add_indicators(data).replace([np.inf, -np.inf], np.nan).ffill()
# Keep interactive backtests bounded. Indicator columns are already computed on
# the full chart frame; 1,200 recent bars provide a responsive intraday sample.
MAX_BACKTEST_BARS = 800   # was 1200: each bar runs the full signal engine, so this directly drives page speed
backtest_data = data.tail(MAX_BACKTEST_BARS).copy()

if len(data) < 35:
    st.warning(f"Only {len(data)} candles available. Live price / chart can display, but backtest and some long-period indicators need more history.")

_ec_stage("Multi-timeframe data")
htf_interval, _ = get_higher_timeframe(timeframe)
angel_creds = (angel_api_key, angel_client_code, angel_pin, angel_totp_secret)
htf_data = get_tf_indicator_frame(active_data_source, selected, ticker, htf_interval, angel_creds)
if htf_data is None:
    htf_data = pd.DataFrame()

if not htf_data.empty:
    htf_data = htf_data.replace([np.inf, -np.inf], np.nan).ffill()
    if len(htf_data) >= 55:
        htf_latest = htf_data.iloc[-1]
        htf_bias = "bullish" if htf_latest["EMA20"] > htf_latest["EMA50"] else "bearish"
        if mtt is not None and bool(st.session_state.get("mtf_price_check", True)):
            try:   # same price check as the MTF table: EMA and price must agree, otherwise the higher timeframe gives no bias
                _hl = mtt.classify(htf_latest["EMA20"], htf_latest["EMA50"], htf_latest.get("Close"), True)[0]
                htf_bias = "bullish" if "Bullish" in _hl else "bearish" if "Bearish" in _hl else None
            except Exception:
                pass
    else:
        htf_bias = None
else:
    htf_bias = None

tiered_tf_metrics = {
    tf: get_mtf_setup_metrics(active_data_source, selected, ticker, tf, angel_creds)
    for tf in ("3m", "5m", "15m")
}

mtf_table = pd.DataFrame({
    "Timeframe": ["1m", "3m", "5m", "15m"],
    "Trend": [
        get_mtf_signal(active_data_source, selected, ticker, "1m", angel_creds),
        get_mtf_signal(active_data_source, selected, ticker, "3m", angel_creds),
        get_mtf_signal(active_data_source, selected, ticker, "5m", angel_creds),
        get_mtf_signal(active_data_source, selected, ticker, "15m", angel_creds)
    ]
})
if mtt is not None:
    mtf_table["Price vs EMA20"] = [get_mtf_price_note(active_data_source, selected, ticker, _t, angel_creds) for _t in ("1m", "3m", "5m", "15m")]

bull_count = sum("Bullish" in sig for sig in mtf_table["Trend"])
bear_count = sum("Bearish" in sig for sig in mtf_table["Trend"])
mtf_available_count = sum("N/A" not in str(sig) for sig in mtf_table["Trend"])

_ec_stage("Option chain / PCR")
dynamic_oc_symbol = get_dynamic_option_chain_symbol(selected)
option_metrics = parse_option_chain_metrics(dynamic_oc_symbol) if dynamic_oc_symbol else {
    "pcr": None, "oi_bias": "N/A", "long_unwinding": False,
    "short_covering": False, "call_oi": 0, "put_oi": 0
}

if dynamic_oc_symbol:
    record_option_volume(dynamic_oc_symbol, option_metrics)   # live Put/Call volume history
option_flow_info = {"available": False, "summary": "Option flow input is switched off in Settings"}
if dynamic_oc_symbol and st.session_state.get("use_option_flow", True):
    option_flow_info = build_option_flow_context(option_metrics, option_volume_live_flow(dynamic_oc_symbol, int(st.session_state.get("ovf_window", 15))))
elif not dynamic_oc_symbol:
    option_flow_info = {"available": False, "summary": "NSE option chain is available for NIFTY / BANKNIFTY only"}
st.session_state["option_flow_info_latest"] = option_flow_info

news_info = {
    "allow_trade": True, "message": "News filter disabled", "events": [],
    "provider": news_provider, "status": "disabled", "article_count": 0,
    "sentiment_bias": "N/A", "average_sentiment": None
}
if news_filter_enabled:
    with st.spinner(f"Fetching {news_provider} financial news for {selected}…"):
        news_info = get_news_events(
            news_api_key, selected, provider=news_provider,
            lookback_hours=news_lookback_hours, article_limit=news_article_limit,
            word_match=bool(st.session_state.get("news_wordmatch", True))
        )

# The current live Marketaux/NewsAPI snapshot must not be injected into past
# candles; doing so would create look-ahead bias in historical backtest results.
historical_news_context = {
    "allow_trade": True,
    "message": "Live news is not replayed in historical tests; no look-ahead news filter applied.",
    "events": [],
    "status": "historical_not_replayed",
}
# Cache the interactive backtest by the actual recent candle content. Streamlit
# auto-refresh can rerun the page every few seconds even when no new candle exists;
# do not recompute the same 1,200-bar simulation on every browser repaint.
try:
    # Hash only COMPLETED candles. The last candle changes on every live tick, which used to
    # invalidate this cache on every auto-refresh and re-run the whole simulation each time.
    # (The final bar cannot start a trade anyway: each trade needs 10 later bars.)
    _bt_hash_src = backtest_data.iloc[:-1] if len(backtest_data) > 1 else backtest_data
    _bt_hash = int(pd.util.hash_pandas_object(_bt_hash_src[["Open", "High", "Low", "Close", "Volume"]], index=True).sum()) if not _bt_hash_src.empty else 0
except Exception:
    _bt_hash = len(backtest_data)
_backtest_cache_key = f"{selected}|{timeframe}|{len(backtest_data)}|{_bt_hash}|cost{_backtest_cost_bps()}"
_backtest_result, _backtest_is_stale = get_backtest_result(
    selected, timeframe, backtest_data, _backtest_cache_key, option_metrics, historical_news_context)
st.session_state["backtest_is_stale"] = bool(_backtest_is_stale)
wins, losses, total_trades, backtest_win_rate, backtest_trades_df = _backtest_result

backtest_is_comparable = bool(
    total_trades >= 30 and
    not backtest_trades_df.empty and
    "Method" not in backtest_trades_df.columns
)
# Relative strength needs a benchmark on the same timeframe as the instrument.
# NIFTY is not compared with itself; a missing benchmark leaves RS neutral (contributes 0).
benchmark_df = None
if selected != "NIFTY":
    try:
        _bm = get_data_for_timeframe("Yahoo", "NIFTY", "^NSEI", timeframe, angel_creds)
        if _bm is not None and not _bm.empty:
            benchmark_df = _bm
    except Exception as _bm_err:
        log_app_error("benchmark_fetch", _bm_err)

macro_info = {"available": False}
if st.session_state.get("use_macro_bias", True):
    macro_info = build_macro_context(news_info, use_geo_news=st.session_state.get("use_geo_news", True))
st.session_state["macro_info_latest"] = macro_info

smart_money_info = {"available": False, "summary": "Smart money input is switched off in Settings"}
if st.session_state.get("use_smart_money", True):
    smart_money_info = build_smart_money_context()
st.session_state["smart_money_info_latest"] = smart_money_info

_ec_stage("Signal analysis")
analysis = analyze_signal(
    data,
    htf_bias=htf_bias,
    timeframe_label=timeframe,
    backtest_win_rate=backtest_win_rate,
    mtf_bull_count=bull_count,
    mtf_bear_count=bear_count,
    mtf_available_count=mtf_available_count,
    option_metrics=option_metrics,
    news_info=news_info,
    backtest_trade_count=total_trades,
    backtest_is_comparable=backtest_is_comparable,
    use_institutional=True,
    benchmark_df=benchmark_df,
    signal_weights=st.session_state.get("signal_weights"),
    macro_info=macro_info,
    macro_hard_block=bool(st.session_state.get("macro_hard_block", False)),
    smart_money_info=smart_money_info,
    option_flow_info=option_flow_info,
)
analysis = apply_adaptive_signal_intelligence(
    data, analysis, selected, timeframe,
    mtf_bull_count=bull_count, mtf_bear_count=bear_count,
    mtf_available_count=mtf_available_count
)
analysis = apply_tiered_early_alerts(analysis, tiered_tf_metrics)
analysis = apply_live_edge_gate(analysis, selected, timeframe)     # forward-tested record -> live signal (can only tighten)
analysis = apply_meta_gate(analysis)                                 # learned win chance; display, optional gate (default OFF)
# An approved trainer profile can gate paper eligibility only. Original score values
# and BUY/SELL scoring weights remain untouched.
_trainer_profile = st.session_state.get("approved_ai_trainer_profile")
_trainer_allowed, _trainer_block_reason = trainer_filter_allows(analysis, _trainer_profile)
if not _trainer_allowed:
    analysis["trade_allowed"] = False
    analysis["ai_trainer_paper_block_reason"] = _trainer_block_reason

GATE_FILE = os.path.join(DATA_DIR, "gate_blocks.csv")


@st.cache_data(max_entries=1, ttl=6 * 3600, show_spinner=False)
def _gs_option_rows():
    """Option rows of Upstox's instrument master for the blocker counter's premium simulation (same filter as the paper option mode)."""
    keep = []
    for _r in fetch_upstox_instrument_master():
        if str(_r.get("instrument_type", "")).upper() in ("CE", "PE") and str(_r.get("segment", "")).upper() in ("NSE_FO", "BSE_FO") \
                and str(_r.get("underlying_symbol", _r.get("name", ""))).strip().upper() in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"):
            keep.append({k: _r.get(k) for k in ("segment", "instrument_type", "underlying_symbol", "name", "strike_price", "expiry", "lot_size", "instrument_key", "trading_symbol")})
    return keep


def _gs_bid_ask(token, instrument_key):
    """Best bid and best ask of one contract from Upstox Full Market Quote (depth.buy[0] / depth.sell[0]). (None, None) if unavailable. Never raises."""
    try:
        response = requests.get(f"{UPSTOX_API_BASE}/v3/market-quote/quotes", headers=upstox_headers(token), params={"instrument_key": instrument_key}, timeout=8)
        if response.status_code != 200:
            _upstox_flag_auth_failure(response)
            return None, None
        for item in ((response.json().get("data") or {}).values()):
            depth = (item or {}).get("depth") or {}
            def _best(side):
                for lv in (depth.get(side) or []):
                    px, qty = float((lv or {}).get("price") or 0), float((lv or {}).get("quantity") or 0)
                    if px > 0 and qty > 0:
                        return px
                return None
            return _best("buy"), _best("sell")
    except Exception as exc:
        log_app_error("gate_stats_bid_ask", f"{type(exc).__name__}: {exc}")
    return None, None


def _gs_option_info(sym, lean, close, atr):
    """The option contract the blocked signal would have bought, with its REAL premium now and the premium stop / T1 the live option plan would use.
    Only when Upstox is logged in. Returns None otherwise. Display / simulation only: no order, no journal row."""
    token = st.session_state.get("upstox_access_token", "")
    if not token or opp is None or sym not in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"):
        return None
    side = "BUY" if lean == "Bullish" else "SELL"
    c = opp.pick_contract(_gs_option_rows(), sym, float(close), side, moneyness=st.session_state.get("opt_strike", "ATM"))
    if not c:
        return None
    prem = fetch_upstox_ltp(token, c["instrument_key"])
    if not opp.premium_sane(prem, float(close)):
        return None
    R = max(float(atr or 0), float(close) * 0.001, 0.01)
    sg = 1.0 if side == "BUY" else -1.0
    lv = None
    if opl is not None:
        lv = opl.levels_for_contract(sym, side, c["strike"], c["expiry"], c["lot_size"], float(close), float(close) - sg * R,
                                     [float(close) + sg * 2 * R, float(close) + sg * 3 * R, float(close) + sg * 4 * R], prem,
                                     hold_minutes=float(st.session_state.get("op_hold", 30)))
    if not lv:
        lv = opp.premium_levels(prem, float(st.session_state.get("opt_sl_pct", 30.0)), float(st.session_state.get("opt_t1_pct", 25.0)))
    _bid, _ask = _gs_bid_ask(token, c["instrument_key"])
    return {"key": c["instrument_key"], "label": c["label"], "entry": float(prem), "sl": float(lv["stop_loss"]), "t1": float(lv["target1"]), "expiry": c["expiry"],
            "bid": _bid, "ask": _ask, "t2": float(lv["target2"]), "t3": float(lv["target3"])}


if gst is not None and bool(st.session_state.get("gs_on", True)) and analysis.get("signal_type") == "neutral":
    try:   # remember which rule blocked a directional lean on this candle (once per candle); never changes the signal
        _gs_opt = None
        _gs_cid = (selected, timeframe, str(data.index[-1]))
        if (str(st.session_state.get("gs_basis", "Auto")) != "Index only" and analysis.get("directional_bias") in ("Bullish", "Bearish")
                and analysis.get("no_trade_reasons") and st.session_state.get("_gs_opt_cid") != _gs_cid):
            st.session_state["_gs_opt_cid"] = _gs_cid                      # one premium lookup per candle, not one per rerun
            try:
                _gs_opt = _gs_option_info(selected, analysis.get("directional_bias"), analysis.get("close_price"), analysis.get("atr"))
            except Exception as _go_err:
                log_app_error("gate_stats_option", _go_err)
        _gs_rows = gst.rows_for(selected, timeframe, data.index[-1], analysis.get("directional_bias"), analysis.get("no_trade_reasons"), now_str(),
                                 price=analysis.get("close_price"), atr=analysis.get("atr"), opt=_gs_opt)
        if _gs_rows:
            try:
                _gs_old = db_read(GATE_FILE)
            except Exception:
                _gs_old = None
            _gs_new, _gs_changed = gst.append(_gs_old, _gs_rows)
            if _gs_changed:
                db_write(_gs_new, GATE_FILE)
    except Exception as _gs_err:
        log_app_error("gate_stats", _gs_err)

stats = compute_trade_statistics(backtest_trades_df, initial_capital=DEFAULT_INITIAL_BALANCE)
equity_curve_df, max_drawdown = compute_equity_curve_from_trades(backtest_trades_df, initial_capital=DEFAULT_INITIAL_BALANCE)

_ec_section("Signals")
_ec_render_smart_money_signal_point(analysis)   # Smart Money point, shown on the Signals page
_ec_render_option_flow_signal_point(analysis)    # Option flow point (OI change + live Put/Call volume)
_ec_render_live_edge_card(analysis)               # forward-tested record for signals like this one
_ec_render_meta_card(analysis)
with st.expander("🏛️ Institutional Signal Participation Audit", expanded=False):
    _inst_audit = analysis.get("institutional_participation_audit", {})
    if _inst_audit:
        _audit_rows = []
        for _feature, _details in _inst_audit.items():
            _details = _details if isinstance(_details, dict) else {}
            _audit_rows.append({"Feature": _feature.replace("_", " ").title(), "Status": _details.get("status", "N/A"), "Score": _details.get("score", _details.get("raw_score", 0)), "Reason": _details.get("reason", "")})
        st.dataframe(pd.DataFrame(_audit_rows), use_container_width=True, hide_index=True)
        st.caption("Existing aggregate cap +/-8 is retained. Raw score and cap-applied status are shown in the aggregate row. Missing benchmark, sector or independent OI inputs remain neutral.")
    else:
        st.info("Institutional audit unavailable for this analysis run.")

_ec_section("AI Command Center")
with st.expander("🧠 Loss Intelligence & Similar Historical Setups", expanded=True):
    if _trainer_profile and _trainer_profile.get("approved"):
        st.info(f"AI Trainer approved paper filter active: {_trainer_profile.get('rule')} = {_trainer_profile.get('threshold')}. Signal scores are unchanged; only paper eligibility is gated.")
    if analysis.get("ai_trainer_paper_block_reason"):
        st.warning(analysis["ai_trainer_paper_block_reason"])
    _ui_side = "BUY" if analysis.get("signal_type") == "buy" else "SELL" if analysis.get("signal_type") == "sell" else None
    intel = get_similar_trade_intelligence(analysis.get("feature_snapshot", {}), _ui_side)
    _stage = analysis.get("signal_stage", "—")
    _n_similar = int(intel.get("count", 0) or 0)
    _bt = backtest_trades_df if isinstance(backtest_trades_df, pd.DataFrame) else pd.DataFrame()
    _bt_pnl = pd.to_numeric(_bt["PnL"], errors="coerce").dropna() if (not _bt.empty and "PnL" in _bt.columns and "Method" not in _bt.columns) else pd.Series(dtype=float)
    i1, i2, i3, i4, i5 = st.columns(5)
    i1.metric("Signal Stage", _stage)
    if _n_similar >= 1 and intel.get("win_rate") is not None:
        i2.metric("Similar Trades (your journal)", _n_similar)
        i3.metric("Historical Win Rate", f"{intel['win_rate']:.1f}%")
        i4.metric("Historical Loss Rate", f"{intel['loss_rate']:.1f}%" if intel.get("loss_rate") is not None else "—")
        i5.metric("Expected PnL / Trade", f"₹{intel['expected_value']:,.2f}" if intel.get("expected_value") is not None else "—")
    elif len(_bt_pnl) >= 5:
        # No comparable journal trades yet: show the backtest of this symbol/timeframe, clearly labelled.
        _w = float((_bt_pnl > 0).mean() * 100); _l = float((_bt_pnl < 0).mean() * 100)
        i2.metric("Backtest Trades (reference)", len(_bt_pnl))
        i3.metric("Backtest Win Rate", f"{_w:.1f}%")
        i4.metric("Backtest Loss Rate", f"{_l:.1f}%")
        i5.metric("Backtest Expected PnL / Trade", f"{float(_bt_pnl.mean()):,.2f}")
        st.caption(f"No similar closed paper trades yet ({intel.get('reason', 'journal empty')}). "
                   f"Showing the simulated backtest for {selected} {timeframe} as a reference only — not a prediction. "
                   "Journal-based similarity appears automatically once comparable paper trades are closed.")
    else:
        i2.metric("Journal Trades Compared", 0)
        st.info("No history to compare yet. Similar-trade statistics appear after closed paper trades exist "
                f"({intel.get('reason', 'journal is empty')}) or once the backtest has at least 5 completed trades.")
    st.markdown("**Tiered early-alert rules (3m / 5m / 15m)**")
    st.caption("Early alert = 3m EMA9 > EMA21 and RSI > 50. Confirmed BUY = 3m + 5m EMA9 > EMA21, 3m RSI > 55, ADX > 20 and relative volume > 1.5x. Strong BUY = 3m + 5m + 15m EMA9 > EMA21 > EMA50, 3m RSI > 60, ADX > 25 and relative volume > 1.8x. SELL alerts use mirrored bearish conditions.")
    tf_cols = st.columns(3)
    for col, tf in zip(tf_cols, ("3m", "5m", "15m")):
        m = analysis.get("tiered_alert_metrics", {}).get(tf, {})
        if m.get("available"):
            col.metric(f"{tf} Trend", m.get("trend", "N/A"))
            col.caption(f"EMA9 {m['ema9']:.2f} | EMA21 {m['ema21']:.2f} | EMA50 {m['ema50']:.2f}")
            col.caption(f"RSI {m['rsi']:.1f} | ADX {m['adx']:.1f} | Rel.Vol {m['relative_volume']:.2f}x" if np.isfinite(m.get("relative_volume", np.nan)) else f"RSI {m['rsi']:.1f} | ADX {m['adx']:.1f} | Rel.Vol N/A")
        else:
            col.metric(f"{tf} Trend", "N/A")
            col.caption("Insufficient or unavailable timeframe data; alert tier not confirmed.")
    st.caption(f"Adaptive confidence: {analysis.get('confidence', 'N/A')} / 100 | {analysis.get('adaptive_confidence_label', '')} | {intel.get('reason', 'Similarity unavailable')} Matching is heuristic and requires at least five comparable stored numeric features.")
    block_repeat_losers = st.toggle("Block signals matching repeated historical losing setups", value=False, key="block_repeat_loser_setups")
    repeat_loss_block_active = bool(block_repeat_losers and analysis.get("similar_trade_block_suggested"))
    if analysis.get("repeat_loss_warning"):
        st.warning(f"High-risk repeat-loss pattern detected. Historical loser match rate: {analysis.get('historical_loser_match_rate', 0):.1f}%. Confidence penalty: {analysis.get('repeat_loss_penalty', 0)} points.")
    if repeat_loss_block_active:
        analysis["trade_allowed"] = False
        st.error("Signal blocked by your optional repeat-loss prevention setting. Review the setup before any paper entry.")
    if intel.get("count", 0) > 0:
        st.write(f"Average winning trade: ₹{intel['avg_profit']:,.2f} | Average losing trade: ₹{intel['avg_loss']:,.2f} | Expected value: ₹{intel['expected_value']:,.2f}")
    else:
        st.info("No sufficiently similar completed trades found yet. Historical learning will improve as your journal collects closed trades.")
    st.markdown("**Captured live setup metrics**")
    snap_view = analysis.get("feature_snapshot", {})
    metric_cols = st.columns(5)
    for col, key in zip(metric_cols, ["EMA9", "EMA21", "RSI", "ADX", "RelativeVolume"]):
        value = snap_view.get(key)
        col.metric(key, f"{value:.2f}" if isinstance(value, (int, float)) and np.isfinite(value) else "N/A")
    st.caption("Loss labels are probable diagnostic categories, not proof of causation. News reversal and execution/slippage causes require reliable event and fill data.")
    _ml_journal = load_journal()
    if not _ml_journal.empty and "Status" in _ml_journal.columns:
        _closed_review = _ml_journal[_ml_journal["Status"].astype(str).str.upper().eq("CLOSED")].copy()
        _closed_review["PnL"] = pd.to_numeric(_closed_review.get("PnL", 0), errors="coerce")
        _loss_review = _closed_review[_closed_review["PnL"] < 0].copy()
        st.caption(f"Journal integrity: {_closed_review.shape[0]} closed trades | {_loss_review.shape[0]} losses | {int(_loss_review.get('LossReason', pd.Series('', index=_loss_review.index)).astype(str).str.strip().ne('').sum())} classified losses")
        if not _loss_review.empty:
            _loss_cols = [c for c in ["DateTime", "Symbol", "Side", "PnL", "LossReason"] if c in _loss_review.columns]
            st.dataframe(_loss_review[_loss_cols].tail(20), use_container_width=True, hide_index=True)
    closed_count_ml = int((_ml_journal.get("Status", pd.Series(dtype=str)).astype(str).str.upper() == "CLOSED").sum()) if not _ml_journal.empty else 0
    st.caption(f"Optional ML layer: {closed_count_ml}/30 completed trades collected. Dataset evaluation is available now; model fitting unlocks after 30 usable trades with at least 5 wins and 5 losses.")
    if st.button("Evaluate Dataset / Train ML Model", key="train_loss_intelligence_ml"):
        with st.spinner("Evaluating historical trade dataset…"):
            ml_result = train_trade_success_model(30)
        if ml_result.get("ok") and not ml_result.get("trained"):
            readiness = ml_result.get("readiness", {})
            st.info(ml_result.get("message", "Dataset evaluation completed."))
            if readiness:
                st.write(f"Usable trades: {readiness.get('trades', 0)} | Wins: {readiness.get('wins', 0)} | Losses: {readiness.get('losses', 0)} | Feature coverage: {readiness.get('coverage_pct', 0):.1f}% | Numeric features: {readiness.get('feature_count', 0)}")
        elif ml_result.get("ok") and ml_result.get("trained"):
            auc_text = f" | AUC: {ml_result['auc']:.3f}" if ml_result.get("auc") is not None else ""
            st.success(f"{ml_result['model']} chronological holdout evaluation | Accuracy: {ml_result['accuracy']:.1%} | Balanced accuracy: {ml_result['balanced_accuracy']:.1%}{auc_text} | Train: {ml_result['train_trades']} | Test: {ml_result['test_trades']}")
            st.caption(ml_result.get("warning", ""))
        else:
            st.warning(ml_result.get("message", "ML training is not available."))

_ec_section("Market")
if backtest_is_comparable:
    health_score, health_label = strategy_health_monitor(
        analysis["validation_score"],
        backtest_win_rate,
        stats["profit_factor"] if stats["profit_factor"] != 999.0 else 5.0,
        max_drawdown
    )
else:
    health_score, health_label = None, "Insufficient comparable sample"

best_hour, worst_hour, hour_perf_df = best_worst_time_of_day(backtest_trades_df)
# Best/worst setup labels are based on completed journal regimes, not just BUY vs SELL.
_setup_journal = load_journal()
if (not _setup_journal.empty and "MarketRegime" in _setup_journal.columns
        and "PnL" in _setup_journal.columns and "Status" in _setup_journal.columns):
    _setup_closed = _setup_journal[_setup_journal["Status"].astype(str).str.upper().eq("CLOSED")].copy()
    _setup_closed["PnL"] = pd.to_numeric(_setup_closed["PnL"], errors="coerce")
    _setup_closed = _setup_closed.dropna(subset=["PnL"])
    _setup_perf = _setup_closed.groupby("MarketRegime", dropna=False)["PnL"].agg(["count", "mean", "sum"])
    _setup_perf = _setup_perf[_setup_perf["count"] >= 2].sort_values("mean", ascending=False)
    best_setup_label = str(_setup_perf.index[0]) if not _setup_perf.empty else "Insufficient journal sample"
    worst_setup_label = str(_setup_perf.index[-1]) if not _setup_perf.empty else "Insufficient journal sample"
else:
    _setup_perf = pd.DataFrame()
    best_setup_label = worst_setup_label = "Insufficient journal sample"

if bull_count >= 3:
    mtf_grade = "Strong Bullish Alignment"
elif bear_count >= 3:
    mtf_grade = "Strong Bearish Alignment"
else:
    mtf_grade = "Mixed Timeframes"

mtf_confirmation = "Mixed / unavailable"
if analysis["signal_type"] == "buy":
    mtf_confirmation = "Bullish Alignment" if analysis.get("mtf_bull_ok") or htf_bias == "bullish" else "No bullish confirmation"
elif analysis["signal_type"] == "sell":
    mtf_confirmation = "Bearish Alignment" if analysis.get("mtf_bear_ok") or htf_bias == "bearish" else "No bearish confirmation"
else:
    mtf_confirmation = "No approved directional setup"

quality_score = float(analysis.get("trade_quality_score", 0) or 0)
if not analysis.get("trade_allowed", False):
    signal_quality = "No Valid Setup"
elif quality_score >= 85:
    signal_quality = "Excellent"
elif quality_score >= 70:
    signal_quality = "Strong"
elif quality_score >= 55:
    signal_quality = "Moderate"
else:
    signal_quality = "Weak"

live_price = None
live_price_source = "OHLC candle close"
yahoo_ltp_result = {"price": None, "source": "Yahoo quote not requested", "timestamp": None, "status": "not_requested"}
if active_data_source == "Yahoo":
    # A distinct quote request prevents the dashboard from labelling the last candle close as a live price.
    yahoo_ltp_result = fetch_yahoo_ltp(ticker)
    if yahoo_ltp_result.get("price") is not None:
        live_price = float(yahoo_ltp_result["price"])
        live_price_source = yahoo_ltp_result.get("source", "Yahoo Finance latest available quote")
if data_source == "Upstox" and upstox_ltp_value is not None and upstox_ltp_value > 0:
    live_price = float(upstox_ltp_value)
    live_price_source = "Upstox Market Quote V3 (REST snapshot)"
elif data_source == "Angel":
    _fresh_ws_quote = ws_live_quote(
        max_age_seconds=max(20, int(refresh_seconds) * 2 if auto_refresh else 20),
        symbol_name=selected
    ) if ws_enable else None
    if _fresh_ws_quote is not None:
        live_price = _fresh_ws_quote
        live_price_source = "Angel WebSocket (Primary)"
        angel_ltp_source = live_price_source
    elif angel_ltp_value is not None:
        live_price = float(angel_ltp_value)
        live_price_source = angel_ltp_source or "Angel REST Polling (Fallback)"
    sync_ws_state_to_session()

# Even an authenticated broker may temporarily fail to return a usable quote
# (expired token, permissions, stale socket, rate limit). Try Yahoo as the
# secondary price source instead of silently presenting an old candle as LTP.
if live_price is None or not np.isfinite(float(live_price)) or float(live_price) <= 0:
    yahoo_ltp_result = fetch_yahoo_ltp(ticker)
    if yahoo_ltp_result.get("price") is not None:
        live_price = float(yahoo_ltp_result["price"])
        live_price_source = yahoo_ltp_result.get("source", "Yahoo Finance latest available price")
    elif active_data_source == "Yahoo":
        live_price_source = "Yahoo quote unavailable — showing last OHLC close separately"

current_display_price = live_price if live_price is not None and live_price > 0 else analysis["close_price"]

closed_auto = 0

option_suggestion = suggest_option_strike(selected, analysis["close_price"], analysis["signal_type"])
expiry_seconds = get_signal_expiry_remaining(selected, timeframe, analysis["signal_text"])

_confidence_text = f"{analysis['confidence']}%" if analysis.get("confidence") is not None else "N/A (no approved setup)"
_ci = _wilson_interval(analysis.get("win_chance"), analysis.get("win_chance_sample_size"))
_win_rate_text = (f"{analysis['win_chance']:.1f}% from {analysis.get('win_chance_sample_size', 0)} comparable trades"
                  + (f" (95% range {_ci[0]:.0f}-{_ci[1]:.0f}%)" if _ci else "")
                  if analysis.get("win_chance") is not None else "N/A (requires 30+ comparable trades)")
alert_text = (
    f"{selected} | {timeframe} | {analysis['signal_text']} | "
    f"Grade: {analysis['strategy_grade']} | Validation: {analysis['validation_score']} | "
    f"Quality: {analysis['trade_quality_score']} | Setup Confidence: {_confidence_text} | "
    f"Backtest Win Rate: {_win_rate_text} | Price: {round(current_display_price, 2)} | "
    f"RR: {analysis['rr_ratio'] if analysis['rr_ratio'] is not None else 'N/A'} | OC: {dynamic_oc_symbol} | {option_suggestion['text']}"
)

# Key excludes price so one signal is not re-alerted on every tick.
current_signal_key = f"{selected}|{timeframe}|{analysis['signal_text']}"
last_signal_key = ""
if os.path.exists(SIGNAL_STATE_FILE):
    with open(SIGNAL_STATE_FILE, "r") as f:
        last_signal_key = f.read().strip()

# Evaluate duplication ONCE, before the audit row is written; checking afterwards
# always finds the row we just added and silently suppressed every alert.
signal_is_duplicate = is_duplicate_signal(selected, timeframe, analysis)
if analysis["signal_type"] in ["buy", "sell"] and not signal_is_duplicate:
    add_signal_audit(selected, timeframe, analysis)
elif analysis.get("_edge_shadow") and not is_duplicate_signal(selected, timeframe, analysis["_edge_shadow"]):
    add_signal_audit(selected, timeframe, analysis["_edge_shadow"], blocked=analysis.get("_shadow_tag", "EDGE"))      # shadow row: keeps the record updating
resolve_signal_audit_outcomes(selected, timeframe, data)

if telegram_enabled and telegram_bot_token and telegram_chat_id:
    if st.button("Send Telegram Alert Now"):
        sent = send_telegram_alert(telegram_bot_token, telegram_chat_id, alert_text)
        if sent:
            st.success("Telegram alert sent successfully.")
        else:
            st.error("Failed to send Telegram alert.")

    if (
        auto_send_telegram and
        current_signal_key != last_signal_key and
        analysis["signal_type"] != "neutral" and
        analysis["trade_quality_score"] >= HIGH_QUALITY_SIGNAL_MIN_SCORE and
        analysis["validation_score"] >= MIN_VALIDATION_SCORE_FOR_ALERT and
        not signal_is_duplicate
    ):
        sent = send_telegram_alert(telegram_bot_token, telegram_chat_id, alert_text)
        if sent:
            with open(SIGNAL_STATE_FILE, "w") as f:
                f.write(current_signal_key)

paper_state = load_paper_state()
paper_balance = float(paper_state.loc[0, "Balance"])
risk_ok, risk_msg = risk_check_before_trade()

st.subheader("Japanese Heikin-Ashi Price Action Chart")
chart_ha = convert_to_heikin_ashi(data.tail(180))
if not chart_ha.empty:
    price_fig = go.Figure()
    price_fig.add_trace(go.Candlestick(
        x=chart_ha.index, open=chart_ha["HA_Open"], high=chart_ha["HA_High"],
        low=chart_ha["HA_Low"], close=chart_ha["HA_Close"], name="Heikin-Ashi"
    ))
    if "EMA20" in chart_ha.columns:
        price_fig.add_trace(go.Scatter(x=chart_ha.index, y=chart_ha["EMA20"], mode="lines", name="EMA 20"))
    if "EMA50" in chart_ha.columns:
        price_fig.add_trace(go.Scatter(x=chart_ha.index, y=chart_ha["EMA50"], mode="lines", name="EMA 50"))
    if "VWAP" in chart_ha.columns:
        price_fig.add_trace(go.Scatter(x=chart_ha.index, y=chart_ha["VWAP"], mode="lines", name="VWAP"))
    _tl_chart = None
    try:
        if tlines is not None:
            _tl_chart = tlines.detect_trendlines(data, lookback=int(st.session_state.get("tl_lookback", 120)), pivot=int(st.session_state.get("tl_pivot", 4)))
            if st.session_state.get("tl_show", True):
                _first_vis = len(data) - len(chart_ha)
                for _ln in _tl_chart["lines"]:
                    _x0 = max(_ln["i1"], _first_vis)
                    _y0 = _ln["p1"] + _ln["slope"] * (_x0 - _ln["i1"])
                    _col = "#2ecc71" if _ln["kind"] == "support" else "#e74c3c"
                    price_fig.add_trace(go.Scatter(
                        x=[data.index[_x0], data.index[-1]], y=[_y0, _ln["value_now"]], mode="lines",
                        line=dict(color=_col, width=2, dash="solid" if _ln["confirmed"] else "dot"),
                        name=("Support" if _ln["kind"] == "support" else "Resistance") + f" ({_ln['touches']} touches, {_ln['status'].lower()})"))
    except Exception as _tl_ch_err:
        log_app_error("trendline_chart", _tl_ch_err)
    try:   # active BOS / CHOCH level (only when a break inside the last 5 candles is still holding)
        _sbv = analysis.get("structure_break") or {}
        if _sbv.get("active") and _sbv.get("level") is not None:
            _sb_t0 = max(pd.Timestamp(_sbv["time"]), chart_ha.index[0])
            _sb_col = "#2ecc71" if _sbv["direction"] == "bull" else "#e74c3c"
            price_fig.add_trace(go.Scatter(x=[_sb_t0, chart_ha.index[-1]], y=[_sbv["level"], _sbv["level"]], mode="lines+text",
                                           line=dict(color=_sb_col, width=2, dash="dash"), text=[f"{_sbv['kind']} {'▲' if _sbv['direction'] == 'bull' else '▼'} {_sbv['level']:,.2f}", ""],
                                           textposition="top right", name=f"{_sbv['kind']} level"))
    except Exception as _sb_ch_err:
        log_app_error("structure_break_chart", _sb_ch_err)
    price_fig.update_layout(height=520, template="plotly_dark", xaxis_rangeslider_visible=False,
                            title=f"{selected} — Japanese Heikin-Ashi Price Action | {timeframe}",
                            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0))
    st.plotly_chart(price_fig, use_container_width=True)
    try:
        if tlines is not None and _tl_chart is not None:
            st.caption("Trendlines (drawn on real price, over the Heikin-Ashi view): " + " || ".join(tlines.describe(_tl_chart)))
    except Exception:
        pass
    try:
        if afe is not None and len(data) >= 30:
            _af_cap = "; ".join(afe.summarize(afe.add_advanced(data)))
            if _af_cap:
                st.caption("Advanced context (info only unless scoring is switched on in Settings): " + _af_cap)
    except Exception:
        pass
    try:
        _sbv, _foiv = analysis.get("structure_break") or {}, analysis.get("futures_oi") or {}
        if _sbv.get("available"):
            st.caption("Structure: " + str(_sbv.get("reason", "")))
        if st.session_state.get("fvp_on", False) and data_source == "Upstox":
            st.caption("Futures volume profile: " + ("USED in the score" if analysis.get("futures_volume_profile_used") else "not used (spot volume exists, score too low to reach it, or futures volume unavailable)")
                       + "  |  " + str(_foi_info.get("vp_message", _foi_info.get("message", ""))))
        if st.session_state.get("foi_on", True) and data_source == "Upstox":
            st.caption("Futures OI: " + str(_foiv.get("reason", "unavailable")) + "  |  " + str(_foi_info.get("message", "")))
        _mf = _foi_info.get("money_flow") if isinstance(_foi_info, dict) else None
        if _mf is not None and st.session_state.get("mf_on", True):
            with st.expander("Money flow (futures volume): MFI, Chaikin Money Flow, Chaikin oscillator - info only"):
                if _mf.get("available"):
                    _m1, _m2, _m3, _m4 = st.columns(4)
                    _m1.metric("MFI (14)", f"{_mf['mfi']:.0f}", _mf["mfi_state"], delta_color="off")
                    _m2.metric("Chaikin Money Flow (20)", f"{_mf['cmf']:+.2f}", _mf["cmf_state"], delta_color="off")
                    _m3.metric("Chaikin oscillator", f"{_mf['chaikin']:,.0f}", _mf["osc_state"], delta_color="off")
                    _m4.metric("Overall lean", _mf["lean"])
                    if _mf.get("divergence"):
                        st.warning(_mf["divergence"])
                    st.caption("Computed from the nearest futures contract's candles (the index has no volume). It is NOT part of the BUY / SELL score. Read it only as a second opinion: "
                               "if the signal and the money flow agree the move has volume behind it; if they disagree, be more careful. Not tested on your trades yet.")
                else:
                    st.caption("Money flow unavailable: " + str(_mf.get("reason", "")) + ". It needs the Upstox login and a live futures contract.")
    except Exception:
        pass

macd_fig = go.Figure()
macd_fig.add_trace(go.Bar(x=data.index, y=data["MACD_Hist"], name="MACD Histogram"))
macd_fig.add_trace(go.Scatter(x=data.index, y=data["MACD"], mode="lines", name="MACD"))
macd_fig.add_trace(go.Scatter(x=data.index, y=data["SignalLine"], mode="lines", name="Signal Line"))
macd_fig.update_layout(height=260, template="plotly_dark", title="MACD Momentum")
st.plotly_chart(macd_fig, use_container_width=True)

latest_pattern_row = data.iloc[-1]
st.info(f"Latest candle pattern: {latest_pattern_row.get('CandlePattern', 'N/A')} | Bias: {latest_pattern_row.get('CandlePatternBias', 'N/A')} | Pattern score: {latest_pattern_row.get('CandlePatternScore', 0)}")
with st.expander("Candlestick Pattern Library — latest detected patterns"):
    pattern_cols = ["Hammer", "HangingMan", "InvertedHammer", "ShootingStar", "Doji", "SpinningTop", "MarubozuBull", "MarubozuBear", "BullishEngulfing", "BearishEngulfing", "PiercingLine", "DarkCloudCover", "MorningStar", "EveningStar", "ThreeWhiteSoldiers", "ThreeBlackCrows", "TweezerBottom", "TweezerTop", "InsideBar", "OutsideBar"]
    active_patterns = [name for name in pattern_cols if bool(latest_pattern_row.get(name, False))]
    st.write(", ".join(active_patterns) if active_patterns else "No recognized pattern on the latest completed candle.")

_ec_section("Dashboard")
st.subheader("Live Signal Analytics")
price_col1, price_col2, price_col3 = st.columns(3)
with price_col1:
    st.metric("Latest Available Price", f"{live_price:,.2f}" if live_price is not None else "Unavailable")
with price_col2:
    st.metric("Price Source", live_price_source)
with price_col3:
    st.metric("Quote Status", yahoo_ltp_result.get("status", "broker_quote" if live_price is not None else "unavailable"))
try:
    if exw is not None and live_price is not None and any(k in str(live_price_source) for k in ("Angel", "Upstox")):
        exw.set_external_price(selected, live_price, live_price_source)      # worker prefers a fresh broker price over Yahoo
except Exception:
    pass
if yahoo_ltp_result.get("timestamp"):
    st.caption(f"Yahoo price timestamp: {yahoo_ltp_result['timestamp']} | Status: {yahoo_ltp_result.get('status')}")

if active_data_source == "Yahoo":
    q1, q2 = st.columns(2)
    with q1:
        st.metric("Yahoo Latest Available Price", f"{live_price:,.2f}" if live_price is not None else "Unavailable")
    with q2:
        st.metric("Yahoo Quote Status", yahoo_ltp_result.get("status", "not_requested"))
    st.caption(
        f"Status: {yahoo_ltp_result.get('status', 'unknown')} | "
        f"Price timestamp: {yahoo_ltp_result.get('timestamp') or 'Unavailable'}. "
        "Yahoo may be delayed. If FastInfo has no quote, the app may show the latest real 1m/5m candle close, explicitly labelled as a candle close—not exchange-real-time LTP. "
        "If both are unavailable, the OHLC close remains a separate fallback."
    )

if data_source == "Angel":
    p1, p2, p3, p4 = st.columns(4)
    _ws_status_snapshot = ws_get_state()
    _ws_is_effectively_primary = bool(
        ws_enable
        and not st.session_state.get("ws_manual_pause_requested", False)
        and not (_ws_status_snapshot.get("retry_exhausted") and str(_ws_status_snapshot.get("symbol")) == str(selected))
    )
    with p1:
        st.metric("Live Feed Priority", "WebSocket Primary" if _ws_is_effectively_primary else ("REST Polling Primary" if polling_mode else "Live LTP Disabled"))
    with p2:
        if _ws_status_snapshot.get("connected"):
            _ws_status_text = "Connected"
        elif _ws_status_snapshot.get("retry_exhausted") and str(_ws_status_snapshot.get("symbol")) == str(selected):
            _ws_status_text = "Retry limit reached"
        elif st.session_state.get("ws_manual_pause_requested", False):
            _ws_status_text = "Paused manually"
        else:
            _ws_status_text = "Connecting / Offline"
        st.metric("WebSocket Status", _ws_status_text)
    with p3:
        st.metric("Live Price Source", live_price_source)
    with p4:
        st.metric("Live Price", round(live_price, 2) if live_price is not None else "-")
    if ws_enable and not _ws_status_snapshot.get("connected"):
        st.caption("WebSocket is the primary live-LTP source. REST polling is the configured fallback while the socket connects or reconnects.")
    elif ws_enable:
        st.caption("WebSocket is connected. Historical candles are still loaded through Angel REST Candle API; WebSocket ticks update the live LTP display.")

if analysis["signal_type"] == "buy":
    st.success(alert_text)
elif analysis["signal_type"] == "sell":
    st.error(alert_text)
else:
    st.warning(alert_text)
_ec_render_trade_plan(selected, timeframe, analysis, data)

_ec_section("Signals")
with st.expander("Signal scoring breakdown and entry blockers", expanded=(analysis.get("signal_type") == "neutral")):
    st.write(f"Directional bias: **{analysis.get('directional_bias', 'Neutral')}** | Bullish score: **{analysis.get('bullish_score', 0)}** | Bearish score: **{analysis.get('bearish_score', 0)}** | Edge: **{analysis.get('directional_edge', 0)}**")
    st.write(f"Trend structure: **BUY {analysis.get('buy_trend_votes', 0)}/{analysis.get('trend_vote_count', 3)}** | **SELL {analysis.get('sell_trend_votes', 0)}/{analysis.get('trend_vote_count', 3)}**")
    st.write(f"MTF data available: **{analysis.get('mtf_available_count', 0)}/4** | Volume data reliable: **{'Yes' if analysis.get('volume_data_available') else 'No'}** | PCR: **{analysis.get('pcr') if analysis.get('pcr') is not None else 'N/A'}**")
    st.markdown("**Signal participation audit (computed from the actual scoring run)**")
    _audit_rows = list(analysis.get("score_audit", []))
    for _c in analysis.get("institutional_components", []):
        _audit_rows.append({"Indicator": f"  ↳ Institutional: {_c['name']}", "Group": "institutional", "Weight": "-",
                            "Bullish": round(_c["bullish"], 2), "Bearish": round(_c["bearish"], 2),
                            "Net": round(_c["net"], 2), "Data available": "Yes" if _c["available"] else "No",
                            "Status": "Bullish" if _c["net"] > 0 else "Bearish" if _c["net"] < 0 else "Neutral",
                            "Reason": _c["reason"]})
    _audit_rows.append({"Indicator": "Liquidity blocker (BUY / SELL)", "Group": "blocker", "Weight": "-",
                        "Bullish": 0, "Bearish": 0, "Net": 0, "Data available": "Yes",
                        "Status": f"BUY blocked: {analysis.get('liquidity_block_buy')} | SELL blocked: {analysis.get('liquidity_block_sell')}",
                        "Reason": "Hard entry blocker, independent of score"})
    _audit_rows.append({"Indicator": "News filter", "Group": "blocker", "Weight": "-", "Bullish": 0, "Bearish": 0, "Net": 0,
                        "Data available": "Yes" if news_filter_enabled and news_info.get("status") == "ok" else "No",
                        "Status": "Blocked" if not news_info.get("allow_trade", True) else "Clear/Off",
                        "Reason": str(news_info.get("message", ""))[:160]})
    _audit_rows.append({"Indicator": "Learning layer (similar trades / historical loss rate)", "Group": "validation", "Weight": "-",
                        "Bullish": 0, "Bearish": 0, "Net": 0,
                        "Data available": "Yes" if analysis.get("similar_trades_found", 0) else "No",
                        "Status": "Can only tighten, never relax a blocker",
                        "Reason": f"{analysis.get('similar_trades_found', 0)} similar closed trades"})
    st.dataframe(pd.DataFrame(_audit_rows), use_container_width=True, hide_index=True)
    st.write(f"Net score (bullish − bearish): **{analysis.get('net_score', 0)}** | Institutional net: **{analysis.get('institutional_score', 0)}** ({analysis.get('institutional_status', 'n/a')})")
    if analysis.get("no_trade_reasons"):
        st.markdown("**Why no trade:**")
        for _reason in analysis["no_trade_reasons"]:
            st.write(f"• {_reason}")
    else:
        st.markdown("**Why this setup qualified:**")
        for _reason in analysis.get("reasons", [])[-8:]:
            st.write(f"• {_reason}")

if gst is not None and bool(st.session_state.get("gs_on", True)):
    with st.expander("Which rules blocked signals most (rule blocker counter - info only)"):
        try:
            _gs_df = db_read(GATE_FILE)
        except Exception:
            _gs_df = None
        try:   # same test the sidebar uses: the cloud (Supabase) copy of the database counts as permanent storage
            _gs_durable = bool(durable_store is not None and durable_store.status().get("configured"))
        except Exception:
            _gs_durable = False
        _gs_sum = gst.summary(_gs_df) if _gs_df is not None else None
        if _gs_sum is None or _gs_sum.empty:
            st.caption("Nothing recorded yet. Every time the app sees a clear bullish or bearish lean that was NOT traded, it notes which rule stopped it (once per candle).")
        else:
            st.dataframe(_gs_sum, use_container_width=True, hide_index=True)
            _gs_ema = gst.ema_share(_gs_df)
            if _gs_ema is not None:
                st.write(f"Blocked candles where an EMA-based rule (MTF, anti-chase, trend votes) was the ONLY blocker: **{_gs_ema}%**")
            _gs_method, _gs_mode = "simple", "auto"
            try:
                _gs_set = _gs_replay_settings()
            except Exception:
                _gs_set = {"cfg": None, "kw": {}, "rules": {}, "independent": True, "capital": 100000.0, "risk_pct": 1.0, "risk_rs": 1000.0}
            try:   # what did price do after each block? (needs the next 12 candles of the same symbol / timeframe to be loaded)
                if pytime.time() - float(st.session_state.get("_gs_resolve_ts", 0)) > 45:
                    st.session_state["_gs_resolve_ts"] = pytime.time()
                    _gs_res, _gs_n = gst.resolve(_gs_df, data, selected, timeframe)
                    if _gs_n:
                        db_write(_gs_res, GATE_FILE)
                        _gs_df = _gs_res
                    if tsm is not None:                                   # replay as a real trade (needs the whole trading day to be loaded)
                        _gs_r3, _gs_n3 = tsm.resolve_full(_gs_df, data, selected, timeframe, cfg=_gs_set["cfg"])
                        if _gs_n3:
                            db_write(_gs_r3, GATE_FILE)
                            _gs_df = _gs_r3
                    _gs_tok = st.session_state.get("upstox_access_token", "")
                    if _gs_tok and str(st.session_state.get("gs_basis", "Auto")) != "Index only":
                        _gs_keys = gst.pending_option_keys(_gs_df, selected, timeframe)
                        _gs_try = st.session_state.setdefault("_gs_opt_try", {})
                        _gs_frames = {}
                        _gs_today = pd.Timestamp(ist_now().replace(tzinfo=None)).normalize()
                        _gs_exp = {}
                        try:
                            for _kk, _ee in zip(_gs_df["OptKey"].astype(str), _gs_df["OptExp"].astype(str)):
                                _gs_exp[_kk] = pd.to_datetime(_ee, errors="coerce")
                        except Exception:
                            _gs_exp = {}
                        _gs_cache_dir = os.path.join(DATA_DIR, "opt_candles")
                        for _k in _gs_keys:
                            _kf = os.path.join(_gs_cache_dir, re.sub(r"[^A-Za-z0-9_.|-]", "_", str(_k)) + f"_{timeframe}.csv")
                            _xp = _gs_exp.get(_k)
                            _expired = bool(_xp is not None and pd.notna(_xp) and _xp.normalize() < _gs_today)
                            if _expired or pytime.time() - float(_gs_try.get(_k, 0)) < (120 if not _gs_try.get(_k + "|fail") else 3600):
                                # expired contract (Upstox no longer serves it) or recently tried: use the copy saved earlier, never call Upstox again
                                try:
                                    if os.path.exists(_kf):
                                        _cf = pd.read_csv(_kf, index_col=0, parse_dates=True)
                                        if not _cf.empty:
                                            _gs_frames[_k] = _cf
                                except Exception:
                                    pass
                                continue
                            _gs_try[_k] = pytime.time()
                            try:
                                _fr = fetch_upstox_candles(_gs_tok, _k, timeframe)
                                _gs_frames[_k] = _fr
                                _gs_try.pop(_k + "|fail", None)
                                if _fr is not None and not _fr.empty:      # keep a copy: after expiry Upstox no longer gives these candles
                                    os.makedirs(_gs_cache_dir, exist_ok=True)
                                    _fr.to_csv(_kf)
                            except Exception as _gf_err:
                                _gs_try[_k + "|fail"] = 1                  # back off 1 hour for this contract
                                log_app_error("gate_stats_option_candles", _gf_err)
                        if True:   # always run: contracts that expired without candles are marked NA instead of being retried forever
                            _gs_res2, _gs_n2 = gst.resolve_option(_gs_df, _gs_frames, selected, timeframe)
                            if _gs_n2 or (_gs_res2 is not None and not _gs_res2.equals(_gs_df)):
                                db_write(_gs_res2, GATE_FILE)
                                _gs_df = _gs_res2
                            if tsm is not None:
                                _gs_res4, _gs_n4 = tsm.resolve_option_full(_gs_df, _gs_frames, selected, timeframe, cfg=_gs_set["cfg"])
                                if _gs_n4 or (_gs_res4 is not None and not _gs_res4.equals(_gs_df)):
                                    db_write(_gs_res4, GATE_FILE)
                                    _gs_df = _gs_res4
                _gs_method = "real" if (tsm is not None and str(st.session_state.get("gs_method", "Real trade rules")).startswith("Real")) else "simple"
                if bool(st.session_state.get("gs_net_on", True)):
                    _gs_mode = {"Index only": "index", "Option premium only": "premium"}.get(str(st.session_state.get("gs_basis", "Auto")), "auto")
                    _gs_fw = gst.forward_summary(_gs_df, cost_bps=float(st.session_state.get("gs_cost_bps", st.session_state.get("paper_cost_bps", 2.0))),
                                                 stop_slip_atr=float(st.session_state.get("gs_stop_slip_atr", 0.1)), mode=_gs_mode,
                                                 opt_cost_pct=float(st.session_state.get("gs_opt_cost_pct", 1.0)),
                                                 opt_stop_slip_pct=float(st.session_state.get("gs_opt_stop_slip_pct", 1.0)),
                                                 opt_fee_pct=float(st.session_state.get("gs_opt_fee_pct", 0.35)),
                                                 method=_gs_method, independent=bool(st.session_state.get("gs_indep", True)), exact=_gs_set["kw"].get("exact"), sig=_gs_set["kw"].get("sig"))
                else:
                    _gs_fw = gst.forward_summary(_gs_df)
            except Exception as _gs_fe:
                log_app_error("gate_stats_forward", _gs_fe)
                _gs_fw = None
            if _gs_fw is not None and not _gs_fw.empty:
                st.markdown("**What price did AFTER the block** (next 12 candles, in ATR; positive = price moved the way the blocked signal pointed)")
                st.dataframe(_gs_fw, use_container_width=True, hide_index=True)
                st.caption("Worked = price reached +2 ATR before -1 ATR. Failed = -1 ATR came first. Neighbouring candles often share the same move, so the real number of "
                           "independent cases is smaller than the count. The first columns ignore costs; the 'Net R' columns (Settings > Rule blocker counter) include them.")
                if bool(st.session_state.get("gs_net_on", True)):
                    if _gs_method == "real":
                        st.caption("Net R = what a real paper trade would have given, after costs and stop slippage, using the dashboard's own exits: stop at 1R (larger of 1 ATR and 0.1% of price), "
                                   "34% off at T1 (2R), 33% at T2 (3R), the rest at T3 (4R); stop moves to entry after T1 and to T1 after T2; a trailing stop (1 ATR behind the best price) after T1; "
                                   "a gap through the stop fills at the open; the stop wins if one candle touches both; a trade still open is closed at the last candle of that trading day. "
                                   "'Net trades' counts one trade at a time when that Setting is ON (neighbouring blocked candles are the same move). It needs the whole trading day to be loaded, so "
                                   "today's blocks appear after the close. Still paper data and a candle-by-candle replay (inside a candle the order of high and low is unknown), so use it to judge the rules, not as profit.")
                    else:
                        st.caption("Net R = result in R after costs and stop slippage. 1R = the real stop distance (larger of 1 ATR and 0.1% of price); stop at -1R, first target T1 at +2R, "
                                   "stop wins if one candle touches both; if neither is hit the trade is closed at the end of the 12 candles. Trailing stop and partial exits (T2/T3) are not simulated, "
                                   "so real results can differ. Use it to find rules worth a closer look, not as P&L.")
                    st.caption("'Net basis' shows what each row was tested on. Premium = the real option contract's candles (Upstox login needed when the block happened): "
                               "1R = entry premium minus stop premium, stop and T1 come from the option plan, the real bid-ask spread recorded at the block is used (buy at ask, sell at bid) plus brokerage/charges; if it was not recorded, a flat % of premium (Settings). "
                               "Index = the index price, used when no option data was recorded.")
            else:
                st.caption("Follow-through numbers appear once 12 candles have formed after a blocked candle (only for the symbol and timeframe you are viewing).")
            if tsm is not None and _gs_method == "real" and bool(st.session_state.get("gs_net_on", True)):
                try:   # every blocked candle once (not per rule), replayed as a real trade: by Premium / Index and by time of day
                    _gs_kw = dict(_gs_set["kw"])
                    _gs_ind = bool(st.session_state.get("gs_indep", True))
                    _gs_tb = tsm.trade_tables(_gs_df, "basis", independent=_gs_ind, rules=_gs_set["rules"], **_gs_kw)
                    _gs_th = tsm.trade_tables(_gs_df, "hour", independent=_gs_ind, rules=_gs_set["rules"], **_gs_kw)
                    if not _gs_tb.empty:
                        st.markdown("**If every blocked signal had been traded like a real trade: Premium vs Index** "
                                    + ("(one trade at a time, with your risk rules)" if _gs_ind else "(all blocked candles)"))
                        st.dataframe(_gs_tb, use_container_width=True, hide_index=True)
                    if not _gs_th.empty:
                        st.markdown("**By time of day (hour the block happened, IST)**")
                        st.dataframe(_gs_th, use_container_width=True, hide_index=True)
                        st.caption("Every blocked candle counted once here (not once per rule). Under 20 trades is too few to judge.")
                except Exception as _gs_te:
                    log_app_error("gate_stats_trade_tables", _gs_te)
            csv_download_button("Download blocked-candle log (CSV)", _gs_df, "gate_blocks.csv", "dl_gate_blocks")
            st.caption("'Only blocker' = that rule alone stopped the trade, so loosening it is what would have changed the result. Counts say how often a rule blocks, "
                       "not whether the block was right: compare with what price did next before loosening anything. Saved in " + GATE_FILE
                       + (" (permanent storage)." if (STORAGE_IS_CONFIGURED or _gs_durable) else " (temporary storage: it can reset on restart)."))

if expiry_seconds is not None:
    st.info(f"Signal Expiry Remaining: {expiry_seconds} sec")

st.subheader("Strategy Validation Dashboard")
sv1, sv2, sv3, sv4, sv5, sv6 = st.columns(6)
with sv1:
    st.metric("Validation Score", analysis["validation_score"])
with sv2:
    st.metric("Strategy Grade", analysis["strategy_grade"])
with sv3:
    st.metric("Trade Quality", analysis["trade_quality_score"])
with sv4:
    st.metric("Health Score", health_score if health_score is not None else "N/A")
with sv5:
    st.metric("Health Label", health_label)
with sv6:
    st.metric("Market Regime", analysis["market_regime"])

_ec_section("Market")
st.subheader("Multi Timeframe Alignment")
st.dataframe(mtf_table, use_container_width=True)
m1, m2, m3 = st.columns(3)
with m1:
    st.metric("Bullish TF", bull_count)
with m2:
    st.metric("Bearish TF", bear_count)
with m3:
    st.metric("MTF Status", mtf_confirmation)

if "Bullish" in mtf_grade:
    st.success(mtf_grade)
elif "Bearish" in mtf_grade:
    st.error(mtf_grade)
else:
    st.warning(mtf_grade)

_ec_section("Dashboard")
try:
    _vx = fetch_india_vix()
    _vxc = st.columns(2)
    with _vxc[0]:
        if _vx:
            _vc = "#16a34a" if _vx["pct"] > 0 else ("#dc2626" if _vx["pct"] < 0 else "#6b7280")      # green = up, red = down
            _va = "▲" if _vx["pct"] > 0 else ("▼" if _vx["pct"] < 0 else "■")
            st.markdown(f"<div style='padding:4px 0'><div style='font-size:0.85rem;opacity:0.7'>India VIX (now)</div>"
                        f"<div style='font-size:2rem;font-weight:600;line-height:1.2'>{_vx['ltp']:.2f}</div>"
                        f"<div style='color:{_vc};font-weight:600;font-size:1.05rem'>{_va} {_vx['pct']:+.2f}% &nbsp;({_vx['ltp'] - _vx['prev']:+.2f} pts vs previous close {_vx['prev']:.2f})</div></div>",
                        unsafe_allow_html=True)
            st.caption(f"{_vx['source']}, as of {_vx['asof']}. Up = options getting expensive; down = premiums deflating (IV crush).")
        else:
            st.metric("India VIX", "N/A")
            st.caption("Yahoo did not return ^INDIAVIX right now.")
    with _vxc[1]:
        _ivc, _ivt = iv_crush_active()
        if _ivc:
            st.error(_ivt)
        _chv = compute_chop(globals().get("data"))
        if np.isfinite(_chv):
            st.metric("Choppiness (14)", f"{_chv:.1f}", "choppy: avoid buying options" if _chv > float(st.session_state.get("chop_limit", 61.8)) else "not choppy", delta_color="off")
except Exception as _vxe:
    log_app_error("vix_card", _vxe)
top1, top2, top3, top4 = st.columns(4)
with top1:
    st.metric("Current Price", round(current_display_price, 2))
    st.caption(f"Displayed price source: {live_price_source}. If no provider quote is available, this value is the latest OHLC candle close—not a live tick.")
with top2:

    st.metric("Signal", analysis["signal_text"])

    similar_trades = analysis.get("similar_trades_found", 0)

    if similar_trades == 0:

        st.info("""
🧠 AI Learning Engine

Similar Trades: 0

Status: Learning Mode

No matching completed trades found yet.
""")

    else:

        confidence_label = (
            "Low" if similar_trades < 5
            else "Medium" if similar_trades < 20
            else "High"
        )

        st.success(
            f"""
🧠 AI Learning Engine

Similar Trades: {similar_trades}

Historical Win Rate: {analysis.get('historical_win_rate',0)}%

Historical Loss Rate: {analysis.get('historical_loss_rate',0)}%

Data Confidence: {confidence_label}
"""
        )   
with top3:
    _ci_m = _wilson_interval(analysis.get("win_chance"), analysis.get("win_chance_sample_size"))
    st.metric("Backtest Win Rate", f"{analysis['win_chance']:.1f}%" if analysis.get("win_chance") is not None else "N/A",
              help=(f"95% range {_ci_m[0]:.0f}-{_ci_m[1]:.0f}% from {analysis.get('win_chance_sample_size', 0)} trades "
                    f"(after {_backtest_cost_bps():g} bps/side costs). A small sample is far less certain than the single number."
                    if _ci_m else "Needs 30+ comparable trades."))
with top4:
    st.metric("Setup Confidence", f"{analysis['confidence']}%" if analysis.get("confidence") is not None else "N/A")
st.caption("Setup confidence is a structural score, not a predicted probability. Backtest win rate is shown only after 30+ comparable same-engine trades.")

a1, a2, a3, a4, a5, a6 = st.columns(6)
with a1:
    st.metric("ADX", round(analysis["adx"], 2))
with a2:
    _ema200_position = ("Above / bullish" if analysis["close_price"] > analysis["ema200"] else "Below / bearish" if analysis["close_price"] < analysis["ema200"] else "At EMA200") if analysis.get("ema200_available") else "Not mature"
    st.metric("Price vs EMA200", _ema200_position)
with a3:
    st.metric("SuperTrend", "Bullish" if analysis["supertrend_direction"] == 1 else "Bearish" if analysis["supertrend_direction"] == -1 else "Neutral")
with a4:
    st.metric("RR Ratio", analysis["rr_ratio"] if analysis["rr_ratio"] else "-")
with a5:
    st.metric("Dynamic OC", dynamic_oc_symbol)
with a6:
    if not news_filter_enabled:
        _news_metric_value = "OFF"
    elif news_info.get("status") == "error":
        _news_metric_value = "UNAVAILABLE"
    else:
        _news_metric_value = "BLOCKED" if not news_info.get("allow_trade", False) else "CLEAR"
    st.metric("News Filter", _news_metric_value)

b1, b2, b3, b4, b5, b6 = st.columns(6)
with b1:
    st.metric("VWAP", round(float(analysis["vwap"]), 2) if analysis["vwap"] is not None else "N/A")
with b2:
    st.metric("EMA20", round(analysis["ema20"], 2))
with b3:
    st.metric("EMA50", round(analysis["ema50"], 2))
with b4:
    st.metric("EMA200", round(analysis["ema200"], 2) if analysis.get("ema200_available") else "N/A — need 200 bars")
with b5:
    st.metric("RSI", round(analysis["rsi"], 2))
with b6:
    st.metric("ATR", round(analysis["atr"], 2))

mac1, mac2, mac3, mac4 = st.columns(4)
with mac1:
    st.metric("MACD", round(float(analysis["macd"]), 4))
with mac2:
    st.metric("MACD Signal", round(float(analysis["macd_signal"]), 4))
with mac3:
    st.metric("MACD Histogram", round(float(analysis["macd_hist"]), 4))
with mac4:
    st.metric("Candle Pattern Score", analysis["candle_pattern_score"])
score1, score2, score3, score4 = st.columns(4)
with score1:
    st.metric("Bullish Score", analysis["bullish_score"])
with score2:
    st.metric("Bearish Score", analysis["bearish_score"])
with score3:
    st.metric("PCR", analysis["pcr"] if analysis["pcr"] is not None else "N/A")
with score4:
    st.metric("OI Bias", analysis["oi_bias"])

c1, c2, c3, c4 = st.columns(4)
with c1:
    st.metric("Support", round(analysis["support"], 2))
with c2:
    st.metric("Resistance", round(analysis["resistance"], 2))
with c3:
    st.metric("Gap %", analysis["gap_pct"])
with c4:
    st.metric("No Trade Zone", "Yes" if analysis["no_trade_zone"] else "No")

r1, r2, r3, r4 = st.columns(4)
with r1:
    st.metric("Trending Market", "Yes" if analysis["trending_market"] else "No")
with r2:
    st.metric("Sideways Market", "Yes" if analysis["sideways_market"] else "No")
with r3:
    st.metric("High Volatility", "Yes" if analysis["high_volatility_market"] else "No")
with r4:
    st.metric("Signal Quality", signal_quality)

_ec_section("Portfolio")
st.subheader("Risk Management")
rk1, rk2, rk3, rk4, rk5 = st.columns(5)
risk_state = load_risk_state()
weekly_risk = load_weekly_risk()
monthly_risk = load_monthly_risk()
with rk1:
    st.metric("Paper Balance", round(paper_balance, 2))
with rk2:
    st.metric("Daily Lock", "Yes" if bool(risk_state.loc[0, "DailyLock"]) else "No")
with rk3:
    st.metric("Weekly Lock", "Yes" if bool(weekly_risk.loc[0, "WeeklyLock"]) else "No")
with rk4:
    st.metric("Monthly Lock", "Yes" if bool(monthly_risk.loc[0, "MonthlyLock"]) else "No")
with rk5:
    st.metric("Risk Status", risk_msg)
with st.expander("🛑 Kill switch: close all positions and halt trading"):
    st.caption("Closes every OPEN paper position at the latest price the app has and switches 'Trading enabled' OFF so no new entry can be opened. "
               "Turn Trading enabled back on in 'Edit risk limits' when you are ready.")
    _kill_ok = st.checkbox("I understand this closes all open paper positions now", key="kill_confirm")
    if st.button("CLOSE ALL & HALT", key="kill_switch_btn", type="primary", disabled=not _kill_ok):
        try:
            _kn, _km = flatten_all_open(lambda _s: (float(current_display_price) if str(_s) == str(selected) else None), "Kill switch: close all")
            halt_trading(True)
            st.success(f"Trading halted. {_kn} position(s) closed.")
            for _m in _km:
                st.caption(_m)
            st.rerun()
        except Exception as _ke:
            log_app_error("kill_switch", _ke)
            st.error(f"Kill switch error: {_ke}")

with st.expander("Edit risk limits (paper trading)"):
    _rs = load_risk_state()
    _r1, _r2, _r3 = st.columns(3)
    _risk_pct = _r1.number_input("Risk per trade %", 0.1, 10.0, float(_rs.loc[0, "RiskPerTradePct"]), 0.1, key="edit_risk_pct")
    _dloss = _r2.number_input("Max daily loss (₹)", 100.0, 10000000.0, float(_rs.loc[0, "DailyLossLimit"]), 100.0, key="edit_daily_loss")
    _maxtr = _r3.number_input("Max trades per day", 1, 100, int(_rs.loc[0, "MaxTradesPerDay"]), 1, key="edit_max_trades")
    _r4, _r5, _r6 = st.columns(3)
    _maxopen = _r4.number_input("Max open positions", 1, 50, int(_rs.loc[0, "MaxOpenPositions"]), 1, key="edit_max_open")
    _capprot = _r5.number_input("Capital protection % (floor below initial)", 1.0, 90.0, float(_rs.loc[0, "CapitalProtectionPct"]), 1.0, key="edit_cap_prot")
    _tren = _r6.checkbox("Trading enabled", bool(_rs.loc[0, "TradingEnabled"]), key="edit_trading_enabled")
    if st.button("Save risk limits", key="save_risk_limits"):
        _rs.loc[0, "RiskPerTradePct"] = _risk_pct
        _rs.loc[0, "DailyLossLimit"] = _dloss
        _rs.loc[0, "MaxTradesPerDay"] = int(_maxtr)
        _rs.loc[0, "MaxOpenPositions"] = int(_maxopen)
        _rs.loc[0, "CapitalProtectionPct"] = _capprot
        _rs.loc[0, "TradingEnabled"] = bool(_tren)
        save_risk_state(_rs)
        st.success("Risk limits saved.")
        st.rerun()

with st.expander("🛠 Repair paper account (wrong trade, negative balance, stuck locks)"):
    _rp_state = load_paper_state()
    st.caption(f"Cash {float(_rp_state.loc[0, 'Balance']):,.2f} | Reserved margin {float(_rp_state.loc[0, 'UsedMargin']):,.2f} | Starting balance {float(_rp_state.loc[0, 'InitialBalance']):,.2f}. "
               "Locks are recalculated from CLOSED trades and from equity on every refresh, so pressing nothing will not clear them: "
               "either void the wrongly priced trade(s), raise the limits, or reset the account. Everything here is a copy-first action (journal backup file is written).")
    _rp_j = load_journal()
    _rp_closed = _rp_j[_rp_j["Status"].astype(str).str.upper().eq("CLOSED")] if not _rp_j.empty else _rp_j
    if _rp_closed.empty:
        st.info("No closed trades to void.")
    else:
        _rp_show = _rp_closed.tail(15)
        _rp_labels = {int(i): f"#{int(i)}  {r.get('DateTime','')}  {r.get('Symbol','')}  {r.get('Side', r.get('Signal',''))}  qty {r.get('Quantity','')}  entry {r.get('EntryPrice','')}  exit {r.get('ExitPrice','')}  PnL {r.get('PnL','')}" for i, r in _rp_show.iterrows()}
        _rp_pick = st.multiselect("Void these wrongly priced CLOSED trades (they stop counting in P&L, reports and locks)", list(_rp_labels.keys()),
                                  format_func=lambda k: _rp_labels[k], key="rp_void_pick")
        if st.button("Void selected trades", key="rp_void_btn", disabled=not _rp_pick):
            _n, _m = void_trades(_rp_pick, "voided by user: wrong price")
            (st.success if _n else st.error)(_m)
            if _n: st.rerun()
    _rp_ok = st.checkbox("Reset paper cash to the starting balance (needs no OPEN positions)", key="rp_reset_ok")
    _rp_bal = st.number_input("Starting balance (₹)", 1000.0, 100000000.0, float(_rp_state.loc[0, "InitialBalance"]), 1000.0, key="rp_reset_bal")
    if st.button("Reset paper account", key="rp_reset_btn", disabled=not _rp_ok):
        _ok, _m = reset_paper_account(_rp_bal)
        (st.success if _ok else st.error)(_m)
        if _ok: st.rerun()
    _rp_w, _rp_m = load_weekly_risk(), load_monthly_risk()
    _w1, _w2 = st.columns(2)
    _wl = _w1.number_input("Weekly loss limit (₹)", 100.0, 100000000.0, float(_rp_w.loc[0, "WeeklyLossLimit"]), 500.0, key="rp_wk_lim")
    _ml = _w2.number_input("Monthly loss limit (₹)", 100.0, 100000000.0, float(_rp_m.loc[0, "MonthlyLossLimit"]), 500.0, key="rp_mo_lim")
    if st.button("Save weekly / monthly limits", key="rp_lim_btn"):
        _rp_w.loc[0, "WeeklyLossLimit"] = _wl; _rp_m.loc[0, "MonthlyLossLimit"] = _ml
        save_weekly_risk(_rp_w); save_monthly_risk(_rp_m); update_risk_locks()
        st.success("Limits saved."); st.rerun()

LESSONS_FILE = os.path.join(DATA_DIR, "loss_lessons.csv")


def _load_lessons():
    try:
        return safe_read_csv(LESSONS_FILE, pd.DataFrame(columns=lau.LESSON_COLS)) if lau is not None else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


def _lesson_hits_fn(side):
    """Approved lessons that match the current signal's snapshot (empty list when none / feature unavailable)."""
    try:
        if lau is None:
            return []
        ls = _load_lessons()
        if ls.empty:
            return []
        return lau.active_hits(analysis.get("feature_snapshot"), side, ls, entry_dt=ist_now().strftime("%d-%m-%Y %H:%M:%S"))
    except Exception as _lh_err:
        log_app_error("lesson_hits", _lh_err)
        return []


if lau is not None:
  with st.expander("🧠 Loss Autopsy & Lessons (app finds the mistake, YOU approve the lesson)"):
    st.caption("Pick a losing trade. The app checks the conditions saved at its entry (trend strength, volume, higher timeframes, VWAP, RSI, stop size, entry time) "
               "and tests each one on all your other closed trades. You approve what looks right; approved lessons then WARN on new signals "
               "(they block an order only if you switch that lesson to BLOCK). These are probable causes, not proof - with fewer than 30 trades treat them as hints.")
    _au_j = load_journal()
    _au_c = lau.closed_trades(_au_j)
    _au_loss = _au_c[_au_c["_pnl"] < 0] if not _au_c.empty else _au_c
    if _au_loss.empty:
        st.info("No losing closed trade yet.")
    else:
        _au_show = _au_loss.tail(30)
        _au_lbl = {int(i): f"#{int(i)}  {r.get('DateTime','')}  {r.get('Symbol','')}  {r.get('Side','')}  PnL {r.get('PnL','')}  ({r.get('LossReason','')})" for i, r in _au_show.iterrows()}
        _au_pick = st.selectbox("Losing trade to analyse", list(reversed(list(_au_lbl.keys()))), format_func=lambda k: _au_lbl[k], key="au_pick")
        if st.button("Analyse this loss", key="au_go"):
            st.session_state["au_result"] = {"idx": int(_au_pick), "items": lau.autopsy(_au_j.loc[_au_pick], _au_j)}
        _au_res = st.session_state.get("au_result")
        if _au_res and _au_res.get("idx") == int(_au_pick):
            if not _au_res["items"]:
                st.success("No clear mistake in the entry snapshot (or the snapshot data is missing). This may be a normal loss, news, or execution. No lesson is suggested.")
            else:
                st.markdown("**What the app found in this trade's entry:**")
                for _it in _au_res["items"]:
                    with st.container(border=True):
                        st.markdown(f"**{_it['title']}**")
                        st.caption(_it["evidence"])
                        st.caption(lau.stats_text(_it["stats"]))
                        st.caption(f"If approved: a warning appears whenever a new {_it['side']} signal has this same condition.")
                        if st.button(f"✅ Approve as lesson (WARN)", key=f"au_ok_{_it['code']}"):
                            _ls, _added = lau.add_lesson(_load_lessons(), lau.new_lesson(_it["code"], _it["side"], _it["evidence"], source=_au_res["idx"]))
                            safe_write_csv(_ls, LESSONS_FILE)
                            st.success("Lesson saved." if _added else "This lesson already exists (now active).")
                            st.rerun()
    _au_ls = _load_lessons()
    if not _au_ls.empty:
        st.markdown("**Approved lessons**")
        for _li, _l in _au_ls.iterrows():
            _c1, _c2, _c3, _c4 = st.columns([5, 1.4, 1.4, 1.2])
            _c1.markdown(f"{'🟢' if lau.as_bool(_l['Active']) else '⚪'} **{_l['Title']}** ({_l['Side']}) · {_l['Mode']}")
            _c1.caption(f"{_l['Evidence']} — from trade #{_l['SourceTrade']}, {_l['CreatedAt']}")
            if _c2.button("Switch to " + ("BLOCK" if str(_l["Mode"]) == "WARN" else "WARN"), key=f"au_mode_{_li}"):
                _ls = _au_ls.copy(); _ls.loc[_li, "Mode"] = "BLOCK" if str(_l["Mode"]) == "WARN" else "WARN"
                safe_write_csv(_ls, LESSONS_FILE); st.rerun()
            if _c3.button("Turn " + ("OFF" if lau.as_bool(_l["Active"]) else "ON"), key=f"au_act_{_li}"):
                _ls = _au_ls.copy(); _ls.loc[_li, "Active"] = not lau.as_bool(_l["Active"])
                safe_write_csv(_ls, LESSONS_FILE); st.rerun()
            if _c4.button("Delete", key=f"au_del_{_li}"):
                safe_write_csv(_au_ls.drop(index=_li).reset_index(drop=True), LESSONS_FILE); st.rerun()

st.subheader("Paper Trading — BUY / SELL / CLOSE | Virtual Orders Only")
st.caption("No broker orders are sent. Suggested levels are analytical estimates, not guaranteed outcomes. Short positions reserve full notional as virtual margin.")

paper_state = load_paper_state()
paper_balance = float(paper_state.loc[0, "Balance"])
used_margin = float(paper_state.loc[0, "UsedMargin"])
paper_journal = load_journal()
open_paper = paper_journal[paper_journal.get("Status", pd.Series(dtype=str)).astype(str).str.upper().eq("OPEN")].copy() if not paper_journal.empty else pd.DataFrame()
realized_pnl = 0.0
if not paper_journal.empty:
    if "RealizedPnL" in paper_journal.columns:
        realized_pnl += pd.to_numeric(paper_journal["RealizedPnL"], errors="coerce").fillna(0).sum()
    if "PnL" in paper_journal.columns:
        legacy_closed = paper_journal.get("Status", pd.Series("", index=paper_journal.index)).astype(str).str.upper().eq("CLOSED")
        legacy_zero_realized = pd.to_numeric(paper_journal.get("RealizedPnL", 0), errors="coerce").fillna(0).eq(0)
        realized_pnl += pd.to_numeric(paper_journal.loc[legacy_closed & legacy_zero_realized, "PnL"], errors="coerce").fillna(0).sum()

unrealized_selected = 0.0
if not open_paper.empty:
    for _, pos in open_paper.iterrows():
        if str(pos.get("Symbol", "")) != str(selected):
            continue
        qty_now = float(pos.get("RemainingQty", pos.get("Quantity", 0)) or 0)
        side_now = str(pos.get("Side", pos.get("Signal", "BUY"))).upper()
        unrealized_selected += _paper_side_pnl(float(pos["EntryPrice"]), float(current_display_price), qty_now, side_now)

@st.cache_data(max_entries=1, ttl=6 * 3600, show_spinner=False)
def _opt_master_rows():
    """Only the option rows we need from Upstox's daily instrument master (keeps memory small)."""
    keep = []
    for _r in fetch_upstox_instrument_master():
        if str(_r.get("instrument_type", "")).upper() in ("CE", "PE") and str(_r.get("segment", "")).upper() in ("NSE_FO", "BSE_FO") \
                and str(_r.get("underlying_symbol", _r.get("name", ""))).strip().upper() in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"):
            keep.append({k: _r.get(k) for k in ("segment", "instrument_type", "underlying_symbol", "name", "strike_price", "expiry", "lot_size", "instrument_key", "trading_symbol")})
    return keep


def _opt_active_fn(_sym):
    return bool(st.session_state.get("opt_on", False)) and opp is not None


def _opt_entry_fn(_sym, _side, _analysis):
    """Open a paper option position. Returns (ok, message). Never touches the index-trade path."""
    token = st.session_state.get("upstox_access_token", "")
    if not token:
        return False, "Option mode needs the Upstox login (token). Connect Upstox in Settings, or turn Option premium paper trading OFF."
    if _sym not in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"):
        return False, f"Option mode supports NIFTY, BANKNIFTY, FINNIFTY and SENSEX only (selected: {_sym})."
    try:
        rows = _opt_master_rows()
    except Exception as exc:
        return False, f"Could not load the Upstox option list: {exc}"
    spot = float(current_display_price)
    c = opp.pick_contract(rows, _sym, spot, _side, moneyness=st.session_state.get("opt_strike", "ATM"))
    if not c:
        return False, "No suitable option contract found near the current price (nothing was opened)."
    prem = fetch_upstox_ltp(token, c["instrument_key"])
    if not opp.premium_sane(prem, spot):
        return False, f"Option quote looks wrong or missing for {c['label']} (got {prem}); nothing was opened."
    qty = int(st.session_state.get("opt_lots", 1)) * int(c["lot_size"])
    cost = float(prem) * qty
    if cost > paper_balance:
        return False, f"Insufficient virtual cash. Cost ₹{cost:,.2f} ({qty} × ₹{prem:,.2f}); available ₹{paper_balance:,.2f}."
    if ogw is not None:
        _ok, _m = ogw.validate_order(c["label"], "BUY", qty, prem, last_price=prem, trading_enabled=True)
        if not _ok:
            return False, _m
    lv = opp.premium_levels(prem, float(st.session_state.get("opt_sl_pct", 30.0)), float(st.session_state.get("opt_t1_pct", 25.0)),
                            float(st.session_state.get("opt_t2_pct", 50.0)), float(st.session_state.get("opt_t3_pct", 80.0)))
    _idx_sl, _how = None, "fixed % levels"
    if opl is not None and bool(st.session_state.get("opt_use_plan", True)):
        try:
            _il = get_suggested_paper_levels(_analysis, _side, spot, timeframe)       # the index signal's own stop and targets
            _pl = opl.levels_for_contract(_sym, _side, c["strike"], c["expiry"], c["lot_size"], spot, _il["stop_loss"],
                                          [_il["target1"], _il["target2"], _il["target3"]], prem,
                                          hold_minutes=float(st.session_state.get("op_hold", 30)))
            if _pl:
                lv, _idx_sl, _how = _pl, float(_il["stop_loss"]), "index-plan levels"
        except Exception as _pe:
            log_app_error("option_plan_levels", _pe)
    if bool(st.session_state.get("chop_guard_on", True)):
        try:
            _ch = compute_chop(globals().get("data"))
            _cl = float(st.session_state.get("chop_limit", 61.8))
            if np.isfinite(_ch) and _ch > _cl:
                return False, f"Not opened: the market is choppy (Choppiness Index {_ch:.1f} > {_cl:g}). Bought options lose to decay in ranges. Turn the guard off in Settings > Option buying guards."
        except Exception as _che:
            log_app_error("opt_chop_guard", _che)
    if bool(st.session_state.get("vix_guard_block", True)):
        _ivc, _ivt = iv_crush_active()
        if _ivc:
            return False, "Not opened: " + _ivt + " Turn the guard off in Settings > Option buying guards."
    if bool(st.session_state.get("opt_dup_guard", True)):
        try:
            _dj = load_journal()
            if _dj is not None and not _dj.empty:
                _dm = _dj[_dj["Notes"].astype(str).str.contains(str(c["instrument_key"]), regex=False)]
                _now = pd.Timestamp(ist_now()).tz_localize(None)
                _wait = float(st.session_state.get("opt_dup_min", 10))
                for _, _dr in _dm.iterrows():
                    _stt = str(_dr.get("Status", "")).upper()
                    if _stt == "OPEN":
                        return False, f"Not opened: {c['label']} is already open (a second entry doubles the risk on the same setup). Turn the guard off in Settings > Trade timing guard if you really want it."
                    if _stt == "CLOSED":
                        _xt = pd.to_datetime(_dr.get("ExitTime"), format="%d-%m-%Y %H:%M:%S", errors="coerce")
                        if pd.notna(_xt) and (_now - _xt).total_seconds() < _wait * 60:
                            return False, f"Not opened: {c['label']} was closed {int((_now - _xt).total_seconds() // 60)} min ago (wait {_wait:g} min, Settings > Trade timing guard)."
        except Exception as _dge:
            log_app_error("opt_dup_guard", _dge)
    if not paper_trade_entry(prem, qty, side="BUY"):
        return False, "Paper-state write failed."
    add_trade_to_journal(c["label"], timeframe, "BUY", prem, qty, lv["stop_loss"], lv["target1"], lv["target2"], lv["target3"], lv["trailing_stop"],
                         _analysis, notes=opp.make_notes(c, f"(index {_sym} {spot:,.2f}, signal {_side}) [und={_sym}] [isl={_idx_sl if _idx_sl is not None else ''}] [sd={_side}]"),
                         auto_exit=paper_auto_exit_enabled, atr=lv["atr"])
    try:   # the journal row must carry the contract name (see _opt_repair_open_symbols); fix it straight away for the row just written
        _jj = load_journal()
        _mm = _jj[(_jj["Status"].astype(str).str.upper() == "OPEN") & _jj["Notes"].astype(str).str.contains(str(c["instrument_key"]), regex=False)
                  & (_jj["Symbol"].astype(str) != str(c["label"]))]
        if not _mm.empty:
            _jj.at[_mm.index[-1], "Symbol"] = c["label"]
            save_journal(_jj)
    except Exception as _se:
        log_app_error("opt_entry_symbol", _se)
    return True, (f"Paper OPTION order opened: {c['label']} × {qty} ({int(st.session_state.get('opt_lots', 1))} lot) at premium ₹{prem:,.2f}. "
                  f"Stop ₹{lv['stop_loss']:,.2f}, T1 ₹{lv['target1']:,.2f}, T2 ₹{lv['target2']:,.2f}, T3 ₹{lv['target3']:,.2f} ({_how}). No real order was sent.")


def _opt_manage_fn():
    """Check every open option paper position against its Upstox premium (page open only)."""
    token = st.session_state.get("upstox_access_token", "")
    if opp is None or paper_journal is None or paper_journal.empty:
        return
    if _opt_repair_open_symbols():
        return                                   # rows were renamed; the next refresh manages them with the new names
    for _i, _r in paper_journal[paper_journal["Status"].astype(str).str.upper().eq("OPEN")].iterrows():
        key = opp.key_from_notes(_r.get("Notes", ""))
        if not key:
            continue
        label = str(_r.get("Symbol", ""))
        exp = opp.expiry_from_notes(_r.get("Notes", ""))
        if exp and ist_now().date() > exp:
            st.warning(f"{label} has expired - close it manually (an expired contract has no quote).")
            continue
        ltp = fetch_upstox_ltp(token, key) if token else None
        if not ltp:
            st.warning(f"{label}: no option premium right now (Upstox login needed). Auto-exit is waiting.")
            continue
        if exw is not None:
            exw.set_external_price(label, ltp, "Upstox option")
        if bool(st.session_state.get("opt_index_exit", True)):
            try:
                import re as _re
                _n = str(_r.get("Notes", ""))
                _m_isl, _m_und, _m_sd = (_re.search(r"\[isl=([0-9.]+)\]", _n), _re.search(r"\[und=([A-Z]+)\]", _n), _re.search(r"\[sd=(BUY|SELL)\]", _n))
                if _m_isl and _m_und and _m_sd and str(selected) == _m_und.group(1) and np.isfinite(_al_num(current_display_price)):
                    _isl, _px = float(_m_isl.group(1)), float(current_display_price)
                    if (_m_sd.group(1) == "BUY" and _px <= _isl) or (_m_sd.group(1) == "SELL" and _px >= _isl):
                        _ok, _ = close_paper_position(_i, ltp, f"Auto Exit - Index stop {_isl:,.2f} hit (index {_px:,.2f})")
                        if _ok:
                            st.warning(f"{label}: closed because the index crossed its stop {_isl:,.2f}.")
                            continue
            except Exception as _ie:
                log_app_error("option_index_exit", _ie)
        res = auto_paper_trade_exit(ltp, symbol=label, atr=None)
        if res.get("closed", 0) or res.get("partial", 0):
            st.success(f"Option auto-exit {label}: {res.get('closed', 0)} closed, {res.get('partial', 0)} scale-out(s).")


def _ec_assess(df, side, entry=None):
    """Trend Health / Exit Score reading for the current candles. {"ok": False} when unavailable."""
    if thl is None:
        return {"ok": False, "reason": "trade_health.py is not uploaded"}
    try:
        h = thl.assess(df, side, entry=entry, cfg={"hold_max": float(st.session_state.get("th_hold_max", 40.0)),
                                                   "exit_min": float(st.session_state.get("th_exit_min", 70.0))}, history=5)
        h["ts"] = pytime.time()
        return h
    except Exception as exc:
        log_app_error("trade_health", exc)
        return {"ok": False, "reason": str(exc)}


def _ec_health_strip(label, values):
    return f"{label}: " + " → ".join(str(v) for v in values)


def _ec_render_health(h, side, entry=None, stop=None, show_levels=True):
    """One compact Trend Health card (used at signal time and on every open position)."""
    if not h.get("ok"):
        st.caption("Trend Health: " + str(h.get("reason", "not available")))
        return
    up = str(side).upper() == "BUY"
    c1, c2, c3, c4 = st.columns(4)
    if entry is not None:
        c1.metric("Entry", round(float(entry), 2))
    c2.metric("Bullish Above" if up else "Bearish Below", round(h["valid_level"], 2))
    c3.metric("Trend Health", f"{h['health']}%")
    c4.metric("Exit Score", f"{h['score']} / 100")
    st.markdown(f"**{h['label']}** — {h['message']}" + (f"  \n_Reason: {h['exit_reason']}_" if h.get("exit_reason") else ""))
    if h.get("history"):
        st.caption(_ec_health_strip("Trend Health", [x["health"] for x in h["history"]]) + "   |   "
                   + _ec_health_strip("Exit Score", [x["score"] for x in h["history"]]) + "   (oldest → latest bar)")
    if show_levels and stop is not None and thl is not None:
        try:
            sug = thl.suggest_stop(side, float(entry if entry is not None else h["price"]), float(stop), float(h["price"]), h["levels"], h["state"],
                                   2.0 * float(entry if entry is not None else h["price"]) * float(st.session_state.get("paper_cost_bps", 2.0)) / 1e4)
            st.caption(f"Suggested tighter stop: ₹{sug:,.2f}" if sug is not None else "Suggested stop: current stop is already tighter or no safe level yet.")
        except Exception:
            pass
    with st.expander("How this score was made"):
        comp = h["components"]
        st.write({k: ("n/a (feed has no volume)" if v is None else f"{v}% danger") for k, v in comp.items()})
        st.caption("Weights: Momentum 30%, Trend 25%, Volume 20%, Structure 15%, Volatility 10% (volume is left out when the feed has none, e.g. Yahoo indices). "
                   "0-40 hold · 40-70 protect · 70+ exit, or a structure break / SuperTrend flip. Starting values, not fitted to your data.")


paper_auto_exit_enabled = render_paper_exit_mode_selector()

# The selected mode immediately arms or disarms every open virtual position.
paper_journal = sync_open_position_auto_exit(paper_auto_exit_enabled, paper_journal)

if paper_auto_exit_enabled:
    _opp_strong = None
    try:
        _st_txt = str(analysis.get("signal_text", "")).upper()
        if _st_txt.startswith("STRONG"):
            _opp_strong = "buy" if "BUY" in _st_txt else "sell"
    except Exception:
        _opp_strong = None
    _ec_health_map = {}
    try:
        if st.session_state.get("tr_ride_on", False) and thl is not None and paper_journal is not None and not paper_journal.empty:
            _om = paper_journal["Status"].astype(str).str.upper().eq("OPEN") & paper_journal["Symbol"].astype(str).eq(str(selected))
            for _, _pr in paper_journal[_om].iterrows():
                if str(_pr.get("Timeframe", "")) == str(timeframe):
                    _sd = str(_pr.get("Side", _pr.get("Signal", "BUY"))).upper()
                    _hh = _ec_assess(data, _sd)
                    if _hh.get("ok"):
                        _ec_health_map[f"{_sd}|{timeframe}"] = _hh
    except Exception as _he:
        log_app_error("trend_ride_health", _he)
    _opt_repair_open_symbols()
    auto_result = _call_compat(auto_paper_trade_exit, current_display_price, symbol=selected, atr=analysis.get("atr"), opposite_strong=_opp_strong,
                               health=_ec_health_map or None)
    if auto_result.get("closed", 0) or auto_result.get("partial", 0):
        st.success(
            f"Auto-exit manager: {auto_result.get('closed', 0)} position(s) fully closed; "
            f"{auto_result.get('partial', 0)} target scale-out(s) executed."
        )
    try:
        _opt_manage_fn()
    except Exception as _opt_err:
        log_app_error("option_manage", _opt_err)
    try:   # optional day-end square-off (Settings, default OFF): once per trading day, only on weekdays, at or after the chosen time
        if bool(st.session_state.get("sq_on", False)):
            _sq_now = ist_now()
            _sq_h, _sq_m = (int(x) for x in str(st.session_state.get("sq_time", "15:15")).split(":"))
            _sq_key = _sq_now.strftime("%Y-%m-%d")
            if _sq_now.weekday() < 5 and (_sq_now.hour * 60 + _sq_now.minute) >= (_sq_h * 60 + _sq_m) and (_sq_now.hour * 60 + _sq_now.minute) <= 15 * 60 + 45 \
                    and st.session_state.get("_sq_done") != _sq_key:
                st.session_state["_sq_done"] = _sq_key
                _sq_n, _sq_msgs = flatten_all_open(lambda _s: (float(current_display_price) if str(_s) == str(selected) else None), "Day-end square-off")
                if _sq_n:
                    st.info(f"Day-end square-off: {_sq_n} open paper position(s) closed.")
    except Exception as _sq_err:
        log_app_error("day_end_squareoff", _sq_err)
    # Refresh balances and open-position rows after any automatic partial/full exit.
    paper_state = load_paper_state()
    paper_balance = float(paper_state.loc[0, "Balance"])
    used_margin = float(paper_state.loc[0, "UsedMargin"])
    paper_journal = load_journal()
    open_paper = paper_journal[paper_journal.get("Status", pd.Series(dtype=str)).astype(str).str.upper().eq("OPEN")].copy() if not paper_journal.empty else pd.DataFrame()
    realized_pnl = 0.0
    if not paper_journal.empty:
        realized_pnl += pd.to_numeric(paper_journal.get("RealizedPnL", 0), errors="coerce").fillna(0).sum()
        legacy_closed = paper_journal.get("Status", pd.Series("", index=paper_journal.index)).astype(str).str.upper().eq("CLOSED")
        legacy_zero_realized = pd.to_numeric(paper_journal.get("RealizedPnL", 0), errors="coerce").fillna(0).eq(0)
        if "PnL" in paper_journal.columns:
            realized_pnl += pd.to_numeric(paper_journal.loc[legacy_closed & legacy_zero_realized, "PnL"], errors="coerce").fillna(0).sum()
    unrealized_selected = 0.0
    if not open_paper.empty:
        for _, pos in open_paper.iterrows():
            if str(pos.get("Symbol", "")) == str(selected):
                qty_now = float(pos.get("RemainingQty", pos.get("Quantity", 0)) or 0)
                side_now = str(pos.get("Side", pos.get("Signal", "BUY"))).upper()
                unrealized_selected += _paper_side_pnl(float(pos["EntryPrice"]), float(current_display_price), qty_now, side_now)

# Dashboard's suggested directional plan is selected from the stronger score. Both BUY and SELL can be placed manually.
plan_side = "BUY" if int(analysis.get("bullish_score", 0)) >= int(analysis.get("bearish_score", 0)) else "SELL"
paper_plan = _call_compat(get_suggested_paper_levels, analysis, plan_side, current_display_price, timeframe=timeframe)
recommended_qty_risk = calculate_position_size(current_display_price, paper_plan["stop_loss"], paper_balance)
max_affordable_qty = int(max(0.0, paper_balance) // max(float(current_display_price), 0.01))
recommended_qty = max(1, min(int(recommended_qty_risk), max(1, max_affordable_qty)))

pm1, pm2, pm3, pm4 = st.columns(4)
with pm1:
    st.metric("Paper Cash", f"₹{paper_balance:,.2f}")
with pm2:
    st.metric("Used Virtual Margin", f"₹{used_margin:,.2f}")
with pm3:
    st.metric("Realized Paper P&L", f"₹{realized_pnl:,.2f}")
with pm4:
    st.metric("Open Paper Positions", int(len(open_paper)))
pm5, pm6, pm7 = st.columns(3)
with pm5:
    st.metric("Selected Symbol Unrealized P&L", f"₹{unrealized_selected:,.2f}")
with pm6:
    st.metric("Bullish / Bearish Score", f"{analysis['bullish_score']} / {analysis['bearish_score']}")
with pm7:
    st.metric("PCR", analysis["pcr"] if analysis["pcr"] is not None else "N/A")

st.markdown(f"**Suggested plan direction:** {plan_side} / {'LONG' if plan_side == 'BUY' else 'SHORT'}  ·  **Current signal:** {analysis['signal_text']}")
for _lh in _lesson_hits_fn(plan_side):
    st.warning(f"🧠 Lesson you approved ({_lh['mode']}): {_lh['title']} - {_lh['evidence']}")
st.caption("When the signal is NO TRADE, the levels below are an ATR-based paper-planning reference only; they do not convert the signal into a live recommendation.")
try:
    _sig_t = str(analysis.get("signal_type", "")).lower()
    _h_side = "BUY" if _sig_t == "buy" else "SELL" if _sig_t == "sell" else plan_side
    with st.expander(f"📈 Trend Health & Exit Score — {_h_side} plan" + ("" if _sig_t in ("buy", "sell") else " (no live signal; reference only)"), expanded=(_sig_t in ("buy", "sell"))):
        _ec_render_health(_ec_assess(data, _h_side, entry=current_display_price), _h_side, entry=current_display_price, show_levels=False)
        st.caption("Exit Score rising across bars (e.g. 24 → 31 → 42 → 61) means the trend is fading. This card is advice; it does not place or close anything.")
except Exception as _hc_err:
    log_app_error("trend_health_signal_card", _hc_err)

pl1, pl2, pl3, pl4, pl5, pl6 = st.columns(6)
with pl1:
    st.metric("Suggested Entry", round(paper_plan["entry"], 2))
with pl2:
    st.metric("Suggested Stop Loss", round(paper_plan["stop_loss"], 2))
with pl3:
    st.metric("Target 1", round(paper_plan["target1"], 2))
with pl4:
    st.metric("Target 2", round(paper_plan["target2"], 2))
with pl5:
    st.metric("Target 3", round(paper_plan["target3"], 2))
with pl6:
    st.metric("Initial Trailing Stop", round(paper_plan["trailing_stop"], 2))

st.markdown("**Place a virtual paper order**")
order_qty = st.number_input(
    "Quantity", min_value=1, max_value=1000000, value=int(recommended_qty), step=1,
    key=f"paper_order_qty_{selected}_{timeframe}"
)
order_cols = st.columns(2)
with order_cols[0]:
    buy_clicked = st.button("BUY / LONG", type="primary", use_container_width=True, key="paper_buy_order")
with order_cols[1]:
    sell_clicked = st.button("SELL / SHORT", type="secondary", use_container_width=True, key="paper_sell_order")

_timing = _timing_guard(paper_journal, timeframe, ist_now())
for _tw in _timing["warnings"]:
    st.warning("⏱ " + _tw)
_exposure = {"warning": "", "block": ""}
try:
    _exp_side = "BUY" if (buy_clicked or not sell_clicked) else "SELL"
    _exposure = _exposure_guard(paper_journal, selected, _exp_side)
    if _exposure["warning"]:
        st.warning("🔗 " + _exposure["warning"])
except Exception as _exp_err:
    log_app_error("exposure_guard_ui", _exp_err)

def _ref_close_fn():
    """Last candle close of the chart data; the order price must be near it (catches wrong-symbol / bad-feed prices)."""
    try:
        _v = float(data["Close"].dropna().iloc[-1])
        return _v if _v > 0 else None
    except Exception:
        return None


def _cool_ok_fn(_sym, _side):
    fn = globals().get("cooldown_check")
    return fn(_sym, _side) if callable(fn) else (True, "")


if buy_clicked or sell_clicked:
    order_side = "BUY" if buy_clicked else "SELL"
    if ewn is not None and bool(st.session_state.get("ew_on", True)):
        try:
            for _w in ewn.stretch_warnings(order_side, analysis.get("rsi"), current_display_price, analysis.get("ema20"), analysis.get("atr"),
                                          float(st.session_state.get("ew_rsi_hi", 68.0)), float(st.session_state.get("ew_rsi_lo", 32.0)), float(st.session_state.get("ew_stretch_atr", 3.0))):
                st.warning("Heads-up (the order is still allowed): " + _w)
        except Exception as _ewe:
            log_app_error("entry_warning", _ewe)
    order_plan = _call_compat(get_suggested_paper_levels, analysis, order_side, current_display_price, timeframe=timeframe)
    order_qty_int = int(order_qty)
    required_margin = float(current_display_price) * order_qty_int
    if repeat_loss_block_active:
        st.error("Paper order blocked: this setup matches a repeated historical losing pattern. Turn off the optional block only if you have reviewed the risk.")
    elif not risk_ok:
        st.error(f"Paper order blocked by risk controls: {risk_msg}")
    elif any(_h["mode"] == "BLOCK" for _h in _lesson_hits_fn(order_side)):
        _bh = [_h for _h in _lesson_hits_fn(order_side) if _h["mode"] == "BLOCK"][0]
        st.error(f"Paper order blocked by a lesson you set to BLOCK: {_bh['title']} - {_bh['evidence']}. Switch it to WARN or turn it OFF in Portfolio → Loss Autopsy & Lessons to override.")
    elif ogw is not None and not ogw.validate_order(selected, order_side, order_qty_int, current_display_price, last_price=_ref_close_fn(), band_pct=3.0, trading_enabled=bool(risk_ok))[0]:
        st.error("Paper order blocked: " + ogw.validate_order(selected, order_side, order_qty_int, current_display_price, last_price=_ref_close_fn(), band_pct=3.0, trading_enabled=bool(risk_ok))[1])
    elif not _cool_ok_fn(selected, order_side)[0]:
        st.error("Paper order blocked: " + _cool_ok_fn(selected, order_side)[1])
    elif _exposure["block"]:
        st.error("Paper order blocked: " + _exposure["block"] + " Turn 'Refuse' off in Settings → Correlated exposure to override.")
    elif _timing["block"]:
        st.error("Paper order blocked: " + _timing["block"] + " Turn the guard off in Settings → Trade timing guard if you want to override it.")
    elif _opt_active_fn(selected):
        _o_ok, _o_msg = _opt_entry_fn(selected, order_side, analysis)
        if _o_ok:
            st.success(_o_msg)
            st.rerun()
        else:
            st.error(_o_msg)
    elif required_margin > paper_balance:
        st.error(f"Insufficient virtual cash. Required margin ₹{required_margin:,.2f}; available ₹{paper_balance:,.2f}.")
    elif not (order_plan["stop_loss"] > 0 and order_plan["target1"] > 0 and order_plan["target2"] > 0 and order_plan["target3"] > 0):
        st.error("The suggested price levels are invalid. Check the current market price and ATR data.")
    else:
        entered = paper_trade_entry(current_display_price, order_qty_int, side=order_side)
        if entered:
            add_trade_to_journal(
                selected, timeframe, order_side, current_display_price, order_qty_int,
                order_plan["stop_loss"], order_plan["target1"], order_plan["target2"],
                order_plan["target3"], order_plan["trailing_stop"], analysis,
                notes=f"Manual paper {order_side} entry; virtual only",
                auto_exit=paper_auto_exit_enabled, atr=order_plan["atr"]
            )
            st.success(f"Paper {order_side} order opened: {selected} × {order_qty_int} at ₹{current_display_price:,.2f}. No real order was sent.")
            st.rerun()
        else:
            st.error("Insufficient virtual cash or paper-state write failed.")

st.markdown("**Open paper positions**")
st.caption("Auto Exit mode: stop loss, trailing stop and T1/T2/T3 are checked on every page refresh AND, if the Background exit worker is ON (Settings), every ~15 seconds on the server during NSE hours even when no page is open. The worker needs the app server to be awake and uses Yahoo prices, so it is not a broker execution service. Manual Exit mode disables automatic exits; the CLOSE control remains available for every open position. Paper simulator only.")
if open_paper.empty:
    st.info("No open paper positions. Use BUY / LONG or SELL / SHORT to open a virtual position.")
else:
    display_cols = [c for c in ["Symbol", "Side", "Timeframe", "EntryPrice", "RemainingQty", "StopLoss", "TrailingStop", "Target1", "Target2", "Target3", "T1_Hit", "T2_Hit", "T3_Hit", "LastPrice", "AutoExitEnabled"] if c in open_paper.columns]
    st.dataframe(open_paper[display_cols], use_container_width=True, hide_index=True)
    for pos_idx, pos in open_paper.iterrows():
        pos_symbol = str(pos.get("Symbol", ""))
        pos_side = str(pos.get("Side", pos.get("Signal", "BUY"))).upper()
        pos_entry = float(pos.get("EntryPrice", 0.0))
        pos_remaining = int(float(pos.get("RemainingQty", pos.get("Quantity", 0)) or 0))
        if pos_symbol == str(selected):
            default_exit_price = float(current_display_price)
            close_help = "Current selected-symbol market price will be used."
        else:
            try:
                default_exit_price = float(pos.get("LastPrice", pos_entry))
                if not np.isfinite(default_exit_price) or default_exit_price <= 0:
                    default_exit_price = pos_entry
            except Exception:
                default_exit_price = pos_entry
            close_help = "This symbol is not selected. Verify or edit the last exit price before closing."
        with st.container(border=True):
            close_cols = st.columns([2, 1, 1, 1, 1])
            with close_cols[0]:
                st.markdown(f"**{pos_symbol} — {pos_side}**")
                st.caption(f"Remaining: {pos_remaining} · Entry: ₹{pos_entry:,.2f}")
            with close_cols[1]:
                st.metric("Last Price", round(default_exit_price, 2))
            with close_cols[2]:
                st.metric("Trailing SL", round(float(pos.get("TrailingStop", pos.get("StopLoss", 0)) or 0), 2))
            with close_cols[3]:
                st.metric("Unrealized P&L", f"₹{_paper_side_pnl(pos_entry, default_exit_price, pos_remaining, pos_side):,.2f}")
            with close_cols[4]:
                exit_price_input = st.number_input(
                    "Exit Price", min_value=0.01, value=float(default_exit_price), step=0.05,
                    key=f"paper_manual_exit_price_{pos_idx}", help=close_help
                )
                if st.button("CLOSE", key=f"paper_close_position_{pos_idx}", use_container_width=True):
                    closed, close_message = close_paper_position(pos_idx, exit_price_input, "Manual Close")
                    if closed:
                        st.success(close_message)
                        st.rerun()
                    else:
                        st.error(close_message)
            try:
                if pos_symbol == str(selected):
                    _pos_tf = str(pos.get("Timeframe", ""))
                    _ph = _ec_assess(data, pos_side, entry=pos_entry)
                    _ec_render_health(_ph, pos_side, entry=pos_entry, stop=float(pos.get("TrailingStop", pos.get("StopLoss", 0)) or 0))
                    _ride = bool(st.session_state.get("tr_ride_on", False))
                    st.caption(("Trend-ride mode is ON: the trail and an EXIT reading act on this trade (Auto Exit trades only)." if _ride else
                                "Advice only - Trend-ride mode is OFF (Settings → Trend-ride exit), so nothing here closes or moves your stop.")
                               + (f" Candles shown are {timeframe}; this trade was opened on {_pos_tf}." if _pos_tf and _pos_tf != str(timeframe) else ""))
                else:
                    st.caption("Select this symbol to see its Trend Health and Exit Score.")
            except Exception as _ph_err:
                log_app_error("trend_health_position_card", _ph_err)

st.markdown("**Paper trade history**")
if paper_journal.empty:
    st.caption("No paper trades have been recorded yet.")
else:
    history_cols = [c for c in ["DateTime", "Symbol", "Side", "EntryPrice", "Quantity", "RemainingQty", "ExitPrice", "Status", "RealizedPnL", "PnL", "Result", "LossReason", "Notes"] if c in paper_journal.columns]
    st.dataframe(paper_journal[history_cols].tail(100), use_container_width=True, hide_index=True)

_ec_section("Signals")
with st.expander("Why this signal? — Explainable Signal Factors", expanded=False):
    ex1, ex2, ex3, ex4 = st.columns(4)
    ex1.metric("Bullish Score", analysis.get("bullish_score", 0))
    ex2.metric("Bearish Score", analysis.get("bearish_score", 0))
    ex3.metric("Historical Win %", f"{analysis['historical_win_rate']:.1f}%" if analysis.get("historical_win_rate") is not None else "N/A")
    ex4.metric("Historical Loss %", f"{analysis['historical_loss_rate']:.1f}%" if analysis.get("historical_loss_rate") is not None else "N/A")
    if fvw is not None:
        _fb, _fr, _fo = fvw.split(analysis.get("reasons", []))
        st.markdown("**Bullish factors** (+ = adds to the bullish score)")
        for reason in _fb:
            st.write("-", reason)
        if not _fb:
            st.caption("None.")
        st.markdown("**Bearish factors** (- = adds to the bearish score)")
        for reason in _fr:
            st.write("-", reason)
        if not _fr:
            st.caption("None.")
        if _fo:
            st.markdown("**Other notes**")
            for reason in _fo:
                st.write("-", reason)
    else:
        st.markdown("**Bullish factors**")
        for reason in analysis.get("reasons", []):
            if any(token in str(reason).lower() for token in ["bull", "macd above", "ema", "breakout", "vwap", "volume", "higher timeframe", "trend"]):
                st.write("-", reason)
    st.markdown("**Bearish / conflicting factors**")
    for reason in analysis.get("no_trade_reasons", []):
        st.write("-", reason)
    st.markdown("**Risk factors**")
    for risk_text in [analysis.get("news_message", ""), analysis.get("session_message", ""), analysis.get("market_regime", ""), "Repeat-loss warning active" if analysis.get("repeat_loss_warning") else "No repeated-loss warning"]:
        if risk_text:
            st.write("-", risk_text)
    if ewn is not None and bool(st.session_state.get("ew_on", True)) and str(analysis.get("signal_type")) in ("buy", "sell"):
        for _w in ewn.stretch_warnings(str(analysis.get("signal_type")).upper(), analysis.get("rsi"), analysis.get("close_price"), analysis.get("ema20"), analysis.get("atr"),
                                      float(st.session_state.get("ew_rsi_hi", 68.0)), float(st.session_state.get("ew_rsi_lo", 32.0)), float(st.session_state.get("ew_stretch_atr", 3.0))):
            st.write("- ⚠️", _w)
    st.caption(f"Adaptive confidence score: {analysis.get('confidence', 'N/A')} / 100. This is a ranking score, not a calibrated probability or guarantee.")

_ec_section("Market")
if news_filter_enabled:
    st.subheader("News Filter Events")
    st.caption(
        f"Provider: {news_info.get('provider', news_provider)} | "
        f"Articles: {news_info.get('article_count', 0)} | "
        f"Sentiment: {news_info.get('sentiment_bias', 'N/A')} "
        f"({news_info.get('average_sentiment') if news_info.get('average_sentiment') is not None else 'N/A'})"
    )
    if news_info.get("status") == "error":
        st.warning(news_info.get("message", "News provider unavailable. New signal entries are paused."))
    elif news_info.get("events"):
        _news_df = pd.DataFrame(news_info["events"])
        if economic_calendar_filter_enabled and economic_keywords:
            _economic_search_cols = [c for c in ["Title", "Source", "Entities", "Risk Reason"] if c in _news_df.columns]
            if _economic_search_cols:
                _economic_text = _news_df[_economic_search_cols].fillna("").astype(str).agg(" ".join, axis=1).str.casefold()
                _economic_mask = _economic_text.apply(lambda value: any(keyword in value for keyword in economic_keywords))
                _economic_matches = _news_df.loc[_economic_mask].copy()
            else:
                _economic_matches = _news_df.iloc[0:0].copy()
            st.markdown("**Economic keyword matches**")
            st.caption(f"Matched {_economic_matches.shape[0]} of {_news_df.shape[0]} fetched news items using: {', '.join(item.upper() for item in economic_keywords)}")
            if "Risk Flag" in _news_df.columns:
                # the article that actually blocks entries must never be hidden by the keyword view
                _flagged = _news_df.loc[_news_df["Risk Flag"].astype(str) != "Normal"]
                if not _flagged.empty:
                    _economic_matches = pd.concat([_economic_matches, _flagged.loc[~_flagged.index.isin(_economic_matches.index)]])
            if not _economic_matches.empty:
                _news_df = _economic_matches
            else:
                st.info("No fetched headlines matched the economic keyword list. This does not mean no scheduled event is upcoming.")
                _news_df = _news_df.iloc[0:0].copy()
        _news_columns = [c for c in ["Title", "Source", "Published (UTC)", "Sentiment", "Entities", "Risk Flag", "Risk Reason", "Article"] if c in _news_df.columns]
        if not _news_df.empty:
            st.dataframe(
                _news_df[_news_columns],
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Article": st.column_config.LinkColumn("Article", display_text="Open article")
                }
            )
        st.caption(news_info.get("message", "News events loaded."))
    else:
        st.info(news_info.get("message", "No recent relevant news."))

_ec_section("Scanner")
st.subheader("Major Stocks Scanner — NIFTY Top 30 | CMP & % Change")
st.caption("30 major NIFTY constituents scanned on 3m, 5m, 10m and 15m. Yahoo Finance is independent of the primary Angel/Yahoo candle selection.")
if st.button("Run / refresh NIFTY Top 30 scanner", key="run_scanner_with_main_data"):
    fetch_yahoo_batch.clear()
    build_nifty_top30_scanner.clear()
    try:
        with st.spinner("Scanning NIFTY Top 30 across 3m / 5m / 10m / 15m…"):
            st.session_state["nifty30_scanner_result"] = build_nifty_top30_scanner()
        st.session_state["nifty30_scanner_last_run"] = now_str()
    except Exception as scanner_error:
        st.error(f"Scanner error: {scanner_error}")
        log_app_error("nifty_top30_scanner_ui", scanner_error)
_ec_auto_scan_nifty30()
scanner_result = st.session_state.get("nifty30_scanner_result")
if isinstance(scanner_result, pd.DataFrame) and not scanner_result.empty:
    st.caption("Last scanner run: " + str(st.session_state.get("nifty30_scanner_last_run", "unknown")))
    render_nifty_scanner_result(scanner_result)
else:
    st.dataframe(blank_nifty_scanner_frame(), use_container_width=True, hide_index=True)
    st.info("The 30-stock scanner is ready. Press Run / refresh NIFTY Top 30 scanner to fetch provider data.")

_ec_section("Research Lab")
st.subheader("Backtest Analytics")
st.caption(f"Backtest input: {len(backtest_data):,} candles | {backtest_data.index.min()} to {backtest_data.index.max()} | {selected} | {timeframe}")
if backtest_trades_df.empty:
    st.warning("No completed backtest trades were generated. Check the selected data source, date/history range and candle count. At least 35 valid candles are required; the fallback also needs valid EMA/RSI/ATR values.")
else:
    method_note = "EMA trend/pullback fallback" if ("Method" in backtest_trades_df.columns and backtest_trades_df["Method"].eq("EMA trend/pullback fallback").any()) else "Composite signal engine"
    st.caption(f"Trades generated: {len(backtest_trades_df)} | Engine: {method_note}. Results are historical simulations, not guaranteed future performance.")
    if not backtest_is_comparable:
        st.info("This sample is not eligible for the dashboard's historical win-rate estimate. It is a fallback or has fewer than 30 comparable composite-engine trades.")
ba1, ba2, ba3, ba4, ba5, ba6 = st.columns(6)
with ba1:
    st.metric("Backtest Wins", wins)
with ba2:
    st.metric("Backtest Losses", losses)
with ba3:
    st.metric("Total Trades", total_trades)
with ba4:
    st.metric("Backtest Win Rate", f"{backtest_win_rate:.1f}%" if backtest_is_comparable else "N/A")
with ba5:
    st.metric("Profit Factor", stats["profit_factor"])
with ba6:
    st.metric("Max Drawdown %", max_drawdown)

bb1, bb2, bb3, bb4, bb5, bb6 = st.columns(6)
with bb1:
    st.metric("Winning Streak", stats["winning_streak"])
with bb2:
    st.metric("Losing Streak", stats["losing_streak"])
with bb3:
    st.metric("Average Win", stats["avg_win"])
with bb4:
    st.metric("Average Loss", stats["avg_loss"])
with bb5:
    st.metric("Expectancy", stats["expectancy"])
with bb6:
    st.metric("Sharpe Ratio", stats["sharpe_ratio"])
setup_cols = st.columns(2)
setup_cols[0].metric("Best Performing Setup", best_setup_label)
setup_cols[1].metric("Worst Performing Setup", worst_setup_label)

_ec_section("AI Command Center")
st.subheader("🧠 AI Backtest Trainer & Strategy Optimizer")
st.caption("Evidence-based diagnostics and chronological parameter testing. It does not rewrite your scoring formula; approved filters can only gate paper-trade eligibility.")
trainer_col1, trainer_col2 = st.columns([1, 2])
with trainer_col1:
    trainer_run = st.button("Run AI Trainer Analysis", type="primary", use_container_width=True, key="run_ai_backtest_trainer_v1")
with trainer_col2:
    active_profile = st.session_state.get("approved_ai_trainer_profile")
    if active_profile and active_profile.get("approved"):
        st.caption(f"Approved paper filter: {active_profile.get('rule')} = {active_profile.get('threshold')}")
        if st.button("Disable approved AI filter", key="disable_ai_trainer_filter_v1"):
            st.session_state.pop("approved_ai_trainer_profile", None)
            st.rerun()
    else:
        st.caption("No AI Trainer filter is active. Existing signal scoring and paper eligibility remain unchanged.")
if trainer_run:
    with st.spinner("Analysing completed backtest trades and testing candidate filters…"):
        st.session_state["ai_backtest_trainer_result"] = analyze_backtest_for_training(backtest_trades_df)
        st.session_state["ai_backtest_trainer_key"] = _backtest_cache_key
        st.session_state["ai_backtest_trainer_run_at"] = now_str()
trainer_result = st.session_state.get("ai_backtest_trainer_result")
if trainer_result and st.session_state.get("ai_backtest_trainer_key") == _backtest_cache_key:
    base_m = trainer_result.get("baseline", {})
    t1, t2, t3, t4 = st.columns(4)
    t1.metric("Trainer Sample", base_m.get("trades", 0))
    t2.metric("Baseline Win Rate", f"{base_m['win_rate']:.1f}%" if base_m.get("win_rate") is not None else "N/A")
    t3.metric("Baseline Profit Factor", base_m.get("profit_factor", "N/A"))
    t4.metric("Baseline Expectancy", base_m.get("expectancy", "N/A"))
    st.caption(trainer_result.get("message", ""))
    if trainer_result.get("alerts"):
        st.markdown("**AI improvement alerts**")
        st.dataframe(pd.DataFrame(trainer_result["alerts"]), use_container_width=True, hide_index=True)
    if not trainer_result.get("ready"):
        st.warning(trainer_result.get("message", "More completed trades are required."))
    else:
        if not trainer_result.get("candidates", pd.DataFrame()).empty:
            st.markdown("**Candidate filter comparison (train-selected; chronological holdout shown separately)**")
            st.dataframe(trainer_result["candidates"], use_container_width=True, hide_index=True)
        best = trainer_result.get("best_candidate")
        if best:
            hold = best["holdout"]
            base_hold = best["baseline_holdout"]
            st.markdown("**Recommended candidate for review**")
            st.write(f"{best['rule']} = {best['threshold']:g}")
            st.write(f"Holdout baseline: {base_hold['trades']} trades | Win rate {base_hold['win_rate']}% | Expectancy {base_hold['expectancy']} | PF {base_hold['profit_factor']}")
            st.write(f"Candidate holdout: {hold['trades']} trades | Win rate {hold['win_rate']}% | Expectancy {hold['expectancy']} | PF {hold['profit_factor']}")
            st.warning("Approval activates this filter for paper-trade eligibility only. It does not alter bullish/bearish scores, weights, backtest history, or broker orders. Re-run walk-forward and paper-test before relying on it.")
            if st.button("Approve candidate for PAPER mode only", key="approve_ai_trainer_candidate_v1", disabled=hold["trades"] < 8):
                st.session_state["approved_ai_trainer_profile"] = {"approved": True, "rule": best["rule"], "threshold": best["threshold"], "approved_at": now_str(), "symbol": selected, "timeframe": timeframe}
                st.success("Approved. The filter is now applied to paper eligibility only; existing signal scores remain unchanged.")
        else:
            st.info("No safe candidate to approve. Existing scoring remains unchanged.")
    if st.session_state.get("ai_backtest_trainer_run_at"):
        st.caption("Last trainer run: " + str(st.session_state["ai_backtest_trainer_run_at"]))
elif trainer_result:
    st.info("Backtest data changed since the previous trainer run. Run AI Trainer Analysis again for the current symbol/timeframe.")
else:
    st.info("Press Run AI Trainer Analysis. At least 30 completed trades are required before optimization candidates are generated.")

bc1, bc2, bc3, bc4 = st.columns(4)
with bc1:
    st.metric("T1 Hit Rate %", stats["t1_hit_rate"])
with bc2:
    st.metric("T2 Hit Rate %", stats["t2_hit_rate"])
with bc3:
    st.metric("T3 Hit Rate %", stats["t3_hit_rate"])
with bc4:
    st.metric("Profitability Score", stats["profitability_score"])

_ec_section("Research Lab")
st.subheader("Walk Forward Validation")
wf_ctrl1, wf_ctrl2, wf_ctrl3 = st.columns([1.35, 1.0, 1.0])
with wf_ctrl1:
    wf_manual_refresh = st.button(
        "Run / Refresh Walk Forward Now", key="walk_forward_manual_refresh_v17",
        type="primary", use_container_width=True,
        help="Run the chronological walk-forward validation immediately using the current selected symbol, timeframe and available candle history."
    )
with wf_ctrl2:
    wf_auto_refresh = st.toggle(
        "Auto Refresh Walk Forward", value=False,
        key="walk_forward_auto_refresh_enabled_v17",
        help="Re-run the walk-forward report at the selected interval. This is independent from market-data auto refresh."
    )
with wf_ctrl3:
    wf_refresh_seconds = st.selectbox(
        "Walk-forward interval", [60, 180, 300, 600, 900], index=2,
        format_func=lambda x: f"{x // 60} min",
        key="walk_forward_auto_refresh_interval_v17",
        disabled=not wf_auto_refresh
    )

wf_auto_tick = None
if wf_auto_refresh and AUTO_REFRESH_AVAILABLE:
    wf_auto_tick = st_autorefresh(
        interval=int(wf_refresh_seconds) * 1000,
        key="walk_forward_independent_auto_refresh_v17"
    )
elif wf_auto_refresh and not AUTO_REFRESH_AVAILABLE:
    st.warning("Walk-forward auto refresh needs streamlit-autorefresh. Manual Run / Refresh remains available.")

# Store the latest report in session state. Global market auto-refresh does not
# repeatedly recompute this expensive report unless its own auto-refresh is ON.
# Keyed by symbol + timeframe + data source only. Keying on the latest candles discarded the finished
# report every time market auto-refresh added a candle, which is why it kept going blank.
_wf_data_key = f"{selected}|{timeframe}|{data_source}"

_wf_cached = st.session_state.get("walk_forward_cached_result")
_wf_cached_key = st.session_state.get("walk_forward_cached_data_key")
_wf_previous_auto = bool(st.session_state.get("walk_forward_auto_was_enabled", False))
_wf_previous_tick = st.session_state.get("walk_forward_last_auto_tick")
_wf_auto_tick_changed = bool(
    wf_auto_refresh and wf_auto_tick is not None
    and (_wf_previous_tick is None or wf_auto_tick != _wf_previous_tick)
)
_wf_auto_just_enabled = bool(wf_auto_refresh and not _wf_previous_auto)
_wf_first_run_for_key = bool(_wf_cached is None or _wf_cached_key != _wf_data_key)
# Walk-forward re-runs the full signal engine over several folds, which froze the page on every
# first load / symbol / timeframe change. It now runs only on the button or when its own auto
# refresh is ON (the report and all its widgets are still shown).
_wf_should_run = bool(
    wf_manual_refresh
    or (wf_auto_refresh and (_wf_auto_tick_changed or _wf_auto_just_enabled))
)

if _wf_should_run:
    with st.spinner("Running chronological walk-forward validation…"):
        walk_forward_result = walk_forward_validation(
            backtest_data, symbol=selected, timeframe_label=timeframe,
            option_metrics=None, news_info=historical_news_context
        )
    st.session_state["walk_forward_cached_result"] = walk_forward_result
    st.session_state["walk_forward_cached_data_key"] = _wf_data_key
    st.session_state["walk_forward_last_run_at"] = now_str()
    st.session_state["walk_forward_last_auto_tick"] = wf_auto_tick
    st.session_state["walk_forward_auto_was_enabled"] = wf_auto_refresh
else:
    st.session_state["walk_forward_auto_was_enabled"] = wf_auto_refresh
    if wf_auto_tick is not None:
        st.session_state["walk_forward_last_auto_tick"] = wf_auto_tick
    if _wf_cached is not None and _wf_cached_key == _wf_data_key:
        walk_forward_result = _wf_cached
    else:
        walk_forward_result = {
            "folds": 0, "validated_folds": 0, "avg_win_rate": None, "avg_profit_factor": None,
            "avg_expectancy": None, "table": pd.DataFrame(),
            "message": f"Walk-forward has not been run for {selected} / {timeframe} yet. "
                       "Press 'Run / Refresh Walk Forward Now' (it is not run automatically because it is slow).",
        }

if st.session_state.get("walk_forward_last_run_at"):
    st.caption("Last walk-forward calculation: " + str(st.session_state["walk_forward_last_run_at"]))
if wf_auto_refresh and AUTO_REFRESH_AVAILABLE:
    st.caption(f"Walk-forward auto refresh is ON — every {wf_refresh_seconds // 60} minute(s).")
else:
    st.caption("Walk-forward auto refresh is OFF. Use Run / Refresh Walk Forward Now whenever you want to recalculate.")

if walk_forward_result.get("message"):
    st.info(walk_forward_result["message"])
wf1, wf2, wf3, wf4 = st.columns(4)
with wf1:
    st.metric("Folds", walk_forward_result["folds"])
with wf2:
    st.metric("Validated Folds", walk_forward_result.get("validated_folds", 0))
with wf3:
    st.metric("Avg Win Rate", f"{walk_forward_result['avg_win_rate']:.2f}%" if walk_forward_result.get("avg_win_rate") is not None else "N/A")
with wf4:
    st.metric("Avg Profit Factor", f"{walk_forward_result['avg_profit_factor']:.2f}" if walk_forward_result.get("avg_profit_factor") is not None else "N/A")

if walk_forward_result.get("avg_expectancy") is not None:
    st.caption(f"Average validated-fold expectancy: {walk_forward_result['avg_expectancy']:.2f} points per unit")
if not walk_forward_result["table"].empty:
    st.dataframe(walk_forward_result["table"], use_container_width=True)
else:
    st.info("Walk forward validation data unavailable.")

st.subheader("Equity Curve")
if not equity_curve_df.empty:
    eq_fig = go.Figure()
    eq_fig.add_trace(go.Scatter(x=equity_curve_df["TradeNo"], y=equity_curve_df["Equity"], mode="lines", name="Equity"))
    eq_fig.update_layout(height=320, template="plotly_dark", title="Equity Curve")
    st.plotly_chart(eq_fig, use_container_width=True)
else:
    st.info("No equity curve data available.")

st.subheader("Best / Worst Time of Day")
if best_hour is not None and worst_hour is not None:
    bt1, bt2 = st.columns(2)
    with bt1:
        st.success(f"Best Hour: {int(best_hour['Hour'])}:00 | AvgPnL: {round(best_hour['AvgPnL'], 2)}")
    with bt2:
        st.error(f"Worst Hour: {int(worst_hour['Hour'])}:00 | AvgPnL: {round(worst_hour['AvgPnL'], 2)}")
    st.dataframe(hour_perf_df, use_container_width=True)
else:
    st.info("Time of day analysis unavailable.")

st.subheader("Backtest Trade Log")
if not backtest_trades_df.empty:
    st.dataframe(backtest_trades_df, use_container_width=True)
else:
    st.info("No backtest trades found.")

journal = load_journal()
update_daily_summary()
update_weekly_summary()
update_monthly_summary()

_ec_section("Reports")
st.subheader("Journal Analytics Dashboard")
closed_journal = journal[journal["Status"] == "CLOSED"].copy() if not journal.empty else pd.DataFrame()
if not closed_journal.empty:
    sym_perf = symbol_wise_performance(journal)
    tf_perf = timeframe_wise_performance(journal)

    j1, j2 = st.columns(2)
    with j1:
        st.markdown("**Symbol-wise Performance**")
        st.dataframe(sym_perf, use_container_width=True)
    with j2:
        st.markdown("**Timeframe-wise Performance**")
        st.dataframe(tf_perf, use_container_width=True)

    st.markdown("**Closed Trade Journal**")
    st.dataframe(closed_journal, use_container_width=True)
else:
    st.info("No closed trades in journal yet.")

st.subheader("Daily / Weekly / Monthly Reports")
_daily_df, _weekly_df, _monthly_df = (safe_read_csv(DAILY_SUMMARY_FILE), safe_read_csv(WEEKLY_SUMMARY_FILE),
                                      safe_read_csv(MONTHLY_SUMMARY_FILE))
st.caption("Paper-account reports are built from CLOSED paper trades in your journal (by exit date, IST). "
           "They fill in automatically as trades close.")
if _daily_df.empty and _weekly_df.empty and _monthly_df.empty:
    st.info("No closed paper trades yet, so there is nothing to report for the paper account. "
            "Open a paper trade and close it (manually or by stop/target) to see daily, weekly and monthly results. "
            "The simulated backtest results are shown below in the meantime.")
rep1, rep2, rep3 = st.columns(3)
for _col, _title, _df_r, _fname in ((rep1, "Daily Summary", _daily_df, "daily_summary.csv"),
                                    (rep2, "Weekly Summary", _weekly_df, "weekly_summary.csv"),
                                    (rep3, "Monthly Summary", _monthly_df, "monthly_summary.csv")):
    with _col:
        st.markdown(f"**{_title}**")
        if _df_r.empty:
            st.caption("No closed paper trades in this period yet.")
        else:
            st.dataframe(_df_r, use_container_width=True, hide_index=True)
        csv_download_button(f"Download {_title} (CSV)", _df_r, _fname, f"dl_{_fname}")

with st.expander("Backtest P&L by day / week / month (simulated, not your paper account)", expanded=_daily_df.empty):
    _bt_tabs = st.tabs(["Daily", "Weekly", "Monthly"])
    for _tab, _fq in zip(_bt_tabs, ("D", "W", "M")):
        with _tab:
            _bt_rep = backtest_period_summary(backtest_trades_df, _fq)
            if _bt_rep.empty:
                st.info("No completed backtest trades for this symbol/timeframe.")
            else:
                st.dataframe(_bt_rep, use_container_width=True, hide_index=True)
            csv_download_button("Download (CSV)", _bt_rep, f"backtest_{_fq}.csv", f"dl_bt_{_fq}")

st.subheader("CSV Exports")
_exp1, _exp2, _exp3, _exp4 = st.columns(4)
with _exp1:
    csv_download_button("Trade journal (all)", journal, "trade_journal.csv", "dl_journal_all")
with _exp2:
    csv_download_button("Closed trades only", closed_journal, "closed_trades.csv", "dl_journal_closed")
with _exp3:
    csv_download_button("Backtest trade log", backtest_trades_df, "backtest_trades.csv", "dl_backtest_log")
with _exp4:
    csv_download_button("Signal audit log", safe_read_csv(SIGNAL_AUDIT_FILE), "signal_audit.csv", "dl_signal_audit")

_ec_section("Market")
st.subheader("Option Suggestion")
if option_suggestion["type"] == "CALL":
    st.success(option_suggestion["text"])
elif option_suggestion["type"] == "PUT":
    st.error(option_suggestion["text"])
else:
    st.warning(option_suggestion["text"])

_ec_section("__always__")
if auto_refresh and not AUTO_REFRESH_AVAILABLE:
    st.caption("Auto-refresh helper is not installed; use the manual browser refresh or install streamlit-autorefresh.")

# =========================================================
# EDUCATIONAL MARKET LEARNING LAB (isolated; descriptive only)
# =========================================================


# =========================================================
# EDUCATIONAL MARKET LEARNING LAB (isolated; descriptive only)
# =========================================================
# This section is intentionally read-only. It does not write to the existing
# signal engine, paper-trading state, journal, broker APIs, alerts, or orders.

def _edu_ohlcv_frame(frame):
    """Return a clean OHLCV copy without mutating the app's market dataframe."""
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return pd.DataFrame()
    out = frame.copy()
    out.columns = [str(c).strip().title() for c in out.columns]
    aliases = {"Adj Close": "Close", "Datetime": "Date", "Timestamp": "Date"}
    out = out.rename(columns=aliases)
    required = ["Open", "High", "Low", "Close"]
    if not all(c in out.columns for c in required):
        return pd.DataFrame()
    for c in required + (["Volume"] if "Volume" in out.columns else []):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out = out.dropna(subset=required)
    out = out[(out["High"] >= out[["Open", "Close", "Low"]].max(axis=1)) &
              (out["Low"] <= out[["Open", "Close", "High"]].min(axis=1))]
    return out.tail(1500)


def _edu_pivots(frame, left=3, right=3):
    """Find simple local swing points for classroom market-structure study."""
    if len(frame) < left + right + 3:
        return []
    highs = frame["High"].to_numpy(dtype=float)
    lows = frame["Low"].to_numpy(dtype=float)
    pivots = []
    for i in range(left, len(frame) - right):
        if highs[i] == max(highs[i-left:i+right+1]):
            pivots.append((i, "H", float(highs[i])))
        if lows[i] == min(lows[i-left:i+right+1]):
            pivots.append((i, "L", float(lows[i])))
    return sorted(pivots)


def _edu_structure(frame):
    pivots = _edu_pivots(frame)
    prior = {"H": None, "L": None}
    rows = []
    for idx, kind, price in pivots:
        label = "Swing High" if kind == "H" else "Swing Low"
        previous = prior[kind]
        if previous is not None:
            if kind == "H":
                label = "Higher High (HH)" if price > previous[1] else "Lower High (LH)" if price < previous[1] else "Equal High"
            else:
                label = "Higher Low (HL)" if price > previous[1] else "Lower Low (LL)" if price < previous[1] else "Equal Low"
        rows.append({"Row": idx, "Date": str(frame.index[idx]), "Type": kind, "Price": price, "Observation": label})
        prior[kind] = (idx, price)
    # Mark close-cross events against the most recent confirmed swing levels.
    # BOS/CHOCH are educational labels only; no direction/action is emitted.
    swing_highs = [(i, p) for i, k, p in pivots if k == "H"]
    swing_lows = [(i, p) for i, k, p in pivots if k == "L"]
    prior_break_direction = 0
    closes = frame["Close"].to_numpy(dtype=float)
    for i in range(1, len(frame)):
        hlevels = [(j, p) for j, p in swing_highs if j < i]
        llevels = [(j, p) for j, p in swing_lows if j < i]
        if hlevels and closes[i-1] <= hlevels[-1][1] < closes[i]:
            direction = 1
            event = "CHOCH observation" if prior_break_direction == -1 else "BOS observation"
            rows.append({"Row": i, "Date": str(frame.index[i]), "Type": "Close break", "Price": float(closes[i]), "Observation": event + " — above prior swing high"})
            prior_break_direction = direction
        elif llevels and closes[i-1] >= llevels[-1][1] > closes[i]:
            direction = -1
            event = "CHOCH observation" if prior_break_direction == 1 else "BOS observation"
            rows.append({"Row": i, "Date": str(frame.index[i]), "Type": "Close break", "Price": float(closes[i]), "Observation": event + " — below prior swing low"})
            prior_break_direction = direction
    return pd.DataFrame(rows).sort_values("Row").reset_index(drop=True) if rows else pd.DataFrame()


def _edu_volume_profile(frame, bins=30):
    if frame.empty or "Volume" not in frame.columns:
        return pd.DataFrame(), None
    lo, hi = float(frame["Low"].min()), float(frame["High"].max())
    if not np.isfinite(lo + hi) or hi <= lo:
        return pd.DataFrame(), None
    edges = np.linspace(lo, hi, bins + 1)
    typical = (frame["High"] + frame["Low"] + frame["Close"]) / 3
    vol, _ = np.histogram(typical, bins=edges, weights=frame["Volume"].fillna(0).clip(lower=0))
    centers = (edges[:-1] + edges[1:]) / 2
    result = pd.DataFrame({"Price Band Midpoint": centers, "Observed Volume": vol})
    poc = float(centers[int(np.argmax(vol))]) if len(vol) and vol.sum() > 0 else None
    return result, poc


def _edu_oi_classification(frame):
    needed = {"Change in Price", "Change in OI"}
    if not needed.issubset(frame.columns):
        return pd.DataFrame()
    out = frame.copy()
    out["Change in Price"] = pd.to_numeric(out["Change in Price"], errors="coerce")
    out["Change in OI"] = pd.to_numeric(out["Change in OI"], errors="coerce")
    def classify(r):
        p, o = r["Change in Price"], r["Change in OI"]
        if pd.isna(p) or pd.isna(o): return "Insufficient data"
        if p > 0 and o > 0: return "Long buildup pattern"
        if p < 0 and o > 0: return "Short buildup pattern"
        if p > 0 and o < 0: return "Short covering pattern"
        if p < 0 and o < 0: return "Long unwinding pattern"
        return "Mixed / unchanged"
    out["Descriptive OI Category"] = out.apply(classify, axis=1)
    return out


_ec_section("Research Lab")
with st.expander("📚 Educational Market Learning Lab — descriptive analysis only", expanded=False):
    st.caption("Read-only learning tools. Outputs are historical observations, not trade instructions, forecasts, or order controls. This section is isolated from the existing signal and paper-trading logic.")
    edu_tabs = st.tabs(["Market Structure", "Liquidity & Sweeps", "Sector / Relative Strength", "OI Patterns", "Order Blocks & FVG", "Volume Profile", "AI Trainer"])
    edu_frame = _edu_ohlcv_frame(data if "data" in globals() else pd.DataFrame())

    with edu_tabs[0]:
        st.markdown("**Swing structure: HH / HL / LH / LL, BOS and CHOCH study**")
        if edu_frame.empty:
            st.info("Valid OHLC history is not available for this symbol/timeframe.")
        else:
            structure = _edu_structure(edu_frame)
            st.dataframe(structure.tail(100), use_container_width=True, hide_index=True)
            if len(structure) >= 4:
                st.caption("BOS/CHOCH are context-dependent concepts. Review swing sequence and prior structure manually; this lab does not label directional trade signals.")
            else:
                st.info("More historical candles are needed to identify a useful swing sequence.")

    with edu_tabs[1]:
        st.markdown("**Liquidity areas and possible sweep observations**")
        if edu_frame.empty:
            st.info("Valid OHLC history is not available.")
        else:
            piv = _edu_pivots(edu_frame)
            levels = [x[2] for x in piv]
            observations = []
            for i in range(1, len(edu_frame)):
                row = edu_frame.iloc[i]
                prior_levels = [x[2] for x in piv if x[0] < i]
                if prior_levels:
                    nearby_high = max((v for v in prior_levels if v >= row["Close"]), default=None)
                    nearby_low = min((v for v in prior_levels if v <= row["Close"]), default=None)
                    if nearby_high is not None and row["High"] > nearby_high and row["Close"] < nearby_high:
                        observations.append({"Date": str(edu_frame.index[i]), "Observation": "Upper-level probe and close back below", "Reference level": nearby_high})
                    if nearby_low is not None and row["Low"] < nearby_low and row["Close"] > nearby_low:
                        observations.append({"Date": str(edu_frame.index[i]), "Observation": "Lower-level probe and close back above", "Reference level": nearby_low})
            st.dataframe(pd.DataFrame(observations).tail(100), use_container_width=True, hide_index=True)
            st.caption("A wick or level breach alone cannot establish intent, stop hunting, or a confirmed false breakout.")

    with edu_tabs[2]:
        st.markdown("**Sector comparison and relative-strength worksheet**")
        st.caption("Upload a CSV with columns: Symbol, Sector, Close. Optional: BenchmarkClose. Values are compared descriptively over the uploaded rows.")
        sector_file = st.file_uploader("Upload sector comparison CSV", type=["csv"], key="edu_sector_csv")
        if sector_file is not None:
            try:
                sf = pd.read_csv(sector_file)
                required = {"Symbol", "Sector", "Close"}
                if required.issubset(sf.columns):
                    sf["Close"] = pd.to_numeric(sf["Close"], errors="coerce")
                    if "BenchmarkClose" in sf.columns:
                        sf["BenchmarkClose"] = pd.to_numeric(sf["BenchmarkClose"], errors="coerce")
                        sf["Relative Ratio"] = sf["Close"] / sf["BenchmarkClose"].replace(0, np.nan)
                    st.dataframe(sf, use_container_width=True, hide_index=True)
                    sector_summary = sf.groupby("Sector", dropna=True).agg(Constituents=("Symbol", "count"), Mean_Close=("Close", "mean")).reset_index()
                    st.markdown("**Uploaded sector coverage**")
                    st.dataframe(sector_summary, use_container_width=True, hide_index=True)
                else:
                    st.warning("CSV must contain Symbol, Sector and Close columns.")
            except Exception as e:
                st.error(f"Could not read sector CSV: {e}")
        else:
            st.info("Upload a historical sector CSV to view sector coverage and relative-value columns. No sector ranking or trade recommendation is generated.")

    with edu_tabs[3]:
        st.markdown("**Open-interest buildup categories**")
        st.caption("Upload rows with Change in Price and Change in OI; add Symbol/Expiry/Strike columns if available.")
        oi_file = st.file_uploader("Upload option-chain OI CSV", type=["csv"], key="edu_oi_csv")
        if oi_file is not None:
            try:
                oi_raw = pd.read_csv(oi_file)
                oi_result = _edu_oi_classification(oi_raw)
                if oi_result.empty:
                    st.warning("CSV needs Change in Price and Change in OI columns.")
                else:
                    st.dataframe(oi_result, use_container_width=True, hide_index=True)
                    st.caption("These four labels are conventional descriptive interpretations; they do not establish participant intent or predict price direction.")
            except Exception as e:
                st.error(f"Could not read OI CSV: {e}")
        else:
            st.info("No OI file uploaded.")

    with edu_tabs[4]:
        st.markdown("**Order Block and Fair Value Gap (FVG) visual annotations**")
        if len(edu_frame) < 3:
            st.info("At least three valid OHLC rows are required.")
        else:
            zones = []
            for i in range(1, len(edu_frame)):
                prev, cur = edu_frame.iloc[i-1], edu_frame.iloc[i]
                if prev["Close"] < prev["Open"] and cur["Close"] > cur["Open"] and cur["Close"] > prev["High"]:
                    zones.append({"Date": str(edu_frame.index[i-1]), "Annotation": "Bullish-candle displacement context", "Zone Low": float(prev["Low"]), "Zone High": float(prev["Open"])})
                elif prev["Close"] > prev["Open"] and cur["Close"] < cur["Open"] and cur["Close"] < prev["Low"]:
                    zones.append({"Date": str(edu_frame.index[i-1]), "Annotation": "Bearish-candle displacement context", "Zone Low": float(prev["Open"]), "Zone High": float(prev["High"])})
            gaps = []
            for i in range(2, len(edu_frame)):
                a, c = edu_frame.iloc[i-2], edu_frame.iloc[i]
                if c["Low"] > a["High"]:
                    gaps.append({"Date": str(edu_frame.index[i]), "Annotation": "Upward three-candle gap", "Zone Low": float(a["High"]), "Zone High": float(c["Low"])})
                elif c["High"] < a["Low"]:
                    gaps.append({"Date": str(edu_frame.index[i]), "Annotation": "Downward three-candle gap", "Zone Low": float(c["High"]), "Zone High": float(a["Low"])})
            left, right = st.columns(2)
            with left:
                st.markdown("**Candidate candle zones**")
                st.dataframe(pd.DataFrame(zones).tail(75), use_container_width=True, hide_index=True)
            with right:
                st.markdown("**Three-candle gaps**")
                st.dataframe(pd.DataFrame(gaps).tail(75), use_container_width=True, hide_index=True)
            st.caption("These are mechanical chart annotations, not institutionally verified order blocks or actionable retest levels.")

    with edu_tabs[5]:
        st.markdown("**Volume Profile: POC / value-area approximation / HVN-LVN**")
        profile, poc = _edu_volume_profile(edu_frame)
        if profile.empty:
            st.info("Volume data is unavailable; profile cannot be calculated.")
        else:
            total_volume = float(profile["Observed Volume"].sum())
            profile["Volume Share %"] = (profile["Observed Volume"] / total_volume * 100) if total_volume else 0.0
            profile["Node"] = "Normal"
            if len(profile) >= 3:
                q75, q25 = profile["Observed Volume"].quantile([0.75, 0.25])
                profile.loc[profile["Observed Volume"] >= q75, "Node"] = "High-volume node (HVN)"
                profile.loc[profile["Observed Volume"] <= q25, "Node"] = "Low-volume node (LVN)"
            # Approximate 70% value area by expanding from the POC bin.
            if total_volume > 0:
                vol_values = profile["Observed Volume"].to_numpy(dtype=float)
                center = int(np.argmax(vol_values)); lo_i = hi_i = center; accumulated = vol_values[center]
                while accumulated < total_volume * 0.70 and (lo_i > 0 or hi_i < len(vol_values)-1):
                    left_v = vol_values[lo_i-1] if lo_i > 0 else -1
                    right_v = vol_values[hi_i+1] if hi_i < len(vol_values)-1 else -1
                    if right_v > left_v and hi_i < len(vol_values)-1:
                        hi_i += 1; accumulated += vol_values[hi_i]
                    elif lo_i > 0:
                        lo_i -= 1; accumulated += vol_values[lo_i]
                    else:
                        break
                val_approx = float(np.linspace(float(edu_frame["Low"].min()), float(edu_frame["High"].max()), 31)[lo_i])
                vah_approx = float(np.linspace(float(edu_frame["Low"].min()), float(edu_frame["High"].max()), 31)[hi_i+1])
            else:
                val_approx = vah_approx = None
            p1, p2, p3 = st.columns(3)
            p1.metric("POC (approx.)", f"{poc:,.2f}" if poc is not None else "N/A")
            p2.metric("VAL (approx.)", f"{val_approx:,.2f}" if val_approx is not None else "N/A")
            p3.metric("VAH (approx.)", f"{vah_approx:,.2f}" if vah_approx is not None else "N/A")
            st.dataframe(profile.sort_values("Price Band Midpoint"), use_container_width=True, hide_index=True)
            st.caption("POC/VAH/VAL are histogram approximations. HVN/LVN labels use relative volume quartiles; binning choices affect all values.")

    with edu_tabs[6]:
        st.markdown("**AI Trainer — unsupervised historical candle-pattern grouping**")
        st.caption("The trainer groups historical candle/volume feature shapes for learning. It does not train outcome labels, predict returns, estimate win probability, or generate trading decisions.")
        if len(edu_frame) < 40:
            st.info("At least 40 valid OHLC rows are needed for a useful demonstration.")
        else:
            try:
                from sklearn.cluster import KMeans
                from sklearn.preprocessing import StandardScaler
                feature_frame = pd.DataFrame(index=edu_frame.index)
                candle_range = (edu_frame["High"] - edu_frame["Low"]).replace(0, np.nan)
                feature_frame["Body / Range"] = (edu_frame["Close"] - edu_frame["Open"]) / candle_range
                feature_frame["Upper Wick / Range"] = (edu_frame["High"] - edu_frame[["Open", "Close"]].max(axis=1)) / candle_range
                feature_frame["Lower Wick / Range"] = (edu_frame[["Open", "Close"]].min(axis=1) - edu_frame["Low"]) / candle_range
                feature_frame["Range %"] = candle_range / edu_frame["Close"].replace(0, np.nan) * 100
                if "Volume" in edu_frame.columns:
                    vol_mean = edu_frame["Volume"].rolling(20, min_periods=5).mean()
                    feature_frame["Volume / 20-bar mean"] = edu_frame["Volume"] / vol_mean.replace(0, np.nan)
                feature_frame = feature_frame.replace([np.inf, -np.inf], np.nan).dropna()
                max_clusters = min(6, max(2, len(feature_frame) // 15))
                if max_clusters > 2:
                    cluster_count = st.slider("Pattern groups", 2, max_clusters, min(3, max_clusters), key="edu_ai_clusters")
                else:
                    # Streamlit sliders require min < max; with little history only 2 groups are possible.
                    cluster_count = 2
                    st.caption("Pattern groups: 2 (more history is needed before a larger number can be chosen).")
                if len(feature_frame) >= cluster_count * 5:
                    scaler = StandardScaler()
                    scaled = scaler.fit_transform(feature_frame)
                    model = KMeans(n_clusters=cluster_count, random_state=42, n_init=10)
                    labels = model.fit_predict(scaled)
                    result = feature_frame.copy()
                    result["Pattern Group"] = labels.astype(int)
                    st.metric("Historical rows grouped", f"{len(result):,}")
                    st.dataframe(result.tail(100), use_container_width=True)
                    st.markdown("**Group feature averages**")
                    st.dataframe(result.groupby("Pattern Group").mean(numeric_only=True).round(4), use_container_width=True)
                    st.caption("Groups are descriptive clusters, not good/bad labels. Re-running on different history or settings can change group assignments.")
                else:
                    st.info("Not enough clean feature rows for the selected number of groups.")
            except ImportError:
                st.warning("Install scikit-learn to enable the educational AI Trainer: pip install scikit-learn")
            except Exception as e:
                st.error(f"AI Trainer could not complete: {e}")


# =========================================================
# INSTITUTIONAL ANALYSIS (rendered once; these components already feed the signal score)
# =========================================================
_ec_section("Signals")
st.divider()
st.header("Institutional Analysis")
try:
    inst.render_institutional_dashboard(
        data, selected, benchmark_df, load_journal(), option_metrics=option_metrics
    )
except Exception as _inst_ui_err:
    log_app_error("institutional_dashboard", _inst_ui_err)
    st.error(f"Institutional dashboard error: {type(_inst_ui_err).__name__}: {_inst_ui_err}")


# =========================================================
# AI LAB (weakness, strengths, builder, evolution, self-learning, report, calibration,
# prediction accuracy, copilot, replay, opportunities, portfolio risk)
# =========================================================
_ec_render_dashboard_strip(selected, timeframe, analysis, data)
_ec_render_ai_lab_pages(selected, timeframe, data, analysis, backtest_trades_df)
_ec_render_extra_pages(analysis, data)
st.session_state["ec_last_run_secs"] = round(pytime.time() - _EC_RUN_T0, 1)
if _EC_DASH_PROGRESS is not None and _ec_active == "Dashboard":
    _EC_DASH_PROGRESS.caption(f"✅ Updated in {st.session_state['ec_last_run_secs']}s (network waits {st.session_state.get('_ec_wait_used', 0):.1f}s)")
# Permanent storage: schedule a background upload of the database (no-op when not configured; never blocks this run).

def _ec_bg_warmup():
    """Keep Scanner and Top Opportunities warm in the background while any other page is open, so they open already filled.
    Never blocks and never raises; skipped when the Settings switch 'Auto-load pages' is off."""
    try:
        if (bgj is None or not bool(st.session_state.get("auto_load_pages", True))
                or not bool(st.session_state.get("bg_prewarm", False)) or _ec_active in ("Scanner", "Top Opportunities")):
            return
        bgj.request("nifty30", build_nifty_top30_scanner, max_age=300, retry_after=120)
        _j = load_journal()
        bgj.request("opps", ai_lab_rank_opportunities, args=(ai_lab_get_model(_j), _al_closed_trades(_j), dict(stocks)),
                    max_age=600, retry_after=120)
        bgj.request("opps_idx", _ec_rank_indices, args=(ai_lab_get_model(_j), _al_closed_trades(_j), dict(INDEX_OPP_UNIVERSE)),
                    max_age=600, retry_after=120)
    except Exception as exc:
        log_app_error("bg_warmup", exc)


_ec_bg_warmup()

try:
    if durable_store is not None:
        durable_store.maybe_push()
except Exception as _push_err:
    log_app_error("durable_push", _push_err)
