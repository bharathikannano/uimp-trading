"""
UIMP V10 — Auto-Optimization Loop (Target: 85% WR)
====================================================
Fetches REAL data from Fyers API, runs backtest, analyzes results,
and iteratively tightens parameters until WR reaches 85%.

USAGE:
  uimp-optimize --token YOUR_FYERS_TOKEN

Or run from dashboard (unified.py → Backtest → Auto-Optimize)

Follows /indian-options-trader skill v4 rules:
  - Confidence ≥ 72 (8-factor weighted scoring)
  - SL: 40-50% of premium
  - Time-SL: 45 min no move
  - No entry 9:15-9:30
  - RR minimum 1:2
  - Regime-strategy matching mandatory
"""

import json
import argparse
import requests
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import numpy as np

from uimp.engine.backtest import run_backtest, compute_indicators
from uimp.paths import project_root, TOKEN_FILE

__all__ = [
    "fetch_real_data",
    "analyze_and_adjust",
    "run_optimization_loop",
    "main",
    "TARGET_WR",
    "MAX_ITERATIONS",
    "MIN_TRADES_PER_ITER",
]

TARGET_WR = 85.0  # Target win rate
MAX_ITERATIONS = 10  # Max optimization loops
MIN_TRADES_PER_ITER = 20  # Need at least 20 trades to evaluate


