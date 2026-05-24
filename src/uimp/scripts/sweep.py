"""Run a small, repeatable backtest quality sweep for the precision profile."""

from __future__ import annotations

from collections import Counter
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from uimp.engine.backtest import run_backtest

__all__ = [
    "summarize",
    "main",
]


def summarize(name: str, trades, equity, params: dict) -> dict:
    """Summarize backtest results for a single candidate configuration."""
    counts = Counter(t.get("result") for t in trades)
    total = len(trades)
    wins = counts.get("WIN", 0)
    losses = counts.get("LOSS", 0)
    be = counts.get("BE", 0)
    pnl = sum(float(t.get("dollar_pnl", t.get("pnl", 0)) or 0) for t in trades)
    peak = np.maximum.accumulate(equity) if len(equity) else np.array([params["capital"]])
    max_dd = float(((equity - peak) / peak * 100).min()) if len(equity) else 0.0
    return {
        "name": name,
        "trades": total,
        "wins": wins,
        "losses": losses,
        "be": be,
        "win_rate": round((wins / total * 100) if total else 0.0, 2),
        "pnl": round(pnl, 2),
        "return_pct": round((pnl / params["capital"] * 100) if params["capital"] else 0.0, 2),
        "final_equity": round(float(equity[-1]) if len(equity) else params["capital"], 2),
        "max_drawdown_pct": round(max_dd, 2),
        "by_type": dict(Counter(t.get("type") for t in trades)),
        "params": params,
    }


def main() -> None:
    """CLI entry point for the strategy quality sweep."""
    parser = argparse.ArgumentParser(description="UIMP Strategy Quality Sweep")
    parser.add_argument("--data", default="nifty_1yr_5min.csv")
    parser.add_argument("--capital", type=float, default=25000)
    parser.add_argument("--output", default="strategy_quality_sweep_results.json")
    args = parser.parse_args()

    df = pd.read_csv(args.data).rename(columns={"datetime": "date"})
    df["date"] = pd.to_datetime(df["date"])

    common = {
        "inst_name": "NIFTY",
        "capital": args.capital,
        "realistic_mode": True,
        "oi_enabled": False,
        "high_precision_mode": True,
        "precision_regimes": ["TRENDING"],
        "precision_convictions": ["HIGH", "EXTREME"],
        "precision_start_hhmm": 930,
        "precision_min_score": 45,
        "precision_min_conf": 5,
        "sl_atr_mult": 2.0,
    }

    candidates = [
        ("tl_1055_r1", {"precision_entry_types": ["TL BREAK"], "precision_end_hhmm": 1055, "risk_pct": 1.0}),
        ("tl_1200_r1", {"precision_entry_types": ["TL BREAK"], "precision_end_hhmm": 1200, "risk_pct": 1.0}),
        ("tl_mom_1200_r1", {"precision_entry_types": ["TL BREAK", "MOM ENTRY"], "precision_end_hhmm": 1200, "risk_pct": 1.0}),
        ("tl_mom_1300_r1", {"precision_entry_types": ["TL BREAK", "MOM ENTRY"], "precision_end_hhmm": 1300, "risk_pct": 1.0}),
        ("tl_mom_1200_r15", {"precision_entry_types": ["TL BREAK", "MOM ENTRY"], "precision_end_hhmm": 1200, "risk_pct": 1.5}),
        ("tl_mom_1300_r15", {"precision_entry_types": ["TL BREAK", "MOM ENTRY"], "precision_end_hhmm": 1300, "risk_pct": 1.5}),
    ]

    results = []
    for name, overrides in candidates:
        params = {**common, **overrides}
        trades, equity, _, _ = run_backtest(df, **params)
        result = summarize(name, trades, equity, params)
        results.append(result)
        print(json.dumps(result, sort_keys=True), flush=True)

    ranked = sorted(results, key=lambda r: (r["win_rate"] >= 95, r["pnl"], r["trades"]), reverse=True)
    payload = {"ranked": ranked, "all": results}
    Path(args.output).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("BEST", json.dumps(ranked[0], sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
