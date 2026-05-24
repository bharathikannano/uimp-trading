"""
Strategy filters — production-grade strategy guardrails for Indian options.

Pure functions only — no Streamlit, no Fyers, no I/O. Easy to unit-test, easy to
wire into both the backtest engine and the live trader.

Every filter is **opt-in** through a single `params` dict; defaults preserve
existing behavior so a config that doesn't set any flag is byte-identical to
the pre-filter codebase. This is critical for backtest/live parity.

Flags:
    Time-of-day
      tod_block_opening_min     (int, default 0)  — skip first N minutes after open
        RECOMMENDED: 15 (first 15 min have ~30-40% lower WR)
      tod_block_last_min        (int, default 0)  — skip last N minutes before force-close
        RECOMMENDED: 10
      tod_block_lunch           (bool, default False) — skip 11:30–13:30 IST window
      tod_lunch_start_hhmm      (int, default 1130)
      tod_lunch_end_hhmm        (int, default 1330)

    Loss-streak escalation
      loss_cooldown_escalation  (bool, default False)
      loss_cooldown_base_bars   (int, default 3)
      loss_cooldown_step_bars   (int, default 3)
      loss_cooldown_cap_bars    (int, default 24)  — never lock out more than this
      use_filter_cooldown_only  (bool, default False) — when True, filter replaces
        the engine's built-in cooldown rather than stacking on top of it (FIX 16.2)

    Win-streak greed protection
      winstreak_size_reduction  (bool, default False)
      winstreak_trigger         (int, default 4)   — after N wins in a row, shrink size
      winstreak_size_pct        (float, default 0.5) — multiplier (e.g. 0.5 = half lots)

    Score-weighted sizing
      score_weighted_sizing     (bool, default False)
      score_full_size_at        (float, default 70.0) — score where full size unlocked
      score_min_size_pct        (float, default 0.6) — floor when score == min_score

    Multi-bar confirmation
      multibar_confirm          (bool, default False)
      multibar_confirm_n        (int, default 2)

PRESETS (use via get_preset_params):
  'conservative' — tod_block_opening_min=15, tod_block_last_min=10,
                   loss_cooldown_escalation=True, score_weighted_sizing=True
  'aggressive'   — tod_block_opening_min=5, tod_block_last_min=5,
                   loss_cooldown_escalation=False, score_weighted_sizing=False
"""

from typing import Tuple

__all__ = [
    "get_preset_params",
    "is_entry_time_allowed",
    "loss_cooldown_bars",
    "winstreak_size_multiplier",
    "score_size_multiplier",
    "multibar_confirmed",
    "evaluate_entry_filters",
    "get_regime_threshold",
    "sweep_quality_score",
    "theta_exit_bars",
    "is_gap_open",
    "check_correlation_limit",
]


# =============================================================================
# Presets
# =============================================================================

_PRESETS = {
    # FIX 16.1: Production-safe defaults — first 15min have ~30-40% lower WR
    'conservative': {
        'tod_block_opening_min': 15,
        'tod_block_last_min': 10,
        'tod_block_lunch': False,
        'loss_cooldown_escalation': True,
        'loss_cooldown_base_bars': 5,
        'loss_cooldown_step_bars': 3,
        'loss_cooldown_cap_bars': 20,
        'use_filter_cooldown_only': True,
        'score_weighted_sizing': True,
        'score_full_size_at': 70.0,
        'score_min_size_pct': 0.6,
        'multibar_confirm': True,
        'multibar_confirm_n': 2,
    },
    'aggressive': {
        'tod_block_opening_min': 5,
        'tod_block_last_min': 5,
        'tod_block_lunch': False,
        'loss_cooldown_escalation': False,
        'score_weighted_sizing': False,
        'multibar_confirm': False,
    },
}


