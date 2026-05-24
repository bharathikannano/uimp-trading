"""Shared constants and utilities for the UIMP platform.

This module extracts constants that are shared between the backtesting engine
and the live trading engine, breaking potential circular imports and providing
a single source of truth for instrument metadata, session times, and default
trading parameters.
"""

from uimp.common.config import (
    load_config,
    save_config,
    load_token,
    save_token,
    atomic_write_json,
)

# ============================================================================
# INSTRUMENT METADATA
# ============================================================================
# Canonical instrument definitions — lot sizes, strike gaps, expiry days, etc.
# Cross-check at: NSE F&O contract specifications / BSE derivatives circular.
# NIFTY moved 25 → 50 → 75; BANKNIFTY 15 → 25 → 30 → 35; SENSEX 10 → 20.

INSTRUMENTS = {
    "NIFTY": {
        "spot_symbol": "NSE:NIFTY50-INDEX",
        "option_prefix": "NSE:NIFTY",
        "lot_size": 75,        # SEBI revision effective Nov 2024 (was 25)
        "strike_gap": 50,
        "expiry_day": 1,       # Tuesday (NSE moved weekly NIFTY expiry from Thu → Tue, 2025)
        "exchange": "NSE",
        "is_mcx": False,
        "mcx_base": None,
    },
    "BANKNIFTY": {
        "spot_symbol": "NSE:NIFTYBANK-INDEX",
        "option_prefix": "NSE:BANKNIFTY",
        "lot_size": 35,        # SEBI revision effective Apr 2025 (was 15 → 25 → 30 → 35)
        "strike_gap": 100,
        "expiry_day": 2,       # Wednesday (BANKNIFTY now monthly only as of 2024)
        "exchange": "NSE",
        "is_mcx": False,
        "mcx_base": None,
    },
    "FINNIFTY": {
        "spot_symbol": "NSE:FINNIFTY-INDEX",
        "option_prefix": "NSE:FINNIFTY",
        "lot_size": 65,        # 2025 contract spec
        "strike_gap": 50,
        "expiry_day": 1,       # Tuesday (consolidated weekly expiries)
        "exchange": "NSE",
        "is_mcx": False,
        "mcx_base": None,
    },
    "MIDCPNIFTY": {
        "spot_symbol": "NSE:MIDCPNIFTY-INDEX",
        "option_prefix": "NSE:MIDCPNIFTY",
        "lot_size": 140,       # 2025 contract spec
        "strike_gap": 25,
        "expiry_day": 0,       # Monday
        "exchange": "NSE",
        "is_mcx": False,
        "mcx_base": None,
    },
    "CRUDEOIL": {
        "spot_symbol": None,   # resolved dynamically
        "option_prefix": "MCX:CRUDEOIL",
        "lot_size": 100,
        "strike_gap": 50,
        "expiry_day": 3,
        "exchange": "MCX",
        "is_mcx": True,
        "mcx_base": "CRUDEOIL",
    },
    "NATURALGAS": {
        "spot_symbol": None,
        "option_prefix": "MCX:NATURALGAS",
        "lot_size": 1250,
        "strike_gap": 5,
        "expiry_day": 3,
        "exchange": "MCX",
        "is_mcx": True,
        "mcx_base": "NATURALGAS",
    },
    "CRUDEOILM": {
        "spot_symbol": None,
        "option_prefix": "MCX:CRUDEOILM",
        "lot_size": 10,
        "strike_gap": 50,
        "expiry_day": 3,
        "exchange": "MCX",
        "is_mcx": True,
        "mcx_base": "CRUDEOILM",
    },
    "NATGASM": {
        "spot_symbol": None,
        "option_prefix": "MCX:NATGASMINI",
        "lot_size": 250,
        "strike_gap": 5,
        "expiry_day": 3,
        "exchange": "MCX",
        "is_mcx": True,
        "mcx_base": "NATGASMINI",
    },
    "SENSEX": {
        "spot_symbol": "BSE:SENSEX-INDEX",
        "option_prefix": "BSE:SENSEX",
        "lot_size": 20,        # BSE revision effective Nov 2024 (was 10)
        "strike_gap": 100,
        "expiry_day": 3,       # Thursday (APEX v5.0 — consolidated from Friday in 2025)
        "exchange": "BSE",
        "is_mcx": False,
        "mcx_base": None,
    },
    "BANKEX": {
        "spot_symbol": "BSE:BANKEX-INDEX",
        "option_prefix": "BSE:BANKEX",
        "lot_size": 30,        # BSE contract spec
        "strike_gap": 100,
        "expiry_day": 0,       # Monday
        "exchange": "BSE",
        "is_mcx": False,
        "mcx_base": None,
    },
}

