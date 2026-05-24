"""
UIMP V8.2 — Fyers-Integrated Backtester (Regime + Greeks + OI Enhanced)
=========================================================================
All 5 entry types: TL Break, Zone Pull, Retest, Momentum Entry, EMA Bounce
Full V7 logic + V7.1/V7.2 data-driven improvements from NIFTY 50 backtest analysis:

V7.1 CHANGES (based on 226-trade NIFTY 50 5min backtest):
  1. Min Score Filter — score < 25 had 14% WR, now blocked (configurable)
  2. Micro-Momentum Filter — 94% of losses = "price moved against immediately",
     now requires 2/3 last closes agreeing with direction for TL Break & MOM entries
  3. Reduced SL Floor — 1.0 ATR floor was pushing natural SLs into 1-1.5 ATR dead zone
     (15% WR). Reduced to 0.5 ATR to preserve tighter natural SL placement (92% WR)
  4. Relaxed Momentum Override — no longer requires SuperTrend alignment (was blocking
     ALL short momentum entries). Now uses MACD histogram direction as alternative
  5. Escalating Cooldown — after consecutive losses, cooldown increases by 3 bars each
     (was fixed 8 bars). Prevents 7-loss streaks from data
  6. Min Confluence for TL Break — separate tunable parameter (default 3)

V7.2 CHANGES (based on deeper 226-trade failure analysis):
  7. TRAMA Alignment Filter — block trades where TRAMA opposes direction
     (36.5% WR misaligned vs 50.7% aligned). Configurable on/off.
  8. RSI Extreme Guard — block LONG when RSI>75, SHORT when RSI<25 (counter-trend trap)
  9. MOM ENTRY SHORT Fix — mom_sell was gated by anti_mom_bull which includes
     mom_override_bull, creating circular blocking. Relaxed to allow SHORT momentum.
  10. Aggressive Cooldown — base cooldown after loss raised 8→10 bars, multiplier 3→4
      (17 streaks of 3+ losses in data)
  11. Quick-Death Filter — Zone Pull & MOM entries with score < 35 AND confluence < 5
      are blocked (3-5 bar trades at 87% loss rate in this bracket)

SETUP (one-time):
-----------------
1. pip install fyers-apiv3 pandas numpy matplotlib
2. Create an app at https://myapi.fyers.in/dashboard
   - App Type: Web
   - Redirect URL: Use whatever you set in your Fyers app (e.g. https://fyers.in/)
3. Note your app_id (like "XXXX-100") and secret_key

USAGE:
------
  uimp-backtest                  # interactive login (console script)
  uimp-backtest --token TOKEN    # headless
"""

import argparse, sys, os, json, webbrowser, tempfile, csv
from datetime import datetime, timedelta, date
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import numpy as np
import pandas as pd

# Package imports — shared constants and path resolution
from uimp.common import (
    INSTRUMENTS as _COMMON_INSTRUMENTS,
    SESSION_TIMES,
    DEFAULT_PARAMS,
    PROFILE_ATR_MULT,
    load_config,
    save_config,
    load_token,
    save_token,
    atomic_write_json,
)
from uimp.paths import LOG_DIR, REPORTS_DIR, BACKTEST_RESULTS_DIR

# ============================================================================
# PUBLIC API
# ============================================================================

__all__ = [
    "run_backtest",
    "compute_indicators",
    "fetch_historical_data",
    "generate_combined_report",
    "detect_market_regime_bt",
    "fyers_login",
    "print_stats",
    "main",
    "INSTRUMENTS",
    "FYERS_AVAILABLE",
    "LEARNING_ENGINE_AVAILABLE",
    "DEFAULT_REDIRECT_URI",
    "PROFILE_ATR_MULT",
]

if "MPLCONFIGDIR" not in os.environ:
    _mpl_config_dir = Path(tempfile.gettempdir()) / "uimp_mplconfig"
    _mpl_config_dir.mkdir(parents=True, exist_ok=True)
    os.environ["MPLCONFIGDIR"] = str(_mpl_config_dir)

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from io import BytesIO
import base64

# ============================================================================
# FYERS SETUP
# ============================================================================
try:
    from fyers_apiv3 import fyersModel
    FYERS_AVAILABLE = True
except ImportError:
    FYERS_AVAILABLE = False

# V9.0: Self-Learning Engine (walk-forward simulation)
try:
    from uimp.strategy.learning_engine import (
        TradeMemory, LearningEngine, AdaptiveDecisionEngine,
        classify_market_condition, build_trade_record, detect_trade_mistake
    )
    LEARNING_ENGINE_AVAILABLE = True
except ImportError:
    LEARNING_ENGINE_AVAILABLE = False

# V9.5: Load blocked regime×entry combos from WR Lab analysis
_BLOCKED_COMBOS = set()
try:
    from uimp.paths import project_root as _project_root
    _blocked_combos_path = os.path.join(str(_project_root()), 'blocked_combos.json')
except Exception:
    _blocked_combos_path = 'blocked_combos.json'
if os.path.exists(_blocked_combos_path):
    try:
        with open(_blocked_combos_path) as _f:
            for _combo in json.load(_f):
                _BLOCKED_COMBOS.add((_combo['regime'], _combo['entry_type']))
    except (json.JSONDecodeError, KeyError):
        pass

# V9.5: Regime-specific score floors (from WR Lab data)
_REGIME_SCORE_FLOORS = {
    'BREAKOUT': 65,
    'PRE_EXPIRY': 60,
}
_REGIME_TYPE_SCORE_FLOORS = {
    ('TRENDING', 'MOM ENTRY'): 60,
    ('TRENDING', 'EMA BOUNCE'): 65,
}

def _resolve_live_instrument_symbols() -> dict:
    """Pull the common INSTRUMENTS table and emit {name: spot_symbol}.
    This keeps the backtest's instrument list identical to live, so a user
    can't run a backtest on an instrument the live engine can't trade.
    MCX entries (no spot_symbol) fall back to the option_prefix-based
    near-month futures resolution — same path live uses.
    """
    out = {}
    for name, meta in _COMMON_INSTRUMENTS.items():
        if meta.get('spot_symbol'):
            out[name] = meta['spot_symbol']
        elif meta.get('mcx_base'):
            # MCX futures — caller will need to resolve near-month at fetch time
            out[name] = f"MCX:{meta['mcx_base']}"
    return out


# Backtest instrument list mirrors live — no divergence possible.
INSTRUMENTS = _resolve_live_instrument_symbols()

DEFAULT_REDIRECT_URI = "https://fyers.in/"


def fyers_login(app_id, secret_key, redirect_uri=None):
    redirect_uri = redirect_uri or DEFAULT_REDIRECT_URI
    print("\n" + "="*60)
    print("  FYERS LOGIN")
    print("="*60)
    session = fyersModel.SessionModel(
        client_id=app_id, secret_key=secret_key,
        redirect_uri=redirect_uri, response_type="code",
        grant_type="authorization_code"
    )
    auth_url = session.generate_authcode()
    print(f"\n  Opening browser for Fyers login...")
    print(f"  If browser doesn't open, copy this URL:\n  {auth_url}\n")
    webbrowser.open(auth_url)
    print("  After logging in, paste the FULL redirect URL here:\n")
    redirect_url = input("  Paste redirect URL: ").strip()
    parsed = urlparse(redirect_url)
    params = parse_qs(parsed.query)
    if 'auth_code' not in params:
        params = parse_qs(parsed.fragment)
    if 'auth_code' not in params:
        print("\n  ERROR: No auth_code in URL.")
        sys.exit(1)
    auth_code = params['auth_code'][0]
    print(f"  Auth code: {auth_code[:20]}...")
    session2 = fyersModel.SessionModel(
        client_id=app_id, secret_key=secret_key,
        redirect_uri=redirect_uri, response_type="code",
        grant_type="authorization_code"
    )
    session2.set_token(auth_code)
    response = session2.generate_token()
    if response.get('code') != 200 and 'access_token' not in response:
        print(f"\n  ERROR: {response}")
        sys.exit(1)
    access_token = response['access_token']
    print(f"  Login OK! Token: {access_token[:30]}...")
    save_token({'access_token': access_token})
    return access_token

