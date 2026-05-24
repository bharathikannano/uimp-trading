"""
UIMP V7.2 — Fully Automated Live Trader (Fyers + Options)
===========================================================
Runs the V7.2 strategy on live market data and auto-trades NIFTY/BANKNIFTY options.

FEATURES:
  - Live 5min candle polling from Fyers API
  - Full V7.1 signal engine (all 4 entry types + data-driven filters)
  - Option chain integration with delta-based strike selection (~0.4-0.5 delta)
  - Automated order placement: Market entry, SL-M stop loss, Limit TP
  - Trailing stop management after TP1
  - Position monitoring and auto-close at session end
  - CSV trade log + live dashboard integration
  - Supports NIFTY 50 and BANKNIFTY options

SETUP:
  pip install fyers-apiv3 pandas numpy scipy

USAGE:
  python uimp_v7_live_trader.py                          # interactive login
  python uimp_v7_live_trader.py --token TOKEN            # headless with token
  python uimp_v7_live_trader.py --instrument BANKNIFTY   # specific instrument
  python uimp_v7_live_trader.py --paper                  # paper trading (no real orders)

IMPORTANT:
  - This places REAL orders with REAL money unless --paper is used
  - Always test with --paper first
  - Ensure your Fyers account has F&O segment enabled
  - Check your risk management settings before going live
"""

import argparse
import sys
import os
import json
import time
import math
import logging
import threading
from datetime import datetime, timedelta, date
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import numpy as np
import pandas as pd

from uimp.paths import LIVE_LOG_DIR, CONFIG_FILE, TOKEN_FILE, project_root
from uimp.common import (
    INSTRUMENTS, SESSION_TIMES, DEFAULT_PARAMS, PROFILE_ATR_MULT,
    load_config, save_config, load_token, save_token, atomic_write_json,
)
from uimp.strategy.strategy_filters import (
    evaluate_entry_filters, get_preset_params,
    get_regime_threshold, theta_exit_bars, is_gap_open, check_correlation_limit,
)

__all__ = [
    "LiveTrader",
    "OrderManager",
    "FyersMarketDataBridge",
    "GreeksEngine",
    "generate_signal",
    "compute_indicators",
    "detect_market_regime",
    "calculate_charges",
    "fetch_live_quote",
    "fetch_option_chain",
    "main",
]


# ── Optional numba JIT — 50× speedup for the SuperTrend hot loop ─────────────
# TECH_STACK_ANALYSIS §4.2 calls this out as a top-3 performance win.
# Falls back to pure Python silently if numba isn't installed.
try:
    from numba import njit
    _NUMBA_OK = True
except ImportError:
    _NUMBA_OK = False

    def njit(*a, **kw):
        """No-op decorator so the @njit annotation still works without numba."""
        if len(a) == 1 and callable(a[0]):
            return a[0]
        return lambda fn: fn

try:
    from fyers_apiv3 import fyersModel
    FYERS_AVAILABLE = True
except ImportError:
    FYERS_AVAILABLE = False
    print("WARNING: fyers-apiv3 not installed. Install with: pip install fyers-apiv3")

try:
    from fyers_apiv3.FyersWebsocket import data_ws as fyers_data_ws
    from fyers_apiv3.FyersWebsocket import order_ws as fyers_order_ws
    FYERS_WS_AVAILABLE = True
except ImportError:
    fyers_data_ws = None
    fyers_order_ws = None
    FYERS_WS_AVAILABLE = False

try:
    from scipy.stats import norm
    SCIPY_AVAILABLE = True
except ImportError:
    SCIPY_AVAILABLE = False

# V9.0: Self-Learning Engine
try:
    from uimp.strategy.learning_engine import (
        TradeMemory, LearningEngine, AdaptiveDecisionEngine,
        classify_market_condition, build_trade_record, detect_trade_mistake
    )
    LEARNING_ENGINE_AVAILABLE = True
except ImportError:
    LEARNING_ENGINE_AVAILABLE = False
    print("WARNING: uimp.strategy.learning_engine not available. Self-learning disabled.")

# ============================================================================
# CONFIGURATION
# ============================================================================

# Path constants are imported from uimp.paths (LIVE_LOG_DIR, CONFIG_FILE, TOKEN_FILE)
# Use str() when passing to APIs that expect string paths.
LOG_DIR = str(LIVE_LOG_DIR)
DEFAULT_REDIRECT_URI = "https://fyers.in/"


MCX_MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN',
              'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC']


def _mcx_contract_month(today=None, offset=0):
    """Return (yy, month_index) for the active MCX futures month."""
    from datetime import date
    today = today or date.today()
    month = today.month + (1 if today.day >= 19 else 0) + int(offset or 0)
    year = today.year
    while month > 12:
        month -= 12
        year += 1
    return year % 100, month


def _mcx_futures_symbol(base_name, offset=0):
    yy, month = _mcx_contract_month(offset=offset)
    return f"MCX:{base_name}{yy}{MCX_MONTHS[month - 1]}FUT"

def _mcx_near_month_symbol(base_name):
    """
    Build MCX futures symbol for the near-month contract.
    Fyers format: MCX:CRUDEOIL26APRFUT / MCX:CRUDEOILM26APRFUT etc.
    On/after the 19th, roll to next month because MCX expiry is around this window.
    """
    return _mcx_futures_symbol(base_name, offset=0)


def _resolve_mcx_symbol(fyers, base_name):
    """
    Try near/forward MCX futures symbols and return only a quote-validated symbol.
    """
    tried = []
    for offset in range(4):
        sym = _mcx_futures_symbol(base_name, offset=offset)
        if sym in tried:
            continue
        tried.append(sym)
        try:
            resp = fyers.quotes(data={"symbols": sym})
            if resp.get('s') == 'ok' and resp.get('d'):
                ltp = resp['d'][0].get('v', {}).get('lp', 0)
                if ltp and float(ltp) > 0:
                    return sym
        except Exception:
            pass

    try:
        logger.warning(f"Could not resolve MCX futures symbol for {base_name}; tried {', '.join(tried)}")
    except NameError:
        pass
    return None


# INSTRUMENTS, SESSION_TIMES, DEFAULT_PARAMS, PROFILE_ATR_MULT are imported
# from uimp.common at the top of this module.

# ============================================================================
# BROKERAGE & TAX CALCULATION (Indian F&O)
# ============================================================================
# All rates as of 2024-25 tax regime. Adjust if SEBI/Govt changes rates.

def calculate_charges(buy_value, sell_value, qty, exchange="NSE", is_futures=False):
    """Compatibility wrapper for the shared core charges implementation."""
    from uimp.core.charges import calculate_charges as _core_calculate_charges
    return _core_calculate_charges(buy_value, sell_value, qty, exchange, is_futures)


# ============================================================================
# PER-TRADE FEED / ACTIVITY LOG
# ============================================================================

class TradeFeedLog:
    """
    Timestamped activity feed for every trade event.
    Saves to a JSONL file per day for reference.
    """
    def __init__(self, max_age_days: int = 30):
        self.feed_path = os.path.join(LOG_DIR, f"uimp_feed_{date.today().strftime('%Y-%m-%d')}.jsonl")
        self._entries = []  # in-memory buffer for dashboard
        self._lock = threading.RLock()
        # FIX QW-18: rotate feed logs — delete files older than max_age_days.
        try:
            import glob as _glob
            cutoff = time.time() - max_age_days * 86400
            for old in _glob.glob(os.path.join(LOG_DIR, "uimp_feed_*.jsonl")):
                try:
                    if os.path.getmtime(old) < cutoff:
                        os.remove(old)
                except OSError:
                    pass
        except Exception:
            pass

    # Short key map for token-compact JSONL on disk
    # Disk format: {"t":"10:05:49","i":"BN","e":"SIG","m":"...","d":{...}}
    # In-memory format stays full names for dashboard readability
    _INST_SHORT = {
        'NIFTY': 'NF', 'BANKNIFTY': 'BN', 'SENSEX': 'SX',
        'CRUDEOILM': 'CO', 'NATGASM': 'NG', 'SYSTEM': 'SYS',
    }
    _INST_LONG = {v: k for k, v in _INST_SHORT.items()}
    _EVT_SHORT = {
        'SIGNAL': 'SIG', 'ENTRY': 'ENT', 'EXIT': 'EXT',
        'SL_PLACED': 'SLP', 'TP_PLACED': 'TPP', 'SL_HIT': 'SLH',
        'TP1_HIT': 'T1H', 'TP2_HIT': 'T2H', 'TRAIL_SL': 'TSL',
        'CHARGES': 'CHG', 'CYCLE': 'CYC', 'ERROR': 'ERR', 'INFO': 'INF',
        'BLOCKED': 'BLK', 'SCAN': 'SCN', 'CIRCUIT_BREAKER': 'CB',
        'CANDIDATE': 'CAN',
        'WS_MARKET': 'WSM', 'WS_ORDER': 'WSO', 'WS_TRADE': 'WST',
        'WS_POSITION': 'WSP',
    }

    def log(self, inst_name, event_type, message, details=None):
        """Log a feed event. Full format in memory, compact on disk."""
        with self._lock:
            # Full entry for in-memory dashboard
            entry = {
                'timestamp': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                'instrument': inst_name,
                'event': event_type,
                'message': message,
            }
            if details:
                entry['details'] = details
            self._entries.append(entry)

            # Compact entry for disk (token-optimized)
            disk_entry = {
                't': datetime.now().strftime("%H:%M:%S"),
                'i': self._INST_SHORT.get(inst_name, inst_name[:3]),
                'e': self._EVT_SHORT.get(event_type, event_type[:3]),
                'm': message,
            }
            if details:
                disk_entry['d'] = details

            try:
                with open(self.feed_path, 'a') as f:
                    f.write(json.dumps(disk_entry, separators=(',', ':'), default=str) + "\n")
            except Exception:
                pass

            # Keep in-memory buffer to last 500 entries
            if len(self._entries) > 500:
                self._entries = self._entries[-500:]

    def get_recent(self, count=100, inst_filter=None):
        """Get recent feed entries, optionally filtered by instrument."""
        with self._lock:
            entries = list(self._entries)
        if inst_filter:
            entries = [e for e in entries if e['instrument'] == inst_filter]
        return entries[-count:]

    def get_all(self):
        with self._lock:
            return list(self._entries)


# atomic_write_json is imported from uimp.common at the top of this module.

# V9.5: Load blocked regime×entry combos from WR Lab analysis
_BLOCKED_COMBOS = set()
_blocked_combos_path = str(project_root() / 'blocked_combos.json')
if os.path.exists(_blocked_combos_path):
    try:
        with open(_blocked_combos_path) as _f:
            for _combo in json.load(_f):
                _BLOCKED_COMBOS.add((_combo['regime'], _combo['entry_type']))
    except (json.JSONDecodeError, KeyError):
        pass

# ============================================================================
# LOGGING
# ============================================================================

def setup_logging():
    today = date.today().strftime("%Y-%m-%d")
    log_file = os.path.join(LOG_DIR, f"uimp_live_{today}.log")

    # ── Try structlog for machine-readable JSONL output ──────────────────────
    # structlog wraps stdlib logging; all existing logger.info/warning/error
    # calls work unchanged. Falls back gracefully if not installed.
    try:
        import structlog
        import structlog.stdlib

        logging.basicConfig(
            level=logging.INFO,
            format='%(message)s',
            handlers=[
                logging.FileHandler(log_file),
                logging.StreamHandler(sys.stdout),
            ]
        )
        structlog.configure(
            processors=[
                structlog.stdlib.add_log_level,
                structlog.stdlib.add_logger_name,
                structlog.processors.TimeStamper(fmt='iso'),
                structlog.processors.StackInfoRenderer(),
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
            wrapper_class=structlog.stdlib.BoundLogger,
            logger_factory=structlog.stdlib.LoggerFactory(),
            cache_logger_on_first_use=True,
        )
        return structlog.get_logger("UIMP_LIVE")
    except ImportError:
        pass  # structlog not installed → use stdlib

    # ── Stdlib fallback ───────────────────────────────────────────────────────
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(message)s',
        handlers=[
            logging.FileHandler(log_file),
            logging.StreamHandler(sys.stdout),
        ]
    )
    return logging.getLogger("UIMP_LIVE")

logger = setup_logging()


_OPTION_CHAIN_CACHE = {}
_OPTION_CHAIN_CACHE_TS = {}
_OPTION_CHAIN_FAIL_TS = {}
_OPTION_CHAIN_LAST_ERROR = {}


def _is_rate_limit_response(resp):
    """Best-effort FYERS rate-limit detector."""
    try:
        if isinstance(resp, dict):
            code = str(resp.get('code', '')).strip()
            msg = str(resp.get('message') or resp.get('msg') or resp.get('error') or '').lower()
            return code == '429' or 'request limit' in msg or 'rate limit' in msg
        msg = str(resp or '').lower()
        return 'request limit' in msg or 'rate limit' in msg or '429' in msg
    except Exception:
        return False


def _option_chain_cache_key(inst_name, strike_count):
    try:
        return f"{str(inst_name).upper()}:{int(strike_count or 0)}"
    except Exception:
        return f"{str(inst_name).upper()}:{strike_count}"


# ============================================================================
# FYERS AUTH (reuse existing config)
# ============================================================================
# load_config, save_config, load_token, save_token are imported from uimp.common

def _env_config():
    """Read Fyers credentials from environment variables (used by fyers_login)."""
    config = {}
    app_id = os.environ.get("FYERS_APP_ID") or os.environ.get("UIMP_FYERS_APP_ID")
    secret_key = os.environ.get("FYERS_SECRET_KEY") or os.environ.get("UIMP_FYERS_SECRET_KEY")
    redirect_uri = os.environ.get("FYERS_REDIRECT_URI") or os.environ.get("UIMP_FYERS_REDIRECT_URI")
    if app_id:
        config['app_id'] = app_id
    if secret_key:
        config['secret_key'] = secret_key
    if redirect_uri:
        config['redirect_uri'] = redirect_uri
    return config


def fyers_login(app_id=None, secret_key=None, redirect_uri=None):
    config = load_config()
    app_id = app_id or config.get('app_id')
    secret_key = secret_key or config.get('secret_key')
    redirect_uri = redirect_uri or config.get('redirect_uri', DEFAULT_REDIRECT_URI)

    if not app_id or not secret_key:
        print("\n" + "=" * 60)
        print("  FYERS FIRST-TIME SETUP")
        print("=" * 60)
        app_id = input("  App ID (e.g. XXXX-100): ").strip()
        secret_key = input("  Secret Key: ").strip()
        redirect_uri = input(f"  Redirect URI [{DEFAULT_REDIRECT_URI}]: ").strip() or DEFAULT_REDIRECT_URI
        save_config({'app_id': app_id, 'secret_key': secret_key, 'redirect_uri': redirect_uri})

    session = fyersModel.SessionModel(
        client_id=app_id, secret_key=secret_key,
        redirect_uri=redirect_uri, response_type="code",
        grant_type="authorization_code"
    )
    auth_url = session.generate_authcode()
    print(f"\n  Open this URL and login:\n  {auth_url}")
    import webbrowser
    webbrowser.open(auth_url)

    redirect_url = input("\n  Paste the FULL redirect URL after login: ").strip()
    parsed = urlparse(redirect_url)
    params = parse_qs(parsed.query)
    auth_code = params.get('auth_code', [None])[0]

    if not auth_code:
        if 's=' in redirect_url:
            auth_code = redirect_url.split('s=')[1].split('&')[0]
        elif 'code=' in redirect_url:
            auth_code = redirect_url.split('code=')[1].split('&')[0]

    if not auth_code:
        logger.error("Could not extract auth_code from URL")
        sys.exit(1)

    session.set_token(auth_code)
    response = session.generate_token()

    if response.get('s') == 'ok' or 'access_token' in response:
        token = response['access_token']
        save_token({'access_token': token, 'validated': False, 'source': 'browser_login'})
        logger.info("Fyers login successful")
        return token
    else:
        logger.error(f"Token generation failed: {response}")
        sys.exit(1)


def get_fyers_client(token=None):
    if not FYERS_AVAILABLE:
        logger.error("fyers-apiv3 not installed")
        sys.exit(1)

    if token is None:
        token = load_token()
    if token is None:
        token = fyers_login()

    config = load_config()
    app_id = config.get('app_id', '')
    fyers = fyersModel.FyersModel(client_id=app_id, token=token, is_async=False, log_path="")
    profile = fyers.get_profile()
    if profile.get('s') == 'ok' or 'data' in profile:
        name = profile.get('data', {}).get('name', 'Unknown')
        save_token({'access_token': token, 'validated': True,
                    'validated_at': datetime.now().isoformat(),
                    'profile_name': name, 'app_id': app_id})
        logger.info(f"Connected as: {name}")
        return fyers
    else:
        logger.error(f"Profile check failed: {profile}")
        logger.info("Token may be expired. Re-authenticating...")
        token = fyers_login()
        fyers = fyersModel.FyersModel(client_id=app_id, token=token, is_async=False, log_path="")
        return fyers


# ============================================================================
# MARKET DATA
# ============================================================================

def fetch_historical(fyers, symbol, days=5, resolution="5"):
    """Fetch historical candles for indicator warm-up."""
    end = datetime.now()
    start = end - timedelta(days=days)
    data = {
        "symbol": symbol,
        "resolution": resolution,
        "date_format": "1",
        "range_from": start.strftime("%Y-%m-%d"),
        "range_to": end.strftime("%Y-%m-%d"),
        "cont_flag": "1"
    }
    resp = fyers.history(data=data)
    if resp.get('s') != 'ok' or 'candles' not in resp:
        logger.error(f"Historical data fetch failed: {resp}")
        return None

    candles = resp['candles']
    df = pd.DataFrame(candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['date'] = pd.to_datetime(df['timestamp'], unit='s')
    df['date'] = df['date'] + timedelta(hours=5, minutes=30)  # UTC to IST
    df = df.drop_duplicates(subset='date').sort_values('date').reset_index(drop=True)
    return df


# ─────────────────────────────────────────────────────────────────────────────
# Dynamic lot-size resolver — pulls live contract lot size from Fyers.
#
# Why this exists: SEBI revises index lot sizes (NIFTY 25→50→75; BANKNIFTY
# 15→25→30→35). Hardcoding is fragile. This resolver queries Fyers each
# session, caches per-instrument, and falls back to the table in INSTRUMENTS
# if the API doesn't expose lot_size (older API responses).
# ─────────────────────────────────────────────────────────────────────────────
_LOT_SIZE_CACHE: dict = {}
_LOT_SIZE_CACHE_TS: dict = {}


def fetch_dynamic_lot_size(fyers, inst_name: str, ttl_seconds: int = 86400) -> int:
    """Return the live lot size for `inst_name`. Cache per instrument with a TTL
    of 1 day by default — covers session-long use without hammering the API.

    Resolution order:
      1. In-memory cache (if fresh).
      2. Fyers option-chain — extracts `lot_size` field if present.
      3. Fyers quote — some endpoints return `lot_size` in the v dict.
      4. Hardcoded INSTRUMENTS[inst]['lot_size'] (the safety floor).
    """
    inst = INSTRUMENTS.get(inst_name)
    fallback = int((inst or {}).get('lot_size', 1))
    if not inst:
        return fallback

    # 1. Cache
    now = time.time()
    cached_ts = _LOT_SIZE_CACHE_TS.get(inst_name)
    if cached_ts and (now - cached_ts) < ttl_seconds:
        return int(_LOT_SIZE_CACHE.get(inst_name, fallback))

    resolved = None

    # 2. Option chain (NSE/BSE index)
    if not inst.get('is_mcx'):
        try:
            data = {"symbol": inst['spot_symbol'], "strikecount": 1, "timestamp": ""}
            resp = fyers.optionchain(data=data) if fyers else None
            if resp and resp.get('s') == 'ok':
                chain = resp.get('data') or []
                # Some Fyers responses put lot_size on the chain rows
                for row in chain:
                    ls = row.get('lot_size') or row.get('lotSize') or row.get('marketLot')
                    if ls and int(ls) > 0:
                        resolved = int(ls); break
                # Or on the top-level options summary
                if resolved is None:
                    opts_data = resp.get('data') if isinstance(resp.get('data'), dict) else {}
                    if isinstance(opts_data, dict):
                        ls = opts_data.get('lot_size') or opts_data.get('marketLot')
                        if ls and int(ls) > 0:
                            resolved = int(ls)
        except Exception as e:
            logger.debug(f"Lot-size optionchain probe failed for {inst_name}: {e}")

    # 3. Quote (MCX futures — try the resolved near-month symbol)
    if resolved is None:
        try:
            if inst.get('is_mcx') and inst.get('mcx_base'):
                fut_sym = _mcx_near_month_symbol(inst['mcx_base'])
                q = fetch_live_quote(fyers, fut_sym) if fyers else None
                if q:
                    # Some Fyers v3 quote responses include lot_size in v dict
                    ls = q.get('lot_size') or q.get('marketLot')
                    if ls and int(ls) > 0:
                        resolved = int(ls)
        except Exception as e:
            logger.debug(f"Lot-size quote probe failed for {inst_name}: {e}")

    # 4. Final fallback — the hardcoded table
    if not resolved or resolved <= 0:
        resolved = fallback
        logger.debug(f"Lot-size for {inst_name}: using hardcoded fallback {fallback}")
    else:
        logger.info(f"Lot-size for {inst_name}: resolved {resolved} from broker (was {fallback} in table)")
        # If the broker reports a different size than our hardcoded value,
        # log it loudly — this is a SEBI revision the table needs catching up on.
        if resolved != fallback:
            logger.warning(f"⚠️  {inst_name} lot size mismatch: broker={resolved} vs table={fallback}. "
                            f"Using broker value for this session.")

    _LOT_SIZE_CACHE[inst_name] = resolved
    _LOT_SIZE_CACHE_TS[inst_name] = now
    return int(resolved)


_REALTIME_MARKET_BRIDGES = {}
_REALTIME_MARKET_LOCK = threading.RLock()
_CROSS_TF_LOCK = threading.RLock()
_CROSS_TF_REGISTRY = {}


def _safe_float(value, default=0.0):
    try:
        if value is None or value == "":
            return default
        return float(value)
    except Exception:
        return default


def _safe_int(value, default=0):
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except Exception:
        return default


def _paper_position_rows_from_states(states):
    """Build broker-like rows from the engine's open paper positions."""
    rows = []
    if not isinstance(states, dict):
        return rows
    for inst_name, state in states.items():
        if not isinstance(state, dict):
            continue
        pos = state.get('position')
        if not isinstance(pos, dict) or not pos:
            continue
        entry = _safe_float(pos.get('entry_premium'), 0)
        ltp = _safe_float(pos.get('current_premium'), entry)
        qty = _safe_int(pos.get('qty'), 0)
        unreal = _safe_float(pos.get('unrealized_pnl'), (ltp - entry) * max(qty, 0))
        rows.append({
            'mode': 'PAPER',
            'instrument': inst_name,
            'symbol': pos.get('option_symbol') or pos.get('symbol') or '',
            'side': 'BUY',
            'direction': pos.get('dir_str') or ('LONG' if pos.get('direction') == 1 else 'SHORT'),
            'entry_type': pos.get('entry_type') or '',
            'productType': 'INTRADAY',
            'netQty': qty,
            'qty': qty,
            'lots': _safe_int(pos.get('lots'), 0),
            'lot_size': _safe_int(pos.get('lot_size'), 0),
            'avgPrice': round(entry, 2),
            'ltp': round(ltp, 2),
            'unrealized_pnl': round(unreal, 2),
            'pl': round(unreal, 2),
            'capital_used': _safe_float(pos.get('capital_deployed'), entry * max(qty, 0)),
            'capital_pct': _safe_float(pos.get('capital_pct'), 0),
            'entry_time': pos.get('entry_time'),
            'entry_order_id': pos.get('entry_order_id'),
        })
    return rows


def _paper_protective_order_rows_from_states(states):
    """Build active paper SL/TP rows so paper mode mirrors broker order visibility."""
    rows = []
    if not isinstance(states, dict):
        return rows
    for inst_name, state in states.items():
        if not isinstance(state, dict):
            continue
        pos = state.get('position')
        if not isinstance(pos, dict) or not pos:
            continue
        symbol = pos.get('option_symbol') or ''
        qty = _safe_int(pos.get('qty'), 0)
        if pos.get('sl_order_id'):
            rows.append({
                'id': pos.get('sl_order_id'),
                'mode': 'PAPER',
                'instrument': inst_name,
                'symbol': symbol,
                'type': 'SL',
                'status_label': 'PAPER_ACTIVE',
                'qty': qty,
                'side': 'SELL',
                'stop_price': round(_safe_float(pos.get('current_sl'), 0), 2),
                'limit_price': 0,
            })
        if pos.get('tp1_order_id') and not pos.get('tp1_hit'):
            rows.append({
                'id': pos.get('tp1_order_id'),
                'mode': 'PAPER',
                'instrument': inst_name,
                'symbol': symbol,
                'type': 'TP1',
                'status_label': 'PAPER_ACTIVE',
                'qty': _safe_int(pos.get('tp1_qty'), qty),
                'side': 'SELL',
                'stop_price': 0,
                'limit_price': round(_safe_float(pos.get('option_tp1'), 0), 2),
            })
        if pos.get('tp2_order_id'):
            rows.append({
                'id': pos.get('tp2_order_id'),
                'mode': 'PAPER',
                'instrument': inst_name,
                'symbol': symbol,
                'type': 'TP2',
                'status_label': 'PAPER_ACTIVE',
                'qty': qty,
                'side': 'SELL',
                'stop_price': 0,
                'limit_price': round(_safe_float(pos.get('option_tp2'), 0), 2),
            })
    return rows


def _coerce_money_value(value):
    try:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        text = str(value).strip()
        if not text:
            return None
        text = (
            text.replace("₹", "")
            .replace(",", "")
            .replace("INR", "")
            .strip()
        )
        return float(text)
    except Exception:
        return None


def _extract_available_funds_for_live(funds_resp):
    """Best-effort parser for common FYERS funds response shapes."""
    if not isinstance(funds_resp, dict):
        return None, "empty response"

    containers = []
    for key in ("fund_limit", "fundLimit", "funds", "limits"):
        val = funds_resp.get(key)
        if val:
            containers.append(val)
    data = funds_resp.get("data")
    if isinstance(data, dict):
        for key in ("fund_limit", "fundLimit", "funds", "limits"):
            val = data.get(key)
            if val:
                containers.append(val)
        containers.append(data)
    elif isinstance(data, list):
        containers.append(data)

    rows = []
    for container in containers:
        if isinstance(container, list):
            rows.extend([r for r in container if isinstance(r, dict)])
        elif isinstance(container, dict):
            rows.append(container)

    money_keys = (
        "availableBalance", "available_balance", "availableMargin",
        "available_margin", "available", "cash", "clearBalance",
        "clear_balance", "withdrawableBalance", "withdrawable_balance",
        "equityAmount", "commodityAmount", "balance", "amount", "value",
        "collateral", "net",
    )

    candidates = []
    totals = []
    utilized = []
    for row in rows:
        title = str(row.get("title") or row.get("name") or row.get("label") or "").strip()
        title_l = title.lower()
        score = 0
        if any(tok in title_l for tok in ("available balance", "available margin", "clear balance", "withdrawable")):
            score += 5
        elif "available" in title_l:
            score += 4
        if "total" in title_l and "balance" in title_l:
            score += 1
        if any(tok in title_l for tok in ("utilized", "used", "blocked", "payin", "payout")):
            score -= 3

        values = []
        for key in money_keys:
            if key in row:
                parsed = _coerce_money_value(row.get(key))
                if parsed is not None:
                    values.append(parsed)
        if not values:
            for key, val in row.items():
                if str(key).lower() in ("id", "code"):
                    continue
                parsed = _coerce_money_value(val)
                if parsed is not None:
                    values.append(parsed)
        if values:
            amount = max(values)
            label = title or str(row.get("id", row.get("code", "fund row")))
            candidates.append((score, amount, label))
            if "total" in title_l and "balance" in title_l:
                totals.append(amount)
            if "utilized" in title_l or "used" in title_l:
                utilized.append(amount)

    preferred = [c for c in candidates if c[0] >= 4]
    if preferred:
        preferred.sort(key=lambda c: (c[0], c[1]), reverse=True)
        return preferred[0][1], preferred[0][2]
    if totals and utilized:
        return max(max(totals) - max(utilized), 0.0), "total balance minus utilized"
    if candidates:
        candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
        return candidates[0][1], candidates[0][2]
    for key in money_keys:
        parsed = _coerce_money_value(funds_resp.get(key))
        if parsed is not None:
            return parsed, key
    return None, "available balance not found"


def _first_present(mapping, keys, default=0.0):
    """Return the first non-empty value from a quote/tick mapping."""
    if not isinstance(mapping, dict):
        return default
    for key in keys:
        if key in mapping and mapping.get(key) not in (None, ""):
            return mapping.get(key)
    return default


def _quote_spread_pct(quote):
    if not isinstance(quote, dict):
        return 0.0
    bid = _safe_float(quote.get('bid'), 0)
    ask = _safe_float(quote.get('ask'), 0)
    ltp = _safe_float(quote.get('ltp'), 0)
    if bid > 0 and ask > 0 and ask >= bid and ltp > 0:
        return (ask - bid) / ltp * 100.0
    return 0.0


def _quote_age_seconds(quote):
    if not isinstance(quote, dict):
        return None
    raw_ts = quote.get('last_traded_time') or quote.get('ltt') or quote.get('exchange_time')
    if raw_ts:
        try:
            if isinstance(raw_ts, (int, float)) or str(raw_ts).strip().isdigit():
                ts = float(raw_ts)
                if ts > 10_000_000_000:
                    ts = ts / 1000.0
                return max(0.0, time.time() - ts)
        except Exception:
            pass
    received_ts = quote.get('_received_ts')
    if received_ts:
        try:
            return max(0.0, time.time() - float(received_ts))
        except Exception:
            pass
    return None


def _fyers_ws_access_token(fyers):
    """Return the FYERS websocket token in APPID:token format when available."""
    if fyers is None:
        return None
    header = getattr(fyers, 'header', None)
    if header:
        return header
    client_id = getattr(fyers, 'client_id', None)
    token = getattr(fyers, 'token', None)
    if client_id and token:
        return f"{client_id}:{token}"
    return token


def _is_fyers_auth_error(response) -> bool:
    """Detect FYERS responses that mean the access token is no longer usable."""
    if isinstance(response, dict):
        code = str(response.get('code', '')).strip()
        status = str(response.get('s', '')).lower()
        message = str(response.get('message') or response.get('msg') or '').lower()
        if code == '-16':
            return True
        return status == 'error' and (
            'could not authenticate' in message
            or 'invalid token' in message
            or 'token expired' in message
            or 'unauthorized' in message
        )
    text = str(response or '').lower()
    return (
        "'code': -16" in text
        or '"code": -16' in text
        or 'could not authenticate' in text
        or 'invalid token' in text
        or 'token expired' in text
    )


def _register_market_bridge(fyers, bridge):
    if fyers is None:
        return
    with _REALTIME_MARKET_LOCK:
        _REALTIME_MARKET_BRIDGES[id(fyers)] = bridge


def _unregister_market_bridge(fyers, bridge):
    if fyers is None:
        return
    with _REALTIME_MARKET_LOCK:
        if _REALTIME_MARKET_BRIDGES.get(id(fyers)) is bridge:
            _REALTIME_MARKET_BRIDGES.pop(id(fyers), None)


def _get_realtime_quote(fyers, symbol, max_age_sec=5.0):
    if fyers is None or not symbol:
        return None
    with _REALTIME_MARKET_LOCK:
        bridge = _REALTIME_MARKET_BRIDGES.get(id(fyers))
    if bridge is None:
        return None
    return bridge.get_quote(symbol, max_age_sec=max_age_sec)


class FyersMarketDataBridge:
    """Thin FYERS WebSocket quote cache used by fetch_live_quote()."""

    def __init__(self, fyers, *, enabled=True, log_dir=LOG_DIR, event_callback=None):
        self.fyers = fyers
        self.enabled = bool(enabled)
        self.log_dir = log_dir
        self.event_callback = event_callback
        self.socket = None
        self.lock = threading.RLock()
        self.symbols = set()
        self.cache = {}
        self.status = {
            'enabled': self.enabled,
            'available': FYERS_WS_AVAILABLE,
            'connected': False,
            'state': 'disabled' if not self.enabled else 'idle',
            'subscribed_symbols': [],
            'last_tick_at': None,
            'last_symbol': None,
            'last_error': None,
            'message_count': 0,
            'source': 'fyers_data_ws',
        }

    def start(self, symbols=None):
        if not self.enabled:
            self.status['state'] = 'disabled'
            return False
        if not FYERS_WS_AVAILABLE or fyers_data_ws is None:
            self.status.update({'available': False, 'state': 'unavailable',
                                'last_error': 'fyers-apiv3 websocket module not installed'})
            return False
        access_token = _fyers_ws_access_token(self.fyers)
        if not access_token:
            self.status.update({'state': 'missing_token', 'last_error': 'Missing FYERS websocket token'})
            return False

        self.subscribe(symbols or [])
        if self.socket is not None:
            return True

        def _on_message(message):
            self._on_message(message)

        def _on_error(message):
            self._on_error(message)

        def _on_connect():
            self._on_connect()

        def _on_close(message=None):
            self._on_close(message)

        try:
            self.socket = fyers_data_ws.FyersDataSocket(
                access_token=access_token,
                write_to_file=True,
                log_path=self.log_dir,
                litemode=True,
                reconnect=True,
                reconnect_retry=5,
                on_message=_on_message,
                on_error=_on_error,
                on_connect=_on_connect,
                on_close=_on_close,
            )
            _register_market_bridge(self.fyers, self)
            self.status['state'] = 'connecting'
            self.socket.connect()
            return True
        except Exception as exc:
            self.status.update({'connected': False, 'state': 'error', 'last_error': str(exc)})
            logger.warning(f"Market WebSocket start failed: {exc}")
            self._emit('SYSTEM', 'WS_MARKET', f"Market WebSocket failed: {exc}")
            return False

    def stop(self):
        _unregister_market_bridge(self.fyers, self)
        sock = self.socket
        self.socket = None
        if sock is not None:
            try:
                sock.close_connection()
            except Exception as exc:
                logger.debug(f"Market WebSocket close note: {exc}")
        self.status.update({'connected': False, 'state': 'stopped'})

    def subscribe(self, symbols):
        clean = []
        for sym in symbols or []:
            if sym and isinstance(sym, str):
                clean.append(sym)
        if not clean:
            return
        with self.lock:
            new_symbols = [s for s in clean if s not in self.symbols]
            self.symbols.update(clean)
            self.status['subscribed_symbols'] = sorted(self.symbols)
        if new_symbols:
            self._subscribe_now(new_symbols)

    def get_quote(self, symbol, max_age_sec=5.0):
        if not symbol:
            return None
        with self.lock:
            row = self.cache.get(symbol)
            if not row:
                return None
            age = time.time() - float(row.get('_received_ts', 0) or 0)
            if age > float(max_age_sec):
                return None
            q = dict(row)
        q['_age_sec'] = round(age, 3)
        return q

    def snapshot(self):
        with self.lock:
            status = dict(self.status)
            status['subscribed_symbols'] = sorted(self.symbols)
            status['cached_symbols'] = len(self.cache)
            return status

    def _subscribe_now(self, symbols):
        if not symbols or self.socket is None:
            return
        try:
            connected = bool(self.socket.is_connected())
        except Exception:
            connected = False
        if not connected:
            return
        try:
            self.socket.subscribe(symbols=symbols, data_type="SymbolUpdate", channel=11)
            self.status['state'] = 'connected'
            self.status['connected'] = True
            shown = ', '.join(symbols[:6])
            suffix = "..." if len(symbols) > 6 else ""
            self._emit('SYSTEM', 'WS_MARKET', f"Subscribed live market data: {shown}{suffix}")
        except Exception as exc:
            self.status.update({'last_error': str(exc), 'state': 'subscribe_error'})
            logger.warning(f"Market WebSocket subscribe failed: {exc}")

    def _on_connect(self):
        self.status.update({'connected': True, 'state': 'connected', 'last_error': None})
        self._emit('SYSTEM', 'WS_MARKET', 'Market WebSocket connected')
        with self.lock:
            symbols = sorted(self.symbols)
        self._subscribe_now(symbols)

    def _on_close(self, message=None):
        self.status.update({'connected': False, 'state': 'closed'})
        self._emit('SYSTEM', 'WS_MARKET', 'Market WebSocket closed')

    def _on_error(self, message):
        msg = str(message)
        invalid_symbols = []
        if isinstance(message, dict):
            raw_invalid = message.get('invalid_symbols') or message.get('invalidSymbols') or []
            if isinstance(raw_invalid, str):
                invalid_symbols = [raw_invalid]
            elif isinstance(raw_invalid, list):
                invalid_symbols = [str(s) for s in raw_invalid if s]
        if invalid_symbols:
            with self.lock:
                for symbol in invalid_symbols:
                    self.symbols.discard(symbol)
                    self.cache.pop(symbol, None)
                self.status['subscribed_symbols'] = sorted(self.symbols)
                self.status['invalid_symbols'] = invalid_symbols[-10:]
            msg = f"{msg} | removed invalid symbols: {', '.join(invalid_symbols[:5])}"
        self.status.update({'connected': False, 'state': 'error', 'last_error': msg})
        logger.warning(f"Market WebSocket error: {msg}")
        self._emit('SYSTEM', 'WS_MARKET', f"Market WebSocket error: {msg[:160]}")

    def _on_message(self, message):
        rows = message if isinstance(message, list) else [message]
        now_ts = time.time()
        now_iso = datetime.now().isoformat()
        for row in rows:
            if not isinstance(row, dict):
                continue
            symbol = row.get('symbol') or row.get('ex_symbol') or row.get('n')
            if not symbol:
                continue
            quote = {
                'ltp': _safe_float(row.get('ltp') or row.get('lp') or row.get('last_traded_price')),
                'bid': _safe_float(_first_present(row, (
                    'bid', 'bid_price', 'best_bid_price', 'bp', 'bidPrice',
                    'best_bid', 'bPrice'))),
                'ask': _safe_float(_first_present(row, (
                    'ask', 'ask_price', 'best_ask_price', 'ap', 'askPrice',
                    'best_ask', 'aPrice'))),
                'open': _safe_float(row.get('open_price') or row.get('open')),
                'high': _safe_float(row.get('high_price') or row.get('high')),
                'low': _safe_float(row.get('low_price') or row.get('low')),
                'volume': _safe_int(row.get('vol_traded_today') or row.get('volume')),
                'change_pct': _safe_float(row.get('chp') if row.get('chp') is not None else row.get('ch')),
                'last_traded_time': _first_present(row, ('last_traded_time', 'ltt', 'tt')),
                '_source': 'websocket',
                '_received_ts': now_ts,
                '_received_at': now_iso,
            }
            quote['spread_pct'] = round(_quote_spread_pct(quote), 4)
            with self.lock:
                self.cache[symbol] = quote
                self.status['message_count'] = int(self.status.get('message_count', 0) or 0) + 1
                self.status['last_tick_at'] = now_iso
                self.status['last_symbol'] = symbol

    def _emit(self, inst, event, message, details=None):
        if not self.event_callback:
            return
        try:
            self.event_callback(inst, event, message, details)
        except Exception:
            pass


def fetch_live_quote(fyers, symbol, max_ws_age_sec=5.0):
    """Fetch current LTP for a symbol, preferring fresh FYERS WebSocket ticks."""
    ws_quote = _get_realtime_quote(fyers, symbol, max_age_sec=max_ws_age_sec)
    if ws_quote:
        return ws_quote
    if fyers is None or not symbol:
        return None
    data = {"symbols": symbol}
    try:
        resp = fyers.quotes(data=data)
        if resp.get('s') == 'ok' and resp.get('d'):
            quote = resp['d'][0]['v']
            out = {
                'ltp': quote.get('lp', 0),
                'bid': _safe_float(_first_present(quote, (
                    'bid', 'bid_price', 'best_bid_price', 'bp', 'bidPrice',
                    'best_bid', 'bPrice'))),
                'ask': _safe_float(_first_present(quote, (
                    'ask', 'ask_price', 'best_ask_price', 'ap', 'askPrice',
                    'best_ask', 'aPrice'))),
                'open': quote.get('open_price', 0),
                'high': quote.get('high_price', 0),
                'low': quote.get('low_price', 0),
                'volume': quote.get('volume', 0),
                'change_pct': quote.get('ch', 0),
                'last_traded_time': _first_present(quote, ('last_traded_time', 'ltt', 'tt')),
                '_source': 'rest',
                '_received_ts': time.time(),
                '_received_at': datetime.now().isoformat(),
            }
            out['spread_pct'] = round(_quote_spread_pct(out), 4)
            out['quote_age_s'] = _quote_age_seconds(out)
            return out
    except Exception as exc:
        logger.debug(f"Quote fetch error for {symbol}: {exc}")
    return None


# ============================================================================
# OPEN INTEREST ANALYSIS
# ============================================================================

def fetch_option_chain(fyers, inst_name, strike_count=15, ttl_sec=None,
                       error_cooldown_sec=None, force=False):
    """
    Fetch option chain OI data from Fyers API.
    Returns structured OI data for analysis.
    """
    inst = INSTRUMENTS.get(inst_name)
    if not inst or inst.get('is_mcx'):
        return None  # OI analysis only for NSE/BSE index options

    spot_sym = inst['spot_symbol']
    cache_key = _option_chain_cache_key(inst_name, strike_count)
    now_ts = time.time()
    try:
        ttl = float(ttl_sec if ttl_sec is not None
                    else DEFAULT_PARAMS.get('option_chain_cache_ttl_sec', 180) or 180)
    except Exception:
        ttl = 180.0
    try:
        cooldown = float(error_cooldown_sec if error_cooldown_sec is not None
                         else DEFAULT_PARAMS.get('option_chain_error_cooldown_sec', 300) or 300)
    except Exception:
        cooldown = 300.0

    cached = _OPTION_CHAIN_CACHE.get(cache_key)
    cached_ts = float(_OPTION_CHAIN_CACHE_TS.get(cache_key, 0) or 0)
    if cached and not force and now_ts - cached_ts <= max(15.0, ttl):
        out = dict(cached)
        out['cache_hit'] = True
        out['cache_age_sec'] = round(now_ts - cached_ts, 1)
        return out

    fail_ts = float(_OPTION_CHAIN_FAIL_TS.get(cache_key, 0) or 0)
    if not force and fail_ts and now_ts - fail_ts <= max(30.0, cooldown):
        if cached:
            out = dict(cached)
            out['cache_hit'] = True
            out['stale'] = True
            out['cache_age_sec'] = round(now_ts - cached_ts, 1)
            out['last_error'] = _OPTION_CHAIN_LAST_ERROR.get(cache_key)
            return out
        return None

    try:
        data = {
            "symbol": spot_sym,
            "strikecount": strike_count,
            "timestamp": ""
        }
        resp = fyers.optionchain(data=data)
        if resp.get('s') != 'ok' or 'data' not in resp:
            err = resp.get('message', 'unknown')
            _OPTION_CHAIN_FAIL_TS[cache_key] = now_ts
            _OPTION_CHAIN_LAST_ERROR[cache_key] = err
            if _is_rate_limit_response(resp):
                logger.warning(
                    f"Option chain fetch rate-limited for {inst_name}; "
                    f"cooling down {int(cooldown)}s")
            else:
                logger.warning(f"Option chain fetch failed for {inst_name}: {err}")
            if cached:
                out = dict(cached)
                out['cache_hit'] = True
                out['stale'] = True
                out['cache_age_sec'] = round(now_ts - cached_ts, 1)
                out['last_error'] = err
                return out
            return None

        chain_data = resp.get('data') or []
        if isinstance(chain_data, dict):
            chain = (
                chain_data.get('optionsChain')
                or chain_data.get('optionChain')
                or chain_data.get('chain')
                or []
            )
        else:
            chain = chain_data

        if not isinstance(chain, list):
            logger.warning(f"Option chain data had unexpected shape for {inst_name}: {type(chain).__name__}")
            return None

        def _row_option_type(row):
            raw = str(
                row.get('option_type')
                or row.get('optionType')
                or row.get('opt_type')
                or row.get('type')
                or ''
            ).upper()
            if raw in ('CE', 'CALL', 'CALLS'):
                return 'CE'
            if raw in ('PE', 'PUT', 'PUTS'):
                return 'PE'
            symbol = str(row.get('symbol') or row.get('tradingsymbol') or '').upper()
            if symbol.endswith('CE'):
                return 'CE'
            if symbol.endswith('PE'):
                return 'PE'
            return ''

        calls = [x for x in chain if isinstance(x, dict) and _row_option_type(x) == 'CE']
        puts = [x for x in chain if isinstance(x, dict) and _row_option_type(x) == 'PE']

        out = {
            'calls': sorted(calls, key=lambda x: x.get('strike_price', 0)),
            'puts': sorted(puts, key=lambda x: x.get('strike_price', 0)),
            'raw': chain,
            'timestamp': datetime.now().isoformat(),
            'cache_hit': False,
            'stale': False,
        }
        _OPTION_CHAIN_CACHE[cache_key] = out
        _OPTION_CHAIN_CACHE_TS[cache_key] = now_ts
        _OPTION_CHAIN_FAIL_TS.pop(cache_key, None)
        _OPTION_CHAIN_LAST_ERROR.pop(cache_key, None)
        return dict(out)
    except Exception as e:
        _OPTION_CHAIN_FAIL_TS[cache_key] = now_ts
        _OPTION_CHAIN_LAST_ERROR[cache_key] = str(e)
        logger.error(f"Option chain error for {inst_name}: {e}")
        if cached:
            out = dict(cached)
            out['cache_hit'] = True
            out['stale'] = True
            out['cache_age_sec'] = round(now_ts - cached_ts, 1)
            out['last_error'] = str(e)
            return out
        return None


def analyze_oi(chain_data, spot_price):
    """
    Comprehensive OI analysis from option chain data.
    Returns dict with PCR, buildup signals, max pain, OI support/resistance.
    """
    if not chain_data or not chain_data.get('calls') or not chain_data.get('puts'):
        return None

    calls = chain_data['calls']
    puts = chain_data['puts']

    # 1. PCR (Put-Call Ratio) based on OI
    total_call_oi = sum(c.get('open_interest', 0) for c in calls)
    total_put_oi = sum(p.get('open_interest', 0) for p in puts)
    if total_call_oi <= 0 or total_put_oi <= 0:
        all_strikes = sorted(set(
            [c.get('strike_price', 0) for c in calls] +
            [p.get('strike_price', 0) for p in puts]
        ))
        put_wall = max(puts, key=lambda x: x.get('open_interest', 0)).get('strike_price', 0) if puts else 0
        call_wall = max(calls, key=lambda x: x.get('open_interest', 0)).get('strike_price', 0) if calls else 0
        return {
            'oi_valid': False,
            'invalid_reason': 'missing_open_interest',
            'pcr': 0.0,
            'pcr_signal': 'INVALID',
            'pcr_strength': 0.0,
            'total_call_oi': total_call_oi,
            'total_put_oi': total_put_oi,
            'buildup_signals': [],
            'max_pain': spot_price if spot_price else (all_strikes[0] if all_strikes else 0),
            'oi_support': put_wall,
            'oi_support_oi': 0,
            'oi_support_2': 0,
            'oi_resistance': call_wall,
            'oi_resistance_oi': 0,
            'oi_resistance_2': 0,
            'oi_confluence': 0,
            'oi_bias': 'INVALID',
            'oi_velocity': 0.0,
            'put_wall': put_wall,
            'call_wall': call_wall,
            'oi_range': [put_wall, call_wall],
            'smart_money_strikes': [],
            'oi_trend': 'INVALID',
            'directional_oi_score': 0.0,
            'near_put_wall': False,
            'near_call_wall': False,
            'spot_price': spot_price,
            'timestamp': datetime.now().isoformat(),
        }
    pcr = total_put_oi / max(total_call_oi, 1)

    # PCR trend interpretation
    if pcr > 1.3:
        pcr_signal = "BULLISH"       # High put writing = bullish
        pcr_strength = min((pcr - 1.0) / 0.5, 1.0)
    elif pcr < 0.7:
        pcr_signal = "BEARISH"       # Low PCR = bearish
        pcr_strength = min((1.0 - pcr) / 0.5, 1.0)
    else:
        pcr_signal = "NEUTRAL"
        pcr_strength = 0.0

    # 2. OI Buildup / Unwinding Detection
    buildup_signals = []
    for strike_data in chain_data['raw']:
        oi = strike_data.get('open_interest', 0)
        chg_oi = strike_data.get('change_in_oi', 0)
        opt_type = strike_data.get('option_type', '')
        strike = strike_data.get('strike_price', 0)

        if oi <= 0:
            continue

        oi_chg_pct = (chg_oi / oi * 100) if oi > 0 else 0

        # Significant OI change (>10% change)
        if abs(oi_chg_pct) > 10:
            if chg_oi > 0:
                signal_type = "LONG_BUILDUP" if opt_type == 'CE' else "SHORT_BUILDUP"
            else:
                signal_type = "LONG_UNWINDING" if opt_type == 'CE' else "SHORT_COVERING"

            buildup_signals.append({
                'strike': strike,
                'type': opt_type,
                'signal': signal_type,
                'oi': oi,
                'change_oi': chg_oi,
                'change_pct': oi_chg_pct,
            })

    # 3. Max Pain Calculation
    all_strikes = sorted(set(
        [c.get('strike_price', 0) for c in calls] +
        [p.get('strike_price', 0) for p in puts]
    ))

    call_oi_map = {c.get('strike_price', 0): c.get('open_interest', 0) for c in calls}
    put_oi_map = {p.get('strike_price', 0): p.get('open_interest', 0) for p in puts}

    max_pain_strike = spot_price
    try:
        strikes = np.array([s for s in all_strikes if s > 0], dtype=float)
        if len(strikes) > 0:
            call_oi = np.array([call_oi_map.get(float(s), call_oi_map.get(int(s), 0)) for s in strikes], dtype=float)
            put_oi = np.array([put_oi_map.get(float(s), put_oi_map.get(int(s), 0)) for s in strikes], dtype=float)
            settlements = strikes[:, None]
            call_pain = np.maximum(0, settlements - strikes[None, :]) @ call_oi
            put_pain = np.maximum(0, strikes[None, :] - settlements) @ put_oi
            total_pain = call_pain + put_pain
            max_pain_strike = float(strikes[int(np.argmin(total_pain))])
    except Exception:
        min_pain = float('inf')
        for settlement in all_strikes:
            if settlement <= 0:
                continue
            total_pain = 0
            for strike, oi in call_oi_map.items():
                if settlement > strike:
                    total_pain += (settlement - strike) * oi
            for strike, oi in put_oi_map.items():
                if settlement < strike:
                    total_pain += (strike - settlement) * oi
            if total_pain < min_pain:
                min_pain = total_pain
                max_pain_strike = settlement

    # 4. OI-based Support/Resistance
    put_sorted = sorted(puts, key=lambda x: x.get('open_interest', 0), reverse=True)
    call_sorted = sorted(calls, key=lambda x: x.get('open_interest', 0), reverse=True)

    oi_support = put_sorted[0].get('strike_price', 0) if put_sorted else 0
    oi_support_oi = put_sorted[0].get('open_interest', 0) if put_sorted else 0
    oi_resistance = call_sorted[0].get('strike_price', 0) if call_sorted else 0
    oi_resistance_oi = call_sorted[0].get('open_interest', 0) if call_sorted else 0

    oi_support_2 = put_sorted[1].get('strike_price', 0) if len(put_sorted) > 1 else 0
    oi_resistance_2 = call_sorted[1].get('strike_price', 0) if len(call_sorted) > 1 else 0

    # 5. OI Velocity — rate of OI change (fast buildup vs slow)
    total_chg_call_oi = sum(abs(c.get('change_in_oi', 0)) for c in calls)
    total_chg_put_oi = sum(abs(p.get('change_in_oi', 0)) for p in puts)
    total_oi = total_call_oi + total_put_oi
    total_chg_oi = total_chg_call_oi + total_chg_put_oi
    oi_velocity = (total_chg_oi / max(total_oi, 1)) * 100  # % change rate

    # 6. Put Wall / Call Wall (highest OI strikes)
    put_wall = put_sorted[0].get('strike_price', 0) if put_sorted else 0
    call_wall = call_sorted[0].get('strike_price', 0) if call_sorted else 0
    oi_range = [put_wall, call_wall]  # Expected trading range

    # 7. Smart Money Strikes — OI change > 2x average (institutional activity)
    avg_oi_change = np.mean([abs(s.get('change_in_oi', 0)) for s in chain_data['raw'] if s.get('open_interest', 0) > 0]) if chain_data['raw'] else 0
    smart_money_strikes = []
    for strike_data in chain_data['raw']:
        chg = abs(strike_data.get('change_in_oi', 0))
        if avg_oi_change > 0 and chg > avg_oi_change * 2:
            smart_money_strikes.append({
                'strike': strike_data.get('strike_price', 0),
                'type': strike_data.get('option_type', ''),
                'change_oi': strike_data.get('change_in_oi', 0),
                'oi': strike_data.get('open_interest', 0),
            })

    # 8. OI Trend — total OI building or unwinding
    net_oi_change = sum(s.get('change_in_oi', 0) for s in chain_data['raw'])
    oi_trend = "BUILDING" if net_oi_change > 0 else "UNWINDING"

    # 9. Directional OI Score (-5 to +5)
    directional_oi_score = 0.0

    # PCR contribution: high PCR = bullish (put writing), low PCR = bearish
    if pcr > 1.3:
        directional_oi_score += min((pcr - 1.0) / 0.3, 2.0)   # Up to +2
    elif pcr < 0.7:
        directional_oi_score -= min((1.0 - pcr) / 0.3, 2.0)   # Up to -2

    # Buildup signals contribution
    put_writing_count = sum(1 for b in buildup_signals if b['signal'] == 'SHORT_BUILDUP')
    call_writing_count = sum(1 for b in buildup_signals if b['signal'] == 'LONG_BUILDUP')
    short_covering_count = sum(1 for b in buildup_signals if b['signal'] == 'SHORT_COVERING')
    long_unwinding_count = sum(1 for b in buildup_signals if b['signal'] == 'LONG_UNWINDING')

    # Put writing (bullish) vs call writing (bearish)
    if put_writing_count > call_writing_count + 2:
        directional_oi_score += 1.0   # Bullish: puts being written
    elif call_writing_count > put_writing_count + 2:
        directional_oi_score -= 1.0   # Bearish: calls being written

    # Short covering (bullish) vs long unwinding (bearish)
    if short_covering_count > long_unwinding_count + 1:
        directional_oi_score += 1.0   # Bullish: shorts covering
    elif long_unwinding_count > short_covering_count + 1:
        directional_oi_score -= 1.0   # Bearish: longs unwinding

    # Max pain magnet direction
    if spot_price > 0 and max_pain_strike > 0:
        pain_dist_pct = (max_pain_strike - spot_price) / spot_price * 100
        if pain_dist_pct > 0.5:
            directional_oi_score += 0.5   # Price likely to move up toward max pain
        elif pain_dist_pct < -0.5:
            directional_oi_score -= 0.5   # Price likely to move down toward max pain

    directional_oi_score = max(-5.0, min(5.0, round(directional_oi_score, 1)))

    # 10. OI Confluence Score (for trading signal integration)
    oi_confluence = 0
    oi_bias = "NEUTRAL"

    # PCR contribution (0-2 points)
    if pcr_signal == "BULLISH":
        oi_confluence += int(pcr_strength * 2)
        oi_bias = "BULLISH"
    elif pcr_signal == "BEARISH":
        oi_confluence += int(pcr_strength * 2)
        oi_bias = "BEARISH"

    # Max pain magnet (0-1 point)
    if spot_price > 0 and max_pain_strike > 0:
        pain_dist_pct = abs(spot_price - max_pain_strike) / spot_price * 100
        if pain_dist_pct > 1.0:
            oi_confluence += 1
            if spot_price > max_pain_strike:
                if oi_bias == "BEARISH":
                    oi_confluence += 1
            else:
                if oi_bias == "BULLISH":
                    oi_confluence += 1

    # OI S/R proximity (0-1 point)
    if spot_price > 0:
        near_support = abs(spot_price - oi_support) / spot_price * 100 < 1.5 if oi_support > 0 else False
        near_resistance = abs(spot_price - oi_resistance) / spot_price * 100 < 1.5 if oi_resistance > 0 else False
        if near_support or near_resistance:
            oi_confluence += 1

    # Determine near_put_wall / near_call_wall for signal integration
    near_put_wall = False
    near_call_wall = False
    if spot_price > 0:
        if put_wall > 0:
            near_put_wall = abs(spot_price - put_wall) / spot_price * 100 < 1.0
        if call_wall > 0:
            near_call_wall = abs(spot_price - call_wall) / spot_price * 100 < 1.0

    return {
        'oi_valid': True,
        'pcr': round(pcr, 3),
        'pcr_signal': pcr_signal,
        'apex_pcr_bias': (
            'BULLISH' if pcr < 0.8 else
            'BEARISH' if pcr > 1.2 else
            'NEUTRAL'
        ),
        'pcr_strength': round(pcr_strength, 2),
        'total_call_oi': total_call_oi,
        'total_put_oi': total_put_oi,
        'buildup_signals': buildup_signals[:10],
        'max_pain': max_pain_strike,
        'oi_support': oi_support,
        'oi_support_oi': oi_support_oi,
        'oi_support_2': oi_support_2,
        'oi_resistance': oi_resistance,
        'oi_resistance_oi': oi_resistance_oi,
        'oi_resistance_2': oi_resistance_2,
        'oi_confluence': oi_confluence,
        'oi_bias': oi_bias,
        # --- NEW enhanced OI fields ---
        'oi_velocity': round(oi_velocity, 2),
        'put_wall': put_wall,
        'call_wall': call_wall,
        'oi_range': oi_range,
        'smart_money_strikes': smart_money_strikes[:5],
        'oi_trend': oi_trend,
        'directional_oi_score': directional_oi_score,
        'near_put_wall': near_put_wall,
        'near_call_wall': near_call_wall,
        'spot_price': spot_price,
        'timestamp': datetime.now().isoformat(),
    }


def _evaluate_reversal_guard(pos, row, oi_data, params, spot_now=None):
    """Return a reversal-exit decision when the open trade is now contradicted."""
    if not params.get('reversal_guard_enabled', True):
        return None

    def _b(value):
        try:
            if pd.isna(value):
                return False
        except Exception:
            pass
        return bool(value)

    def _f(value, default=0.0):
        try:
            if value is None or value == "":
                return default
            value = float(value)
            if math.isnan(value):
                return default
            return value
        except Exception:
            return default

    def _g(name, default=0.0):
        try:
            return row.get(name, default)
        except Exception:
            return default

    direction = int(pos.get('direction', 0) or 0)
    if direction not in (1, -1):
        return None
    bars_held = int(pos.get('bars_held', 0) or 0)
    min_bars = int(params.get('reversal_guard_min_bars', 1) or 1)
    if bars_held < min_bars:
        return None

    close = _f(_g('close'), _f(spot_now))
    live_spot = _f(spot_now, close)
    vwap = _f(_g('vwap'), 0.0)
    ema21 = _f(_g('ema21'), 0.0)
    di_plus = _f(_g('di_plus'), 0.0)
    di_minus = _f(_g('di_minus'), 0.0)

    st_bull = _b(_g('st_bull', False))
    st_bear = _b(_g('st_bear', False))
    htf_bull = (
        _b(_g('htf_gate_bull', False))
        or _b(_g('htf_ema_bull', False))
        or _b(_g('htf_price_bull', False))
    )
    htf_bear = (
        _b(_g('htf_gate_bear', False))
        or _b(_g('htf_ema_bear', False))
        or _b(_g('htf_price_bear', False))
    )

    oi_data = oi_data if isinstance(oi_data, dict) and oi_data.get('oi_valid', True) is not False else {}
    oi_score = _f(oi_data.get('directional_oi_score', pos.get('oi_directional_score', 0)), 0.0)
    oi_bias = str(oi_data.get('oi_bias', '') or '').upper()
    pcr_signal = str(oi_data.get('pcr_signal', '') or '').upper()
    pcr = _f(oi_data.get('pcr'), 0.0)
    oi_threshold = abs(_f(params.get('reversal_guard_oi_score', 1.5), 1.5))

    confirmations = []
    if direction == 1:
        opposite_label = "bearish"
        if st_bear:
            confirmations.append("SuperTrend bearish")
        if htf_bear and not htf_bull:
            confirmations.append("HTF bearish")
        if vwap > 0 and live_spot < vwap:
            confirmations.append("spot below VWAP")
        if ema21 > 0 and live_spot < ema21:
            confirmations.append("spot below EMA21")
        if di_minus > di_plus and di_minus > 0:
            confirmations.append("DI bearish")
        oi_against = (
            oi_score <= -oi_threshold
            or oi_bias == "BEARISH"
            or pcr_signal == "BEARISH"
            or (pcr > 0 and pcr <= 0.75)
        )
        if oi_against:
            confirmations.append(f"OI/PCR bearish ({oi_score:+.1f})")
        price_confirm = st_bear or (htf_bear and not htf_bull) or (vwap > 0 and live_spot < vwap)
    else:
        opposite_label = "bullish"
        if st_bull:
            confirmations.append("SuperTrend bullish")
        if htf_bull and not htf_bear:
            confirmations.append("HTF bullish")
        if vwap > 0 and live_spot > vwap:
            confirmations.append("spot above VWAP")
        if ema21 > 0 and live_spot > ema21:
            confirmations.append("spot above EMA21")
        if di_plus > di_minus and di_plus > 0:
            confirmations.append("DI bullish")
        oi_against = (
            oi_score >= oi_threshold
            or oi_bias == "BULLISH"
            or pcr_signal == "BULLISH"
            or pcr >= 1.25
        )
        if oi_against:
            confirmations.append(f"OI/PCR bullish ({oi_score:+.1f})")
        price_confirm = st_bull or (htf_bull and not htf_bear) or (vwap > 0 and live_spot > vwap)

    min_confirm = int(params.get('reversal_guard_min_confirmations', 3) or 3)
    require_oi = bool(params.get('reversal_guard_require_oi', False))
    if require_oi and not oi_against:
        return None
    if not bool(params.get('reversal_guard_exit_at_loss', True)):
        peak_pnl = _f(pos.get('peak_premium_pct', 0), 0.0)
        if peak_pnl < 0:
            return None

    strong_with_oi = oi_against and price_confirm and len(confirmations) >= max(2, min_confirm - 1)
    enough_confirmation = price_confirm and len(confirmations) >= min_confirm
    if not (strong_with_oi or enough_confirmation):
        return None

    return {
        'exit_reason': 'REVERSAL_EXIT',
        'opposite_bias': opposite_label,
        'confirmations': confirmations,
        'confirmation_count': len(confirmations),
        'oi_score': oi_score,
        'oi_bias': oi_bias or 'UNKNOWN',
        'pcr': pcr,
        'spot': live_spot,
    }


# ============================================================================
# OPTION CHAIN + DELTA-BASED STRIKE SELECTION
# ============================================================================

def black_scholes_delta(S, K, T, r, sigma, option_type='CE'):
    """Calculate option delta using Black-Scholes."""
    if T <= 0 or sigma <= 0 or S <= 0:
        return 0.5 if option_type == 'CE' else -0.5

    if SCIPY_AVAILABLE:
        d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
        if option_type == 'CE':
            return float(norm.cdf(d1))
        else:
            return float(norm.cdf(d1) - 1)
    else:
        # Approximation without scipy
        d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
        # Quick CDF approximation
        t = 1.0 / (1.0 + 0.2316419 * abs(d1))
        poly = t * (0.319381530 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))))
        cdf = 1.0 - (1.0 / math.sqrt(2 * math.pi)) * math.exp(-0.5 * d1 * d1) * poly
        if d1 < 0:
            cdf = 1.0 - cdf
        if option_type == 'CE':
            return cdf
        else:
            return cdf - 1


def _bs_option_price(S, K, T, r, sigma, option_type='CE'):
    """Estimate option price using Black-Scholes."""
    if T <= 0 or sigma <= 0 or S <= 0:
        return max(S - K, 0) if option_type == 'CE' else max(K - S, 0)
    d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)
    # Quick CDF
    def _cdf(x):
        t = 1.0 / (1.0 + 0.2316419 * abs(x))
        poly = t * (0.319381530 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))))
        c = 1.0 - (1.0 / math.sqrt(2 * math.pi)) * math.exp(-0.5 * x * x) * poly
        return c if x >= 0 else 1.0 - c
    if option_type == 'CE':
        return S * _cdf(d1) - K * math.exp(-r * T) * _cdf(d2)
    else:
        return K * math.exp(-r * T) * _cdf(-d2) - S * _cdf(-d1)


class GreeksEngine:
    """Full options Greeks calculator with IV and regime-aware strike selection."""

    @staticmethod
    def _cdf(x):
        """Standard normal CDF approximation."""
        t = 1.0 / (1.0 + 0.2316419 * abs(x))
        poly = t * (0.319381530 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))))
        c = 1.0 - (1.0 / math.sqrt(2 * math.pi)) * math.exp(-0.5 * x * x) * poly
        return c if x >= 0 else 1.0 - c

    @staticmethod
    def _pdf(x):
        """Standard normal PDF."""
        return (1.0 / math.sqrt(2 * math.pi)) * math.exp(-0.5 * x * x)

    @staticmethod
    def calc_all_greeks(S, K, T, r, sigma, opt_type='CE'):
        """
        Calculate all Greeks: delta, gamma, theta, vega, rho.
        S=spot, K=strike, T=time to expiry (years), r=risk-free rate, sigma=IV.
        Returns dict with all Greeks.
        """
        if T <= 0 or sigma <= 0 or S <= 0:
            intrinsic = max(S - K, 0) if opt_type == 'CE' else max(K - S, 0)
            return {
                'delta': (1.0 if intrinsic > 0 else 0.0) if opt_type == 'CE' else (-1.0 if intrinsic > 0 else 0.0),
                'gamma': 0.0, 'theta': 0.0, 'vega': 0.0, 'rho': 0.0,
                'iv': sigma, 'moneyness': 'EXPIRED',
            }

        sqrt_T = math.sqrt(T)
        d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * sqrt_T)
        d2 = d1 - sigma * sqrt_T

        cdf = GreeksEngine._cdf
        pdf = GreeksEngine._pdf

        # Delta
        if opt_type == 'CE':
            delta = cdf(d1)
        else:
            delta = cdf(d1) - 1.0

        # Gamma (same for CE and PE)
        gamma = pdf(d1) / (S * sigma * sqrt_T)

        # Theta (per day, divide by 365)
        if opt_type == 'CE':
            theta = (-(S * pdf(d1) * sigma) / (2 * sqrt_T)
                     - r * K * math.exp(-r * T) * cdf(d2)) / 365.0
        else:
            theta = (-(S * pdf(d1) * sigma) / (2 * sqrt_T)
                     + r * K * math.exp(-r * T) * cdf(-d2)) / 365.0

        # Vega (per 1% IV move)
        vega = S * pdf(d1) * sqrt_T / 100.0

        # Rho (per 1% rate move)
        if opt_type == 'CE':
            rho = K * T * math.exp(-r * T) * cdf(d2) / 100.0
        else:
            rho = -K * T * math.exp(-r * T) * cdf(-d2) / 100.0

        # Moneyness classification
        moneyness_ratio = S / K if opt_type == 'CE' else K / S
        if moneyness_ratio > 1.03:
            moneyness = 'ITM'
        elif moneyness_ratio < 0.97:
            moneyness = 'OTM'
        else:
            moneyness = 'ATM'

        return {
            'delta': round(delta, 4),
            'gamma': round(gamma, 6),
            'theta': round(theta, 4),
            'vega': round(vega, 4),
            'rho': round(rho, 4),
            'iv': round(sigma, 4),
            'moneyness': moneyness,
            'd1': round(d1, 4),
            'd2': round(d2, 4),
        }

    @staticmethod
    def implied_volatility(market_price, S, K, T, r, opt_type='CE', atr_hint=None):
        """
        Calculate implied volatility using Newton-Raphson method.
        atr_hint: if provided, use ATR/S as starting guess for faster convergence.
        Returns float IV or 0.15 as fallback.
        """
        if market_price <= 0 or T <= 0 or S <= 0:
            return 0.15

        # Starting guess from ATR or default
        if atr_hint and atr_hint > 0:
            sigma = (atr_hint / S) * math.sqrt(252)  # Annualize daily ATR
            sigma = max(0.05, min(sigma, 2.0))
        else:
            sigma = 0.20  # Default starting guess

        for _ in range(20):
            price = _bs_option_price(S, K, T, r, sigma, opt_type)
            diff = price - market_price

            if abs(diff) < 0.01:
                return max(0.01, round(sigma, 4))

            # Vega for Newton step
            sqrt_T = math.sqrt(T)
            d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * sqrt_T)
            vega = S * GreeksEngine._pdf(d1) * sqrt_T

            if vega < 1e-10:
                break

            sigma -= diff / vega
            sigma = max(0.01, min(sigma, 3.0))  # Clamp

        return max(0.01, round(sigma, 4))

    @staticmethod
    def iv_percentile(current_iv, iv_history):
        """
        IV percentile: where current IV sits vs historical IV values.
        iv_history: list/array of recent IV values (e.g., last 20 days).
        Returns 0-100 float.
        """
        if not iv_history or len(iv_history) < 2:
            return 50.0
        below = sum(1 for iv in iv_history if iv <= current_iv)
        return round(below / len(iv_history) * 100.0, 1)

    @staticmethod
    def optimal_strike_by_regime(spot, strikes, regime, direction, T):
        """
        Select optimal strike based on market regime.
        Returns best strike price from the strikes list.

        Regime logic:
        - TRENDING: higher delta (0.55-0.60) for directional capture
        - RANGING: ATM (delta ~0.50) for quick scalps
        - VOLATILE: slightly OTM (delta 0.35-0.40) for cheaper premium
        - PRE_EXPIRY: ITM (delta 0.65+) to avoid theta crush
        - BREAKOUT: higher delta (0.55-0.60) like trending
        """
        r = 0.07
        sigma = 0.15

        regime_deltas = {
            'TRENDING':   {'target': 0.575, 'min': 0.55, 'max': 0.60},
            'RANGING':    {'target': 0.50,  'min': 0.45, 'max': 0.55},
            'VOLATILE':   {'target': 0.375, 'min': 0.35, 'max': 0.40},
            'PRE_EXPIRY': {'target': 0.65,  'min': 0.60, 'max': 0.75},
            'BREAKOUT':   {'target': 0.575, 'min': 0.55, 'max': 0.60},
        }

        delta_spec = regime_deltas.get(regime, regime_deltas['RANGING'])
        target_delta = delta_spec['target']
        opt_type = 'CE' if direction == 1 else 'PE'

        best_strike = None
        best_distance = float('inf')

        for strike in strikes:
            if strike <= 0:
                continue
            delta = abs(black_scholes_delta(spot, strike, T, r, sigma, opt_type))
            dist = abs(delta - target_delta)
            if dist < best_distance:
                best_distance = dist
                best_strike = strike

        return best_strike

    @staticmethod
    def theta_decay_rate(T):
        """
        Classify theta decay severity based on DTE.
        T is in years. Returns "LOW"/"MEDIUM"/"HIGH"/"EXTREME".
        """
        dte = T * 365
        if dte <= 0.5:
            return "EXTREME"
        elif dte <= 1:
            return "HIGH"
        elif dte <= 3:
            return "MEDIUM"
        else:
            return "LOW"

    @staticmethod
    def gamma_scalp_zone(gamma, delta, atr):
        """
        Determine if this is a good gamma scalp opportunity.
        High gamma near ATM with decent ATR = good scalp zone.
        """
        if gamma <= 0 or atr <= 0:
            return False
        abs_delta = abs(delta)
        # Good gamma scalp: near ATM (delta 0.4-0.6), high gamma, reasonable ATR
        near_atm = 0.35 <= abs_delta <= 0.65
        high_gamma = gamma * atr > 0.005  # Gamma × ATR threshold
        return near_atm and high_gamma

    @staticmethod
    def iv_crush_risk(T, iv):
        """
        Estimate IV crush risk (0.0 to 1.0).
        High risk near expiry with high IV.
        """
        dte = T * 365
        # Time component: risk increases as expiry approaches
        if dte <= 0.5:
            time_risk = 1.0
        elif dte <= 1:
            time_risk = 0.8
        elif dte <= 2:
            time_risk = 0.5
        elif dte <= 3:
            time_risk = 0.3
        else:
            time_risk = 0.1

        # IV component: higher IV = higher crush risk
        if iv > 0.40:
            iv_risk = 1.0
        elif iv > 0.25:
            iv_risk = 0.6
        elif iv > 0.15:
            iv_risk = 0.3
        else:
            iv_risk = 0.1

        return round(min(1.0, time_risk * 0.6 + iv_risk * 0.4), 2)


# Singleton for use across the module
greeks_engine = GreeksEngine()


_INDIA_VIX_CACHE = {
    'ts': 0.0,
    'sigma': 0.15,
    'vix': 15.0,
    'source': 'fallback',
}


def get_india_vix_snapshot(fyers, ttl_sec=300, fallback_sigma=0.15):
    """Return live India VIX as an annualized sigma snapshot for option delta math."""
    now_ts = time.time()
    if now_ts - float(_INDIA_VIX_CACHE.get('ts', 0) or 0) < ttl_sec:
        return dict(_INDIA_VIX_CACHE)

    for symbol in ("NSE:INDIAVIX-INDEX", "NSE:INDIA VIX-INDEX"):
        try:
            quote = fetch_live_quote(fyers, symbol)
            vix = float((quote or {}).get('ltp') or 0)
            if 5.0 <= vix <= 60.0:
                _INDIA_VIX_CACHE.update({
                    'ts': now_ts,
                    'sigma': max(0.05, min(vix / 100.0, 0.60)),
                    'vix': vix,
                    'source': symbol,
                })
                return dict(_INDIA_VIX_CACHE)
        except Exception:
            continue

    _INDIA_VIX_CACHE.update({
        'ts': now_ts,
        'sigma': float(fallback_sigma or 0.15),
        'vix': float(fallback_sigma or 0.15) * 100.0,
        'source': 'fallback',
    })
    return dict(_INDIA_VIX_CACHE)


def get_next_expiry(inst_name):
    """Get the next weekly expiry date for the instrument."""
    inst = INSTRUMENTS[inst_name]
    expiry_day = inst['expiry_day']
    today = date.today()
    days_ahead = expiry_day - today.weekday()
    if days_ahead < 0:
        days_ahead += 7
    elif days_ahead == 0:
        # If today is expiry day, use today if market is open, else next week
        now = datetime.now()
        ist_time = now.hour * 100 + now.minute
        if ist_time >= 1530:
            days_ahead = 7
    next_exp = today + timedelta(days=days_ahead)
    return next_exp


def format_option_symbol(inst_name, expiry_date, strike, opt_type):
    """
    Format Fyers option symbol.
    e.g. NSE:NIFTY2540924500CE
    Format: PREFIX + YY + M + DD + STRIKE + CE/PE
    M = month as: 1-9 for Jan-Sep, O=Oct, N=Nov, D=Dec
    """
    return _option_symbol_candidates(inst_name, expiry_date, strike, opt_type)[0]


def _option_symbol_candidates(inst_name, expiry_date, strike, opt_type):
    """Return plausible FYERS symbols; live selection prefers option-chain symbols."""
    inst = INSTRUMENTS[inst_name]
    yy = expiry_date.strftime("%y")
    month = expiry_date.month
    if month <= 9:
        m_code = str(month)
    elif month == 10:
        m_code = "O"
    elif month == 11:
        m_code = "N"
    else:
        m_code = "D"
    dd = expiry_date.strftime("%d")
    strike_str = str(int(strike))
    prefix = inst['option_prefix']
    raw = [
        # Weekly compact format used by FYERS for many index contracts:
        # NIFTY + YY + month-code + DD + strike + CE/PE
        f"{prefix}{yy}{m_code}{dd}{strike_str}{opt_type}",
        # Monthly contracts use the month abbreviation.
        f"{prefix}{yy}{expiry_date.strftime('%b').upper()}{strike_str}{opt_type}",
        # Some broker feeds accept zero-padded YYMMDD.
        f"{prefix}{expiry_date.strftime('%y%m%d')}{strike_str}{opt_type}",
    ]
    out = []
    for symbol in raw:
        if symbol not in out:
            out.append(symbol)
    return out


def _option_chain_symbol(row):
    if not isinstance(row, dict):
        return ''
    for key in (
        'symbol', 'fyers_symbol', 'fy_symbol', 'trading_symbol',
        'tradingsymbol', 'ex_symbol', 'contract_symbol',
    ):
        val = row.get(key)
        if val:
            return str(val).strip()
    return ''


def _option_chain_strike(row):
    if not isinstance(row, dict):
        return 0.0
    return _safe_float(_first_present(row, (
        'strike_price', 'strikePrice', 'strike', 'strike_price_display'
    )), 0.0)


def _option_chain_ltp(row):
    if not isinstance(row, dict):
        return 0.0
    return _safe_float(_first_present(row, (
        'ltp', 'last_price', 'lastPrice', 'lp', 'price'
    )), 0.0)


def _option_chain_bid(row):
    if not isinstance(row, dict):
        return 0.0
    return _safe_float(_first_present(row, (
        'bid', 'bid_price', 'bidPrice', 'best_bid_price', 'bp'
    )), 0.0)


def _option_chain_ask(row):
    if not isinstance(row, dict):
        return 0.0
    return _safe_float(_first_present(row, (
        'ask', 'ask_price', 'askPrice', 'best_ask_price', 'ap'
    )), 0.0)


def _quote_first_valid_symbol(fyers, symbols):
    """Return the first symbol that the quote API accepts with a positive LTP."""
    for symbol in symbols or []:
        try:
            quote = fetch_live_quote(fyers, symbol)
            if quote and _safe_float(quote.get('ltp'), 0) > 0:
                return symbol, quote
        except Exception:
            continue
    return '', None


def select_instrument(fyers, inst_name, direction, target_delta=0.45, spot_price=None):
    """
    Select trading instrument based on exchange type.
    NSE (NIFTY/BANKNIFTY) -> Options with delta-based strike selection
    MCX (CRUDEOIL/NATURALGAS) -> Futures directly (better liquidity than MCX options)
    Returns dict with symbol, ltp, delta, etc.
    """
    inst = INSTRUMENTS[inst_name]

    if inst.get('is_mcx', False):
        return _select_mcx_futures(fyers, inst_name, direction, spot_price)
    else:
        return _select_nse_option(fyers, inst_name, direction, target_delta, spot_price)


def _select_mcx_futures(fyers, inst_name, direction, spot_price=None):
    """
    For MCX instruments, trade the futures contract directly.
    BUY futures for LONG, SELL futures for SHORT.
    """
    inst = INSTRUMENTS[inst_name]
    # Resolve MCX futures symbol dynamically
    if inst.get('mcx_base'):
        fut_symbol = _resolve_mcx_symbol(fyers, inst['mcx_base'])
    else:
        fut_symbol = inst['spot_symbol']
    if fut_symbol is None:
        logger.error(f"Cannot resolve futures symbol for {inst_name}")
        return None

    quote = fetch_live_quote(fyers, fut_symbol)
    if quote is None:
        logger.error(f"Cannot fetch futures price for {inst_name}")
        return None

    ltp = quote['ltp']
    logger.info(f"MCX Futures: {fut_symbol} | LTP: ₹{ltp:.2f} | Direction: {'BUY' if direction == 1 else 'SELL'}")

    return {
        'symbol': fut_symbol,
        'strike': 0,
        'delta': 1.0 if direction == 1 else -1.0,  # Futures have delta = 1
        'ltp': ltp,
        'expiry': None,
        'opt_type': 'FUT',
        'spot_price': ltp,
        'is_futures': True,
    }


def _select_nse_option(fyers, inst_name, direction, target_delta=0.45, spot_price=None):
    """
    For NSE instruments, select option strike based on delta.
    For LONG signal: buy CE with delta ~0.4-0.5
    For SHORT signal: buy PE with delta ~0.4-0.5 (abs value)
    """
    inst = INSTRUMENTS[inst_name]
    spot_symbol = inst['spot_symbol']
    strike_gap = inst['strike_gap']

    if spot_price is None:
        quote = fetch_live_quote(fyers, spot_symbol)
        if quote is None:
            logger.error(f"Cannot fetch spot price for {inst_name}")
            return None
        spot_price = quote['ltp']

    expiry = get_next_expiry(inst_name)
    T = max((expiry - date.today()).days, 1) / 365.0

    vix_snapshot = get_india_vix_snapshot(fyers)
    sigma = float(vix_snapshot.get('sigma') or 0.15)
    r = 0.07      # RBI repo rate approximation

    opt_type = 'CE' if direction == 1 else 'PE'
    target_abs_delta = target_delta

    atm_strike = round(spot_price / strike_gap) * strike_gap
    candidates = []
    chain_data = fetch_option_chain(fyers, inst_name, strike_count=25)
    chain_rows = []
    if chain_data:
        chain_rows = chain_data.get('calls' if opt_type == 'CE' else 'puts') or []

    # Prefer the broker's option-chain symbols over locally guessed formats.
    # This avoids invalid WebSocket subscriptions when exchanges/brokers change
    # weekly vs monthly symbol naming for index options.
    for row in chain_rows:
        strike = _option_chain_strike(row)
        symbol = _option_chain_symbol(row)
        if strike <= 0 or not symbol:
            continue
        delta = black_scholes_delta(spot_price, strike, T, r, sigma, opt_type)
        abs_delta = abs(delta)
        ltp = _option_chain_ltp(row)
        bid = _option_chain_bid(row)
        ask = _option_chain_ask(row)
        candidates.append({
            'strike': strike,
            'delta': delta,
            'abs_delta': abs_delta,
            'distance': abs(abs_delta - target_abs_delta),
            'opt_type': opt_type,
            'symbol': symbol,
            'ltp': ltp,
            'bid': bid,
            'ask': ask,
            'spread_pct': _quote_spread_pct({'bid': bid, 'ask': ask, 'ltp': ltp}),
            'quote_source': 'option_chain',
            'symbol_verified': True,
            'estimated_ltp': False,
        })

    if not candidates:
        for offset in range(-5, 6):
            strike = atm_strike + offset * strike_gap
            if strike <= 0:
                continue
            delta = black_scholes_delta(spot_price, strike, T, r, sigma, opt_type)
            abs_delta = abs(delta)
            candidates.append({
                'strike': strike,
                'delta': delta,
                'abs_delta': abs_delta,
                'distance': abs(abs_delta - target_abs_delta),
                'opt_type': opt_type,
                'symbol_candidates': _option_symbol_candidates(inst_name, expiry, strike, opt_type),
                'symbol_verified': False,
                'estimated_ltp': False,
            })

    if not candidates:
        logger.error("No valid strike candidates")
        return None

    candidates.sort(key=lambda x: x['distance'])
    best = None
    symbol = ''
    opt_quote = None
    ltp = 0.0

    for candidate in candidates:
        cand_symbol = candidate.get('symbol')
        if cand_symbol:
            symbol = cand_symbol
            opt_quote = None
            try:
                opt_quote = fetch_live_quote(fyers, symbol)
            except Exception as e:
                logger.debug(f"Could not fetch option LTP for {symbol}: {e}")
            if opt_quote and _safe_float(opt_quote.get('ltp'), 0) > 0:
                ltp = _safe_float(opt_quote.get('ltp'), 0)
                candidate['bid'] = _safe_float(opt_quote.get('bid'), candidate.get('bid', 0))
                candidate['ask'] = _safe_float(opt_quote.get('ask'), candidate.get('ask', 0))
                candidate['spread_pct'] = _safe_float(
                    opt_quote.get('spread_pct'), candidate.get('spread_pct', 0))
                candidate['quote_source'] = opt_quote.get('_source', candidate.get('quote_source'))
            else:
                ltp = _safe_float(candidate.get('ltp'), 0)
            best = candidate
            break

        cand_symbol, cand_quote = _quote_first_valid_symbol(fyers, candidate.get('symbol_candidates'))
        if cand_symbol and cand_quote:
            symbol = cand_symbol
            opt_quote = cand_quote
            ltp = _safe_float(cand_quote.get('ltp'), 0)
            candidate['symbol'] = cand_symbol
            candidate['bid'] = _safe_float(cand_quote.get('bid'), 0)
            candidate['ask'] = _safe_float(cand_quote.get('ask'), 0)
            candidate['spread_pct'] = _safe_float(cand_quote.get('spread_pct'), 0)
            candidate['quote_source'] = cand_quote.get('_source', 'rest')
            candidate['symbol_verified'] = True
            best = candidate
            break

    if best is None or not symbol:
        logger.error(f"Cannot resolve a valid FYERS option symbol for {inst_name} {opt_type}")
        return None

    if ltp <= 0:
        # Estimate premium only after the symbol itself came from option-chain
        # or was accepted by quotes. Never trade a guessed, unverified symbol.
        if not best.get('symbol_verified'):
            logger.error(f"Cannot verify option symbol for {inst_name} {best['strike']} {opt_type}")
            return None
        try:
            bs_price = _bs_option_price(spot_price, best['strike'], T, r, sigma, opt_type)
            if bs_price > 0:
                ltp = round(bs_price, 2)
                best['estimated_ltp'] = True
                best['quote_source'] = 'bs_estimate'
                logger.warning(f"  ⚠️ Option LTP=0 from API — using B-S estimate: ₹{ltp:.2f}")
            else:
                logger.error(f"  ❌ Cannot determine option premium for {symbol} — skipping trade")
                return None
        except:
            logger.error(f"  ❌ Cannot estimate option premium for {symbol} — skipping trade")
            return None

    logger.info(f"Selected {opt_type} strike: {best['strike']} (delta={best['delta']:.3f}, "
                f"target={target_abs_delta}, LTP=₹{ltp}, IV={sigma:.2%}, expiry={expiry})")
    logger.info(f"Option symbol: {symbol}")

    return {
        'symbol': symbol,
        'strike': best['strike'],
        'delta': best['delta'],
        'ltp': ltp,
        'bid': _safe_float((opt_quote or {}).get('bid'), best.get('bid', 0)),
        'ask': _safe_float((opt_quote or {}).get('ask'), best.get('ask', 0)),
        'spread_pct': _safe_float((opt_quote or {}).get('spread_pct'), best.get('spread_pct', 0)),
        'quote_age_s': _quote_age_seconds(opt_quote) if opt_quote else None,
        'quote_source': (opt_quote or {}).get('_source', best.get('quote_source', 'estimate' if ltp > 0 else '')),
        'estimated_ltp': bool(best.get('estimated_ltp', False)),
        'expiry': expiry,
        'opt_type': opt_type,
        'spot_price': spot_price,
        'iv_sigma': sigma,
        'vix_value': vix_snapshot.get('vix'),
        'vix_source': vix_snapshot.get('source'),
        'is_futures': False,
        'symbol_verified': bool(best.get('symbol_verified')),
    }


# ============================================================================
# INDICATOR ENGINE (from V7.1 backtester — streamlined for live use)
# ============================================================================

def _calc_trama(src, length=50):
    """Compatibility wrapper for shared TRAMA implementation."""
    from uimp.indicators.trend import calc_trama
    return calc_trama(src, length)


def _calc_supertrend_loop(ub, lb, close_arr, n):
    """Compatibility wrapper for shared SuperTrend loop."""
    from uimp.indicators.trend import calc_supertrend_loop
    return calc_supertrend_loop(ub, lb, close_arr, n)


def _calc_supertrend(h, l, c, period=10, mult=3.0):
    """Compatibility wrapper for shared SuperTrend implementation."""
    from uimp.indicators.trend import calc_supertrend
    return calc_supertrend(h, l, c, period, mult)


def compute_indicators(df):
    """
    Compute all V7.3 indicators on OHLCV data.
    Matches backtest engine exactly — proper TRAMA, SuperTrend, MACD accel,
    candle quality scoring, and SMC features.
    """
    d = df.copy()

    # EMAs
    d['ema9'] = d['close'].ewm(span=9, adjust=False).mean()
    d['ema21'] = d['close'].ewm(span=21, adjust=False).mean()
    d['ema200'] = d['close'].ewm(span=200, adjust=False).mean()

    # RSI (Wilder's smoothing)
    delta = d['close'].diff()
    gain = delta.clip(lower=0)
    loss_s = -delta.clip(upper=0)
    ag = gain.ewm(alpha=1/14, min_periods=14).mean()
    al = loss_s.ewm(alpha=1/14, min_periods=14).mean()
    d['rsi14'] = 100 - 100 / (1 + ag / al.replace(0, np.nan))

    # ATR (SMA, matching backtest)
    tr = pd.concat([
        d['high'] - d['low'],
        (d['high'] - d['close'].shift(1)).abs(),
        (d['low'] - d['close'].shift(1)).abs()
    ], axis=1).max(axis=1)
    d['atr14'] = tr.rolling(14).mean()
    d['atr50'] = tr.rolling(50).mean()

    # MACD
    ema12 = d['close'].ewm(span=12, adjust=False).mean()
    ema26 = d['close'].ewm(span=26, adjust=False).mean()
    d['macd_line'] = ema12 - ema26
    d['macd_signal'] = d['macd_line'].ewm(span=9, adjust=False).mean()
    d['macd_hist'] = d['macd_line'] - d['macd_signal']
    # MACD acceleration: 2 consecutive increasing/decreasing bars (matches backtest)
    d['macd_accel_bull'] = ((d['macd_hist'] > 0) & (d['macd_hist'] > d['macd_hist'].shift(1))
                            & (d['macd_hist'].shift(1) > d['macd_hist'].shift(2)))
    d['macd_accel_bear'] = ((d['macd_hist'] < 0) & (d['macd_hist'] < d['macd_hist'].shift(1))
                            & (d['macd_hist'].shift(1) < d['macd_hist'].shift(2)))

    # ADX/DMI (matches backtest — using EMA smoothing)
    pdm = d['high'].diff()
    ndm = -d['low'].diff()
    pdm = pdm.where((pdm > ndm) & (pdm > 0), 0)
    ndm = ndm.where((ndm > pdm.where((pdm > ndm) & (pdm > 0), 0)) & (ndm > 0), 0)
    # Recompute properly
    up_move = d['high'] - d['high'].shift(1)
    down_move = d['low'].shift(1) - d['low']
    dm_plus = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    dm_minus = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    atr_s = d['atr14'].replace(0, np.nan)
    d['di_plus'] = 100 * pd.Series(dm_plus, index=d.index).ewm(span=14, adjust=False).mean() / atr_s
    d['di_minus'] = 100 * pd.Series(dm_minus, index=d.index).ewm(span=14, adjust=False).mean() / atr_s
    d['di_spread'] = (d['di_plus'] - d['di_minus']).abs()
    dx = 100 * d['di_spread'] / (d['di_plus'] + d['di_minus']).replace(0, np.nan)
    d['adx'] = dx.ewm(span=14, adjust=False).mean()
    d['strong_trend'] = (d['adx'] > 25) & (d['di_spread'] > 10)

    # SuperTrend (proper numpy implementation — no chained assignment)
    d['st_line'], d['st_bull'], d['st_bear'] = _calc_supertrend(d['high'], d['low'], d['close'])

    # TRAMA (proper 6-layer cascade — matches backtest)
    d['trama'] = _calc_trama(d['close'], 50)
    vote = ((d['close'] > d['trama']).astype(int) +
            (d['close'].shift(1) > d['trama'].shift(1)).astype(int) +
            (d['close'].shift(2) > d['trama'].shift(2)).astype(int))
    d['trama_bull'] = vote >= 2
    d['trama_bear'] = vote <= 1
    d['trama_slope_bull'] = d['trama'] > d['trama'].shift(1)
    d['trama_slope_bear'] = d['trama'] < d['trama'].shift(1)

    # Volume
    d['vol_avg'] = d['volume'].rolling(20).mean()
    d['vol_spike'] = d['volume'] > d['vol_avg'] * 1.5
    d['vol_climax'] = d['volume'] > d['vol_avg'] * 2.5

    # Candle analysis
    d['body_size'] = (d['close'] - d['open']).abs()
    d['candle_range'] = d['high'] - d['low']
    d['body_ratio'] = d['body_size'] / d['candle_range'].replace(0, np.nan)
    d['is_bull'] = d['close'] > d['open']
    d['is_bear'] = d['close'] < d['open']
    d['upper_wick'] = np.where(d['is_bull'], d['high'] - d['close'], d['high'] - d['open'])
    d['lower_wick'] = np.where(d['is_bull'], d['open'] - d['low'], d['close'] - d['low'])

    # Candle patterns
    d['bull_engulf'] = d['is_bear'].shift(1) & d['is_bull'] & (d['close'] > d['open'].shift(1)) & (d['open'] < d['close'].shift(1))
    d['bull_pinbar'] = d['is_bull'] & (d['lower_wick'] > 2 * d['body_size']) & (d['upper_wick'] < d['body_size'] * 0.5) & (d['candle_range'] > d['atr14'] * 0.5)
    d['bull_marubozu'] = d['is_bull'] & (d['body_ratio'] > 0.85)
    d['bull_strong'] = d['is_bull'] & (d['body_ratio'] > 0.6) & (d['close'] > d['ema9'])
    d['bull_candle_ok'] = d['bull_engulf'] | d['bull_pinbar'] | d['bull_marubozu'] | d['bull_strong']

    d['bear_engulf'] = d['is_bull'].shift(1) & d['is_bear'] & (d['close'] < d['open'].shift(1)) & (d['open'] > d['close'].shift(1))
    d['bear_shootstar'] = d['is_bear'] & (d['upper_wick'] > 2 * d['body_size']) & (d['lower_wick'] < d['body_size'] * 0.5) & (d['candle_range'] > d['atr14'] * 0.5)
    d['bear_marubozu'] = d['is_bear'] & (d['body_ratio'] > 0.85)
    d['bear_strong'] = d['is_bear'] & (d['body_ratio'] > 0.6) & (d['close'] < d['ema9'])
    d['bear_candle_ok'] = d['bear_engulf'] | d['bear_shootstar'] | d['bear_marubozu'] | d['bear_strong']

    # Candle quality score (0-3 weighted — matches backtest)
    d['candle_q_bull'] = np.minimum(
        (d['bull_engulf'].astype(float) * 3.0 + d['bull_pinbar'].astype(float) * 2.5 +
         d['bull_marubozu'].astype(float) * 2.0 + d['bull_strong'].astype(float) * 1.0), 3.0)
    d['candle_q_bear'] = np.minimum(
        (d['bear_engulf'].astype(float) * 3.0 + d['bear_shootstar'].astype(float) * 2.5 +
         d['bear_marubozu'].astype(float) * 2.0 + d['bear_strong'].astype(float) * 1.0), 3.0)

    # Momentum override (V7.1: relaxed — MACD alternative to SuperTrend)
    d['mom_bear_move'] = (d['high'].shift(3) - d['low']) >= d['atr14'] * 1.5
    d['mom_bull_move'] = (d['high'] - d['low'].shift(3)) >= d['atr14'] * 1.5
    d['mom_vol_ok'] = ((d['volume'] + d['volume'].shift(1) + d['volume'].shift(2)) / 3.0) > d['vol_avg'] * 1.3
    d['mom_bear_candles'] = (d['is_bear'].astype(int) + (d['close'].shift(1) < d['open'].shift(1)).astype(int) + (d['close'].shift(2) < d['open'].shift(2)).astype(int)) >= 2
    d['mom_bull_candles'] = (d['is_bull'].astype(int) + (d['close'].shift(1) > d['open'].shift(1)).astype(int) + (d['close'].shift(2) > d['open'].shift(2)).astype(int)) >= 2
    d['mom_override_bear'] = d['mom_bear_move'] & d['mom_vol_ok'] & d['mom_bear_candles'] & (d['st_bear'] | (d['macd_hist'] < 0))
    d['mom_override_bull'] = d['mom_bull_move'] & d['mom_vol_ok'] & d['mom_bull_candles'] & (d['st_bull'] | (d['macd_hist'] > 0))

    # HTF gate (hybrid)
    d['htf_ema_bull'] = d['ema9'] > d['ema21']
    d['htf_ema_bear'] = d['ema9'] < d['ema21']
    d['htf_price_bull'] = d['close'] > d['ema21']
    d['htf_price_bear'] = d['close'] < d['ema21']
    d['htf_rsi_bull'] = d['rsi14'] > 50
    d['htf_rsi_bear'] = d['rsi14'] < 50
    d['htf_rsi_bull_ok'] = (d['rsi14'] > 40) & (d['rsi14'] < 75)
    d['htf_rsi_bear_ok'] = (d['rsi14'] < 60) & (d['rsi14'] > 25)
    d['htf_gate_bull'] = d['htf_ema_bull'] | d['htf_price_bull'] | d['htf_rsi_bull'] | d['mom_override_bull']
    d['htf_gate_bear'] = d['htf_ema_bear'] | d['htf_price_bear'] | d['htf_rsi_bear'] | d['mom_override_bear']

    # Anti-momentum
    d['anti_mom_bear'] = d['mom_override_bear'] | (d['st_bear'] & d['macd_accel_bear'] & (d['di_minus'] > d['di_plus']))
    d['anti_mom_bull'] = d['mom_override_bull'] | (d['st_bull'] & d['macd_accel_bull'] & (d['di_plus'] > d['di_minus']))

    # Micro-momentum (V7.1)
    d['micro_bull'] = ((d['close'] > d['close'].shift(1)).astype(int) +
                       (d['close'].shift(1) > d['close'].shift(2)).astype(int) +
                       (d['close'].shift(2) > d['close'].shift(3)).astype(int)) >= 2
    d['micro_bear'] = ((d['close'] < d['close'].shift(1)).astype(int) +
                       (d['close'].shift(1) < d['close'].shift(2)).astype(int) +
                       (d['close'].shift(2) < d['close'].shift(3)).astype(int)) >= 2

    # Exhaustion
    d['overext_bull'] = d['close'] > d['ema21'] + 2 * d['atr14']
    d['overext_bear'] = d['close'] < d['ema21'] - 2 * d['atr14']
    d['bull_exhaustion'] = d['vol_climax'] & (d['upper_wick'] > 2 * d['body_size']) & d['overext_bull']
    d['bear_exhaustion'] = d['vol_climax'] & (d['lower_wick'] > 2 * d['body_size']) & d['overext_bear']

    # Extreme vol
    d['atr_ratio'] = d['atr14'] / d['atr50'].replace(0, np.nan)
    d['extreme_vol'] = d['atr_ratio'] > 2.5

    # Bollinger regime
    d['bb_basis'] = d['close'].rolling(20).mean()
    d['bb_std'] = d['close'].rolling(20).std()
    d['bb_upper'] = d['bb_basis'] + 2 * d['bb_std']
    d['bb_lower'] = d['bb_basis'] - 2 * d['bb_std']
    d['bb_width'] = np.where(d['bb_basis'] > 0, (d['bb_upper'] - d['bb_lower']) / d['bb_basis'] * 100, 0)
    d['bb_width_sma'] = pd.Series(d['bb_width']).rolling(20).mean()
    d['bb_expanding'] = d['bb_width'] > d['bb_width_sma'] * 1.1
    d['bb_contracting'] = d['bb_width'] < d['bb_width_sma'] * 0.9
    d['is_trend_day'] = (d['adx'] > 25) & d['bb_expanding']
    d['is_dead_day'] = (d['adx'] < 15) & d['bb_contracting']
    d['vol_adapt'] = np.where(d['is_trend_day'], 1.5, np.where(d['bb_contracting'], 0.7, 1.0))

    # Swing highs/lows
    d['swing_high10'] = d['high'].rolling(10).max()
    d['swing_low10'] = d['low'].rolling(10).min()

    # Premium / Discount
    pd_high = d['high'].rolling(50).max()
    pd_low = d['low'].rolling(50).min()
    pd_mid = (pd_high + pd_low) / 2
    d['in_discount'] = d['close'] < pd_mid
    d['in_premium'] = d['close'] > pd_mid

    # Defragment before the final indicator block to avoid pandas insert warnings.
    d = d.copy()

    # VWAP/AVWAP/POC proxy. APEX v5 asks for anchored VWAP and volume-profile
    # confluence. True profile levels are external/manual, so the live engine
    # tracks a rolling volume-weighted typical-price proxy for POC.
    tp = (d['high'] + d['low'] + d['close']) / 3.0
    vol = d['volume'].replace(0, np.nan)
    if 'date' in d.columns:
        d['ist_time'] = d['date'].dt.hour * 100 + d['date'].dt.minute
        d['day_of_week'] = d['date'].dt.dayofweek
        d_date = d['date'].dt.date
        vwap = pd.Series(np.nan, index=d.index)
        for dt in d_date.unique():
            mask = d_date == dt
            subset = d.loc[mask]
            tp = (subset['high'] + subset['low'] + subset['close']) / 3
            cv = (tp * subset['volume']).cumsum()
            v = subset['volume'].cumsum()
            vwap.loc[mask] = cv / v.replace(0, np.nan)
        week_key = d['date'].dt.to_period('W')
        month_key = d['date'].dt.to_period('M')
        week_cv = (tp * vol).groupby(week_key).cumsum()
        week_v = vol.groupby(week_key).cumsum()
        month_cv = (tp * vol).groupby(month_key).cumsum()
        month_v = vol.groupby(month_key).cumsum()
        avwap_weekly = week_cv / week_v.replace(0, np.nan)
        avwap_monthly = month_cv / month_v.replace(0, np.nan)
    else:
        vwap = d['close']
        avwap_weekly = vwap
        avwap_monthly = vwap
        d['ist_time'] = 1000
        d['day_of_week'] = 0
    poc_proxy = ((tp * vol).rolling(50, min_periods=5).sum() /
                 vol.rolling(50, min_periods=5).sum().replace(0, np.nan))
    vwap_dev_pct = np.where(vwap > 0, (d['close'] - vwap) / vwap * 100.0, 0.0)
    near_poc = (d['close'] - poc_proxy).abs() <= d['atr14'].fillna(0) * 0.5
    d = pd.concat([d, pd.DataFrame({
        'vwap': vwap,
        'avwap_weekly': avwap_weekly,
        'avwap_monthly': avwap_monthly,
        'poc_proxy': poc_proxy,
        'near_poc': near_poc,
        'vwap_dev_pct': vwap_dev_pct,
    }, index=d.index)], axis=1)

    # FVG detection
    d['fvg_bull'] = (d['low'] > d['high'].shift(2)) & d['is_bull'] & ((d['low'] - d['high'].shift(2)) >= d['atr14'] * 0.3)
    d['fvg_bear'] = (d['high'] < d['low'].shift(2)) & d['is_bear'] & ((d['low'].shift(2) - d['high']) >= d['atr14'] * 0.3)

    return d


def detect_market_regime(d, i=None, params=None):
    """
    Detect current market regime from indicators.
    Returns: dict with regime, confidence, recommended_params.

    Regimes:
    - TRENDING: ADX > 25, DI spread > 15, ATR expanding
    - RANGING: ADX < 20, price oscillating within 1.5x ATR band
    - VOLATILE: ATR ratio > 1.5 OR volume > 2.5x avg
    - PRE_EXPIRY: DTE <= 1
    - BREAKOUT: Price broke out of 20-bar range with volume spike
    """
    if i is None:
        i = len(d) - 1
    if i < 20 or len(d) < 21:
        return {'regime': 'RANGING', 'confidence': 0.3, 'recommended_params': {}}

    row = d.iloc[i]

    adx = _safe_float(row.get('adx'), 15)
    di_plus = _safe_float(row.get('di_plus'), 0)
    di_minus = _safe_float(row.get('di_minus'), 0)
    di_spread = abs(di_plus - di_minus)
    atr14 = _safe_float(row.get('atr14'), 0)
    atr50 = _safe_float(row.get('atr50'), 0)
    atr_ratio = atr14 / max(atr50, 0.001)
    vol_spike = _safe_bool(row.get('vol_spike'))
    vol_climax = _safe_bool(row.get('vol_climax'))
    close = float(row['close'])

    # Check DTE for pre-expiry
    day_of_week = _safe_float(row.get('day_of_week'), 0)
    ist_time = int(_safe_float(row.get('ist_time'), 1000))
    # Thursday (3) afternoon or beyond = pre-expiry for weekly options
    is_pre_expiry = (day_of_week == 3 and ist_time >= 1200) or (day_of_week == 4)

    # Breakout detection: price at 20-bar high/low with volume
    high_20 = _safe_float(row.get('swing_high10'), close)  # Use 10-bar as proxy
    low_20 = _safe_float(row.get('swing_low10'), close)
    range_20 = high_20 - low_20
    at_high = close >= high_20 * 0.998
    at_low = close <= low_20 * 1.002
    breakout_with_vol = (at_high or at_low) and vol_spike

    # Score each regime
    regime_scores = {}

    # PRE_EXPIRY takes priority
    if is_pre_expiry:
        regime_scores['PRE_EXPIRY'] = 0.9

    # TRENDING
    trending_score = 0.0
    if adx > 25:
        trending_score += 0.3
    if adx > 30:
        trending_score += 0.2
    if di_spread > 15:
        trending_score += 0.2
    if atr_ratio > 1.0:
        trending_score += 0.15
    if _safe_bool(row.get('strong_trend')):
        trending_score += 0.15
    regime_scores['TRENDING'] = trending_score

    # RANGING
    ranging_score = 0.0
    if adx < 20:
        ranging_score += 0.35
    if adx < 15:
        ranging_score += 0.15
    if di_spread < 10:
        ranging_score += 0.2
    if atr_ratio < 1.0:
        ranging_score += 0.15
    if range_20 > 0 and atr14 > 0 and range_20 < atr14 * 1.5 * 10:  # 10-bar range < 15 ATR
        ranging_score += 0.15
    regime_scores['RANGING'] = ranging_score

    # VOLATILE
    volatile_score = 0.0
    if atr_ratio > 1.5:
        volatile_score += 0.4
    if atr_ratio > 2.0:
        volatile_score += 0.2
    if vol_climax:
        volatile_score += 0.3
    elif vol_spike:
        volatile_score += 0.1
    regime_scores['VOLATILE'] = volatile_score

    # BREAKOUT
    breakout_score = 0.0
    if breakout_with_vol:
        breakout_score += 0.6
    if adx > 20 and breakout_with_vol:
        breakout_score += 0.2
    if atr_ratio > 1.2 and breakout_with_vol:
        breakout_score += 0.2
    regime_scores['BREAKOUT'] = breakout_score

    # Pick the highest-scoring regime
    best_regime = max(regime_scores, key=regime_scores.get)
    confidence = regime_scores[best_regime]

    # Recommended parameter overrides per regime
    regime_params = {
        'TRENDING': {
            'sl_atr_mult': 2.0,
            'tp1_mult': 2.0,
            'tp2_mult': 3.5,
            'target_delta': 0.575,
            'max_hold_bars': 30,
            'min_confluence': 4,
        },
        'RANGING': {
            'sl_atr_mult': 1.2,
            'tp1_mult': 1.2,
            'tp2_mult': 2.0,
            'target_delta': 0.50,
            'max_hold_bars': 12,
            'min_confluence': 5,
        },
        'VOLATILE': {
            'sl_atr_mult': 2.5,
            'tp1_mult': 1.5,
            'tp2_mult': 3.0,
            'target_delta': 0.375,
            'max_hold_bars': 15,
            'min_confluence': 5,
        },
        'PRE_EXPIRY': {
            'sl_atr_mult': 1.5,
            'tp1_mult': 1.0,
            'tp2_mult': 1.8,
            'target_delta': 0.65,
            'max_hold_bars': 8,
            'min_confluence': 5,
        },
        'BREAKOUT': {
            'sl_atr_mult': 1.8,
            'tp1_mult': 2.5,
            'tp2_mult': 4.0,
            'target_delta': 0.575,
            'max_hold_bars': 25,
            'min_confluence': 4,
        },
    }

    return {
        'regime': best_regime,
        'confidence': round(confidence, 2),
        'regime_scores': {k: round(v, 2) for k, v in regime_scores.items()},
        'recommended_params': regime_params.get(best_regime, {}),
        'atr_ratio': round(atr_ratio, 2),
        'adx': round(adx, 1),
        'di_spread': round(di_spread, 1),
    }


# ============================================================================
# SMC STATE ENGINE — Pivots, BOS, Zones, Trendlines, RSI Divergence
# ============================================================================
# This runs on the full dataframe to build stateful features that need
# bar-by-bar tracking, exactly matching the backtest engine.

def compute_smc_state(d):
    """
    Compute Smart Money Concept state: pivots, trendlines, BOS, order blocks,
    FVG zones, retest levels, RSI divergence.

    Returns a dict with all the stateful information needed by generate_signal().
    """
    n = len(d)
    pivot_len = 14
    smc_pivot_lb = 5

    pivot_highs = []
    pivot_lows = []
    zones = []                # list of {top, bot, dir, score, fresh, bar}
    last_smc_ph = None
    last_smc_pl = None
    last_bull_bos_bar = -100
    last_bear_bos_bar = -100
    rsi_pivot_highs = []      # (bar, rsi, price)
    rsi_pivot_lows = []
    bull_div_bar = -100
    bear_div_bar = -100

    start_bar = max(60, pivot_len * 2 + 1)

    for i in range(start_bar, n):
        row = d.iloc[i]
        atr = row['atr14']
        if np.isnan(atr) or atr <= 0:
            continue

        # --- Pivot detection (14-bar) ---
        if i >= pivot_len * 2:
            mid = i - pivot_len
            is_ph = all(d['high'].iloc[mid] >= d['high'].iloc[k]
                        for k in range(mid - pivot_len, mid + pivot_len + 1)
                        if k != mid and 0 <= k < n)
            is_pl = all(d['low'].iloc[mid] <= d['low'].iloc[k]
                        for k in range(mid - pivot_len, mid + pivot_len + 1)
                        if k != mid and 0 <= k < n)
            if is_ph:
                pivot_highs.append((mid, d['high'].iloc[mid]))
                pivot_highs = pivot_highs[-10:]
            if is_pl:
                pivot_lows.append((mid, d['low'].iloc[mid]))
                pivot_lows = pivot_lows[-10:]

        # --- SMC pivot detection (5-bar) for BOS ---
        if i >= smc_pivot_lb * 2:
            mid_s = i - smc_pivot_lb
            is_smc_ph = all(d['high'].iloc[mid_s] >= d['high'].iloc[k]
                            for k in range(mid_s - smc_pivot_lb, mid_s + smc_pivot_lb + 1)
                            if k != mid_s and 0 <= k < n)
            is_smc_pl = all(d['low'].iloc[mid_s] <= d['low'].iloc[k]
                            for k in range(mid_s - smc_pivot_lb, mid_s + smc_pivot_lb + 1)
                            if k != mid_s and 0 <= k < n)
            if is_smc_ph:
                last_smc_ph = d['high'].iloc[mid_s]
            if is_smc_pl:
                last_smc_pl = d['low'].iloc[mid_s]

        # --- RSI divergence tracking ---
        if i >= 12:
            mid_r = i - 5
            if mid_r > 5:
                rsi_vals = d['rsi14'].iloc[mid_r-5:mid_r+6]
                if not rsi_vals.isna().any():
                    if d['rsi14'].iloc[mid_r] == rsi_vals.max():
                        rsi_pivot_highs.append((mid_r, d['rsi14'].iloc[mid_r], d['high'].iloc[mid_r]))
                        rsi_pivot_highs = rsi_pivot_highs[-5:]
                    if d['rsi14'].iloc[mid_r] == rsi_vals.min():
                        rsi_pivot_lows.append((mid_r, d['rsi14'].iloc[mid_r], d['low'].iloc[mid_r]))
                        rsi_pivot_lows = rsi_pivot_lows[-5:]

        # RSI divergence check
        if len(rsi_pivot_highs) >= 2:
            prev_h, curr_h = rsi_pivot_highs[-2], rsi_pivot_highs[-1]
            if curr_h[2] > prev_h[2] and curr_h[1] < prev_h[1]:
                bear_div_bar = i
        if len(rsi_pivot_lows) >= 2:
            prev_l, curr_l = rsi_pivot_lows[-2], rsi_pivot_lows[-1]
            if curr_l[2] < prev_l[2] and curr_l[1] > prev_l[1]:
                bull_div_bar = i

        # --- BOS detection ---
        bull_bos = False
        bear_bos = False
        if last_smc_ph is not None:
            if row['close'] > last_smc_ph and row['is_bull'] and (i - last_bull_bos_bar) >= 5:
                bull_bos = True
                last_bull_bos_bar = i
        if last_smc_pl is not None:
            if row['close'] < last_smc_pl and row['is_bear'] and (i - last_bear_bos_bar) >= 5:
                bear_bos = True
                last_bear_bos_bar = i

        recent_bos = (i - max(last_bull_bos_bar, last_bear_bos_bar)) <= 10

        # --- Zone creation (Order Block + FVG) ---
        def zone_score(bos, vol_sp, fresh, htf_align, pd_ok):
            s = 0
            s += 25 if bos else 0
            s += 20 if vol_sp else 0
            s += 20 if fresh else 0
            s += 20 if htf_align else 0
            s += 15 if pd_ok else 0
            return s

        htf_bull_z = bool(row.get('htf_ema_bull', False)) if not pd.isna(row.get('htf_ema_bull', False)) else False
        htf_bear_z = bool(row.get('htf_ema_bear', False)) if not pd.isna(row.get('htf_ema_bear', False)) else False
        vol_sp = bool(row.get('vol_spike', False)) if not pd.isna(row.get('vol_spike', False)) else False

        if bull_bos and i >= 1:
            prev = d.iloc[i-1]
            ob_top = prev['open'] if prev['close'] < prev['open'] else prev['high']
            ob_bot = prev['close'] if prev['close'] < prev['open'] else prev['low']
            sc = zone_score(True, vol_sp, True, htf_bull_z, bool(row.get('in_discount', False)))
            if sc >= 50:
                zones.append({'top': ob_top, 'bot': ob_bot, 'dir': 1, 'score': sc, 'fresh': True, 'bar': i})

        if bear_bos and i >= 1:
            prev = d.iloc[i-1]
            ob_top = prev['close'] if prev['close'] > prev['open'] else prev['high']
            ob_bot = prev['open'] if prev['close'] > prev['open'] else prev['low']
            sc = zone_score(True, vol_sp, True, htf_bear_z, bool(row.get('in_premium', False)))
            if sc >= 50:
                zones.append({'top': ob_top, 'bot': ob_bot, 'dir': -1, 'score': sc, 'fresh': True, 'bar': i})

        # FVG zones
        if i >= 2:
            if bool(row.get('fvg_bull', False)) if not pd.isna(row.get('fvg_bull', False)) else False:
                sc = zone_score(recent_bos, vol_sp, True, htf_bull_z, bool(row.get('in_discount', False)))
                if sc >= 50:
                    zones.append({'top': row['low'], 'bot': d['high'].iloc[i-2], 'dir': 1, 'score': sc, 'fresh': True, 'bar': i})
            if bool(row.get('fvg_bear', False)) if not pd.isna(row.get('fvg_bear', False)) else False:
                sc = zone_score(recent_bos, vol_sp, True, htf_bear_z, bool(row.get('in_premium', False)))
                if sc >= 50:
                    zones.append({'top': d['low'].iloc[i-2], 'bot': row['high'], 'dir': -1, 'score': sc, 'fresh': True, 'bar': i})

        # --- Zone cleanup ---
        alive = []
        for z in zones:
            mitigated = (z['dir'] == 1 and row['close'] < z['bot']) or (z['dir'] == -1 and row['close'] > z['top'])
            stale = (i - z['bar']) > 100
            if not (mitigated or stale):
                # Touch tracking
                if z['dir'] == 1 and row['low'] <= z['top'] and row['close'] > z['bot']:
                    z['fresh'] = False
                if z['dir'] == -1 and row['high'] >= z['bot'] and row['close'] < z['top']:
                    z['fresh'] = False
                alive.append(z)
        zones = alive

    # --- Build final state for the last bar ---
    i = n - 1
    row = d.iloc[i]
    atr = _safe_float(row.get('atr14'), 1.0)

    # Nearest demand/supply zones
    near_demand = False
    near_supply = False
    nearest_demand_top = None
    nearest_demand_bot = None
    nearest_supply_top = None
    nearest_supply_bot = None
    best_demand_dist = 1e18
    best_supply_dist = 1e18

    for z in zones:
        if z['dir'] == 1 and z['top'] <= row['close'] and z['score'] >= 50:
            dist = row['close'] - z['top']
            if dist < best_demand_dist:
                best_demand_dist = dist
                nearest_demand_top = z['top']
                nearest_demand_bot = z['bot']
        if z['dir'] == -1 and z['bot'] >= row['close'] and z['score'] >= 50:
            dist = z['bot'] - row['close']
            if dist < best_supply_dist:
                best_supply_dist = dist
                nearest_supply_top = z['top']
                nearest_supply_bot = z['bot']

    if nearest_demand_top is not None:
        near_demand = (row['close'] - nearest_demand_top) < atr * 1.5 and row['close'] >= nearest_demand_bot
    if nearest_supply_bot is not None:
        near_supply = (nearest_supply_bot - row['close']) < atr * 1.5 and row['close'] <= nearest_supply_top

    # IDM detection
    if n >= 6:
        idm_low5 = d['low'].iloc[max(0, i-5):i].min()
        idm_high5 = d['high'].iloc[max(0, i-5):i].max()
        idm_bullish = (row['low'] <= idm_low5) and bool(row.get('is_bull', False))
        idm_bearish = (row['high'] >= idm_high5) and bool(row.get('is_bear', False))
    else:
        idm_bullish = False
        idm_bearish = False

    # Trendlines
    upper_tl = None
    lower_tl = None
    bull_tl_break = False
    bear_tl_break = False

    if len(pivot_highs) >= 2:
        b1, v1 = pivot_highs[-1]
        b2, v2 = pivot_highs[-2]
        if b1 != b2:
            upper_tl = v1 + (v1 - v2) / (b1 - b2) * (i - b1)
            prev_tl = v1 + (v1 - v2) / (b1 - b2) * (i - 1 - b1)
            bull_tl_break = row['close'] > upper_tl and d['close'].iloc[i-1] <= prev_tl

    if len(pivot_lows) >= 2:
        b1, v1 = pivot_lows[-1]
        b2, v2 = pivot_lows[-2]
        if b1 != b2:
            lower_tl = v1 + (v1 - v2) / (b1 - b2) * (i - b1)
            prev_tl = v1 + (v1 - v2) / (b1 - b2) * (i - 1 - b1)
            bear_tl_break = row['close'] < lower_tl and d['close'].iloc[i-1] >= prev_tl

    # Retest level — check if recent TL break set a retest level
    retest_level = None
    retest_dir = 0
    if bull_tl_break and upper_tl is not None:
        retest_level = upper_tl
        retest_dir = 1
    elif bear_tl_break and lower_tl is not None:
        retest_level = lower_tl
        retest_dir = -1

    # RSI divergence recency
    recent_bull_div = (i - bull_div_bar) <= 10 and bull_div_bar > 0
    recent_bear_div = (i - bear_div_bar) <= 10 and bear_div_bar > 0

    return {
        'near_demand': near_demand,
        'near_supply': near_supply,
        'nearest_demand_top': nearest_demand_top,
        'nearest_demand_bot': nearest_demand_bot,
        'nearest_supply_top': nearest_supply_top,
        'nearest_supply_bot': nearest_supply_bot,
        'bull_tl_break': bull_tl_break,
        'bear_tl_break': bear_tl_break,
        'upper_tl': upper_tl,
        'lower_tl': lower_tl,
        'retest_level': retest_level,
        'retest_dir': retest_dir,
        'recent_bull_div': recent_bull_div,
        'recent_bear_div': recent_bear_div,
        'idm_bullish': idm_bullish,
        'idm_bearish': idm_bearish,
        'zones': zones,
        'pivot_highs': pivot_highs,
        'pivot_lows': pivot_lows,
    }


# ============================================================================
# SIGNAL ENGINE — V7.2 (Simplified, more signals, NaN-safe)
# ============================================================================

def _safe_bool(val):
    """Convert potentially NaN boolean to safe Python bool."""
    try:
        if pd.isna(val):
            return False
        return bool(val)
    except (TypeError, ValueError):
        return False

def _safe_float(val, default=0.0):
    """Convert potentially NaN float to safe value."""
    try:
        if pd.isna(val) or np.isnan(val):
            return default
        return float(val)
    except (TypeError, ValueError):
        return default

def generate_signal(d, params, state, smc=None, oi_data=None, regime=None):
    """
    V7.4 signal engine — enhanced with OI integration and regime awareness.

    Uses real SMC zones, pivot trendlines, BOS, RSI divergence, 17-component
    score engine, OI directional scoring, and regime-adaptive thresholds.
    Entry types: TL Break, Zone Pull, Retest, MOM Entry, EMA Bounce.
    """
    if len(d) < 60:
        return None

    i = len(d) - 1
    row = d.iloc[i]

    # NaN safety — skip if core indicators haven't warmed up
    atr = _safe_float(row.get('atr14'), 0)
    rsi = _safe_float(row.get('rsi14'), 50)
    adx = _safe_float(row.get('adx'), 0)
    if atr <= 0:
        return None  # Indicators not ready

    profile_mult = PROFILE_ATR_MULT.get(state.get('inst_name', 'NIFTY'), 1.0)

    # Session check — per-exchange timing
    inst_name = state.get('inst_name', 'NIFTY')
    exchange = INSTRUMENTS.get(inst_name, {}).get('exchange', 'NSE')
    sess = SESSION_TIMES.get(exchange, SESSION_TIMES['NSE'])
    ist_time = int(_safe_float(row.get('ist_time'), 1000))
    in_morning = sess['morning_start'] <= ist_time <= sess['morning_end']
    in_afternoon = sess['aft_start'] <= ist_time <= sess['aft_end']
    in_chop = sess['chop_start'] <= ist_time <= sess['chop_end']
    session_allowed = (in_morning or in_afternoon) and not in_chop
    candidate_audit_enabled = bool(params.get('candidate_audit_enabled', True))
    if candidate_audit_enabled:
        state['last_signal_funnel'] = {
            'candle': str(row.get('date', '')),
            'instrument': inst_name,
            'raw_candidate': 0,
            'score_pass': 0,
            'precision_pass': 0,
            'apex_pass': 0,
            'option_selected': 0,
            'trade_placed': 0,
            'selected_type': '',
            'last_block': '',
        }
        state['last_candidate_audit'] = {
            'candle': str(row.get('date', '')),
            'ist_time': ist_time,
            'instrument': inst_name,
            'exchange': exchange,
            'session_allowed': bool(session_allowed),
            'raw_candidates': 0,
            'eligible_candidates': 0,
            'by_type': {},
            'blocked': {},
        }

    if not session_allowed:
        state['last_entry_block_reason'] = (
            f"Session gate: {exchange} {ist_time:04d} outside allowed scan window")
        return None

    is_dead = _safe_bool(row.get('is_dead_day'))
    is_expiry = False  # V9.4: Thursday/expiry block disabled — trade all days

    # =====================
    # NaN-SAFE INDICATOR READS
    # =====================
    st_bull = _safe_bool(row.get('st_bull'))
    st_bear = _safe_bool(row.get('st_bear'))
    trama_bull = _safe_bool(row.get('trama_bull'))
    trama_bear = _safe_bool(row.get('trama_bear'))
    htf_ema_bull = _safe_bool(row.get('htf_ema_bull'))
    htf_ema_bear = _safe_bool(row.get('htf_ema_bear'))
    htf_price_bull = _safe_bool(row.get('htf_price_bull'))
    htf_price_bear = _safe_bool(row.get('htf_price_bear'))
    htf_rsi_bull = _safe_bool(row.get('htf_rsi_bull'))
    htf_rsi_bear = _safe_bool(row.get('htf_rsi_bear'))
    htf_gate_bull = _safe_bool(row.get('htf_gate_bull'))
    htf_gate_bear = _safe_bool(row.get('htf_gate_bear'))
    htf_rsi_bull_ok = _safe_bool(row.get('htf_rsi_bull_ok'))
    htf_rsi_bear_ok = _safe_bool(row.get('htf_rsi_bear_ok'))
    macd_accel_bull = _safe_bool(row.get('macd_accel_bull'))
    macd_accel_bear = _safe_bool(row.get('macd_accel_bear'))
    mom_override_bull = _safe_bool(row.get('mom_override_bull'))
    mom_override_bear = _safe_bool(row.get('mom_override_bear'))
    bull_candle_ok = _safe_bool(row.get('bull_candle_ok'))
    bear_candle_ok = _safe_bool(row.get('bear_candle_ok'))
    vol_spike = _safe_bool(row.get('vol_spike'))
    is_bull = _safe_bool(row.get('is_bull'))
    is_bear = _safe_bool(row.get('is_bear'))
    micro_bull = _safe_bool(row.get('micro_bull'))
    micro_bear = _safe_bool(row.get('micro_bear'))
    overext_bull = _safe_bool(row.get('overext_bull'))
    overext_bear = _safe_bool(row.get('overext_bear'))
    extreme_vol = _safe_bool(row.get('extreme_vol'))
    bull_exhaustion = _safe_bool(row.get('bull_exhaustion'))
    bear_exhaustion = _safe_bool(row.get('bear_exhaustion'))
    in_discount = _safe_bool(row.get('in_discount'))
    in_premium = _safe_bool(row.get('in_premium'))
    strong_trend = _safe_bool(row.get('strong_trend'))
    di_plus = _safe_float(row.get('di_plus'), 0)
    di_minus = _safe_float(row.get('di_minus'), 0)
    close = float(row['close'])
    vwap = _safe_float(row.get('vwap'), close)
    avwap_weekly = _safe_float(row.get('avwap_weekly'), vwap)
    avwap_monthly = _safe_float(row.get('avwap_monthly'), avwap_weekly)
    near_poc = _safe_bool(row.get('near_poc', False))
    vwap_dev_pct = _safe_float(row.get('vwap_dev_pct'), 0.0)
    ema9 = _safe_float(row.get('ema9'), close)
    ema21 = _safe_float(row.get('ema21'), close)
    body_ratio = _safe_float(row.get('body_ratio'), 0)
    candle_q_bull = _safe_float(row.get('candle_q_bull'), 0)
    candle_q_bear = _safe_float(row.get('candle_q_bear'), 0)
    swing_low10 = _safe_float(row.get('swing_low10'), close - atr * 2)
    swing_high10 = _safe_float(row.get('swing_high10'), close + atr * 2)
    vol_adapt = _safe_float(row.get('vol_adapt'), 1.0)

    # Mandatory anchor veto from BUSINESS_LOGIC §1.2.
    # The score remains additive, but a direction must have at least one real
    # directional anchor: SuperTrend, true/same-fallback HTF, or directional VWAP.
    mandatory_anchor_veto = bool(params.get('mandatory_anchor_veto', True))
    if mandatory_anchor_veto:
        bull_anchor_ok = bool(
            st_bull
            or htf_ema_bull
            or htf_price_bull
            or htf_rsi_bull
            or close >= vwap
        )
        bear_anchor_ok = bool(
            st_bear
            or htf_ema_bear
            or htf_price_bear
            or htf_rsi_bear
            or close <= vwap
        )
    else:
        bull_anchor_ok = True
        bear_anchor_ok = True
    state['last_anchor_check'] = {
        'enabled': mandatory_anchor_veto,
        'bull_ok': bull_anchor_ok,
        'bear_ok': bear_anchor_ok,
        'st_bull': st_bull,
        'st_bear': st_bear,
        'htf_bull': bool(htf_ema_bull or htf_price_bull or htf_rsi_bull),
        'htf_bear': bool(htf_ema_bear or htf_price_bear or htf_rsi_bear),
        'vwap_bull': bool(close >= vwap),
        'vwap_bear': bool(close <= vwap),
    }

    # SMC state (from compute_smc_state)
    if smc is None:
        smc = {}
    near_demand = smc.get('near_demand', False)
    near_supply = smc.get('near_supply', False)
    bull_tl_break = smc.get('bull_tl_break', False)
    bear_tl_break = smc.get('bear_tl_break', False)
    retest_level = smc.get('retest_level', None)
    retest_dir = smc.get('retest_dir', 0)
    recent_bull_div = smc.get('recent_bull_div', False)
    recent_bear_div = smc.get('recent_bear_div', False)
    idm_bullish = smc.get('idm_bullish', False)
    idm_bearish = smc.get('idm_bearish', False)

    # Also check stored retest from previous cycles
    stored_retest = state.get('retest_level', None)
    stored_retest_dir = state.get('retest_dir', 0)
    stored_retest_bar = state.get('retest_bar', -100)
    if stored_retest is not None and (i - stored_retest_bar) <= 20:
        retest_level = stored_retest
        retest_dir = stored_retest_dir
    elif stored_retest is not None and (i - stored_retest_bar) > 20:
        state['retest_level'] = None
        state['retest_dir'] = 0

    # =====================
    # ISM TWB CONFIRMATION SCORE (matches backtest exactly)
    # =====================
    conf_bull_pts = 0.0
    if rsi > 50 and rsi < 75: conf_bull_pts += 20
    if _safe_float(row.get('macd_hist'), 0) > 0: conf_bull_pts += 20
    if close > ema21: conf_bull_pts += 20
    if vol_spike: conf_bull_pts += 20
    if body_ratio > 0.6: conf_bull_pts += 20

    conf_bear_pts = 0.0
    if rsi < 50 and rsi > 25: conf_bear_pts += 20
    if _safe_float(row.get('macd_hist'), 0) < 0: conf_bear_pts += 20
    if close < ema21: conf_bear_pts += 20
    if vol_spike: conf_bear_pts += 20
    if body_ratio > 0.6: conf_bear_pts += 20

    # =====================
    # 17-COMPONENT SCORE ENGINE (matches backtest exactly)
    # =====================
    cs_bull = 0.0
    cs_bull += conf_bull_pts / 100.0 * 17.0                                   # ISM TWB (17)
    cs_bull += 13.0 if bull_tl_break else 0.0                                  # TL break (13)
    cs_bull += (13.0 if htf_ema_bull else (8.0 if htf_price_bull else 0.0))    # HTF (13/8)
    cs_bull += 10.0 if mom_override_bull else 0.0                              # Momentum (10)
    cs_bull += 7.0 if trama_bull else 0.0                                      # TRAMA (7)
    cs_bull += 7.0 if near_demand else 0.0                                     # Near zone (7)
    cs_bull += 5.0 if close < vwap else 0.0                                    # VWAP (5)
    cs_bull += 2.0 if params.get('apex_avwap_enabled', True) and close >= avwap_weekly else 0.0
    cs_bull += 2.0 if params.get('apex_volume_profile_enabled', True) and near_poc else 0.0
    cs_bull += 5.0 if vol_spike and is_bull else 0.0                           # Volume (5)
    cs_bull += candle_q_bull / 3.0 * 5.0                                       # Candle quality (5)
    cs_bull += 3.0 if di_plus > di_minus else 0.0                              # DI (3)
    cs_bull += 3.0 if in_discount else 0.0                                     # P/D (3)
    cs_bull += 3.0 if session_allowed and in_morning else 0.0                  # Session (3)
    cs_bull += 2.0 if idm_bullish and near_demand else 0.0                     # IDM (2)
    cs_bull += 4.0 if macd_accel_bull else 0.0                                 # MACD accel (4)
    cs_bull += 4.0 if htf_rsi_bull_ok else 0.0                                # HTF RSI (4)
    cs_bull += 3.0 if strong_trend and di_plus > di_minus else 0.0             # ADX/DI (3)
    cs_bull += 3.0 if recent_bull_div else 0.0                                 # Divergence (3)
    cs_bull -= 8.0 if recent_bear_div else 0.0                                # Counter-div (-8)
    cs_bull -= 5.0 if st_bear else 0.0                                         # Counter-ST (-5)
    score_bull = max(0, min(100, round(cs_bull)))

    cs_bear = 0.0
    cs_bear += conf_bear_pts / 100.0 * 17.0
    cs_bear += 13.0 if bear_tl_break else 0.0
    cs_bear += (13.0 if htf_ema_bear else (8.0 if htf_price_bear else 0.0))
    cs_bear += 10.0 if mom_override_bear else 0.0
    cs_bear += 7.0 if trama_bear else 0.0
    cs_bear += 7.0 if near_supply else 0.0
    cs_bear += 5.0 if close > vwap else 0.0
    cs_bear += 2.0 if params.get('apex_avwap_enabled', True) and close <= avwap_weekly else 0.0
    cs_bear += 2.0 if params.get('apex_volume_profile_enabled', True) and near_poc else 0.0
    cs_bear += 5.0 if vol_spike and is_bear else 0.0
    cs_bear += candle_q_bear / 3.0 * 5.0
    cs_bear += 3.0 if di_minus > di_plus else 0.0
    cs_bear += 3.0 if in_premium else 0.0
    cs_bear += 3.0 if session_allowed and in_morning else 0.0
    cs_bear += 2.0 if idm_bearish and near_supply else 0.0
    cs_bear += 4.0 if macd_accel_bear else 0.0
    cs_bear += 4.0 if htf_rsi_bear_ok else 0.0
    cs_bear += 3.0 if strong_trend and di_minus > di_plus else 0.0
    cs_bear += 3.0 if recent_bear_div else 0.0
    cs_bear -= 8.0 if recent_bull_div else 0.0
    cs_bear -= 5.0 if st_bull else 0.0
    score_bear = max(0, min(100, round(cs_bear)))

    # =====================
    # CONFLUENCE COUNTER (matches backtest — includes near_demand/supply + divergence)
    # =====================
    bull_conf = sum([
        1 if htf_gate_bull else 0,
        1 if trama_bull else 0,
        1 if close < vwap else 0,
        1 if near_demand else 0,
        1 if st_bull else 0,
        1 if di_plus > di_minus else 0,
        1 if recent_bull_div else 0,
        1 if macd_accel_bull else 0,
        1 if in_discount else 0,
        2 if mom_override_bull else 0,
    ])
    bear_conf = sum([
        1 if htf_gate_bear else 0,
        1 if trama_bear else 0,
        1 if close > vwap else 0,
        1 if near_supply else 0,
        1 if st_bear else 0,
        1 if di_minus > di_plus else 0,
        1 if recent_bear_div else 0,
        1 if macd_accel_bear else 0,
        1 if in_premium else 0,
        2 if mom_override_bear else 0,
    ])

    # =====================
    # OI-BASED CONFLUENCE ADJUSTMENT (V7.4: OI as core signal factor)
    # =====================
    if oi_data and isinstance(oi_data, dict):
        dir_oi_score = oi_data.get('directional_oi_score', 0)
        near_pw = oi_data.get('near_put_wall', False)
        near_cw = oi_data.get('near_call_wall', False)
        oi_trend_val = oi_data.get('oi_trend', 'BUILDING')

        # Directional OI alignment — KEY: OI can now BLOCK trades
        if dir_oi_score >= 2.0:
            bull_conf += 2
            cs_bull += 10.0
            score_bull = max(0, min(100, round(cs_bull)))
        elif dir_oi_score >= 1.0:
            bull_conf += 1
            cs_bull += 5.0
            score_bull = max(0, min(100, round(cs_bull)))
        elif dir_oi_score <= -2.0:
            bull_conf -= 2
            cs_bull -= 10.0
            score_bull = max(0, min(100, round(cs_bull)))
        elif dir_oi_score <= -1.0:
            bull_conf -= 1
            cs_bull -= 5.0
            score_bull = max(0, min(100, round(cs_bull)))

        if dir_oi_score <= -2.0:
            bear_conf += 2
            cs_bear += 10.0
            score_bear = max(0, min(100, round(cs_bear)))
        elif dir_oi_score <= -1.0:
            bear_conf += 1
            cs_bear += 5.0
            score_bear = max(0, min(100, round(cs_bear)))
        elif dir_oi_score >= 2.0:
            bear_conf -= 2
            cs_bear -= 10.0
            score_bear = max(0, min(100, round(cs_bear)))
        elif dir_oi_score >= 1.0:
            bear_conf -= 1
            cs_bear -= 5.0
            score_bear = max(0, min(100, round(cs_bear)))

        # Put wall proximity = support = bullish
        if near_pw:
            bull_conf += 1
            cs_bull += 3.0
            score_bull = max(0, min(100, round(cs_bull)))

        # Call wall proximity = resistance = bearish
        if near_cw:
            bear_conf += 1
            cs_bear += 3.0
            score_bear = max(0, min(100, round(cs_bear)))

        # OI unwinding in a direction weakens that direction
        if oi_trend_val == 'UNWINDING':
            # Both sides lose a bit — market indecision
            bull_conf = max(0, bull_conf - 1)
            bear_conf = max(0, bear_conf - 1)

    # =====================
    # REGIME-ADAPTIVE THRESHOLDS (V7.4)
    # =====================
    regime_name = regime.get('regime', 'RANGING') if regime and isinstance(regime, dict) else 'RANGING'
    regime_params = regime.get('recommended_params', {}) if regime and isinstance(regime, dict) else {}

    min_conf = params['min_confluence']
    min_conf_tl = params['min_conf_tl']
    min_score = params['min_score']
    if params.get('high_precision_mode', True):
        min_score = min(float(min_score), float(params.get('precision_min_score', 45) or 45))
    # APEX v5.0: Regime-adaptive score threshold (opt-in via use_regime_thresholds)
    if params.get('use_regime_thresholds', False):
        regime_min = get_regime_threshold(regime_name, params)
        min_score = max(float(min_score), float(regime_min))
    sl_atr_mult = params['sl_atr_mult']

    # Regime-adaptive overrides (only override if regime detection is confident)
    if regime_params and regime and regime.get('confidence', 0) >= 0.5:
        if 'min_confluence' in regime_params:
            min_conf = max(min_conf, regime_params['min_confluence'])
        if 'sl_atr_mult' in regime_params:
            sl_atr_mult = regime_params['sl_atr_mult']

    # =====================
    # COOLDOWN (V7.2: escalating after consecutive losses)
    # =====================
    bars_since_exit = state.get('bars_since_exit', 999)
    last_exit_type = state.get('last_exit_type', 0)
    consec_losses = state.get('consec_losses', 0)
    daily_losses = state.get('daily_losses', 0)

    if last_exit_type == 1:  # win
        cooldown_bars = 3        # V9.4: was 5 — faster re-entry after wins
        consec_losses = 0
    elif last_exit_type == 2:  # loss
        cooldown_bars = min(6 + consec_losses * 2, 12)  # V9.4: was min(10+consec*4, 25)
    elif last_exit_type == 3:  # breakeven
        cooldown_bars = 3        # V9.4: was 6 — BE not punished as hard
    else:
        cooldown_bars = 3        # V9.4: was 5
    cooldown_active = bars_since_exit < cooldown_bars

    if cooldown_active:
        return None
    if daily_losses >= params['max_daily_losses']:
        return None
    try:
        daily_pnl = float(state.get('daily_pnl', 0) or 0)
        capital = float(params.get('capital', 100000) or 0)
        loss_limit_pct = float(params.get('daily_loss_limit_pct',
                                          params.get('max_entry_drawdown_pct', 2.0)) or 0)
        if capital > 0 and loss_limit_pct > 0 and daily_pnl <= -(capital * loss_limit_pct / 100.0):
            return None
    except Exception:
        pass

    # V9.4: ADX minimum gate — lowered threshold, NaN = allow (not block)
    min_adx = params.get('min_adx', 12)
    if adx != adx or adx == 0:  # NaN or missing → allow entry (don't block)
        pass
    elif adx < min_adx:
        return None

    # Score gate
    score_bull_ok = score_bull >= min_score and bull_anchor_ok
    score_bear_ok = score_bear >= min_score and bear_anchor_ok

    # V7.2: TRAMA alignment filter
    trama_filter = params.get('trama_filter', False)
    trama_block_bull = trama_filter and trama_bear
    trama_block_bear = trama_filter and trama_bull

    # V7.2: RSI extreme guard
    rsi_guard = params.get('rsi_guard', False)
    rsi_block_bull = rsi_guard and rsi > 75
    rsi_block_bear = rsi_guard and rsi < 25

    # Bias lock (prevent whipsaw)
    last_entry_dir = state.get('last_entry_dir', 0)
    last_entry_bar = state.get('last_entry_bar', -100)
    bias_lock_bars = params.get('bias_lock_bars', 10)
    bias_lock_active = last_entry_bar > 0 and (i - last_entry_bar) <= bias_lock_bars
    bias_block_bull = bias_lock_active and last_entry_dir == -1 and score_bull < 70
    bias_block_bear = bias_lock_active and last_entry_dir == 1 and score_bear < 70

    # =====================
    # ENTRY SIGNALS (matches backtest — real trendlines, real SMC zones)
    # =====================

    # 1. TL Break (real pivot-based trendline breakout)
    tl_buy = (bull_tl_break and session_allowed and not is_expiry and not extreme_vol
              and conf_bull_pts >= 20 and htf_gate_bull
              and bull_anchor_ok
              and not trama_block_bull and not rsi_block_bull and not bias_block_bull)
    tl_sell = (bear_tl_break and session_allowed and not is_expiry and not extreme_vol
               and conf_bear_pts >= 20 and htf_gate_bear
               and bear_anchor_ok
               and not trama_block_bear and not rsi_block_bear and not bias_block_bear)

    # Save retest level on TL break
    if tl_buy and smc.get('upper_tl') is not None:
        state['retest_level'] = smc['upper_tl']
        state['retest_dir'] = 1
        state['retest_bar'] = i
    if tl_sell and smc.get('lower_tl') is not None:
        state['retest_level'] = smc['lower_tl']
        state['retest_dir'] = -1
        state['retest_bar'] = i

    # 2. Zone Pull (real SMC zones — Order Block + FVG with BOS)
    zone_min_conf = max(min_conf - 1, 2) if (mom_override_bull or mom_override_bear) else min_conf
    zone_min_score = 40 if (mom_override_bull or mom_override_bear) else 50
    # V7.2: Quick-death filter
    zone_qd_bull = (score_bull < 35 and bull_conf < 5)
    zone_qd_bear = (score_bear < 35 and bear_conf < 5)

    zone_buy = (near_demand and bull_candle_ok and session_allowed and not is_expiry
                and not is_dead and score_bull >= zone_min_score and htf_gate_bull
                and bull_anchor_ok
                and bull_conf >= zone_min_conf and not mom_override_bear
                and not trama_block_bull and not rsi_block_bull and not zone_qd_bull
                and not bias_block_bull)
    zone_sell = (near_supply and bear_candle_ok and session_allowed and not is_expiry
                 and not is_dead and score_bear >= zone_min_score and htf_gate_bear
                 and bear_anchor_ok
                 and bear_conf >= zone_min_conf and not mom_override_bull
                 and not trama_block_bear and not rsi_block_bear and not zone_qd_bear
                 and not bias_block_bear)

    # 3. Retest (failed breakout / retest of broken trendline)
    ret_buy = False
    ret_sell = False
    if retest_level is not None:
        if retest_dir == 1:
            ret_buy = (row['low'] <= retest_level + atr * 0.3 and close > retest_level
                       and is_bull and htf_gate_bull and session_allowed and not is_expiry
                       and bull_anchor_ok
                       and not trama_block_bull and not bias_block_bull)
        elif retest_dir == -1:
            ret_sell = (row['high'] >= retest_level - atr * 0.3 and close < retest_level
                        and is_bear and htf_gate_bear and session_allowed and not is_expiry
                        and bear_anchor_ok
                        and not trama_block_bear and not bias_block_bear)
    # Clear retest after use
    if ret_buy or ret_sell:
        state['retest_level'] = None
        state['retest_dir'] = 0

    # 4. MOM Entry (V7.2: fixed SHORT bias, quick-death filter)
    mom_qd_bull = (score_bull < 35 and bull_conf < 5)
    mom_qd_bear = (score_bear < 35 and bear_conf < 5)
    mom_buy = (mom_override_bull and bull_candle_ok and session_allowed
               and not is_expiry and not is_dead and score_bull >= 45
               and bull_anchor_ok
               and bull_conf >= min_conf and not bull_exhaustion
               and not mom_override_bear
               and not trama_block_bull and not rsi_block_bull and not mom_qd_bull
               and not bias_block_bull)
    mom_sell = (mom_override_bear and bear_candle_ok and session_allowed
                and not is_expiry and not is_dead and score_bear >= 45
                and bear_anchor_ok
                and bear_conf >= min_conf and not bear_exhaustion
                and not mom_override_bull
                and not trama_block_bear and not rsi_block_bear and not mom_qd_bear
                and not bias_block_bear)

    # Looser momentum check for very strong moves (2x ATR)
    if not mom_buy and mom_override_bull and is_bull and body_ratio > 0.4 and bull_anchor_ok:
        if (row['high'] - d['low'].iloc[max(0, i-3)]) >= atr * 2.0 and bull_conf >= min_conf:
            mom_buy = True
    if not mom_sell and mom_override_bear and is_bear and body_ratio > 0.4 and bear_anchor_ok:
        if (d['high'].iloc[max(0, i-3)] - row['low']) >= atr * 2.0 and bear_conf >= min_conf:
            mom_sell = True

    # 5. EMA Bounce — price pulls back to EMA21, holds, trend intact
    # V7.3: tightened — was worst entry type (-₹3155 on 8 trades)
    # Require: ADX≥22 (need trend), score≥40, tighter EMA proximity (0.3 ATR),
    #          candle quality, and SuperTrend alignment
    ema_min_score = max(min_score, 40)  # floor at 40 for EMA bounce
    ema_buy = (close > ema21 and abs(row['low'] - ema21) <= atr * 0.3 and is_bull
               and ema9 > ema21 and bull_conf >= min_conf and score_bull >= ema_min_score
               and adx >= 22 and candle_q_bull >= 1
               and bull_anchor_ok
               and not trama_block_bull and session_allowed and not bias_block_bull)
    ema_sell = (close < ema21 and abs(row['high'] - ema21) <= atr * 0.3 and is_bear
                and ema9 < ema21 and bear_conf >= min_conf and score_bear >= ema_min_score
                and adx >= 22 and candle_q_bear >= 1
                and bear_anchor_ok
                and not trama_block_bear and session_allowed and not bias_block_bear)

    # 6. APEX Type B: VWAP reversion. This catches stretched, recoverable moves
    # only when price snaps back with candle/volume evidence and an anchor such
    # as demand/supply, anchored VWAP, POC proxy, or MACD turn.
    apex_vwap_reversion_enabled = bool(params.get('apex_vwap_reversion_enabled', True))
    apex_vwap_dev = max(0.1, float(params.get('apex_vwap_deviation_pct', 0.5) or 0.5))
    near_week_avwap = abs(close - avwap_weekly) <= max(atr * 0.4, 0.01)
    vwap_revert_buy = (
        apex_vwap_reversion_enabled and session_allowed and not extreme_vol
        and vwap_dev_pct <= -apex_vwap_dev
        and is_bull and body_ratio >= 0.35
        and (vol_spike or _safe_float(row.get('lower_wick'), 0) > _safe_float(row.get('body_size'), 0))
        and (near_demand or near_poc or near_week_avwap or macd_accel_bull)
        and (htf_gate_bull or macd_accel_bull)
        and bull_anchor_ok
        and bull_conf >= max(3, min_conf - 1)
        and score_bull >= max(35, float(params.get('precision_min_score', 45) or 45) - 5)
        and not trama_block_bull and not rsi_block_bull and not bias_block_bull
    )
    vwap_revert_sell = (
        apex_vwap_reversion_enabled and session_allowed and not extreme_vol
        and vwap_dev_pct >= apex_vwap_dev
        and is_bear and body_ratio >= 0.35
        and (vol_spike or _safe_float(row.get('upper_wick'), 0) > _safe_float(row.get('body_size'), 0))
        and (near_supply or near_poc or near_week_avwap or macd_accel_bear)
        and (htf_gate_bear or macd_accel_bear)
        and bear_anchor_ok
        and bear_conf >= max(3, min_conf - 1)
        and score_bear >= max(35, float(params.get('precision_min_score', 45) or 45) - 5)
        and not trama_block_bear and not rsi_block_bear and not bias_block_bear
    )

    runtime_resolution = str(params.get('runtime_resolution', '5') or '5')
    paper_mode = bool(params.get('paper_mode', False))

    # 7. Early scout: small-size 1m/3m probe before the slower 5m APEX
    # confirmation finishes. Kept paper-only by default so it can build sample
    # size before graduating to live.
    scout_resolutions = {str(x) for x in (params.get('early_scout_resolutions') or ['1', '3'])}
    scout_enabled = bool(params.get('early_scout_enabled', True))
    if bool(params.get('early_scout_paper_only', True)) and not paper_mode:
        scout_enabled = False
    scout_enabled = scout_enabled and runtime_resolution in scout_resolutions
    scout_min_score = float(params.get('early_scout_min_score', 58) or 58)
    scout_min_conf = int(params.get('early_scout_min_conf', 3) or 3)
    scout_pullback_bull = (
        close > ema9 and ema9 >= ema21 and micro_bull
        and (macd_accel_bull or mom_override_bull or close >= vwap)
        and (vol_spike or body_ratio >= 0.45)
    )
    scout_pullback_bear = (
        close < ema9 and ema9 <= ema21 and micro_bear
        and (macd_accel_bear or mom_override_bear or close <= vwap)
        and (vol_spike or body_ratio >= 0.45)
    )
    scout_buy = (
        scout_enabled and session_allowed and not is_expiry and not extreme_vol
        and bull_anchor_ok and not rsi_block_bull and not bias_block_bull
        and score_bull >= scout_min_score and bull_conf >= scout_min_conf
        and (vwap_revert_buy or scout_pullback_bull or ret_buy)
    )
    scout_sell = (
        scout_enabled and session_allowed and not is_expiry and not extreme_vol
        and bear_anchor_ok and not rsi_block_bear and not bias_block_bear
        and score_bear >= scout_min_score and bear_conf >= scout_min_conf
        and (vwap_revert_sell or scout_pullback_bear or ret_sell)
    )

    # 8. Strict range scalp: allow RETEST / EMA BOUNCE only when the market is
    # genuinely range-like and price is reacting around VWAP/POC/AVWAP.
    range_scalp_enabled = bool(params.get('range_scalp_enabled', True))
    if not paper_mode and not bool(params.get('range_scalp_live_enabled', False)):
        range_scalp_enabled = False
    range_scalp_regimes = {
        str(x).upper() for x in (
            params.get('range_scalp_regimes')
            or ['RANGING', 'RANGE_LOW', 'VOLATILE', 'RANGE_HIGH']
        )
    }
    range_scalp_types = {
        str(x).upper() for x in (
            params.get('range_scalp_entry_types')
            or ['RETEST', 'EMA BOUNCE', 'VWAP REVERT']
        )
    }
    range_min_score = float(params.get('range_scalp_min_score', 62) or 62)
    range_min_conf = int(params.get('range_scalp_min_conf', 4) or 4)
    range_vwap_dev = abs(float(params.get('range_scalp_vwap_dev_pct', 0.25) or 0.25))
    range_anchor = bool(near_poc or near_week_avwap or abs(vwap_dev_pct) >= range_vwap_dev)
    range_scalp_mode = bool(
        range_scalp_enabled
        and str(regime_name).upper() in range_scalp_regimes
        and session_allowed
        and not extreme_vol
        and adx <= 30
        and range_anchor
    )
    range_ema_buy = (
        range_scalp_mode and 'EMA BOUNCE' in range_scalp_types
        and close > ema21 and abs(float(row['low']) - ema21) <= atr * 0.45
        and is_bull and ema9 >= ema21 and bull_anchor_ok
        and score_bull >= range_min_score and bull_conf >= range_min_conf
        and body_ratio >= 0.35 and not rsi_block_bull and not bias_block_bull
    )
    range_ema_sell = (
        range_scalp_mode and 'EMA BOUNCE' in range_scalp_types
        and close < ema21 and abs(float(row['high']) - ema21) <= atr * 0.45
        and is_bear and ema9 <= ema21 and bear_anchor_ok
        and score_bear >= range_min_score and bear_conf >= range_min_conf
        and body_ratio >= 0.35 and not rsi_block_bear and not bias_block_bear
    )
    range_ret_buy = (
        range_scalp_mode and 'RETEST' in range_scalp_types
        and ret_buy and score_bull >= range_min_score and bull_conf >= range_min_conf
    )
    range_ret_sell = (
        range_scalp_mode and 'RETEST' in range_scalp_types
        and ret_sell and score_bear >= range_min_score and bear_conf >= range_min_conf
    )

    # =====================
    # BUILD SIGNAL (priority: TL Break > Zone Pull > VWAP Revert > Retest > EMA > MOM)
    # =====================
    signal = None
    min_sl_dist_default = atr * 0.5
    min_sl_dist_mom = atr * 1.0

    def _build_signal(direction, entry_type, score, conf, sl_raw, min_sl, sl_source='ATR'):
        """Build signal dict with proper SL/TP."""
        entry = close
        if direction == 1:
            if abs(entry - sl_raw) < min_sl:
                sl_raw = entry - min_sl
            risk = abs(entry - sl_raw)
            return {
                'direction': 1, 'type': entry_type, 'entry': entry,
                'sl': sl_raw,
                'tp1': entry + risk * params['tp1_mult'] * vol_adapt,
                'tp2': entry + risk * params['tp2_mult'] * vol_adapt,
                'max_tp': entry + risk * params['max_mult'] * vol_adapt,
                'score': score, 'conf': conf, 'risk': risk,
                'sl_source': sl_source,
            }
        else:
            if abs(sl_raw - entry) < min_sl:
                sl_raw = entry + min_sl
            risk = abs(sl_raw - entry)
            return {
                'direction': -1, 'type': entry_type, 'entry': entry,
                'sl': sl_raw,
                'tp1': entry - risk * params['tp1_mult'] * vol_adapt,
                'tp2': entry - risk * params['tp2_mult'] * vol_adapt,
                'max_tp': entry - risk * params['max_mult'] * vol_adapt,
                'score': score, 'conf': conf, 'risk': risk,
                'sl_source': sl_source,
            }

    # Entry types filter — allows Algo tab to enable/disable specific entry types
    enabled_types = params.get('entry_types_enabled', None)  # None = all enabled
    blocked_types = {str(t).upper() for t in (params.get('blocked_entry_types') or [])}

    def _et_on(t):
        t_norm = str(t).upper()
        return t_norm not in blocked_types and (enabled_types is None or t in enabled_types)

    if candidate_audit_enabled:
        audit = state.setdefault('last_candidate_audit', {})
        audit.update({
            'regime': regime_name,
            'min_score': float(min_score),
            'scores': {
                'bull': float(score_bull),
                'bear': float(score_bear),
                'bull_conf': int(bull_conf),
                'bear_conf': int(bear_conf),
            },
        })

        def _audit_candidate(kind, direction, active, score, conf):
            if not active:
                return
            kind_key = str(kind or 'UNKNOWN').upper()
            audit['raw_candidates'] = int(audit.get('raw_candidates', 0) or 0) + 1
            funnel = state.setdefault('last_signal_funnel', {})
            funnel['raw_candidate'] = int(funnel.get('raw_candidate', 0) or 0) + 1
            by_type = audit.setdefault('by_type', {})
            by_type[kind_key] = int(by_type.get(kind_key, 0) or 0) + 1
            blocked = audit.setdefault('blocked', {})
            reason = None
            if not _et_on(kind_key):
                reason = 'entry_type_disabled'
            elif float(score or 0) < float(min_score or 0):
                reason = 'score_below_floor'
            elif str(kind_key) == 'TL BREAK' and int(conf or 0) < int(min_conf_tl or 0):
                reason = 'confirmation_below_floor'
            elif int(conf or 0) < int(min_conf or 0):
                reason = 'confirmation_below_floor'
            else:
                funnel['score_pass'] = int(funnel.get('score_pass', 0) or 0) + 1
            if reason:
                blocked[reason] = int(blocked.get(reason, 0) or 0) + 1
                funnel['last_block'] = reason
            else:
                audit['eligible_candidates'] = int(audit.get('eligible_candidates', 0) or 0) + 1
            audit['last_candidate'] = {
                'type': kind_key,
                'direction': 'LONG' if int(direction) == 1 else 'SHORT',
                'score': float(score or 0),
                'conf': int(conf or 0),
                'blocked_reason': reason,
            }

        _audit_candidate('TL BREAK', 1, tl_buy, score_bull, bull_conf)
        _audit_candidate('ZONE PULL', 1, zone_buy, score_bull, bull_conf)
        _audit_candidate('VWAP REVERT', 1, vwap_revert_buy, score_bull, bull_conf)
        _audit_candidate('RETEST', 1, ret_buy, score_bull, bull_conf)
        _audit_candidate('EMA BOUNCE', 1, ema_buy, score_bull, bull_conf)
        _audit_candidate('MOM ENTRY', 1, mom_buy, score_bull, bull_conf)
        _audit_candidate('EARLY SCOUT', 1, scout_buy, score_bull, bull_conf)
        _audit_candidate('RANGE EMA', 1, range_ema_buy, score_bull, bull_conf)
        _audit_candidate('RANGE RETEST', 1, range_ret_buy, score_bull, bull_conf)
        _audit_candidate('TL BREAK', -1, tl_sell, score_bear, bear_conf)
        _audit_candidate('ZONE PULL', -1, zone_sell, score_bear, bear_conf)
        _audit_candidate('VWAP REVERT', -1, vwap_revert_sell, score_bear, bear_conf)
        _audit_candidate('RETEST', -1, ret_sell, score_bear, bear_conf)
        _audit_candidate('EMA BOUNCE', -1, ema_sell, score_bear, bear_conf)
        _audit_candidate('MOM ENTRY', -1, mom_sell, score_bear, bear_conf)
        _audit_candidate('EARLY SCOUT', -1, scout_sell, score_bear, bear_conf)
        _audit_candidate('RANGE EMA', -1, range_ema_sell, score_bear, bear_conf)
        _audit_candidate('RANGE RETEST', -1, range_ret_sell, score_bear, bear_conf)

    # LONG signals
    if tl_buy and _et_on('TL BREAK'):
        raw_sl = _safe_float(smc.get('upper_tl'), close - atr * sl_atr_mult * profile_mult)
        signal = _build_signal(1, 'TL BREAK', score_bull, bull_conf, raw_sl,
                               min_sl_dist_default, 'trendline')
    elif zone_buy and _et_on('ZONE PULL'):
        raw_sl = _safe_float(smc.get('nearest_demand_bot'), close - atr * sl_atr_mult * profile_mult)
        signal = _build_signal(1, 'ZONE PULL', score_bull, bull_conf, raw_sl,
                               min_sl_dist_default, 'demand_zone')
    elif vwap_revert_buy and score_bull_ok and _et_on('VWAP REVERT'):
        raw_sl = min(float(row['low']) - atr * 0.2, close - atr * sl_atr_mult * 0.75 * profile_mult)
        signal = _build_signal(1, 'VWAP REVERT', score_bull, bull_conf, raw_sl,
                               min_sl_dist_default, 'vwap_reversion')
    elif scout_buy:
        raw_sl = min(float(row['low']) - atr * 0.15, close - atr * sl_atr_mult * 0.55 * profile_mult)
        signal = _build_signal(1, 'EARLY SCOUT', score_bull, bull_conf, raw_sl,
                               min_sl_dist_default, 'early_scout')
        signal['scout_mode'] = True
        signal['position_scale'] = min(
            float(signal.get('position_scale', 1.0) or 1.0),
            float(params.get('early_scout_position_scale', 0.25) or 0.25))
    elif range_ret_buy or (ret_buy and _et_on('RETEST')):
        raw_sl = _safe_float(retest_level, close - atr * sl_atr_mult * profile_mult) - atr * 0.2
        signal = _build_signal(1, 'RETEST', score_bull, bull_conf, raw_sl,
                               min_sl_dist_default, 'retest_level')
        if range_ret_buy:
            signal['range_scalp'] = True
            signal['position_scale'] = min(
                float(signal.get('position_scale', 1.0) or 1.0),
                float(params.get('range_scalp_position_scale', 0.35) or 0.35))
    elif range_ema_buy or (ema_buy and _et_on('EMA BOUNCE')):
        raw_sl = ema21 - atr * 0.2
        signal = _build_signal(1, 'EMA BOUNCE', score_bull, bull_conf, raw_sl,
                               min_sl_dist_default, 'ema21')
        if range_ema_buy:
            signal['range_scalp'] = True
            signal['position_scale'] = min(
                float(signal.get('position_scale', 1.0) or 1.0),
                float(params.get('range_scalp_position_scale', 0.35) or 0.35))
    elif mom_buy and score_bull_ok and _et_on('MOM ENTRY'):
        raw_sl = max(swing_low10, close - atr * sl_atr_mult * profile_mult)
        signal = _build_signal(1, 'MOM ENTRY', score_bull, bull_conf, raw_sl,
                               min_sl_dist_mom, 'swing_low')

    # SHORT signals (only if no LONG signal)
    if signal is None:
        if tl_sell and _et_on('TL BREAK'):
            raw_sl = _safe_float(smc.get('lower_tl'), close + atr * sl_atr_mult * profile_mult)
            signal = _build_signal(-1, 'TL BREAK', score_bear, bear_conf, raw_sl,
                                   min_sl_dist_default, 'trendline')
        elif zone_sell and _et_on('ZONE PULL'):
            raw_sl = _safe_float(smc.get('nearest_supply_top'), close + atr * sl_atr_mult * profile_mult)
            signal = _build_signal(-1, 'ZONE PULL', score_bear, bear_conf, raw_sl,
                                   min_sl_dist_default, 'supply_zone')
        elif vwap_revert_sell and score_bear_ok and _et_on('VWAP REVERT'):
            raw_sl = max(float(row['high']) + atr * 0.2, close + atr * sl_atr_mult * 0.75 * profile_mult)
            signal = _build_signal(-1, 'VWAP REVERT', score_bear, bear_conf, raw_sl,
                                   min_sl_dist_default, 'vwap_reversion')
        elif scout_sell:
            raw_sl = max(float(row['high']) + atr * 0.15, close + atr * sl_atr_mult * 0.55 * profile_mult)
            signal = _build_signal(-1, 'EARLY SCOUT', score_bear, bear_conf, raw_sl,
                                   min_sl_dist_default, 'early_scout')
            signal['scout_mode'] = True
            signal['position_scale'] = min(
                float(signal.get('position_scale', 1.0) or 1.0),
                float(params.get('early_scout_position_scale', 0.25) or 0.25))
        elif range_ret_sell or (ret_sell and _et_on('RETEST')):
            raw_sl = _safe_float(retest_level, close + atr * sl_atr_mult * profile_mult) + atr * 0.2
            signal = _build_signal(-1, 'RETEST', score_bear, bear_conf, raw_sl,
                                   min_sl_dist_default, 'retest_level')
            if range_ret_sell:
                signal['range_scalp'] = True
                signal['position_scale'] = min(
                    float(signal.get('position_scale', 1.0) or 1.0),
                    float(params.get('range_scalp_position_scale', 0.35) or 0.35))
        elif range_ema_sell or (ema_sell and _et_on('EMA BOUNCE')):
            raw_sl = ema21 + atr * 0.2
            signal = _build_signal(-1, 'EMA BOUNCE', score_bear, bear_conf, raw_sl,
                                   min_sl_dist_default, 'ema21')
            if range_ema_sell:
                signal['range_scalp'] = True
                signal['position_scale'] = min(
                    float(signal.get('position_scale', 1.0) or 1.0),
                    float(params.get('range_scalp_position_scale', 0.35) or 0.35))
        elif mom_sell and score_bear_ok and _et_on('MOM ENTRY'):
            raw_sl = min(swing_high10, close + atr * sl_atr_mult * profile_mult)
            signal = _build_signal(-1, 'MOM ENTRY', score_bear, bear_conf, raw_sl,
                                   min_sl_dist_mom, 'swing_high')

    if signal:
        funnel = state.setdefault('last_signal_funnel', {})
        funnel['selected_type'] = str(signal.get('type') or '')
        signal['atr'] = atr
        signal['rsi'] = _safe_float(row.get('rsi14'), 50)
        signal['adx'] = _safe_float(row.get('adx'), 0)
        signal['st'] = 'Bull' if st_bull else 'Bear'
        signal['time'] = str(row.get('date', datetime.now()))
        signal['ist_time'] = ist_time
        # V7.4: attach regime and OI data for downstream use
        signal['regime'] = regime_name
        signal['regime_params'] = regime_params
        if oi_data and isinstance(oi_data, dict):
            signal['oi_directional_score'] = oi_data.get('directional_oi_score', 0)
            signal['oi_bias'] = oi_data.get('oi_bias', 'NEUTRAL')
            signal['put_wall'] = oi_data.get('put_wall', 0)
            signal['call_wall'] = oi_data.get('call_wall', 0)
            signal['oi_valid'] = oi_data.get('oi_valid', True)

        if (
            params.get('require_pcr_validity', True)
            and oi_data and isinstance(oi_data, dict)
            and oi_data.get('oi_valid', True) is False
        ):
            invalid_reason = str(oi_data.get('invalid_reason', 'missing_open_interest') or 'missing_open_interest')
            soft_missing_oi = bool(params.get('paper_mode', False)) and bool(
                params.get('paper_missing_oi_penalty_only', True))
            if soft_missing_oi:
                penalty = float(params.get('missing_oi_score_penalty', 6) or 6)
                signal['score'] = max(0, float(signal.get('score', 0) or 0) - penalty)
                signal['oi_valid'] = False
                signal['oi_missing_penalty'] = penalty
                warnings = list(signal.get('data_warnings') or [])
                warnings.append(f"OI/PCR unavailable: {invalid_reason}; score -{penalty:.0f}")
                signal['data_warnings'] = warnings
                audit = state.setdefault('last_candidate_audit', {})
                blocked = audit.setdefault('blocked', {})
                blocked['missing_oi_soft_penalty'] = int(blocked.get('missing_oi_soft_penalty', 0) or 0) + 1
                if signal['score'] < float(min_score or 0):
                    state['last_entry_block_reason'] = (
                        f"OI/PCR penalty left score {signal['score']:.0f} < {float(min_score or 0):.0f}")
                    signal = None
            else:
                state['last_entry_block_reason'] = (
                    f"OI/PCR invalid: {invalid_reason}")
                signal = None

        if (
            signal
            and params.get('oi_entry_veto_enabled', True)
            and oi_data and isinstance(oi_data, dict)
            and oi_data.get('oi_valid', True) is not False
        ):
            try:
                veto_score = abs(float(params.get('oi_entry_veto_score', 1.5) or 1.5))
                dir_oi_score = float(oi_data.get('directional_oi_score', 0) or 0)
                oi_bias = str(oi_data.get('oi_bias', '') or '').upper()
                pcr_signal = str(oi_data.get('pcr_signal', '') or '').upper()
                pcr_value = float(oi_data.get('pcr', 0) or 0)
                apex_flow = bool(params.get('apex_profile_enabled', True)) and pcr_value > 0
                if apex_flow and signal['direction'] == 1 and pcr_value >= 1.2:
                    state['last_entry_block_reason'] = (
                        f"APEX PCR veto against LONG: PCR={pcr_value:.2f} favors PE/short side")
                    signal = None
                elif apex_flow and signal['direction'] == -1 and pcr_value <= 0.8:
                    state['last_entry_block_reason'] = (
                        f"APEX PCR veto against SHORT: PCR={pcr_value:.2f} favors CE/long side")
                    signal = None
                elif (not apex_flow) and signal['direction'] == 1 and (
                    dir_oi_score <= -veto_score
                    or oi_bias == 'BEARISH'
                    or pcr_signal == 'BEARISH'
                ):
                    state['last_entry_block_reason'] = (
                        f"OI/PCR veto against LONG: score={dir_oi_score:+.1f} "
                        f"bias={oi_bias or pcr_signal or 'UNKNOWN'}")
                    signal = None
                elif (not apex_flow) and signal['direction'] == -1 and (
                    dir_oi_score >= veto_score
                    or oi_bias == 'BULLISH'
                    or pcr_signal == 'BULLISH'
                ):
                    state['last_entry_block_reason'] = (
                        f"OI/PCR veto against SHORT: score={dir_oi_score:+.1f} "
                        f"bias={oi_bias or pcr_signal or 'UNKNOWN'}")
                    signal = None
            except Exception:
                pass

    if signal:
        # Track entry for bias lock
        state['last_entry_dir'] = signal['direction']
        state['last_entry_bar'] = i

    # =====================
    # V9.5: BLOCKED COMBOS FILTER (from WR Lab analysis)
    # =====================
    if signal is not None and _BLOCKED_COMBOS:
        combo_key = (regime_name, signal['type'])
        if combo_key in _BLOCKED_COMBOS:
            signal = None

    # =====================
    # V9.5: REGIME-SPECIFIC SCORE FLOORS (from WR Lab data)
    # BREAKOUT regime: require score >= 65 (all entry types underperform here)
    # TRENDING + MOM ENTRY: require score >= 60 (26% WR at default thresholds)
    # PRE_EXPIRY: require score >= 60 (26-28% WR historically)
    # =====================
    if signal is not None:
        _regime_score_floors = {
            'BREAKOUT': 65,
            'PRE_EXPIRY': 60,
        }
        _regime_type_score_floors = {
            ('TRENDING', 'MOM ENTRY'): 60,
            ('TRENDING', 'EMA BOUNCE'): 65,
        }
        floor = _regime_score_floors.get(regime_name, 0)
        type_floor = _regime_type_score_floors.get((regime_name, signal['type']), 0)
        effective_floor = max(floor, type_floor)
        if effective_floor > 0 and signal['score'] < effective_floor:
            signal = None

    # =====================
    # HIGH-PROBABILITY CONVICTION FILTER (V8.3: 85%+ WR targeting)
    # =====================
    if signal is not None:
        s = signal
        s_score = s['score']
        s_conf = s['conf']
        s_dir = s['direction']

        # V9.4: Conviction tiers — all three tiers allowed
        # EXTREME: score >= 65 AND conf >= 7 AND 2+ strong confirmations
        # HIGH:    score >= 50 AND conf >= 5 AND 1+ strong confirmations
        # MEDIUM:  score >= 45 AND conf >= 3 (NO strong confirms needed)
        # LOW:     anything below (BLOCKED)

        strong_confirms = 0
        if s_dir == 1:
            if st_bull and trama_bull: strong_confirms += 1
            if htf_ema_bull and di_plus > di_minus: strong_confirms += 1
            if macd_accel_bull and vol_spike: strong_confirms += 1
            if near_demand and in_discount: strong_confirms += 1
            if mom_override_bull: strong_confirms += 1
        else:
            if st_bear and trama_bear: strong_confirms += 1
            if htf_ema_bear and di_minus > di_plus: strong_confirms += 1
            if macd_accel_bear and vol_spike: strong_confirms += 1
            if near_supply and in_premium: strong_confirms += 1
            if mom_override_bear: strong_confirms += 1

        # V9.4: Three conviction tiers — relaxed thresholds for more trades
        if s_score >= 65 and s_conf >= 7 and strong_confirms >= 2:
            s['conviction'] = 'EXTREME'
            s['position_scale'] = min(float(s.get('position_scale', 1.0) or 1.0), 1.0)  # Full size cap
        elif s_score >= 50 and s_conf >= 5 and strong_confirms >= 1:
            s['conviction'] = 'HIGH'
            s['position_scale'] = min(float(s.get('position_scale', 1.0) or 1.0), 0.75)  # 75% size cap
        elif s_score >= 45 and s_conf >= 3:
            s['conviction'] = 'MEDIUM'
            s['position_scale'] = min(float(s.get('position_scale', 1.0) or 1.0), 0.5)   # 50% size cap
        else:
            # BLOCK — below MEDIUM conviction
            logger.debug(f"Signal BLOCKED by conviction filter: score={s_score}, conf={s_conf}, "
                         f"strong={strong_confirms} (need MEDIUM or higher)")
            signal = None

        # V9.4: Simplified filters — removed time-of-day and regime conviction blocks
        if signal is not None:
            # 1. IV filter: block option buys when IV > 90th percentile
            iv_pct_val = 50
            try:
                if regime and isinstance(regime, dict):
                    iv_pct_val = regime.get('iv_pct', 50)
            except:
                pass
            if iv_pct_val > 90 and signal.get('conviction') != 'EXTREME':
                signal = None

            # 2. Consecutive loss protection: after 5 losses require HIGH+ (V9.4: was 3)
            if signal is not None and consec_losses >= 5:
                if signal.get('conviction') not in ('HIGH', 'EXTREME'):
                    signal = None

            # 3. High-precision mode: only allow the historical best-performing
            # setup family. This is intentionally narrow and should be judged
            # by trade count as well as WR.
            if signal is not None and params.get('high_precision_mode', True):
                allowed_types = {str(t).upper() for t in (params.get('precision_entry_types') or ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL'])}
                allowed_regimes = {str(r).upper() for r in (params.get('precision_regimes') or ['TRENDING', 'BREAKOUT'])}
                allowed_convs = {str(c).upper() for c in (params.get('precision_convictions') or ['HIGH', 'EXTREME'])}
                is_mcx_inst = bool(INSTRUMENTS.get(inst_name, {}).get('is_mcx', False))
                if is_mcx_inst:
                    start_hhmm = int(params.get('precision_mcx_start_hhmm',
                                                params.get('precision_start_hhmm', 900)) or 900)
                    end_hhmm = int(params.get('precision_mcx_end_hhmm',
                                              params.get('precision_end_hhmm', 2300)) or 2300)
                else:
                    start_hhmm = int(params.get('precision_start_hhmm', 930) or 930)
                    end_hhmm = int(params.get('precision_end_hhmm', 1520) or 1520)
                min_p_score = float(params.get('precision_min_score', 45) or 45)
                min_p_conf = float(params.get('precision_min_conf', 5) or 5)
                precision_time_ok = bool(start_hhmm <= ist_time <= end_hhmm)
                is_scout_signal = bool(signal.get('scout_mode'))
                is_range_scalp_signal = bool(signal.get('range_scalp'))
                precision_override_ok = False
                if is_scout_signal:
                    precision_override_ok = bool(
                        precision_time_ok
                        and float(signal.get('score', 0) or 0) >= float(params.get('early_scout_min_score', 58) or 58)
                        and float(signal.get('conf', 0) or 0) >= float(params.get('early_scout_min_conf', 3) or 3)
                    )
                elif is_range_scalp_signal:
                    precision_override_ok = bool(
                        precision_time_ok
                        and str(regime_name).upper() in {
                            str(x).upper() for x in (
                                params.get('range_scalp_regimes')
                                or ['RANGING', 'RANGE_LOW', 'VOLATILE', 'RANGE_HIGH']
                            )
                        }
                        and float(signal.get('score', 0) or 0) >= float(params.get('range_scalp_min_score', 62) or 62)
                        and float(signal.get('conf', 0) or 0) >= float(params.get('range_scalp_min_conf', 4) or 4)
                    )
                precision_failed = (
                    str(signal.get('type', '')).upper() not in allowed_types
                    or str(regime_name).upper() not in allowed_regimes
                    or str(signal.get('conviction', '')).upper() not in allowed_convs
                    or not precision_time_ok
                    or float(signal.get('score', 0) or 0) < min_p_score
                    or float(signal.get('conf', 0) or 0) < min_p_conf
                )
                if precision_failed and not precision_override_ok:
                    state['last_entry_block_reason'] = (
                        "Precision gate: needs APEX-enabled entry type, TRENDING/BREAKOUT, "
                        "HIGH/EXTREME conviction, and valid session timing")
                    state.setdefault('last_signal_funnel', {})['last_block'] = 'precision_gate'
                    signal = None
                elif signal is not None:
                    state.setdefault('last_signal_funnel', {})['precision_pass'] = 1

            # 4. APEX 9-layer confidence gate. This translates the uploaded
            # BankNifty/MCX skill into the data UIMP has at signal time. Broker-
            # dependent gates such as VIX, DTE, delta and live limit-order entry
            # are enforced later in _execute_entry().
            if signal is not None and params.get('apex_profile_enabled', True):
                def _phase(hhmm):
                    if INSTRUMENTS.get(inst_name, {}).get('is_mcx', False):
                        if 900 <= hhmm <= 1130:
                            return 'MCX_MORNING'
                        if 1130 < hhmm < 1600:
                            return 'MCX_AFTERNOON'
                        if 1600 <= hhmm < 1730:
                            return 'MCX_US_PREMARKET'
                        if 1730 <= hhmm <= 2030:
                            return 'MCX_US_PRIME'
                        if 2030 < hhmm < 2300:
                            return 'MCX_LATE'
                        if 2300 <= hhmm <= 2330:
                            return 'CLOSE_RISK'
                        return 'OFF_SESSION'
                    if 915 <= hhmm < 930:
                        return 'BLACKOUT'
                    if 930 <= hhmm <= 1130:
                        return 'DISCOVERY'
                    if 1130 < hhmm < 1330:
                        return 'CAUTION'
                    if 1330 <= hhmm < 1520:
                        return 'POWER_HOUR'
                    if 1520 <= hhmm <= 1530:
                        return 'CLOSE_RISK'
                    return 'OFF_SESSION'

                def _flow_points(direction):
                    if not (oi_data and isinstance(oi_data, dict)):
                        return 3, ['OI/PCR missing']
                    if oi_data.get('oi_valid', True) is False:
                        return 0, ['OI/PCR invalid']
                    pcr = _safe_float(oi_data.get('pcr'), 0.0)
                    pts = 0
                    notes = []
                    if pcr <= 0:
                        return 3, ['PCR unavailable']
                    if direction == 1:
                        if pcr < 0.5:
                            pts = 10
                        elif pcr < 0.8:
                            pts = 8
                        elif pcr < 1.0:
                            pts = 4
                        if oi_data.get('near_put_wall'):
                            pts = min(10, pts + 2)
                    else:
                        if pcr > 1.5:
                            pts = 10
                        elif pcr > 1.2:
                            pts = 8
                        elif pcr > 1.0:
                            pts = 4
                        if oi_data.get('near_call_wall'):
                            pts = min(10, pts + 2)
                    if pts <= 0:
                        notes.append(f"PCR {pcr:.2f} not aligned")
                    return pts, notes

                def _apex_threshold(regime_key, phase_name, entry_type):
                    thresholds = {
                        'TRENDING': 68,
                        'BREAKOUT': 75,
                        'RANGING': 80,
                        'RANGE_LOW': 80,
                        'VOLATILE': 82,
                        'RANGE_HIGH': 82,
                        'PRE_EXPIRY': 85,
                        'EVENT': 85,
                        'PANIC': 999,
                    }
                    custom = params.get('apex_regime_thresholds', None)
                    if isinstance(custom, dict):
                        for key, value in custom.items():
                            try:
                                thresholds[str(key).upper()] = float(value)
                            except Exception:
                                pass
                    base = float(thresholds.get(str(regime_key or 'RANGING').upper(),
                                                params.get('apex_min_confidence', 68) or 68))
                    if phase_name == 'CAUTION':
                        base = max(base + 8.0, float(params.get('apex_midday_min_score', 80) or 80))
                    if str(entry_type or '').upper() == 'VWAP REVERT':
                        base = max(60.0, base - 5.0)
                    if str(entry_type or '').upper() == 'EARLY SCOUT':
                        base = max(55.0, float(params.get('early_scout_apex_min', 58) or 58))
                    if str(entry_type or '').upper() in {'RETEST', 'EMA BOUNCE'}:
                        base = min(base, float(params.get('range_scalp_apex_min', 62) or 62))
                    return int(round(base))

                direction = int(signal.get('direction', 0) or 0)
                is_long = direction == 1
                phase = _phase(int(ist_time))
                apex_missing = []
                apex_breakdown = {}

                if phase in ('BLACKOUT', 'CLOSE_RISK', 'OFF_SESSION'):
                    state['last_entry_block_reason'] = f"APEX pre-flight: {phase} session block"
                    signal = None
                elif int(consec_losses or 0) >= int(params.get('apex_loss_streak_cooldown', 3) or 3):
                    state['last_entry_block_reason'] = "APEX pre-flight: 3-loss cooldown active"
                    signal = None

                if signal is not None and phase == 'CAUTION':
                    required_mid_score = float(params.get('apex_midday_min_score', 80) or 80)
                    if float(signal.get('score', 0) or 0) < required_mid_score:
                        state['last_entry_block_reason'] = (
                            f"APEX caution window: score {signal.get('score', 0)} "
                            f"< {required_mid_score:.0f}")
                        signal = None
                    else:
                        signal['position_scale'] = min(
                            float(signal.get('position_scale', 1.0) or 1.0),
                            float(params.get('apex_midday_size_mult', 0.5) or 0.5))

                if signal is not None:
                    if regime_name in ('TRENDING', 'BREAKOUT'):
                        regime_pts = 20
                    elif regime_name in ('RANGING', 'VOLATILE', 'PRE_EXPIRY'):
                        regime_pts = 10
                    else:
                        regime_pts = 0
                        apex_missing.append(f"regime={regime_name}")
                    apex_breakdown['regime'] = regime_pts

                    htf_full = bool(htf_gate_bull if is_long else htf_gate_bear)
                    htf_partial = bool(
                        (htf_ema_bull or htf_price_bull or htf_rsi_bull)
                        if is_long else
                        (htf_ema_bear or htf_price_bear or htf_rsi_bear)
                    )
                    mtf_pts = 15 if htf_full else (8 if htf_partial else 0)
                    if mtf_pts == 0:
                        apex_missing.append("multi-TF alignment")
                    apex_breakdown['multi_tf'] = mtf_pts

                    fvg_ok = _safe_bool(row.get('fvg_bull', False)) if is_long else _safe_bool(row.get('fvg_bear', False))
                    zone_ok = bool(near_demand if is_long else near_supply)
                    tl_ok = bool(bull_tl_break if is_long else bear_tl_break)
                    mom_ok = bool(mom_override_bull if is_long else mom_override_bear)
                    if tl_ok and (fvg_ok or zone_ok):
                        smc_pts = 15
                    elif tl_ok or fvg_ok or zone_ok or mom_ok:
                        smc_pts = 9
                    else:
                        smc_pts = 4
                        apex_missing.append("SMC sweep/MSB/FVG quality")
                    apex_breakdown['smc'] = smc_pts

                    candle_dir_ok = bool(is_bull if is_long else is_bear)
                    if vol_spike and candle_dir_ok:
                        vol_pts = 10
                    elif body_ratio >= 0.6:
                        vol_pts = 5
                    else:
                        vol_pts = 0
                        apex_missing.append("volume confirmation")
                    apex_breakdown['volume'] = vol_pts

                    flow_pts, flow_notes = _flow_points(direction)
                    apex_missing.extend(flow_notes)
                    apex_breakdown['oi_pcr'] = flow_pts

                    pd_ok = bool(in_discount if is_long else in_premium)
                    if pd_ok and zone_ok:
                        ote_pts = 10
                    elif pd_ok or zone_ok:
                        ote_pts = 5
                    else:
                        ote_pts = 0
                        apex_missing.append("OTE/premium-discount zone")
                    apex_breakdown['ote_zone'] = ote_pts

                    vwap_ok = close >= vwap if is_long else close <= vwap
                    avwap_ok = close >= avwap_weekly if is_long else close <= avwap_weekly
                    if params.get('apex_avwap_enabled', True) and vwap_ok and avwap_ok:
                        vwap_pts = 8
                    elif vwap_ok or (params.get('apex_avwap_enabled', True) and avwap_ok) or near_poc:
                        vwap_pts = 4
                    else:
                        vwap_pts = 0
                    if not vwap_ok:
                        apex_missing.append("VWAP alignment")
                    apex_breakdown['vwap_profile'] = vwap_pts

                    sess_pts = 5 if phase in (
                        'DISCOVERY', 'POWER_HOUR', 'MCX_MORNING', 'MCX_US_PRIME'
                    ) else 3
                    apex_breakdown['session'] = sess_pts
                    apex_breakdown['order_block'] = 3 if zone_ok else 0
                    apex_breakdown['iv_skew_sector_proxy'] = 2

                    modifiers = 0
                    if int(consec_losses or 0) >= 2:
                        modifiers -= 10
                    if zone_ok and fvg_ok:
                        modifiers += 5
                    if str(signal.get('type', '')).upper() == 'VWAP REVERT' and near_poc:
                        modifiers += 3
                    apex_breakdown['modifiers'] = modifiers

                    apex_total = sum(apex_breakdown.values())
                    apex_total = max(0, min(100, int(round(apex_total))))
                    signal['apex_score'] = apex_total
                    signal['apex_breakdown'] = apex_breakdown
                    signal['apex_session_phase'] = phase
                    signal['apex_missing'] = apex_missing[:8]

                    min_apex = _apex_threshold(regime_name, phase, signal.get('type'))
                    signal['apex_threshold'] = min_apex
                    if apex_total < min_apex:
                        missing_txt = ', '.join(apex_missing[:4]) or 'insufficient cascade score'
                        state['last_entry_block_reason'] = (
                            f"APEX confidence {apex_total}/100 < {min_apex}: {missing_txt}")
                        state.setdefault('last_signal_funnel', {})['last_block'] = 'apex_confidence'
                        signal = None
                    elif str(signal.get('type', '')).upper() == 'ZONE PULL':
                        zone_min = int(params.get('apex_zone_pull_min_confidence', 72) or 72)
                        if apex_total < zone_min:
                            state['last_entry_block_reason'] = (
                                f"APEX zone/FVG pullback confidence {apex_total}/100 < {zone_min}")
                            state.setdefault('last_signal_funnel', {})['last_block'] = 'apex_zone_pull'
                            signal = None
                    if signal is not None:
                        state.setdefault('last_signal_funnel', {})['apex_pass'] = 1

    return signal


# ============================================================================
# ORDER MANAGEMENT
# ============================================================================

class OrderManager:
    """Manages Fyers orders for option trading."""

    def __init__(self, fyers, paper_mode=False, broker_adapter=None):
        self.fyers = fyers
        self.paper = paper_mode
        self.broker_adapter = broker_adapter
        if self.paper and self.broker_adapter is None:
            try:
                from uimp_core.execution.broker.paper import PaperBroker as _PaperBroker
                self.broker_adapter = _PaperBroker()
            except Exception:
                self.broker_adapter = None
        self.active_orders = {}  # order_id -> order_details
        self.position = None  # Current position details
        self.last_error = None
        self.last_response = None

    @staticmethod
    def _broker_error_text(resp):
        if isinstance(resp, dict):
            message = resp.get('message') or resp.get('msg') or resp.get('error')
            code = resp.get('code')
            if message and code is not None:
                return f"{message} (code {code})"
            if message:
                return str(message)
            return str(resp)
        return str(resp or 'Broker returned an empty response')

    @staticmethod
    def _adapter_side(side):
        from uimp_core.execution.broker.base import Side as _Side
        return _Side.BUY if int(side or 0) >= 1 else _Side.SELL

    @staticmethod
    def _adapter_rejected(result) -> bool:
        try:
            from uimp_core.execution.broker.base import OrderStatus as _OrderStatus
            return result is None or result.status == _OrderStatus.REJECTED
        except Exception:
            return result is None

    def _adapter_set_ltp(self, symbol, price) -> None:
        if self.broker_adapter is None or not hasattr(self.broker_adapter, "set_ltp"):
            return
        try:
            self.broker_adapter.set_ltp(symbol, float(price or 0))
        except Exception:
            pass

    def place_entry_order(self, option_symbol, qty, side, price=0,
                          order_type='MARKET', limit_buffer_pct=0.0):
        """
        Place entry order.
        side: 1=BUY, -1=SELL
        For options: we always BUY (CE for long, PE for short)

        Captures order-quality metadata in self.order_meta[order_id]:
            expected_price, placed_at, filled_at, fill_price, time_to_fill_ms, mode.
        """
        if not hasattr(self, 'order_meta'):
            self.order_meta = {}
        self.last_error = None
        self.last_response = None
        fyers_side = 1 if side >= 1 else -1  # 1=BUY, -1=SELL
        side_str = "BUY" if fyers_side == 1 else "SELL"
        placed_at = datetime.now()
        use_limit = str(order_type or '').upper() in ('LIMIT', 'LMT') and float(price or 0) > 0
        limit_price = 0.0
        if use_limit:
            buffer = max(0.0, float(limit_buffer_pct or 0.0)) / 100.0
            px = float(price or 0)
            limit_price = px * (1.0 + buffer) if fyers_side == 1 else px * (1.0 - buffer)
        order_data = {
            "symbol": option_symbol,
            "qty": qty,
            "type": 1 if use_limit else 2,
            "side": fyers_side,
            "productType": "INTRADAY",
            "limitPrice": round(limit_price, 2) if use_limit else 0,
            "stopPrice": 0,
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
        }

        if self.paper:
            if self.broker_adapter is not None:
                try:
                    self._adapter_set_ltp(option_symbol, price)
                    result = self.broker_adapter.place_market_order(
                        option_symbol, int(qty), self._adapter_side(fyers_side), tag="entry")
                    self.last_response = result.raw_response if result is not None else None
                    if self._adapter_rejected(result):
                        self.last_error = getattr(result, "reject_reason", "") or "Paper entry rejected"
                        logger.error(f"[PAPER] Entry order failed: {self.last_error}")
                        return None
                    order_id = result.order_id
                    fill_price = float(result.fill_price or price or 0)
                except Exception as e:
                    self.last_error = f"Paper entry adapter exception: {e}"
                    logger.error(self.last_error)
                    return None
            else:
                order_id = f"PAPER_{datetime.now().strftime('%H%M%S')}_{option_symbol[-7:]}"
                fill_price = float(price or 0)
            label = f"LIMIT {limit_price:.2f}" if use_limit else "MARKET"
            logger.info(f"[PAPER] Entry order: {side_str} {qty} {option_symbol} @ {label}")
            # Paper: zero broker latency; simulated fill = expected (realistic_mode adds
            # cost separately). Slippage points stay 0 unless trader injects a sim.
            self.order_meta[order_id] = {
                'symbol': option_symbol, 'qty': qty, 'side': side_str,
                'expected_price': float(price or 0),
                'order_type': 'LIMIT' if use_limit else 'MARKET',
                'limit_price': round(limit_price, 2) if use_limit else 0,
                'placed_at': placed_at.isoformat(),
                'filled_at': placed_at.isoformat(),
                'fill_price': fill_price,
                'time_to_fill_ms': 0,
                'slippage_pts': abs(fill_price - float(price or 0)) if float(price or 0) > 0 else 0.0,
                'mode': 'PAPER',
            }
            return order_id

        try:
            resp = self.fyers.place_order(data=order_data)
            self.last_response = resp
            if isinstance(resp, dict) and resp.get('s') == 'ok':
                order_id = resp.get('id', 'unknown')
                label = f"LIMIT {limit_price:.2f}" if use_limit else "MARKET"
                logger.info(f"Entry order placed: {order_id} | {side_str} {qty} {option_symbol} @ {label}")
                self.order_meta[order_id] = {
                    'symbol': option_symbol, 'qty': qty, 'side': side_str,
                    'expected_price': float(price or 0),
                    'order_type': 'LIMIT' if use_limit else 'MARKET',
                    'limit_price': round(limit_price, 2) if use_limit else 0,
                    'placed_at': placed_at.isoformat(),
                    'filled_at': None, 'fill_price': None,
                    'time_to_fill_ms': None,
                    'mode': 'REAL',
                }
                return order_id
            else:
                self.last_error = self._broker_error_text(resp)
                logger.error(f"Entry order failed: {self.last_error} | {resp}")
                return None
        except Exception as e:
            self.last_error = f"Entry order exception: {e}"
            self.last_response = None
            logger.error(self.last_error)
            return None

    def mark_filled(self, order_id, fill_price, fill_at=None):
        """Mark an entry order as filled with realized fill price. Computes time_to_fill_ms.
        Returns the meta dict (with slippage_pts) or None if unknown.
        """
        if not hasattr(self, 'order_meta') or order_id not in self.order_meta:
            return None
        meta = self.order_meta[order_id]
        fa = fill_at or datetime.now()
        try:
            placed = datetime.fromisoformat(meta['placed_at'])
            meta['time_to_fill_ms'] = int((fa - placed).total_seconds() * 1000)
        except Exception:
            meta['time_to_fill_ms'] = 0
        meta['fill_price'] = float(fill_price or 0)
        meta['filled_at'] = fa.isoformat()
        exp = float(meta.get('expected_price') or 0)
        meta['slippage_pts'] = abs(meta['fill_price'] - exp) if (exp > 0 and meta['fill_price'] > 0) else 0
        return meta

    def poll_fill(self, order_id, max_wait_s=8, _event_callback=None):
        """Poll the Fyers orderbook (REAL mode only) until the entry order is confirmed filled,
        then call mark_filled() with the actual traded price.

        This runs in a background daemon thread so it never blocks the trading loop.
        _event_callback: optional callable(order_id, meta) invoked after fill is confirmed —
            used by LiveTrader to fire a record_order_event('FILLED', ...) entry.

        Fyers order status codes:
            1=Pending  2=Filled  3=Rejected  5=Cancelled  6=Expired
        """
        if self.paper or not self.fyers:
            return None
        import time as _time
        deadline = _time.time() + float(max_wait_s)
        while _time.time() < deadline:
            try:
                book = self.get_orderbook()
                for o in book:
                    if str(o.get('id', '')) == str(order_id):
                        status = int(o.get('status', 0))
                        if status == 2:  # FILLED
                            fill_p = float(o.get('tradedPrice', 0) or 0)
                            fill_qty = int(o.get('filledQty', 0) or 0)
                            fill_at = datetime.now()
                            meta = self.mark_filled(order_id, fill_p, fill_at=fill_at)
                            logger.info(
                                f"[FILL CONFIRMED] order={order_id} "
                                f"fill=₹{fill_p:.2f} qty={fill_qty} "
                                f"slip={meta.get('slippage_pts', 0):.2f}pts "
                                f"ttf={meta.get('time_to_fill_ms', 0)}ms"
                            )
                            if _event_callback:
                                try:
                                    _event_callback(order_id, meta)
                                except Exception:
                                    pass
                            return meta
                        elif status in (3, 5, 6):  # rejected/cancelled/expired
                            logger.warning(f"[FILL POLL] order={order_id} terminal status={status}")
                            return None
            except Exception as _e:
                logger.debug(f"[FILL POLL] orderbook error: {_e}")
            _time.sleep(1)
        logger.warning(f"[FILL POLL] timed out after {max_wait_s}s for order={order_id}")
        return None

    def place_sl_order(self, option_symbol, qty, trigger_price, side=-1,
                       order_type='SL-L', limit_buffer_pct=2.0):
        """Place stop-loss exit order with optional SL-L price protection."""
        side = 1 if side >= 1 else -1
        trigger = round(float(trigger_price or 0), 2)
        use_sl_limit = str(order_type or '').upper() in ('SL-L', 'SLL', 'SL_LIMIT')
        # For very low option premiums, SL-L can miss fills too easily; use SL-M.
        if trigger < 5:
            use_sl_limit = False
        if use_sl_limit:
            buffer = max(0.1, float(limit_buffer_pct or 2.0)) / 100.0
            limit_price = trigger * (1.0 - buffer) if side < 0 else trigger * (1.0 + buffer)
            order_code = 3
            label = 'SL-L'
        else:
            limit_price = 0
            order_code = 4
            label = 'SL-M'
        order_data = {
            "symbol": option_symbol,
            "qty": qty,
            "type": order_code,
            "side": side,
            "productType": "INTRADAY",
            "limitPrice": round(limit_price, 2) if use_sl_limit else 0,
            "stopPrice": trigger,
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
        }

        if self.paper:
            if self.broker_adapter is not None:
                try:
                    adapter_side = self._adapter_side(side)
                    if use_sl_limit and hasattr(self.broker_adapter, "place_sl_limit_order"):
                        result = self.broker_adapter.place_sl_limit_order(
                            option_symbol, int(qty), adapter_side, trigger, round(limit_price, 2),
                            tag="stop_loss")
                    else:
                        result = self.broker_adapter.place_sl_order(
                            option_symbol, int(qty), adapter_side, trigger, tag="stop_loss")
                    self.last_response = result.raw_response if result is not None else None
                    if self._adapter_rejected(result):
                        self.last_error = getattr(result, "reject_reason", "") or "Paper SL rejected"
                        logger.error(f"[PAPER] SL order failed: {self.last_error}")
                        return None
                    order_id = result.order_id
                except Exception as e:
                    self.last_error = f"Paper SL adapter exception: {e}"
                    logger.error(self.last_error)
                    return None
            else:
                order_id = f"PAPER_SL_{datetime.now().strftime('%H%M%S')}"
            logger.info(f"[PAPER] {label} order: {'BUY' if side > 0 else 'SELL'} "
                        f"{qty} {option_symbol} @ trigger ₹{trigger:.2f}")
            self.active_orders[order_id] = {
                'type': 'SL', 'symbol': option_symbol, 'order_type': label,
                'side': side, 'limit_buffer_pct': limit_buffer_pct}
            return order_id

        try:
            resp = self.fyers.place_order(data=order_data)
            if resp.get('s') == 'ok':
                order_id = resp.get('id', 'unknown')
                logger.info(f"{label} order placed: {order_id} | trigger ₹{trigger:.2f}")
                self.active_orders[order_id] = {
                    'type': 'SL', 'symbol': option_symbol, 'order_type': label,
                    'side': side, 'limit_buffer_pct': limit_buffer_pct}
                return order_id
            else:
                logger.error(f"SL order failed: {resp}")
                return None
        except Exception as e:
            logger.error(f"SL order exception: {e}")
            return None

    def place_tp_order(self, option_symbol, qty, limit_price):
        """Place limit order for take profit."""
        order_data = {
            "symbol": option_symbol,
            "qty": qty,
            "type": 1,  # Limit order
            "side": -1,  # SELL to exit
            "productType": "INTRADAY",
            "limitPrice": round(limit_price, 2),
            "stopPrice": 0,
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
        }

        if self.paper:
            if self.broker_adapter is not None:
                try:
                    result = self.broker_adapter.place_limit_order(
                        option_symbol, int(qty), self._adapter_side(-1), float(limit_price or 0),
                        tag="take_profit")
                    self.last_response = result.raw_response if result is not None else None
                    if self._adapter_rejected(result):
                        self.last_error = getattr(result, "reject_reason", "") or "Paper TP rejected"
                        logger.error(f"[PAPER] TP order failed: {self.last_error}")
                        return None
                    order_id = result.order_id
                except Exception as e:
                    self.last_error = f"Paper TP adapter exception: {e}"
                    logger.error(self.last_error)
                    return None
            else:
                order_id = f"PAPER_TP_{datetime.now().strftime('%H%M%S')}"
            logger.info(f"[PAPER] TP order: SELL {qty} {option_symbol} @ ₹{limit_price:.2f}")
            self.active_orders[order_id] = {'type': 'TP', 'symbol': option_symbol}
            return order_id

        try:
            resp = self.fyers.place_order(data=order_data)
            if resp.get('s') == 'ok':
                order_id = resp.get('id', 'unknown')
                logger.info(f"TP order placed: {order_id} | limit ₹{limit_price:.2f}")
                self.active_orders[order_id] = {'type': 'TP', 'symbol': option_symbol}
                return order_id
            else:
                logger.error(f"TP order failed: {resp}")
                return None
        except Exception as e:
            logger.error(f"TP order exception: {e}")
            return None

    def modify_sl(self, order_id, new_trigger_price):
        """Modify existing SL order to trail."""
        if self.paper:
            logger.info(f"[PAPER] Modify SL {order_id} -> trigger ₹{new_trigger_price:.2f}")
            if self.broker_adapter is not None:
                return self.broker_adapter.modify_sl_order(order_id, float(new_trigger_price or 0))
            return True

        try:
            active = self.active_orders.get(order_id, {}) if isinstance(self.active_orders, dict) else {}
            label = active.get('order_type', 'SL-M')
            side = 1 if int(active.get('side', -1) or -1) >= 1 else -1
            trigger = round(float(new_trigger_price or 0), 2)
            data = {
                "id": order_id,
                "type": 3 if label == 'SL-L' and trigger >= 5 else 4,
                "stopPrice": trigger,
            }
            if data["type"] == 3:
                buffer = max(0.1, float(active.get('limit_buffer_pct', 2.0) or 2.0)) / 100.0
                data["limitPrice"] = round(
                    trigger * (1.0 - buffer) if side < 0 else trigger * (1.0 + buffer), 2)
            resp = self.fyers.modify_order(data=data)
            if resp.get('s') == 'ok':
                logger.info(f"SL modified: {order_id} -> ₹{new_trigger_price:.2f}")
                return True
            else:
                logger.warning(f"SL modify failed: {resp}")
                return False
        except Exception as e:
            logger.error(f"SL modify exception: {e}")
            return False

    def cancel_order(self, order_id):
        """Cancel an active order."""
        if self.paper:
            logger.info(f"[PAPER] Cancel order {order_id}")
            if self.broker_adapter is not None:
                ok = self.broker_adapter.cancel_order(order_id)
                if ok:
                    self.active_orders.pop(order_id, None)
                return ok
            return True
        try:
            resp = self.fyers.cancel_order(data={"id": order_id})
            if resp.get('s') == 'ok':
                logger.info(f"Order cancelled: {order_id}")
                return True
            else:
                logger.warning(f"Cancel failed: {resp}")
                return False
        except Exception as e:
            logger.error(f"Cancel exception: {e}")
            return False

    def exit_all(self, option_symbol, qty):
        """Emergency exit — sell all at market."""
        order_data = {
            "symbol": option_symbol,
            "qty": qty,
            "type": 2,  # Market
            "side": -1,  # SELL
            "productType": "INTRADAY",
            "limitPrice": 0,
            "stopPrice": 0,
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
        }

        if self.paper:
            logger.info(f"[PAPER] EXIT ALL: SELL {qty} {option_symbol} @ MARKET")
            if self.broker_adapter is not None:
                try:
                    for oid in list(self.active_orders.keys()):
                        self.cancel_order(oid)
                    self.active_orders.clear()
                    result = self.broker_adapter.place_market_order(
                        option_symbol, int(qty), self._adapter_side(-1), tag="exit_all")
                    self.last_response = result.raw_response if result is not None else None
                    if self._adapter_rejected(result):
                        self.last_error = getattr(result, "reject_reason", "") or "Paper exit rejected"
                        return False
                    return True
                except Exception as e:
                    self.last_error = f"Paper exit adapter exception: {e}"
                    logger.error(self.last_error)
                    return False
            return True

        try:
            # Cancel all pending orders first
            for oid in list(self.active_orders.keys()):
                self.cancel_order(oid)
            self.active_orders.clear()

            resp = self.fyers.place_order(data=order_data)
            if resp.get('s') == 'ok':
                logger.info(f"EXIT ALL executed for {option_symbol}")
                return True
            else:
                logger.error(f"EXIT ALL failed: {resp}")
                return False
        except Exception as e:
            logger.error(f"EXIT ALL exception: {e}")
            return False

    def get_positions(self):
        """Fetch current positions from Fyers."""
        if self.paper:
            if self.broker_adapter is not None:
                return self.broker_adapter.get_positions()
            return []
        try:
            resp = self.fyers.positions()
            if resp.get('s') == 'ok':
                return resp.get('netPositions', [])
            return []
        except Exception as e:
            logger.error(f"Positions fetch error: {e}")
            return []

    def get_orderbook(self):
        """Fetch order book to check order status."""
        if self.paper:
            return []
        try:
            resp = self.fyers.orderbook()
            if resp.get('s') == 'ok':
                return resp.get('orderBook', [])
            return []
        except Exception as e:
            logger.error(f"Orderbook fetch error: {e}")
            return []


# ============================================================================
# CSV TRADE LOG
# ============================================================================

class TradeLogger:
    """Logs trades to CSV for analysis."""

    def __init__(self, inst_name):
        today = date.today().strftime("%Y-%m-%d")
        self.csv_path = os.path.join(LOG_DIR, f"uimp_live_{inst_name}_{today}.csv")
        self.state_path = os.path.join(LOG_DIR, f"uimp_live_state_{today}.json")
        self.trades = []
        self._logged_trade_keys: set = set()  # FIX QW-13: dedup guard — prevents duplicate CSV rows

        # SQLite secondary sink — imported lazily so the module still runs
        # if uimp_core is not on sys.path yet (incremental adoption).
        self._trade_db = None
        try:
            from pathlib import Path as _Path
            from uimp_core.state.trade_db import TradeDB as _TradeDB
            _db_path = _Path(LOG_DIR) / 'trades.db'
            self._trade_db = _TradeDB(_db_path)
        except Exception:
            pass  # graceful — CSV is still the primary

        # Write header if file doesn't exist
        # Token-compact column names (see ARCHITECTURE.md for full key)
        # ts=timestamp inst=instrument dir=direction et=entry_type sym=option_symbol
        # stk=strike ot=opt_type d=delta ep=entry_price sl=sl_price t1=tp1 t2=tp2
        # xp=exit_price xr=exit_reason gp=gross_pnl ch=charges np=net_pnl
        # pp=pnl_pct sc=score cf=confluence rsi adx atr st=st_dir
        # se=spot_entry sx=spot_exit bh=bars_held
        if not os.path.exists(self.csv_path):
            with open(self.csv_path, 'w') as f:
                # mode = PAPER/REAL · slip = abs slippage points (expected vs fill)
                # ttf = time-to-fill in milliseconds
                # capital = ₹ deployed for this trade  · cap_pct = % of configured capital
                # cap_total = configured account capital (snapshot at entry)
                f.write("entry_time,exit_time,inst,dir,et,sym,stk,ot,d,"
                        "ep,sl_init,sl_final,t1,t2,"
                        "xp,xr,gp,ch,np,pp,sc,cf,rsi,adx,atr,st,"
                        "se,sx,bh,lots,qty,capital,cap_pct,cap_total,"
                        "mode,slip,ttf\n")

    def log_entry(self, trade):
        """Log trade entry."""
        self.trades.append(trade)
        self._save_state()

    # Short instrument names for CSV (matches feed log)
    _INST_CSV = {
        'NIFTY': 'NF', 'BANKNIFTY': 'BN', 'SENSEX': 'SX',
        'CRUDEOILM': 'CO', 'NATGASM': 'NG',
    }
    # Short exit reason codes
    _XR_CSV = {
        'ST_FLIP': 'STF', 'STALE': 'STL', 'SESSION_END': 'SND',
        'EXHAUST': 'EXH', 'SL': 'SL', 'TP1': 'T1', 'TP2': 'T2',
        'MANUAL_STOP': 'MAN', 'CIRCUIT_BREAKER': 'CB',
        'REVERSAL_EXIT': 'REV',
    }
    # Short entry type codes
    _ET_CSV = {
        'TL BREAK': 'TLB', 'ZONE PULL': 'ZP', 'RETEST': 'RET',
        'EMA BOUNCE': 'EMB', 'MOM ENTRY': 'MOM',
    }

    def log_exit(self, trade):
        """Log trade exit to CSV with full details.
        FIX QW-13: Dedup guard prevents duplicate rows when _execute_exit() is called twice.
        """
        # Build a stable key from entry_time + instrument + entry_type
        _key = (trade.get('entry_time', ''), trade.get('instrument', ''), trade.get('entry_type', ''))
        if _key in self._logged_trade_keys:
            logger.warning("log_exit: duplicate trade suppressed: %s", _key)
            return
        self._logged_trade_keys.add(_key)
        inst = trade.get('instrument', '')

        # Format entry/exit time for CSV — KEEP THE DATE (V11)
        entry_time_csv = trade.get('entry_time', '')
        exit_time_csv = trade.get('exit_time', '')
        if not exit_time_csv:
            exit_time_csv = datetime.now().isoformat()

        lots = trade.get('lots', 1)
        qty = trade.get('qty', lots * 75)
        capital = trade.get('capital_deployed', round(trade.get('entry_premium', 250) * qty, 0))
        # Account capital snapshot at entry time (so historical rows stay correct
        # even if the user changes capital mid-session).
        cap_total = float(trade.get('capital_total', 0) or 0)
        # Honor a pre-stamped capital_pct if the position dict carried one
        # (keeps CSV, position card, and trade record all reporting the same %).
        stored_pct = trade.get('capital_pct')
        if stored_pct not in (None, 0):
            cap_pct = float(stored_pct)
        else:
            cap_pct = (capital / cap_total * 100) if cap_total > 0 else 0
        sl_init = trade.get('sl_initial', trade.get('sl_price', 0))
        sl_final = trade.get('current_sl', trade.get('sl_price', 0))
        # Execution-quality fields (when OrderManager populated them on the trade dict)
        trade_mode = trade.get('mode', '')
        if not trade_mode:
            # Best-effort fallback from instrument's owning logger context
            trade_mode = 'PAPER' if trade.get('paper_mode', True) else 'REAL'
        expected_p = float(trade.get('expected_price', trade.get('signal_price',
                                       trade.get('entry_premium', 0))) or 0)
        fill_p = float(trade.get('fill_price', trade.get('entry_premium', 0)) or 0)
        slip_pts = abs(fill_p - expected_p) if (expected_p > 0 and fill_p > 0) else 0
        ttf_ms = int(trade.get('time_to_fill_ms', 0) or 0)

        row = (
            f"{entry_time_csv},"
            f"{exit_time_csv},"
            f"{self._INST_CSV.get(inst, inst[:3])},"
            f"{int(trade.get('direction', 0))},"
            f"{self._ET_CSV.get(trade.get('entry_type', ''), trade.get('entry_type', '')[:3])},"
            f"{trade.get('option_symbol', '').split(':')[-1] if trade.get('option_symbol') else ''},"
            f"{trade.get('strike', '')},"
            f"{trade.get('opt_type', '')},"
            f"{trade.get('delta', 0):.2f},"
            f"{trade.get('entry_premium', trade.get('entry_price', 0)):.1f},"
            f"{sl_init:.1f},"
            f"{sl_final:.1f},"
            f"{trade.get('option_tp1', trade.get('tp1_price', 0)):.1f},"
            f"{trade.get('option_tp2', trade.get('tp2_price', 0)):.1f},"
            f"{trade.get('exit_price', 0):.1f},"
            f"{self._XR_CSV.get(trade.get('exit_reason', ''), trade.get('exit_reason', '')[:3])},"
            f"{trade.get('gross_pnl', 0):.0f},"
            f"{trade.get('charges', 0):.0f},"
            f"{trade.get('pnl', 0):.0f},"
            f"{trade.get('pnl_pct', 0):.1f},"
            f"{int(trade.get('score', 0))},"
            f"{int(trade.get('conf', trade.get('confluence', 0)))},"
            f"{trade.get('rsi', 0):.0f},"
            f"{trade.get('adx', 0):.0f},"
            f"{trade.get('atr', 0):.1f},"
            f"{'B' if trade.get('st_dir', '') == 'Bull' else 'S'},"
            f"{trade.get('spot_entry', 0):.1f},"
            f"{trade.get('spot_exit', 0):.1f},"
            f"{int(trade.get('bars_held', 0))},"
            f"{lots},"
            f"{qty},"
            f"{capital:.0f},"
            f"{cap_pct:.2f},"
            f"{cap_total:.0f},"
            f"{trade_mode},"
            f"{slip_pts:.2f},"
            f"{ttf_ms}"
        )
        with open(self.csv_path, 'a') as f:
            f.write(row + "\n")
        logger.info(f"Trade logged to {self.csv_path}")

        # Secondary sink — SQLite DB (ACID, queryable, crash-safe)
        if self._trade_db is not None:
            try:
                self._trade_db.insert_trade(trade)
            except Exception as _db_exc:
                logger.warning(f"TradeDB insert skipped: {_db_exc}")

        self._save_state()

    def _save_state(self):
        """Save current state for dashboard to read."""
        state = {
            'trades': self.trades,
            'last_update': datetime.now().isoformat(),
        }
        atomic_write_json(self.state_path, state, indent=2)


# ============================================================================
# TRADING AGENTS — background monitors for risk, quality, and regime
# ============================================================================

class RiskGuardian:
    """Monitors drawdown, position exposure, and auto-tightens stops when risk thresholds breached."""

    def __init__(self, capital, params):
        self.capital = capital
        self.params = params
        self.alerts = []             # list of alert dicts {time, level, message}
        self.interventions = []      # list of actions taken
        self.dd_warning_pct = 2.0    # warn at 2% drawdown
        self.dd_tighten_pct = 3.5    # auto-tighten at 3.5% (before 5% CB)
        self.max_correlated = 3      # max same-direction positions
        self.tighten_factor = 0.7    # multiply trail by this when triggered
        self._tightened = False

    def check(self, trader):
        """Run all risk checks. Returns list of new alerts."""
        new_alerts = []
        now = datetime.now().strftime("%H:%M:%S")
        total_pnl = sum(s['daily_pnl'] for s in trader.states.values())
        dd_pct = (total_pnl / self.capital * 100) if self.capital > 0 else 0

        # Drawdown warning
        if dd_pct <= -self.dd_warning_pct and dd_pct > -self.dd_tighten_pct:
            alert = {'time': now, 'level': 'WARNING',
                     'message': f'Drawdown at {dd_pct:.1f}% — approaching tighten threshold ({self.dd_tighten_pct}%)'}
            new_alerts.append(alert)

        # Drawdown auto-tighten: reduce trailing SL distance
        if dd_pct <= -self.dd_tighten_pct and not self._tightened:
            old_trail = trader.params.get('trail_atr_mult', 2.0)
            new_trail = round(old_trail * self.tighten_factor, 1)
            trader.params['_original_trail_atr_mult'] = old_trail  # FIX QW-20: save original for recovery
            trader.params['trail_atr_mult'] = new_trail
            self._tightened = True
            intervention = {'time': now, 'action': 'TIGHTEN_TRAIL',
                            'detail': f'Trail ATR mult {old_trail:.1f} → {new_trail:.1f} (drawdown {dd_pct:.1f}%)'}
            self.interventions.append(intervention)
            alert = {'time': now, 'level': 'CRITICAL',
                     'message': f'AUTO-TIGHTEN: Trail SL {old_trail:.1f}→{new_trail:.1f}×ATR at {dd_pct:.1f}% drawdown'}
            new_alerts.append(alert)
            trader.feed_log.log("SYSTEM", "RISK", f"Risk Guardian: trail tightened {old_trail:.1f}→{new_trail:.1f} at {dd_pct:.1f}% DD")

        # Correlation check: too many positions in same direction
        long_count = sum(1 for s in trader.states.values()
                         if s.get('position') and s['position'].get('direction', 0) == 1)
        short_count = sum(1 for s in trader.states.values()
                          if s.get('position') and s['position'].get('direction', 0) == -1)
        max_dir = max(long_count, short_count)
        if max_dir >= self.max_correlated:
            alert = {'time': now, 'level': 'WARNING',
                     'message': f'{max_dir} positions same direction — high correlation exposure'}
            new_alerts.append(alert)

        # Loss streak check per instrument
        for inst, s in trader.states.items():
            if s['consec_losses'] >= 3:
                alert = {'time': now, 'level': 'WARNING',
                         'message': f'{inst}: {s["consec_losses"]} consecutive losses — consider pausing'}
                new_alerts.append(alert)

        self.alerts.extend(new_alerts)
        # Keep last 50 alerts
        self.alerts = self.alerts[-50:]

        # FIX QW-20: Reset tightened flag when DD recovers above tighten threshold
        # Previously, the trail SL was permanently reduced even after recovery
        if self._tightened and dd_pct > -self.dd_tighten_pct:
            old_trail = trader.params.get('trail_atr_mult', 2.0)
            original_trail = trader.params.get('_original_trail_atr_mult', old_trail)
            trader.params['trail_atr_mult'] = original_trail
            self._tightened = False
            logger.info(
                "RiskGuardian: DD recovered to %.1f%% — trail SL restored to %.1fx",
                dd_pct, original_trail,
            )

        return new_alerts

    def get_status(self):
        return {
            'tightened': self._tightened,
            'recent_alerts': self.alerts[-10:],
            'interventions': self.interventions[-10:],
        }


class SignalQualityScorer:
    """Tracks real-time signal conversion rates. Auto-disables consistently losing entry types/instruments."""

    def __init__(self, min_trades_to_judge=3, min_wr_to_keep=0.0):
        self.min_trades = min_trades_to_judge  # need N trades before judging
        self.min_wr = min_wr_to_keep           # 0% = disable only total losers
        # Tracking dicts: {key: {'wins': N, 'losses': N, 'disabled': bool}}
        self.by_entry_type = {}
        self.by_instrument = {}
        self.disabled_types = set()
        self.disabled_instruments = set()
        self.actions = []   # log of disable/enable actions

    def record_trade(self, entry_type, instrument, result):
        """Record a completed trade result. result: 'WIN', 'LOSS', or 'BE'."""
        is_win = result == 'WIN'

        # Track by entry type
        if entry_type not in self.by_entry_type:
            self.by_entry_type[entry_type] = {'wins': 0, 'losses': 0, 'total': 0}
        et = self.by_entry_type[entry_type]
        et['total'] += 1
        if is_win:
            et['wins'] += 1
        elif result == 'LOSS':
            et['losses'] += 1

        # Track by instrument
        if instrument not in self.by_instrument:
            self.by_instrument[instrument] = {'wins': 0, 'losses': 0, 'total': 0}
        inst = self.by_instrument[instrument]
        inst['total'] += 1
        if is_win:
            inst['wins'] += 1
        elif result == 'LOSS':
            inst['losses'] += 1

    def evaluate(self, trader):
        """Evaluate and auto-disable losing entry types/instruments. Returns actions taken."""
        now = datetime.now().strftime("%H:%M:%S")
        new_actions = []

        # Check entry types
        enabled_types = trader.params.get('entry_types_enabled', None)
        for et_name, stats in self.by_entry_type.items():
            if stats['total'] >= self.min_trades:
                wr = stats['wins'] / stats['total'] if stats['total'] > 0 else 0
                if wr <= self.min_wr and et_name not in self.disabled_types:
                    self.disabled_types.add(et_name)
                    # Update trader params
                    if enabled_types is not None and et_name in enabled_types:
                        enabled_types.remove(et_name)
                        trader.params['entry_types_enabled'] = enabled_types
                    elif enabled_types is None:
                        # Was "all enabled" — now need explicit list minus this type
                        all_types = ['TL BREAK', 'ZONE PULL', 'RETEST', 'EMA BOUNCE', 'MOM ENTRY']
                        trader.params['entry_types_enabled'] = [t for t in all_types if t != et_name]
                    action = {'time': now, 'action': 'DISABLE_TYPE', 'target': et_name,
                              'reason': f'0/{stats["total"]} wins ({stats["total"]} trades)'}
                    new_actions.append(action)
                    trader.feed_log.log("SYSTEM", "AGENT",
                                        f"Signal Quality: disabled {et_name} — 0% WR over {stats['total']} trades")

        # Check instruments (log warning only — don't remove from instrument list mid-session)
        for inst_name, stats in self.by_instrument.items():
            if stats['total'] >= self.min_trades:
                wr = stats['wins'] / stats['total'] if stats['total'] > 0 else 0
                if wr <= self.min_wr and inst_name not in self.disabled_instruments:
                    self.disabled_instruments.add(inst_name)
                    action = {'time': now, 'action': 'FLAG_INSTRUMENT', 'target': inst_name,
                              'reason': f'0/{stats["total"]} wins — recommend removing'}
                    new_actions.append(action)
                    trader.feed_log.log("SYSTEM", "AGENT",
                                        f"Signal Quality: {inst_name} flagged — 0% WR over {stats['total']} trades")

        self.actions.extend(new_actions)
        return new_actions

    def get_status(self):
        scores = {}
        for et_name, stats in self.by_entry_type.items():
            wr = (stats['wins'] / stats['total'] * 100) if stats['total'] > 0 else 0
            scores[et_name] = {'wr': wr, 'trades': stats['total'], 'wins': stats['wins'],
                               'losses': stats['losses'], 'disabled': et_name in self.disabled_types}
        inst_scores = {}
        for inst_name, stats in self.by_instrument.items():
            wr = (stats['wins'] / stats['total'] * 100) if stats['total'] > 0 else 0
            inst_scores[inst_name] = {'wr': wr, 'trades': stats['total'],
                                       'flagged': inst_name in self.disabled_instruments}
        return {
            'entry_types': scores,
            'instruments': inst_scores,
            'disabled_types': list(self.disabled_types),
            'disabled_instruments': list(self.disabled_instruments),
            'actions': self.actions[-10:],
        }


class MarketRegimeDetector:
    """Detects trending/ranging/volatile market conditions. Adjusts params dynamically."""

    TRENDING = 'TRENDING'
    RANGING = 'RANGING'
    VOLATILE = 'VOLATILE'

    def __init__(self):
        self.regimes = {}          # {instrument: current regime}
        self.adjustments = []      # log of param adjustments
        self._original_params = {} # saved original params for restore

    def detect(self, inst_name, indicator_data):
        """Classify regime from latest indicator data. Returns regime string."""
        if indicator_data is None or len(indicator_data) < 20:
            return self.RANGING  # default to conservative

        d = indicator_data
        row = d.iloc[-1]
        adx = row.get('adx', 20)
        atr = row.get('atr14', 0)
        di_spread = row.get('di_spread', 0)
        strong_trend = row.get('strong_trend', False)

        # ATR expansion: compare current ATR to 20-bar average
        if 'atr14' in d.columns and len(d) >= 20:
            atr_mean = d['atr14'].iloc[-20:].mean()
            atr_ratio = atr / atr_mean if atr_mean > 0 else 1.0
        else:
            atr_ratio = 1.0

        if atr_ratio > 1.8:
            regime = self.VOLATILE
        elif adx >= 25 and di_spread >= 10 and strong_trend:
            regime = self.TRENDING
        elif adx < 20:
            regime = self.RANGING
        else:
            regime = self.TRENDING if adx >= 22 else self.RANGING

        self.regimes[inst_name] = regime
        return regime

    def adjust_params(self, trader):
        """Adjust trader params based on dominant regime across instruments. Returns adjustments."""
        if not self.regimes:
            return []

        # Determine dominant regime
        regime_counts = {}
        for r in self.regimes.values():
            regime_counts[r] = regime_counts.get(r, 0) + 1
        dominant = max(regime_counts, key=regime_counts.get)

        now = datetime.now().strftime("%H:%M:%S")
        new_adjustments = []

        # Save originals on first call
        if not self._original_params:
            self._original_params = {
                'sl_atr_mult': trader.params.get('sl_atr_mult', 1.2),
                'trail_atr_mult': trader.params.get('trail_atr_mult', 1.5),
                'min_adx': trader.params.get('min_adx', 12),
                'stale_bars': trader.params.get('stale_bars', 20),
            }

        orig = self._original_params

        if dominant == self.TRENDING:
            # Trending: widen stops, allow longer holds
            target_sl = min(orig['sl_atr_mult'] * 1.2, 2.5)
            target_trail = min(orig['trail_atr_mult'] * 1.15, 3.5)
            target_stale = min(int(orig['stale_bars'] * 1.25), 60)
            adj_desc = "TRENDING: widened SL/trail, extended stale"

        elif dominant == self.RANGING:
            # Ranging: tighten stops, reduce stale, raise ADX gate
            target_sl = max(orig['sl_atr_mult'] * 0.85, 1.0)
            target_trail = max(orig['trail_atr_mult'] * 0.85, 1.2)
            target_stale = max(int(orig['stale_bars'] * 0.75), 20)
            adj_desc = "RANGING: tightened SL/trail, reduced stale"

        else:  # VOLATILE
            # Volatile: widen SL significantly, tighten trail, reduce stale
            target_sl = min(orig['sl_atr_mult'] * 1.4, 3.0)
            target_trail = max(orig['trail_atr_mult'] * 0.8, 1.0)
            target_stale = max(int(orig['stale_bars'] * 0.6), 15)
            adj_desc = "VOLATILE: widened SL, tightened trail, reduced stale"

        # Apply if changed
        changed = False
        cur_sl = trader.params.get('sl_atr_mult', 1.5)
        cur_trail = trader.params.get('trail_atr_mult', 2.0)
        cur_stale = trader.params.get('stale_bars', 40)

        if abs(cur_sl - target_sl) > 0.05 or abs(cur_trail - target_trail) > 0.05 or cur_stale != target_stale:
            trader.params['sl_atr_mult'] = round(target_sl, 1)
            trader.params['trail_atr_mult'] = round(target_trail, 1)
            trader.params['stale_bars'] = target_stale
            changed = True
            adj = {'time': now, 'regime': dominant, 'detail': adj_desc,
                   'sl': round(target_sl, 1), 'trail': round(target_trail, 1), 'stale': target_stale}
            new_adjustments.append(adj)
            trader.feed_log.log("SYSTEM", "REGIME",
                                f"Regime: {dominant} — SL={target_sl:.1f} Trail={target_trail:.1f} Stale={target_stale}")

        self.adjustments.extend(new_adjustments)
        self.adjustments = self.adjustments[-20:]
        return new_adjustments

    def get_status(self):
        return {
            'regimes': dict(self.regimes),
            'dominant': max(
                (r for r in [self.TRENDING, self.RANGING, self.VOLATILE]),
                key=lambda r: sum(1 for v in self.regimes.values() if v == r),
                default=self.RANGING
            ) if self.regimes else self.RANGING,
            'adjustments': self.adjustments[-10:],
        }


class TradingAgents:
    """Container for all 3 monitoring agents. Runs periodic checks."""

    def __init__(self, trader):
        self.trader = trader
        capital = trader.params.get('capital', 100000)
        self.risk_guardian = RiskGuardian(capital, trader.params)
        self.signal_scorer = SignalQualityScorer(min_trades_to_judge=3, min_wr_to_keep=0.35)  # FIX QW-19: 0.35 floor (was 0.0 = disabled)
        self.regime_detector = MarketRegimeDetector()
        self._check_count = 0

    def on_trade_exit(self, entry_type, instrument, result):
        """Call after every trade exit to update signal scorer."""
        self.signal_scorer.record_trade(entry_type, instrument, result)

    def run_checks(self):
        """Run all agent checks. Called periodically from main loop."""
        self._check_count += 1
        alerts = self.risk_guardian.check(self.trader)

        # Detect regime for each instrument with data
        for inst in self.trader.instruments:
            ind_data = self.trader.states[inst].get('indicator_data')
            if ind_data is not None and len(ind_data) > 0:
                self.regime_detector.detect(inst, ind_data)

        # Adjust params every 3 checks (avoid thrashing)
        if self._check_count % 3 == 0:
            self.regime_detector.adjust_params(self.trader)
            self.signal_scorer.evaluate(self.trader)

        return alerts

    def get_status(self):
        return {
            'risk_guardian': self.risk_guardian.get_status(),
            'signal_scorer': self.signal_scorer.get_status(),
            'regime_detector': self.regime_detector.get_status(),
        }


# ============================================================================
# LIVE TRADER ENGINE
# ============================================================================

SESSION_STATE_FILE = os.path.join(LOG_DIR, "live_session_state.json")
STRATEGY_STORE_FILE = os.path.join(LOG_DIR, "strategy_store.json")
PCR_BASELINE_FILE = os.path.join(LOG_DIR, "pcr_baselines.json")


def _session_state_file(suffix: str = "") -> str:
    """Return the restore-state path for one trader lane."""
    if not suffix:
        return SESSION_STATE_FILE
    clean = str(suffix).strip()
    if not clean:
        return SESSION_STATE_FILE
    if not clean.startswith("_"):
        clean = "_" + clean
    root, ext = os.path.splitext(SESSION_STATE_FILE)
    return f"{root}{clean}{ext or '.json'}"


class StrategyStore:
    """Central strategy configuration that syncs across all tabs."""

    def __init__(self):
        self.params = {**DEFAULT_PARAMS}
        self.instruments = ["NIFTY", "BANKNIFTY"]
        self.entry_types = ['TL BREAK', 'ZONE PULL', 'RETEST', 'MOM ENTRY']
        self.name = "Default Strategy"
        self.realistic_mode = True
        self.oi_enabled = True
        self.last_modified = datetime.now().isoformat()
        self._load()

    def _load(self):
        """Load strategy from disk if exists."""
        try:
            if os.path.exists(STRATEGY_STORE_FILE):
                with open(STRATEGY_STORE_FILE, 'r') as f:
                    data = json.load(f)
                self.params = {**DEFAULT_PARAMS, **data.get('params', {})}
                saved_params = data.get('params') or {}
                saved_types = {str(t).upper() for t in (saved_params.get('precision_entry_types') or [])}
                needs_apex_migration = (
                    int(saved_params.get('apex_profile_version', 0) or 0)
                    < DEFAULT_PARAMS.get('apex_profile_version', 5)
                    or 'VWAP REVERT' not in saved_types
                    or 'apex_regime_thresholds' not in saved_params
                    or saved_params.get('tp_mode') == 'pct'
                )
                needs_signal_volume_migration = (
                    'range_scalp_enabled' not in saved_params
                    or 'early_scout_enabled' not in saved_params
                    or 'paper_missing_oi_penalty_only' not in saved_params
                    or set(str(x).upper() for x in (saved_params.get('blocked_entry_types') or []))
                    == {'EMA BOUNCE', 'RETEST'}
                )
                if needs_apex_migration:
                    self.params.update({
                        'risk_pct': min(float(self.params.get('risk_pct', 1.5) or 1.5), 1.5),
                        'max_daily_losses': min(int(self.params.get('max_daily_losses', 3) or 3), 3),
                        'daily_loss_limit_pct': min(float(self.params.get('daily_loss_limit_pct', 2.0) or 2.0), 2.0),
                        'max_entry_drawdown_pct': min(float(self.params.get('max_entry_drawdown_pct', 2.0) or 2.0), 2.0),
                        'precision_end_hhmm': int(DEFAULT_PARAMS.get('precision_end_hhmm', 1505) or 1505),
                        'precision_mcx_start_hhmm': int(DEFAULT_PARAMS.get('precision_mcx_start_hhmm', 900) or 900),
                        'precision_mcx_end_hhmm': int(DEFAULT_PARAMS.get('precision_mcx_end_hhmm', 2300) or 2300),
                        'blocked_entry_types': DEFAULT_PARAMS.get('blocked_entry_types', ['EMA BOUNCE', 'RETEST']),
                        'precision_entry_types': DEFAULT_PARAMS.get('precision_entry_types', ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL']),
                        'precision_regimes': DEFAULT_PARAMS.get('precision_regimes', ['TRENDING', 'BREAKOUT']),
                        'apex_profile_enabled': True,
                        'apex_min_confidence': DEFAULT_PARAMS.get('apex_min_confidence', 68),
                        'apex_zone_pull_min_confidence': DEFAULT_PARAMS.get('apex_zone_pull_min_confidence', 72),
                        'apex_regime_thresholds': DEFAULT_PARAMS.get('apex_regime_thresholds'),
                        'apex_vwap_reversion_enabled': DEFAULT_PARAMS.get('apex_vwap_reversion_enabled', True),
                        'apex_vwap_deviation_pct': DEFAULT_PARAMS.get('apex_vwap_deviation_pct', 0.5),
                        'apex_avwap_enabled': DEFAULT_PARAMS.get('apex_avwap_enabled', True),
                        'apex_volume_profile_enabled': DEFAULT_PARAMS.get('apex_volume_profile_enabled', True),
                        'apex_premium_target_t1_pct': DEFAULT_PARAMS.get('apex_premium_target_t1_pct', 5.0),
                        'apex_premium_target_t2_pct': DEFAULT_PARAMS.get('apex_premium_target_t2_pct', 10.0),
                        'apex_premium_target_t3_pct': DEFAULT_PARAMS.get('apex_premium_target_t3_pct', 25.0),
                        'tp_mode': DEFAULT_PARAMS.get('tp_mode', 'premium_pct'),
                        'apex_profile_version': DEFAULT_PARAMS.get('apex_profile_version', 5),
                    })
                if needs_signal_volume_migration:
                    self.params.update({
                        'blocked_entry_types': DEFAULT_PARAMS.get('blocked_entry_types', []),
                        'option_chain_cache_ttl_sec': DEFAULT_PARAMS.get('option_chain_cache_ttl_sec', 180),
                        'option_chain_error_cooldown_sec': DEFAULT_PARAMS.get('option_chain_error_cooldown_sec', 300),
                        'historical_fetch_min_gap_ratio': DEFAULT_PARAMS.get('historical_fetch_min_gap_ratio', 0.80),
                        'paper_missing_oi_penalty_only': DEFAULT_PARAMS.get('paper_missing_oi_penalty_only', True),
                        'missing_oi_score_penalty': DEFAULT_PARAMS.get('missing_oi_score_penalty', 6),
                        'early_scout_enabled': DEFAULT_PARAMS.get('early_scout_enabled', True),
                        'early_scout_paper_only': DEFAULT_PARAMS.get('early_scout_paper_only', True),
                        'early_scout_resolutions': DEFAULT_PARAMS.get('early_scout_resolutions', ['1', '3']),
                        'early_scout_min_score': DEFAULT_PARAMS.get('early_scout_min_score', 58),
                        'early_scout_min_conf': DEFAULT_PARAMS.get('early_scout_min_conf', 3),
                        'early_scout_position_scale': DEFAULT_PARAMS.get('early_scout_position_scale', 0.25),
                        'range_scalp_enabled': DEFAULT_PARAMS.get('range_scalp_enabled', True),
                        'range_scalp_live_enabled': DEFAULT_PARAMS.get('range_scalp_live_enabled', False),
                        'range_scalp_entry_types': DEFAULT_PARAMS.get('range_scalp_entry_types', ['RETEST', 'EMA BOUNCE', 'VWAP REVERT']),
                        'range_scalp_regimes': DEFAULT_PARAMS.get('range_scalp_regimes', ['RANGING', 'RANGE_LOW', 'VOLATILE', 'RANGE_HIGH']),
                        'range_scalp_min_score': DEFAULT_PARAMS.get('range_scalp_min_score', 62),
                        'range_scalp_min_conf': DEFAULT_PARAMS.get('range_scalp_min_conf', 4),
                        'range_scalp_position_scale': DEFAULT_PARAMS.get('range_scalp_position_scale', 0.35),
                        'range_scalp_vwap_dev_pct': DEFAULT_PARAMS.get('range_scalp_vwap_dev_pct', 0.25),
                    })
                self.instruments = data.get('instruments', self.instruments)
                self.entry_types = data.get('entry_types', self.entry_types)
                if needs_apex_migration:
                    self.entry_types = list(DEFAULT_PARAMS.get('precision_entry_types', ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL']))
                self.name = data.get('name', self.name)
                self.realistic_mode = data.get('realistic_mode', True)
                self.oi_enabled = data.get('oi_enabled', True)
                self.last_modified = data.get('last_modified', self.last_modified)
        except Exception as e:
            logger.warning(f"Failed to load strategy store: {e}")

    def save(self):
        """FIX 12.1: Persist current strategy to disk using atomic write.
        Previously used direct open()+write which could corrupt the file on SIGKILL.
        Now writes to a temp file and renames atomically.
        """
        self.last_modified = datetime.now().isoformat()
        data = {
            'params': self.params,
            'instruments': self.instruments,
            'entry_types': self.entry_types,
            'name': self.name,
            'realistic_mode': self.realistic_mode,
            'oi_enabled': self.oi_enabled,
            'last_modified': self.last_modified,
        }
        try:
            atomic_write_json(STRATEGY_STORE_FILE, data, indent=2)
        except Exception as e:
            logger.error(f"Failed to save strategy store: {e}")

    def update_params(self, **kwargs):
        """Update specific params and save."""
        self.params.update(kwargs)
        self.save()

    def get_backtest_kwargs(self):
        """Return kwargs dict suitable for run_backtest(). V9.4 defaults."""
        p = self.params
        return {
            'capital': p.get('capital', 100000),
            'risk_pct': p.get('risk_pct', 1.5),
            'sl_atr_mult': p.get('sl_atr_mult', 2.0),
            'tp1_mult': p.get('tp1_mult', 2.0),
            'tp2_mult': p.get('tp2_mult', 3.0),
            'max_mult': p.get('max_mult', 4.5),
            'min_confluence': p.get('min_confluence', 3),
            'max_daily_losses': p.get('max_daily_losses', 3),
            'stale_bars': p.get('stale_bars', 45),
            'bias_lock_bars': p.get('bias_lock_bars', 6),
            'trail_atr_mult': p.get('trail_atr_mult', 1.2),
            'trail_grace': p.get('trail_grace', 3),
            'min_score': p.get('min_score', 50),
            'min_conf_tl': p.get('min_conf_tl', 3),
            'min_adx': p.get('min_adx', 12),
            'trama_filter': p.get('trama_filter', False),
            'rsi_guard': p.get('rsi_guard', True),
            'realistic_mode': self.realistic_mode,
            'oi_enabled': self.oi_enabled,
            'precision_oi_proxy_enabled': p.get('backtest_oi_proxy_enabled', False),
            'blocked_entry_types': p.get('blocked_entry_types', []),
            'high_precision_mode': p.get('high_precision_mode', True),
            'precision_entry_types': p.get('precision_entry_types', self.entry_types or ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL']),
            'precision_regimes': p.get('precision_regimes', ['TRENDING', 'BREAKOUT']),
            'precision_convictions': p.get('precision_convictions', ['HIGH', 'EXTREME']),
            'precision_start_hhmm': p.get('precision_start_hhmm', 930),
            'precision_end_hhmm': p.get('precision_end_hhmm', 1520),
            'precision_mcx_start_hhmm': p.get('precision_mcx_start_hhmm', 900),
            'precision_mcx_end_hhmm': p.get('precision_mcx_end_hhmm', 2300),
            'precision_min_score': p.get('precision_min_score', 45),
            'precision_min_conf': p.get('precision_min_conf', 5),
            'apex_profile_enabled': p.get('apex_profile_enabled', True),
            'apex_min_confidence': p.get('apex_min_confidence', 68),
            'apex_zone_pull_min_confidence': p.get('apex_zone_pull_min_confidence', 72),
            'apex_midday_min_score': p.get('apex_midday_min_score', 80),
            'apex_loss_streak_cooldown': p.get('apex_loss_streak_cooldown', 3),
            'apex_regime_thresholds': p.get('apex_regime_thresholds', DEFAULT_PARAMS.get('apex_regime_thresholds')),
            'apex_vwap_reversion_enabled': p.get('apex_vwap_reversion_enabled', True),
            'apex_vwap_deviation_pct': p.get('apex_vwap_deviation_pct', 0.5),
            'apex_avwap_enabled': p.get('apex_avwap_enabled', True),
            'apex_volume_profile_enabled': p.get('apex_volume_profile_enabled', True),
            'apex_premium_target_t1_pct': p.get('apex_premium_target_t1_pct', 5.0),
            'apex_premium_target_t2_pct': p.get('apex_premium_target_t2_pct', 10.0),
            'apex_premium_target_t3_pct': p.get('apex_premium_target_t3_pct', 25.0),
            'next_bar_entry': bool(self.realistic_mode),
            'entry_slippage_atr_mult': 0.05 if self.realistic_mode else 0.0,
            'exit_slippage_pct': 0.5 if self.realistic_mode else 0.0,
            'reversal_guard_enabled': p.get('reversal_guard_enabled', True),
        }

    def to_dict(self):
        """Full serializable dict."""
        return {
            'params': self.params,
            'instruments': self.instruments,
            'entry_types': self.entry_types,
            'name': self.name,
            'realistic_mode': self.realistic_mode,
            'oi_enabled': self.oi_enabled,
            'last_modified': self.last_modified,
        }


class LiveTrader:
    """Main live trading engine with persistent state that survives browser refresh."""

    def __init__(
        self,
        fyers,
        instruments=None,
        params=None,
        paper=False,
        resolution="5",
        label="",
        session_suffix="",
        state_store=None,
    ):
        self.fyers = fyers
        self.instruments = instruments or ["NIFTY", "BANKNIFTY"]
        self.params = {**DEFAULT_PARAMS, **(params or {})}
        self.paper = paper
        self.resolution = resolution      # candle resolution: "1","3","5","15"
        self.params['paper_mode'] = bool(paper)
        self.params['runtime_resolution'] = str(resolution)
        if (
            bool(self.params.get('range_scalp_enabled', True))
            and set(str(x).upper() for x in (self.params.get('blocked_entry_types') or []))
            == {'EMA BOUNCE', 'RETEST'}
        ):
            self.params['blocked_entry_types'] = []
        self.label = label or f"{resolution}min"  # display label for multi-TF
        self.session_suffix = session_suffix or ""
        self.session_state_file = _session_state_file(self.session_suffix)
        self.cross_tf_group = self.params.get('cross_tf_group') or ""
        self.cross_tf_id = (
            self.params.get('cross_tf_id')
            or self.label
            or self.session_suffix
            or f"trader-{id(self)}"
        )
        broker_adapter = None
        if paper:
            try:
                from uimp_core.execution.broker.paper import PaperBroker as _PaperBroker
                broker_adapter = _PaperBroker()
            except Exception as _adapter_exc:
                logger.warning(f"PaperBroker adapter unavailable; falling back to legacy paper path: {_adapter_exc}")
        self.order_mgr = OrderManager(fyers, paper_mode=paper, broker_adapter=broker_adapter)
        self.running = False

        # Trade feed log (timestamped activity log)
        self.feed_log = TradeFeedLog()
        self.feed_log.log("SYSTEM", "INFO", f"Trader initialized | Instruments: {', '.join(self.instruments)} | Paper: {paper}")

        # Trading agents (risk, quality, regime)
        self.agents = TradingAgents(self)

        # Cache for resolved MCX symbols (inst_name -> resolved symbol string)
        self._resolved_symbols = {}
        self._resolve_mcx_symbols()

        # OI data tracking
        self.oi_data = {}         # {inst_name: latest OI analysis}
        self.oi_cache_time = {}   # {inst_name: last fetch time}
        self.pcr_baselines = self._load_pcr_baselines()
        self.entry_type_daily_stats_date = date.today().isoformat()
        self.entry_type_daily_stats = {}

        # Per-instrument state
        self.states = {}
        self.loggers = {}
        self.completed_trades = []  # Real-time list of all completed trades today

        # Order lifecycle ring buffer — surfaced to dashboard for Execution Quality timeline.
        # Bounded to the last 200 events; older entries are dropped.
        self.order_events = []
        self._order_events_max = 200
        self._broker_snapshot = {
            'checked_at': None,
            'available': bool(paper),
            'mode': 'PAPER' if paper else 'REAL',
            'positions': [],
            'orders': [],
            'pending_orders': [],
            'protective_orders': [],
            'gtt_status': 'paper_mode' if paper else 'not_checked',
            'error': None,
            'auth_failed': False,
            'error_detail': None,
        }
        self._broker_snapshot_ts = 0.0
        self._ws_lock = threading.RLock()
        self.market_data_bridge = FyersMarketDataBridge(
            fyers,
            enabled=bool(self.params.get('enable_market_ws', True)),
            log_dir=LOG_DIR,
            event_callback=self.feed_log.log,
        )
        self.order_ws = None
        self.ws_status = {
            'market': self.market_data_bridge.snapshot(),
            'orders': {
                'enabled': bool(self.params.get('enable_order_ws', True)) and not paper,
                'available': FYERS_WS_AVAILABLE,
                'connected': False,
                'state': 'disabled' if paper else 'idle',
                'subscribed': [],
                'last_event_at': None,
                'last_error': None,
                'message_count': 0,
                'source': 'fyers_order_ws',
            },
        }
        self._ws_seen_order_events = set()
        self._ws_seen_trade_events = set()
        self._order_instrument_map = {}
        self._order_role_map = {}
        # Session-start timestamp for stop_after_minutes / max_trades_today caps
        self._session_started_at = datetime.now()

        # V9.0: Self-Learning Engine integration
        # V9.4: learning gate disabled by default (still logs, but doesn't block entries)
        self.learning_gate_enabled = False
        self.learning_enabled = LEARNING_ENGINE_AVAILABLE
        if self.learning_enabled:
            self.trade_memory = TradeMemory()
            self.learning_engine = LearningEngine(self.trade_memory)
            self.decision_engine = AdaptiveDecisionEngine(self.trade_memory, self.learning_engine)
            overall = self.trade_memory.get_overall_stats()
            self.feed_log.log("SYSTEM", "LEARNING",
                f"Self-learning engine loaded | {overall['total']} trades in memory | "
                f"WR={overall['win_rate']}% | Total PnL={overall['total_pnl']:+.2f}%")
            logger.info(f"V9.0 Self-Learning: {overall['total']} trades loaded, "
                        f"WR={overall['win_rate']}%, blocked strategies: "
                        f"{self.learning_engine.adapted_rules.get('blocked_strategies', [])}")
        else:
            self.trade_memory = None
            self.learning_engine = None
            self.decision_engine = None

        for inst in self.instruments:
            self.states[inst] = {
                'inst_name': inst,
                'position': None,  # None or dict with trade details
                'bars_since_exit': 999,
                'last_exit_type': 0,
                'consec_losses': 0,
                'consec_wins': 0,                  # For winstreak greed-protection
                '_recent_candle_dirs': [],         # For multi-bar confirmation
                '_size_multiplier': 1.0,           # Updated by strategy filters
                # FIX QW-16: indicators must warm up after restore before signals can fire
                '_indicators_ready': False,
                # APEX v5.0: Gap open cooldown counter
                '_gap_cooldown_bars': 0,
                # Diagnostics — count why entries were rejected (surfaces in dashboard)
                '_block_counters': {},
                '_last_block_reason': None,
                '_last_block_at': None,
                # Dynamic lot size (resolved from broker on first call; mirrored here for the UI)
                'lot_size_resolved': INSTRUMENTS.get(inst, {}).get('lot_size', 1),
                'daily_losses': 0,
                'daily_wins': 0,
                'daily_pnl': 0,          # net PnL (after charges)
                'daily_gross_pnl': 0,    # gross PnL (before charges)
                'daily_charges': 0,      # total charges today
                'daily_capital_used': 0, # sum of capital deployed across closed trades
                'capital_deployed': 0,
                'capital_total': float(self.params.get('capital', 100000) or 0),
                'capital_pct': 0,
	                'trades_today': 0,
	                'last_entry_time': None,
	                'last_exit_time': None,
	                'last_exit_reason': None,
	                'last_candle_time': None,
	                'last_cycle_at': None,
	                'last_scan_at': None,
	                'scan_status': 'INITIALIZED',
	                'scan_detail': 'Waiting for market cycle',
	                'last_signal_at': None,
	                'last_signal_summary': None,
	                'last_data_bars': 0,
	                'last_data_error': None,
	                'indicator_data': None,
	                'smc_state': None,
	                'last_entry_dir': 0,
                'last_entry_bar': -100,
                'retest_level': None,
                'retest_dir': 0,
                'retest_bar': -100,
                'entry_pending': False,
            }
            self.loggers[inst] = TradeLogger(inst)

        # ── StateStore — secondary sync (incremental adoption) ────────────────
        # The existing self.states[inst] dict remains the primary data source.
        # StateStore is synced after every entry/exit so it stays current.
        # Future phases will flip to StateStore as primary (see ARCHITECTURE §4.3).
        self.state_store = state_store
        if self.state_store is not None:
            logger.info("StateStore injected into LiveTrader")
        else:
            try:
                from pathlib import Path as _Path
                from uimp_core.state.store import StateStore as _StateStore
                _suffix = (self.session_suffix or '').strip('_')
                _label_part = self.label.replace(' ', '_')
                _store_name = f"live_state_{_label_part}{'_' + _suffix if _suffix else ''}.json"
                _store_path = _Path(LOG_DIR) / _store_name
                self.state_store = _StateStore(_store_path, auto_load=False)
                logger.info(f"StateStore initialized at {_store_path}")
            except Exception as _ss_exc:
                logger.warning(f"StateStore unavailable (uimp_core not on path): {_ss_exc}")

    # ==================================================================
    # PERSISTENT STATE — survives Streamlit refresh / browser close
    # ==================================================================

    def _sync_state_store(self, instrument: str | None = None) -> None:
        """Push current live state into the StateStore (secondary sync).

        Called after every entry / exit / SL-update so the store stays current.
        If StateStore was not initialized (uimp_core not on path), returns silently.
        """
        if self.state_store is None:
            return
        try:
            # Per-instrument snapshot
            instruments_to_sync = [instrument] if instrument else self.instruments
            for inst in instruments_to_sync:
                s = self.states.get(inst, {})
                # Exclude non-serializable dataframe / large indicator dicts
                slim = {k: v for k, v in s.items()
                        if k not in ('indicator_data', 'smc_state', '_recent_candle_dirs')}
                self.state_store.update_instrument(inst, slim)

            # Session-level data
            self.state_store.update_session({
                'running': self.running,
                'paper': self.paper,
                'label': self.label,
                'resolution': self.resolution,
                'instruments': self.instruments,
                'session_started_at': self._session_started_at.isoformat(),
                'completed_trades_count': len(self.completed_trades),
            })

            # Persist atomically to disk
            self.state_store.persist()
        except Exception as _exc:
            logger.warning(f"StateStore sync error: {_exc}")

    def save_session_state(self):
        """
        Save full trader state to disk so it survives Streamlit refresh.
        Called after every entry, exit, and state change.
        """
        try:
            # Build serializable state (exclude non-serializable objects)
            serializable_states = {}
            for inst, s in self.states.items():
                ss = {}
                for k, v in s.items():
                    # Skip large non-serializable data
                    if k in ('indicator_data', 'smc_state', '_historical_df'):
                        continue
                    ss[k] = v
                serializable_states[inst] = ss

            session = {
                'running': self.running,
                'paper': self.paper,
                'instruments': self.instruments,
                'params': self.params,
                'states': serializable_states,
                'entry_type_daily_stats_date': self.entry_type_daily_stats_date,
                'entry_type_daily_stats': self.entry_type_daily_stats,
                'resolved_symbols': self._resolved_symbols,
                'resolution': self.resolution,
                'label': self.label,
                'session_suffix': self.session_suffix,
                'saved_at': datetime.now().isoformat(),
                'date': date.today().strftime('%Y-%m-%d'),
            }
            # Atomic write — never leaves a half-written file on SIGKILL
            atomic_write_json(self.session_state_file, session, indent=2)
        except Exception as e:
            logger.error(f"Session state save error: {e}")

    @staticmethod
    def load_session_state(suffix: str = ""):
        """
        Load saved session state from disk.
        Returns the saved dict or None if no valid session exists.
        """
        state_file = _session_state_file(suffix)
        if not os.path.exists(state_file):
            return None
        try:
            with open(state_file, 'r') as f:
                session = json.load(f)
            # Only restore if same day and was running
            if session.get('date') != date.today().strftime('%Y-%m-%d'):
                return None
            if not session.get('running', False):
                return None
            return session
        except Exception:
            return None

    @classmethod
    def restore_from_disk(cls, fyers, suffix: str = ""):
        """
        Restore a LiveTrader from saved session state file.
        Used after Streamlit browser refresh to reconnect to an active session.
        Returns a LiveTrader instance with all state restored, or None.
        """
        session = cls.load_session_state(suffix=suffix)
        if session is None:
            return None

        instruments = session.get('instruments', [])
        params = session.get('params', {})
        paper = session.get('paper', True)

        resolution = session.get('resolution', '5')
        label = session.get('label', f'{resolution}min')
        session_suffix = session.get('session_suffix', suffix or '')

        # Create trader with saved params
        trader = cls(fyers, instruments=instruments, params=params, paper=paper,
                     resolution=resolution, label=label, session_suffix=session_suffix)
        trader.running = True

        # Restore resolved symbols
        trader._resolved_symbols = session.get('resolved_symbols', {})
        trader.entry_type_daily_stats_date = session.get(
            'entry_type_daily_stats_date', date.today().isoformat())
        trader.entry_type_daily_stats = session.get('entry_type_daily_stats', {})
        if trader.entry_type_daily_stats_date != date.today().isoformat():
            trader.entry_type_daily_stats_date = date.today().isoformat()
            trader.entry_type_daily_stats = {}

        # Restore per-instrument state
        saved_states = session.get('states', {})
        for inst in instruments:
            if inst in saved_states:
                saved = saved_states[inst]
                for k, v in saved.items():
                    if k in trader.states[inst]:
                        trader.states[inst][k] = v
                # Restore last_candle_time as None so it re-fetches
                # (the actual candle time string won't match pandas Timestamp)
                trader.states[inst]['last_candle_time'] = None

        # Reload feed log from disk
        trader.feed_log = TradeFeedLog()
        feed_file = trader.feed_log.feed_path
        if os.path.exists(feed_file):
            try:
                with open(feed_file, 'r') as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            entry = json.loads(line)
                            trader.feed_log._entries.append(entry)
            except Exception:
                pass

        trader.feed_log.log("SYSTEM", "INFO",
            f"Session RESTORED from disk | {len(instruments)} instruments | "
            f"Positions: {sum(1 for s in trader.states.values() if s.get('position'))} active")

        logger.info(f"[RESTORE] Session restored from disk — {len(instruments)} instruments")
        for inst in instruments:
            s = trader.states[inst]
            pos = s.get('position')
            logger.info(f"  [{inst}] PnL: ₹{s.get('daily_pnl', 0):+,.2f} | "
                        f"Trades: {s.get('trades_today', 0)} | "
                        f"Position: {'ACTIVE' if pos else 'None'}")

        return trader

    @staticmethod
    def clear_session_state(suffix: str = ""):
        """Mark session as stopped on disk."""
        state_file = _session_state_file(suffix)
        if os.path.exists(state_file):
            try:
                with open(state_file, 'r') as f:
                    session = json.load(f)
                session['running'] = False
                session['stopped_at'] = datetime.now().isoformat()
                with open(state_file, 'w') as f:
                    json.dump(session, f, indent=2, default=str)
            except Exception:
                pass

    def _resolve_mcx_symbols(self):
        """Resolve MCX futures symbols at startup and cache them."""
        for inst_name in self.instruments:
            inst = INSTRUMENTS[inst_name]
            if inst.get('is_mcx') and inst.get('mcx_base'):
                resolved = _resolve_mcx_symbol(self.fyers, inst['mcx_base'])
                self._resolved_symbols[inst_name] = resolved
                logger.info(f"[{inst_name}] Resolved MCX symbol: {resolved}")
            else:
                # NSE instruments — spot_symbol is already set
                self._resolved_symbols[inst_name] = inst['spot_symbol']

    def get_spot_symbol(self, inst_name):
        """Get the spot/futures symbol for an instrument (resolved for MCX)."""
        if inst_name in self._resolved_symbols:
            return self._resolved_symbols[inst_name]
        inst = INSTRUMENTS[inst_name]
        if inst.get('is_mcx') and inst.get('mcx_base'):
            resolved = _resolve_mcx_symbol(self.fyers, inst['mcx_base'])
            self._resolved_symbols[inst_name] = resolved
            return resolved
        return inst['spot_symbol']

    def _tracked_market_symbols(self):
        """Symbols that should have live ticks available for entry/exit logic."""
        symbols = set()
        for inst_name in self.instruments:
            try:
                spot = self.get_spot_symbol(inst_name)
                if spot:
                    symbols.add(spot)
            except Exception:
                pass
            pos = (self.states.get(inst_name) or {}).get('position') or {}
            opt_sym = pos.get('option_symbol')
            if opt_sym:
                symbols.add(opt_sym)
        return sorted(symbols)

    def _ensure_market_ws_symbols(self, symbols=None):
        """Subscribe additional symbols on the market data WebSocket."""
        try:
            wanted = set(self._tracked_market_symbols())
            for sym in symbols or []:
                if sym:
                    wanted.add(sym)
            if not wanted:
                return
            self.market_data_bridge.subscribe(sorted(wanted))
            self.ws_status['market'] = self.market_data_bridge.snapshot()
        except Exception as exc:
            logger.debug(f"Market WebSocket subscribe note: {exc}")

    def _start_realtime_streams(self):
        """Start market ticks and live order callbacks for the running session."""
        try:
            market_symbols = self._tracked_market_symbols()
            self.market_data_bridge.start(market_symbols)
            self.ws_status['market'] = self.market_data_bridge.snapshot()
        except Exception as exc:
            logger.warning(f"Market WebSocket bootstrap failed: {exc}")
            self.ws_status['market'] = self.market_data_bridge.snapshot()

        if not self.paper and self.params.get('enable_order_ws', True):
            self._start_order_ws()
        else:
            self.ws_status['orders'].update({
                'enabled': False if self.paper else bool(self.params.get('enable_order_ws', True)),
                'state': 'disabled' if self.paper else 'not_started',
                'connected': False,
            })

    def _stop_realtime_streams(self):
        """Close WebSocket resources without changing trade state."""
        try:
            self.market_data_bridge.stop()
            self.ws_status['market'] = self.market_data_bridge.snapshot()
        except Exception as exc:
            logger.debug(f"Market WebSocket stop note: {exc}")
        sock = self.order_ws
        self.order_ws = None
        if sock is not None:
            try:
                sock.close_connection()
            except Exception as exc:
                logger.debug(f"Order WebSocket close note: {exc}")
        self.ws_status['orders'].update({'connected': False, 'state': 'stopped'})

    def _start_order_ws(self):
        if self.paper:
            return False
        if not FYERS_WS_AVAILABLE or fyers_order_ws is None:
            self.ws_status['orders'].update({
                'available': False,
                'connected': False,
                'state': 'unavailable',
                'last_error': 'fyers-apiv3 order websocket module not installed',
            })
            return False
        if self.order_ws is not None:
            return True
        access_token = _fyers_ws_access_token(self.fyers)
        if not access_token:
            self.ws_status['orders'].update({
                'connected': False,
                'state': 'missing_token',
                'last_error': 'Missing FYERS websocket token',
            })
            return False

        def _on_connect():
            try:
                self.ws_status['orders'].update({
                    'connected': True,
                    'state': 'connected',
                    'last_error': None,
                    'subscribed': ['OnOrders', 'OnTrades', 'OnPositions', 'OnGeneral'],
                })
                self.order_ws.subscribe("OnOrders,OnTrades,OnPositions,OnGeneral")
                self.feed_log.log("SYSTEM", "WS_ORDER", "Order WebSocket connected")
                self.record_order_event('WS_ORDER', 'SYSTEM', 'Order WebSocket connected')
            except Exception as exc:
                self.ws_status['orders'].update({'state': 'subscribe_error', 'last_error': str(exc)})

        def _on_close(message=None):
            self.ws_status['orders'].update({'connected': False, 'state': 'closed'})
            self.feed_log.log("SYSTEM", "WS_ORDER", "Order WebSocket closed")

        def _on_error(message):
            msg = str(message)
            self.ws_status['orders'].update({'connected': False, 'state': 'error', 'last_error': msg})
            logger.warning(f"Order WebSocket error: {msg}")
            self.feed_log.log("SYSTEM", "WS_ORDER", f"Order WebSocket error: {msg[:160]}")

        try:
            self.order_ws = fyers_order_ws.FyersOrderSocket(
                access_token=access_token,
                write_to_file=True,
                log_path=LOG_DIR,
                on_orders=self._handle_order_ws_order,
                on_trades=self._handle_order_ws_trade,
                on_positions=self._handle_order_ws_position,
                on_general=self._handle_order_ws_general,
                on_error=_on_error,
                on_connect=_on_connect,
                on_close=_on_close,
                reconnect=True,
                reconnect_retry=5,
            )
            self.ws_status['orders'].update({'enabled': True, 'state': 'connecting'})
            self.order_ws.connect()
            return True
        except Exception as exc:
            self.ws_status['orders'].update({'connected': False, 'state': 'error', 'last_error': str(exc)})
            logger.warning(f"Order WebSocket start failed: {exc}")
            self.feed_log.log("SYSTEM", "WS_ORDER", f"Order WebSocket failed: {exc}")
            return False

    def _ws_order_status_label(self, status):
        try:
            code = int(status)
        except Exception:
            return str(status or 'unknown')
        return {
            1: 'cancelled',
            2: 'filled',
            3: 'rejected',
            4: 'transit',
            5: 'cancelled',
            6: 'expired',
        }.get(code, str(code))

    def _ws_message_body(self, message, key):
        if isinstance(message, dict) and isinstance(message.get(key), dict):
            return message.get(key) or {}
        return message if isinstance(message, dict) else {}

    def _order_id_from_update(self, order):
        return str(order.get('id') or order.get('orderNumber') or order.get('order_id') or
                   order.get('id_fyers') or order.get('exchOrdId') or '')

    def _order_instrument(self, order_id, symbol=None):
        oid = str(order_id or '')
        if oid in self._order_instrument_map:
            return self._order_instrument_map[oid]
        if symbol:
            for inst_name, s in self.states.items():
                pos = s.get('position') or {}
                if pos.get('option_symbol') == symbol:
                    return inst_name
        return 'SYSTEM'

    def _register_order_ref(self, order_id, inst_name, role):
        if not order_id:
            return
        oid = str(order_id)
        self._order_instrument_map[oid] = inst_name
        self._order_role_map[oid] = role

    def _handle_order_ws_order(self, message):
        order = self._ws_message_body(message, 'orders')
        order_id = self._order_id_from_update(order)
        status = order.get('status') or order.get('orderStatus')
        symbol = order.get('symbol')
        inst_name = self._order_instrument(order_id, symbol)
        status_label = self._ws_order_status_label(status)
        fill_price = _safe_float(order.get('tradedPrice') or order.get('tradePrice') or
                                 order.get('price_traded') or order.get('avgPrice'))
        filled_qty = _safe_int(order.get('filledQty') or order.get('filledQuantity') or
                               order.get('qty_filled'))
        event_key = f"{order_id}:{status}:{filled_qty}:{fill_price}"
        with self._ws_lock:
            if event_key in self._ws_seen_order_events:
                return
            self._ws_seen_order_events.add(event_key)
            if len(self._ws_seen_order_events) > 500:
                self._ws_seen_order_events = set(list(self._ws_seen_order_events)[-250:])
            self.ws_status['orders']['message_count'] = int(self.ws_status['orders'].get('message_count', 0) or 0) + 1
            self.ws_status['orders']['last_event_at'] = datetime.now().isoformat()
            self.ws_status['orders']['connected'] = True
            self.ws_status['orders']['state'] = 'connected'

        detail = f"WS order {order_id or '-'} {status_label}"
        if symbol:
            detail += f" {symbol}"
        if fill_price:
            detail += f" @ Rs {fill_price:.2f}"
        self.feed_log.log(inst_name, "WS_ORDER", detail, {'order_id': order_id, 'status': status_label})

        try:
            status_code = int(status)
        except Exception:
            status_code = 0

        if status_code == 2 and order_id:
            meta = None
            if hasattr(self.order_mgr, 'order_meta') and order_id in self.order_mgr.order_meta:
                meta = self.order_mgr.mark_filled(order_id, fill_price, fill_at=datetime.now())
                if meta:
                    self.record_order_event(
                        'FILLED', inst_name,
                        f"WS FILLED {symbol or ''} @ Rs {meta.get('fill_price', 0):.2f} "
                        f"(slip={meta.get('slippage_pts', 0):.2f}pts "
                        f"ttf={meta.get('time_to_fill_ms', 0)}ms)",
                        {'order_id': order_id, 'fill_price': meta.get('fill_price', 0),
                         'slippage_pts': meta.get('slippage_pts', 0),
                         'time_to_fill_ms': meta.get('time_to_fill_ms', 0),
                         'source': 'order_websocket'})
            if self._handle_protective_order_fill(inst_name, order_id):
                return
            if meta is None:
                self.record_order_event(
                    'FILLED', inst_name, detail,
                    {'order_id': order_id, 'fill_price': fill_price, 'source': 'order_websocket'})
        elif status_code in (3, 5, 6) and order_id:
            etype = 'REJECTED' if status_code == 3 else 'CANCELLED'
            self.record_order_event(
                etype, inst_name, detail,
                {'order_id': order_id, 'status': status_label, 'source': 'order_websocket'})
        elif order_id:
            self.record_order_event(
                'WS_ORDER', inst_name, detail,
                {'order_id': order_id, 'status': status_label, 'source': 'order_websocket'})

    def _handle_order_ws_trade(self, message):
        trade = self._ws_message_body(message, 'trades')
        order_id = str(trade.get('orderNumber') or trade.get('id') or trade.get('id_fyers') or '')
        symbol = trade.get('symbol')
        price = _safe_float(trade.get('tradePrice') or trade.get('price_traded'))
        qty = _safe_int(trade.get('tradedQty') or trade.get('qty_traded'))
        inst_name = self._order_instrument(order_id, symbol)
        event_key = f"{order_id}:{trade.get('tradeNumber')}:{qty}:{price}"
        with self._ws_lock:
            if event_key in self._ws_seen_trade_events:
                return
            self._ws_seen_trade_events.add(event_key)
            if len(self._ws_seen_trade_events) > 500:
                self._ws_seen_trade_events = set(list(self._ws_seen_trade_events)[-250:])
            self.ws_status['orders']['message_count'] = int(self.ws_status['orders'].get('message_count', 0) or 0) + 1
            self.ws_status['orders']['last_event_at'] = datetime.now().isoformat()
        detail = f"WS trade {order_id or '-'} {symbol or ''} qty {qty} @ Rs {price:.2f}"
        self.feed_log.log(inst_name, "WS_TRADE", detail,
                          {'order_id': order_id, 'symbol': symbol, 'qty': qty, 'price': price})
        if order_id and hasattr(self.order_mgr, 'order_meta') and order_id in self.order_mgr.order_meta:
            meta = self.order_mgr.mark_filled(order_id, price, fill_at=datetime.now())
            if meta:
                self.record_order_event(
                    'FILLED', inst_name,
                    f"WS TRADE fill {symbol or ''} @ Rs {price:.2f}",
                    {'order_id': order_id, 'fill_price': price,
                     'time_to_fill_ms': meta.get('time_to_fill_ms', 0),
                     'source': 'trade_websocket'})

    def _handle_order_ws_position(self, message):
        position = self._ws_message_body(message, 'positions')
        symbol = position.get('symbol') or ''
        inst_name = self._order_instrument('', symbol)
        with self._ws_lock:
            self.ws_status['orders']['message_count'] = int(self.ws_status['orders'].get('message_count', 0) or 0) + 1
            self.ws_status['orders']['last_event_at'] = datetime.now().isoformat()
        self.feed_log.log(inst_name, "WS_POSITION",
                          f"WS position update {symbol or '-'} netQty={position.get('netQty', position.get('net_qty', ''))}",
                          {'symbol': symbol})

    def _handle_order_ws_general(self, message):
        with self._ws_lock:
            self.ws_status['orders']['message_count'] = int(self.ws_status['orders'].get('message_count', 0) or 0) + 1
            self.ws_status['orders']['last_event_at'] = datetime.now().isoformat()
        self.feed_log.log("SYSTEM", "WS_ORDER", f"WS general update: {str(message)[:160]}")

    def _resolve_lot_size(self, inst_name: str) -> int:
        """Resolve the lot size dynamically (from broker, with cache + fallback).
        Result is also stashed on the per-instrument state for the dashboard.
        """
        try:
            ls = fetch_dynamic_lot_size(self.fyers, inst_name)
        except Exception:
            ls = INSTRUMENTS.get(inst_name, {}).get('lot_size', 1)
        # Make the resolved size visible on the per-instrument state
        if inst_name in self.states:
            self.states[inst_name]['lot_size_resolved'] = int(ls)
        return int(ls)

    def _load_pcr_baselines(self):
        """Load per-instrument PCR history used for adaptive OI interpretation."""
        try:
            if os.path.exists(PCR_BASELINE_FILE):
                with open(PCR_BASELINE_FILE, 'r') as f:
                    data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.debug(f"PCR baseline load note: {exc}")
        return {}

    def _save_pcr_baselines(self):
        try:
            atomic_write_json(PCR_BASELINE_FILE, self.pcr_baselines, indent=2)
        except Exception as exc:
            logger.debug(f"PCR baseline save note: {exc}")

    def _apply_pcr_baseline(self, inst_name, analysis):
        """Interpret PCR relative to recent history instead of only fixed bands."""
        if not isinstance(analysis, dict) or analysis.get('oi_valid', True) is False:
            return analysis
        try:
            pcr = float(analysis.get('pcr') or 0)
            if pcr <= 0:
                analysis['oi_valid'] = False
                analysis['invalid_reason'] = 'invalid_pcr'
                analysis['pcr_signal'] = 'INVALID'
                analysis['oi_bias'] = 'INVALID'
                analysis['directional_oi_score'] = 0.0
                return analysis

            now_ts = time.time()
            history = self.pcr_baselines.get(inst_name, [])
            if not isinstance(history, list):
                history = []
            cutoff = now_ts - 5 * 24 * 60 * 60
            history = [
                h for h in history
                if isinstance(h, dict)
                and float(h.get('ts', 0) or 0) >= cutoff
                and float(h.get('pcr', 0) or 0) > 0
            ]
            prior = [float(h.get('pcr')) for h in history if float(h.get('pcr', 0) or 0) > 0]
            baseline = float(np.median(prior)) if len(prior) >= 5 else 0.0

            history.append({'ts': now_ts, 'pcr': round(pcr, 3)})
            self.pcr_baselines[inst_name] = history[-300:]
            self._save_pcr_baselines()

            if baseline > 0:
                deviation = pcr / baseline
                analysis['pcr_baseline'] = round(baseline, 3)
                analysis['pcr_deviation'] = round(deviation, 3)
                if deviation >= 1.15:
                    analysis['pcr_relative_signal'] = 'BULLISH'
                    analysis['pcr_signal'] = 'BULLISH'
                    analysis['oi_bias'] = 'BULLISH'
                    analysis['pcr_strength'] = max(float(analysis.get('pcr_strength', 0) or 0),
                                                   min((deviation - 1.0) / 0.25, 1.0))
                elif deviation <= 0.85:
                    analysis['pcr_relative_signal'] = 'BEARISH'
                    analysis['pcr_signal'] = 'BEARISH'
                    analysis['oi_bias'] = 'BEARISH'
                    analysis['pcr_strength'] = max(float(analysis.get('pcr_strength', 0) or 0),
                                                   min((1.0 - deviation) / 0.25, 1.0))
                else:
                    analysis['pcr_relative_signal'] = 'NEUTRAL'
                    if analysis.get('pcr_signal') in ('BULLISH', 'BEARISH') and 0.7 <= pcr <= 1.3:
                        analysis['pcr_signal'] = 'NEUTRAL'
                        analysis['oi_bias'] = 'NEUTRAL'
                        analysis['pcr_strength'] = 0.0
            else:
                analysis['pcr_baseline'] = None
                analysis['pcr_deviation'] = None
                analysis['pcr_relative_signal'] = 'WARMING_UP'
        except Exception as exc:
            logger.debug(f"[{inst_name}] PCR baseline note: {exc}")
        return analysis

    def _get_option_qty(self, inst_name):
        """Calculate option quantity based on lots.
        Honors strategy-filter `_size_multiplier` stashed by `_execute_entry`
        (score-weighted sizing × win-streak greed protection). Default = 1.0
        so existing behavior is unchanged when no filters are enabled.
        Lot size is now resolved dynamically from the broker each session.
        """
        lot_size = self._resolve_lot_size(inst_name)
        # Per-instrument lot count, falling back to global `lots`
        per_inst_lots = (self.states.get(inst_name, {}).get('lots')
                          if hasattr(self, 'states') else None)
        base_lots = int(per_inst_lots if per_inst_lots is not None
                          else self.params.get('lots', 1))
        # Optional size multiplier (0.1..1.0). Round to nearest lot, minimum 1.
        try:
            mult = float(self.states.get(inst_name, {}).get('_size_multiplier', 1.0))
        except Exception:
            mult = 1.0
        effective_lots = max(1, round(base_lots * mult))
        return lot_size * effective_lots

    def _read_available_funds(self):
        """Return broker available funds for sizing; never raises."""
        if self.paper or not self.fyers or not hasattr(self.fyers, 'funds'):
            return None, "paper/no funds endpoint"
        try:
            resp = self.fyers.funds()
            if isinstance(resp, dict) and (resp.get('s') == 'ok' or str(resp.get('code', '')) == '200'):
                return _extract_available_funds_for_live(resp)
            return None, (resp.get('message') if isinstance(resp, dict) else "funds unavailable")
        except Exception as exc:
            return None, f"funds error: {str(exc)[:60]}"

    def _resize_option_qty_to_available_funds(self, inst_name, option_info, qty):
        """Resize option BUY quantity to broker available funds in whole lots.

        Funds are not a deployment gate anymore. They are an execution sizing
        input: if available funds cover fewer lots than configured, trade the
        possible lot count; if they cover zero lots, skip only this instrument.
        """
        if self.paper or not self.params.get('respect_available_funds', True):
            return int(qty)
        if not option_info or option_info.get('is_futures'):
            return int(qty)

        available, source = self._read_available_funds()
        if available is None:
            self.feed_log.log(
                inst_name, "FUNDS",
                f"Funds unavailable ({source}); proceeding with configured qty {qty}")
            return int(qty)

        ltp = float(option_info.get('ltp', 0) or 0)
        lot_size = int(self._resolve_lot_size(inst_name) or 1)
        if ltp <= 0 or lot_size <= 0:
            return int(qty)

        buffer_pct = float(self.params.get('fund_buffer_pct', 5.0) or 0)
        usable = max(0.0, float(available) * (1.0 - buffer_pct / 100.0))
        cost_per_lot = ltp * lot_size
        max_lots = int(usable // max(cost_per_lot, 1))
        requested_lots = max(1, int(qty) // lot_size)

        self.states.get(inst_name, {})['available_funds'] = round(float(available), 2)
        self.states.get(inst_name, {})['available_funds_source'] = source

        if max_lots <= 0:
            msg = (
                f"Available funds ₹{available:,.0f} cannot cover one lot "
                f"of {option_info.get('symbol')} (≈₹{cost_per_lot:,.0f}/lot)"
            )
            logger.info(f"[{inst_name}] FUNDS BLOCK: {msg}")
            self.feed_log.log(inst_name, "BLOCKED", msg, {
                'available_funds': available,
                'cost_per_lot': cost_per_lot,
                'symbol': option_info.get('symbol'),
            })
            self._bump_block_counter(inst_name, 'insufficient_available_funds')
            try:
                self.record_order_event('REJECTED', inst_name, msg)
            except Exception:
                pass
            return 0

        if max_lots < requested_lots:
            new_qty = max_lots * lot_size
            msg = (
                f"Qty resized by available funds: {requested_lots} lots → "
                f"{max_lots} lots (₹{available:,.0f} available)"
            )
            logger.info(f"[{inst_name}] {msg}")
            self.feed_log.log(inst_name, "FUNDS", msg, {
                'available_funds': available,
                'old_qty': qty,
                'new_qty': new_qty,
                'cost_per_lot': cost_per_lot,
            })
            self.states.get(inst_name, {})['lots'] = max_lots
            return int(new_qty)

        return int(qty)

    def _validate_option_liquidity(self, inst_name, option_info):
        """Block option entries whose live bid/ask spread is too wide."""
        if not self.params.get('liquidity_check', True):
            return True
        if not option_info or option_info.get('is_futures'):
            return True

        symbol = option_info.get('symbol')

        def _reject(msg, bucket, extra=None):
            logger.info(f"[{inst_name}] LIQUIDITY BLOCK: {msg}")
            payload = {'symbol': symbol}
            if extra:
                payload.update(extra)
            self.feed_log.log(inst_name, "BLOCKED", msg, payload)
            self._bump_block_counter(inst_name, bucket)
            try:
                self.record_order_event('REJECTED', inst_name, msg, payload)
            except Exception:
                pass
            return False

        if option_info.get('estimated_ltp') and not self.params.get('allow_estimated_option_ltp', False):
            return _reject(
                f"Estimated option premium blocked for {symbol}; waiting for broker quote",
                'estimated_option_ltp',
                {'ltp': option_info.get('ltp'), 'quote_source': option_info.get('quote_source')})

        quote = None
        try:
            quote = fetch_live_quote(self.fyers, symbol)
        except Exception:
            quote = None

        if quote:
            option_info['ltp'] = _safe_float(quote.get('ltp'), option_info.get('ltp', 0))
            option_info['bid'] = _safe_float(quote.get('bid'), option_info.get('bid', 0))
            option_info['ask'] = _safe_float(quote.get('ask'), option_info.get('ask', 0))
            option_info['spread_pct'] = _safe_float(
                quote.get('spread_pct'), option_info.get('spread_pct', 0))
            option_info['quote_age_s'] = _quote_age_seconds(quote)
            option_info['quote_source'] = quote.get('_source', option_info.get('quote_source', ''))

        require_valid_quote = bool(self.params.get('require_valid_option_quote', True))
        ltp = _safe_float(option_info.get('ltp'), 0)
        if require_valid_quote and not quote:
            return _reject(
                f"No live broker quote for {symbol}; trade skipped",
                'missing_option_quote',
                {'quote_source': option_info.get('quote_source')})
        if require_valid_quote and ltp <= 0:
            return _reject(
                f"Invalid option quote for {symbol}: LTP={ltp:.2f}",
                'invalid_option_quote',
                {'ltp': ltp, 'quote_source': option_info.get('quote_source')})

        quote_age_s = option_info.get('quote_age_s')
        max_age = float(
            self.params.get('max_option_quote_age_sec',
                            self.params.get('max_quote_age_sec', 10)) or 0)
        if max_age > 0 and quote_age_s is not None and float(quote_age_s) > max_age:
            return _reject(
                f"Stale option quote for {symbol}: {float(quote_age_s):.1f}s > {max_age:.1f}s",
                'stale_option_quote',
                {'quote_age_s': round(float(quote_age_s), 2), 'max_quote_age_sec': max_age})

        spread_pct = _safe_float(option_info.get('spread_pct'), 0)
        max_spread = float(self.params.get('max_spread_pct', 3.0) or 0)
        if max_spread > 0 and spread_pct > max_spread:
            msg = (
                f"Spread too wide for {symbol}: {spread_pct:.2f}% "
                f"> {max_spread:.2f}%"
            )
            return _reject(msg, 'wide_spread', {
                'bid': option_info.get('bid'),
                'ask': option_info.get('ask'),
                'spread_pct': round(spread_pct, 3),
                'max_spread_pct': max_spread,
            })
        return True

    def _entry_type_key(self, entry_type):
        return str(entry_type or 'UNKNOWN').strip().upper() or 'UNKNOWN'

    def _entry_type_stats_for(self, entry_type):
        today = date.today().isoformat()
        if getattr(self, 'entry_type_daily_stats_date', today) != today:
            self.entry_type_daily_stats_date = today
            self.entry_type_daily_stats = {}
        key = self._entry_type_key(entry_type)
        return self.entry_type_daily_stats.setdefault(
            key, {'trades': 0, 'wins': 0, 'losses': 0, 'be': 0, 'net_pnl': 0.0})

    def _entry_type_block_reason(self, entry_type):
        key = self._entry_type_key(entry_type)
        blocked = {self._entry_type_key(t) for t in (self.params.get('blocked_entry_types') or [])}
        if key in blocked:
            return f"{entry_type} disabled by safety profile"

        stats = self._entry_type_stats_for(key)
        caps = self.params.get('entry_type_daily_loss_caps') or {}
        caps_norm = {self._entry_type_key(k): v for k, v in caps.items()} if isinstance(caps, dict) else {}
        loss_cap = int(caps_norm.get(
            key, self.params.get('entry_type_daily_loss_cap_default', 2)) or 0)
        if loss_cap > 0 and int(stats.get('losses', 0) or 0) >= loss_cap:
            return f"{entry_type} paused after {stats.get('losses', 0)} loss(es) today"

        loss_cap_pct = float(self.params.get('entry_type_daily_loss_cap_pct', 1.0) or 0)
        capital = float(self.params.get('capital', 100000) or 0)
        if loss_cap_pct > 0 and capital > 0 and float(stats.get('net_pnl', 0) or 0) <= -(capital * loss_cap_pct / 100.0):
            return (
                f"{entry_type} paused after net PnL "
                f"Rs {float(stats.get('net_pnl', 0) or 0):+,.0f} today")
        return None

    def _record_entry_type_result(self, entry_type, result, net_pnl):
        try:
            stats = self._entry_type_stats_for(entry_type)
            stats['trades'] = int(stats.get('trades', 0) or 0) + 1
            stats['net_pnl'] = float(stats.get('net_pnl', 0) or 0) + float(net_pnl or 0)
            if result == 'WIN':
                stats['wins'] = int(stats.get('wins', 0) or 0) + 1
            elif result == 'LOSS':
                stats['losses'] = int(stats.get('losses', 0) or 0) + 1
            else:
                stats['be'] = int(stats.get('be', 0) or 0) + 1
        except Exception as exc:
            logger.debug(f"Entry-type stats note: {exc}")

    def _cross_tf_registry_key(self, inst_name):
        if not (self.params.get('cross_tf_consensus', True) and self.cross_tf_group):
            return None
        return (str(self.cross_tf_group), str(inst_name), str(self.cross_tf_id))

    def _update_cross_tf_registry(self, inst_name, *, pending_signal=None):
        key = self._cross_tf_registry_key(inst_name)
        if key is None:
            return
        state = self.states.get(inst_name, {})
        pos = state.get('position') or {}
        now_ts = time.time()
        with _CROSS_TF_LOCK:
            group, instrument, tf_id = key
            _CROSS_TF_REGISTRY[key] = {
                'group': group,
                'instrument': instrument,
                'tf_id': tf_id,
                'label': self.label,
                'updated_at': now_ts,
                'running': bool(self.running),
                'position_dir': int(pos.get('direction', 0) or 0) if pos else 0,
                'pending_dir': (
                    int(pending_signal.get('direction', 0) or 0)
                    if pending_signal else 0
                ),
                'pending_type': pending_signal.get('type') if pending_signal else None,
            }

    def _check_cross_tf_consensus(self, inst_name, signal):
        """Prevent simultaneous opposing entries from parallel TF traders."""
        if not (self.params.get('cross_tf_consensus', True) and self.cross_tf_group):
            return True

        now_ts = time.time()
        ttl = float(self.params.get('cross_tf_signal_ttl_sec', 180) or 180)
        direction = int(signal.get('direction', 0) or 0)
        group = str(self.cross_tf_group)
        tf_id = str(self.cross_tf_id)
        opposite = []
        aligned = []

        with _CROSS_TF_LOCK:
            stale = [
                key for key, rec in _CROSS_TF_REGISTRY.items()
                if now_ts - float(rec.get('updated_at', 0) or 0) > ttl
            ]
            for key in stale:
                _CROSS_TF_REGISTRY.pop(key, None)

            for rec in _CROSS_TF_REGISTRY.values():
                if rec.get('group') != group or rec.get('instrument') != inst_name:
                    continue
                if str(rec.get('tf_id')) == tf_id:
                    continue
                peer_dir = int(rec.get('position_dir') or rec.get('pending_dir') or 0)
                if peer_dir == 0:
                    continue
                if peer_dir == -direction:
                    opposite.append(rec.get('label') or rec.get('tf_id'))
                elif peer_dir == direction:
                    aligned.append(rec.get('label') or rec.get('tf_id'))

            _CROSS_TF_REGISTRY[(group, inst_name, tf_id)] = {
                'group': group,
                'instrument': inst_name,
                'tf_id': tf_id,
                'label': self.label,
                'updated_at': now_ts,
                'running': bool(self.running),
                'position_dir': 0,
                'pending_dir': direction,
                'pending_type': signal.get('type'),
            }

        if opposite:
            msg = (
                f"Cross-TF conflict: {self.label} signal opposes "
                f"{', '.join(map(str, opposite))}"
            )
            logger.info(f"[{inst_name}] {msg}")
            self.feed_log.log(inst_name, "BLOCKED", msg)
            self._bump_block_counter(inst_name, 'cross_tf_conflict')
            try:
                self.record_order_event('REJECTED', inst_name, msg)
            except Exception:
                pass
            return False

        if aligned:
            old = signal.get('conviction', 'UNKNOWN')
            if old == 'MEDIUM':
                signal['conviction'] = 'HIGH'
                signal['position_scale'] = max(float(signal.get('position_scale', 0.5) or 0.5), 0.75)
            elif old == 'HIGH':
                signal['conviction'] = 'EXTREME'
                signal['position_scale'] = max(float(signal.get('position_scale', 0.75) or 0.75), 1.0)
            signal['cross_tf_aligned'] = aligned
            self.feed_log.log(
                inst_name, "CONSENSUS",
                f"Cross-TF aligned with {', '.join(map(str, aligned))}; "
                f"conviction {old}→{signal.get('conviction', old)}")
        return True

    def _clear_cross_tf_pending(self, inst_name):
        key = self._cross_tf_registry_key(inst_name)
        if key is None:
            return
        with _CROSS_TF_LOCK:
            rec = _CROSS_TF_REGISTRY.get(key)
            if rec:
                rec['pending_dir'] = 0
                rec['pending_type'] = None
                rec['updated_at'] = time.time()

    def _calculate_option_sl_tp(self, signal, option_info, direction, inst_name=None):
        """
        Convert spot-level SL/TP to option premium SL/TP.

        Modes:
          - 'premium_pct' (APEX default): TP is entry premium × 5/10/25% targets
          - 'rr': Uses delta approximation: option_move ~ delta * spot_move
          - 'pct': Legacy account-capital target mode
        """
        delta = abs(option_info['delta'])
        entry_premium = option_info['ltp']
        spot_risk = signal['risk']

        # SL is always ATR-based (user preference)
        premium_sl_change = delta * spot_risk
        max_option_loss_pct = float(self.params.get('max_option_loss_pct', 30.0) or 30.0)
        max_option_loss_pct = min(max(max_option_loss_pct, 1.0), 90.0)
        option_loss_floor = entry_premium * (1.0 - max_option_loss_pct / 100.0)
        option_sl = max(entry_premium - premium_sl_change, option_loss_floor)

        tp_mode = self.params.get('tp_mode', 'rr')

        apex_t1_pct = float(self.params.get('apex_premium_target_t1_pct', 5.0) or 5.0)
        apex_t2_pct = float(self.params.get('apex_premium_target_t2_pct', 10.0) or 10.0)
        apex_t3_pct = float(self.params.get('apex_premium_target_t3_pct', 25.0) or 25.0)

        if tp_mode == 'premium_pct':
            option_tp1 = entry_premium * (1.0 + apex_t1_pct / 100.0)
            option_tp2 = entry_premium * (1.0 + apex_t2_pct / 100.0)
            signal['option_tp3'] = round(entry_premium * (1.0 + apex_t3_pct / 100.0), 2)
            logger.info(
                f"  📊 APEX Premium Mode: TP1/TP2/TP3 = "
                f"+{apex_t1_pct:.1f}%/+{apex_t2_pct:.1f}%/+{apex_t3_pct:.1f}% premium")
        elif tp_mode == 'pct':
            # Percentage-of-capital target mode
            # target_profit = capital × tp_pct / 100
            # per_unit_move = target_profit / qty
            # option_tp = entry_premium + per_unit_move
            capital = self.params.get('capital', 100000)
            qty = self._get_option_qty(inst_name) if inst_name else INSTRUMENTS.get('NIFTY', {}).get('lot_size', 50)
            tp1_pct = self.params.get('tp1_pct', 5.0)
            tp2_pct = self.params.get('tp2_pct', 10.0)

            tp1_profit = capital * tp1_pct / 100.0
            tp2_profit = capital * tp2_pct / 100.0

            tp1_per_unit = tp1_profit / max(qty, 1)
            tp2_per_unit = tp2_profit / max(qty, 1)

            option_tp1 = entry_premium + tp1_per_unit
            option_tp2 = entry_premium + tp2_per_unit

            logger.info(f"  📊 PCT Mode: Capital ₹{capital:,.0f} × {tp1_pct}% = ₹{tp1_profit:,.0f} target")
            logger.info(f"     Qty={qty} → TP1=₹{option_tp1:.2f} (+₹{tp1_per_unit:.2f}), TP2=₹{option_tp2:.2f} (+₹{tp2_per_unit:.2f})")
        else:
            # Classic R:R mode
            tp1_spot_move = abs(signal['tp1'] - signal['entry'])
            premium_tp1_change = delta * tp1_spot_move
            option_tp1 = entry_premium + premium_tp1_change

            tp2_spot_move = abs(signal['tp2'] - signal['entry'])
            premium_tp2_change = delta * tp2_spot_move
            option_tp2 = entry_premium + premium_tp2_change

        # Theta-aware premium floors from BUSINESS_LOGIC §2.6. Even when the
        # spot-based target is tiny, option buyers need enough premium expansion
        # to pay for theta, spread, and brokerage.
        theta_tp_floor_pct = float(self.params.get('theta_tp_floor_pct', apex_t1_pct) or 0)
        theta_tp2_floor_pct = float(self.params.get('theta_tp2_floor_pct', apex_t2_pct) or 0)
        if theta_tp_floor_pct > 0:
            option_tp1 = max(option_tp1, entry_premium * (1.0 + theta_tp_floor_pct / 100.0))
        if theta_tp2_floor_pct > 0:
            option_tp2 = max(
                option_tp2,
                entry_premium * (1.0 + max(theta_tp2_floor_pct, theta_tp_floor_pct) / 100.0),
                option_tp1,
            )

        return {
            'sl': round(option_sl, 2),
            'tp1': round(option_tp1, 2),
            'tp2': round(option_tp2, 2),
            'tp3': round(float(signal.get('option_tp3', option_tp2) or option_tp2), 2),
            'entry_premium': entry_premium,
        }

    def _refresh_oi_analysis(self, inst_name, spot_price=0, ttl_sec=None):
        """Refresh option-chain OI/PCR analysis on a TTL and return latest cache."""
        if not self.params.get('oi_enabled', True):
            return self.oi_data.get(inst_name)
        try:
            ttl = float(ttl_sec if ttl_sec is not None else self.params.get('oi_cache_ttl_sec', 1800))
        except Exception:
            ttl = 1800.0
        cache_key = inst_name
        now_ts = time.time()
        if now_ts - float(self.oi_cache_time.get(cache_key, 0) or 0) <= max(30.0, ttl):
            return self.oi_data.get(inst_name)
        try:
            chain = fetch_option_chain(
                self.fyers,
                inst_name,
                ttl_sec=self.params.get('option_chain_cache_ttl_sec', 180),
                error_cooldown_sec=self.params.get('option_chain_error_cooldown_sec', 300),
            )
            if chain:
                analysis = analyze_oi(chain, spot_price)
                if analysis:
                    analysis = self._apply_pcr_baseline(inst_name, analysis)
                    if chain.get('stale'):
                        analysis['stale'] = True
                        analysis['invalid_reason'] = analysis.get('invalid_reason') or 'stale_option_chain_cache'
                    self.oi_data[inst_name] = analysis
                    self.oi_cache_time[cache_key] = now_ts
            else:
                # A failed OI refresh should not hammer FYERS every candle.
                # Keep the previous analysis, mark it stale, and honor the TTL.
                prior = self.oi_data.get(inst_name)
                if isinstance(prior, dict):
                    prior = dict(prior)
                    prior['stale'] = True
                    prior['invalid_reason'] = prior.get('invalid_reason') or 'option_chain_unavailable'
                    self.oi_data[inst_name] = prior
                self.oi_cache_time[cache_key] = now_ts
        except Exception as exc:
            logger.debug(f"[{inst_name}] OI refresh note: {exc}")
            self.oi_cache_time[cache_key] = now_ts
        return self.oi_data.get(inst_name)

    def _check_exit_conditions(self, inst_name, current_data, advance_bar=True):
        """Check if current position needs to be exited."""
        state = self.states[inst_name]
        pos = state['position']
        if pos is None:
            return None

        row = current_data.iloc[-1]
        atr = row['atr14'] if not np.isnan(row['atr14']) else 1
        ist_time = int(row.get('ist_time', 1000))
        bars_held = int(pos.get('bars_held', 0) or 0) + (1 if advance_bar else 0)
        pos['bars_held'] = bars_held

        # Session end auto-close (per-exchange)
        exchange = INSTRUMENTS.get(inst_name, {}).get('exchange', 'NSE')
        sess_close = SESSION_TIMES.get(exchange, SESSION_TIMES['NSE'])['session_close']
        # FIX 2.5: honor the user-configured force_close param (default 1510 NSE)
        # so the ToD exit fires 5 min before session_close as recommended by
        # BUSINESS_LOGIC_IMPROVISATION 2.5 — no carry into illiquid wind-down.
        force_close = int(self.params.get('force_close', sess_close - 5))
        if ist_time >= force_close or ist_time >= sess_close:
            return 'SESSION_END'

        # Hard loss stop: do not depend only on option quotes. Some FYERS
        # option symbols can be unavailable in paper/sim runs, but the spot SL
        # from the entry signal is still enough to prevent full premium decay.
        spot_now = None
        try:
            direction = int(pos.get('direction', 0) or 0)
            sl_spot = float(pos.get('sl_spot', 0) or 0)
            spot_quote = fetch_live_quote(self.fyers, self.get_spot_symbol(inst_name))
            if spot_quote and float(spot_quote.get('ltp', 0) or 0) > 0:
                spot_now = float(spot_quote.get('ltp') or 0)
            elif 'close' in row:
                spot_now = float(row.get('close') or 0)
            if sl_spot > 0 and spot_now and bars_held >= 1:
                if direction == 1 and spot_now <= sl_spot:
                    logger.info(f"[{inst_name}] SPOT SL HIT: spot ₹{spot_now:.2f} <= SL ₹{sl_spot:.2f}")
                    self.feed_log.log(inst_name, "SL_HIT",
                        f"Spot SL hit: ₹{spot_now:.2f} <= ₹{sl_spot:.2f}")
                    return 'SL'
                if direction == -1 and spot_now >= sl_spot:
                    logger.info(f"[{inst_name}] SPOT SL HIT: spot ₹{spot_now:.2f} >= SL ₹{sl_spot:.2f}")
                    self.feed_log.log(inst_name, "SL_HIT",
                        f"Spot SL hit: ₹{spot_now:.2f} >= ₹{sl_spot:.2f}")
                    return 'SL'
        except Exception as exc:
            logger.debug(f"[{inst_name}] Spot SL check note: {exc}")

        # Reversal guard: when price/trend and OI/PCR now contradict the open
        # trade, exit immediately instead of waiting for profit-only ST_FLIP or
        # session-end cleanup. This is intentionally loss-side capable.
        try:
            oi_ttl = float(self.params.get(
                'reversal_guard_oi_ttl_sec',
                min(float(self.params.get('oi_cache_ttl_sec', 1800) or 1800), 300.0),
            ) or 300.0)
            oi_analysis = self._refresh_oi_analysis(
                inst_name,
                spot_price=spot_now or float(row.get('close', 0) or 0),
                ttl_sec=oi_ttl,
            )
            decision = _evaluate_reversal_guard(
                pos, row, oi_analysis, self.params, spot_now=spot_now)
            if decision:
                pos['last_reversal_guard'] = decision
                state['last_reversal_guard'] = decision
                confirmations = ', '.join(decision.get('confirmations', [])[:5])
                logger.info(
                    f"[{inst_name}] REVERSAL EXIT: {decision.get('opposite_bias')} "
                    f"confirmation ({confirmations})")
                self.feed_log.log(inst_name, "EXIT",
                    f"Reversal guard: {confirmations}", decision)
                return decision.get('exit_reason', 'REVERSAL_EXIT')
        except Exception as exc:
            logger.debug(f"[{inst_name}] Reversal guard note: {exc}")

        # ── V9.3: STAGED PROFIT MANAGEMENT — lock 5-10% minimum ──
        # Uses actual option premium quotes for real P&L tracking
        STAGE_BE_TRIGGER = 3.0       # Move SL to breakeven at +3% premium
        STAGE_LOCK5_TRIGGER = 8.0    # Lock 5% when premium hits +8%
        STAGE_LOCK5_FLOOR = 5.0      # Minimum 5% locked
        STAGE_LOCK8_TRIGGER = 12.0   # Lock 8% when premium hits +12%
        STAGE_LOCK8_FLOOR = 8.0      # Minimum 8% locked
        STAGE_TRAIL_TRIGGER = 15.0   # Start trailing at 70% of peak after +15%
        STAGE_TRAIL_PCT = 0.70       # Trail at 70% of peak premium
        MIN_PROFIT_TARGET = 5.0      # Don't do voluntary exits below 5% premium profit

        if pos.get('entry_premium') and bars_held >= 2:
            try:
                opt_quote = fetch_live_quote(self.fyers, pos['option_symbol'])
                if opt_quote:
                    current_premium = opt_quote['ltp']
                    entry_premium = pos['entry_premium']
                    pnl_pct = (current_premium - entry_premium) / max(entry_premium, 1) * 100
                    peak_pnl = pos.get('peak_premium_pct', 0)
                    peak_pnl = max(peak_pnl, pnl_pct)
                    pos['peak_premium_pct'] = peak_pnl
                    profit_stage = pos.get('profit_stage', 0)

                    # ── Stage transitions (only move UP) ──
                    if profit_stage == 0 and pnl_pct >= STAGE_BE_TRIGGER:
                        profit_stage = 1
                        # Move option SL to entry + 0.5% (breakeven + buffer)
                        new_sl = entry_premium * 1.005
                        if new_sl > pos.get('current_sl', 0):
                            pos['current_sl'] = round(new_sl, 2)
                            if pos.get('sl_order_id'):
                                self.order_mgr.modify_sl(pos['sl_order_id'], pos['current_sl'])
                            logger.info(f"[{inst_name}] STAGE 1 (BE): Premium +{pnl_pct:.1f}% → SL moved to ₹{pos['current_sl']:.2f}")
                            self.feed_log.log(inst_name, "STAGED_SL", f"Stage 1 BE lock: SL → ₹{pos['current_sl']:.2f}")
                        pos['profit_stage'] = 1

                    if profit_stage <= 1 and pnl_pct >= STAGE_LOCK5_TRIGGER:
                        profit_stage = 2
                        # Lock 5% profit: SL = entry × 1.05
                        new_sl = entry_premium * (1.0 + STAGE_LOCK5_FLOOR / 100.0)
                        if new_sl > pos.get('current_sl', 0):
                            pos['current_sl'] = round(new_sl, 2)
                            if pos.get('sl_order_id'):
                                self.order_mgr.modify_sl(pos['sl_order_id'], pos['current_sl'])
                            logger.info(f"[{inst_name}] STAGE 2 (LOCK 5%): Premium +{pnl_pct:.1f}% → SL locks ₹{pos['current_sl']:.2f} (+5%)")
                            self.feed_log.log(inst_name, "STAGED_SL", f"Stage 2: 5% profit locked at ₹{pos['current_sl']:.2f}")
                        pos['profit_stage'] = 2

                    if profit_stage <= 2 and pnl_pct >= STAGE_LOCK8_TRIGGER:
                        profit_stage = 3
                        new_sl = entry_premium * (1.0 + STAGE_LOCK8_FLOOR / 100.0)
                        if new_sl > pos.get('current_sl', 0):
                            pos['current_sl'] = round(new_sl, 2)
                            if pos.get('sl_order_id'):
                                self.order_mgr.modify_sl(pos['sl_order_id'], pos['current_sl'])
                            logger.info(f"[{inst_name}] STAGE 3 (LOCK 8%): Premium +{pnl_pct:.1f}% → SL locks ₹{pos['current_sl']:.2f} (+8%)")
                            self.feed_log.log(inst_name, "STAGED_SL", f"Stage 3: 8% profit locked at ₹{pos['current_sl']:.2f}")
                        pos['profit_stage'] = 3

                    if profit_stage <= 3 and pnl_pct >= STAGE_TRAIL_TRIGGER:
                        profit_stage = 4
                        pos['profit_stage'] = 4
                        logger.info(f"[{inst_name}] STAGE 4 (TRAIL): Premium +{pnl_pct:.1f}% → trailing at 70% of peak")
                        self.feed_log.log(inst_name, "STAGED_SL", f"Stage 4: Aggressive trailing active (peak +{peak_pnl:.1f}%)")

                    if profit_stage == 4:
                        # Trail at 70% of peak premium profit
                        trail_floor_pct = peak_pnl * STAGE_TRAIL_PCT
                        trail_sl = entry_premium * (1.0 + trail_floor_pct / 100.0)
                        if trail_sl > pos.get('current_sl', 0):
                            pos['current_sl'] = round(trail_sl, 2)
                            if pos.get('sl_order_id'):
                                self.order_mgr.modify_sl(pos['sl_order_id'], pos['current_sl'])
                            logger.info(f"[{inst_name}] TRAIL UPDATE: Peak +{peak_pnl:.1f}% → SL at +{trail_floor_pct:.1f}% (₹{pos['current_sl']:.2f})")
                            self.feed_log.log(inst_name, "TRAIL_SL", f"Trail: lock {trail_floor_pct:.1f}% of peak {peak_pnl:.1f}%")

                    if self.params.get('theta_sl_tighten', True):
                        after_bars = int(self.params.get('theta_tighten_after_bars', 12) or 12)
                        theta_per_day = abs(float(pos.get('entry_theta', 0) or 0))
                        if theta_per_day > 0 and bars_held >= after_bars:
                            try:
                                res_int = max(1, int(self.resolution))
                            except Exception:
                                res_int = 5
                            bars_per_day = max(1.0, 6.5 * 60.0 / res_int)
                            mult = float(self.params.get('theta_tighten_mult', 1.0) or 1.0)
                            theta_floor = entry_premium + (theta_per_day / bars_per_day * bars_held * mult)
                            # Only raise the SL below live premium; otherwise the normal SL hit
                            # check handles the exit without issuing an impossible modify.
                            if theta_floor > pos.get('current_sl', 0) and current_premium > theta_floor:
                                pos['current_sl'] = round(theta_floor, 2)
                                if pos.get('sl_order_id'):
                                    self.order_mgr.modify_sl(pos['sl_order_id'], pos['current_sl'])
                                logger.info(
                                    f"[{inst_name}] THETA SL: bars={bars_held}, "
                                    f"theta/day=₹{theta_per_day:.2f} → SL ₹{pos['current_sl']:.2f}")
                                self.feed_log.log(
                                    inst_name, "GREEKS",
                                    f"Theta SL tightened to ₹{pos['current_sl']:.2f} "
                                    f"after {bars_held} bars")

                    pos['prev_pnl_pct'] = pnl_pct

                    # ── Profit-based exits ──

                    # PROFIT FADE: was above 10%+ and now fading >35% from local peak
                    if pnl_pct >= MIN_PROFIT_TARGET and bars_held >= 5:
                        prev_pnl = pos.get('prev_pnl_pct', 0)
                        if peak_pnl >= 10.0 and pnl_pct < peak_pnl * 0.65:
                            logger.info(f"[{inst_name}] PROFIT FADE: peak +{peak_pnl:.1f}%, now +{pnl_pct:.1f}% — locking {pnl_pct:.1f}%")
                            self.feed_log.log(inst_name, "EXIT", f"Profit fade: +{pnl_pct:.1f}% (peak was +{peak_pnl:.1f}%)")
                            return 'PROFIT_FADE'

                    # FIX 10.4: SL hit check via option premium.
                    # This is correct for OPTION BUYERS (both LONG and SHORT spot direction):
                    # - When you BUY a CALL (LONG): premium rises with spot → SL is a floor price
                    # - When you BUY a PUT (SHORT): premium rises as spot falls → same floor logic
                    # premium <= current_sl means premium has fallen below the protective floor.
                    # Do NOT invert by direction here — the SL is always a minimum premium floor.
                    if current_premium <= pos.get('current_sl', 0) and bars_held >= 3:
                        locked_pnl = (pos['current_sl'] - entry_premium) / max(entry_premium, 1) * 100
                        if locked_pnl >= MIN_PROFIT_TARGET:
                            logger.info(f"[{inst_name}] TRAIL_SL_LOCK: Premium hit staged SL at +{locked_pnl:.1f}%")
                            self.feed_log.log(inst_name, "EXIT", f"Staged SL lock: +{locked_pnl:.1f}% profit secured")
                            return 'TRAIL_SL_LOCK'
                        logger.info(
                            f"[{inst_name}] OPTION SL HIT: premium ₹{current_premium:.2f} "
                            f"<= SL ₹{pos.get('current_sl', 0):.2f}")
                        self.feed_log.log(inst_name, "SL_HIT",
                            f"Option SL hit: premium ₹{current_premium:.2f} "
                            f"<= ₹{pos.get('current_sl', 0):.2f}")
                        return 'SL'

            except Exception as e:
                logger.debug(f"[{inst_name}] Staged profit check error: {e}")

        # Stale exit — with DTE-adaptive theta timer (APEX v5.0 Section 16)
        stale_limit = self.params['stale_bars']
        # If DTE info is available on the position, use theta_exit_bars for tighter exit
        pos_dte = pos.get('dte')
        if pos_dte is not None and int(pos_dte) > 0:
            theta_limit = theta_exit_bars(int(pos_dte), self.params)
            if theta_limit > 0:
                stale_limit = min(stale_limit, theta_limit)
        if bars_held > stale_limit:
            return 'STALE'

        # Exhaustion exit
        direction = pos['direction']
        if direction == 1 and row.get('bull_exhaustion', False):
            return 'EXHAUST'
        if direction == -1 and row.get('bear_exhaustion', False):
            return 'EXHAUST'

        # V9.4: SuperTrend flip — only exit if estimated premium is profitable
        # Never exit ST_FLIP at a loss. Removed "held long enough, exit regardless" branch.
        st_flip_now = False
        if direction == 1 and row.get('st_bear', False):
            st_flip_now = True
        if direction == -1 and row.get('st_bull', False):
            st_flip_now = True

        if st_flip_now:
            prev_flips = pos.get('st_flip_count', 0)
            pos['st_flip_count'] = prev_flips + 1
            if bars_held >= 4 and pos['st_flip_count'] >= 2:
                # V9.4: Only exit ST_FLIP if at profit target
                est_pnl = pos.get('peak_premium_pct', 0)
                if est_pnl >= MIN_PROFIT_TARGET:
                    return 'ST_FLIP'
                # else: hold — don't exit at a loss on ST flip
        else:
            pos['st_flip_count'] = 0  # Reset if ST flips back

        # V9.3: ATR-based trailing (supplementary to staged SL — staged always wins)
        # After TP1 hit, ATR trail provides an additional floor
        if pos.get('tp1_hit', False):
            spot_quote = fetch_live_quote(self.fyers, self.get_spot_symbol(inst_name))
            if spot_quote:
                current_spot = spot_quote['ltp']
                trail_atr = self.params['trail_atr_mult'] * atr

                if direction == 1:
                    new_trail = current_spot - trail_atr
                    old_trail = pos.get('trail_sl_spot', 0)
                    if new_trail > old_trail:
                        pos['trail_sl_spot'] = new_trail
                        delta = abs(pos.get('delta', 0.45))
                        new_option_sl = pos['entry_premium'] + delta * (new_trail - pos['spot_entry'])
                        # Only update if ATR trail is ABOVE staged SL (staged always wins)
                        if new_option_sl > pos.get('current_sl', 0):
                            pos['current_sl'] = round(new_option_sl, 2)
                            if pos.get('sl_order_id'):
                                self.order_mgr.modify_sl(pos['sl_order_id'], pos['current_sl'])
                            logger.info(f"[{inst_name}] ATR Trail SL: spot {new_trail:.2f} -> option ₹{pos['current_sl']:.2f}")
                            self.feed_log.log(inst_name, "TRAIL_SL",
                                f"ATR trail raised: spot ₹{new_trail:.2f} → option SL ₹{pos['current_sl']:.2f}")
                else:  # SHORT spot direction (holding PE — premium rises as spot falls)
                    # FIX 10.4: ATR trail for PE buyers.
                    # When spot falls, the PE premium rises. Trail SL is still a FLOOR on premium.
                    # The formula: new_sl = entry + delta * (entry_spot - new_trail_spot)
                    # This correctly tracks upward SL movement as spot falls and PE premium grows.
                    new_trail = current_spot + trail_atr
                    old_trail = pos.get('trail_sl_spot', 999999)
                    if new_trail < old_trail:
                        pos['trail_sl_spot'] = new_trail
                        delta = abs(pos.get('delta', 0.45))
                        new_option_sl = pos['entry_premium'] + delta * (pos['spot_entry'] - new_trail)
                        if new_option_sl > pos.get('current_sl', 0):
                            pos['current_sl'] = round(new_option_sl, 2)
                            if pos.get('sl_order_id'):
                                self.order_mgr.modify_sl(pos['sl_order_id'], pos['current_sl'])
                            logger.info(f"[{inst_name}] ATR Trail SL (PE): spot {new_trail:.2f} -> option ₹{pos['current_sl']:.2f}")
                            self.feed_log.log(inst_name, "TRAIL_SL",
                                f"ATR trail raised (PE): spot ₹{new_trail:.2f} → option SL ₹{pos['current_sl']:.2f}")

        # =====================
        # V7.4: GREEKS-AWARE EXIT CHECKS
        # =====================
        inst = INSTRUMENTS.get(inst_name, {})
        is_mcx = inst.get('is_mcx', False)
        if not is_mcx and pos.get('opt_type') not in (None, 'FUT'):
            try:
                _expiry = get_next_expiry(inst_name)
                _T = max((_expiry - date.today()).days, 0.5) / 365.0

                # Theta-aware exit: if theta decay is HIGH and trade has small profit, take it
                theta_rate = greeks_engine.theta_decay_rate(_T)
                if theta_rate in ("HIGH", "EXTREME"):
                    opt_quote = fetch_live_quote(self.fyers, pos['option_symbol'])
                    if opt_quote:
                        current_premium = opt_quote['ltp']
                        entry_premium = pos.get('entry_premium', current_premium)
                        pnl_pct = (current_premium - entry_premium) / max(entry_premium, 1) * 100
                        # Take small profits (>2%) when theta is eating premium
                        if pnl_pct > 2.0 and theta_rate == "EXTREME":
                            logger.info(f"[{inst_name}] THETA EXIT: Extreme theta decay with "
                                        f"{pnl_pct:.1f}% profit — locking in gains")
                            self.feed_log.log(inst_name, "GREEKS",
                                f"Theta exit: {theta_rate} decay, P&L +{pnl_pct:.1f}%")
                            return 'THETA_EXIT'
                        elif pnl_pct > 5.0 and theta_rate == "HIGH":
                            logger.info(f"[{inst_name}] THETA EXIT: High theta decay with "
                                        f"{pnl_pct:.1f}% profit — locking in gains")
                            self.feed_log.log(inst_name, "GREEKS",
                                f"Theta exit: {theta_rate} decay, P&L +{pnl_pct:.1f}%")
                            return 'THETA_EXIT'

                # OI wall target: tighten trail when approaching OI walls
                put_wall = pos.get('put_wall', 0)
                call_wall = pos.get('call_wall', 0)
                spot_quote = fetch_live_quote(self.fyers, self.get_spot_symbol(inst_name))
                if spot_quote and (put_wall > 0 or call_wall > 0):
                    current_spot = spot_quote['ltp']
                    # For LONG: if approaching call_wall (resistance), tighten
                    if direction == 1 and call_wall > 0:
                        dist_to_wall = (call_wall - current_spot) / max(atr, 1)
                        if 0 < dist_to_wall < 0.5 and pos.get('tp1_hit', False):
                            logger.info(f"[{inst_name}] OI WALL EXIT: Price near call wall "
                                        f"₹{call_wall:.0f} (dist={dist_to_wall:.2f} ATR)")
                            self.feed_log.log(inst_name, "OI_WALL",
                                f"Near call wall ₹{call_wall:.0f} — exiting")
                            return 'OI_WALL'
                    # For SHORT: if approaching put_wall (support), tighten
                    if direction == -1 and put_wall > 0:
                        dist_to_wall = (current_spot - put_wall) / max(atr, 1)
                        if 0 < dist_to_wall < 0.5 and pos.get('tp1_hit', False):
                            logger.info(f"[{inst_name}] OI WALL EXIT: Price near put wall "
                                        f"₹{put_wall:.0f} (dist={dist_to_wall:.2f} ATR)")
                            self.feed_log.log(inst_name, "OI_WALL",
                                f"Near put wall ₹{put_wall:.0f} — exiting")
                            return 'OI_WALL'

            except Exception as e:
                logger.debug(f"[{inst_name}] Greeks exit check note: {e}")

        return None

    def _validate_entry_live(self, inst_name, signal):
        """
        Real-time tick validation before entry.
        Fetches live quote and confirms price hasn't moved too far from signal.
        This closes the backtest-vs-live accuracy gap.
        """
        spot_sym = self.get_spot_symbol(inst_name)
        if spot_sym is None:
            return True  # Can't validate, proceed

        quote = fetch_live_quote(self.fyers, spot_sym)
        if quote is None:
            return True  # Can't validate, proceed

        quote_age = _quote_age_seconds(quote)
        max_age = float(self.params.get('max_quote_age_sec', 10) or 10)
        if quote_age is not None and quote_age > max_age:
            logger.info(f"[{inst_name}] VALIDATION NOTE: quote stale "
                        f"({quote_age:.1f}s > {max_age:.1f}s); keeping signal price")
            self.feed_log.log(inst_name, "SIGNAL",
                f"Live quote stale ({quote_age:.1f}s); keeping candle signal price",
                {'quote_age_s': round(quote_age, 1), 'max_quote_age_s': max_age})
            return True

        live_price = quote['ltp']
        signal_price = signal['entry']
        atr = signal['atr']

        # Check 1: Price hasn't moved more than 0.5 ATR from signal
        price_drift = abs(live_price - signal_price)
        if price_drift > atr * 0.5:
            logger.info(f"[{inst_name}] VALIDATION FAIL: Price drifted ₹{price_drift:.2f} "
                        f"(>{atr*0.5:.2f} = 0.5 ATR) from signal price ₹{signal_price:.2f}")
            self.feed_log.log(inst_name, "SIGNAL",
                f"Signal REJECTED — price drift ₹{price_drift:.2f} > 0.5 ATR",
                {'signal_price': signal_price, 'live_price': live_price, 'atr': atr})
            return False

        # High-precision entries should still be moving with the signal at order time.
        if self.params.get('high_precision_mode', True):
            direction = int(signal.get('direction', 0) or 0)
            if direction == 1 and live_price < signal_price:
                logger.info(f"[{inst_name}] VALIDATION FAIL: Live price ₹{live_price:.2f} "
                            f"fell below signal entry ₹{signal_price:.2f}")
                self.feed_log.log(inst_name, "SIGNAL",
                    "Signal REJECTED - precision confirmation failed",
                    {'signal_price': signal_price, 'live_price': live_price, 'direction': direction})
                return False
            if direction == -1 and live_price > signal_price:
                logger.info(f"[{inst_name}] VALIDATION FAIL: Live price ₹{live_price:.2f} "
                            f"rose above signal entry ₹{signal_price:.2f}")
                self.feed_log.log(inst_name, "SIGNAL",
                    "Signal REJECTED - precision confirmation failed",
                    {'signal_price': signal_price, 'live_price': live_price, 'direction': direction})
                return False

        # Check 2: For LONG, current price shouldn't be below SL
        if signal['direction'] == 1 and live_price < signal['sl']:
            logger.info(f"[{inst_name}] VALIDATION FAIL: Live price ₹{live_price:.2f} "
                        f"already below SL ₹{signal['sl']:.2f}")
            self.feed_log.log(inst_name, "SIGNAL",
                f"Signal REJECTED — price below SL", {'live_price': live_price, 'sl': signal['sl']})
            return False

        # Check 3: For SHORT, current price shouldn't be above SL
        if signal['direction'] == -1 and live_price > signal['sl']:
            logger.info(f"[{inst_name}] VALIDATION FAIL: Live price ₹{live_price:.2f} "
                        f"already above SL ₹{signal['sl']:.2f}")
            self.feed_log.log(inst_name, "SIGNAL",
                f"Signal REJECTED — price above SL", {'live_price': live_price, 'sl': signal['sl']})
            return False

        # Update signal entry to current live price for better accuracy
        signal['entry'] = live_price
        logger.info(f"[{inst_name}] VALIDATION OK: Live ₹{live_price:.2f} "
                    f"(drift ₹{price_drift:.2f} < 0.5 ATR)")
        return True

    def _execute_entry(self, inst_name, signal):
        """Execute a trade entry with option chain."""
        state = self.states[inst_name]
        direction = signal['direction']
        dir_str = "LONG" if direction == 1 else "SHORT"
        entry_block = self._entry_type_block_reason(signal.get('type'))
        if entry_block:
            logger.info(f"[{inst_name}] ENTRY TYPE BLOCK: {entry_block}")
            self.feed_log.log(inst_name, "BLOCKED", entry_block, {'entry_type': signal.get('type')})
            self._bump_block_counter(inst_name, f"entry_type:{self._entry_type_key(signal.get('type')).lower()}")
            try:
                self.record_order_event('REJECTED', inst_name, entry_block, {'entry_type': signal.get('type')})
            except Exception:
                pass
            return False

        # ── APEX v5.0: Correlation check — max 2 correlated indices at once ──
        try:
            open_inst = [i for i in self.instruments
                         if self.states.get(i, {}).get('position') is not None
                         and i != inst_name]
            corr_ok, corr_reason = check_correlation_limit(inst_name, open_inst, self.params)
            if not corr_ok:
                logger.info(f"[{inst_name}] CORRELATION BLOCK: {corr_reason}")
                self.feed_log.log(inst_name, "BLOCKED", f"Correlation: {corr_reason}")
                self._bump_block_counter(inst_name, 'correlation_limit')
                try:
                    self.record_order_event('REJECTED', inst_name, f"Correlation: {corr_reason}")
                except Exception:
                    pass
                return False
        except Exception as e:
            logger.debug(f"[{inst_name}] Correlation check note: {e}")
        # ─────────────────────────────────────────────────────────────────────

        # ── FIX 2.2: Pre-entry capital guard — configurable drawdown block ──
        # `max_entry_drawdown_pct`: block new entries after this % daily loss (default 3%).
        # Set to 0 in params to disable the pre-entry guard.
        total_daily_pnl = sum(s.get('daily_pnl', 0) for s in self.states.values())
        capital = self.params.get('capital', 100000)
        max_entry_dd_pct = self.params.get('max_entry_drawdown_pct', 2.0)  # configurable
        if max_entry_dd_pct > 0 and total_daily_pnl <= -(capital * max_entry_dd_pct / 100.0):
            logger.warning(f"[{inst_name}] Entry BLOCKED — daily drawdown "
                           f"₹{total_daily_pnl:+,.0f} exceeds {max_entry_dd_pct}% of capital")
            self.feed_log.log(inst_name, "BLOCKED",
                f"Entry blocked — drawdown ₹{total_daily_pnl:+,.0f} > {max_entry_dd_pct}% guard")
            self._bump_block_counter(inst_name, 'daily_drawdown_guard')
            return False
        # ─────────────────────────────────────────────────────────────────

        # ── FIX 5.5: MCX max-loss-per-lot guard ──────────────────────────
        # A single CRUDEOIL lot can lose more than the daily risk budget on
        # one ATR move. Block when potential_loss > risk_budget × 3.
        try:
            _inst = INSTRUMENTS.get(inst_name, {})
            if _inst.get('is_mcx'):
                _atr = float(signal.get('atr', signal.get('risk', 0)) or 0)
                _lot_size = self._resolve_lot_size(inst_name)
                potential_loss = _atr * _lot_size
                risk_budget = capital * float(self.params.get('risk_pct', 1.5)) / 100.0
                if risk_budget > 0 and potential_loss > risk_budget * 3:
                    logger.warning(f"[{inst_name}] MCX entry BLOCKED — potential loss "
                                    f"₹{potential_loss:,.0f} > 3× risk budget ₹{risk_budget:,.0f}")
                    self.feed_log.log(inst_name, "BLOCKED",
                        f"MCX risk too high: potential ₹{potential_loss:,.0f} vs "
                        f"budget ₹{risk_budget:,.0f}")
                    self._bump_block_counter(inst_name, 'mcx_loss_cap')
                    return False
        except Exception:
            pass  # never block entry on guard-computation error
        # ─────────────────────────────────────────────────────────────────

        logger.info(f"\n{'='*60}")
        logger.info(f"  SIGNAL: {signal['type']} {dir_str} on {inst_name}")
        logger.info(f"  Score: {signal['score']} | Conf: {signal['conf']} | "
                    f"APEX: {signal.get('apex_score', 'NA')} | RSI: {signal['rsi']:.1f}")
        logger.info(f"  Spot: ₹{signal['entry']:.2f} | SL: ₹{signal['sl']:.2f} | TP1: ₹{signal['tp1']:.2f}")
        logger.info(f"{'='*60}")

        # Feed log: signal detected
        self.feed_log.log(inst_name, "SIGNAL",
            f"{signal['type']} {dir_str} | Score:{signal['score']} Conf:{signal['conf']} "
            f"APEX:{signal.get('apex_score', 'NA')} RSI:{signal['rsi']:.1f}",
            {'entry': signal['entry'], 'sl': signal['sl'], 'tp1': signal['tp1'],
             'apex_score': signal.get('apex_score'),
             'apex_breakdown': signal.get('apex_breakdown'),
             'apex_missing': signal.get('apex_missing')})

        # Real-time validation — confirm price hasn't drifted
        if not self._validate_entry_live(inst_name, signal):
            return False

        # ─────────────────────────────────────────────────────────────────────
        # V7.6 STRATEGY GUARDRAILS — opt-in filters (params dict flags).
        # When all flags are off, this block is a no-op (parity with old code).
        # See uimp.strategy.strategy_filters for the full spec of each flag.
        # ─────────────────────────────────────────────────────────────────────
        try:
            # evaluate_entry_filters is imported at module level from uimp.strategy.strategy_filters
            now = datetime.now()
            now_hhmm = now.hour * 100 + now.minute
            sess_start = int(self.params.get('session_start', 935))
            force_close = int(self.params.get('force_close', 1510))
            # Last few candle directions (for multi-bar confirmation)
            dir_hist = state.get('_recent_candle_dirs', [])
            # `bars_since_last_exit` already maintained by the trader (state)
            bars_since_exit = int(state.get('bars_since_exit', 999))

            filt = evaluate_entry_filters(
                now_hhmm=now_hhmm,
                session_start_hhmm=sess_start,
                force_close_hhmm=force_close,
                consec_losses=int(state.get('consec_losses', 0)),
                consec_wins=int(state.get('consec_wins', 0)),
                score=float(signal.get('score', 0)),
                min_score=float(self.params.get('min_score', 25)),
                direction=int(direction),
                direction_history=dir_hist,
                bars_since_last_exit=bars_since_exit,
                params=self.params,
            )
            if not filt['allowed'] and (signal.get('scout_mode') or signal.get('range_scalp')):
                hard_blocks = [
                    b for b in (filt.get('blocks') or [])
                    if not str(b).startswith('need ')
                ]
                if len(hard_blocks) != len(filt.get('blocks') or []):
                    filt = dict(filt)
                    filt['blocks'] = hard_blocks
                    filt['allowed'] = len(hard_blocks) == 0
            if not filt['allowed']:
                reason = " · ".join(filt['blocks'])
                logger.info(f"[{inst_name}] STRATEGY FILTER BLOCK: {reason}")
                self.feed_log.log(inst_name, "BLOCKED", f"Strategy filter: {reason}")
                # Bucket the rejection by the first block category for the dashboard
                _bucket = filt['blocks'][0].split(':')[0] if filt['blocks'] else 'strategy_filter'
                self._bump_block_counter(inst_name, f"filter:{_bucket}")
                try:
                    self.record_order_event('REJECTED', inst_name,
                                              f"Strategy filter: {reason}")
                except Exception:
                    pass
                return False
            # Stash the size multiplier so position-sizing downstream can honor it.
            # Combine the optional strategy filter, conviction scale and APEX
            # session/VIX scales conservatively by taking the smallest multiplier.
            filt_mult = float(filt.get('size_multiplier', 1.0))
            sig_mult = float(signal.get('position_scale', 1.0) or 1.0)
            state['_size_multiplier'] = max(0.1, min(filt_mult, sig_mult))
        except ImportError:
            state['_size_multiplier'] = max(0.1, min(
                float(state.get('_size_multiplier', 1.0) or 1.0),
                float(signal.get('position_scale', 1.0) or 1.0)))
        except Exception as e:
            logger.debug(f"[{inst_name}] Strategy filter note: {e}")
            state['_size_multiplier'] = max(0.1, min(
                float(state.get('_size_multiplier', 1.0) or 1.0),
                float(signal.get('position_scale', 1.0) or 1.0)))
        # ─────────────────────────────────────────────────────────────────────

        if not self._check_cross_tf_consensus(inst_name, signal):
            return False

        # =====================
        # Premium-sell candidate guard.
        # The original branch labelled a trade as "premium sell" but still used
        # the option-buy execution path. Until a proper SELL + buy-to-cover exit
        # model exists, never let that incomplete mandate place a live order.
        # =====================
        regime_info = self.states[inst_name].get('current_regime', {})
        current_regime = signal.get('regime') or (
            regime_info.get('regime', 'RANGING') if isinstance(regime_info, dict) else 'RANGING')
        premium_sell_candidate = (
            current_regime in ('RANGING', 'VOLATILE')
            and signal.get('conviction') == 'EXTREME'
        )
        if premium_sell_candidate and self.params.get('allow_premium_sell_mode', False):
            self.feed_log.log(inst_name, "BLOCKED",
                "Premium sell mode is disabled for live execution until SELL-side "
                "entry, protective BUY exits, and margin checks are implemented")
            self._bump_block_counter(inst_name, 'premium_sell_mode_not_implemented')
            try:
                self.record_order_event(
                    'REJECTED', inst_name,
                    'Premium sell candidate blocked: execution path not implemented')
            except Exception:
                pass
            return False
        if premium_sell_candidate:
            self.feed_log.log(inst_name, "STRATEGY",
                f"Premium sell candidate in {current_regime} skipped; "
                "continuing with directional option-buy execution")

        # V7.4: Regime-aware strike selection via GreeksEngine
        regime_name = signal.get('regime', 'RANGING')
        regime_params = signal.get('regime_params', {})
        target_delta = regime_params.get('target_delta', 0.45)

        # Check IV crush risk and theta decay for NSE options
        inst = INSTRUMENTS[inst_name]
        is_mcx = inst.get('is_mcx', False)
        if not is_mcx:
            expiry = get_next_expiry(inst_name)
            dte_days = max(0, (expiry - date.today()).days)
            T = max(dte_days, 1) / 365.0
            iv_snapshot = get_india_vix_snapshot(self.fyers)
            iv_sigma = float(iv_snapshot.get('sigma') or 0.15)
            vix_value = float(iv_snapshot.get('vix') or 0.0)
            vix_source = str(iv_snapshot.get('source') or '')
            theta_rate = greeks_engine.theta_decay_rate(T)
            iv_crush = greeks_engine.iv_crush_risk(T, iv_sigma)

            if self.params.get('apex_profile_enabled', True):
                min_dte = int(self.params.get('apex_min_dte_for_naked_buy', 3) or 3)
                if dte_days < min_dte:
                    msg = (
                        f"APEX DTE gate: DTE={dte_days} < {min_dte}; "
                        "naked option buys disabled, spread execution not implemented")
                    logger.info(f"[{inst_name}] {msg}")
                    self.feed_log.log(inst_name, "BLOCKED", msg, {'expiry': str(expiry), 'dte': dte_days})
                    self._bump_block_counter(inst_name, 'apex_dte_gate')
                    return False

                vix_block = float(self.params.get('apex_vix_block', 20.0) or 20.0)
                if vix_value >= vix_block and vix_source != 'fallback':
                    msg = f"APEX VIX gate: India VIX {vix_value:.1f} >= {vix_block:.1f}"
                    logger.info(f"[{inst_name}] {msg}")
                    self.feed_log.log(inst_name, "BLOCKED", msg, {
                        'vix': vix_value, 'vix_source': vix_source})
                    self._bump_block_counter(inst_name, 'apex_vix_panic')
                    return False

                vix_reduce_2 = float(self.params.get('apex_vix_reduce_2', 18.0) or 18.0)
                vix_reduce_1 = float(self.params.get('apex_vix_reduce_1', 15.0) or 15.0)
                if vix_value >= vix_reduce_2 and vix_source != 'fallback':
                    state['_size_multiplier'] = max(0.1, min(
                        float(state.get('_size_multiplier', 1.0) or 1.0), 0.50))
                    signal['apex_vix_size_mult'] = 0.50
                elif vix_value >= vix_reduce_1 and vix_source != 'fallback':
                    state['_size_multiplier'] = max(0.1, min(
                        float(state.get('_size_multiplier', 1.0) or 1.0), 0.75))
                    signal['apex_vix_size_mult'] = 0.75
                signal['apex_vix'] = vix_value
                signal['apex_vix_source'] = vix_source
                signal['apex_dte'] = dte_days

            # If EXTREME theta decay and not using ITM strikes, skip entry
            if theta_rate == "EXTREME" and target_delta < 0.60:
                logger.info(f"[{inst_name}] Entry SKIPPED — EXTREME theta decay "
                            f"(DTE={T*365:.1f}d) with delta={target_delta:.2f}")
                self.feed_log.log(inst_name, "GREEKS",
                    f"Entry skipped — theta EXTREME, delta too low ({target_delta:.2f})")
                return False

            # If HIGH IV crush risk, force ITM strikes
            if iv_crush >= 0.7:
                old_delta = target_delta
                target_delta = max(target_delta, 0.60)
                if old_delta != target_delta:
                    logger.info(f"[{inst_name}] IV crush risk HIGH ({iv_crush:.2f}) — "
                                f"delta adjusted {old_delta:.2f} -> {target_delta:.2f}")

            # If HIGH theta and small DTE, use ITM
            if theta_rate == "HIGH" and target_delta < 0.55:
                target_delta = 0.55
                logger.debug(f"[{inst_name}] Theta HIGH — delta bumped to 0.55")

        # Select instrument (options for NSE, futures for MCX)
        option = select_instrument(self.fyers, inst_name, direction,
                                   target_delta=target_delta)
        if option is None:
            logger.error(f"Could not select instrument for {inst_name}")
            self.feed_log.log(inst_name, "ERROR", "Could not select trading instrument")
            state.setdefault('last_signal_funnel', {})['last_block'] = 'option_selection_failed'
            self._clear_cross_tf_pending(inst_name)
            return False
        state.setdefault('last_signal_funnel', {})['option_selected'] = 1

        if self.params.get('apex_profile_enabled', True) and not option.get('is_futures', False):
            abs_delta = abs(float(option.get('delta', 0) or 0))
            delta_min = float(self.params.get('apex_delta_min', 0.40) or 0.40)
            delta_max = float(self.params.get('apex_delta_max', 0.60) or 0.60)
            if abs_delta < delta_min or abs_delta > delta_max:
                msg = (
                    f"APEX delta gate: |delta|={abs_delta:.2f} outside "
                    f"{delta_min:.2f}-{delta_max:.2f}")
                logger.info(f"[{inst_name}] {msg}")
                self.feed_log.log(inst_name, "BLOCKED", msg, {
                    'symbol': option.get('symbol'),
                    'delta': option.get('delta'),
                    'strike': option.get('strike'),
                })
                self._bump_block_counter(inst_name, 'apex_delta_gate')
                self._clear_cross_tf_pending(inst_name)
                return False

        if not self._validate_option_liquidity(inst_name, option):
            self._clear_cross_tf_pending(inst_name)
            return False

        self._ensure_market_ws_symbols([option.get('symbol')])
        is_futures = option.get('is_futures', False)
        qty = self._get_option_qty(inst_name)
        qty = self._resize_option_qty_to_available_funds(inst_name, option, qty)
        if qty <= 0:
            self._clear_cross_tf_pending(inst_name)
            return False
        lot_size = int(self._resolve_lot_size(inst_name) or
                       INSTRUMENTS.get(inst_name, {}).get('lot_size', 1) or 1)
        lots = max(1, int(qty) // max(lot_size, 1))

        tp_mode = self.params.get('tp_mode', 'rr')

        if is_futures:
            # MCX Futures: SL is ATR-based (direct spot price)
            if tp_mode == 'pct':
                # Percentage-of-capital targets for futures
                capital = self.params.get('capital', 100000)
                tp1_pct = self.params.get('tp1_pct', 5.0)
                tp2_pct = self.params.get('tp2_pct', 10.0)
                tp1_move = (capital * tp1_pct / 100.0) / max(qty, 1)
                tp2_move = (capital * tp2_pct / 100.0) / max(qty, 1)
                if direction == 1:
                    fut_tp1 = option['ltp'] + tp1_move
                    fut_tp2 = option['ltp'] + tp2_move
                else:
                    fut_tp1 = option['ltp'] - tp1_move
                    fut_tp2 = option['ltp'] - tp2_move
                opt_levels = {
                    'sl': round(signal['sl'], 2),
                    'tp1': round(fut_tp1, 2),
                    'tp2': round(fut_tp2, 2),
                    'entry_premium': option['ltp'],
                }
                logger.info(f"  📊 PCT Mode: Capital ₹{capital:,.0f} × {tp1_pct}%/{ tp2_pct}% targets")
                logger.info(f"     TP1=₹{fut_tp1:.2f} (+₹{tp1_move:.2f}), TP2=₹{fut_tp2:.2f} (+₹{tp2_move:.2f})")
            else:
                opt_levels = {
                    'sl': round(signal['sl'], 2),
                    'tp1': round(signal['tp1'], 2),
                    'tp2': round(signal['tp2'], 2),
                    'entry_premium': option['ltp'],
                }
            logger.info(f"  Futures: {option['symbol']}")
            logger.info(f"  LTP: ₹{option['ltp']:.2f} | Direction: {dir_str}")
            logger.info(f"  SL: ₹{opt_levels['sl']:.2f} | TP1: ₹{opt_levels['tp1']:.2f} | TP2: ₹{opt_levels['tp2']:.2f}")
            logger.info(f"  Qty: {qty} ({lots} lots)")
        else:
            # NSE/BSE Options: convert to option premium levels
            opt_levels = self._calculate_option_sl_tp(signal, option, direction, inst_name)
            logger.info(f"  Option: {option['symbol']} ({option['opt_type']})")
            logger.info(f"  Strike: {option['strike']} | Delta: {option['delta']:.3f}")
            logger.info(f"  Premium: ₹{option['ltp']:.2f}")
            logger.info(f"  Option SL: ₹{opt_levels['sl']:.2f} | TP1: ₹{opt_levels['tp1']:.2f} | TP2: ₹{opt_levels['tp2']:.2f}")
            logger.info(f"  Qty: {qty} | Investment: ₹{option['ltp'] * qty:,.2f}")
            # V7.4: Log Greeks data
            try:
                _expiry = option.get('expiry') or get_next_expiry(inst_name)
                _T = max((_expiry - date.today()).days, 1) / 365.0
                _greeks = greeks_engine.calc_all_greeks(
                    option['spot_price'], option['strike'], _T, 0.07,
                    float(option.get('iv_sigma') or 0.15), option['opt_type'])
                option['entry_theta'] = float(_greeks.get('theta', 0) or 0)
                option['entry_gamma'] = float(_greeks.get('gamma', 0) or 0)
                option['entry_vega'] = float(_greeks.get('vega', 0) or 0)
                logger.info(f"  Greeks: D={_greeks['delta']:.3f} G={_greeks['gamma']:.5f} "
                            f"Th={_greeks['theta']:.2f} V={_greeks['vega']:.2f} | "
                            f"Regime={signal.get('regime', 'N/A')} | "
                            f"ThetaRate={greeks_engine.theta_decay_rate(_T)}")
                self.feed_log.log(inst_name, "GREEKS",
                    f"D={_greeks['delta']:.3f} G={_greeks['gamma']:.5f} "
                    f"Th={_greeks['theta']:.2f}/day V={_greeks['vega']:.2f} | "
                    f"{_greeks['moneyness']} | Regime={signal.get('regime', 'N/A')}")
            except Exception as e:
                logger.debug(f"Greeks calculation note: {e}")

        # Place entry order
        # For futures: side = 1 (BUY) for LONG, -1 (SELL) for SHORT
        # For options: always BUY (CE for long, PE for short)
        entry_side = direction if is_futures else 1
        entry_order_type = 'MARKET'
        if (not is_futures) and self.params.get('use_limit_entry_orders', True):
            entry_order_type = 'LIMIT'
        # Pass the expected entry price so OrderManager can capture slippage on fill.
        entry_order_id = self.order_mgr.place_entry_order(
            option['symbol'], qty, entry_side, price=option.get('ltp', 0),
            order_type=entry_order_type,
            limit_buffer_pct=self.params.get('entry_limit_buffer_pct', 0.25))
        if entry_order_id is None:
            self._clear_cross_tf_pending(inst_name)
            reject_reason = (
                getattr(self.order_mgr, 'last_error', None)
                or f"Broker rejected entry for {option['symbol']}"
            )
            reject_response = getattr(self.order_mgr, 'last_response', None)
            reject_bucket = 'broker_order_rejected'
            reject_text = str(reject_reason).lower()
            if 'whitelist' in reject_text and 'ip' in reject_text:
                reject_bucket = 'broker_ip_not_whitelisted'
            elif 'auth' in reject_text or 'token' in reject_text:
                reject_bucket = 'broker_auth_failed'
            state['last_broker_reject'] = reject_reason
            state['last_broker_reject_at'] = datetime.now().isoformat()
            self.feed_log.log(inst_name, "BLOCKED",
                f"Broker rejected entry for {option['symbol']}: {reject_reason}", {
                    'symbol': option['symbol'],
                    'qty': qty,
                    'lots': lots,
                    'broker_response': reject_response,
                })
            self._bump_block_counter(inst_name, reject_bucket)
            try:
                self.record_order_event('REJECTED', inst_name,
                                          f"Broker rejected {option['symbol']}: {reject_reason}",
                                          {'symbol': option['symbol'], 'qty': qty,
                                           'lots': lots, 'broker_response': reject_response})
            except Exception:
                pass
            return False
        self._register_order_ref(entry_order_id, inst_name, 'ENTRY')

        # In paper mode, mark the order filled at the same price (no broker latency).
        # In REAL mode, synchronously wait for a confirmed fill before protective
        # SL/TP placement. This prevents orphan protective orders on rejected or
        # partially-filled entries.
        entry_fill_meta = None
        try:
            if self.paper:
                entry_fill_meta = self.order_mgr.mark_filled(entry_order_id, option.get('ltp', 0))
            else:
                # Build a callback so the FILLED event appears in the order timeline
                _inst_snap = inst_name
                _sym_snap = option.get('symbol', '')
                _exp_snap = option.get('ltp', 0)

                def _on_fill(oid, meta):
                    try:
                        self.record_order_event(
                            'FILLED', _inst_snap,
                            f"FILLED {_sym_snap} @ ₹{meta.get('fill_price', 0):.2f} "
                            f"(slip={meta.get('slippage_pts', 0):.2f}pts "
                            f"ttf={meta.get('time_to_fill_ms', 0)}ms)",
                            {'order_id': oid,
                             'fill_price': meta.get('fill_price', 0),
                             'slippage_pts': meta.get('slippage_pts', 0),
                             'time_to_fill_ms': meta.get('time_to_fill_ms', 0),
                             'expected_price': _exp_snap})
                    except Exception:
                        pass

                entry_fill_meta = self.order_mgr.poll_fill(
                    entry_order_id, max_wait_s=10, _event_callback=_on_fill)
        except Exception:
            entry_fill_meta = None
        if not entry_fill_meta or not entry_fill_meta.get('fill_price'):
            try:
                self.order_mgr.cancel_order(entry_order_id)
            except Exception:
                pass
            self.feed_log.log(inst_name, "BLOCKED",
                f"Entry fill not confirmed for {option['symbol']}; protective SL/TP skipped")
            try:
                self.record_order_event(
                    'REJECTED', inst_name,
                    f"Entry fill not confirmed for {option['symbol']}; order cancel attempted",
                    {'order_id': entry_order_id, 'symbol': option['symbol'], 'qty': qty})
            except Exception:
                pass
            self._bump_block_counter(inst_name, 'entry_fill_not_confirmed')
            self._clear_cross_tf_pending(inst_name)
            return False
        try:
            order_label = "LIMIT" if entry_order_type == 'LIMIT' else "MKT"
            self.record_order_event(
                'PLACED', inst_name,
                f"BUY {qty} {option['symbol']} @ {order_label} (exp ₹{option.get('ltp',0):.2f})",
                {'order_id': entry_order_id, 'symbol': option['symbol'],
                 'qty': qty, 'expected_price': option.get('ltp', 0),
                 'order_type': entry_order_type})
        except Exception:
            pass

        # Place SL order
        sl_side = -direction if is_futures else -1
        sl_order_id = self.order_mgr.place_sl_order(
            option['symbol'], qty, opt_levels['sl'], side=sl_side,
            order_type='SL-L' if self.params.get('use_sl_limit_protection', True) else 'SL-M',
            limit_buffer_pct=self.params.get('sl_limit_buffer_pct', 2.0))
        self._register_order_ref(sl_order_id, inst_name, 'SL')

        # FIX 10.2: Place TP1 order (half quantity for options, full for futures)
        # Round to whole lot size to avoid Fyers rejecting fractional-lot orders.
        # e.g. 3 lots (225 qty) // 2 = 1 lot remainder, NOT 112 qty (invalid).
        if is_futures:
            tp1_qty = qty
        elif qty > lot_size:
            # Half the lots (not half the qty), rounded down to nearest whole lot
            tp1_lots = max(1, (qty // lot_size) // 2)
            tp1_qty = tp1_lots * lot_size
        else:
            tp1_qty = qty  # single-lot position: exit all at TP1
        tp1_order_id = self.order_mgr.place_tp_order(option['symbol'], tp1_qty, opt_levels['tp1'])
        self._register_order_ref(tp1_order_id, inst_name, 'TP1')

        # Pull execution-quality meta if OrderManager captured it
        order_meta = {}
        try:
            order_meta = (self.order_mgr.order_meta.get(entry_order_id) or {}) \
                if hasattr(self.order_mgr, 'order_meta') else {}
        except Exception:
            order_meta = {}

        # Capital deployed for this trade (rupees) and % of account capital.
        # Captured at entry so the value is *frozen* for this trade's life.
        _entry_prem = float(option.get('ltp', 0) or 0)
        _capital_deployed = round(_entry_prem * qty, 0)
        _capital_total = float(self.params.get('capital', 100000) or 0)
        _capital_pct = (_capital_deployed / _capital_total * 100) if _capital_total > 0 else 0

        # Record position
        state['position'] = {
            'direction': direction,
            'dir_str': dir_str,
            'entry_type': signal['type'],
            'option_symbol': option['symbol'],
            'strike': option['strike'],
            'opt_type': option['opt_type'],
            'delta': option['delta'],
            'entry_premium': option['ltp'],
            # Capital snapshot — used by exit handler & dashboard, kept consistent
            'capital_deployed': _capital_deployed,
            'capital_total': _capital_total,
            'capital_pct': round(_capital_pct, 2),
            # Execution-quality fields (carried to the trade record on exit)
            'expected_price': order_meta.get('expected_price', option.get('ltp', 0)),
            'fill_price': order_meta.get('fill_price', option.get('ltp', 0)),
            'time_to_fill_ms': order_meta.get('time_to_fill_ms', 0),
            'signal_price': option.get('ltp', 0),
            'mode': 'PAPER' if self.paper else 'REAL',
            'spot_entry': signal['entry'],
            'entry_time': datetime.now().isoformat(),
            'sl_spot': signal['sl'],
            'tp1_spot': signal['tp1'],
            'tp2_spot': signal['tp2'],
            'current_sl': opt_levels['sl'],
            'option_tp1': opt_levels['tp1'],
            'option_tp2': opt_levels['tp2'],
            'qty': qty,
            'lots': lots,
            'lot_size': lot_size,
            'tp1_qty': tp1_qty,
            'entry_order_id': entry_order_id,
            'sl_order_id': sl_order_id,
            'tp1_order_id': tp1_order_id,
            'tp2_order_id': None,
            'tp1_hit': False,
            'tp2_hit': False,
            'trail_sl_spot': None,
            'bars_held': 0,
            'score': signal['score'],
            'conf': signal['conf'],
            'rsi': signal['rsi'],
            'adx': signal['adx'],
            'atr': signal['atr'],
            'st_dir': signal['st'],
            # V7.4: Greeks and regime data for exit management
            'regime': signal.get('regime', 'RANGING'),
            'entry_iv': float(option.get('iv_sigma') or 0.15),
            'entry_vix': option.get('vix_value'),
            'entry_theta': float(option.get('entry_theta', 0) or 0),
            'entry_gamma': float(option.get('entry_gamma', 0) or 0),
            'entry_vega': float(option.get('entry_vega', 0) or 0),
            'entry_bid': option.get('bid', 0),
            'entry_ask': option.get('ask', 0),
            'entry_spread_pct': option.get('spread_pct', 0),
            'sl_source': signal.get('sl_source', 'ATR'),
            'put_wall': signal.get('put_wall', 0),
            'call_wall': signal.get('call_wall', 0),
            'oi_directional_score': signal.get('oi_directional_score', 0),
            'oi_bias': signal.get('oi_bias', 'NEUTRAL'),
            # V9.0: Learning engine metadata
            'market_condition': signal.get('market_condition', {}),
            'time_bucket': signal.get('time_bucket', '0000'),
            'learning_confidence': signal.get('learning_confidence', 0),
            'conviction': signal.get('conviction', 'UNKNOWN'),
            'position_scale': signal.get('position_scale', 1.0),
            'apex_score': signal.get('apex_score'),
            'apex_breakdown': signal.get('apex_breakdown', {}),
            'apex_session_phase': signal.get('apex_session_phase'),
        }

        state['trades_today'] += 1
        state['capital_deployed'] = _capital_deployed
        state['capital_total'] = _capital_total
        state['capital_pct'] = round(_capital_pct, 2)
        state['lots'] = lots
        state['qty'] = qty
        state['last_entry_time'] = state['position']['entry_time']
        self.loggers[inst_name].log_entry(state['position'])
        self._update_cross_tf_registry(inst_name)

        # Feed log: entry executed
        self.feed_log.log(inst_name, "ENTRY",
            f"OPENED {dir_str} | {option['symbol']} @ ₹{option['ltp']:.2f} × {qty} | cap ₹{_capital_deployed:,.0f} ({_capital_pct:.1f}%)",
            {'order_id': entry_order_id, 'symbol': option['symbol'], 'premium': option['ltp'],
             'qty': qty, 'capital_deployed': _capital_deployed,
             'capital_total': _capital_total, 'capital_pct': round(_capital_pct, 2)})
        self.feed_log.log(inst_name, "SL_PLACED",
            f"SL @ ₹{opt_levels['sl']:.2f}", {'order_id': sl_order_id})
        self.feed_log.log(inst_name, "TP_PLACED",
            f"TP1 @ ₹{opt_levels['tp1']:.2f} (qty {tp1_qty})", {'order_id': tp1_order_id})

        logger.info(f"  TRADE OPENED: {signal['type']} {dir_str} {inst_name}")
        logger.info(f"  Entry Order: {entry_order_id}")
        state.setdefault('last_signal_funnel', {})['trade_placed'] = 1
        self._broker_snapshot_ts = 0.0
        self.save_session_state()  # Persist to disk
        self._sync_state_store(inst_name)  # Secondary: StateStore atomic sync
        return True

    def _execute_exit(self, inst_name, reason, broker_exit_already_done=False,
                      filled_exit_price=None, filled_order_id=None):
        """Execute trade exit with brokerage & tax deduction."""
        state = self.states[inst_name]
        pos = state['position']
        if pos is None:
            return

        logger.info(f"\n  EXIT: {inst_name} | Reason: {reason}")
        self.feed_log.log(inst_name, "EXIT", f"Exiting position | Reason: {reason}")

        # Get current option price (guard against 0 from illiquid/closed options)
        active_qty = int(pos.get('qty', 0) or 0)
        realized_qty = int(pos.get('realized_qty', 0) or 0)
        realized_gross = float(pos.get('realized_gross_pnl', 0) or 0)
        realized_sell_value = float(pos.get('realized_sell_value', 0) or 0)
        if filled_exit_price and float(filled_exit_price) > 0:
            exit_price = float(filled_exit_price)
        else:
            opt_quote = fetch_live_quote(self.fyers, pos['option_symbol'])
            if opt_quote and opt_quote['ltp'] > 0:
                exit_price = opt_quote['ltp']
            else:
                # Fallback: estimate from spot move × delta
                spot_quote = fetch_live_quote(self.fyers, self.get_spot_symbol(inst_name))
                if spot_quote and spot_quote['ltp'] > 0:
                    spot_now = spot_quote['ltp']
                    delta = abs(pos.get('delta', 0.45))
                    spot_move = spot_now - pos['spot_entry']
                    if pos['direction'] == 1:  # LONG via CE
                        exit_price = max(0.05, pos['entry_premium'] + delta * spot_move)
                    else:  # SHORT via PE
                        exit_price = max(0.05, pos['entry_premium'] - delta * spot_move)
                else:
                    exit_price = pos['entry_premium']  # last resort: flat exit
                logger.warning(f"[{inst_name}] Option LTP=0, using delta-estimated exit: ₹{exit_price:.2f}")

        # Get current spot
        spot_quote = fetch_live_quote(self.fyers, self.get_spot_symbol(inst_name))
        spot_exit = spot_quote['ltp'] if spot_quote else pos['spot_entry']

        if broker_exit_already_done:
            for key in ('sl_order_id', 'tp1_order_id', 'tp2_order_id'):
                oid = pos.get(key)
                if oid and str(oid) != str(filled_order_id or ''):
                    try:
                        self.order_mgr.cancel_order(oid)
                    except Exception:
                        pass
        elif active_qty > 0:
            self.order_mgr.exit_all(pos['option_symbol'], active_qty)

        # Calculate gross PnL
        gross_pnl = realized_gross + ((exit_price - pos['entry_premium']) * active_qty)
        gross_pnl_pct = (gross_pnl / (pos['entry_premium'] * max(active_qty + realized_qty, 1)) * 100
                         if pos['entry_premium'] > 0 else 0)

        # Calculate brokerage & taxes
        inst = INSTRUMENTS[inst_name]
        exchange = inst['exchange']
        is_futures = pos.get('opt_type') == 'FUT'
        total_exit_qty = max(active_qty + realized_qty, active_qty)
        buy_value = pos['entry_premium'] * total_exit_qty
        sell_value = realized_sell_value + (exit_price * active_qty)

        charges = calculate_charges(buy_value, sell_value, total_exit_qty,
                                     exchange=exchange, is_futures=is_futures)

        net_pnl = gross_pnl - charges['total_charges']
        net_pnl_pct = net_pnl / buy_value * 100 if buy_value > 0 else 0

        # V8.3: Quick profit exits are always WIN (we exited in profit)
        if reason in ('QUICK_PROFIT', 'PROFIT_FADE', 'BE_PROTECT', 'TRAIL_SL_LOCK', 'EXHAUST_LOCK', 'ST_FLIP_LOCK', 'SESS_LOCK'):
            result = "WIN" if net_pnl > 0 else "BE"
        else:
            result = "WIN" if net_pnl > 0 else ("LOSS" if net_pnl < -buy_value * 0.02 else "BE")

        # Log charges breakdown
        logger.info(f"  Gross PnL: ₹{gross_pnl:+,.2f}")
        logger.info(f"  Charges: Brokerage ₹{charges['brokerage']:.2f} | "
                     f"STT ₹{charges['stt']:.2f} | ExchTxn ₹{charges['exchange_txn']:.2f} | "
                     f"GST ₹{charges['gst']:.2f} | SEBI ₹{charges['sebi']:.2f} | "
                     f"Stamp ₹{charges['stamp_duty']:.2f}")
        logger.info(f"  Total Charges: ₹{charges['total_charges']:.2f}")
        logger.info(f"  Net PnL: ₹{net_pnl:+,.2f} ({net_pnl_pct:+.1f}%)")

        # Capital fields — taken from the position dict (frozen at entry).
        # Recompute defensively so the record is self-consistent even if pos
        # was populated by an older code path that didn't stamp these.
        _cap_deployed = float(pos.get('capital_deployed') or
                                round(float(pos.get('entry_premium', 0) or 0) * float(pos.get('qty', 0) or 0), 0))
        _cap_total = float(pos.get('capital_total') or self.params.get('capital', 100000))
        _cap_pct = float(pos.get('capital_pct') or
                            ((_cap_deployed / _cap_total * 100) if _cap_total > 0 else 0))

        # Feed log: charges and result
        self.feed_log.log(inst_name, "CHARGES",
            f"Total charges: ₹{charges['total_charges']:.2f} (Brkrg ₹{charges['brokerage']:.0f} + "
            f"STT ₹{charges['stt']:.2f} + Txn ₹{charges['exchange_txn']:.2f} + "
            f"GST ₹{charges['gst']:.2f} + Stamp ₹{charges['stamp_duty']:.2f})",
            charges)
        self.feed_log.log(inst_name, "EXIT",
            f"{result} | Gross ₹{gross_pnl:+,.2f} → Net ₹{net_pnl:+,.2f} after charges ₹{charges['total_charges']:.2f} | cap ₹{_cap_deployed:,.0f}",
            {'exit_price': exit_price, 'gross_pnl': gross_pnl, 'net_pnl': net_pnl,
             'capital_deployed': _cap_deployed, 'capital_total': _cap_total,
             'capital_pct': round(_cap_pct, 2)})

        # Log exit
        trade_record = {
            **pos,
            'qty': total_exit_qty,
            'remaining_exit_qty': active_qty,
            'realized_qty': realized_qty,
            'realized_gross_pnl': realized_gross,
            'exit_time': datetime.now().isoformat(),
            'exit_price': exit_price,
            'exit_reason': reason,
            'spot_exit': spot_exit,
            'gross_pnl': gross_pnl,
            'pnl': net_pnl,           # net PnL after charges
            'pnl_pct': net_pnl_pct,
            'net_pnl': net_pnl,        # alias — dashboards key off net_pnl
            'charges': charges['total_charges'],
            'charges_breakdown': charges,
            'result': result,
            'instrument': inst_name,
            # Capital usage (consistent across CSV, status JSON, trade-card UI, EOD)
            'capital_deployed': _cap_deployed,
            'capital_total': _cap_total,
            'capital_pct': round(_cap_pct, 2),
            # Execution-quality fields (carried from the entry order)
            'mode': 'PAPER' if self.paper else 'REAL',
            'expected_price': pos.get('expected_price', pos.get('entry_premium', 0)),
            'fill_price': pos.get('fill_price', pos.get('entry_premium', 0)),
            'time_to_fill_ms': pos.get('time_to_fill_ms', 0),
            'signal_price': pos.get('signal_price', pos.get('entry_premium', 0)),
        }
        self.loggers[inst_name].log_exit(trade_record)
        self.completed_trades.append(trade_record)
        # FIX QW-12: Cap in-memory list to prevent unbounded RAM growth over long sessions
        if len(self.completed_trades) > 500:
            self.completed_trades = self.completed_trades[-500:]

        # Surface the exit as an order event for the dashboard timeline
        try:
            self.record_order_event(
                'FILLED', inst_name,
                f"EXIT @ ₹{exit_price:.2f} · {reason} · net ₹{net_pnl:+,.0f}",
                {'exit_price': exit_price, 'net_pnl': net_pnl, 'reason': reason})
        except Exception:
            pass

        # Update state with NET PnL
        state['daily_pnl'] += net_pnl
        state['daily_charges'] = state.get('daily_charges', 0) + charges['total_charges']
        state['daily_gross_pnl'] = state.get('daily_gross_pnl', 0) + gross_pnl
        state['daily_capital_used'] = state.get('daily_capital_used', 0) + _cap_deployed
        state['capital_deployed'] = _cap_deployed
        state['capital_total'] = _cap_total
        state['capital_pct'] = round(_cap_pct, 2)
        state['last_exit_time'] = trade_record['exit_time']
        state['last_exit_reason'] = reason
        state['bars_since_exit'] = 0
        # Track BOTH streaks so winstreak-greed-protection has data to read.
        if result == "WIN":
            state['daily_wins'] += 1
            state['last_exit_type'] = 1
            state['consec_losses'] = 0
            state['consec_wins'] = int(state.get('consec_wins', 0)) + 1
        elif result == "LOSS":
            state['daily_losses'] += 1
            state['last_exit_type'] = 2
            state['consec_losses'] += 1
            state['consec_wins'] = 0
        else:
            state['last_exit_type'] = 3
            # BE doesn't reset either streak — preserves prior state
        state['position'] = None
        self._update_cross_tf_registry(inst_name)

        # Notify trading agents
        entry_type = pos.get('entry_type', 'UNKNOWN')
        self._record_entry_type_result(entry_type, result, net_pnl)
        self.agents.on_trade_exit(entry_type, inst_name, result)

        # =====================
        # V9.0: SELF-LEARNING — Record trade + learn from outcome
        # =====================
        if self.learning_enabled and self.trade_memory and self.learning_engine:
            try:
                # Build standardized trade record for learning engine
                market_cond = pos.get('market_condition', {
                    'trend': 'UNKNOWN', 'vix_level': 'NORMAL', 'regime': 'UNKNOWN'
                })
                time_bucket = pos.get('time_bucket', '0000')
                bars_held = pos.get('bars_held', 0)

                learning_record = build_trade_record(
                    entry_price=pos.get('spot_entry', pos.get('entry_premium', 0)),
                    exit_price=spot_exit,
                    sl_price=pos.get('spot_sl', pos.get('sl', 0)),
                    tp_price=pos.get('spot_tp1', pos.get('tp1', 0)),
                    direction=pos.get('direction', 1),
                    strategy=pos.get('entry_type', 'UNKNOWN'),
                    outcome=result,
                    pnl_pct=net_pnl_pct,
                    bars_held=bars_held,
                    score=pos.get('score', 0),
                    confluence=pos.get('conf', 0),
                    market_condition=market_cond,
                    time_bucket=time_bucket,
                    exit_reason=reason,
                )

                # Auto-detect mistakes
                learning_record['mistake'] = detect_trade_mistake(learning_record, self.trade_memory)

                # Record trade in memory
                self.trade_memory.record_trade(learning_record)

                # Learn from trade — generates insights and adapts rules
                learn_result = self.learning_engine.learn_from_trade(learning_record)
                learning_record['learning'] = learn_result.get('learning', '')

                # Save updated memory
                self.trade_memory.save()

                # Log learning results
                if learn_result.get('mistake'):
                    self.feed_log.log(inst_name, "MISTAKE",
                        f"Detected: {learn_result['mistake']}")
                if learn_result.get('learning'):
                    self.feed_log.log(inst_name, "LEARNING",
                        f"{learn_result['learning']}")
                if learn_result.get('rule_changes'):
                    for rc in learn_result['rule_changes']:
                        self.feed_log.log(inst_name, "RULE_CHANGE", rc)
                        logger.info(f"  V9.0 RULE CHANGE: {rc}")

                # Log overall stats update
                overall = self.trade_memory.get_overall_stats()
                strat_wr = self.trade_memory.get_strategy_win_rate(entry_type)
                logger.info(f"  V9.0 Learning: {entry_type} WR={strat_wr}% | "
                            f"Overall WR={overall['win_rate']}% ({overall['total']} trades)")
            except Exception as e:
                logger.error(f"  V9.0 Learning error: {e}")

        logger.info(f"  Result: {result} | Net PnL: ₹{net_pnl:+,.2f} ({net_pnl_pct:+.1f}%)")
        logger.info(f"  Daily Net PnL: ₹{state['daily_pnl']:+,.2f} | Charges: ₹{state['daily_charges']:,.2f} | W/L: {state['daily_wins']}/{state['daily_losses']}")
        self._broker_snapshot_ts = 0.0
        self.save_session_state()  # Persist to disk
        self._sync_state_store(inst_name)  # Secondary: StateStore atomic sync

    def _lookup_order_fill(self, order_id):
        """Best-effort fill metadata lookup from broker orderbook."""
        if not order_id:
            return {}
        try:
            for order in self.order_mgr.get_orderbook():
                if str(order.get('id', '')) != str(order_id):
                    continue
                fill_price = (
                    order.get('tradedPrice')
                    or order.get('averagePrice')
                    or order.get('avgPrice')
                    or order.get('limitPrice')
                    or order.get('price')
                    or 0
                )
                filled_qty = (
                    order.get('filledQty')
                    or order.get('filledQuantity')
                    or order.get('qty')
                    or order.get('quantity')
                    or 0
                )
                return {
                    'fill_price': float(fill_price or 0),
                    'filled_qty': int(float(filled_qty or 0)),
                    'status': order.get('status'),
                }
        except Exception:
            pass
        return {}

    def _handle_protective_order_fill(self, inst_name, order_id):
        """React to SL/TP fills from polling or the order WebSocket."""
        if inst_name not in self.states:
            return False
        state = self.states[inst_name]
        pos = state.get('position')
        if not pos or not order_id:
            return False
        oid = str(order_id)
        if oid == str(pos.get('sl_order_id') or ''):
            fill = self._lookup_order_fill(oid)
            self.record_order_event(
                'FILLED', inst_name, 'Protective SL filled by broker',
                {'order_id': oid, 'role': 'SL', **fill})
            self._execute_exit(
                inst_name, 'SL', broker_exit_already_done=True,
                filled_exit_price=fill.get('fill_price') or pos.get('current_sl'),
                filled_order_id=oid)
            return True
        if oid == str(pos.get('tp1_order_id') or '') and not pos.get('tp1_hit'):
            fill = self._lookup_order_fill(oid)
            pos['tp1_hit'] = True
            fill_price = float(fill.get('fill_price') or pos.get('option_tp1') or 0)
            lot_size = int(pos.get('lot_size') or INSTRUMENTS.get(inst_name, {}).get('lot_size', 1) or 1)
            current_qty = int(pos.get('qty', 0) or 0)
            filled_tp1_qty = int(pos.get('tp1_qty') or fill.get('filled_qty') or 0)
            if filled_tp1_qty <= 0:
                if pos.get('opt_type') == 'FUT':
                    filled_tp1_qty = current_qty
                elif current_qty > lot_size:
                    filled_tp1_qty = max(lot_size, ((current_qty // lot_size) // 2) * lot_size)
                else:
                    filled_tp1_qty = current_qty
            filled_tp1_qty = min(max(filled_tp1_qty, 0), current_qty)
            remaining_qty = max(0, current_qty - filled_tp1_qty)
            if lot_size > 1 and pos.get('opt_type') != 'FUT':
                remaining_qty = (remaining_qty // lot_size) * lot_size

            pos['realized_qty'] = int(pos.get('realized_qty', 0) or 0) + filled_tp1_qty
            pos['realized_gross_pnl'] = (
                float(pos.get('realized_gross_pnl', 0) or 0)
                + ((fill_price - float(pos.get('entry_premium', 0) or 0)) * filled_tp1_qty)
            )
            pos['realized_sell_value'] = (
                float(pos.get('realized_sell_value', 0) or 0)
                + (fill_price * filled_tp1_qty)
            )
            pos['qty'] = remaining_qty
            pos['current_sl'] = pos['entry_premium']

            old_sl_id = pos.get('sl_order_id')
            if old_sl_id:
                try:
                    self.order_mgr.cancel_order(old_sl_id)
                except Exception:
                    pass
                self.record_order_event(
                    'CANCELLED', inst_name,
                    'Original SL cancelled after TP1 partial fill',
                    {'order_id': old_sl_id, 'role': 'SL'})
            logger.info(f"[{inst_name}] TP1 HIT! SL moved to breakeven ₹{pos['entry_premium']:.2f}")
            self.feed_log.log(
                inst_name, "TP1_HIT",
                f"TP1 hit for {filled_tp1_qty}; remaining {remaining_qty}; "
                f"SL moved to breakeven ₹{pos['entry_premium']:.2f}")
            if remaining_qty > 0:
                sl_side = -int(pos.get('direction', 1) or 1) if pos.get('opt_type') == 'FUT' else -1
                sl_order_id = self.order_mgr.place_sl_order(
                    pos['option_symbol'], remaining_qty, pos['entry_premium'],
                    side=sl_side,
                    order_type='SL-L' if self.params.get('use_sl_limit_protection', True) else 'SL-M',
                    limit_buffer_pct=self.params.get('sl_limit_buffer_pct', 2.0))
                pos['sl_order_id'] = sl_order_id
                self._register_order_ref(sl_order_id, inst_name, 'SL')
                self.record_order_event(
                    'PLACED', inst_name,
                    f"Breakeven SL replaced for remaining qty {remaining_qty} @ Rs {pos['entry_premium']:.2f}",
                    {'order_id': sl_order_id, 'role': 'SL'})
                tp2_order_id = self.order_mgr.place_tp_order(
                    pos['option_symbol'], remaining_qty, pos['option_tp2'])
                pos['tp2_order_id'] = tp2_order_id
                self._register_order_ref(tp2_order_id, inst_name, 'TP2')
                self.record_order_event(
                    'PLACED', inst_name,
                    f"TP2 placed for remaining qty {remaining_qty} @ Rs {pos['option_tp2']:.2f}",
                    {'order_id': tp2_order_id, 'role': 'TP2'})
            else:
                self.record_order_event(
                    'FILLED', inst_name,
                    f"TP1 filled full remaining position @ Rs {fill_price:.2f}",
                    {'order_id': oid, 'role': 'TP1', 'filled_qty': filled_tp1_qty})
                self._execute_exit(
                    inst_name, 'TP1', broker_exit_already_done=True,
                    filled_exit_price=fill_price, filled_order_id=oid)
                return True
            self.save_session_state()
            self._sync_state_store(inst_name)
            return True
        if oid == str(pos.get('tp2_order_id') or ''):
            fill = self._lookup_order_fill(oid)
            self.record_order_event(
                'FILLED', inst_name, 'TP2 filled by broker',
                {'order_id': oid, 'role': 'TP2', **fill})
            self._execute_exit(
                inst_name, 'TP2', broker_exit_already_done=True,
                filled_exit_price=fill.get('fill_price') or pos.get('option_tp2'),
                filled_order_id=oid)
            return True
        return False

    def _apply_true_htf_confirmation(self, inst_name: str, spot_sym: str, d):
        """Overlay the latest candle with an actual higher-timeframe trend gate.

        `compute_indicators()` keeps same-timeframe HTF fallback columns so older
        callers continue to work. Live trading replaces the latest row with a
        true 15-minute (configurable) confirmation before signal generation.
        """
        if d is None or len(d) == 0 or not self.params.get('use_true_htf', True):
            return d

        htf_resolution = str(self.params.get('htf_resolution', '15') or '15')
        if str(self.resolution) == htf_resolution:
            return d

        state = self.states.get(inst_name, {})
        try:
            warm_days = max(5, int(self.params.get('htf_warmup_days', 12) or 12))
            htf_df = fetch_historical(
                self.fyers, spot_sym, days=warm_days, resolution=htf_resolution)
            if htf_df is None or len(htf_df) < 60:
                bars = 0 if htf_df is None else len(htf_df)
                state['true_htf'] = {
                    'status': 'wait_data',
                    'resolution': htf_resolution,
                    'bars': bars,
                    'detail': f'Waiting for HTF candles ({bars}/60)',
                }
                return d

            htf = compute_indicators(htf_df)
            if htf is None or len(htf) == 0:
                state['true_htf'] = {
                    'status': 'error',
                    'resolution': htf_resolution,
                    'detail': 'HTF indicators unavailable',
                }
                return d

            hrow = htf.iloc[-1]
            hclose = _safe_float(hrow.get('close'), 0)
            hema9 = _safe_float(hrow.get('ema9'), hclose)
            hema21 = _safe_float(hrow.get('ema21'), hclose)
            hrsi = _safe_float(hrow.get('rsi14'), 50)

            htf_ema_bull = hema9 > hema21
            htf_ema_bear = hema9 < hema21
            htf_price_bull = hclose > hema21
            htf_price_bear = hclose < hema21
            htf_rsi_bull = hrsi > 50
            htf_rsi_bear = hrsi < 50
            htf_rsi_bull_ok = 40 < hrsi < 75
            htf_rsi_bear_ok = 25 < hrsi < 60

            idx = d.index[-1]
            latest = d.iloc[-1]
            mom_override_bull = _safe_bool(latest.get('mom_override_bull'))
            mom_override_bear = _safe_bool(latest.get('mom_override_bear'))
            d.at[idx, 'htf_ema_bull'] = htf_ema_bull
            d.at[idx, 'htf_ema_bear'] = htf_ema_bear
            d.at[idx, 'htf_price_bull'] = htf_price_bull
            d.at[idx, 'htf_price_bear'] = htf_price_bear
            d.at[idx, 'htf_rsi_bull'] = htf_rsi_bull
            d.at[idx, 'htf_rsi_bear'] = htf_rsi_bear
            d.at[idx, 'htf_rsi_bull_ok'] = htf_rsi_bull_ok
            d.at[idx, 'htf_rsi_bear_ok'] = htf_rsi_bear_ok
            d.at[idx, 'htf_gate_bull'] = (
                htf_ema_bull or htf_price_bull or htf_rsi_bull or mom_override_bull)
            d.at[idx, 'htf_gate_bear'] = (
                htf_ema_bear or htf_price_bear or htf_rsi_bear or mom_override_bear)

            candle_time = str(hrow.get('date', ''))
            state['true_htf'] = {
                'status': 'ok',
                'resolution': htf_resolution,
                'candle_time': candle_time,
                'close': hclose,
                'ema9': hema9,
                'ema21': hema21,
                'rsi14': hrsi,
                'bull_gate': bool(d.at[idx, 'htf_gate_bull']),
                'bear_gate': bool(d.at[idx, 'htf_gate_bear']),
            }
            sig = (
                candle_time,
                bool(d.at[idx, 'htf_gate_bull']),
                bool(d.at[idx, 'htf_gate_bear']),
            )
            if state.get('_last_true_htf_sig') != sig:
                state['_last_true_htf_sig'] = sig
                self.feed_log.log(
                    inst_name, "HTF",
                    f"{htf_resolution}m HTF: "
                    f"bull={bool(d.at[idx, 'htf_gate_bull'])} "
                    f"bear={bool(d.at[idx, 'htf_gate_bear'])} "
                    f"RSI={hrsi:.0f}")
        except Exception as exc:
            state['true_htf'] = {
                'status': 'error',
                'resolution': htf_resolution,
                'detail': str(exc),
            }
            logger.debug(f"[{inst_name}] true HTF confirmation unavailable: {exc}")
        return d

    def run_cycle(self, inst_name):
        """Run one cycle: fetch data, compute indicators, check signals."""
        state = self.states[inst_name]

        spot_sym = self.get_spot_symbol(inst_name)
        if spot_sym is None:
            logger.error(f"[{inst_name}] No resolved symbol available, skipping cycle")
            self._set_scan_status(inst_name, 'ERROR', 'No resolved broker symbol available', event='ERROR')
            self._bump_block_counter(inst_name, 'no_resolved_symbol')
            return

        try:
            _res_int = int(self.resolution)
        except Exception:
            _res_int = 5
        _bars_per_day = max(1, int(6.5 * 60 / _res_int))
        _warm_days = max(5, -(-220 // _bars_per_day))
        now_ts = time.time()
        try:
            configured_gap = float(self.params.get('historical_fetch_min_gap_sec', 0) or 0)
        except Exception:
            configured_gap = 0.0
        try:
            gap_ratio = float(self.params.get('historical_fetch_min_gap_ratio', 0.80) or 0.80)
        except Exception:
            gap_ratio = 0.80
        min_fetch_gap = configured_gap if configured_gap > 0 else max(30.0, _res_int * 60.0 * gap_ratio)
        cached_df = state.get('_historical_df')
        last_hist_fetch = float(state.get('_historical_fetch_ts', 0) or 0)
        if cached_df is not None and (now_ts - last_hist_fetch) < min_fetch_gap:
            if state['position'] is not None and state.get('indicator_data') is not None:
                pos = state.get('position') or {}
                self._set_scan_status(inst_name, 'POSITION_OPEN',
                                      f"Managing open {pos.get('dir_str', '')} position from WebSocket quote")
                exit_reason = self._check_exit_conditions(
                    inst_name, state['indicator_data'], advance_bar=False)
                if exit_reason:
                    self._execute_exit(inst_name, exit_reason)
                return
            remaining = int(max(0, min_fetch_gap - (now_ts - last_hist_fetch)))
            self._set_scan_status(
                inst_name,
                'WAIT_CANDLE',
                f"Using WebSocket LTP between candles; next REST candle check in {remaining}s")
            return

        df = fetch_historical(self.fyers, spot_sym, days=_warm_days, resolution=self.resolution)
        if df is None or len(df) < 50:
            bars = 0 if df is None else len(df)
            logger.warning(f"[{inst_name}] Insufficient data")
            state['last_data_bars'] = bars
            state['last_data_error'] = f"Insufficient historical candles ({bars}/50)"
            self._set_scan_status(inst_name, 'WAIT_DATA',
                                  f"Waiting for historical candles ({bars}/50)")
            self._bump_block_counter(inst_name, 'insufficient_data')
            return
        state['_historical_df'] = df
        state['_historical_fetch_ts'] = now_ts

        latest_time = df['date'].iloc[-1]
        if state['last_candle_time'] is not None and latest_time <= state['last_candle_time']:
            if state['position'] is not None and state.get('indicator_data') is not None:
                pos = state.get('position') or {}
                self._set_scan_status(inst_name, 'POSITION_OPEN',
                                      f"Managing open {pos.get('dir_str', '')} position between candles")
                exit_reason = self._check_exit_conditions(
                    inst_name, state['indicator_data'], advance_bar=False)
                if exit_reason:
                    self._execute_exit(inst_name, exit_reason)
                    return

                if not self.paper:
                    orderbook = self.order_mgr.get_orderbook()
                    for order in orderbook:
                        oid = order.get('id', '')
                        status = order.get('status', 0)
                        if status == 2 and self._handle_protective_order_fill(inst_name, oid):
                            return
            else:
                self._set_scan_status(inst_name, 'WAIT_CANDLE',
                                      f"No new candle yet; last candle {state['last_candle_time']}")
            return
        state['last_candle_time'] = latest_time
        state['last_scan_at'] = datetime.now().isoformat()
        state['last_data_bars'] = len(df)
        state['last_data_error'] = None
        self._set_scan_status(inst_name, 'SCANNING',
                              f"New candle {latest_time}; evaluating setup")

        try:
            last_row = df.iloc[-1]
            o, c = float(last_row['open']), float(last_row['close'])
            dir_now = 1 if c > o else (-1 if c < o else 0)
            hist = list(state.get('_recent_candle_dirs', []))
            hist.append(dir_now)
            state['_recent_candle_dirs'] = hist[-5:]
        except Exception:
            pass

        d = compute_indicators(df)
        d = self._apply_true_htf_confirmation(inst_name, spot_sym, d)
        smc = compute_smc_state(d)
        state['indicator_data'] = d
        state['smc_state'] = smc
        if len(d) >= 220:
            state['_indicators_ready'] = True

        state['bars_since_exit'] += 1
        oi_analysis = self._refresh_oi_analysis(
            inst_name,
            spot_price=float(d['close'].iloc[-1]) if len(d) > 0 else 0,
            ttl_sec=self.params.get('oi_cache_ttl_sec', 1800),
        ) if self.params.get('oi_enabled', True) else None
        if oi_analysis:
            state['oi_analysis'] = oi_analysis

        if state['position'] is not None:
            pos = state.get('position') or {}
            self._set_scan_status(inst_name, 'POSITION_OPEN',
                                  f"Managing open {pos.get('dir_str', '')} position")
            exit_reason = self._check_exit_conditions(inst_name, d)
            if exit_reason:
                self._execute_exit(inst_name, exit_reason)
                return

            if not self.paper:
                orderbook = self.order_mgr.get_orderbook()
                for order in orderbook:
                    oid = order.get('id', '')
                    status = order.get('status', 0)
                    if status == 2 and self._handle_protective_order_fill(inst_name, oid):
                        return
            return

        if state.get('entry_pending', False):
            self._set_scan_status(inst_name, 'ENTRY_PENDING',
                                  'Previous entry order is still being handled')
            return

        last_entry_ts = state.get('last_entry_ts', 0)
        now_ts = time.time()
        if now_ts - last_entry_ts < 120:
            self._set_scan_status(inst_name, 'LOCKOUT',
                                  f"Duplicate-entry lockout active ({int(120 - (now_ts - last_entry_ts))}s)")
            self._bump_block_counter(inst_name, 'duplicate_entry_lockout')
            return

        exchange = INSTRUMENTS.get(inst_name, {}).get('exchange', 'NSE')
        sess = SESSION_TIMES.get(exchange, SESSION_TIMES['NSE'])
        ist_now = int(d.iloc[-1].get('ist_time', 0))
        close_time = sess.get('session_close', 1525)
        close_mins = (close_time // 100) * 60 + (close_time % 100)
        now_mins = (ist_now // 100) * 60 + (ist_now % 100)
        no_new_entry_mins = int(self.params.get('no_new_entry_mins_before_close', 10) or 10)
        if close_mins - now_mins < no_new_entry_mins:
            self._set_scan_status(inst_name, 'SESSION_CLOSE_BLOCK',
                                  f'Inside {no_new_entry_mins}-minute no-new-entry window before close')
            self._bump_block_counter(inst_name, 'near_session_close')
            return

        regime_data = detect_market_regime(d)
        state['current_regime'] = regime_data or {}
        if regime_data:
            logger.debug(f"[{inst_name}] Regime: {regime_data['regime']} "
                         f"(conf={regime_data['confidence']:.2f}, ADX={regime_data['adx']:.1f})")

        # ── APEX v5.0: Gap open detection at session start ───────────────────
        # If this is the first bar of the day, check for gap open and set cooldown.
        gap_cooldown = state.get('_gap_cooldown_bars', 0)
        if gap_cooldown > 0:
            state['_gap_cooldown_bars'] = gap_cooldown - 1
            if gap_cooldown > 1:
                self._set_scan_status(inst_name, 'GAP_COOLDOWN',
                                      f"Gap cooldown: {gap_cooldown - 1} bars remaining")
                self._bump_block_counter(inst_name, 'gap_cooldown')
                return
        # Detect gap at session open (first bar of day or after overnight)
        try:
            if len(d) >= 2:
                cur_date = d['date'].iloc[-1].date() if hasattr(d['date'].iloc[-1], 'date') else None
                prev_date = d['date'].iloc[-2].date() if hasattr(d['date'].iloc[-2], 'date') else None
                if cur_date and prev_date and cur_date != prev_date:
                    today_open = float(d['open'].iloc[-1])
                    prev_close = float(d['close'].iloc[-2])
                    gap_detected, gap_pct, severity = is_gap_open(today_open, prev_close, self.params)
                    if gap_detected:
                        wait_bars = int(self.params.get('gap_wait_bars', 6))
                        if severity == 'extreme':
                            wait_bars = max(wait_bars, 9)  # 45 min for >2% gap
                        state['_gap_cooldown_bars'] = wait_bars
                        logger.info(f"[{inst_name}] GAP OPEN detected: {gap_pct:.2f}% ({severity}) — "
                                    f"cooldown {wait_bars} bars")
                        self.feed_log.log(inst_name, "INFO",
                            f"Gap open {gap_pct:.2f}% ({severity}), cooldown {wait_bars} bars")
                        self._bump_block_counter(inst_name, f'gap_open_{severity}')
                        return
        except Exception as e:
            logger.debug(f"[{inst_name}] Gap detection note: {e}")
        # ─────────────────────────────────────────────────────────────────────

        if not state.get('_indicators_ready', False):
            logger.debug(f"[{inst_name}] Indicators warming up ({len(d)}/220 bars) — skip signal")
            self._set_scan_status(inst_name, 'WARMING_UP',
                                  f"Indicators warming up ({len(d)}/220 bars)")
            self._bump_block_counter(inst_name, 'indicators_warming_up')
            return

        signal = generate_signal(d, self.params, state, smc=smc,
                                 oi_data=oi_analysis, regime=regime_data)
        if signal:
            if oi_analysis and self.params.get('oi_enabled', True):
                dir_oi = oi_analysis.get('directional_oi_score', 0)
                oi_bias = oi_analysis.get('oi_bias', 'NEUTRAL')
                self.feed_log.log(
                    inst_name, "OI",
                    f"OI dir_score={dir_oi:+.1f} {oi_bias} | "
                    f"PCR={oi_analysis['pcr']:.2f} | MaxPain={oi_analysis['max_pain']:.0f} | "
                    f"PutWall={oi_analysis.get('put_wall', 0):.0f} CallWall={oi_analysis.get('call_wall', 0):.0f} | "
                    f"Trend={oi_analysis.get('oi_trend', 'N/A')}")
            if regime_data:
                self.feed_log.log(
                    inst_name, "REGIME",
                    f"Regime={regime_data['regime']} conf={regime_data['confidence']:.2f} | "
                    f"ATR_ratio={regime_data.get('atr_ratio', 0):.2f}")

            if self.learning_enabled and self.decision_engine and getattr(self, 'learning_gate_enabled', False):
                row = d.iloc[-1]
                regime_name = regime_data.get('regime', 'UNKNOWN') if regime_data else 'UNKNOWN'
                vix_val = row.get('vix', None)
                market_cond = classify_market_condition(row, regime=regime_name, vix=vix_val)
                current_ist = int(row.get('ist_time', 0))
                time_bucket = f"{current_ist:04d}"
                decision = self.decision_engine.evaluate_signal(signal, market_cond, time_bucket)

                if not decision['approved']:
                    logger.info(f"[{inst_name}] V9.0 LEARNING FILTER BLOCKED: {decision['reason']}")
                    self.feed_log.log(
                        inst_name, "LEARNING_BLOCK",
                        f"Signal blocked by learning engine: {decision['reason']} "
                        f"(confidence={decision.get('confidence', 0):.0f})")
                    signal = None
                else:
                    signal['learning_confidence'] = decision['confidence']
                    signal['learning_approved'] = True
                    signal['market_condition'] = market_cond
                    signal['time_bucket'] = time_bucket
                    size_scale = decision.get('size_scale', 1.0)
                    signal['position_scale'] = min(signal.get('position_scale', size_scale), size_scale)
                    sl_adj = decision.get('sl_adjustment', 1.0)
                    if sl_adj != 1.0 and 'sl' in signal:
                        entry = signal['entry']
                        sl = signal['sl']
                        new_sl_dist = abs(entry - sl) * sl_adj
                        signal['sl'] = entry - new_sl_dist if signal['direction'] == 1 else entry + new_sl_dist
                    self.feed_log.log(
                        inst_name, "LEARNING_OK",
                        f"Approved: conf={decision['confidence']:.0f} | "
                        f"Strategy WR={decision.get('strategy_wr', 'N/A')}% | "
                        f"Condition WR={decision.get('condition_wr', 'N/A')}% | "
                        f"Size={size_scale:.0%} SL_adj={sl_adj:.2f}")
                    logger.info(f"[{inst_name}] V9.0 APPROVED: {decision['reason']}")

        if signal:
            state['last_signal_at'] = datetime.now().isoformat()
            state['last_signal_summary'] = self._signal_summary(signal)
            self._set_scan_status(inst_name, 'SIGNAL_DETECTED',
                                  state['last_signal_summary'] or 'Signal detected')
            state['entry_pending'] = True
            try:
                opened = self._execute_entry(inst_name, signal)
                if opened:
                    self._set_scan_status(inst_name, 'POSITION_OPEN',
                                          'Entry order placed; position opened')
                else:
                    self._set_scan_status(inst_name, 'ENTRY_BLOCKED',
                                          'Signal did not pass entry/order checks')
                state['last_entry_ts'] = time.time()
            finally:
                state['entry_pending'] = False
        else:
            block_reason = state.pop('last_entry_block_reason', None)
            if block_reason:
                block_details = {'reason': block_reason, 'candle': str(latest_time)}
                if state.get('last_candidate_audit'):
                    block_details['candidate_audit'] = state.get('last_candidate_audit')
                if state.get('last_signal_funnel'):
                    block_details['signal_funnel'] = state.get('last_signal_funnel')
                self._set_scan_status(inst_name, 'ENTRY_BLOCKED', block_reason,
                                      event='BLOCKED',
                                      details=block_details)
                reason_key = str(block_reason).split(':', 1)[0].lower().replace(' ', '_')[:48]
                self._bump_block_counter(inst_name, reason_key or 'entry_blocked')
            else:
                audit = state.get('last_candidate_audit') or {}
                if int(audit.get('raw_candidates', 0) or 0) > 0:
                    self.feed_log.log(inst_name, "CANDIDATE",
                                      "Candidates filtered before entry",
                                      {'candle': str(latest_time), 'candidate_audit': audit})
                self._set_scan_status(inst_name, 'NO_SIGNAL',
                                      f"No setup on candle {latest_time}", event='SCAN',
                                      details={'candle': str(latest_time), 'bars': len(d),
                                               'candidate_audit': audit if audit else None,
                                               'signal_funnel': state.get('last_signal_funnel')})
                self._bump_block_counter(inst_name, 'no_signal')

    def run(self, poll_interval=60):
        """
        Main loop — polls every candle close.
        poll_interval: seconds between checks (60 = check every minute)
        """
        self.running = True
        self.save_session_state()  # Persist startup state to disk
        mode_str = "PAPER" if self.paper else "LIVE"

        logger.info(f"\n{'='*60}")
        logger.info(f"  UIMP V7.1 LIVE TRADER — {mode_str} MODE")
        logger.info(f"  Instruments: {', '.join(self.instruments)}")
        logger.info(f"  Capital: ₹{self.params['capital']:,} | Risk: {self.params['risk_pct']}%")
        logger.info(f"  Lots: {self.params['lots']} per instrument")
        logger.info(f"  Min Score: {self.params['min_score']} | Min Conf: {self.params['min_confluence']}")
        logger.info(f"  Log dir: {LOG_DIR}")
        logger.info(f"{'='*60}\n")

        if not self.paper:
            logger.warning("*** LIVE MODE — REAL ORDERS WILL BE PLACED ***")
            logger.warning("*** Press Ctrl+C to stop at any time ***")
            time.sleep(3)

        self._start_realtime_streams()

        try:
            while self.running:
                now = datetime.now()
                ist_time = now.hour * 100 + now.minute

                # Soft auto-stop caps (Paper-1h, Graduated Live max_trades_today)
                auto_stop, reason = self._should_auto_stop()
                if auto_stop:
                    logger.info(f"Auto-stop triggered: {reason}")
                    try:
                        self.feed_log.add('INFO', '*', f"Auto-stop: {reason}")
                    except Exception:
                        pass
                    self.running = False
                    break

                # Determine market hours based on ALL instruments being traded
                # Use the earliest open and latest close across all exchanges
                earliest_open = 2359
                latest_close = 0
                for inst in self.instruments:
                    exchange = INSTRUMENTS[inst].get('exchange', 'NSE')
                    sess = SESSION_TIMES.get(exchange, SESSION_TIMES['NSE'])
                    earliest_open = min(earliest_open, sess['market_open'])
                    latest_close = max(latest_close, sess['market_close'])

                if ist_time < earliest_open:
                    next_h, next_m = divmod(earliest_open, 100)
                    next_start = now.replace(hour=next_h, minute=next_m, second=0)
                    wait = (next_start - now).total_seconds()
                    logger.info(f"Market not open yet. Earliest open {earliest_open}. Waiting {wait/60:.0f} min...")
                    for inst in self.instruments:
                        self._set_scan_status(inst, 'MARKET_CLOSED',
                                              f"Waiting for market open at {earliest_open:04d}")
                    time.sleep(min(wait, 300))
                    continue

                if ist_time > latest_close:
                    # All markets closed — exit remaining positions and stop
                    for inst in self.instruments:
                        if self.states[inst]['position'] is not None:
                            self._execute_exit(inst, 'SESSION_END')
                    logger.info("All markets closed for the day. Generating report...")
                    for inst in self.instruments:
                        self._set_scan_status(inst, 'MARKET_CLOSED', 'All selected markets are closed')
                    self._print_daily_summary()
                    self.running = False
                    self.clear_session_state(suffix=self.session_suffix)  # Mark session stopped on disk
                    break

                # ── FIX 2.2: CIRCUIT BREAKER — configurable max daily drawdown ──
                # `max_circuit_breaker_pct`: hard-stop threshold (default 5%, un-overridable).
                # Set via params to align with SEBI/broker risk limits.
                total_daily_pnl = sum(s.get('daily_pnl', 0) for s in self.states.values())
                capital = self.params.get('capital', 100000)
                cb_pct = self.params.get('max_circuit_breaker_pct', 5.0)  # default 5%
                max_loss = capital * cb_pct / 100.0
                if total_daily_pnl <= -max_loss:
                    logger.critical(f"CIRCUIT BREAKER TRIGGERED — "
                                    f"Daily P&L ₹{total_daily_pnl:+,.2f} hit "
                                    f"-{cb_pct}% of ₹{capital:,} (limit: -₹{max_loss:,.0f})")
                    self.feed_log.log("SYSTEM", "CIRCUIT_BREAKER",
                        f"EMERGENCY STOP | P&L ₹{total_daily_pnl:+,.0f} "
                        f"breached -{cb_pct}% of ₹{capital:,}")
                    for inst_cb in self.instruments:
                        if self.states[inst_cb]['position'] is not None:
                            self._execute_exit(inst_cb, 'CIRCUIT_BREAKER')
                    self._print_daily_summary()
                    self.running = False
                    self.clear_session_state(suffix=self.session_suffix)
                    break
                # ─────────────────────────────────────────────────────────

                # Run cycle for each instrument (only if its market is open)
                for inst in self.instruments:
                    exchange = INSTRUMENTS[inst].get('exchange', 'NSE')
                    sess = SESSION_TIMES.get(exchange, SESSION_TIMES['NSE'])
                    if ist_time < sess['market_open']:
                        self._set_scan_status(inst, 'MARKET_CLOSED',
                                              f"{exchange} opens at {sess['market_open']:04d}")
                        continue  # This market not open yet
                    if ist_time > sess['market_close']:
                        # This market closed — auto-exit if position open
                        if self.states[inst]['position'] is not None:
                            self._execute_exit(inst, 'SESSION_END')
                        self._set_scan_status(inst, 'MARKET_CLOSED',
                                              f"{exchange} closed at {sess['market_close']:04d}")
                        continue
                    try:
                        self.run_cycle(inst)
                    except Exception as e:
                        logger.error(f"Cycle error for {inst}: {e}")
                        self._set_scan_status(inst, 'ERROR', f"Cycle exception: {e}", event='ERROR')

                # Run trading agents checks (risk, quality, regime)
                try:
                    self.agents.run_checks()
                except Exception as e:
                    logger.error(f"Agent check error: {e}")

                # Wait for next poll
                time.sleep(poll_interval)

        except KeyboardInterrupt:
            logger.info("\n  Stopped by user (Ctrl+C)")
            # Exit all positions
            for inst in self.instruments:
                if self.states[inst]['position'] is not None:
                    self._execute_exit(inst, 'MANUAL_STOP')
            self._print_daily_summary()
            self.clear_session_state(suffix=self.session_suffix)  # Mark session stopped on disk
        finally:
            self._stop_realtime_streams()

    def _print_daily_summary(self):
        """Print end-of-day summary and auto-generate EOD report."""
        today_str = date.today().strftime("%Y-%m-%d")
        logger.info(f"\n{'='*60}")
        logger.info(f"  DAILY SUMMARY — {today_str}")
        logger.info(f"{'='*60}")
        total_pnl = 0
        total_trades = 0
        total_wins = 0
        total_losses = 0
        total_charges = 0
        total_gross = 0
        total_capital_used = 0
        for inst in self.instruments:
            s = self.states[inst]
            logger.info(f"\n  {inst}:")
            logger.info(f"    Trades: {s['trades_today']} | W: {s['daily_wins']} L: {s['daily_losses']}")
            logger.info(f"    PnL: ₹{s['daily_pnl']:+,.2f}")
            logger.info(f"    Capital Used: ₹{s.get('daily_capital_used', 0):,.2f}")
            total_pnl += s['daily_pnl']
            total_trades += s['trades_today']
            total_wins += s['daily_wins']
            total_losses += s['daily_losses']
            total_charges += s.get('daily_charges', 0)
            total_gross += s.get('daily_gross_pnl', 0)
            total_capital_used += s.get('daily_capital_used', 0)
            logger.info(f"    Log: {self.loggers[inst].csv_path}")
        logger.info(f"\n  TOTAL: {total_trades} trades | PnL: ₹{total_pnl:+,.2f} | Capital Used: ₹{total_capital_used:,.2f}")
        logger.info(f"{'='*60}\n")

        # ── Auto-generate EOD report ──
        self._generate_eod_report(today_str, total_trades, total_wins, total_losses,
                                   total_pnl, total_gross, total_charges, total_capital_used)

    def _generate_eod_report(self, today_str, total_trades, total_wins, total_losses,
                              total_pnl, total_gross, total_charges, total_capital_used=0):
        """Auto-generate end-of-day markdown report when market closes."""
        reports_dir = os.path.join(LOG_DIR, "reports")
        os.makedirs(reports_dir, exist_ok=True)
        report_path = os.path.join(reports_dir, f"report_{today_str}.md")

        wr = (total_wins / total_trades * 100) if total_trades > 0 else 0
        mode = "PAPER" if self.paper else "LIVE"

        lines = []
        lines.append(f"# UIMP — Daily Report: {today_str}")
        lines.append(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')} | Mode: {mode}\n")

        # Overall summary
        lines.append("## Summary\n")
        lines.append("| Metric | Value |")
        lines.append("|--------|-------|")
        lines.append(f"| Total Trades | {total_trades} |")
        lines.append(f"| Win / Loss | {total_wins}W / {total_losses}L |")
        lines.append(f"| Win Rate | {wr:.1f}% |")
        lines.append(f"| Total Capital Used | ₹{total_capital_used:,.2f} |")
        lines.append(f"| Gross P&L | ₹{total_gross:+,.2f} |")
        lines.append(f"| Total Charges | ₹{total_charges:,.2f} |")
        lines.append(f"| **Net P&L** | **₹{total_pnl:+,.2f}** |")
        lines.append("")

        # Per-instrument breakdown
        lines.append("## By Instrument\n")
        lines.append("| Instrument | Trades | Wins | Losses | Capital Used | Gross P&L | Charges | Net P&L |")
        lines.append("|------------|--------|------|--------|--------------|-----------|---------|---------|")
        for inst in self.instruments:
            s = self.states[inst]
            if s['trades_today'] > 0:
                lines.append(
                    f"| {inst} | {s['trades_today']} | {s['daily_wins']} | {s['daily_losses']} | "
                    f"₹{s.get('daily_capital_used', 0):,.2f} | "
                    f"₹{s.get('daily_gross_pnl', 0):+,.2f} | ₹{s.get('daily_charges', 0):,.2f} | "
                    f"₹{s['daily_pnl']:+,.2f} |"
                )
        lines.append("")

        # Per-trade log from completed_trades
        if self.completed_trades:
            lines.append("## Trade Log\n")
            lines.append("| # | Time | Instrument | Dir | Entry Type | Capital Used | Cap % | Entry | Exit | Reason | Gross | Charges | Net | Result |")
            lines.append("|---|------|-----------|-----|------------|--------------|-------|-------|------|--------|-------|---------|-----|--------|")
            for i, t in enumerate(self.completed_trades, 1):
                exit_time = t.get('exit_time', '')
                if exit_time:
                    exit_time = exit_time[11:19]  # HH:MM:SS
                d = "LONG" if t.get('direction', 0) == 1 else "SHORT"
                cap_used = float(t.get('capital_deployed') or 0)
                cap_total = float(t.get('capital_total') or self.params.get('capital', 100000) or 0)
                cap_pct = float(t.get('capital_pct') or ((cap_used / cap_total * 100) if cap_total > 0 else 0))
                lines.append(
                    f"| {i} | {exit_time} | {t.get('instrument', '')} | {d} | "
                    f"{t.get('entry_type', '')} | ₹{cap_used:,.0f} | {cap_pct:.1f}% | "
                    f"₹{t.get('entry_price', t.get('entry_premium', 0)):.1f} | "
                    f"₹{t.get('exit_price', 0):.1f} | {t.get('exit_reason', '')} | "
                    f"₹{t.get('gross_pnl', 0):+,.0f} | ₹{t.get('charges', 0):,.0f} | "
                    f"₹{t.get('pnl', 0):+,.0f} | {t.get('result', '')} |"
                )
            lines.append("")

            # Entry type effectiveness
            from collections import defaultdict
            et_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'pnl': 0, 'capital_used': 0})
            for t in self.completed_trades:
                et = t.get('entry_type', 'UNKNOWN')
                et_stats[et]['trades'] += 1
                if t.get('result') == 'WIN':
                    et_stats[et]['wins'] += 1
                et_stats[et]['pnl'] += t.get('pnl', 0)
                et_stats[et]['capital_used'] += float(t.get('capital_deployed') or 0)

            lines.append("## Entry Type Effectiveness\n")
            lines.append("| Entry Type | Trades | Capital Used | Win Rate | Net P&L |")
            lines.append("|------------|--------|--------------|----------|---------|")
            for et, stats in sorted(et_stats.items()):
                et_wr = (stats['wins'] / stats['trades'] * 100) if stats['trades'] > 0 else 0
                lines.append(f"| {et} | {stats['trades']} | ₹{stats['capital_used']:,.2f} | {et_wr:.0f}% | ₹{stats['pnl']:+,.2f} |")
            lines.append("")

            # Best and worst trade
            best = max(self.completed_trades, key=lambda t: t.get('pnl', 0))
            worst = min(self.completed_trades, key=lambda t: t.get('pnl', 0))
            lines.append("## Best & Worst Trades\n")
            b_d = "LONG" if best.get('direction', 0) == 1 else "SHORT"
            w_d = "LONG" if worst.get('direction', 0) == 1 else "SHORT"
            lines.append(f"**Best**: {best.get('instrument', '')} {b_d} ({best.get('entry_type', '')}) — ₹{best.get('pnl', 0):+,.2f}")
            lines.append(f"**Worst**: {worst.get('instrument', '')} {w_d} ({worst.get('entry_type', '')}) — ₹{worst.get('pnl', 0):+,.2f}")
            lines.append("")

        # Strategy params used
        lines.append("## Strategy Config\n")
        p = self.params
        lines.append(f"- Confluence: {p.get('min_confluence', 7)} | Score: {p.get('min_score', 50)} | ADX: {p.get('min_adx', 12)}")
        lines.append(f"- SL: {p.get('sl_atr_mult', 1.2)}x ATR | TP1: {p.get('tp1_mult', 0.5)} | TP2: {p.get('tp2_mult', 1.0)}")
        lines.append(f"- Capital: ₹{p.get('capital', 100000):,} | Risk: {p.get('risk_pct', 1.5)}%")
        lines.append("")

        lines.append("---")
        lines.append(f"*Auto-generated by UIMP at market close*")

        report_text = "\n".join(lines)

        with open(report_path, 'w') as f:
            f.write(report_text)
        logger.info(f"EOD report saved to {report_path}")

        # Also save as JSON for dashboard consumption
        report_json_path = os.path.join(reports_dir, f"report_{today_str}.json")
        report_data = {
            'date': today_str,
            'mode': mode,
            'total_trades': total_trades,
            'total_wins': total_wins,
            'total_losses': total_losses,
            'win_rate': wr,
            'gross_pnl': total_gross,
            'total_charges': total_charges,
            'net_pnl': total_pnl,
            'trades': [
                {
                    'time': t.get('exit_time', ''),
                    'instrument': t.get('instrument', ''),
                    'direction': 'LONG' if t.get('direction', 0) == 1 else 'SHORT',
                    'entry_type': t.get('entry_type', ''),
                    'entry_price': t.get('entry_price', t.get('entry_premium', 0)),
                    'exit_price': t.get('exit_price', 0),
                    'exit_reason': t.get('exit_reason', ''),
                    'gross_pnl': t.get('gross_pnl', 0),
                    'charges': t.get('charges', 0),
                    'net_pnl': t.get('pnl', 0),
                    'pnl_pct': t.get('pnl_pct', 0),
                    'result': t.get('result', ''),
                }
                for t in self.completed_trades
            ],
            'generated': datetime.now().isoformat(),
        }
        with open(report_json_path, 'w') as f:
            json.dump(report_data, f, indent=2, default=str)
        logger.info(f"EOD report JSON saved to {report_json_path}")

    # ── Live scan / broker diagnostics (drives trigger dashboard) ───────
    def _set_scan_status(self, inst_name: str, status: str, detail: str = '',
                         event: str | None = None, details: dict | None = None):
        """Store what the engine is doing for one instrument.

        This intentionally separates dashboard status from feed logging so
        frequent wait states do not spam the activity feed.
        """
        try:
            s = self.states.get(inst_name)
            if s is None:
                return
            now_iso = datetime.now().isoformat()
            s['last_cycle_at'] = now_iso
            s['scan_status'] = str(status or 'UNKNOWN')
            s['scan_detail'] = str(detail or '')
            if event:
                self.feed_log.log(inst_name, str(event).upper(), str(detail or status), details or None)
        except Exception:
            pass

    def _signal_summary(self, signal: dict | None) -> str | None:
        try:
            if not signal:
                return None
            direction = 'LONG' if int(signal.get('direction', 0)) == 1 else 'SHORT'
            return (
                f"{signal.get('type', 'SIGNAL')} {direction} "
                f"score={float(signal.get('score', 0)):.0f} "
                f"conf={float(signal.get('conf', 0)):.0f} "
                f"apex={float(signal.get('apex_score', 0) or 0):.0f}"
            )
        except Exception:
            return 'Signal detected'

    def _summarize_broker_order(self, order: dict) -> dict:
        """Keep broker order rows compact and JSON-safe for the dashboard."""
        if not isinstance(order, dict):
            return {}
        status = order.get('status', order.get('orderStatus', ''))
        status_map = {
            1: 'cancelled',
            2: 'filled',
            4: 'transit',
            5: 'rejected',
            6: 'pending',
        }
        status_label = status_map.get(status, str(status or 'unknown'))
        return {
            'id': order.get('id') or order.get('orderNumStatus') or order.get('exchOrdId'),
            'symbol': order.get('symbol') or order.get('tradingsymbol'),
            'status': status,
            'status_label': status_label,
            'type': order.get('type') or order.get('orderType'),
            'side': order.get('side'),
            'qty': order.get('qty') or order.get('quantity'),
            'filled_qty': order.get('filledQty') or order.get('filledQuantity'),
            'limit_price': order.get('limitPrice') or order.get('price'),
            'stop_price': order.get('stopPrice') or order.get('triggerPrice'),
            'product': order.get('productType') or order.get('product'),
            'message': order.get('message') or order.get('rejectReason') or '',
        }

    def _refresh_broker_snapshot(self, ttl: int = 30) -> dict:
        """Fetch REAL broker positions/orderbook on a short TTL for visibility.

        The engine does not place broker GTT orders; protective risk orders are
        intraday SL/TP orders, so the dashboard labels them separately.
        """
        now_ts = time.time()
        if self._broker_snapshot.get('auth_failed'):
            ttl = max(ttl, int(self.params.get('broker_auth_error_cooldown_sec', 300) or 300))
        if now_ts - self._broker_snapshot_ts < ttl:
            return dict(self._broker_snapshot)

        checked_at = datetime.now().isoformat()
        if self.paper:
            positions = _paper_position_rows_from_states(self.states)
            protective_orders = _paper_protective_order_rows_from_states(self.states)
            self._broker_snapshot = {
                'checked_at': checked_at,
                'available': True,
                'mode': 'PAPER',
                'positions': positions,
                'orders': protective_orders,
                'pending_orders': protective_orders,
                'protective_orders': protective_orders,
                'gtt_status': 'paper_mode',
                'error': None,
                'auth_failed': False,
                'error_detail': None,
            }
            self._broker_snapshot_ts = now_ts
            return dict(self._broker_snapshot)

        def _auth_failed_snapshot(source, response):
            message = (
                "FYERS authentication failed (code -16). Generate a fresh access token, "
                "reconnect, then restart LIVE trading."
            )
            self.ws_status['orders'].update({
                'connected': False,
                'state': 'auth_error',
                'last_error': 'FYERS auth failed; reconnect with a fresh token.',
            })
            self._broker_snapshot = {
                'checked_at': checked_at,
                'available': False,
                'mode': 'REAL',
                'positions': [],
                'orders': [],
                'pending_orders': [],
                'protective_orders': [],
                'gtt_status': 'not_used_intraday_sl_tp_orders',
                'error': message,
                'auth_failed': True,
                'error_detail': f"{source}: {response}",
            }
            self._broker_snapshot_ts = now_ts
            self.feed_log.log("SYSTEM", "AUTH", message)
            return dict(self._broker_snapshot)

        positions = []
        orders = []
        errors = []
        try:
            pos_resp = self.fyers.positions()
            if isinstance(pos_resp, dict) and pos_resp.get('s') == 'ok':
                positions = pos_resp.get('netPositions') or pos_resp.get('overall') or []
            elif _is_fyers_auth_error(pos_resp):
                return _auth_failed_snapshot('positions', pos_resp)
            else:
                errors.append(f"positions: {pos_resp}")
        except Exception as exc:
            if _is_fyers_auth_error(exc):
                return _auth_failed_snapshot('positions', exc)
            errors.append(f"positions: {exc}")

        try:
            ord_resp = self.fyers.orderbook()
            if isinstance(ord_resp, dict) and ord_resp.get('s') == 'ok':
                orders = ord_resp.get('orderBook') or []
            elif _is_fyers_auth_error(ord_resp):
                return _auth_failed_snapshot('orderbook', ord_resp)
            else:
                errors.append(f"orderbook: {ord_resp}")
        except Exception as exc:
            if _is_fyers_auth_error(exc):
                return _auth_failed_snapshot('orderbook', exc)
            errors.append(f"orderbook: {exc}")

        compact_orders = [self._summarize_broker_order(o) for o in orders if isinstance(o, dict)]
        pending_orders = []
        protective_ids = set()
        for s in self.states.values():
            pos = s.get('position') or {}
            for key in ('sl_order_id', 'tp1_order_id', 'tp2_order_id'):
                oid = pos.get(key)
                if oid:
                    protective_ids.add(str(oid))

        for order in compact_orders:
            status_text = str(order.get('status_label', '')).lower()
            raw_status = order.get('status')
            if raw_status not in (1, 2, 5) and status_text not in ('filled', 'cancelled', 'rejected'):
                pending_orders.append(order)

        protective_orders = [
            o for o in compact_orders
            if str(o.get('id')) in protective_ids
            or str(o.get('type', '')).lower() in ('3', '4', 'stop', 'stoplimit', 'sl', 'limit')
        ]

        self._broker_snapshot = {
            'checked_at': checked_at,
            'available': not errors,
            'mode': 'REAL',
            'positions': positions if isinstance(positions, list) else [],
            'orders': compact_orders,
            'pending_orders': pending_orders,
            'protective_orders': protective_orders,
            'gtt_status': 'not_used_intraday_sl_tp_orders',
            'error': '; '.join(errors) if errors else None,
            'auth_failed': False,
            'error_detail': None,
        }
        self._broker_snapshot_ts = now_ts
        return dict(self._broker_snapshot)

    # ── Diagnostics: count why entries were rejected (drives dashboard) ──
    def _bump_block_counter(self, inst_name: str, reason: str):
        """Increment a per-instrument 'reason → count' map so the dashboard
        can show *why* no trades are firing. Cheap; never raises."""
        try:
            s = self.states.get(inst_name)
            if s is None:
                return
            bc = s.setdefault('_block_counters', {})
            bc[reason] = int(bc.get(reason, 0)) + 1
            s['_last_block_reason'] = reason
            s['_last_block_at'] = datetime.now().isoformat()
        except Exception:
            pass

    # ── Order-lifecycle event helper (drives Execution Quality timeline) ──
    def record_order_event(self, etype: str, instrument: str, detail: str = '',
                             extra: dict = None):
        """Append a bounded order-lifecycle event. etype: PLACED/FILLED/MODIFIED/REJECTED/CANCELLED."""
        try:
            ev = {
                'timestamp': datetime.now().isoformat(),
                'type': str(etype).upper(),
                'instrument': instrument,
                'detail': detail,
                'mode': 'PAPER' if self.paper else 'REAL',
            }
            if extra:
                ev.update(extra)
            self.order_events.append(ev)
            # Bound the buffer
            if len(self.order_events) > self._order_events_max:
                drop = len(self.order_events) - self._order_events_max
                self.order_events = self.order_events[drop:]
        except Exception:
            pass

    # ── Soft auto-stop checks (used inside the run-loop) ─────────────────
    def _should_auto_stop(self):
        """Returns (stop: bool, reason: str). Honors stop_after_minutes + max_trades_today."""
        stop_after = self.params.get('stop_after_minutes')
        if stop_after:
            try:
                elapsed_min = (datetime.now() - self._session_started_at).total_seconds() / 60
                if elapsed_min >= float(stop_after):
                    return True, f"stop_after_minutes={stop_after} reached ({int(elapsed_min)}m elapsed)"
            except Exception:
                pass
        cap = self.params.get('max_trades_today')
        if self.paper and not self.params.get('apply_max_trades_in_paper', False):
            cap = None
        if cap:
            try:
                done = sum(int(self.states[i].get('trades_today', 0)) for i in self.instruments)
                if done >= int(cap):
                    return True, f"max_trades_today={cap} reached ({done} trades)"
            except Exception:
                pass
        return False, ''

    def get_status(self):
        """Get current status for dashboard."""
        try:
            self.ws_status['market'] = self.market_data_bridge.snapshot()
        except Exception:
            pass
        status = {
            'running': self.running,
            'paper': self.paper,
            'mode': 'PAPER' if self.paper else 'REAL',
            'resolution': self.resolution,
            'label': self.label,
            'timestamp': datetime.now().isoformat(),
            'last_update': datetime.now().isoformat(),
            'instruments': {},
	            'feed_log': self.feed_log.get_recent(50),  # last 50 feed entries
	            'agents': self.agents.get_status(),
	            'order_events': list(self.order_events[-50:]),
	            'broker_snapshot': self._refresh_broker_snapshot(),
	            'ws_status': {
	                'market': dict(self.ws_status.get('market') or {}),
	                'orders': dict(self.ws_status.get('orders') or {}),
	            },
	        }
        for inst in self.instruments:
            s = self.states[inst]
            status['instruments'][inst] = {
                'position': s['position'],
                'daily_pnl': s['daily_pnl'],
                'daily_gross_pnl': s.get('daily_gross_pnl', 0),
                'daily_charges': s.get('daily_charges', 0),
                'daily_capital_used': s.get('daily_capital_used', 0),
                'capital_deployed': s.get('capital_deployed', 0),
                'capital_total': s.get('capital_total', self.params.get('capital', 100000)),
                'capital_pct': s.get('capital_pct', 0),
                'daily_wins': s['daily_wins'],
                'daily_losses': s['daily_losses'],
                'trades_today': s['trades_today'],
                'consec_losses': s['consec_losses'],
                'last_candle_time': str(s['last_candle_time']) if s['last_candle_time'] else None,
                # Surface the resolved (broker-confirmed) lot size for the dashboard
                'lot_size': int(s.get('lot_size_resolved',
                                       INSTRUMENTS.get(inst, {}).get('lot_size', 1))),
                'lots': int(s.get('lots', 1)),
                'qty': int(s.get('qty', 0) or 0),
	                'last_entry_time': s.get('last_entry_time'),
	                'last_exit_time': s.get('last_exit_time'),
	                'last_exit_reason': s.get('last_exit_reason'),
	                'last_cycle_at': s.get('last_cycle_at'),
	                'last_scan_at': s.get('last_scan_at'),
	                'scan_status': s.get('scan_status'),
	                'scan_detail': s.get('scan_detail'),
	                'last_signal_at': s.get('last_signal_at'),
	                'last_signal_summary': s.get('last_signal_summary'),
	                'last_data_bars': int(s.get('last_data_bars', 0) or 0),
	                'last_data_error': s.get('last_data_error'),
	                # Diagnostics — "why no trades?" panel reads these
	                'block_counters': dict(s.get('_block_counters') or {}),
                'candidate_audit': dict(s.get('last_candidate_audit') or {}),
                'signal_funnel': dict(s.get('last_signal_funnel') or {}),
                'last_block_reason': s.get('_last_block_reason'),
                'last_block_at': s.get('_last_block_at'),
                'indicators_ready': bool(s.get('_indicators_ready', False)),
            }
        status['oi_data'] = self.oi_data
        status['completed_trades'] = self.completed_trades
        return status


# ============================================================================
# STATUS FILE (for dashboard integration)
# ============================================================================

def save_live_status(trader, suffix=""):
    """Save live status to JSON for dashboard to read.
    suffix: optional suffix for multi-TF mode (e.g. '_3min')
    Atomic — never leaves a partial file even on SIGKILL.
    """
    fname = f"live_status{suffix}.json" if suffix else "live_status.json"
    status_file = os.path.join(LOG_DIR, fname)
    try:
        status = trader.get_status()
        atomic_write_json(status_file, status, indent=2)
    except Exception as e:
        logger.error(f"Status save error: {e}")


def status_writer_thread(trader, interval=5, suffix=""):
    """Background thread to write status every N seconds."""
    while trader.running:
        save_live_status(trader, suffix=suffix)
        time.sleep(interval)
    # Final write
    save_live_status(trader, suffix=suffix)


# ============================================================================
# MAIN
# ============================================================================

def main():
    parser = argparse.ArgumentParser(description="UIMP V7.1 Live Trader")
    parser.add_argument("--token", help="Fyers access token")
    parser.add_argument("--instrument", default="ALL",
                        choices=["NIFTY", "BANKNIFTY", "SENSEX",
                                 "CRUDEOIL", "NATURALGAS", "CRUDEOILM", "NATGASM",
                                 "NSE", "BSE", "MCX", "MCXMINI", "ALL"],
                        help="NIFTY, BANKNIFTY, SENSEX, CRUDEOIL, NATURALGAS, CRUDEOILM, NATGASM, NSE, BSE, MCX, MCXMINI, ALL")
    parser.add_argument("--paper", action="store_true", help="Paper trading mode (no real orders)")
    parser.add_argument("--lots", type=int, default=1, help="Number of lots per trade")
    parser.add_argument("--capital", type=float, default=100000, help="Trading capital")
    parser.add_argument("--risk", type=float, default=1.0, help="Risk per trade (pct)")
    parser.add_argument("--poll", type=int, default=60, help="Poll interval in seconds")
    parser.add_argument("--min-score", type=int, default=25, help="Minimum score threshold")
    parser.add_argument("--min-conf", type=int, default=4, help="Minimum confluence")
    parser.add_argument("--delta", type=float, default=0.45, help="Target option delta")
    args = parser.parse_args()

    if not FYERS_AVAILABLE:
        print("ERROR: fyers-apiv3 is required. Install with:")
        print("  pip install fyers-apiv3")
        sys.exit(1)

    # Get Fyers client
    fyers = get_fyers_client(token=args.token)

    # Determine instruments
    inst_map = {
        "ALL": ["NIFTY", "BANKNIFTY", "SENSEX", "CRUDEOIL", "NATURALGAS", "CRUDEOILM", "NATGASM"],
        "NSE": ["NIFTY", "BANKNIFTY"],
        "BSE": ["SENSEX"],
        "MCX": ["CRUDEOIL", "NATURALGAS"],
        "MCXMINI": ["CRUDEOILM", "NATGASM"],
    }
    instruments = inst_map.get(args.instrument, [args.instrument])

    # Build params
    params = {**DEFAULT_PARAMS}
    params['capital'] = args.capital
    params['risk_pct'] = args.risk
    params['lots'] = args.lots
    params['min_score'] = args.min_score
    params['min_confluence'] = args.min_conf

    # Create trader
    trader = LiveTrader(fyers, instruments=instruments, params=params, paper=args.paper)

    # Start status writer thread
    status_thread = threading.Thread(target=status_writer_thread, args=(trader,), daemon=True)
    status_thread.start()

    # Run
    trader.run(poll_interval=args.poll)


if __name__ == "__main__":
    main()