# ============================================================================
# SESSION TIMES (IST)
# ============================================================================

SESSION_TIMES = {
    "NSE": {
        "market_open": 915,
        "market_close": 1530,
        "session_close": 1515,    # auto-close positions
        "morning_start": 930,     # V9.4: no entry before 9:30
        "morning_end": 1515,      # V9.4: Full trading window 9:30-15:15, no chop zone block
        "aft_start": 1330,
        "aft_end": 1515,
        "chop_start": 9999,       # V9.4: disabled
        "chop_end": 9999,         # V9.4: disabled
    },
    "MCX": {
        "market_open": 900,
        "market_close": 2330,
        "session_close": 2320,    # auto-close positions
        "morning_start": 900,
        "morning_end": 1130,
        "aft_start": 1400,
        "aft_end": 2320,
        "chop_start": 1200,
        "chop_end": 1345,
    },
    "BSE": {
        "market_open": 915,
        "market_close": 1530,
        "session_close": 1515,
        "morning_start": 930,     # V9.4: no entry before 9:30
        "morning_end": 1515,      # V9.4: Full trading window 9:30-15:15, no chop zone block
        "aft_start": 1330,
        "aft_end": 1515,
        "chop_start": 9999,       # V9.4: disabled
        "chop_end": 9999,         # V9.4: disabled
    },
}

# ============================================================================
# DEFAULT TRADING PARAMETERS
# ============================================================================
# APEX-informed default parameters: precision-first, capital-protection first.