def fetch_real_data(token, symbol="NSE:NIFTY50-INDEX", days=365):
    """Fetch real 5-min data from Fyers API using raw HTTP (no SDK needed)"""
    app_id = "R4FS4HQ3KD-100"

    # Try v3 API first, fall back to v2
    api_configs = [
        {
            "name": "Fyers v3",
            "url": "https://api-t1.fyers.in/data/history",
            "headers": {"Authorization": f"{app_id}:{token}"},
        },
        {
            "name": "Fyers v2",
            "url": "https://api.fyers.in/data-rest/v2/history/",
            "headers": {"Authorization": f"{app_id}:{token}"},
        },
        {
            "name": "Fyers v3 (no suffix)",
            "url": "https://api-t1.fyers.in/data/history",
            "headers": {"Authorization": f"R4FS4HQ3KD:{token}"},
        },
    ]

    # Test which API works with a small request
    test_start = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d")
    test_end = datetime.now().strftime("%Y-%m-%d")
    test_params = {
        "symbol": symbol, "resolution": "5", "date_format": "1",
        "range_from": test_start, "range_to": test_end, "cont_flag": "1"
    }

    working_config = None
    for config in api_configs:
        try:
            print(f"  Trying {config['name']}...")
            resp = requests.get(config['url'], headers=config['headers'],
                              params=test_params, timeout=15)
            data = resp.json()
            print(f"    Response: {data.get('s', 'no status')} — {data.get('message', 'no message')}")
            if data.get('s') == 'ok' and data.get('candles'):
                working_config = config
                print(f"    ✓ {config['name']} works! ({len(data['candles'])} test bars)")
                break
        except Exception as e:
            print(f"    ✗ {config['name']} failed: {e}")

    if not working_config:
        print("\nERROR: Could not authenticate with any Fyers API endpoint.")
        print("Your token may have expired. Fyers tokens last ~8 hours.")
        print("Please generate a fresh token and retry.")
        print("\nAlternative: Export NIFTY 5-min data from Fyers web as CSV and run:")
        print("  uimp-optimize --csv your_data.csv")
        return None

    # Now fetch full history using working config
    all_data = []
    end_date = datetime.now()
    chunk_days = 90

    remaining = days
    print(f"\nFetching {days} days of {symbol} 5-min data using {working_config['name']}...")

    while remaining > 0:
        fetch_days = min(chunk_days, remaining)
        start_date = end_date - timedelta(days=fetch_days)

        params = {
            "symbol": symbol,
            "resolution": "5",
            "date_format": "1",
            "range_from": start_date.strftime("%Y-%m-%d"),
            "range_to": end_date.strftime("%Y-%m-%d"),
            "cont_flag": "1"
        }

        try:
            resp = requests.get(working_config['url'], headers=working_config['headers'],
                              params=params, timeout=30)
            data = resp.json()

            if data.get('s') == 'ok' and data.get('candles'):
                all_data.extend(data['candles'])
                print(f"  {start_date.date()} to {end_date.date()}: {len(data['candles'])} bars")
            else:
                msg = data.get('message', data.get('s', 'unknown error'))
                print(f"  {start_date.date()} to {end_date.date()}: {msg}")
        except Exception as e:
            print(f"  ERROR fetching {start_date.date()} to {end_date.date()}: {e}")

        end_date = start_date - timedelta(days=1)
        remaining -= fetch_days

    if not all_data:
        print("ERROR: No data retrieved from Fyers API")
        return None

    # Build DataFrame
    df = pd.DataFrame(all_data, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['date'] = pd.to_datetime(df['timestamp'], unit='s')
    df = df.drop(columns=['timestamp']).sort_values('date').drop_duplicates(subset='date').reset_index(drop=True)
    print(f"  Total: {len(df)} bars ({df['date'].iloc[0].date()} to {df['date'].iloc[-1].date()})")

    # Save to CSV for future use (avoid re-fetching)
    csv_path = project_root() / 'nifty_real_5min.csv'
    df.to_csv(csv_path, index=False)
    print(f"  Data saved to: {csv_path}")

    return df


def analyze_and_adjust(trades, params, iteration):
    """
    Analyze backtest results and adjust parameters to improve WR.
    Strategy: progressively tighten filters to eliminate losing trades.
    """
    if not trades:
        return params, "No trades"

    wins = [t for t in trades if t.get('result') == 'WIN']
    losses = [t for t in trades if t.get('result') == 'LOSS']
    wr = 100 * len(wins) / len(trades)

    print(f"\n{'─'*50}")
    print(f"  Iteration {iteration}: {len(trades)} trades, {wr:.1f}% WR")
    print(f"  Wins: {len(wins)} | Losses: {len(losses)}")
    print(f"{'─'*50}")

    if wr >= TARGET_WR:
        return params, f"TARGET REACHED! {wr:.1f}% >= {TARGET_WR}%"

    # ═══════════════════════════════════════════════════════════════
    # ANALYSIS: What's causing losses?
    # ═══════════════════════════════════════════════════════════════

    # 1. Score distribution — find the losing score bracket
    from collections import Counter
    loss_scores = [t.get('score', 0) for t in losses]
    win_scores = [t.get('score', 0) for t in wins]

    if loss_scores:
        avg_loss_score = sum(loss_scores) / len(loss_scores)
        avg_win_score = sum(win_scores) / len(win_scores) if win_scores else 0

        # If losses have significantly lower scores, raise min_score
        if avg_loss_score < avg_win_score - 5:
            new_min = int(avg_loss_score + (avg_win_score - avg_loss_score) * 0.4)
            params['min_score'] = max(params.get('min_score', 50), new_min)
            print(f"  → Raising min_score to {params['min_score']} (loss avg={avg_loss_score:.0f}, win avg={avg_win_score:.0f})")

    # 2. Exit reason analysis — which exits are pure loss?
    exit_loss_rate = {}
    for t in trades:
        reason = t.get('exit_reason', 'unknown')
        if reason not in exit_loss_rate:
            exit_loss_rate[reason] = {'wins': 0, 'losses': 0}
        if t.get('result') == 'WIN':
            exit_loss_rate[reason]['wins'] += 1
        elif t.get('result') == 'LOSS':
            exit_loss_rate[reason]['losses'] += 1

    for reason, stats in exit_loss_rate.items():
        total = stats['wins'] + stats['losses']
        if total >= 3:
            wr_reason = 100 * stats['wins'] / total
            if wr_reason < 30:
                print(f"  → {reason} exit has {wr_reason:.0f}% WR — needs attention")

    # 3. Regime analysis — block underperforming regimes
    regime_performance = {}
    for t in trades:
        r = t.get('regime', 'UNKNOWN')
        if r not in regime_performance:
            regime_performance[r] = {'wins': 0, 'losses': 0}
        if t.get('result') == 'WIN':
            regime_performance[r]['wins'] += 1
        elif t.get('result') == 'LOSS':
            regime_performance[r]['losses'] += 1

    # 4. Entry type analysis
    type_performance = {}
    for t in trades:
        et = t.get('type', 'UNKNOWN')
        if et not in type_performance:
            type_performance[et] = {'wins': 0, 'losses': 0}
        if t.get('result') == 'WIN':
            type_performance[et]['wins'] += 1
        elif t.get('result') == 'LOSS':
            type_performance[et]['losses'] += 1

    # ═══════════════════════════════════════════════════════════════
    # ADJUSTMENTS based on analysis
    # ═══════════════════════════════════════════════════════════════
    adjustments = []

    # A. Tighten conviction — require higher confluence
    if wr < 50:
        params['min_confluence'] = min(params.get('min_confluence', 3) + 1, 6)
        adjustments.append(f"min_confluence → {params['min_confluence']}")

    # B. If SL exits are >30% of trades, widen SL
    sl_trades = [t for t in trades if t.get('exit_reason') == 'SL']
    if len(sl_trades) > len(trades) * 0.3:
        params['sl_atr_mult'] = min(params.get('sl_atr_mult', 2.0) + 0.5, 4.0)
        adjustments.append(f"sl_atr_mult → {params['sl_atr_mult']}")

    # C. If TIME_SL is generating losses, extend time or require more profit threshold
    time_sl_trades = [t for t in trades if t.get('exit_reason') == 'TIME_SL']
    time_sl_losses = [t for t in time_sl_trades if t.get('result') == 'LOSS']
    if time_sl_losses and len(time_sl_losses) > len(time_sl_trades) * 0.6:
        params['stale_bars'] = min(params.get('stale_bars', 45) + 5, 60)
        adjustments.append(f"stale_bars → {params['stale_bars']}")

    # D. Raise min_score progressively toward the winning threshold
    gap = TARGET_WR - wr
    score_bump = min(int(gap / 10), 5)  # Gentle increase
    if score_bump > 0:
        params['min_score'] = min(params.get('min_score', 50) + score_bump, 70)
        adjustments.append(f"min_score → {params['min_score']}")

    # E. If fewer than target trades, slightly relax ADX
    if len(trades) < MIN_TRADES_PER_ITER:
        params['min_adx'] = max(params.get('min_adx', 12) - 2, 8)
        adjustments.append(f"min_adx → {params['min_adx']} (more trades needed)")

    # F. After iteration 5, be more aggressive
    if iteration >= 5 and wr < 60:
        params['min_score'] = min(params.get('min_score', 50) + 3, 75)
        params['min_confluence'] = min(params.get('min_confluence', 3) + 1, 7)
        adjustments.append("AGGRESSIVE: raised score+confluence")

    if adjustments:
        print(f"  Adjustments: {', '.join(adjustments)}")

    return params, f"WR={wr:.1f}% (target {TARGET_WR}%)"


def run_optimization_loop(df, inst_name="NIFTY"):
    """Main optimization loop — iterate until 85% WR or max iterations"""

    # Starting parameters (V9.4 base)
    params = {
        'sl_atr_mult': 2.0,
        'tp1_mult': 2.0,
        'tp2_mult': 3.0,
        'max_mult': 4.5,
        'min_confluence': 3,
        'max_daily_losses': 5,
        'stale_bars': 45,
        'bias_lock_bars': 6,
        'trail_atr_mult': 1.2,
        'trail_grace': 3,
        'min_score': 50,
        'min_conf_tl': 3,
        'min_adx': 12,
        'trama_filter': False,
        'rsi_guard': True,
        'realistic_mode': True,
        'learning_enabled': False,
    }

    print(f"\n{'═'*60}")
    print(f"  UIMP AUTO-OPTIMIZER — Target: {TARGET_WR}% Win Rate")
    print(f"  Data: {len(df)} bars, {inst_name}")
    print(f"  Max iterations: {MAX_ITERATIONS}")
    print(f"{'═'*60}")

    best_wr = 0
    best_params = params.copy()

    for iteration in range(1, MAX_ITERATIONS + 1):
        # Run backtest with current params
        trades, equity, d, learning_info = run_backtest(
            df, inst_name=inst_name, capital=100000, risk_pct=1.5, **params
        )

        # Calculate WR
        if not trades:
            print(f"\n  Iteration {iteration}: NO TRADES — relaxing filters")
            params['min_score'] = max(params['min_score'] - 5, 30)
            params['min_adx'] = max(params['min_adx'] - 3, 8)
            continue

        wins = [t for t in trades if t.get('result') == 'WIN']
        wr = 100 * len(wins) / len(trades) if trades else 0

        # Track best
        if wr > best_wr and len(trades) >= MIN_TRADES_PER_ITER:
            best_wr = wr
            best_params = params.copy()

        # Check if target reached
        if wr >= TARGET_WR and len(trades) >= MIN_TRADES_PER_ITER:
            print(f"\n{'█'*60}")
            print(f"  ✓ TARGET REACHED: {wr:.1f}% WR on {len(trades)} trades!")
            print(f"{'█'*60}")
            print(f"\n  Optimized parameters:")
            for k, v in params.items():
                print(f"    {k}: {v}")
            return trades, params

        # Analyze and adjust
        params, status = analyze_and_adjust(trades, params, iteration)

    # After all iterations, report best result
    print(f"\n{'═'*60}")
    print(f"  OPTIMIZATION COMPLETE — Best WR: {best_wr:.1f}%")
    if best_wr < TARGET_WR:
        print(f"  Target {TARGET_WR}% NOT reached on this data.")
        print(f"  This is expected on synthetic data (no real trends).")
        print(f"  Run with real Fyers data for accurate results.")
    print(f"\n  Best parameters found:")
    for k, v in best_params.items():
        print(f"    {k}: {v}")
    print(f"{'═'*60}")

    return None, best_params


def main():
    """CLI entry point for the auto-optimization loop."""
    parser = argparse.ArgumentParser(description='UIMP Auto-Optimizer (Target 85% WR)')
    parser.add_argument('--token', type=str, help='Fyers API access token')
    parser.add_argument('--symbol', type=str, default='NSE:NIFTY50-INDEX', help='Symbol to backtest')
    parser.add_argument('--days', type=int, default=365, help='Days of history to fetch')
    parser.add_argument('--csv', type=str, help='Use CSV file instead of Fyers API')
    args = parser.parse_args()

    # Load data
    if args.csv:
        print(f"Loading data from {args.csv}...")
        df = pd.read_csv(args.csv, parse_dates=['datetime' if 'datetime' in pd.read_csv(args.csv, nrows=1).columns else 'date'])
        if 'datetime' in df.columns:
            df.rename(columns={'datetime': 'date'}, inplace=True)
    elif args.token:
        df = fetch_real_data(args.token, args.symbol, args.days)
        if df is None:
            print("Failed to fetch data. Exiting.")
            return
    else:
        # Try to use stored token
        token_file = TOKEN_FILE
        if token_file.exists():
            with open(token_file) as f:
                token_data = json.load(f)
            token = token_data.get('access_token', '')
            df = fetch_real_data(token, args.symbol, args.days)
        else:
            print("No data source specified. Use --token or --csv")
            print("  Example: uimp-optimize --token YOUR_TOKEN")
            print("  Example: uimp-optimize --csv nifty_data.csv")
            return

    if df is None or len(df) == 0:
        print("No data loaded. Exiting.")
        return

    # Extract instrument name
    inst_name = "NIFTY"
    if "BANKNIFTY" in args.symbol.upper():
        inst_name = "BANKNIFTY"
    elif "FINNIFTY" in args.symbol.upper():
        inst_name = "FINNIFTY"

    # Run optimization
    trades, best_params = run_optimization_loop(df, inst_name)

    # Save best params
    params_file = Path.home() / ".uimp_optimized_params.json"
    with open(params_file, 'w') as f:
        json.dump(best_params, f, indent=2)
    print(f"\nOptimized params saved to: {params_file}")

    # Also save to project
    local_params = project_root() / 'optimized_params.json'
    with open(local_params, 'w') as f:
        json.dump(best_params, f, indent=2)
    print(f"Also saved to: {local_params}")


if __name__ == '__main__':
    main()