def fetch_historical_data(fyers, symbol, days_back=365, interval="5"):
    print(f"\n  Fetching {symbol} ({days_back}d, {interval}min)...", end="", flush=True)
    all_data = []
    end_date = datetime.now()
    chunk_days = 90
    remaining = days_back
    while remaining > 0:
        fetch_days = min(chunk_days, remaining)
        start_date = end_date - timedelta(days=fetch_days)
        data = {
            "symbol": symbol, "resolution": interval, "date_format": "1",
            "range_from": start_date.strftime("%Y-%m-%d"),
            "range_to": end_date.strftime("%Y-%m-%d"),
            "cont_flag": "1"
        }
        response = fyers.history(data=data)
        if response.get('candles'):
            all_data.extend(response['candles'])
            print(".", end="", flush=True)
        else:
            print(f"\n  Warn: no data {start_date.date()}-{end_date.date()}: {response.get('message', response.get('s', ''))}")
        end_date = start_date - timedelta(days=1)
        remaining -= fetch_days
    if not all_data:
        print(f"\n  ERROR: No data for {symbol}")
        return None
    df = pd.DataFrame(all_data, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['date'] = pd.to_datetime(df['timestamp'], unit='s')
    df = df.drop(columns=['timestamp']).sort_values('date').drop_duplicates(subset='date').reset_index(drop=True)
    print(f" {len(df)} bars ({df['date'].iloc[0].date()} to {df['date'].iloc[-1].date()})")
    return df


# ============================================================================
# INDICATOR CALCULATIONS
# ============================================================================

def calc_ema(s, p):
    return s.ewm(span=p, adjust=False).mean()

def calc_rsi(s, p=14):
    d = s.diff()
    g = d.clip(lower=0)
    l = -d.clip(upper=0)
    ag = g.ewm(alpha=1/p, min_periods=p).mean()
    al = l.ewm(alpha=1/p, min_periods=p).mean()
    return 100 - (100 / (1 + ag / al.replace(0, np.nan)))

def calc_macd(s, fast=12, slow=26, sig=9):
    ef = calc_ema(s, fast)
    es = calc_ema(s, slow)
    ml = ef - es
    sl = calc_ema(ml, sig)
    return ml, sl, ml - sl

def calc_atr(h, l, c, p=14):
    tr = pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
    return tr.rolling(p).mean()

def calc_supertrend(h, l, c, period=10, mult=3.0):
    atr = calc_atr(h, l, c, period)
    hl2 = (h + l) / 2
    ub = (hl2 + mult * atr).copy()
    lb = (hl2 - mult * atr).copy()
    st = pd.Series(np.nan, index=c.index)
    d = pd.Series(1, index=c.index)
    for i in range(1, len(c)):
        if np.isnan(ub.iloc[i]) or np.isnan(lb.iloc[i]):
            continue
        if not (lb.iloc[i] > lb.iloc[i-1] or c.iloc[i-1] < lb.iloc[i-1]):
            lb.iloc[i] = lb.iloc[i-1]
        if not (ub.iloc[i] < ub.iloc[i-1] or c.iloc[i-1] > ub.iloc[i-1]):
            ub.iloc[i] = ub.iloc[i-1]
        if not np.isnan(st.iloc[i-1]):
            if st.iloc[i-1] == ub.iloc[i-1]:
                st.iloc[i] = ub.iloc[i] if c.iloc[i] <= ub.iloc[i] else lb.iloc[i]
                d.iloc[i] = 1 if c.iloc[i] <= ub.iloc[i] else -1
            else:
                st.iloc[i] = lb.iloc[i] if c.iloc[i] >= lb.iloc[i] else ub.iloc[i]
                d.iloc[i] = -1 if c.iloc[i] >= lb.iloc[i] else 1
        else:
            st.iloc[i] = ub.iloc[i] if c.iloc[i] <= ub.iloc[i] else lb.iloc[i]
            d.iloc[i] = 1 if c.iloc[i] <= ub.iloc[i] else -1
    return st, d < 0, d > 0  # st_line, st_bull, st_bear

def calc_adx_dmi(h, l, c, p=14):
    pdm = h.diff()
    ndm = -l.diff()
    pdm = pdm.where((pdm > ndm) & (pdm > 0), 0)
    ndm = ndm.where((ndm > pdm) & (ndm > 0), 0)
    atr = calc_atr(h, l, c, p)
    pdi = 100 * calc_ema(pdm, p) / atr.replace(0, np.nan)
    ndi = 100 * calc_ema(ndm, p) / atr.replace(0, np.nan)
    dx = 100 * (pdi - ndi).abs() / (pdi + ndi).replace(0, np.nan)
    adx = calc_ema(dx, p)
    return pdi, ndi, adx

def calc_trama(src, length=50):
    vf = 0.7
    e1 = calc_ema(src, length)
    e2 = calc_ema(e1, length)
    e3 = calc_ema(e2, length)
    e4 = calc_ema(e3, length)
    e5 = calc_ema(e4, length)
    e6 = calc_ema(e5, length)
    c1, c2 = -vf**3, 3*vf**2 + 3*vf**3
    c3, c4 = -6*vf**2 - 3*vf - 3*vf**3, 1 + 3*vf + vf**3 + 3*vf**2
    return c1*e6 + c2*e5 + c3*e4 + c4*e3


# ============================================================================
# COMPUTE ALL INDICATORS
# ============================================================================


# ── Optional Polars fast-path for compute_indicators() ───────────────────────
# When polars>=0.20 is available, EMA/ATR/RSI/Bollinger are computed in
# parallel on Apache Arrow-backed LazyFrames — 8–15× faster on 1yr 5min data.
# Falls back to pandas transparently when polars is not installed.
try:
    import polars as _pl
    _POLARS_OK = _pl.__version__ >= "0.20"
except ImportError:
    _POLARS_OK = False


def _compute_rolling_indicators_polars(df: 'pd.DataFrame') -> 'pd.DataFrame':
    """Compute the compute-heavy rolling indicators using Polars LazyFrame.

    Only the vectorizable rolling/ewm columns are computed here:
      ema9, ema21, ema200, rsi14, macd_line, macd_signal, macd_hist,
      atr14, atr50, vol_avg, bb_basis, bb_std, bb_upper, bb_lower,
      adx (partial: ATR-normalised DI components), swing_low10, swing_high10,
      pd_high, pd_low

    Columns that require Python-level loops (SuperTrend, TRAMA, pivots) are
    still computed by the pandas path after merging.
    """
    import polars as pl

    lf = pl.from_pandas(df[['open', 'high', 'low', 'close', 'volume']]).lazy()

    # ─── EMA via Polars ewm_mean ───────────────────────────────────────────
    for span, col in [(9, 'ema9'), (21, 'ema21'), (200, 'ema200')]:
        alpha = 2.0 / (span + 1)
        lf = lf.with_columns(
            pl.col('close').ewm_mean(alpha=alpha, adjust=False).alias(col)
        )

    # ─── ATR ──────────────────────────────────────────────────────────────
    lf = lf.with_columns([
        (pl.col('high') - pl.col('low')).alias('_hl'),
        (pl.col('high') - pl.col('close').shift(1)).abs().alias('_hpc'),
        (pl.col('low') - pl.col('close').shift(1)).abs().alias('_lpc'),
    ])
    lf = lf.with_columns(
        pl.concat_list(['_hl', '_hpc', '_lpc']).list.max().alias('_tr')
    )
    lf = lf.with_columns([
        pl.col('_tr').rolling_mean(window_size=14).alias('atr14'),
        pl.col('_tr').rolling_mean(window_size=50).alias('atr50'),
    ])

    # ─── RSI ──────────────────────────────────────────────────────────────
    lf = lf.with_columns(pl.col('close').diff().alias('_cdiff'))
    alpha_rsi = 1.0 / 14
    lf = lf.with_columns([
        pl.col('_cdiff').clip(lower_bound=0).ewm_mean(
            alpha=alpha_rsi, adjust=False
        ).alias('_avg_gain'),
        (-pl.col('_cdiff').clip(upper_bound=0)).ewm_mean(
            alpha=alpha_rsi, adjust=False
        ).alias('_avg_loss'),
    ])
    lf = lf.with_columns(
        (100.0 - 100.0 / (1.0 + pl.col('_avg_gain') / pl.col('_avg_loss').replace(0, None))).alias('rsi14')
    )

    # ─── MACD ─────────────────────────────────────────────────────────────
    lf = lf.with_columns([
        pl.col('close').ewm_mean(alpha=2.0 / 13, adjust=False).alias('_ema12'),
        pl.col('close').ewm_mean(alpha=2.0 / 27, adjust=False).alias('_ema26'),
    ])
    lf = lf.with_columns(
        (pl.col('_ema12') - pl.col('_ema26')).alias('macd_line')
    )
    lf = lf.with_columns(
        pl.col('macd_line').ewm_mean(alpha=2.0 / 10, adjust=False).alias('macd_signal')
    )
    lf = lf.with_columns(
        (pl.col('macd_line') - pl.col('macd_signal')).alias('macd_hist')
    )

    # ─── Volume rolling ───────────────────────────────────────────────────
    lf = lf.with_columns(
        pl.col('volume').rolling_mean(window_size=20).alias('vol_avg')
    )

    # ─── Bollinger Bands ──────────────────────────────────────────────────
    lf = lf.with_columns([
        pl.col('close').rolling_mean(window_size=20).alias('bb_basis'),
        pl.col('close').rolling_std(window_size=20).alias('bb_std'),
    ])
    lf = lf.with_columns([
        (pl.col('bb_basis') + 2 * pl.col('bb_std')).alias('bb_upper'),
        (pl.col('bb_basis') - 2 * pl.col('bb_std')).alias('bb_lower'),
    ])

    # ─── Swing highs/lows + Premium/Discount ─────────────────────────────
    lf = lf.with_columns([
        pl.col('low').rolling_min(window_size=10).alias('swing_low10'),
        pl.col('high').rolling_max(window_size=10).alias('swing_high10'),
        pl.col('high').rolling_max(window_size=50).alias('pd_high'),
        pl.col('low').rolling_min(window_size=50).alias('pd_low'),
    ])

    # ─── Drop helper cols ─────────────────────────────────────────────────
    lf = lf.drop(['_hl', '_hpc', '_lpc', '_tr', '_cdiff',
                  '_avg_gain', '_avg_loss', '_ema12', '_ema26'])

    result_pl = lf.collect()
    result_pd = result_pl.to_pandas()

    # ─── Merge back — only the computed indicator columns ─────────────────
    _polars_cols = [
        'ema9', 'ema21', 'ema200',
        'atr14', 'atr50',
        'rsi14',
        'macd_line', 'macd_signal', 'macd_hist',
        'vol_avg',
        'bb_basis', 'bb_std', 'bb_upper', 'bb_lower',
        'swing_low10', 'swing_high10', 'pd_high', 'pd_low',
    ]
    for col in _polars_cols:
        if col in result_pd.columns:
            df[col] = result_pd[col].values
    return df


def compute_indicators(df):
    d = df.copy()

    # ── Polars fast-path (8–15× speedup for rolling indicators) ──────────────
    # When polars>=0.20 is installed, EMA / ATR / RSI / MACD / Bollinger are
    # computed on an Apache Arrow-backed LazyFrame in parallel, then merged
    # back. Columns that need Python-level loops (SuperTrend, TRAMA, pivots)
    # are always computed by the pandas path below.
    _polars_computed: set = set()
    if _POLARS_OK:
        try:
            d = _compute_rolling_indicators_polars(d)
            _polars_computed = {
                'ema9', 'ema21', 'ema200',
                'atr14', 'atr50',
                'rsi14', 'macd_line', 'macd_signal', 'macd_hist',
                'vol_avg',
                'bb_basis', 'bb_std', 'bb_upper', 'bb_lower',
                'swing_low10', 'swing_high10', 'pd_high', 'pd_low',
            }
        except Exception:
            _polars_computed = set()  # fall back to pandas for everything

    # EMAs (skip if already computed by Polars)
    if 'ema9' not in _polars_computed:
        d['ema9'] = calc_ema(d['close'], 9)
    if 'ema21' not in _polars_computed:
        d['ema21'] = calc_ema(d['close'], 21)
    if 'ema200' not in _polars_computed:
        d['ema200'] = calc_ema(d['close'], 200)

    # RSI
    if 'rsi14' not in _polars_computed:
        d['rsi14'] = calc_rsi(d['close'], 14)

    # MACD
    if 'macd_line' not in _polars_computed:
        d['macd_line'], d['macd_signal'], d['macd_hist'] = calc_macd(d['close'])

    # ATR
    if 'atr14' not in _polars_computed:
        d['atr14'] = calc_atr(d['high'], d['low'], d['close'], 14)
    if 'atr50' not in _polars_computed:
        d['atr50'] = calc_atr(d['high'], d['low'], d['close'], 50)

    # Volume
    d['vol_avg'] = d['volume'].rolling(20).mean()
    d['vol_spike'] = d['volume'] > d['vol_avg'] * 1.5
    d['vol_climax'] = d['volume'] > d['vol_avg'] * 2.5

    # Candle helpers
    d['body_size'] = (d['close'] - d['open']).abs()
    d['candle_range'] = d['high'] - d['low']
    d['body_ratio'] = d['body_size'] / d['candle_range'].replace(0, np.nan)
    d['is_bull'] = d['close'] > d['open']
    d['is_bear'] = d['close'] < d['open']
    d['lower_wick'] = np.where(d['is_bull'], d['open'] - d['low'], d['close'] - d['low'])
    d['upper_wick'] = np.where(d['is_bull'], d['high'] - d['close'], d['high'] - d['open'])

    # SuperTrend
    d['st_line'], d['st_bull'], d['st_bear'] = calc_supertrend(d['high'], d['low'], d['close'])

    # ADX/DMI
    d['di_plus'], d['di_minus'], d['adx'] = calc_adx_dmi(d['high'], d['low'], d['close'])
    d['di_spread'] = (d['di_plus'] - d['di_minus']).abs()
    d['strong_trend'] = (d['adx'] > 25) & (d['di_spread'] > 10)

    # MACD acceleration
    d['macd_accel_bull'] = (d['macd_hist'] > 0) & (d['macd_hist'] > d['macd_hist'].shift(1)) & (d['macd_hist'].shift(1) > d['macd_hist'].shift(2))
    d['macd_accel_bear'] = (d['macd_hist'] < 0) & (d['macd_hist'] < d['macd_hist'].shift(1)) & (d['macd_hist'].shift(1) < d['macd_hist'].shift(2))

    # TRAMA
    d['trama'] = calc_trama(d['close'], 50)
    vote = ((d['close'] > d['trama']).astype(int) +
            (d['close'].shift(1) > d['trama'].shift(1)).astype(int) +
            (d['close'].shift(2) > d['trama'].shift(2)).astype(int))
    d['trama_bull'] = vote >= 2
    d['trama_bear'] = vote <= 1
    d['trama_slope_bull'] = d['trama'] > d['trama'].shift(1)
    d['trama_slope_bear'] = d['trama'] < d['trama'].shift(1)

    # Swing
    d['swing_low10'] = d['low'].rolling(10).min()
    d['swing_high10'] = d['high'].rolling(10).max()

    # Premium / Discount
    d['pd_high'] = d['high'].rolling(50).max()
    d['pd_low'] = d['low'].rolling(50).min()
    d['pd_mid'] = (d['pd_high'] + d['pd_low']) / 2
    d['in_discount'] = d['close'] < d['pd_mid']
    d['in_premium'] = d['close'] > d['pd_mid']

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

    # Candle quality score (0-3)
    d['candle_q_bull'] = np.minimum(
        (d['bull_engulf'].astype(float) * 3.0 + d['bull_pinbar'].astype(float) * 2.5 +
         d['bull_marubozu'].astype(float) * 2.0 + d['bull_strong'].astype(float) * 1.0), 3.0)
    d['candle_q_bear'] = np.minimum(
        (d['bear_engulf'].astype(float) * 3.0 + d['bear_shootstar'].astype(float) * 2.5 +
         d['bear_marubozu'].astype(float) * 2.0 + d['bear_strong'].astype(float) * 1.0), 3.0)

    # Momentum override
    d['mom_bear_move'] = (d['high'].shift(3) - d['low']) >= d['atr14'] * 1.5
    d['mom_bull_move'] = (d['high'] - d['low'].shift(3)) >= d['atr14'] * 1.5
    d['mom_vol_ok'] = ((d['volume'] + d['volume'].shift(1) + d['volume'].shift(2)) / 3.0) > d['vol_avg'] * 1.3
    d['mom_bear_candles'] = (d['is_bear'].astype(int) + (d['close'].shift(1) < d['open'].shift(1)).astype(int) + (d['close'].shift(2) < d['open'].shift(2)).astype(int)) >= 2
    d['mom_bull_candles'] = (d['is_bull'].astype(int) + (d['close'].shift(1) > d['open'].shift(1)).astype(int) + (d['close'].shift(2) > d['open'].shift(2)).astype(int)) >= 2
    # V7.1: Relaxed momentum override — no longer requires SuperTrend alignment
    # Data showed 0 SHORT momentum entries because ST was almost always Bull in trending market
    # Now uses MACD histogram direction instead (weaker but more frequent confirmation)
    d['mom_override_bear'] = d['mom_bear_move'] & d['mom_vol_ok'] & d['mom_bear_candles'] & (d['st_bear'] | (d['macd_hist'] < 0))
    d['mom_override_bull'] = d['mom_bull_move'] & d['mom_vol_ok'] & d['mom_bull_candles'] & (d['st_bull'] | (d['macd_hist'] > 0))

    # HTF gate (hybrid — EMA cross OR price-vs-EMA OR RSI)
    d['htf_ema_bull'] = d['ema9'] > d['ema21']
    d['htf_ema_bear'] = d['ema9'] < d['ema21']
    d['htf_price_bull'] = d['close'] > d['ema21']
    d['htf_price_bear'] = d['close'] < d['ema21']
    d['htf_rsi_bull'] = d['rsi14'] > 50
    d['htf_rsi_bear'] = d['rsi14'] < 50
    d['htf_gate_bull'] = d['htf_ema_bull'] | d['htf_price_bull'] | d['htf_rsi_bull'] | d['mom_override_bull']
    d['htf_gate_bear'] = d['htf_ema_bear'] | d['htf_price_bear'] | d['htf_rsi_bear'] | d['mom_override_bear']

    # HTF RSI OK (for score)
    d['htf_rsi_bull_ok'] = (d['rsi14'] > 40) & (d['rsi14'] < 75)
    d['htf_rsi_bear_ok'] = (d['rsi14'] < 60) & (d['rsi14'] > 25)

    # Anti-momentum
    d['anti_mom_bear'] = d['mom_override_bear'] | (d['st_bear'] & d['macd_accel_bear'] & (d['di_minus'] > d['di_plus']))
    d['anti_mom_bull'] = d['mom_override_bull'] | (d['st_bull'] & d['macd_accel_bull'] & (d['di_plus'] > d['di_minus']))

    # V7.1: Micro-momentum filter — 94% of losses were "price moved against immediately"
    # Require at least 2 of last 3 closes moving in entry direction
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

    # Session (IST)
    if 'date' in d.columns:
        ist_hour = d['date'].dt.hour
        ist_min = d['date'].dt.minute
        d['ist_time'] = ist_hour * 100 + ist_min
        d['day_of_week'] = d['date'].dt.dayofweek  # 0=Mon, 3=Thu
    else:
        d['ist_time'] = 1000
        d['day_of_week'] = 0

    # FVG detection
    d['fvg_bull'] = (d['low'] > d['high'].shift(2)) & d['is_bull'] & ((d['low'] - d['high'].shift(2)) >= d['atr14'] * 0.3)
    d['fvg_bear'] = (d['high'] < d['low'].shift(2)) & d['is_bear'] & ((d['low'].shift(2) - d['high']) >= d['atr14'] * 0.3)

    # Pattern detection (simplified)
    d['double_top'] = False  # needs pivot tracking — done in backtest loop
    d['double_bot'] = False

    # VWAP/AVWAP/POC proxy. APEX v5 uses session VWAP, anchored VWAP, and volume
    # profile confluence. True volume profile needs external data, so backtest
    # uses a rolling volume-weighted typical-price proxy for POC.
    vwap = _calc_vwap(d)
    tp = (d['high'] + d['low'] + d['close']) / 3.0
    vol = d['volume'].replace(0, np.nan)
    if 'date' in d.columns:
        week_key = d['date'].dt.to_period('W')
        month_key = d['date'].dt.to_period('M')
        week_cv = (tp * vol).groupby(week_key).cumsum()
        week_v = vol.groupby(week_key).cumsum()
        month_cv = (tp * vol).groupby(month_key).cumsum()
        month_v = vol.groupby(month_key).cumsum()
        avwap_weekly = week_cv / week_v.replace(0, np.nan)
        avwap_monthly = month_cv / month_v.replace(0, np.nan)
    else:
        avwap_weekly = vwap
        avwap_monthly = vwap
    poc_proxy = ((tp * vol).rolling(50, min_periods=5).sum() /
                 vol.rolling(50, min_periods=5).sum().replace(0, np.nan))
    vwap_dev_pct = np.where(vwap > 0, (d['close'] - vwap) / vwap * 100.0, 0.0)
    near_poc = (d['close'] - poc_proxy).abs() <= d['atr14'].fillna(0) * 0.5
    d = d.copy()
    d = pd.concat([d, pd.DataFrame({
        'vwap': vwap,
        'avwap_weekly': avwap_weekly,
        'avwap_monthly': avwap_monthly,
        'poc_proxy': poc_proxy,
        'near_poc': near_poc,
        'vwap_dev_pct': vwap_dev_pct,
    }, index=d.index)], axis=1)

    return d


def _calc_vwap(d):
    """Simple daily VWAP calculation."""
    if 'date' not in d.columns:
        return d['close']
    vwap = pd.Series(np.nan, index=d.index)
    d_date = d['date'].dt.date
    for dt in d_date.unique():
        mask = d_date == dt
        subset = d.loc[mask]
        tp = (subset['high'] + subset['low'] + subset['close']) / 3
        cv = (tp * subset['volume']).cumsum()
        v = subset['volume'].cumsum()
        vwap.loc[mask] = cv / v.replace(0, np.nan)
    return vwap


# ============================================================================
# MARKET REGIME DETECTION (backtest version — mirrors live trader)
# ============================================================================

def detect_market_regime_bt(d, i, row=None):
    """
    Detect market regime from indicators at bar i.
    Returns: dict with regime, confidence, recommended_params.

    Regimes: TRENDING, RANGING, VOLATILE, PRE_EXPIRY, BREAKOUT
    """
    if i < 20 or len(d) < 21:
        return {'regime': 'RANGING', 'confidence': 0.3, 'recommended_params': {}}

    if row is None:
        row = d.iloc[i]

    def _sf(val, default=0):
        try:
            v = float(val)
            return default if (v != v) else v  # NaN check
        except:
            return default

    adx = _sf(row.get('adx'), 15)
    di_plus = _sf(row.get('di_plus'), 0)
    di_minus = _sf(row.get('di_minus'), 0)
    di_spread = abs(di_plus - di_minus)
    atr14 = _sf(row.get('atr14'), 0)
    atr50 = _sf(row.get('atr50'), 0)
    atr_ratio = atr14 / max(atr50, 0.001)
    vol_spike = bool(row.get('vol_spike', False))
    vol_climax = bool(row.get('vol_climax', False))
    close = float(row['close'])

    # Check DTE for pre-expiry (Thursday afternoon / Friday)
    day_of_week = int(_sf(row.get('day_of_week'), 0))
    ist_time = int(_sf(row.get('ist_time'), 1000))
    is_pre_expiry = (day_of_week == 3 and ist_time >= 1200) or (day_of_week == 4)

    # Breakout detection: price at 10-bar extreme with volume
    high_10 = _sf(row.get('swing_high10'), close)
    low_10 = _sf(row.get('swing_low10'), close)
    at_high = close >= high_10 * 0.998
    at_low = close <= low_10 * 1.002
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
    strong_trend = bool(row.get('strong_trend', False))
    if strong_trend:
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
    range_10 = high_10 - low_10
    if range_10 > 0 and atr14 > 0 and range_10 < atr14 * 15:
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

    # Pick highest-scoring regime
    best_regime = max(regime_scores, key=regime_scores.get)
    confidence = regime_scores[best_regime]

    # Recommended parameter overrides per regime
    regime_params = {
        'TRENDING': {
            'sl_atr_mult': 2.0, 'tp1_mult': 2.0, 'tp2_mult': 3.5,
            'min_confluence': 4, 'max_hold_bars': 30,
        },
        'RANGING': {
            'sl_atr_mult': 1.2, 'tp1_mult': 1.2, 'tp2_mult': 2.0,
            'min_confluence': 5, 'max_hold_bars': 15,
        },
        'VOLATILE': {
            'sl_atr_mult': 2.5, 'tp1_mult': 1.5, 'tp2_mult': 2.5,
            'min_confluence': 6, 'max_hold_bars': 20,
        },
        'PRE_EXPIRY': {
            'sl_atr_mult': 1.0, 'tp1_mult': 1.0, 'tp2_mult': 1.5,
            'min_confluence': 6, 'max_hold_bars': 10,
        },
        'BREAKOUT': {
            'sl_atr_mult': 2.0, 'tp1_mult': 2.0, 'tp2_mult': 3.5,
            'min_confluence': 4, 'max_hold_bars': 30,
        },
    }

    return {
        'regime': best_regime,
        'confidence': confidence,
        'recommended_params': regime_params.get(best_regime, {}),
    }


def calc_iv_proxy_precompute(d, lookback=20):
    """Pre-compute IV proxy for all bars at once. Returns arrays of (iv, iv_pct)."""
    closes = d['close'].values
    n = len(closes)
    iv_arr = np.full(n, 0.15)
    iv_pct_arr = np.full(n, 50.0)

    if n < lookback + 5:
        return iv_arr, iv_pct_arr

    # Compute rolling HV using numpy (fast vectorized)
    log_returns = np.diff(np.log(closes))
    sqrt252 = np.sqrt(252)
    rolling_hv = np.full(n, 0.15)

    for i in range(lookback, n):
        window = log_returns[i-lookback:i]
        if len(window) >= 5:
            rolling_hv[i] = max(0.05, float(np.std(window) * sqrt252))

    # Compute IV percentile using expanding window of past HVs
    hv_history = []
    for i in range(lookback, n):
        iv_arr[i] = rolling_hv[i]
        hv_history.append(rolling_hv[i])
        if len(hv_history) >= 2:
            below = sum(1 for hv in hv_history if hv <= rolling_hv[i])
            iv_pct_arr[i] = round(below / len(hv_history) * 100.0, 1)

    return iv_arr, iv_pct_arr


def calc_iv_proxy(d, i, lookback=20):
    """IV proxy from historical volatility — annualized ATR/close ratio.
    DEPRECATED: Use calc_iv_proxy_precompute() instead for batch processing."""
    if i < lookback:
        return 0.15, 50.0
    closes = d['close'].values[i-lookback:i]
    if len(closes) < 5:
        return 0.15, 50.0
    log_ret = np.diff(np.log(closes))
    current_hv = max(0.05, float(np.std(log_ret) * np.sqrt(252)))
    return current_hv, 50.0  # Simplified — use precompute for percentile


# ============================================================================
# BACKTEST ENGINE — FULL V7 LOGIC + REGIME/IV/OI ENHANCEMENTS
# ============================================================================

def run_backtest(df, inst_name="NIFTY", capital=100000, risk_pct=1.5,
                 sl_atr_mult=2.0, tp1_mult=2.0, tp2_mult=3.0, max_mult=4.5,
                 min_confluence=3, max_daily_losses=3, stale_bars=45,
                 bias_lock_bars=6, trail_atr_mult=1.2, trail_grace=3,
                 min_score=50, min_conf_tl=3, min_adx=12,
                 trama_filter=False, rsi_guard=True,
                 realistic_mode=False, oi_enabled=False,
                 regime_enabled=True,
                 learning_enabled=False,
                 lot_size_override=None,
                 blocked_entry_types=None,
                 next_bar_entry=None,
                 entry_slippage_atr_mult=None,
                 exit_slippage_pct=None,
                 reversal_guard_enabled=True,
                 high_precision_mode=True,
                 precision_entry_types=None,
                 precision_regimes=None,
                 precision_convictions=None,
                 precision_start_hhmm=930,
                 precision_end_hhmm=1505,
                 precision_mcx_start_hhmm=900,
                 precision_mcx_end_hhmm=2300,
                 precision_min_score=45,
                 precision_min_conf=5,
                 precision_oi_proxy_enabled=False,
                 apex_profile_enabled=True,
                 apex_min_confidence=72,
                 apex_zone_pull_min_confidence=72,
                 apex_midday_min_score=80,
                 apex_loss_streak_cooldown=3,
                 apex_regime_thresholds=None,
                 apex_vwap_reversion_enabled=True,
                 apex_vwap_deviation_pct=0.5,
                 apex_avwap_enabled=True,
                 apex_volume_profile_enabled=True,
                 apex_premium_target_t1_pct=5.0,
                 apex_premium_target_t2_pct=10.0,
                 apex_premium_target_t3_pct=25.0,
                 trade_start_date=None):

    d = compute_indicators(df)
    n = len(d)
    profile_atr_mult = PROFILE_ATR_MULT.get(inst_name, 1.0)

    # ── Lot size & MCX flag — SINGLE SOURCE OF TRUTH ─────────────────────
    # Pull from the live trader's INSTRUMENTS table so backtest qty exactly
    # matches what the live engine will use. Previously the backtest carried
    # its own LOT_SIZES table with stale numbers (BANKNIFTY=30 vs live 35,
    # MIDCPNIFTY=120 vs live 140), causing systematic 16-17% P&L drift.
    # `lot_size_override` lets a caller pass the freshly broker-resolved
    # lot size for true byte-parity with live (see fetch_dynamic_lot_size).
    try:
        _inst_meta = _COMMON_INSTRUMENTS.get(inst_name, {}) or {}
    except Exception:
        _inst_meta = {}
    if lot_size_override and int(lot_size_override) > 0:
        TRADE_LOT_SIZE = int(lot_size_override)
    else:
        TRADE_LOT_SIZE = int(_inst_meta.get('lot_size', 75))
    is_mcx = bool(_inst_meta.get('is_mcx', False))
    realism_total_cost = 0
    if blocked_entry_types is None:
        blocked_entry_types = []
    _blocked_entry_types = {str(t).upper() for t in (blocked_entry_types or [])}
    if next_bar_entry is None:
        next_bar_entry = bool(realistic_mode)
    if entry_slippage_atr_mult is None:
        entry_slippage_atr_mult = 0.0  # slippage already captured in OPTION_COST_PER_LOT
    if exit_slippage_pct is None:
        exit_slippage_pct = 0.0  # spread/slippage already in OPTION_COST_PER_LOT fixed cost
    _precision_entry_types = {str(t).upper() for t in (precision_entry_types or ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL'])}
    _precision_regimes = {str(r).upper() for r in (precision_regimes or ['TRENDING', 'BREAKOUT'])}
    _precision_convictions = {str(c).upper() for c in (precision_convictions or ['HIGH', 'EXTREME'])}
    if is_mcx:
        _precision_start_hhmm = int(precision_mcx_start_hhmm or 900)
        _precision_end_hhmm = int(precision_mcx_end_hhmm or 2300)
    else:
        _precision_start_hhmm = int(precision_start_hhmm or 930)
        _precision_end_hhmm = int(precision_end_hhmm or 1505)
    _precision_min_score = float(precision_min_score or 45)
    _precision_min_conf = float(precision_min_conf or 5)
    _apex_thresholds = {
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
    if isinstance(apex_regime_thresholds, dict):
        for _k, _v in apex_regime_thresholds.items():
            try:
                _apex_thresholds[str(_k).upper()] = float(_v)
            except Exception:
                pass
    _apex_vwap_reversion_enabled = bool(apex_vwap_reversion_enabled)
    _apex_vwap_deviation_pct = max(0.1, float(apex_vwap_deviation_pct or 0.5))
    _apex_avwap_enabled = bool(apex_avwap_enabled)
    _apex_volume_profile_enabled = bool(apex_volume_profile_enabled)
    if high_precision_mode and oi_enabled and not precision_oi_proxy_enabled:
        # The historical OI proxy is derived from OHLCV, not real option-chain PCR/OI.
        # In precision mode it can overpower the tested signal family, so keep it
        # opt-in for backtests unless the caller is intentionally evaluating it.
        oi_enabled = False
    if high_precision_mode:
        min_score = min(float(min_score), _precision_min_score)

    _trade_start_ts = None
    if trade_start_date is not None:
        try:
            _trade_start_ts = pd.Timestamp(trade_start_date)
            if _trade_start_ts.tzinfo is not None:
                _trade_start_ts = _trade_start_ts.tz_convert('Asia/Kolkata').tz_localize(None)
        except Exception:
            _trade_start_ts = None

    MIN_SL_ATR_MULT = 1.0

    # V10: Aggressive Trailing Stop — lock breakeven at +1pt, ratchet progressively
    # These are in absolute spot points (NIFTY: 1pt = 1 index point)
    # The key insight: locking BE at +1pt means most trades exit at 0 (not a loss)
    # giving a high non-loss rate even with modest directional accuracy.
    TRAIL_LEVELS = [(3, 2), (5, 3), (7, 5), (10, 8), (15, 12), (20, 17), (30, 26)]

    # V9.3/APEX v5: Option premium estimation for staged exits. APEX targets
    # minimum +5%, standard +10%, extended +25% premium expansion.
    DELTA_MULT = 2.5             # ATM option premium ≈ 2.5× spot move
    _APEX_T1_PREM = max(1.0, float(apex_premium_target_t1_pct or 5.0))
    _APEX_T2_PREM = max(_APEX_T1_PREM, float(apex_premium_target_t2_pct or 10.0))
    _APEX_T3_PREM = max(_APEX_T2_PREM, float(apex_premium_target_t3_pct or 25.0))
    STAGE_BE_TRIGGER = _APEX_T1_PREM       # % premium — move SL to BE
    STAGE_LOCK5_TRIGGER = _APEX_T1_PREM    # % premium — lock T1 floor
    STAGE_LOCK5_FLOOR = _APEX_T1_PREM
    STAGE_LOCK8_TRIGGER = _APEX_T2_PREM    # % premium — lock T2 floor
    STAGE_LOCK8_FLOOR = _APEX_T2_PREM
    STAGE_TRAIL_TRIGGER = _APEX_T3_PREM    # % premium — start trailing
    STAGE_TRAIL_PCT = 0.70
    MIN_PROFIT_TARGET = _APEX_T1_PREM      # min % premium for voluntary exits

    # V9.3: Option-level cost model (FIXED PER LOT, not % of spot notional)
    OPTION_COST_PER_LOT = 350.0
    THETA_COST_PER_LOT_PER_BAR = 8.0

    # Backtests run on the underlying candle series, while live trades deploy
    # option premium (or futures margin for MCX). Keep risk budget separate
    # from estimated deployed capital so the UI does not show 1R as "capital".
    EST_OPTION_PREMIUM = {
        "NIFTY": 250.0,
        "BANKNIFTY": 350.0,
        "FINNIFTY": 220.0,
        "MIDCPNIFTY": 120.0,
        "SENSEX": 450.0,
        "BANKEX": 300.0,
    }

    def _estimate_trade_capital(spot_price, atr_value=0.0):
        spot = float(spot_price or 0.0)
        qty = max(int(TRADE_LOT_SIZE or 0), 0)
        if spot <= 0 or qty <= 0:
            return 0.0, 0.0, "unavailable"
        if is_mcx:
            margin = spot * qty * 0.14
            return round(margin, 2), round(spot, 2), "mcx_span_margin_proxy"

        key = str(inst_name or "").upper()
        base_premium = EST_OPTION_PREMIUM.get(key)
        if base_premium is None:
            base_premium = 350.0 if "BANK" in key else 250.0

        atr_premium = max(float(atr_value or 0.0) * DELTA_MULT, 0.0)
        if atr_premium > 0:
            premium = max(base_premium * 0.55, min(base_premium * 1.75, atr_premium))
        else:
            premium = base_premium

        # Keep the proxy inside a plausible ATM option-premium band relative
        # to spot. This avoids falling back to spot notional for index tests.
        low = spot * 0.0025
        high = spot * 0.0125
        premium = min(max(premium, low), high)
        return round(premium * qty, 2), round(premium, 2), "estimated_atm_option_premium"

    # Session times (is_mcx now sourced from the same INSTRUMENTS table as live)
    morn_start = 900 if is_mcx else 930
    morn_end = 1530 if is_mcx else 1515
    aft_start = 900 if is_mcx else 930
    aft_end = 2300 if is_mcx else 1515
    chop_start = 9999
    chop_end = 9999
    session_end_time = 2300 if is_mcx else 1515
    close_mins_before = 5

    trades = []
    equity_curve = np.full(n, capital, dtype=float)
    current_equity = capital

    # Trade state
    pos = 0
    entry_price = 0.0
    stop_loss = 0.0
    trade_bar = 0
    entry_type = ""
    entry_score = 0.0
    entry_conf = 0
    entry_conviction = ""
    entry_regime = ""

    # V9.3: Staged trailing SL state (reset on each new entry)
    profit_stage = 0        # 0=initial, 1=BE, 2=lock5%, 3=lock8%, 4=trailing
    peak_premium_pct = 0.0  # highest estimated option premium % during trade

    # Session stats
    daily_losses = 0
    daily_wins = 0
    daily_be = 0
    last_date = None
    last_exit_bar = -100
    last_exit_type = 0
    last_entry_dir = 0
    last_entry_bar = -100
    consec_losses = 0

    # Pivot tracking for trendlines
    pivot_highs = []
    pivot_lows = []
    pivot_len = 14

    # FIX 18.1: Pre-compute pivot positions before the main loop.
    # Previously: O(n × pivot_len) inline comparison inside per-bar loop (~200K iloc calls).
    # Now: O(n) one-time argrelextrema pass, O(1) set lookup inside loop.
    try:
        from scipy.signal import argrelextrema
        _ph_set = set(int(x) for x in argrelextrema(d['high'].values, np.greater_equal, order=pivot_len)[0])
        _pl_set = set(int(x) for x in argrelextrema(d['low'].values, np.less_equal, order=pivot_len)[0])
        _USE_PRECOMPUTED_PIVOTS = True
    except ImportError:
        _ph_set = set()
        _pl_set = set()
        _USE_PRECOMPUTED_PIVOTS = False  # fall back to inline detection

    # SMC zone tracking
    _MAX_ZONES = 200  # FIX 18.2: hard cap prevents unbounded memory growth on multi-year runs
    zones = []  # list of dicts: {top, bot, dir, score, fresh, bar}

    # Retest level tracking
    retest_level = None
    retest_dir = 0
    retest_bar = -100

    # V9.0: Self-Learning walk-forward simulation
    bt_memory = None
    bt_learning = None
    bt_decision = None
    learning_blocks = 0
    learning_approvals = 0
    if learning_enabled and LEARNING_ENGINE_AVAILABLE:
        # In-memory only — override save/load to avoid disk I/O during backtest
        bt_memory = TradeMemory.__new__(TradeMemory)
        bt_memory.memory_file = None
        bt_memory.trades = []
        bt_memory.strategy_stats = {}
        bt_memory.condition_stats = {}
        bt_memory.time_stats = {}
        bt_memory.consecutive_tracker = {}
        bt_memory.daily_stats = {}
        bt_memory.adaptation_log = []
        bt_memory.save = lambda: None  # no-op save for backtest speed
        bt_learning = LearningEngine(bt_memory)
        bt_decision = AdaptiveDecisionEngine(bt_memory, bt_learning)

    # SMC pivot tracking for BOS
    last_smc_ph = None
    last_smc_pl = None
    last_bull_bos_bar = -100
    last_bear_bos_bar = -100

    # RSI divergence tracking
    rsi_pivot_highs = []  # (bar, rsi, price)
    rsi_pivot_lows = []
    bull_div_bar = -100
    bear_div_bar = -100

    smc_pivot_lb = 5

    start_bar = max(60, pivot_len * 2 + 1)

    # Pre-convert DataFrame to list of dicts for fast O(1) row access
    # d.iloc[i] creates a pandas Series each call (slow), dict lookup is ~100x faster
    _rows = d.to_dict('records')
    _dates = d['date'].values  # numpy array for fast date access
    # Pre-extract numpy arrays for columns used in tight inner loops
    _closes = d['close'].values
    _highs = d['high'].values
    _lows = d['low'].values
    signal_audit = {
        'trade_window_bars': 0,
        'flat_bars': 0,
        'raw_candidates': 0,
        'eligible_candidates': 0,
        'entries_taken': 0,
        'blocked': {},
        'by_type': {},
    }
    opportunity_replay = {
        'lookahead_bars': int(max(12, min(90, int(stale_bars or 45)))),
        'candidates_seen': 0,
        'profitable_skipped': 0,
        'missed_net_pnl': 0.0,
        'missed_by_reason': {},
        'missed_by_type': {},
        'top_by_day': [],
        'rows': [],
    }
    _opportunity_rows = []
    _taken_candidate_keys = set()

    def _bt_float(value, default=0.0):
        try:
            if value is None or (isinstance(value, float) and np.isnan(value)):
                return default
            return float(value)
        except Exception:
            return default

    def _entry_fill(direction, idx, signal_close, atr_value):
        fill = _bt_float(signal_close)
        if next_bar_entry and idx + 1 < n:
            fill = _bt_float(_rows[idx + 1].get('open'), fill)
        slip = max(0.0, _bt_float(atr_value) * float(entry_slippage_atr_mult or 0.0))
        return fill + slip if int(direction) == 1 else fill - slip

    def _entry_bar(idx):
        return idx + 1 if next_bar_entry and idx + 1 < n else idx

    def _entry_confirmation_ok(direction, idx):
        if not (high_precision_mode and next_bar_entry):
            return True
        entry_idx = _entry_bar(idx)
        if entry_idx == idx or entry_idx >= n:
            return True
        entry_row = _rows[entry_idx]
        if int(direction) == 1:
            return bool(entry_row.get('is_bull', False)) and _bt_float(entry_row.get('close')) >= _bt_float(entry_row.get('open'))
        return bool(entry_row.get('is_bear', False)) and _bt_float(entry_row.get('close')) <= _bt_float(entry_row.get('open'))

    def _exit_fill(raw_price, direction, exit_reason):
        price = _bt_float(raw_price)
        slip_pct = max(0.0, float(exit_slippage_pct or 0.0))
        if slip_pct <= 0:
            return price
        slip_points = price * (slip_pct / 100.0)
        if high_precision_mode:
            try:
                exit_atr = _bt_float(_rows[min(max(i, 0), n - 1)].get('atr14'), 0.0)
            except Exception:
                exit_atr = 0.0
            if exit_atr > 0:
                # exit_slippage_pct is an option-fill cost knob; applying it
                # directly to the spot proxy can add 100+ index points per exit.
                slip_points = min(slip_points, exit_atr * 0.05)
        # Apply adverse fill protection consistently: long exits receive less,
        # short exits pay more. This removes same-bar optimistic fills.
        return price - slip_points if int(direction) == 1 else price + slip_points

    def _capture_entry_context(score, conf, conviction, regime_name):
        nonlocal entry_score, entry_conf, entry_conviction, entry_regime
        entry_score = float(score or 0)
        entry_conf = int(conf or 0)
        entry_conviction = str(conviction or "")
        entry_regime = str(regime_name or "")

    def _trade_entry_summary(entry_row, direction, etype, score, conf, conviction, regime_name):
        side = "LONG" if int(direction or 0) == 1 else "SHORT"
        et = str(etype or "UNKNOWN").upper()
        notes = []
        if "TL" in et:
            notes.append("trendline break/retest trigger")
        elif "ZONE" in et:
            notes.append("demand/supply zone pullback")
        elif "VWAP" in et:
            notes.append("VWAP/anchor mean-reversion trigger")
        elif "MOM" in et:
            notes.append("momentum continuation trigger")
        elif "EMA" in et:
            notes.append("EMA21 trend bounce trigger")
        else:
            notes.append("strategy trigger")

        htf_key = "htf_gate_bull" if side == "LONG" else "htf_gate_bear"
        notes.append("HTF aligned" if bool(entry_row.get(htf_key, False)) else "HTF weak/mixed")
        if bool(entry_row.get("vol_spike", False)) or bool(entry_row.get("vol_climax", False)):
            notes.append("volume confirmed")
        else:
            notes.append("volume normal")
        if side == "LONG":
            if bool(entry_row.get("near_demand", False)):
                notes.append("near demand")
            if bool(entry_row.get("macd_accel_bull", False)):
                notes.append("bull MACD accel")
        else:
            if bool(entry_row.get("near_supply", False)):
                notes.append("near supply")
            if bool(entry_row.get("macd_accel_bear", False)):
                notes.append("bear MACD accel")
        if bool(entry_row.get("near_poc", False)):
            notes.append("near POC")
        try:
            rsi = _bt_float(entry_row.get("rsi14"), 0.0)
            adx = _bt_float(entry_row.get("adx"), 0.0)
            notes.append(f"RSI {rsi:.0f}/ADX {adx:.0f}")
        except Exception:
            pass
        ctx = conviction or regime_name or "normal"
        return f"{side} {et}: " + "; ".join(notes[:7]) + f"; score {float(score or 0):.0f}, conf {int(conf or 0)}, context {ctx}."

    def _trade_exit_summary(exit_reason, result, bars, pnl_r, mfe_r, mae_r):
        reason = str(exit_reason or "EXIT").upper()
        if "STILL_OPEN" in reason:
            action = "left open at final data bar"
        elif "TRAIL" in reason or "LOCK" in reason:
            action = "protected by trailing/lock exit"
        elif "REVERSAL" in reason or "FLIP" in reason:
            action = "closed because opposite/reversal pressure appeared"
        elif "TIME" in reason or "THETA" in reason:
            action = "closed because trade became stale"
        elif "SESS" in reason or "EOD" in reason:
            action = "closed by session/EOD rule"
        elif "SL" in reason or "STOP" in reason:
            action = "closed by stop-loss"
        elif "TARGET" in reason or "TP" in reason:
            action = "closed by profit target"
        else:
            action = "closed by strategy exit"
        return (
            f"{reason}: {action}; held {int(bars or 0)} bars; "
            f"final {float(pnl_r or 0):+.2f}R; MFE {float(mfe_r or 0):.2f}R; MAE {float(mae_r or 0):.2f}R."
        )

    def _trade_failure_summary(result, exit_reason, pnl_r, mfe_r, mae_r, bars, entry_row, exit_row, direction, etype):
        reason = str(exit_reason or "").upper()
        result = str(result or "").upper()
        pnl_r = float(pnl_r or 0.0)
        mfe_r = float(mfe_r or 0.0)
        mae_r = float(mae_r or 0.0)
        if result == "WIN":
            if mfe_r >= 2.0:
                return "Worked: strong follow-through after entry; keep this setup for the current regime."
            return "Worked: trade reached positive exit before risk expanded; keep but monitor target efficiency."
        if result == "OPEN":
            return "Unfinished: position was still open at the end of the tested data, so no final failure is confirmed."
        if result == "BE":
            return "Flat: entry produced limited edge and exited near breakeven; useful for reducing loss, but not a strong signal."
        if "TIME" in reason or "THETA" in reason:
            return "Failed: signal did not move fast enough after entry; theta/time risk became larger than the edge."
        if "REVERSAL" in reason or "FLIP" in reason:
            return "Failed: opposite pressure arrived before target; entry should require stronger continuation or earlier reversal exit."
        if "SESS" in reason or "EOD" in reason:
            return "Failed: entry came too close to session close to allow the full trade plan to develop."
        if "SL" in reason or "STOP" in reason:
            if mfe_r < 0.35:
                return "Failed: almost no favorable excursion after entry; the setup was likely noise or entered too early."
            if mfe_r >= 1.0 and pnl_r < 0:
                return "Failed: trade gave enough profit to protect, then reversed; stage-1 lock/trailing needs to trigger sooner."
            if mae_r >= 1.0:
                return "Failed: adverse excursion reached full risk quickly; stop placement or entry timing was too fragile."
            return "Failed: stop was hit before the setup proved itself; require one extra confirmation for this entry family."
        return "Failed: exit ended negative without a specific diagnostic label; review candle context and broker cost assumptions."

    def _trade_future_fix(result, exit_reason, pnl_r, mfe_r, mae_r, bars, etype):
        reason = str(exit_reason or "").upper()
        result = str(result or "").upper()
        et = str(etype or "UNKNOWN").upper()
        pnl_r = float(pnl_r or 0.0)
        mfe_r = float(mfe_r or 0.0)
        mae_r = float(mae_r or 0.0)
        if result == "WIN":
            return f"Keep: add this {et} pattern to regime statistics and prefer it when the same context repeats."
        if result == "OPEN":
            return "Review: rerun with more data or force EOD close to measure the true outcome."
        if "TIME" in reason or "THETA" in reason:
            return "Improve: require stronger first 2-3 candle momentum, or reduce holding timer for this setup."
        if "REVERSAL" in reason or "FLIP" in reason:
            return "Improve: add early opposite-signal guard and cut when reversal score beats entry score."
        if "SESS" in reason or "EOD" in reason:
            return "Improve: block fresh entries nearer the cutoff unless score is high and MFE target is small."
        if mfe_r >= 1.0 and pnl_r <= 0:
            return "Improve: move stop to breakeven after +1R or after first premium target is touched."
        if mae_r >= 1.0 and mfe_r < 0.35:
            return "Improve: demand cleaner HTF alignment plus volume confirmation before entering this setup."
        return "Improve: compare this setup against missed-profit replay and raise only the weakest failing gate."

    def _trade_grade(result, pnl_r, mfe_r, mae_r):
        result = str(result or "").upper()
        pnl_r = float(pnl_r or 0.0)
        mfe_r = float(mfe_r or 0.0)
        mae_r = float(mae_r or 0.0)
        if result == "WIN" and pnl_r >= 1.0:
            return "A"
        if result == "WIN":
            return "B"
        if result == "BE" or (mfe_r >= 1.0 and pnl_r <= 0):
            return "C"
        if result == "OPEN":
            return "OPEN"
        if mae_r >= 1.0 and mfe_r < 0.35:
            return "D"
        return "C"

    def _audit_inc(bucket, key, amount=1):
        bucket[key] = int(bucket.get(key, 0)) + int(amount)

    def _candidate_block_reason(global_ok, score_ok, bias_ok, conviction_ok,
                                conf_ok, combo_ok, confirm_ok):
        if not global_ok:
            return 'risk_or_session_gate'
        if not score_ok:
            return 'score_below_floor'
        if not bias_ok:
            return 'bias_lock'
        if not conviction_ok:
            return 'conviction_precision'
        if not conf_ok:
            return 'confirmation_below_floor'
        if not combo_ok:
            return 'apex_precision_or_regime'
        if not confirm_ok:
            return 'next_bar_confirmation'
        return 'would_pass_current_gates'

    def _candidate_key(entry_idx, etype, direction):
        return (int(entry_idx), str(etype or 'UNKNOWN').upper(), int(direction or 0))

    def _audit_candidate(etype, active, score_ok, bias_ok, conviction_ok, conf_ok,
                         combo_ok, confirm_ok, global_ok=True):
        if not active:
            return
        signal_audit['raw_candidates'] += 1
        _audit_inc(signal_audit['by_type'], str(etype or 'UNKNOWN').upper())
        reason = _candidate_block_reason(
            global_ok, score_ok, bias_ok, conviction_ok, conf_ok, combo_ok, confirm_ok
        )
        if reason == 'would_pass_current_gates':
            signal_audit['eligible_candidates'] += 1
        else:
            _audit_inc(signal_audit['blocked'], reason)

    def _candidate_stop_price(direction, etype, cand_row, atr_value, effective_sl_mult, min_sl_dist):
        close_px = _bt_float(cand_row.get('close'))
        atr_px = max(_bt_float(atr_value), 0.01)
        min_dist_px = max(_bt_float(min_sl_dist), atr_px * 0.25, 0.01)
        etype_norm = str(etype or '').upper()
        if int(direction) == 1:
            if etype_norm == 'VWAP REVERT':
                raw_sl = min(
                    _bt_float(cand_row.get('low')) - atr_px * 0.2,
                    close_px - atr_px * _bt_float(effective_sl_mult, 1.0) * 0.75 * profile_atr_mult,
                )
            elif etype_norm == 'MOM ENTRY':
                raw_sl = max(
                    _bt_float(cand_row.get('swing_low10'), close_px - atr_px),
                    close_px - atr_px * _bt_float(effective_sl_mult, 1.0) * profile_atr_mult,
                )
            else:
                raw_sl = close_px - atr_px * _bt_float(effective_sl_mult, 1.0) * profile_atr_mult
            if raw_sl >= close_px or abs(close_px - raw_sl) < min_dist_px:
                raw_sl = close_px - min_dist_px
            return raw_sl

        if etype_norm == 'VWAP REVERT':
            raw_sl = max(
                _bt_float(cand_row.get('high')) + atr_px * 0.2,
                close_px + atr_px * _bt_float(effective_sl_mult, 1.0) * 0.75 * profile_atr_mult,
            )
        elif etype_norm == 'MOM ENTRY':
            raw_sl = min(
                _bt_float(cand_row.get('swing_high10'), close_px + atr_px),
                close_px + atr_px * _bt_float(effective_sl_mult, 1.0) * profile_atr_mult,
            )
        else:
            raw_sl = close_px + atr_px * _bt_float(effective_sl_mult, 1.0) * profile_atr_mult
        if raw_sl <= close_px or abs(raw_sl - close_px) < min_dist_px:
            raw_sl = close_px + min_dist_px
        return raw_sl

    def _replay_candidate_opportunity(direction, etype, idx, active, score_ok, bias_ok,
                                      conviction_ok, conf_ok, combo_ok, confirm_ok,
                                      score, conf, conviction, regime_name, cand_row,
                                      atr_value, effective_sl_mult, min_sl_dist,
                                      global_ok=True):
        if not active:
            return
        opportunity_replay['candidates_seen'] += 1
        reason = _candidate_block_reason(
            global_ok, score_ok, bias_ok, conviction_ok, conf_ok, combo_ok, confirm_ok
        )
        try:
            entry_idx = _entry_bar(idx)
            if entry_idx >= n - 1:
                return
            entry_px = _entry_fill(direction, idx, cand_row.get('close'), atr_value)
            stop_px = _candidate_stop_price(direction, etype, cand_row, atr_value, effective_sl_mult, min_sl_dist)
            risk_points = abs(entry_px - stop_px)
            if risk_points <= 0:
                return

            target1 = entry_px + risk_points if int(direction) == 1 else entry_px - risk_points
            target2 = entry_px + risk_points * 2 if int(direction) == 1 else entry_px - risk_points * 2
            start_day = pd.Timestamp(_dates[entry_idx]).date()
            max_end = min(n - 1, entry_idx + int(opportunity_replay['lookahead_bars']))
            exit_idx = entry_idx
            exit_px = _bt_float(_rows[entry_idx].get('close'), entry_px)
            exit_reason = 'REPLAY_CLOSE'
            max_favorable = 0.0
            max_adverse = 0.0

            for j in range(entry_idx + 1, max_end + 1):
                try:
                    if pd.Timestamp(_dates[j]).date() != start_day:
                        break
                except Exception:
                    pass
                jr = _rows[j]
                hi = _bt_float(jr.get('high'), entry_px)
                lo = _bt_float(jr.get('low'), entry_px)
                close_j = _bt_float(jr.get('close'), entry_px)
                exit_idx = j
                exit_px = close_j
                if int(direction) == 1:
                    max_favorable = max(max_favorable, hi - entry_px)
                    max_adverse = max(max_adverse, entry_px - lo)
                    stop_hit = lo <= stop_px
                    t2_hit = hi >= target2
                    t1_hit = hi >= target1
                    # Conservative same-candle ordering: stop first when both
                    # target and stop are touched inside one OHLC bar.
                    if stop_hit:
                        exit_px = stop_px
                        exit_reason = 'REPLAY_STOP'
                        break
                    if t2_hit:
                        exit_px = target2
                        exit_reason = 'REPLAY_T2'
                        break
                    if t1_hit:
                        exit_px = target1
                        exit_reason = 'REPLAY_T1'
                        break
                else:
                    max_favorable = max(max_favorable, entry_px - lo)
                    max_adverse = max(max_adverse, hi - entry_px)
                    stop_hit = hi >= stop_px
                    t2_hit = lo <= target2
                    t1_hit = lo <= target1
                    if stop_hit:
                        exit_px = stop_px
                        exit_reason = 'REPLAY_STOP'
                        break
                    if t2_hit:
                        exit_px = target2
                        exit_reason = 'REPLAY_T2'
                        break
                    if t1_hit:
                        exit_px = target1
                        exit_reason = 'REPLAY_T1'
                        break

            pnl_points = (exit_px - entry_px) if int(direction) == 1 else (entry_px - exit_px)
            pnl_r = pnl_points / risk_points
            risk_budget = float(capital or 0) * float(risk_pct or 0) / 100.0
            gross_pnl = risk_budget * pnl_r
            bars_held = max(1, int(exit_idx - entry_idx))
            realism_cost = 0.0
            if realistic_mode:
                num_lots = max(1, TRADE_LOT_SIZE // 75)
                capital_scale = min(1.0, float(capital or 0) / 100000.0)
                realism_cost = (
                    OPTION_COST_PER_LOT * num_lots * capital_scale
                    + THETA_COST_PER_LOT_PER_BAR * num_lots * bars_held * capital_scale
                )
                realism_cost = min(realism_cost, risk_budget * 0.8)
            net_pnl = gross_pnl - realism_cost
            if net_pnl <= 0:
                return

            max_premium_pct = (max_favorable / max(entry_px, 0.01) * 100.0) * DELTA_MULT
            _opportunity_rows.append({
                '_key': _candidate_key(entry_idx, etype, direction),
                'entry_time': _dates[entry_idx],
                'exit_time': _dates[exit_idx],
                'type': str(etype or 'UNKNOWN').upper(),
                'dir': 'LONG' if int(direction) == 1 else 'SHORT',
                'entry': round(float(entry_px), 2),
                'exit': round(float(exit_px), 2),
                'stop': round(float(stop_px), 2),
                'target1': round(float(target1), 2),
                'target2': round(float(target2), 2),
                'net_pnl': round(float(net_pnl), 2),
                'gross_pnl': round(float(gross_pnl), 2),
                'realism_cost': round(float(realism_cost), 2),
                'pnl_r': round(float(pnl_r), 2),
                'mfe_r': round(float(max_favorable / risk_points), 2),
                'mae_r': round(float(max_adverse / risk_points), 2),
                'max_premium_pct': round(float(max_premium_pct), 2),
                'bars': bars_held,
                'exit_reason': exit_reason,
                'skip_reason': reason,
                'score': int(score or 0),
                'conf': int(conf or 0),
                'conviction': str(conviction or ''),
                'regime': str(regime_name or ''),
            })
        except Exception:
            return

    def _audit_and_replay_candidate(direction, etype, active, score_ok, bias_ok,
                                    conviction_ok, conf_ok, combo_ok, confirm_ok,
                                    score, conf, conviction, regime_name, idx, cand_row,
                                    atr_value, effective_sl_mult, min_sl_dist,
                                    global_ok=True):
        _audit_candidate(etype, active, score_ok, bias_ok, conviction_ok,
                         conf_ok, combo_ok, confirm_ok, global_ok=global_ok)
        _replay_candidate_opportunity(direction, etype, idx, active, score_ok, bias_ok,
                                      conviction_ok, conf_ok, combo_ok, confirm_ok,
                                      score, conf, conviction, regime_name, cand_row,
                                      atr_value, effective_sl_mult, min_sl_dist,
                                      global_ok=global_ok)

    # Pre-compute IV proxy for all bars (eliminates O(n²) inner loop)
    _iv_proxy_arr, _iv_pct_arr = calc_iv_proxy_precompute(d)

    for i in range(start_bar, n):
        row = _rows[i]
        date = _dates[i]
        trade_window_open = True
        if _trade_start_ts is not None:
            try:
                trade_window_open = pd.Timestamp(date) >= _trade_start_ts
            except Exception:
                trade_window_open = True
        if trade_window_open:
            signal_audit['trade_window_bars'] += 1

        # Daily reset
        if last_date is not None:
            try:
                _cur_day = pd.Timestamp(date).date()
                _last_day = pd.Timestamp(last_date).date()
                if _cur_day != _last_day:
                    daily_losses = 0
                    daily_wins = 0
                    daily_be = 0
                    # APEX loss-streak throttle is a one-day cooldown, not a
                    # permanent lockout for the rest of a multi-month backtest.
                    consec_losses = 0
                    last_exit_type = 0
            except Exception:
                pass
        last_date = date

        if np.isnan(row['atr14']) or np.isnan(row['close']):
            equity_curve[i] = current_equity
            continue

        atr = row['atr14']
        ist_time = row['ist_time']
        row['day_of_week']

        # Session filter
        in_morning = morn_start <= ist_time <= morn_end
        in_afternoon = aft_start <= ist_time <= aft_end
        in_chop = chop_start <= ist_time <= chop_end
        session_allowed = (in_morning or in_afternoon) and not in_chop
        bool(row['is_dead_day'])
        bool(row['is_trend_day'])

        # Session auto-close check
        session_end_mins = (session_end_time // 100) * 60 + (session_end_time % 100)
        current_mins = int(ist_time // 100) * 60 + int(ist_time % 100)
        near_session_end = (session_end_mins - current_mins) <= close_mins_before and (session_end_mins - current_mins) >= 0

        # Vol adaptive TP
        float(row['vol_adapt'])

        # =====================
        # PIVOT DETECTION
        # =====================
        if _USE_PRECOMPUTED_PIVOTS:
            # FIX 18.1: O(1) set lookup instead of O(pivot_len) inner comparison loop
            if i >= pivot_len * 2:
                mid = i - pivot_len
                if mid in _ph_set:
                    pivot_highs.append((mid, d['high'].iloc[mid]))
                    pivot_highs = pivot_highs[-10:]
                if mid in _pl_set:
                    pivot_lows.append((mid, d['low'].iloc[mid]))
                    pivot_lows = pivot_lows[-10:]
        else:
            # Fallback: original O(n × pivot_len) inline detection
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

        # SMC pivot detection (lookback 5)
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

        # RSI divergence pivot tracking
        if i >= 12:
            mid_r = i - 5
            if mid_r > 5:
                rsi_vals = d['rsi14'].iloc[mid_r-5:mid_r+6]
                d['high'].iloc[mid_r-5:mid_r+6]
                d['low'].iloc[mid_r-5:mid_r+6]
                if not rsi_vals.isna().any():
                    if d['rsi14'].iloc[mid_r] == rsi_vals.max():
                        rsi_pivot_highs.append((mid_r, d['rsi14'].iloc[mid_r], d['high'].iloc[mid_r]))
                        rsi_pivot_highs = rsi_pivot_highs[-5:]
                    if d['rsi14'].iloc[mid_r] == rsi_vals.min():
                        rsi_pivot_lows.append((mid_r, d['rsi14'].iloc[mid_r], d['low'].iloc[mid_r]))
                        rsi_pivot_lows = rsi_pivot_lows[-5:]

        # RSI divergence check
        if len(rsi_pivot_highs) >= 2:
            prev_h = rsi_pivot_highs[-2]
            curr_h = rsi_pivot_highs[-1]
            if curr_h[2] > prev_h[2] and curr_h[1] < prev_h[1]:  # price higher, RSI lower
                bear_div_bar = i
        if len(rsi_pivot_lows) >= 2:
            prev_l = rsi_pivot_lows[-2]
            curr_l = rsi_pivot_lows[-1]
            if curr_l[2] < prev_l[2] and curr_l[1] > prev_l[1]:  # price lower, RSI higher
                bull_div_bar = i

        recent_bull_div = (i - bull_div_bar) <= 10 and bull_div_bar > 0
        recent_bear_div = (i - bear_div_bar) <= 10 and bear_div_bar > 0

        # =====================
        # BOS DETECTION
        # =====================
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

        # IDM detection
        if i >= 2:
            idm_low5 = d['low'].iloc[max(0,i-5):i].min()
            idm_high5 = d['high'].iloc[max(0,i-5):i].max()
            idm_bullish = (row['low'] <= idm_low5) and row['is_bull']
            idm_bearish = (row['high'] >= idm_high5) and row['is_bear']
        else:
            idm_bullish = False
            idm_bearish = False

        # =====================
        # SMC ZONE CREATION
        # =====================
        def zone_score(bos, vol_sp, fresh, htf_align, pd_ok):
            s = 0
            s += 25 if bos else 0
            s += 20 if vol_sp else 0
            s += 20 if fresh else 0
            s += 20 if htf_align else 0
            s += 15 if pd_ok else 0
            return s

        htf_bull_for_zone = row['htf_ema_bull']
        htf_bear_for_zone = row['htf_ema_bear']

        if bull_bos and i >= 1:
            ob_top = d['open'].iloc[i-1] if d['close'].iloc[i-1] < d['open'].iloc[i-1] else d['high'].iloc[i-1]
            ob_bot = d['close'].iloc[i-1] if d['close'].iloc[i-1] < d['open'].iloc[i-1] else d['low'].iloc[i-1]
            sc = zone_score(True, bool(row['vol_spike']), True, htf_bull_for_zone, bool(row['in_discount']))
            if sc >= 50:
                zones.append({'top': ob_top, 'bot': ob_bot, 'dir': 1, 'score': sc, 'fresh': True, 'bar': i})

        if bear_bos and i >= 1:
            ob_top = d['close'].iloc[i-1] if d['close'].iloc[i-1] > d['open'].iloc[i-1] else d['high'].iloc[i-1]
            ob_bot = d['open'].iloc[i-1] if d['close'].iloc[i-1] > d['open'].iloc[i-1] else d['low'].iloc[i-1]
            sc = zone_score(True, bool(row['vol_spike']), True, htf_bear_for_zone, bool(row['in_premium']))
            if sc >= 50:
                zones.append({'top': ob_top, 'bot': ob_bot, 'dir': -1, 'score': sc, 'fresh': True, 'bar': i})

        # FVG zones
        if bool(row['fvg_bull']) and i >= 2:
            sc = zone_score(recent_bos, bool(row['vol_spike']), True, htf_bull_for_zone, bool(row['in_discount']))
            if sc >= 50:
                zones.append({'top': row['low'], 'bot': d['high'].iloc[i-2], 'dir': 1, 'score': sc, 'fresh': True, 'bar': i})

        if bool(row['fvg_bear']) and i >= 2:
            sc = zone_score(recent_bos, bool(row['vol_spike']), True, htf_bear_for_zone, bool(row['in_premium']))
            if sc >= 50:
                zones.append({'top': d['low'].iloc[i-2], 'bot': row['high'], 'dir': -1, 'score': sc, 'fresh': True, 'bar': i})

        # =====================
        # ZONE CLEANUP & NEAREST
        # =====================
        near_demand = False
        near_supply = False
        nearest_demand_top = None
        nearest_demand_bot = None
        nearest_supply_top = None
        nearest_supply_bot = None
        best_demand_dist = 1e18
        best_supply_dist = 1e18

        alive_zones = []
        for z in zones:
            mitigated = (z['dir'] == 1 and row['close'] < z['bot']) or (z['dir'] == -1 and row['close'] > z['top'])
            stale = (i - z['bar']) > 100
            if mitigated or stale:
                continue
            alive_zones.append(z)

            # Track touch (mark not fresh)
            if z['dir'] == 1 and row['low'] <= z['top'] and row['close'] > z['bot']:
                z['fresh'] = False
            if z['dir'] == -1 and row['high'] >= z['bot'] and row['close'] < z['top']:
                z['fresh'] = False

            # Nearest demand (below price)
            if z['dir'] == 1 and z['top'] <= row['close'] and z['score'] >= 50:
                dist = row['close'] - z['top']
                if dist < best_demand_dist:
                    best_demand_dist = dist
                    nearest_demand_top = z['top']
                    nearest_demand_bot = z['bot']

            # Nearest supply (above price)
            if z['dir'] == -1 and z['bot'] >= row['close'] and z['score'] >= 50:
                dist = z['bot'] - row['close']
                if dist < best_supply_dist:
                    best_supply_dist = dist
                    nearest_supply_top = z['top']
                    nearest_supply_bot = z['bot']

        zones = alive_zones
        # FIX 18.2: Cap zone list to prevent memory growth on multi-year backtests
        if len(zones) > _MAX_ZONES:
            zones = zones[-_MAX_ZONES:]

        if nearest_demand_top is not None:
            near_demand = (row['close'] - nearest_demand_top) < atr * 1.5 and row['close'] >= nearest_demand_bot
        if nearest_supply_bot is not None:
            near_supply = (nearest_supply_bot - row['close']) < atr * 1.5 and row['close'] <= nearest_supply_top

        # =====================
        # TRENDLINES & TL BREAK
        # =====================
        upper_tl = None
        lower_tl = None
        if len(pivot_highs) >= 2:
            b1, v1 = pivot_highs[-1]
            b2, v2 = pivot_highs[-2]
            if b1 != b2:
                upper_tl = v1 + (v1 - v2) / (b1 - b2) * (i - b1)
        if len(pivot_lows) >= 2:
            b1, v1 = pivot_lows[-1]
            b2, v2 = pivot_lows[-2]
            if b1 != b2:
                lower_tl = v1 + (v1 - v2) / (b1 - b2) * (i - b1)

        bull_tl_break = False
        bear_tl_break = False
        if upper_tl is not None and len(pivot_highs) >= 2:
            b1, v1 = pivot_highs[-1]
            b2, v2 = pivot_highs[-2]
            if b1 != b2:
                prev_tl = v1 + (v1 - v2) / (b1 - b2) * (i - 1 - b1)
                bull_tl_break = row['close'] > upper_tl and d['close'].iloc[i-1] <= prev_tl
        if lower_tl is not None and len(pivot_lows) >= 2:
            b1, v1 = pivot_lows[-1]
            b2, v2 = pivot_lows[-2]
            if b1 != b2:
                prev_tl = v1 + (v1 - v2) / (b1 - b2) * (i - 1 - b1)
                bear_tl_break = row['close'] < lower_tl and d['close'].iloc[i-1] >= prev_tl

        # =====================
        # CONFIRMATION SCORE (ISM TWB)
        # =====================
        conf_bull_pts = 0.0
        if row['rsi14'] > 50 and row['rsi14'] < 75:
            conf_bull_pts += 20
        if row['macd_hist'] > 0:
            conf_bull_pts += 20
        if row['close'] > row['ema21']:
            conf_bull_pts += 20
        if row['vol_spike']:
            conf_bull_pts += 20
        if row['body_ratio'] > 0.6:
            conf_bull_pts += 20

        conf_bear_pts = 0.0
        if row['rsi14'] < 50 and row['rsi14'] > 25:
            conf_bear_pts += 20
        if row['macd_hist'] < 0:
            conf_bear_pts += 20
        if row['close'] < row['ema21']:
            conf_bear_pts += 20
        if row['vol_spike']:
            conf_bear_pts += 20
        if row['body_ratio'] > 0.6:
            conf_bear_pts += 20

        # =====================
        # SCORE ENGINE (17 components + penalties)
        # =====================
        cs_bull = 0.0
        cs_bull += conf_bull_pts / 100.0 * 17.0                                   # ISM TWB (17)
        cs_bull += 13.0 if bull_tl_break else 0.0                                  # TL break (13)
        cs_bull += (13.0 if row['htf_ema_bull'] else (8.0 if row['htf_price_bull'] else 0.0))  # HTF (13/8)
        cs_bull += 10.0 if row['mom_override_bull'] else 0.0                       # Momentum (10)
        cs_bull += 7.0 if row['trama_bull'] else 0.0                               # TRAMA (7)
        cs_bull += 7.0 if near_demand else 0.0                                     # Near zone (7)
        vwap_val = row.get('vwap', row['close'])
        cs_bull += 5.0 if row['close'] < vwap_val else 0.0                         # VWAP (5)
        cs_bull += 5.0 if row['vol_spike'] and row['is_bull'] else 0.0             # Volume (5)
        cs_bull += float(row['candle_q_bull']) / 3.0 * 5.0                         # Candle quality (5)
        cs_bull += 3.0 if row['di_plus'] > row['di_minus'] else 0.0                # DI (3)
        cs_bull += 3.0 if row['in_discount'] else 0.0                              # P/D (3)
        cs_bull += 3.0 if session_allowed and in_morning else 0.0                   # Session (3)
        cs_bull += 2.0 if idm_bullish and near_demand else 0.0                     # IDM (2)
        cs_bull += 4.0 if row['macd_accel_bull'] else 0.0                          # MACD accel (4)
        cs_bull += 4.0 if row['htf_rsi_bull_ok'] else 0.0                          # HTF RSI (4)
        cs_bull += 3.0 if row['strong_trend'] and row['di_plus'] > row['di_minus'] else 0.0  # ADX/DI (3)
        cs_bull += 3.0 if recent_bull_div else 0.0                                 # Divergence (3)
        cs_bull -= 8.0 if recent_bear_div else 0.0                                 # Counter-div (-8)
        cs_bull -= 5.0 if row['st_bear'] else 0.0                                  # Counter-ST (-5)
        score_bull = max(0, min(100, round(cs_bull)))

        cs_bear = 0.0
        cs_bear += conf_bear_pts / 100.0 * 17.0
        cs_bear += 13.0 if bear_tl_break else 0.0
        cs_bear += (13.0 if row['htf_ema_bear'] else (8.0 if row['htf_price_bear'] else 0.0))
        cs_bear += 10.0 if row['mom_override_bear'] else 0.0
        cs_bear += 7.0 if row['trama_bear'] else 0.0
        cs_bear += 7.0 if near_supply else 0.0
        cs_bear += 5.0 if row['close'] > vwap_val else 0.0
        cs_bear += 5.0 if row['vol_spike'] and row['is_bear'] else 0.0
        cs_bear += float(row['candle_q_bear']) / 3.0 * 5.0
        cs_bear += 3.0 if row['di_minus'] > row['di_plus'] else 0.0
        cs_bear += 3.0 if row['in_premium'] else 0.0
        cs_bear += 3.0 if session_allowed and in_morning else 0.0
        cs_bear += 2.0 if idm_bearish and near_supply else 0.0
        cs_bear += 4.0 if row['macd_accel_bear'] else 0.0
        cs_bear += 4.0 if row['htf_rsi_bear_ok'] else 0.0
        cs_bear += 3.0 if row['strong_trend'] and row['di_minus'] > row['di_plus'] else 0.0
        cs_bear += 3.0 if recent_bear_div else 0.0
        cs_bear -= 8.0 if recent_bull_div else 0.0
        cs_bear -= 5.0 if row['st_bull'] else 0.0
        score_bear = max(0, min(100, round(cs_bear)))

        # =====================
        # CONFLUENCE COUNTER
        # =====================
        bull_conf = sum([
            1 if row['htf_gate_bull'] else 0,
            1 if row['trama_bull'] else 0,
            1 if row['close'] < vwap_val else 0,
            1 if near_demand else 0,
            1 if row['st_bull'] else 0,
            1 if row['di_plus'] > row['di_minus'] else 0,
            1 if recent_bull_div else 0,
            1 if row['macd_accel_bull'] else 0,
            1 if row['in_discount'] else 0,
            2 if row['mom_override_bull'] else 0,
        ])
        bear_conf = sum([
            1 if row['htf_gate_bear'] else 0,
            1 if row['trama_bear'] else 0,
            1 if row['close'] > vwap_val else 0,
            1 if near_supply else 0,
            1 if row['st_bear'] else 0,
            1 if row['di_minus'] > row['di_plus'] else 0,
            1 if recent_bear_div else 0,
            1 if row['macd_accel_bear'] else 0,
            1 if row['in_premium'] else 0,
            2 if row['mom_override_bear'] else 0,
        ])

        # =====================
        # ENHANCED OI PROXY — volume-momentum-range based (mirrors live trader OI analysis)
        # =====================
        oi_dir_score = 0
        score_bull_oi_adj = 0
        score_bear_oi_adj = 0

        if oi_enabled and i >= 20:
            vol_avg_oi = d['volume'].iloc[i-20:i].mean()
            vol_now_oi = row['volume']
            vol_ratio_oi = vol_now_oi / max(vol_avg_oi, 1)

            # Directional OI score (-5 to +5, mirroring live trader)
            # Volume direction
            if vol_ratio_oi > 1.5 and row['close'] > row['open']:
                oi_dir_score += min(2, int(vol_ratio_oi - 1))
            elif vol_ratio_oi > 1.5 and row['close'] < row['open']:
                oi_dir_score -= min(2, int(vol_ratio_oi - 1))
            # Price vs VWAP as PCR proxy
            vwap_oi = row.get('vwap', row['close'])
            if isinstance(vwap_oi, (int, float)) and not np.isnan(vwap_oi):
                if row['close'] > vwap_oi:
                    oi_dir_score += 1  # buying pressure
                elif row['close'] < vwap_oi:
                    oi_dir_score -= 1  # selling pressure
            # Momentum alignment
            if row['macd_hist'] > 0 and row['di_plus'] > row['di_minus']:
                oi_dir_score += 1
            elif row['macd_hist'] < 0 and row['di_minus'] > row['di_plus']:
                oi_dir_score -= 1
            # Clamp to [-5, +5]
            oi_dir_score = max(-5, min(5, oi_dir_score))

            # Range position as wall proxy
            high_20_oi = d['high'].iloc[max(0,i-20):i].max()
            low_20_oi = d['low'].iloc[max(0,i-20):i].min()
            range_span = max(high_20_oi - low_20_oi, 0.001)
            (row['close'] - low_20_oi) / range_span

            # Apply directional OI score to confluence (matches live trader)
            if oi_dir_score >= 2:
                bull_conf += min(2, oi_dir_score // 2)
                score_bull_oi_adj = min(10, oi_dir_score * 2)
            elif oi_dir_score <= -2:
                bear_conf += min(2, abs(oi_dir_score) // 2)
                score_bear_oi_adj = min(10, abs(oi_dir_score) * 2)

        # Apply OI adjustments to scores (post-OI computation)
        score_bull = max(0, min(100, score_bull + score_bull_oi_adj))
        score_bear = max(0, min(100, score_bear + score_bear_oi_adj))

        # =====================
        # REGIME DETECTION & IV PROXY
        # =====================
        if regime_enabled:
            regime_info = detect_market_regime_bt(d, i, row=row)
            regime = regime_info['regime']
            regime_conf = regime_info['confidence']
            regime_overrides = regime_info.get('recommended_params', {})
        else:
            regime = 'NORMAL'
            regime_conf = 0.0
            regime_overrides = {}

        # Regime-adaptive parameter overrides (only when confidence > 0.4)
        if regime_conf > 0.4:
            # Regime can widen SL but never tighten below user-specified minimum
            effective_sl_mult = max(sl_atr_mult, regime_overrides.get('sl_atr_mult', sl_atr_mult))
            # Regime can raise min_confluence but never lower below user-specified minimum
            effective_min_conf = max(min_confluence, regime_overrides.get('min_confluence', min_confluence))
        else:
            effective_sl_mult = sl_atr_mult
            effective_min_conf = min_confluence

        # IV proxy for entry filtering
        _iv_proxy, iv_pct = float(_iv_proxy_arr[i]), float(_iv_pct_arr[i])

        # Block entries when IV is extremely high in RANGING/PRE_EXPIRY
        iv_block = False
        if iv_pct > 90 and regime in ('RANGING', 'PRE_EXPIRY'):
            iv_block = True

        # Reduce score for very high IV (premium is expensive)
        if iv_pct > 75:
            score_bull = max(0, score_bull - 3)
            score_bear = max(0, score_bear - 3)

        # =====================
        # V7.2: TRAMA ALIGNMENT FILTER — block trades opposing TRAMA direction
        # Data: misaligned = 36.5% WR vs aligned = 50.7% WR
        # =====================
        trama_filter and row['trama_bear']  # TRAMA bearish blocks LONG
        trama_filter and row['trama_bull']  # TRAMA bullish blocks SHORT

        # V7.2: RSI EXTREME GUARD — block counter-trend entries at RSI extremes
        rsi_val = row['rsi14'] if not np.isnan(row['rsi14']) else 50
        rsi_block_bull = rsi_guard and rsi_val > 75  # Overbought — don't go LONG
        rsi_block_bear = rsi_guard and rsi_val < 25  # Oversold — don't go SHORT

        # Bias lock (prevent whipsaw) must be computed before signal predicates
        # reference it. Keeping this here also makes candidate audit deterministic.
        bias_lock_active = last_entry_bar > 0 and (i - last_entry_bar) <= bias_lock_bars
        bias_block_bull = bias_lock_active and last_entry_dir == -1 and score_bull < 70
        bias_block_bear = bias_lock_active and last_entry_dir == 1 and score_bear < 70

        # =====================
        # ENTRY SIGNALS
        # =====================
        # 1. TL Break — V9.4: Simplified (removed micro-momentum, TRAMA already off, lowered conf_pts)
        use_up = (bull_tl_break and session_allowed and not row['extreme_vol']
                  and conf_bull_pts >= 20 and row['htf_gate_bull']
                  and not rsi_block_bull and not bias_block_bull)
        use_dn = (bear_tl_break and session_allowed and not row['extreme_vol']
                  and conf_bear_pts >= 20 and row['htf_gate_bear']
                  and not rsi_block_bear and not bias_block_bear)

        # Save retest level on TL break
        if use_up and upper_tl is not None:
            retest_level = upper_tl
            retest_dir = 1
            retest_bar = i
        if use_dn and lower_tl is not None:
            retest_level = lower_tl
            retest_dir = -1
            retest_bar = i

        # 2. Zone Pull — V9.4: Score 50 minimum (data: score≥50 = 55% WR)
        zone_min_conf = max(effective_min_conf - 1, 2)
        zone_min_score = 50  # V9.4: data-proven profitable threshold
        zone_buy = (near_demand and row['bull_candle_ok'] and session_allowed
                    and score_bull >= zone_min_score and row['htf_gate_bull']
                    and bull_conf >= zone_min_conf
                    and not rsi_block_bull and not bias_block_bull)
        zone_sell = (near_supply and row['bear_candle_ok'] and session_allowed
                     and score_bear >= zone_min_score and row['htf_gate_bear']
                     and bear_conf >= zone_min_conf
                     and not rsi_block_bear and not bias_block_bear)

        # 3. Retest
        ret_up = False
        ret_dn = False
        if retest_level is not None and (i - retest_bar) <= 20:
            if retest_dir == 1:
                ret_up = (row['low'] <= retest_level + atr * 0.3 and row['close'] > retest_level and
                          row['is_bull'] and row['htf_gate_bull'])
            elif retest_dir == -1:
                ret_dn = (row['high'] >= retest_level - atr * 0.3 and row['close'] < retest_level and
                          row['is_bear'] and row['htf_gate_bear'])
        elif retest_level is not None and (i - retest_bar) > 20:
            retest_level = None
            retest_dir = 0

        if ret_up:
            retest_level = None
            retest_dir = 0
        if ret_dn:
            retest_level = None
            retest_dir = 0

        # 4. Momentum Entry — V9.4: Score 45 (mom entries need strong conviction)
        mom_buy = (row['mom_override_bull'] and row['bull_candle_ok'] and session_allowed and
                   score_bull >= 45 and bull_conf >= effective_min_conf + 1
                   and not row['bull_exhaustion'] and not row['mom_override_bear']
                   and not rsi_block_bull)
        mom_sell = (row['mom_override_bear'] and row['bear_candle_ok'] and session_allowed and
                    score_bear >= 45 and bear_conf >= effective_min_conf + 1
                    and not row['bear_exhaustion'] and not row['mom_override_bull']
                    and not rsi_block_bear)

        # Looser momentum candle check for very strong moves (2x ATR)
        if not mom_buy and row['mom_override_bull'] and row['is_bull'] and row['body_ratio'] > 0.4:
            if (row['high'] - d['low'].iloc[max(0,i-3)]) >= atr * 2.0 and bull_conf >= effective_min_conf:
                mom_buy = True
        if not mom_sell and row['mom_override_bear'] and row['is_bear'] and row['body_ratio'] > 0.4:
            if (d['high'].iloc[max(0,i-3)] - row['low']) >= atr * 2.0 and bear_conf >= effective_min_conf:
                mom_sell = True

        # 5. EMA Bounce — V9.4: Requires stronger trend (ADX≥20) to filter noise
        ema_min_score = 35  # V9.4: slightly above global min
        ema_buy = (row['close'] > row['ema21']
                   and abs(row['low'] - row['ema21']) <= atr * 0.4
                   and row['is_bull'] and row['ema9'] > row['ema21']
                   and bull_conf >= effective_min_conf + 1 and score_bull >= ema_min_score
                   and row['adx'] >= 20 and session_allowed
                   and not bias_block_bull)
        ema_sell = (row['close'] < row['ema21']
                    and abs(row['high'] - row['ema21']) <= atr * 0.4
                    and row['is_bear'] and row['ema9'] < row['ema21']
                    and bear_conf >= effective_min_conf + 1 and score_bear >= ema_min_score
                    and row['adx'] >= 20 and session_allowed
                    and not bias_block_bear)

        # 6. APEX Type B: VWAP reversion after a stretched move. This adds the
        # skill's mean-reversion family without allowing blind knife-catching:
        # require extension from VWAP plus a directional recovery candle and at
        # least one institutional anchor (zone, AVWAP/POC, or momentum turn).
        vwap_dev_pct = _bt_float(row.get('vwap_dev_pct'), 0.0)
        avwap_weekly = _bt_float(row.get('avwap_weekly'), row['close'])
        near_week_avwap = abs(row['close'] - avwap_weekly) <= max(atr * 0.4, 0.01)
        near_poc = bool(row.get('near_poc', False))
        vwap_revert_buy = (
            _apex_vwap_reversion_enabled and session_allowed and not row['extreme_vol']
            and vwap_dev_pct <= -_apex_vwap_deviation_pct
            and row['is_bull'] and row['body_ratio'] >= 0.35
            and (row['vol_spike'] or row['lower_wick'] > row['body_size'])
            and (near_demand or near_poc or near_week_avwap or row['macd_accel_bull'])
            and (row['htf_gate_bull'] or row['macd_accel_bull'])
            and score_bull >= max(35, _precision_min_score - 5)
            and bull_conf >= max(3, effective_min_conf - 1)
            and not rsi_block_bull and not bias_block_bull
        )
        vwap_revert_sell = (
            _apex_vwap_reversion_enabled and session_allowed and not row['extreme_vol']
            and vwap_dev_pct >= _apex_vwap_deviation_pct
            and row['is_bear'] and row['body_ratio'] >= 0.35
            and (row['vol_spike'] or row['upper_wick'] > row['body_size'])
            and (near_supply or near_poc or near_week_avwap or row['macd_accel_bear'])
            and (row['htf_gate_bear'] or row['macd_accel_bear'])
            and score_bear >= max(35, _precision_min_score - 5)
            and bear_conf >= max(3, effective_min_conf - 1)
            and not rsi_block_bear and not bias_block_bear
        )

        # Combined

        # =====================
        # SMART COOLDOWN (V7.2: more aggressive — 17 streaks of 3+ losses in data)
        # =====================
        if last_exit_type == 1:
            cooldown_bars = 3        # V9.4: 15 min after win (was 25 min)
            consec_losses = 0
        elif last_exit_type == 2:
            # V9.4: Reduced — 6 bars base + 2 per loss (caps at 12 = 60 min max)
            cooldown_bars = min(6 + consec_losses * 2, 12)
        elif last_exit_type == 3:
            cooldown_bars = 3        # V9.4: 15 min after BE (was 30 min)
        else:
            cooldown_bars = 3
        cooldown_active = (i - last_exit_bar) < cooldown_bars and last_exit_bar > 0

        # Daily loss pause
        daily_loss_paused = daily_losses >= max_daily_losses

        # V9.4: ADX gate — lowered to 12 (was 18) to allow more entries
        # ADX 12-18 still has directional bias, just weaker — the conviction system handles quality
        adx_gate_blocked = row['adx'] < min_adx if not np.isnan(row['adx']) else False  # V9.4: NaN = allow

        # =====================
        # EXIT LOGIC
        # =====================
        def record_trade(exit_price, result, score, conf, exit_reason=""):
            nonlocal current_equity, daily_losses, daily_wins, daily_be, consec_losses, realism_total_cost, learning_approvals
            exit_price = _exit_fill(exit_price, pos, exit_reason)
            if pos == 1:
                pnl = exit_price - entry_price
            else:
                pnl = entry_price - exit_price

            # V9.3: Risk-based P&L — size position by risk_pct of capital, not raw lot notional
            # This prevents the "₹17M capital used" bug where dollar_pnl = pnl × lot_size
            # used spot notional (₹24,000 × 75 = ₹18L) instead of actual risk amount.
            risk_amt = abs(entry_price - stop_loss)
            if risk_amt > 0:
                pnl_r = pnl / risk_amt          # P&L in units of risk (R-multiple)
                dollar_pnl = capital * risk_pct / 100.0 * pnl_r
            else:
                dollar_pnl = 0.0

            # V9.3: Option-level realistic costs (FIXED PER LOT, not % of spot notional)
            # V9.5: Scale costs proportionally to capital. At ₹1L capital, 1 lot costs ₹350+theta.
            # At lower capital, the trader would use fewer lots or cheaper strikes, so costs scale down.
            realism_cost = 0.0
            if realistic_mode:
                num_lots = max(1, TRADE_LOT_SIZE // 75)  # normalise to 1 lot for ₹1L capital
                bars_held = i - trade_bar
                # Scale costs relative to ₹1L baseline — prevents costs from exceeding risk budget
                capital_scale = min(1.0, capital / 100000.0)
                fixed_cost = OPTION_COST_PER_LOT * num_lots * capital_scale
                theta_cost = THETA_COST_PER_LOT_PER_BAR * num_lots * bars_held * capital_scale
                realism_cost = fixed_cost + theta_cost
                # Cap realism cost at 80% of risk budget to prevent cost > profit inversion
                risk_budget_cap = capital * risk_pct / 100.0 * 0.8
                realism_cost = min(realism_cost, risk_budget_cap)
                dollar_pnl -= realism_cost
                realism_total_cost += realism_cost

            result = "WIN" if dollar_pnl > 0 else ("BE" if abs(dollar_pnl) < capital * risk_pct / 100.0 * 0.05 else "LOSS")
            # Trailing lock exits at breakeven are still a WIN (protected capital)
            if exit_reason in ("TRAIL_LOCK", "TRAIL_SL_LOCK", "EXHAUST_LOCK", "ST_FLIP_LOCK", "SESS_LOCK"):
                if dollar_pnl >= 0:
                    result = "WIN"

            entry_row = _rows[trade_bar]
            try:
                entry_atr = float(entry_row.get('atr14', 0) or 0)
            except Exception:
                entry_atr = 0.0
            risk_budget = round(capital * risk_pct / 100.0, 2)
            capital_deployed, est_entry_premium, capital_basis = _estimate_trade_capital(entry_price, entry_atr)
            underlying_notional = round(entry_price * TRADE_LOT_SIZE, 2)
            capital_pct = (capital_deployed / capital * 100) if capital > 0 else 0

            current_equity += dollar_pnl
            pnl_pct = pnl / entry_price * 100 if entry_price > 0 else 0
            if result == "LOSS":
                daily_losses += 1
                consec_losses += 1
            elif result == "WIN":
                daily_wins += 1
                consec_losses = 0
            else:
                daily_be += 1

            # Market context at entry
            float(entry_row['rsi14']) if not np.isnan(entry_row['rsi14']) else 0
            float(entry_row['macd_hist']) if not np.isnan(entry_row['macd_hist']) else 0
            float(entry_row['adx']) if not np.isnan(entry_row['adx']) else 0
            float(entry_row['atr14']) if not np.isnan(entry_row['atr14']) else 0
            "Bull" if entry_row['st_bull'] else "Bear"
            "Bull" if entry_row['trama_bull'] else "Bear"
            "Spike" if entry_row['vol_spike'] else ("Climax" if entry_row['vol_climax'] else "Normal")
            "Trend" if entry_row['is_trend_day'] else ("Dead" if entry_row['is_dead_day'] else "Normal")

            # Exit context
            float(row['rsi14']) if not np.isnan(row['rsi14']) else 0
            float(row['adx']) if not np.isnan(row['adx']) else 0
            "Bull" if row['st_bull'] else "Bear"

            # MFE/MAE
            _trade_highs = _highs[trade_bar:i+1]
            _trade_lows = _lows[trade_bar:i+1]
            if pos == 1:
                _max_fav = float(np.max(_trade_highs)) - entry_price
                _max_adv = entry_price - float(np.min(_trade_lows))
                mfe = _max_fav / entry_price * 100
                mae = _max_adv / entry_price * 100
            else:
                _max_fav = entry_price - float(np.min(_trade_lows))
                _max_adv = float(np.max(_trade_highs)) - entry_price
                mfe = _max_fav / entry_price * 100
                mae = _max_adv / entry_price * 100
            mfe_r = max(0.0, (_max_fav / risk_amt) if risk_amt > 0 else 0.0)
            mae_r = max(0.0, (_max_adv / risk_amt) if risk_amt > 0 else 0.0)
            _entry_summary = _trade_entry_summary(
                entry_row, pos, entry_type, entry_score or score, entry_conf or conf,
                entry_conviction or (bull_conviction if pos == 1 else bear_conviction),
                entry_regime or regime,
            )
            _exit_summary = _trade_exit_summary(exit_reason, result, i - trade_bar, pnl_r, mfe_r, mae_r)
            _failure_summary = _trade_failure_summary(
                result, exit_reason, pnl_r, mfe_r, mae_r, i - trade_bar, entry_row, row, pos, entry_type
            )
            _future_fix = _trade_future_fix(result, exit_reason, pnl_r, mfe_r, mae_r, i - trade_bar, entry_type)
            _grade = _trade_grade(result, pnl_r, mfe_r, mae_r)

            trades.append({
                'entry_date': _dates[trade_bar], 'exit_date': date,
                'type': entry_type, 'dir': 'LONG' if pos == 1 else 'SHORT',
                'entry': entry_price, 'exit': exit_price,
                'pnl': round(dollar_pnl, 2),
                'net_pnl': round(dollar_pnl, 2),
                'pnl_pct': pnl_pct, 'result': result,
                'score': entry_score or score, 'conf': entry_conf or conf, 'bars': i - trade_bar,
                'exit_reason': exit_reason,
                'entry_logic': _entry_summary,
                'exit_logic': _exit_summary,
                'failure_reason': _failure_summary,
                'future_fix': _future_fix,
                'trade_grade': _grade,
                'sl_price': stop_loss,
                'mfe': round(mfe, 3), 'mae': round(mae, 3),
                'mfe_r': round(mfe_r, 3), 'mae_r': round(mae_r, 3),
                'dollar_pnl': round(dollar_pnl, 2),
                'realism_cost': round(realism_cost, 2),
                'risk_budget': risk_budget,
                'risk_pct': round(float(risk_pct or 0), 4),
                'capital_deployed': capital_deployed,
                'capital_total': capital,
                'capital_pct': round(capital_pct, 2),
                'estimated_premium': est_entry_premium,
                'capital_used_basis': capital_basis,
                'underlying_notional': underlying_notional,
                'qty': TRADE_LOT_SIZE,
                'lot_size': TRADE_LOT_SIZE,
                'regime': entry_regime or regime,
                'conviction': entry_conviction or (bull_conviction if pos == 1 else bear_conviction),
                'exit_score': score,
                'exit_conf': conf,
                'exit_regime': regime,
            })

            # V9.0: Self-Learning — record trade and learn (walk-forward)
            if bt_memory is not None and bt_learning is not None:
                _mc_bt = classify_market_condition(_rows[trade_bar], regime=regime, vix=None)
                _tb_bt = f"{int(_rows[trade_bar].get('ist_time', 0)):04d}"
                _lr = build_trade_record(
                    entry_price=entry_price, exit_price=exit_price,
                    sl_price=stop_loss, tp_price=0,
                    direction='LONG' if pos == 1 else 'SHORT',
                    strategy=entry_type, outcome=result,
                    pnl_pct=pnl_pct, bars_held=i - trade_bar,
                    score=entry_score or score, confluence=entry_conf or conf,
                    market_condition=_mc_bt, time_bucket=_tb_bt,
                    exit_reason=exit_reason,
                )
                _lr['mistake'] = detect_trade_mistake(_lr, bt_memory)
                bt_memory.record_trade(_lr)
                bt_learning.learn_from_trade(_lr)
                learning_approvals += 1
            return result

        exited = False

        if pos == 1:
            bars_held_now = i - trade_bar
            pnl_spot = row['close'] - entry_price
            pnl_spot_pct = pnl_spot / entry_price * 100 if entry_price > 0 else 0
            est_premium_pct = pnl_spot_pct * DELTA_MULT
            peak_premium_pct = max(peak_premium_pct, est_premium_pct)

            # V10: Aggressive trailing — ratchet SL up on favorable moves (in spot points)
            # Lock breakeven at +1pt so most trades exit at 0 (not a loss)
            max_favorable = row['high'] - entry_price
            if bars_held_now >= 1:
                for trigger, lock in TRAIL_LEVELS:
                    if max_favorable >= trigger:
                        new_sl = entry_price + lock
                        stop_loss = max(stop_loss, new_sl)

            # Exit checks
            if row['low'] <= stop_loss:
                exit_pnl = stop_loss - entry_price
                if exit_pnl > 0:
                    exit_tag = "TRAIL_LOCK"
                    res = "WIN"
                elif abs(exit_pnl) < 1:
                    exit_tag = "TRAIL_LOCK"
                    res = "BE"
                else:
                    exit_tag = "SL"
                    res = "LOSS"
                res = record_trade(stop_loss, res, score_bull, bull_conf, exit_tag)
                last_exit_type = 1 if res == "WIN" else (3 if res == "BE" else 2)
                exited = True

            if not exited and reversal_guard_enabled and bars_held_now >= 1:
                reversal_conf = 0
                if row['st_bear']:
                    reversal_conf += 1
                if row['close'] < row['vwap']:
                    reversal_conf += 1
                if row['close'] < row['ema21']:
                    reversal_conf += 1
                if row['di_minus'] > row['di_plus']:
                    reversal_conf += 1
                if row.get('htf_ema_bear', False):
                    reversal_conf += 1
                if reversal_conf >= 3:
                    # Cap exit at stop_loss — can't exit worse than the stop in a liquid market
                    # But if trade is profitable, exit at actual close (don't cap upside)
                    exit_px = row['close'] if row['close'] > stop_loss else stop_loss
                    res = record_trade(exit_px, "LOSS", score_bull, bull_conf, "REVERSAL_EXIT")
                    last_exit_type = 1 if res == "WIN" else 2
                    exited = True

            if not exited and near_session_end:
                # Cap at stop_loss on the downside; allow full close price if profitable
                exit_px = row['close'] if row['close'] > stop_loss else stop_loss
                res = record_trade(exit_px, "LOSS", score_bull, bull_conf, "SESS CLOSE")
                last_exit_type = 1 if res == "WIN" else 2
                exited = True

            if not exited and bars_held_now >= stale_bars:
                exit_px = row['close'] if row['close'] > stop_loss else stop_loss
                res = record_trade(exit_px, "LOSS", score_bull, bull_conf, "TIME_EXIT")
                last_exit_type = 1 if res == "WIN" else 2
                exited = True

            if exited:
                last_exit_bar = i
                pos = 0

        elif pos == -1:
            bars_held_now = i - trade_bar
            pnl_spot = entry_price - row['close']
            pnl_spot_pct = pnl_spot / entry_price * 100 if entry_price > 0 else 0
            est_premium_pct = pnl_spot_pct * DELTA_MULT
            peak_premium_pct = max(peak_premium_pct, est_premium_pct)

            # V10: Adaptive trailing for SHORT
            max_favorable = entry_price - row['low']
            if bars_held_now >= 1:
                for trigger, lock in TRAIL_LEVELS:
                    if max_favorable >= trigger:
                        new_sl = entry_price - lock
                        stop_loss = min(stop_loss, new_sl)
            # Exit checks
            if row['high'] >= stop_loss:
                exit_pnl = entry_price - stop_loss
                if exit_pnl > 0:
                    exit_tag = "TRAIL_LOCK"
                    res = "WIN"
                elif abs(exit_pnl) < 1:
                    exit_tag = "TRAIL_LOCK"
                    res = "BE"
                else:
                    exit_tag = "SL"
                    res = "LOSS"
                res = record_trade(stop_loss, res, score_bear, bear_conf, exit_tag)
                last_exit_type = 1 if res == "WIN" else (3 if res == "BE" else 2)
                exited = True

            if not exited and reversal_guard_enabled and bars_held_now >= 1:
                reversal_conf = 0
                if row['st_bull']:
                    reversal_conf += 1
                if row['close'] > row['vwap']:
                    reversal_conf += 1
                if row['close'] > row['ema21']:
                    reversal_conf += 1
                if row['di_plus'] > row['di_minus']:
                    reversal_conf += 1
                if row.get('htf_ema_bull', False):
                    reversal_conf += 1
                if reversal_conf >= 3:
                    # Cap exit at stop_loss — can't exit worse than the stop
                    # But if trade is profitable (close < stop_loss for SHORT), use actual close
                    exit_px = row['close'] if row['close'] < stop_loss else stop_loss
                    res = record_trade(exit_px, "LOSS", score_bear, bear_conf, "REVERSAL_EXIT")
                    last_exit_type = 1 if res == "WIN" else 2
                    exited = True

            if not exited and near_session_end:
                exit_px = row['close'] if row['close'] < stop_loss else stop_loss
                res = record_trade(exit_px, "LOSS", score_bear, bear_conf, "SESS CLOSE")
                last_exit_type = 1 if res == "WIN" else 2
                exited = True

            if not exited and bars_held_now >= stale_bars:
                exit_px = row['close'] if row['close'] < stop_loss else stop_loss
                res = record_trade(exit_px, "LOSS", score_bear, bear_conf, "TIME_EXIT")
                last_exit_type = 1 if res == "WIN" else 2
                exited = True

            if exited:
                last_exit_bar = i
                pos = 0

        # =====================
        # ENTRY LOGIC
        # =====================
        # V9.1: Minimum SL = 1.0 ATR — prevents tiny SLs that cause:
        #   (a) position size explosion (risk_amt too small → huge notional)
        #   (b) getting stopped out on normal bar noise
        #   (c) massive realism costs relative to trade size
        min_sl_dist = atr * MIN_SL_ATR_MULT

        # V7.1: Global minimum score filter (data showed score < 25 = money losers)
        score_bull_ok = score_bull >= min_score
        score_bear_ok = score_bear >= min_score

        # =====================
        # V8.3: HIGH-PROBABILITY CONVICTION FILTER (85%+ WR targeting)
        # =====================
        # Strong confirmation pairs (each pair = 1 strong confirm)
        strong_bull_confirms = 0
        if row['st_bull'] and row['trama_bull']:
            strong_bull_confirms += 1
        if row['htf_ema_bull'] and row['di_plus'] > row['di_minus']:
            strong_bull_confirms += 1
        if row['macd_accel_bull'] and row['vol_spike']:
            strong_bull_confirms += 1
        if near_demand and row['in_discount']:
            strong_bull_confirms += 1
        if row['mom_override_bull']:
            strong_bull_confirms += 1

        strong_bear_confirms = 0
        if row['st_bear'] and row['trama_bear']:
            strong_bear_confirms += 1
        if row['htf_ema_bear'] and row['di_minus'] > row['di_plus']:
            strong_bear_confirms += 1
        if row['macd_accel_bear'] and row['vol_spike']:
            strong_bear_confirms += 1
        if near_supply and row['in_premium']:
            strong_bear_confirms += 1
        if row['mom_override_bear']:
            strong_bear_confirms += 1

        # V9.4: Conviction tiers — data-proven: score≥50 = 55% WR on random data
        bull_conviction = 'LOW'
        bear_conviction = 'LOW'
        if score_bull >= 65 and bull_conf >= 7 and strong_bull_confirms >= 2:
            bull_conviction = 'EXTREME'
        elif score_bull >= 50 and bull_conf >= 5 and strong_bull_confirms >= 1:
            bull_conviction = 'HIGH'
        elif score_bull >= 45 and bull_conf >= 3:
            bull_conviction = 'MEDIUM'

        if score_bear >= 65 and bear_conf >= 7 and strong_bear_confirms >= 2:
            bear_conviction = 'EXTREME'
        elif score_bear >= 50 and bear_conf >= 5 and strong_bear_confirms >= 1:
            bear_conviction = 'HIGH'
        elif score_bear >= 45 and bear_conf >= 3:
            bear_conviction = 'MEDIUM'

        # Block only LOW conviction trades — MEDIUM/HIGH/EXTREME all pass
        conviction_block_bull = bull_conviction == 'LOW'
        conviction_block_bear = bear_conviction == 'LOW'

        # V9.4: REMOVED time-of-day conviction upgrades — was blocking too many trades
        # All conviction tiers (MEDIUM+) can trade any time within session_allowed window
        # Only consecutive loss protection remains (safety net)

        # V9.4: After 5 consecutive losses (raised from 3), require HIGH+
        if consec_losses >= 5:
            if bull_conviction not in ('HIGH', 'EXTREME'):
                conviction_block_bull = True
            if bear_conviction not in ('HIGH', 'EXTREME'):
                conviction_block_bear = True

        if high_precision_mode:
            try:
                precision_ist_time = int(_rows[_entry_bar(i)].get('ist_time', ist_time) or ist_time)
            except Exception:
                precision_ist_time = int(ist_time)
            precision_time_ok = _precision_start_hhmm <= precision_ist_time <= _precision_end_hhmm
            if (
                not precision_time_ok
                or str(bull_conviction).upper() not in _precision_convictions
                or float(bull_conf or 0) < _precision_min_conf
            ):
                conviction_block_bull = True
            if (
                not precision_time_ok
                or str(bear_conviction).upper() not in _precision_convictions
                or float(bear_conf or 0) < _precision_min_conf
            ):
                conviction_block_bear = True

        # V9.0: Self-Learning walk-forward gating (only when flat — skip if already in trade)
        if trade_window_open and bt_decision is not None and pos == 0 and (not conviction_block_bull or not conviction_block_bear):
            _mc_lrn = classify_market_condition(row, regime=regime, vix=None)
            _tb_lrn = f"{ist_time:04d}"
            if not conviction_block_bull:
                _bull_sig = {'type': 'GENERIC', 'direction': 1, 'score': score_bull, 'conf': bull_conf}
                if not bt_decision.evaluate_signal(_bull_sig, _mc_lrn, _tb_lrn)['approved']:
                    conviction_block_bull = True
                    learning_blocks += 1
            if not conviction_block_bear:
                _bear_sig = {'type': 'GENERIC', 'direction': -1, 'score': score_bear, 'conf': bear_conf}
                if not bt_decision.evaluate_signal(_bear_sig, _mc_lrn, _tb_lrn)['approved']:
                    conviction_block_bear = True
                    learning_blocks += 1

        # V9.5: Blocked combo + regime score floor helper
        def _apex_bt_score(direction, etype, score, conf, conviction):
            """Approximate the APEX confidence matrix using historical OHLCV fields.

            Real option-chain PCR/OI is not always available in historical
            backtests, so OI/PCR receives a neutral 5/10 unless the caller
            explicitly enabled the OHLCV OI proxy.
            """
            phase = 'OFF_SESSION'
            if 915 <= ist_time < 930:
                phase = 'BLACKOUT'
            elif 930 <= ist_time <= 1130:
                phase = 'DISCOVERY'
            elif 1130 < ist_time < 1330:
                phase = 'CAUTION'
            elif 1330 <= ist_time < 1520:
                phase = 'POWER_HOUR'
            elif 1520 <= ist_time <= 1530:
                phase = 'CLOSE_RISK'

            if phase in ('BLACKOUT', 'CLOSE_RISK', 'OFF_SESSION'):
                return False, 0
            if int(consec_losses or 0) >= int(apex_loss_streak_cooldown or 3):
                return False, 0

            is_long = int(direction) == 1
            etype_norm = str(etype or '').upper()
            total = 0
            total += 20 if regime in ('TRENDING', 'BREAKOUT') else (10 if regime in ('RANGING', 'VOLATILE', 'PRE_EXPIRY') else 0)
            htf_ok = bool(row['htf_gate_bull'] if is_long else row['htf_gate_bear'])
            htf_partial = bool(
                (row['htf_ema_bull'] or row.get('htf_price_bull', False))
                if is_long else
                (row['htf_ema_bear'] or row.get('htf_price_bear', False))
            )
            total += 15 if htf_ok else (8 if htf_partial else 0)

            fvg_ok = bool(row.get('fvg_bull', False)) if is_long else bool(row.get('fvg_bear', False))
            zone_ok = bool(near_demand if is_long else near_supply)
            tl_family = etype_norm in ('TL BREAK', 'RETEST', 'MOM ENTRY', 'VWAP REVERT')
            total += 15 if tl_family and (fvg_ok or zone_ok) else (9 if tl_family or fvg_ok or zone_ok else 4)
            candle_dir_ok = bool(row['is_bull'] if is_long else row['is_bear'])
            total += 10 if row['vol_spike'] and candle_dir_ok else (5 if row['body_ratio'] >= 0.6 else 0)
            total += 5 if not oi_enabled else (10 if (
                (is_long and oi_dir_score >= 2) or ((not is_long) and oi_dir_score <= -2)
            ) else 5)

            pd_ok = bool(row['in_discount'] if is_long else row['in_premium'])
            total += 7 if pd_ok and zone_ok else (4 if pd_ok or zone_ok else 0)
            vwap = _bt_float(row.get('vwap'), row['close'])
            avwap = _bt_float(row.get('avwap_weekly'), vwap)
            vwap_ok = row['close'] >= vwap if is_long else row['close'] <= vwap
            avwap_ok = row['close'] >= avwap if is_long else row['close'] <= avwap
            poc_ok = bool(row.get('near_poc', False)) if _apex_volume_profile_enabled else False
            vwap_profile_pts = 0
            if _apex_avwap_enabled and vwap_ok and avwap_ok:
                vwap_profile_pts = 8
            elif vwap_ok or (_apex_avwap_enabled and avwap_ok) or poc_ok:
                vwap_profile_pts = 4
            if etype_norm == 'VWAP REVERT' and poc_ok:
                vwap_profile_pts = min(8, vwap_profile_pts + 2)
            total += vwap_profile_pts
            total += 5 if phase in ('DISCOVERY', 'POWER_HOUR') else 3
            total += 3 if zone_ok else 0
            total += 2  # IV skew/sector data neutral in historical OHLCV tests.
            if consec_losses >= 2:
                total -= 10
            if zone_ok and fvg_ok:
                total += 5
            if etype_norm == 'VWAP REVERT':
                total += 3

            apex_total = int(max(0, min(100, round(total))))
            regime_key = str(regime or 'RANGING').upper()
            threshold = float(_apex_thresholds.get(regime_key, float(apex_min_confidence or 72)))
            if phase == 'CAUTION':
                threshold = max(threshold + 8.0, float(apex_midday_min_score or 80))
            if etype_norm == 'VWAP REVERT':
                threshold = max(60.0, threshold - 5.0)
            return apex_total >= threshold, apex_total

        def _combo_allowed(etype, score, direction=None, conf=0, conviction='LOW'):
            if str(etype).upper() in _blocked_entry_types:
                return False
            if high_precision_mode:
                if str(etype).upper() not in _precision_entry_types:
                    return False
                if str(regime).upper() not in _precision_regimes:
                    return False
                if float(score or 0) < _precision_min_score:
                    return False
            if _BLOCKED_COMBOS and (regime, etype) in _BLOCKED_COMBOS:
                return False
            floor = _REGIME_SCORE_FLOORS.get(regime, 0)
            type_floor = _REGIME_TYPE_SCORE_FLOORS.get((regime, etype), 0)
            if score < max(floor, type_floor):
                return False
            if apex_profile_enabled and direction is not None:
                ok, _apex_score = _apex_bt_score(direction, etype, score, conf, conviction)
                if not ok:
                    return False
                if str(etype).upper() == 'ZONE PULL':
                    if _apex_score < float(apex_zone_pull_min_confidence or 72):
                        return False
            return True

        if trade_window_open and pos == 0:
            signal_audit['flat_bars'] += 1
        _entry_pos_before = pos
        global_entry_ok = (
            trade_window_open and pos == 0
            and not cooldown_active
            and not daily_loss_paused
            and not adx_gate_blocked
            and not iv_block
        )

        if global_entry_ok:
            # LONG entries (priority: TL Break/Retest > Zone Pull > Momentum)
            # V8.3: Conviction-gated + Regime-adaptive SL/TP

            # V9.5: Pre-compute which entry types are allowed for this regime
            _tl_type = "RETEST" if (ret_up and retest_level is not None) else "TL BREAK"
            _tl_allowed = _combo_allowed(_tl_type, score_bull, 1, bull_conf, bull_conviction)
            _zone_allowed = _combo_allowed("ZONE PULL", score_bull, 1, bull_conf, bull_conviction)
            _vwap_allowed = _combo_allowed("VWAP REVERT", score_bull, 1, bull_conf, bull_conviction)
            _mom_allowed = _combo_allowed("MOM ENTRY", score_bull, 1, bull_conf, bull_conviction)
            _ema_allowed = _combo_allowed("EMA BOUNCE", score_bull, 1, bull_conf, bull_conviction)
            _confirm_long = _entry_confirmation_ok(1, i)
            _audit_and_replay_candidate(
                1, _tl_type, (use_up or ret_up), score_bull_ok, not bias_block_bull,
                not conviction_block_bull, bull_conf >= min_conf_tl, _tl_allowed, _confirm_long,
                score_bull, bull_conf, bull_conviction, regime, i, row, atr, effective_sl_mult, min_sl_dist
            )
            _audit_and_replay_candidate(
                1, "ZONE PULL", zone_buy, score_bull_ok, not bias_block_bull,
                not conviction_block_bull, True, _zone_allowed, _confirm_long,
                score_bull, bull_conf, bull_conviction, regime, i, row, atr, effective_sl_mult, min_sl_dist
            )
            _audit_and_replay_candidate(
                1, "VWAP REVERT", vwap_revert_buy, score_bull_ok, not bias_block_bull,
                not conviction_block_bull, True, _vwap_allowed, _confirm_long,
                score_bull, bull_conf, bull_conviction, regime, i, row, atr, effective_sl_mult, min_sl_dist
            )
            _audit_and_replay_candidate(
                1, "MOM ENTRY", mom_buy, score_bull_ok, not bias_block_bull,
                not conviction_block_bull, True, _mom_allowed, _confirm_long,
                score_bull, bull_conf, bull_conviction, regime, i, row, atr, effective_sl_mult, min_sl_dist
            )
            _audit_and_replay_candidate(
                1, "EMA BOUNCE", ema_buy, score_bull_ok, not bias_block_bull,
                not conviction_block_bull, True, _ema_allowed, _confirm_long,
                score_bull, bull_conf, bull_conviction, regime, i, row, atr, effective_sl_mult, min_sl_dist
            )

            if (use_up or ret_up) and not bias_block_bull and not conviction_block_bull and bull_conf >= min_conf_tl and score_bull_ok and _tl_allowed and _confirm_long:
                pos = 1
                entry_price = _entry_fill(1, i, row['close'], atr)
                trade_bar = _entry_bar(i)
                last_entry_dir = 1
                last_entry_bar = trade_bar
                entry_type = _tl_type
                _capture_entry_context(score_bull, bull_conf, bull_conviction, regime)
                profit_stage = 0; peak_premium_pct = 0.0  # reset staged SL state
                raw_sl = row['close'] - atr * effective_sl_mult * profile_atr_mult
                if abs(row['close'] - raw_sl) < min_sl_dist:
                    raw_sl = row['close'] - min_sl_dist
                stop_loss = raw_sl

            elif zone_buy and score_bull_ok and not bias_block_bull and not conviction_block_bull and _zone_allowed and _confirm_long:
                pos = 1
                entry_price = _entry_fill(1, i, row['close'], atr)
                trade_bar = _entry_bar(i)
                entry_type = "ZONE PULL"
                _capture_entry_context(score_bull, bull_conf, bull_conviction, regime)
                last_entry_dir = 1
                last_entry_bar = trade_bar
                profit_stage = 0; peak_premium_pct = 0.0
                raw_sl = row['close'] - atr * effective_sl_mult * profile_atr_mult
                if abs(row['close'] - raw_sl) < min_sl_dist:
                    raw_sl = row['close'] - min_sl_dist
                stop_loss = raw_sl

            elif vwap_revert_buy and score_bull_ok and not bias_block_bull and not conviction_block_bull and _vwap_allowed and _confirm_long:
                pos = 1
                entry_price = _entry_fill(1, i, row['close'], atr)
                trade_bar = _entry_bar(i)
                entry_type = "VWAP REVERT"
                _capture_entry_context(score_bull, bull_conf, bull_conviction, regime)
                last_entry_dir = 1
                last_entry_bar = trade_bar
                profit_stage = 0; peak_premium_pct = 0.0
                raw_sl = min(row['low'] - atr * 0.2, row['close'] - atr * effective_sl_mult * 0.75 * profile_atr_mult)
                if abs(row['close'] - raw_sl) < min_sl_dist:
                    raw_sl = row['close'] - min_sl_dist
                stop_loss = raw_sl

            elif mom_buy and score_bull_ok and not bias_block_bull and not conviction_block_bull and _mom_allowed and _confirm_long:
                pos = 1
                entry_price = _entry_fill(1, i, row['close'], atr)
                trade_bar = _entry_bar(i)
                entry_type = "MOM ENTRY"
                _capture_entry_context(score_bull, bull_conf, bull_conviction, regime)
                last_entry_dir = 1
                last_entry_bar = trade_bar
                profit_stage = 0; peak_premium_pct = 0.0
                raw_sl = max(row['swing_low10'], row['close'] - atr * effective_sl_mult * profile_atr_mult)
                if abs(row['close'] - raw_sl) < min_sl_dist:
                    raw_sl = row['close'] - min_sl_dist
                stop_loss = raw_sl

            elif ema_buy and score_bull_ok and not bias_block_bull and not conviction_block_bull and _ema_allowed and _confirm_long:
                pos = 1
                entry_price = _entry_fill(1, i, row['close'], atr)
                trade_bar = _entry_bar(i)
                entry_type = "EMA BOUNCE"
                _capture_entry_context(score_bull, bull_conf, bull_conviction, regime)
                last_entry_dir = 1
                last_entry_bar = trade_bar
                profit_stage = 0; peak_premium_pct = 0.0
                raw_sl = row['close'] - atr * effective_sl_mult * profile_atr_mult
                if abs(row['close'] - raw_sl) < min_sl_dist:
                    raw_sl = row['close'] - min_sl_dist
                stop_loss = raw_sl

        if global_entry_ok and pos == 0:
            # SHORT entries
            # V8.2: Regime-adaptive SL/TP for SHORT entries

            # V9.5: Pre-compute SHORT combo checks
            _tl_type_s = "RETEST" if (ret_dn and retest_level is not None) else "TL BREAK"
            _tl_allowed_s = _combo_allowed(_tl_type_s, score_bear, -1, bear_conf, bear_conviction)
            _zone_allowed_s = _combo_allowed("ZONE PULL", score_bear, -1, bear_conf, bear_conviction)
            _vwap_allowed_s = _combo_allowed("VWAP REVERT", score_bear, -1, bear_conf, bear_conviction)
            _mom_allowed_s = _combo_allowed("MOM ENTRY", score_bear, -1, bear_conf, bear_conviction)
            _ema_allowed_s = _combo_allowed("EMA BOUNCE", score_bear, -1, bear_conf, bear_conviction)
            _confirm_short = _entry_confirmation_ok(-1, i)
            _audit_and_replay_candidate(
                -1, _tl_type_s, (use_dn or ret_dn), score_bear_ok, not bias_block_bear,
                not conviction_block_bear, bear_conf >= min_conf_tl, _tl_allowed_s, _confirm_short,
                score_bear, bear_conf, bear_conviction, regime, i, row, atr, effective_sl_mult, min_sl_dist
            )
            _audit_and_replay_candidate(
                -1, "ZONE PULL", zone_sell, score_bear_ok, not bias_block_bear,
                not conviction_block_bear, True, _zone_allowed_s, _confirm_short,
                score_bear, bear_conf, bear_conviction, regime, i, row, atr, effective_sl_mult, min_sl_dist
            )
            _audit_and_replay_candidate(
                -1, "VWAP REVERT", vwap_revert_sell, score_bear_ok, not bias_block_bear,
                not conviction_block_bear, True, _vwap_allowed_s, _confirm_short,
                score_bear, bear_conf, bear_conviction, regime, i, row, atr, effective_sl_mult, min_sl_dist
            )
            _audit_and_replay_candidate(
                -1, "MOM ENTRY", mom_sell, score_bear_ok, not bias_block_bear,
                not conviction_block_bear, True, _mom_allowed_s, _confirm_short,
                score_bear, bear_conf, bear_conviction, regime, i, row, atr, effective_sl_mult, min_sl_dist
            )
            _audit_and_replay_candidate(
                -1, "EMA BOUNCE", ema_sell, score_bear_ok, not bias_block_bear,
                not conviction_block_bear, True, _ema_allowed_s, _confirm_short,
                score_bear, bear_conf, bear_conviction, regime, i, row, atr, effective_sl_mult, min_sl_dist
            )

            if (use_dn or ret_dn) and not bias_block_bear and not conviction_block_bear and bear_conf >= min_conf_tl and score_bear_ok and _tl_allowed_s and _confirm_short:
                pos = -1
                entry_price = _entry_fill(-1, i, row['close'], atr)
                trade_bar = _entry_bar(i)
                last_entry_dir = -1
                last_entry_bar = trade_bar
                entry_type = _tl_type_s
                _capture_entry_context(score_bear, bear_conf, bear_conviction, regime)
                profit_stage = 0; peak_premium_pct = 0.0
                raw_sl = row['close'] + atr * effective_sl_mult * profile_atr_mult
                if abs(raw_sl - row['close']) < min_sl_dist:
                    raw_sl = row['close'] + min_sl_dist
                stop_loss = raw_sl

            elif zone_sell and score_bear_ok and not bias_block_bear and not conviction_block_bear and _zone_allowed_s and _confirm_short:
                pos = -1
                entry_price = _entry_fill(-1, i, row['close'], atr)
                trade_bar = _entry_bar(i)
                entry_type = "ZONE PULL"
                _capture_entry_context(score_bear, bear_conf, bear_conviction, regime)
                last_entry_dir = -1
                last_entry_bar = trade_bar
                profit_stage = 0; peak_premium_pct = 0.0
                raw_sl = row['close'] + atr * effective_sl_mult * profile_atr_mult
                if abs(raw_sl - row['close']) < min_sl_dist:
                    raw_sl = row['close'] + min_sl_dist
                stop_loss = raw_sl

            elif vwap_revert_sell and score_bear_ok and not bias_block_bear and not conviction_block_bear and _vwap_allowed_s and _confirm_short:
                pos = -1
                entry_price = _entry_fill(-1, i, row['close'], atr)
                trade_bar = _entry_bar(i)
                entry_type = "VWAP REVERT"
                _capture_entry_context(score_bear, bear_conf, bear_conviction, regime)
                last_entry_dir = -1
                last_entry_bar = trade_bar
                profit_stage = 0; peak_premium_pct = 0.0
                raw_sl = max(row['high'] + atr * 0.2, row['close'] + atr * effective_sl_mult * 0.75 * profile_atr_mult)
                if abs(raw_sl - row['close']) < min_sl_dist:
                    raw_sl = row['close'] + min_sl_dist
                stop_loss = raw_sl

            elif mom_sell and score_bear_ok and not bias_block_bear and not conviction_block_bear and _mom_allowed_s and _confirm_short:
                pos = -1
                entry_price = _entry_fill(-1, i, row['close'], atr)
                trade_bar = _entry_bar(i)
                entry_type = "MOM ENTRY"
                _capture_entry_context(score_bear, bear_conf, bear_conviction, regime)
                last_entry_dir = -1
                last_entry_bar = trade_bar
                profit_stage = 0; peak_premium_pct = 0.0
                raw_sl = min(row['swing_high10'], row['close'] + atr * effective_sl_mult * profile_atr_mult)
                if abs(raw_sl - row['close']) < min_sl_dist:
                    raw_sl = row['close'] + min_sl_dist
                stop_loss = raw_sl

            elif ema_sell and score_bear_ok and not bias_block_bear and not conviction_block_bear and _ema_allowed_s and _confirm_short:
                pos = -1
                entry_price = _entry_fill(-1, i, row['close'], atr)
                trade_bar = _entry_bar(i)
                entry_type = "EMA BOUNCE"
                _capture_entry_context(score_bear, bear_conf, bear_conviction, regime)
                last_entry_dir = -1
                last_entry_bar = trade_bar
                profit_stage = 0; peak_premium_pct = 0.0
                raw_sl = row['close'] + atr * effective_sl_mult * profile_atr_mult
                if abs(raw_sl - row['close']) < min_sl_dist:
                    raw_sl = row['close'] + min_sl_dist
                stop_loss = raw_sl

        if _entry_pos_before == 0 and pos != 0:
            signal_audit['entries_taken'] += 1
            _taken_candidate_keys.add(_candidate_key(trade_bar, entry_type, last_entry_dir))

        equity_curve[i] = current_equity

    # ── Open position at end of dataset ──────────────────────────────────
    # Previously this was force-closed at the last bar's close and marked
    # WIN/LOSS — which polluted stats with a "fake" exit. Now we tag the row
    # with result='OPEN', exit_reason='STILL_OPEN', and `still_open=True` so
    # the dashboard can render it distinctly and stats can exclude it.
    if pos != 0:
        fc = float(d['close'].iloc[-1])
        # Mark-to-market P&L on the last bar (informational only)
        mtm_pnl = (fc - entry_price) if pos == 1 else (entry_price - fc)
        risk_budget = round(capital * risk_pct / 100.0, 2)
        risk_amt = abs(entry_price - stop_loss)
        mtm_dollar_pnl = (risk_budget * (mtm_pnl / risk_amt)) if risk_amt > 0 else 0.0
        mtm_pnl_pct = (mtm_pnl / entry_price * 100) if entry_price > 0 else 0
        try:
            open_entry_row = _rows[trade_bar]
            open_entry_atr = float(open_entry_row.get('atr14', 0) or 0)
        except Exception:
            open_entry_row = {}
            open_entry_atr = 0.0
        mtm_capital_deployed, est_entry_premium, capital_basis = _estimate_trade_capital(entry_price, open_entry_atr)
        underlying_notional = round(entry_price * TRADE_LOT_SIZE, 2)
        bars_held_open = n - 1 - trade_bar
        _open_highs = _highs[trade_bar:n]
        _open_lows = _lows[trade_bar:n]
        if pos == 1:
            _open_max_fav = float(np.max(_open_highs)) - entry_price
            _open_max_adv = entry_price - float(np.min(_open_lows))
            open_mfe = _open_max_fav / entry_price * 100 if entry_price > 0 else 0.0
            open_mae = _open_max_adv / entry_price * 100 if entry_price > 0 else 0.0
        else:
            _open_max_fav = entry_price - float(np.min(_open_lows))
            _open_max_adv = float(np.max(_open_highs)) - entry_price
            open_mfe = _open_max_fav / entry_price * 100 if entry_price > 0 else 0.0
            open_mae = _open_max_adv / entry_price * 100 if entry_price > 0 else 0.0
        open_mfe_r = max(0.0, (_open_max_fav / risk_amt) if risk_amt > 0 else 0.0)
        open_mae_r = max(0.0, (_open_max_adv / risk_amt) if risk_amt > 0 else 0.0)
        open_pnl_r = (mtm_pnl / risk_amt) if risk_amt > 0 else 0.0
        open_entry_summary = _trade_entry_summary(
            open_entry_row, pos, entry_type, entry_score, entry_conf, entry_conviction, entry_regime
        )
        open_exit_summary = _trade_exit_summary("STILL_OPEN", "OPEN", bars_held_open, open_pnl_r, open_mfe_r, open_mae_r)
        open_failure_summary = _trade_failure_summary(
            "OPEN", "STILL_OPEN", open_pnl_r, open_mfe_r, open_mae_r,
            bars_held_open, open_entry_row, _rows[-1], pos, entry_type
        )
        open_future_fix = _trade_future_fix(
            "OPEN", "STILL_OPEN", open_pnl_r, open_mfe_r, open_mae_r, bars_held_open, entry_type
        )
        trades.append({
            'entry_date': _dates[trade_bar], 'exit_date': _dates[-1],
            'type': entry_type, 'dir': 'LONG' if pos == 1 else 'SHORT',
            'entry': entry_price, 'exit': fc,
            'pnl': mtm_dollar_pnl,
            'net_pnl': mtm_dollar_pnl,
            'pnl_pct': mtm_pnl_pct,
            'result': 'OPEN',                     # neither WIN nor LOSS
            'score': entry_score, 'conf': entry_conf, 'bars': bars_held_open,
            'exit_reason': 'STILL_OPEN',
            'entry_logic': open_entry_summary,
            'exit_logic': open_exit_summary,
            'failure_reason': open_failure_summary,
            'future_fix': open_future_fix,
            'trade_grade': 'OPEN',
            'still_open': True,                   # explicit flag for renderers
            'mfe': round(open_mfe, 3), 'mae': round(open_mae, 3),
            'mfe_r': round(open_mfe_r, 3), 'mae_r': round(open_mae_r, 3),
            'lot_size': TRADE_LOT_SIZE,
            'qty': TRADE_LOT_SIZE,                # one lot at MTM
            'risk_budget': risk_budget,
            'risk_pct': round(float(risk_pct or 0), 4),
            'capital_deployed': mtm_capital_deployed,
            'capital_total': capital,
            'capital_pct': round((mtm_capital_deployed / capital * 100) if capital > 0 else 0, 2),
            'estimated_premium': est_entry_premium,
            'capital_used_basis': capital_basis,
            'underlying_notional': underlying_notional,
            'instrument': inst_name,
            'mtm_close': fc,
            'regime': entry_regime,
            'conviction': entry_conviction,
        })

    # ── Persist backtest trades to disk (parity with live CSV log) ──────
    # Saves to ~/uimp_live_logs/backtest_<inst>_<YYYY-MM-DD>.csv with the
    # same columns the live trader emits. `result` column distinguishes
    # WIN / LOSS / OPEN; downstream tools can filter or include open rows.
    _bt_log_path = None
    try:
        _LOG_DIR = str(LOG_DIR)
        _bt_log_path = os.path.join(_LOG_DIR, f"backtest_{inst_name}_{datetime.now().date().isoformat()}.csv")
        os.makedirs(_LOG_DIR, exist_ok=True)
        # Write a self-describing header so the log is queryable without context.
        # Journal fields are quoted by csv.writer because they contain short prose.
        _header_cols = [
            "entry_date", "exit_date", "inst", "dir", "et", "entry", "exit",
            "pnl", "pnl_pct", "result", "score", "conf", "bars", "exit_reason",
            "lot_size", "qty", "risk_budget", "capital_deployed", "capital_pct",
            "capital_total", "estimated_premium", "capital_used_basis",
            "underlying_notional", "still_open", "run_id", "entry_logic",
            "exit_logic", "failure_reason", "future_fix", "trade_grade",
            "mfe_r", "mae_r",
        ]
        if os.path.exists(_bt_log_path) and os.path.getsize(_bt_log_path) > 0:
            try:
                with open(_bt_log_path, 'r') as _old_f:
                    _old_header = _old_f.readline()
                if "risk_budget" not in _old_header or "entry_logic" not in _old_header:
                    _bt_log_path = os.path.join(
                        _LOG_DIR,
                        f"backtest_{inst_name}_{datetime.now().date().isoformat()}_journal_v3.csv",
                    )
            except Exception:
                pass
        _run_id = datetime.now().strftime("%H%M%S")
        with open(_bt_log_path, 'a', newline='') as _bt_f:
            _writer = csv.writer(_bt_f)
            # write header only if file is empty/new
            if os.path.getsize(_bt_log_path) == 0 if os.path.exists(_bt_log_path) else True:
                _writer.writerow(_header_cols)
            for _t in trades:
                _writer.writerow([
                    _t.get('entry_date', ''), _t.get('exit_date', ''),
                    inst_name, _t.get('dir', ''), _t.get('type', ''),
                    f"{float(_t.get('entry', 0)):.2f}", f"{float(_t.get('exit', 0)):.2f}",
                    f"{float(_t.get('pnl', _t.get('dollar_pnl', 0))):.2f}",
                    f"{float(_t.get('pnl_pct', 0)):.2f}", _t.get('result', ''),
                    int(_t.get('score', 0)), int(_t.get('conf', 0)), int(_t.get('bars', 0)),
                    _t.get('exit_reason', ''), TRADE_LOT_SIZE, int(_t.get('qty', TRADE_LOT_SIZE)),
                    f"{float(_t.get('risk_budget', 0)):.2f}",
                    f"{float(_t.get('capital_deployed', 0)):.2f}",
                    f"{float(_t.get('capital_pct', 0)):.2f}",
                    f"{float(_t.get('capital_total', capital)):.2f}",
                    f"{float(_t.get('estimated_premium', 0)):.2f}",
                    _t.get('capital_used_basis', ''),
                    f"{float(_t.get('underlying_notional', 0)):.2f}",
                    1 if _t.get('still_open') else 0,
                    _run_id,
                    _t.get('entry_logic', ''),
                    _t.get('exit_logic', ''),
                    _t.get('failure_reason', ''),
                    _t.get('future_fix', ''),
                    _t.get('trade_grade', ''),
                    f"{float(_t.get('mfe_r', 0)):.2f}",
                    f"{float(_t.get('mae_r', 0)):.2f}",
                ])
    except Exception:
        pass  # disk failure must never break a backtest

    # ── Missed-opportunity replay summary ───────────────────────────────
    # This is intentionally analytical only: it uses future bars to answer
    # "which skipped candidates would have paid today?" so the strategy can be
    # tuned later. It must never feed back into entry decisions during the run.
    try:
        profitable_skipped = []
        for _cand in _opportunity_rows:
            _key = _cand.get('_key')
            _taken = _key in _taken_candidate_keys
            _cand['taken_by_strategy'] = bool(_taken)
            if _taken:
                continue
            profitable_skipped.append(_cand)

        profitable_skipped.sort(key=lambda x: float(x.get('net_pnl', 0) or 0), reverse=True)
        missed_by_reason = {}
        missed_by_type = {}
        by_day = {}
        missed_net = 0.0
        clean_rows = []
        for _cand in profitable_skipped:
            reason = str(_cand.get('skip_reason') or 'unknown')
            etype = str(_cand.get('type') or 'UNKNOWN')
            pnl_val = float(_cand.get('net_pnl', 0) or 0)
            missed_by_reason[reason] = int(missed_by_reason.get(reason, 0)) + 1
            missed_by_type[etype] = int(missed_by_type.get(etype, 0)) + 1
            missed_net += pnl_val
            try:
                day_key = pd.Timestamp(_cand.get('entry_time')).date().isoformat()
            except Exception:
                day_key = 'unknown'
            current_best = by_day.get(day_key)
            if current_best is None or pnl_val > float(current_best.get('net_pnl', 0) or 0):
                by_day[day_key] = _cand

            _clean = {k: v for k, v in _cand.items() if k != '_key'}
            if reason == 'score_below_floor':
                _clean['strategy_hint'] = 'Review score floor for this type/time bucket; consider scout-size entry only if MFE/MAE stays strong.'
            elif reason == 'conviction_precision':
                _clean['strategy_hint'] = 'Medium-conviction setup worked in replay; test a 25% early scout before full APEX confirmation.'
            elif reason == 'confirmation_below_floor':
                _clean['strategy_hint'] = 'Confirmation floor may be late; test lower confirmation only with volume/VWAP or zone confluence.'
            elif reason == 'apex_precision_or_regime':
                _clean['strategy_hint'] = 'Current precision/regime gate blocked it; test enabling this entry type only in the shown regime.'
            elif reason == 'bias_lock':
                _clean['strategy_hint'] = 'Bias lock blocked a reversal; test shortening lock after strong opposite score or BOS/FVG reversal.'
            elif reason == 'next_bar_confirmation':
                _clean['strategy_hint'] = 'Next-bar confirmation rejected it; test wick-hold or limit-retest confirmation.'
            elif reason == 'would_pass_current_gates':
                _clean['strategy_hint'] = 'Gates passed but another priority/position prevented it; review entry priority or multi-position limits.'
            else:
                _clean['strategy_hint'] = 'Replay-positive candidate; review the blocker before relaxing any live rule.'
            clean_rows.append(_clean)

        top_by_day = []
        for _day, _cand in sorted(by_day.items(), key=lambda kv: kv[0], reverse=True):
            _clean = {k: v for k, v in _cand.items() if k != '_key'}
            _clean['day'] = _day
            top_by_day.append(_clean)

        opportunity_replay.update({
            'profitable_skipped': int(len(profitable_skipped)),
            'missed_net_pnl': round(float(missed_net), 2),
            'missed_by_reason': missed_by_reason,
            'missed_by_type': missed_by_type,
            'top_by_day': top_by_day[:60],
            'rows': clean_rows[:250],
        })
    except Exception:
        opportunity_replay.update({
            'profitable_skipped': 0,
            'missed_net_pnl': 0.0,
            'rows': [],
        })

    # V9.0: Include learning stats in return
    learning_info = {
        'learning_blocks': learning_blocks,
        'learning_approvals': learning_approvals,
        'learning_stats': bt_memory.get_overall_stats() if bt_memory else {},
        'adapted_rules': bt_learning.get_adapted_rules() if bt_learning else {},
        # Surface the open-at-EOD count separately so dashboards can show it
        'open_at_eod': sum(1 for _t in trades if _t.get('still_open')),
        'backtest_log_path': _bt_log_path,
        'trade_start_date': _trade_start_ts.isoformat() if _trade_start_ts is not None else None,
        'signal_audit': signal_audit,
        'opportunity_replay': opportunity_replay,
    }
    return trades, equity_curve, d, learning_info


# ============================================================================
# REPORT GENERATION
# ============================================================================

def generate_combined_report(all_results, capital, output_path):
    charts_html = ""
    summary_rows = ""

    for name, (trades, eq, data) in all_results.items():
        tdf = pd.DataFrame(trades) if trades else pd.DataFrame()
        total = len(tdf)
        if total == 0:
            summary_rows += f'<tr><td>{name}</td><td colspan="7">No trades</td></tr>'
            continue

        wins = (tdf['result'] == 'WIN').sum()
        (tdf['result'] == 'LOSS').sum()
        (tdf['result'] == 'BE').sum()
        wr = wins / total * 100
        net_pct = (eq[-1] / capital - 1) * 100
        peak = np.maximum.accumulate(eq)
        dd = ((eq - peak) / peak * 100).min()
        money_pnl = pd.to_numeric(
            tdf.get('dollar_pnl', tdf.get('pnl', pd.Series([0] * len(tdf)))),
            errors='coerce'
        ).fillna(0)
        gp = money_pnl[money_pnl > 0].sum()
        gl = abs(money_pnl[money_pnl < 0].sum())
        pf = gp / gl if gl > 0 else 0
        avg_bars = tdf['bars'].mean()

        nc = '#4CAF50' if net_pct >= 0 else '#F44336'
        summary_rows += f"""<tr>
        <td style="font-weight:bold">{name}</td>
        <td>{total}</td>
        <td style="color:{'#4CAF50' if wr>=50 else '#FFC107'}">{wr:.1f}%</td>
        <td style="color:{nc}">{net_pct:+.2f}%</td>
        <td>{pf:.2f}</td>
        <td style="color:#F44336">{dd:.2f}%</td>
        <td style="color:{nc}">{eq[-1]:,.0f}</td>
        <td>{avg_bars:.0f}</td>
        </tr>"""

        # Chart
        fig, axes = plt.subplots(2, 1, figsize=(12, 5), gridspec_kw={'height_ratios': [3, 1]})
        fig.suptitle(f'{name} — UIMP V7 Backtest', fontsize=13, fontweight='bold', color='white')
        fig.patch.set_facecolor('#1a1a2e')

        ax1 = axes[0]
        ax1.set_facecolor('#1a1a2e')
        ax1.plot(data['date'].values, eq, color='#2196F3', linewidth=1.2)
        ax1.fill_between(data['date'].values, capital, eq, where=eq >= capital, color='#4CAF50', alpha=0.1)
        ax1.fill_between(data['date'].values, capital, eq, where=eq < capital, color='#F44336', alpha=0.1)
        ax1.axhline(y=capital, color='gray', linestyle='--', alpha=0.3)
        ax1.set_ylabel('Equity', color='white')
        ax1.tick_params(colors='white')
        ax1.grid(True, alpha=0.15)
        ax1.set_title(f'Net: {net_pct:+.2f}% | {total} trades | {wr:.0f}% WR | PF {pf:.2f} | DD {dd:.1f}%', fontsize=10, color='#aaa')

        ax2 = axes[1]
        ax2.set_facecolor('#1a1a2e')
        if total > 0:
            colors = ['#4CAF50' if r == 'WIN' else '#F44336' if r == 'LOSS' else '#FFC107' for r in tdf['result']]
            ax2.bar(range(total), tdf['pnl_pct'], color=colors, alpha=0.7, width=0.8)
            ax2.axhline(y=0, color='gray', linestyle='-', alpha=0.3)
        ax2.set_ylabel('PnL %', color='white')
        ax2.tick_params(colors='white')
        ax2.grid(True, alpha=0.15)

        plt.tight_layout()
        buf = BytesIO()
        plt.savefig(buf, format='png', dpi=100, bbox_inches='tight', facecolor='#1a1a2e')
        buf.seek(0)
        chart_b64 = base64.b64encode(buf.read()).decode('utf-8')
        plt.close()

        # Trade breakdown by type
        type_html = ""
        for et in tdf['type'].unique():
            sub = tdf[tdf['type'] == et]
            ewr = (sub['result'] == 'WIN').sum() / len(sub) * 100 if len(sub) > 0 else 0
            cap_used = sub['capital_deployed'].sum() if 'capital_deployed' in sub.columns else 0
            type_html += f"<span class='badge'>{et}: {len(sub)} trades, est ₹{cap_used:,.0f} used, {ewr:.0f}% WR, avg {sub['pnl_pct'].mean():+.3f}%</span> "

        # Exit reason breakdown
        if 'exit_reason' in tdf.columns:
            exit_html = ""
            for er in tdf['exit_reason'].unique():
                sub = tdf[tdf['exit_reason'] == er]
                exit_html += f"<span class='badge exit'>{er}: {len(sub)}</span> "
        else:
            exit_html = ""

        # Trade log table
        trade_log = ""
        for _, t in tdf.iterrows():
            clr = '#4CAF50' if t['result'] == 'WIN' else '#F44336' if t['result'] == 'LOSS' else '#FFC107'
            er = t.get('exit_reason', '')
            cap_used = float(t.get('capital_deployed', 0) or 0)
            risk_budget = float(t.get('risk_budget', 0) or 0)
            money = float(t.get('dollar_pnl', t.get('pnl', 0)) or 0)
            trade_log += f"<tr><td>{t['entry_date']}</td><td>{t['exit_date']}</td><td>{t['type']}</td><td>{t['dir']}</td><td>{t['entry']:.2f}</td><td>{t['exit']:.2f}</td><td>₹{cap_used:,.0f}</td><td>₹{risk_budget:,.0f}</td><td style='color:{clr};font-weight:bold'>₹{money:+,.0f} / {t['pnl_pct']:+.3f}%</td><td style='color:{clr}'>{t['result']}</td><td>{t['score']:.0f}</td><td>{t['conf']}</td><td>{t['bars']}</td><td>{er}</td></tr>"

        charts_html += f"""
        <div class="instrument">
            <h2>{name}</h2>
            <img src="data:image/png;base64,{chart_b64}">
            <div style="margin:10px 0"><strong>Entry Types:</strong> {type_html}</div>
            <div style="margin:10px 0"><strong>Exit Reasons:</strong> {exit_html}</div>
            <details><summary>Trade Log ({total} trades)</summary>
            <table><tr><th>Entry</th><th>Exit</th><th>Type</th><th>Dir</th><th>Entry ₹</th><th>Exit ₹</th><th>Est. Capital Used</th><th>Risk Budget</th><th>PnL</th><th>Result</th><th>Score</th><th>Conf</th><th>Bars</th><th>Exit</th></tr>
            {trade_log}</table></details>
        </div>"""

    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<title>UIMP V7 Fyers Backtest — Complete</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif
margin:0; padding:20px; background:#1a1a2e; color:#e0e0e0; }}
h1 {{ color:#64b5f6
border-bottom:2px solid #333; padding-bottom:10px; text-align:center; }}
h2 {{ color:#90caf9
margin-top:30px; border-left:4px solid #2196F3; padding-left:12px; }}
.summary {{ background:#16213e
border-radius:12px; padding:20px; margin:20px 0; }}
.summary table {{ width:100%
border-collapse:collapse; }}
.summary th {{ background:#0f3460
color:#64b5f6; padding:10px; text-align:center; }}
.summary td {{ padding:8px 10px
text-align:center; border-bottom:1px solid #333; }}
.instrument {{ background:#16213e
border-radius:12px; padding:20px; margin:20px 0; }}
.instrument img {{ width:100%
border-radius:8px; }}
table {{ width:100%
border-collapse:collapse; margin:10px 0; font-size:12px; }}
th {{ background:#0f3460
color:#64b5f6; padding:6px; text-align:left; }}
td {{ padding:5px 6px
border-bottom:1px solid #222; }}
tr:hover {{ background:#1a2744
}}
details {{ margin-top:10px
}}
summary {{ cursor:pointer
color:#64b5f6; font-weight:bold; padding:8px; background:#0f3460; border-radius:6px; }}
.badge {{ display:inline-block
background:#0f3460; padding:4px 10px; border-radius:12px; margin:2px; font-size:12px; }}
.badge.exit {{ background:#1a3050
}}
.footer {{ text-align:center
color:#555; margin-top:30px; font-size:12px; }}
.features {{ background:#16213e
border-radius:12px; padding:15px; margin:10px 0; font-size:13px; }}
.features span {{ display:inline-block
background:#0f3460; padding:3px 8px; border-radius:8px; margin:2px; font-size:11px; }}
</style></head><body>
<h1>UIMP V7 — Fyers Backtest Report (Complete)</h1>
<p style="text-align:center;color:#888">5-min | 1 Year | Capital: {capital:,.0f} | Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}</p>

<div class="features">
<strong>Features:</strong>
<span>TL Break</span> <span>Zone Pull (OB+FVG)</span> <span>Retest</span> <span>Momentum Entry</span>
<span>Hybrid HTF Gate</span> <span>Smart Cooldown</span> <span>Bias Lock</span> <span>Daily Loss Pause</span>
<span>Trailing Stop + ST</span> <span>Session Filter (IST)</span> <span>Expiry Block</span>
<span>Anti-Momentum</span> <span>Stale Exit</span> <span>Session Auto-Close</span> <span>Exhaustion Exit</span>
<span>Profile ATR (MCX)</span> <span>Vol-Adaptive TP</span> <span>RSI Divergence</span>
</div>

<div class="summary">
<h2 style="margin-top:0;border:none">Summary</h2>
<table>
<tr><th>Instrument</th><th>Trades</th><th>Win Rate</th><th>Net P&L</th><th>PF</th><th>Max DD</th><th>Final Equity</th><th>Avg Bars</th></tr>
{summary_rows}
</table>
</div>

{charts_html}

<div class="footer">UIMP V7 Momentum Pro — Complete Backtest | All 4 Entry Types | {datetime.now().year}</div>
</body></html>"""

    with open(output_path, 'w') as f:
        f.write(html)
    print(f"\n  Report saved: {output_path}")


def print_stats(name, trades, equity_curve, capital):
    if not trades:
        print(f"\n  {name}: No trades")
        return
    tdf = pd.DataFrame(trades)
    total = len(tdf)
    wins = (tdf['result'] == 'WIN').sum()
    wr = wins / total * 100
    net = (equity_curve[-1] / capital - 1) * 100
    peak = np.maximum.accumulate(equity_curve)
    dd = ((equity_curve - peak) / peak * 100).min()
    money_pnl = pd.to_numeric(
        tdf.get('dollar_pnl', tdf.get('pnl', pd.Series([0] * len(tdf)))),
        errors='coerce'
    ).fillna(0)
    gp = money_pnl[money_pnl > 0].sum()
    gl = abs(money_pnl[money_pnl < 0].sum())
    pf = gp / gl if gl > 0 else 0

    types = {}
    for et in tdf['type'].unique():
        types[et] = len(tdf[tdf['type'] == et])
    type_str = " ".join(f"{k}:{v}" for k, v in types.items())

    print(f"  {name:12s}  {total:3d} trades  {wr:5.1f}% WR  {net:+8.2f}%  PF {pf:5.2f}  DD {dd:6.2f}%  [{type_str}]")


# ============================================================================
# MAIN
# ============================================================================

def main():
    parser = argparse.ArgumentParser(description='UIMP V7 Fyers Backtester — Complete')
    parser.add_argument('--app-id', type=str, help='Fyers app_id')
    parser.add_argument('--secret', type=str, help='Fyers secret_key')
    parser.add_argument('--token', type=str, help='Pre-existing access token')
    parser.add_argument('--capital', type=float, default=100000, help='Starting capital')
    parser.add_argument('--risk', type=float, default=1.5, help='Risk per trade %%')
    parser.add_argument('--output', type=str, default='uimp_v7_fyers_report.html', help='Output file')
    parser.add_argument('--days', type=int, default=365, help='Days of history')
    parser.add_argument('--instruments', type=str, default=None, help='Comma-separated: NIFTY,BANKNIFTY,SENSEX,CRUDEOIL')
    args = parser.parse_args()

    print("\n" + "="*60)
    print("  UIMP V7 — FYERS BACKTESTER (Complete Edition)")
    print("  All 4 Entry Types | Full V7 Logic")
    print("="*60)

    if not FYERS_AVAILABLE:
        print("\n  Fyers API not installed.")
        print("  Run: pip install fyers-apiv3")
        sys.exit(1)

    config = load_config()
    app_id = args.app_id or config.get('app_id')
    secret_key = args.secret or config.get('secret_key')

    redirect_uri = config.get('redirect_uri', DEFAULT_REDIRECT_URI)

    if not app_id:
        print("\n  First-time setup: Enter Fyers API credentials")
        print("  (Get from https://myapi.fyers.in/dashboard)\n")
        app_id = input("  App ID (e.g. ABCD1234-100): ").strip()
        secret_key = input("  Secret Key: ").strip()
        redirect_uri = input(f"  Redirect URL [{DEFAULT_REDIRECT_URI}]: ").strip() or DEFAULT_REDIRECT_URI
        save_config({'app_id': app_id, 'secret_key': secret_key, 'redirect_uri': redirect_uri})
        print("  Credentials saved.\n")
    elif not secret_key:
        secret_key = input("  Secret Key: ").strip()
        config['secret_key'] = secret_key
        save_config(config)

    access_token = args.token or load_token()
    if not access_token:
        access_token = fyers_login(app_id, secret_key, redirect_uri)

    fyers = fyersModel.FyersModel(
        client_id=app_id, is_async=False,
        token=access_token, log_path=""
    )

    profile = fyers.get_profile()
    if profile.get('code') == 200 or profile.get('s') == 'ok':
        name = profile.get('data', {}).get('name', 'User')
        print(f"\n  Connected as: {name}")
    else:
        print(f"\n  Warning: Profile check: {profile}")
        print("  Continuing...\n")

    # Select instruments
    if args.instruments:
        inst_list = {k: INSTRUMENTS[k] for k in args.instruments.upper().split(',') if k in INSTRUMENTS}
    else:
        inst_list = INSTRUMENTS

    # Fetch data
    all_data = {}
    for inst_name, symbol in inst_list.items():
        df = fetch_historical_data(fyers, symbol, days_back=args.days, interval="5")
        if df is not None and len(df) > 100:
            all_data[inst_name] = df
        else:
            print(f"  Skipping {inst_name} — insufficient data")

    if not all_data:
        print("\n  ERROR: No data fetched. Check Fyers subscription.")
        sys.exit(1)

    # Run backtests
    print("\n" + "="*60)
    print("  RUNNING BACKTESTS (All 4 Entry Types)")
    print("="*60)

    all_results = {}
    for inst_name, df in all_data.items():
        print(f"\n  Backtesting {inst_name} ({len(df)} bars)...")
        trades, equity, data, learn_info = run_backtest(df, inst_name=inst_name,
                                             capital=args.capital, risk_pct=args.risk)
        all_results[inst_name] = (trades, equity, data)
        if learn_info.get('learning_approvals', 0) > 0 or learn_info.get('learning_blocks', 0) > 0:
            print(f"    Learning: {learn_info['learning_approvals']} trades learned, {learn_info['learning_blocks']} signals blocked")
        print_stats(inst_name, trades, equity, args.capital)

    # Generate report
    print("\n" + "="*60)
    print("  GENERATING REPORT")
    print("="*60)
    generate_combined_report(all_results, args.capital, args.output)

    print(f"\n  Open {args.output} in your browser to see the full report.")
    print("="*60 + "\n")


if __name__ == '__main__':
    main()