DEFAULT_PARAMS = {
    'sl_atr_mult': 2.0,        # V9.4: SL at 2× ATR — room for premium swings
    'tp1_mult': 2.0,           # V9.2: TP1 at 2R ≈ 5-8% option premium
    'tp2_mult': 3.0,           # V9.2: TP2 at 3R ≈ 10-15% option premium
    'max_mult': 4.5,           # V9.4: let winners run for 15-20%+ option gains
    'min_confluence': 3,       # APEX v5.0: 3+ confluence (allows ZONE PULL to fire)
    'min_conf_tl': 3,          # APEX v5.0: TL breaks need 3+ confirmation
    'min_score': 50,           # APEX v5.0: balanced — filters junk but allows quality setups
    'min_adx': 12,             # APEX v5.0: allow entries in moderate trends
    'max_daily_losses': 3,     # APEX v5.0: 3 losses = stop for day
    'stale_bars': 45,          # V9.4: was 35 — hold longer (45 bars = ~3.75 hours)
    'bias_lock_bars': 6,       # V9.4: was 8 — re-enter faster after exit
    'trail_atr_mult': 1.2,    # V9.2: tighter trail locks in more profit after TP2
    'trail_grace': 3,
    'risk_pct': 1.5,           # APEX hard cap per trade
    'capital': 100000,
    'lots': 1,
    'daily_loss_limit_pct': 2.0,
    'max_entry_drawdown_pct': 2.0,
    'max_circuit_breaker_pct': 5.0,
    'max_option_loss_pct': 20.0,
    'allow_estimated_option_ltp': False,
    'require_valid_option_quote': True,
    'max_option_quote_age_sec': 10,
    'blocked_entry_types': [],
    'entry_type_daily_loss_cap_default': 2,
    'entry_type_daily_loss_caps': {'ZONE PULL': 1},
    'entry_type_daily_loss_cap_pct': 1.0,
    'high_precision_mode': True,
    # APEX v5 guard: directional continuation plus VWAP reversion, with the
    # skill's adaptive regime thresholds deciding whether a setup is strong
    # enough for paper/live execution.
    'precision_entry_types': ['TL BREAK', 'MOM ENTRY', 'ZONE PULL'],
    'precision_regimes': ['TRENDING', 'BREAKOUT'],
    'precision_convictions': ['HIGH', 'EXTREME'],
    'precision_start_hhmm': 930,
    'precision_end_hhmm': 1515,
    'precision_mcx_start_hhmm': 900,
    'precision_mcx_end_hhmm': 2300,
    'precision_min_score': 50,
    'precision_min_conf': 4,
    'apex_profile_enabled': True,
    'apex_profile_version': 6,
    'apex_min_confidence': 72,
    'apex_zone_pull_min_confidence': 80,
    'apex_midday_min_score': 85,
    'apex_midday_size_mult': 0.5,
    'apex_regime_thresholds': {
        'TRENDING': 68,
        'BREAKOUT': 75,
        'RANGING': 80,
        'RANGE_LOW': 80,
        'VOLATILE': 82,
        'RANGE_HIGH': 82,
        'PRE_EXPIRY': 85,
        'EVENT': 85,
        'PANIC': 999,
    },
    'apex_vwap_reversion_enabled': True,
    'apex_vwap_deviation_pct': 0.5,
    'apex_avwap_enabled': True,
    'apex_volume_profile_enabled': True,
    'apex_premium_target_t1_pct': 5.0,
    'apex_premium_target_t2_pct': 10.0,
    'apex_premium_target_t3_pct': 25.0,
    'apex_loss_streak_cooldown': 3,
    'apex_vix_reduce_1': 15.0,
    'apex_vix_reduce_2': 18.0,
    'apex_vix_block': 20.0,
    'apex_min_dte_for_naked_buy': 3,
    'apex_delta_min': 0.40,
    'apex_delta_max': 0.60,
    'use_limit_entry_orders': True,
    'entry_limit_buffer_pct': 0.25,
    'no_new_entry_mins_before_close': 10,
    'backtest_oi_proxy_enabled': False,
    'oi_cache_ttl_sec': 1800,
    'require_pcr_validity': True,
    'reversal_guard_enabled': True,
    'reversal_guard_min_bars': 1,
    'reversal_guard_min_confirmations': 3,
    'reversal_guard_oi_score': 1.5,
    'reversal_guard_oi_ttl_sec': 300,
    'reversal_guard_require_oi': False,
    'reversal_guard_exit_at_loss': True,
    'oi_entry_veto_enabled': True,
    'oi_entry_veto_score': 1.5,
    'use_true_htf': True,
    'htf_resolution': '15',
    'htf_warmup_days': 12,
    'mandatory_anchor_veto': True,
    'allow_premium_sell_mode': False,
    'liquidity_check': True,
    'max_spread_pct': 3.0,
    'max_quote_age_sec': 10,
    'use_sl_limit_protection': True,
    'sl_limit_buffer_pct': 2.0,
    'theta_tp_floor_pct': 5.0,
    'theta_tp2_floor_pct': 10.0,
    'theta_sl_tighten': True,
    'theta_tighten_after_bars': 12,
    'theta_tighten_mult': 1.0,
    'cross_tf_consensus': True,
    'cross_tf_signal_ttl_sec': 180,
    'respect_available_funds': True,
    'fund_buffer_pct': 5.0,
    'trama_filter': False,     # V9.4: disabled — TRAMA too restrictive
    'rsi_guard': True,
    'tp_mode': 'premium_pct',
    'tp1_pct': 5.0,            # legacy capital-percent mode only
    'tp2_pct': 10.0,           # legacy capital-percent mode only
    'enable_market_ws': True,  # Prefer FYERS live ticks for quotes when connected
    'enable_order_ws': True,   # Subscribe to FYERS order/trade/position callbacks

    # ── APEX v5.0 additions ──────────────────────────────────────────────────

    # Regime-adaptive score thresholds (APEX v5.0 Section 6)
    'regime_threshold_trending': 68,
    'regime_threshold_breakout': 75,
    'regime_threshold_range_low_vol': 80,
    'regime_threshold_range_high_vol': 82,
    'regime_threshold_event': 85,
    'use_regime_thresholds': True,   # APEX v5.0: use regime-adaptive thresholds in live
    'candidate_audit_enabled': True,
    'option_chain_cache_ttl_sec': 180,
    'option_chain_error_cooldown_sec': 300,
    'historical_fetch_min_gap_ratio': 0.80,
    'historical_fetch_min_gap_sec': 0,
    'paper_missing_oi_penalty_only': True,
    'missing_oi_score_penalty': 6,
    'early_scout_enabled': True,
    'early_scout_paper_only': True,
    'early_scout_resolutions': ['1', '3'],
    'early_scout_min_score': 58,
    'early_scout_min_conf': 3,
    'early_scout_position_scale': 0.25,
    'early_scout_apex_min': 58,
    'range_scalp_enabled': True,
    'range_scalp_live_enabled': False,
    'range_scalp_entry_types': ['RETEST', 'EMA BOUNCE', 'VWAP REVERT'],
    'range_scalp_regimes': ['RANGING', 'RANGE_LOW', 'VOLATILE', 'RANGE_HIGH'],
    'range_scalp_min_score': 62,
    'range_scalp_min_conf': 4,
    'range_scalp_apex_min': 62,
    'range_scalp_position_scale': 0.35,
    'range_scalp_vwap_dev_pct': 0.25,

    # Sweep quality tiers (APEX v5.0 Section 7)
    'sweep_tier1_wick_min': 0.50,   # 7 pts
    'sweep_tier2_wick_min': 0.30,   # 5 pts
    'sweep_tier3_wick_min': 0.20,   # 3 pts

    # DTE-adaptive theta timer (APEX v5.0 Section 16)
    'theta_exit_bars_dte2': 15,     # 75 min on 5m bars
    'theta_exit_bars_dte1': 9,      # 45 min on 5m bars

    # Gap handling (APEX v5.0 Section 5)
    'gap_invalidation_pct': 1.0,    # Invalidate prior-day levels after 1% gap
    'gap_wait_bars': 6,             # Wait 6 bars after gap for new structure

    # Circuit breaker (APEX v5.0 Section 5)
    'circuit_breaker_cooldown_bars': 6,   # 30 min on 5m bars
    'circuit_breaker_size_mult': 0.5,     # Half size after circuit breaker

    # Correlation rule (APEX v5.0 Section 4)
    'correlated_indices': ['NIFTY', 'BANKNIFTY', 'FINNIFTY'],
    'max_correlated_positions': 2,

    # Slippage assumption (APEX v5.0 Section 3)
    'assumed_slippage_per_lot': 4.0,      # ₹4 round-trip on liquid strikes
    'illiquid_slippage_per_lot': 10.0,

    # Score normalization (APEX v5.0 Section 13)
    'max_confidence_score': 100,    # Cap score at 100

    # VIX thresholds (APEX v5.0 Section 5)
    'vix_panic_threshold': 20.0,
    'vix_high_threshold': 18.0,
    'vix_elevated_threshold': 15.0,

    # USD/INR threshold (APEX v5.0 Section 5)
    'usdinr_caution_threshold': 86.5,
}

# ============================================================================
# PROFILE ATR MULTIPLIERS
# ============================================================================
# Per-instrument ATR scaling factors for position sizing and stop-loss adjustment.

PROFILE_ATR_MULT = {
    "NIFTY": 1.0, "BANKNIFTY": 1.3, "FINNIFTY": 1.1, "MIDCPNIFTY": 1.2,
    "SENSEX": 1.0, "BANKEX": 1.3,
    "CRUDEOIL": 1.5, "NATURALGAS": 1.8,
    "CRUDEOILM": 1.5, "NATGASM": 1.8,
}

__all__ = [
    "INSTRUMENTS",
    "SESSION_TIMES",
    "DEFAULT_PARAMS",
    "PROFILE_ATR_MULT",
    "load_config",
    "save_config",
    "load_token",
    "save_token",
    "atomic_write_json",
]