def get_preset_params(name: str) -> dict:
    """Return a copy of a named preset params dict. Use 'conservative' for production."""
    return dict(_PRESETS.get(name, {}))


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _hhmm_to_minutes(hhmm: int) -> int:
    """Convert IST HHMM (e.g. 935 → 575 min after midnight)."""
    hhmm = int(hhmm or 0)
    return (hhmm // 100) * 60 + (hhmm % 100)


# ─────────────────────────────────────────────────────────────────────────────
# 1) Time-of-day filter
# ─────────────────────────────────────────────────────────────────────────────

def is_entry_time_allowed(
    now_hhmm: int,
    session_start_hhmm: int,
    force_close_hhmm: int,
    params: dict | None = None,
) -> Tuple[bool, str]:
    """Return (allowed, reason). reason is empty when allowed.

    Examples:
        >>> is_entry_time_allowed(920, 915, 1510, {'tod_block_opening_min': 15})
        (False, 'within first 15 min after open (920 < 930)')
        >>> is_entry_time_allowed(1505, 915, 1510, {'tod_block_last_min': 10})
        (False, 'within last 10 min of session')
        >>> is_entry_time_allowed(1200, 915, 1510, {'tod_block_lunch': True})
        (False, 'inside lunch lull 1130–1330')
        >>> is_entry_time_allowed(1000, 915, 1510, {})
        (True, '')
    """
    p = params or {}
    now_m = _hhmm_to_minutes(now_hhmm)
    start_m = _hhmm_to_minutes(session_start_hhmm)
    close_m = _hhmm_to_minutes(force_close_hhmm)

    # Opening volatility block
    open_block = int(p.get('tod_block_opening_min', 0) or 0)
    if open_block > 0 and now_m < start_m + open_block:
        return False, f"within first {open_block} min after open ({now_hhmm} < {session_start_hhmm + open_block:04d})"

    # Last-minutes block (no new entries near close)
    last_block = int(p.get('tod_block_last_min', 0) or 0)
    if last_block > 0 and now_m >= close_m - last_block:
        return False, f"within last {last_block} min of session"

    # Lunch lull (default 11:30–13:30 IST)
    if bool(p.get('tod_block_lunch', False)):
        l_start = _hhmm_to_minutes(int(p.get('tod_lunch_start_hhmm', 1130)))
        l_end = _hhmm_to_minutes(int(p.get('tod_lunch_end_hhmm', 1330)))
        if l_start <= now_m < l_end:
            return False, (f"inside lunch lull "
                            f"{int(p.get('tod_lunch_start_hhmm', 1130)):04d}–"
                            f"{int(p.get('tod_lunch_end_hhmm', 1330)):04d}")

    return True, ""


# ─────────────────────────────────────────────────────────────────────────────
# 2) Loss-streak escalating cooldown
# ─────────────────────────────────────────────────────────────────────────────

def loss_cooldown_bars(consec_losses: int, params: dict | None = None) -> int:
    """Compute cooldown bars after a loss. Returns 0 if escalation is off.
    Caps at `loss_cooldown_cap_bars` (default 24 ≈ 2 hours on 5-min candles).
    """
    p = params or {}
    if not bool(p.get('loss_cooldown_escalation', False)):
        return 0
    if consec_losses <= 0:
        return 0
    base = int(p.get('loss_cooldown_base_bars', 3))
    step = int(p.get('loss_cooldown_step_bars', 3))
    cap = int(p.get('loss_cooldown_cap_bars', 24))
    bars = base + step * (consec_losses - 1)
    return max(0, min(cap, bars))


# ─────────────────────────────────────────────────────────────────────────────
# 3) Win-streak greed protection (shrink size after N consecutive wins)
# ─────────────────────────────────────────────────────────────────────────────

def winstreak_size_multiplier(consec_wins: int, params: dict | None = None) -> float:
    """Returns a position-size multiplier (1.0 = unchanged).
    Defaults to 1.0 when the feature is off. The user explicitly opts in.
    """
    p = params or {}
    if not bool(p.get('winstreak_size_reduction', False)):
        return 1.0
    trigger = int(p.get('winstreak_trigger', 4))
    mult = float(p.get('winstreak_size_pct', 0.5))
    if consec_wins >= trigger:
        return max(0.1, min(1.0, mult))
    return 1.0


# ─────────────────────────────────────────────────────────────────────────────
# 4) Score-weighted position sizing
# ─────────────────────────────────────────────────────────────────────────────

def score_size_multiplier(score: float, min_score: float,
                            params: dict | None = None) -> float:
    """Linear ramp: at `min_score` → returns `score_min_size_pct` (e.g. 0.6).
    At `score_full_size_at` → returns 1.0. Above → still 1.0.
    Off → always 1.0.
    """
    p = params or {}
    if not bool(p.get('score_weighted_sizing', False)):
        return 1.0
    full_at = float(p.get('score_full_size_at', 70.0))
    floor_pct = float(p.get('score_min_size_pct', 0.6))
    s = float(score or 0)
    ms = float(min_score or 0)
    if s >= full_at:
        return 1.0
    if s <= ms:
        return max(0.1, min(1.0, floor_pct))
    # Linear interpolate between (ms, floor_pct) and (full_at, 1.0)
    span = max(1e-9, full_at - ms)
    pct = floor_pct + (1.0 - floor_pct) * (s - ms) / span
    return max(0.1, min(1.0, pct))


# ─────────────────────────────────────────────────────────────────────────────
# 5) Multi-bar confirmation — require N consecutive bars agreeing on direction
# ─────────────────────────────────────────────────────────────────────────────

def multibar_confirmed(direction_history: list, direction: int,
                         params: dict | None = None) -> bool:
    """Returns True if the last N entries in `direction_history` all equal
    `direction` (or feature is off). `direction` is +1 for LONG, -1 for SHORT.
    `direction_history` should be the most-recent first or last-N-bars list of
    candle directions: +1 (close > open), -1 (close < open), 0 (doji).

    FIX 16.3: Use direction_history[-(n+1):-1] to EXCLUDE the current bar from
    the confirmation window. Previously, direction_history[-n:] included the current
    bar being evaluated, creating a circular self-confirmation dependency.
    """
    p = params or {}
    if not bool(p.get('multibar_confirm', False)):
        return True
    n = int(p.get('multibar_confirm_n', 2))
    if n <= 1:
        return True
    if not direction_history or len(direction_history) < n + 1:
        # Not enough history to exclude current bar — treat as unconfirmed
        return False
    # Exclude last entry (current bar) and look at the n bars before it
    recent = list(direction_history[-(n + 1):-1])
    return all(d == direction for d in recent)


# ─────────────────────────────────────────────────────────────────────────────
# Aggregate decision helper — the one entry point a caller actually needs.
# ─────────────────────────────────────────────────────────────────────────────

def evaluate_entry_filters(
    now_hhmm: int,
    session_start_hhmm: int,
    force_close_hhmm: int,
    consec_losses: int,
    consec_wins: int,
    score: float,
    min_score: float,
    direction: int,
    direction_history: list,
    bars_since_last_exit: int,
    params: dict | None = None,
) -> dict:
    """One-shot evaluation of all five filters. Returns:
        {
          'allowed': bool,                    # overall gate
          'blocks': [reason, …],              # why blocked (may be empty)
          'size_multiplier': float,           # 0.1..1.0 — combine score+winstreak
          'forced_cooldown_bars': int,        # 0 if no extra cooldown
          'use_filter_cooldown_only': bool,   # FIX 16.2: if True, engine should zero its own cooldown
        }
    The caller decides whether to honor `forced_cooldown_bars` (the trader
    already has its own cooldown, this is *additional* loss-streak escalation
    unless use_filter_cooldown_only=True, in which case it replaces the engine's).
    """
    p = params or {}
    blocks = []

    # 1. Time-of-day
    tod_ok, tod_reason = is_entry_time_allowed(
        now_hhmm, session_start_hhmm, force_close_hhmm, p
    )
    if not tod_ok:
        blocks.append(f"time-of-day: {tod_reason}")

    # 2. Loss-streak cooldown (additional to trader's own cooldown, or replacement)
    cd_bars = loss_cooldown_bars(consec_losses, p)
    if cd_bars > 0 and bars_since_last_exit < cd_bars:
        blocks.append(f"loss-streak cooldown {cd_bars} bars (only {bars_since_last_exit} elapsed)")

    # 3. Multi-bar confirmation
    if not multibar_confirmed(direction_history, direction, p):
        n = int(p.get('multibar_confirm_n', 2))
        blocks.append(f"need {n} bars of {('LONG' if direction > 0 else 'SHORT')} confirmation")

    # 4 + 5. Size multipliers combine (winstreak × score)
    ws_mult = winstreak_size_multiplier(consec_wins, p)
    sc_mult = score_size_multiplier(score, min_score, p)
    size_mult = max(0.1, min(1.0, ws_mult * sc_mult))

    return {
        'allowed': len(blocks) == 0,
        'blocks': blocks,
        'size_multiplier': round(size_mult, 3),
        'forced_cooldown_bars': cd_bars,
        'use_filter_cooldown_only': bool(p.get('use_filter_cooldown_only', False)),
        'winstreak_mult': round(ws_mult, 3),
        'score_mult': round(sc_mult, 3),
    }


# ─────────────────────────────────────────────────────────────────────────────
# 6) Regime-adaptive score threshold
# ─────────────────────────────────────────────────────────────────────────────

def get_regime_threshold(regime: str, params: dict | None = None) -> int:
    """Return the minimum confidence score threshold for the given regime.

    APEX v5.0 Section 6: Thresholds adjust to regime signal quality.
    Trending regimes have cleaner signals (lower threshold), while
    range/event regimes have more noise (higher threshold).
    """
    p = params or {}
    regime_upper = (regime or '').upper().replace(' ', '_').replace('-', '_')

    if regime_upper in ('TRENDING', 'TRENDING_BULL', 'TRENDING_BEAR'):
        return int(p.get('regime_threshold_trending', 68))
    elif regime_upper in ('BREAKOUT', 'BREAKDOWN'):
        return int(p.get('regime_threshold_breakout', 75))
    elif regime_upper in ('RANGE_LOW_VOL', 'RANGE_LOW', 'RANGING'):
        return int(p.get('regime_threshold_range_low_vol', 80))
    elif regime_upper in ('RANGE_HIGH_VOL', 'RANGE_HIGH'):
        return int(p.get('regime_threshold_range_high_vol', 82))
    elif regime_upper in ('EVENT', 'EXPIRY', 'EVENT_EXPIRY'):
        return int(p.get('regime_threshold_event', 85))
    else:
        # Default fallback
        return int(p.get('min_score', 50))


# ─────────────────────────────────────────────────────────────────────────────
# 7) Sweep quality tier scoring
# ─────────────────────────────────────────────────────────────────────────────

def sweep_quality_score(wick_ratio: float, params: dict | None = None) -> int:
    """Score a liquidity sweep based on wick quality tier.

    APEX v5.0 Section 7:
      Tier 1 (7 pts): wick > 50%, strong body, multi-level sweep
      Tier 2 (5 pts): wick 30-50%, decent body
      Tier 3 (3 pts): wick 20-30%, marginal quality
      Invalid (0 pts): wick < 20%
    """
    p = params or {}
    t1 = float(p.get('sweep_tier1_wick_min', 0.50))
    t2 = float(p.get('sweep_tier2_wick_min', 0.30))
    t3 = float(p.get('sweep_tier3_wick_min', 0.20))

    if wick_ratio >= t1:
        return 7
    elif wick_ratio >= t2:
        return 5
    elif wick_ratio >= t3:
        return 3
    else:
        return 0


# ─────────────────────────────────────────────────────────────────────────────
# 8) DTE-adaptive theta timer
# ─────────────────────────────────────────────────────────────────────────────

def theta_exit_bars(dte: int, params: dict | None = None) -> int:
    """Return the number of bars before theta-based forced exit.

    APEX v5.0 Section 16:
      DTE >= 3: No theta timer (return 0 = disabled)
      DTE = 2:  75 minutes = 15 bars on 5m chart
      DTE = 1:  45 minutes = 9 bars on 5m chart
      DTE = 0:  Should not be buying (return 0)
    """
    p = params or {}
    if dte >= 3 or dte <= 0:
        return 0  # Disabled
    elif dte == 2:
        return int(p.get('theta_exit_bars_dte2', 15))
    else:  # dte == 1
        return int(p.get('theta_exit_bars_dte1', 9))


# ─────────────────────────────────────────────────────────────────────────────
# 9) Gap open detection
# ─────────────────────────────────────────────────────────────────────────────

def is_gap_open(open_price: float, prev_close: float, params: dict | None = None) -> tuple:
    """Detect if the current bar represents a gap open.

    APEX v5.0 Section 5 — Gap Open Handling:
      Gap > 1%: Invalidate prior-day SMC levels, wait 6 bars
      Gap > 2%: No directional trades for 45 minutes

    Returns (is_gap, gap_pct, severity):
      severity: 'none', 'caution' (1-2%), 'extreme' (>2%)
    """
    p = params or {}
    threshold = float(p.get('gap_invalidation_pct', 1.0))

    if prev_close <= 0:
        return (False, 0.0, 'none')

    gap_pct = abs(open_price - prev_close) / prev_close * 100

    if gap_pct >= 2.0:
        return (True, gap_pct, 'extreme')
    elif gap_pct >= threshold:
        return (True, gap_pct, 'caution')
    else:
        return (False, gap_pct, 'none')


# ─────────────────────────────────────────────────────────────────────────────
# 10) Correlation check for simultaneous positions
# ─────────────────────────────────────────────────────────────────────────────

def check_correlation_limit(
    current_instrument: str,
    open_positions: list,
    params: dict | None = None,
) -> tuple:
    """Check if opening a new position violates the correlation limit.

    APEX v5.0 Section 4:
      BankNifty + Nifty + FinNifty are 80%+ correlated.
      Max 2 of the 3 correlated indices simultaneously.
      MidcapNifty is sufficiently decorrelated to count separately.

    Returns (allowed, reason):
      allowed: True if position can be opened
      reason: explanation if blocked
    """
    p = params or {}
    correlated = set(p.get('correlated_indices', ['NIFTY', 'BANKNIFTY', 'FINNIFTY']))
    max_corr = int(p.get('max_correlated_positions', 2))

    if current_instrument not in correlated:
        return (True, '')

    # Count how many correlated positions are already open
    corr_count = sum(1 for pos in open_positions if pos in correlated)

    if corr_count >= max_corr:
        return (False, f"correlation limit: {corr_count}/{max_corr} correlated indices already open ({', '.join(p for p in open_positions if p in correlated)})")

    return (True, '')
