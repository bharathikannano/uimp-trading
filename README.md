# UIMP — Unified Indian Markets Platform

A self-learning options trading system for NSE/BSE/MCX with automated backtesting, paper trading, live execution, and continuous strategy improvement.

---

## Quick Start

```bash
# 1. Clone & enter
git clone <repo> && cd outputs

# 2. Setup
python -m venv venv && source venv/bin/activate
pip install -e .

# 3. Launch
streamlit run uimp_v7_unified.py
```

Open **http://localhost:8501**

---

## Setup Requirements

| Requirement | Details |
|-------------|---------|
| Python | 3.10+ |
| Broker | Fyers API credentials ([myapi.fyers.in](https://myapi.fyers.in)) |
| Data | 5-min OHLCV CSV or live Fyers connection |
| Capital | Minimum ₹25,000 (recommended ₹1,00,000) |

### Installation Options

```bash
pip install -e .          # Basic
pip install -e ".[dev]"   # + pytest, hypothesis, ruff
pip install -e ".[perf]"  # + numba, polars (faster backtests)
```

### Environment Variables

```bash
export FYERS_APP_ID="your_app_id"
export FYERS_SECRET_KEY="your_secret"
export FYERS_ACCESS_TOKEN="today_token"   # Optional: skip browser login
```

---

## How the App Works

```
┌─────────────────────────────────────────────────────────────┐
│                        UIMP FLOW                             │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  📊 Dashboard ──→ Quick overview of today's P&L & status    │
│       │                                                      │
│  🧠 Smart Brain ──→ Auto-learns & improves strategy         │
│       │                                                      │
│  📈 Backtest ──→ Test strategy on historical data           │
│       │                                                      │
│  📝 Paper Trade ──→ Live market, fake orders (safe test)    │
│       │                                                      │
│  🤖 Auto Trade ──→ Real orders with real money              │
│       │                                                      │
│  ⚡ Optimize ──→ Find best parameters automatically         │
│       │                                                      │
│  🔬 WR Lab ──→ Deep analysis of what works/fails            │
│       │                                                      │
│  📚 Learning ──→ Ingest trades & adapt rules                │
│       │                                                      │
│  📋 Reports ──→ Daily summaries & trade logs                │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

---

## Tab-by-Tab Guide

### 📊 Dashboard

**What:** At-a-glance view of your trading day.

**Shows:**
- Status (LIVE / PAPER / IDLE)
- Today's P&L with percentage
- Trade count and win rate
- Per-instrument cards (P&L, position status)
- Recent trades table

**When to use:** First thing every morning. Check throughout the day.

---

### 🧠 Smart Brain

**What:** Autonomous strategy improvement system.

**5 Components:**

| Component | What it does | When to use |
|-----------|-------------|-------------|
| 🔄 Continuous Loop | Auto-syncs trades every 30 min, applies rule changes | Start once → runs all day |
| 🧬 Evolution | 5 param variants compete, worst die, best breed | Click "Evolve" weekly |
| 🤖 ML Filter | Predicts win probability per signal | Train monthly, adjust threshold |
| 🎯 Per-Instrument | Each instrument gets its own tuned params | Auto-tunes after 20+ trades |
| 💬 Explainer | Plain-English reasoning for each trade | Review after every trade |

**Workflow:**
1. Click "▶️ Start Loop" → runs automatically
2. Weekly: "🧬 Evolve Now" → kills weak variants
3. Monthly: "🎓 Train Model" → retrains ML filter
4. Check "💬 Explainer" to understand decisions

---

### 📈 Backtest

**What:** Run strategy on historical data to see how it would have performed.

**How to use:**
1. Connect to Fyers (or upload CSV)
2. Select instrument (NIFTY, BANKNIFTY, etc.)
3. Set capital and parameters
4. Click "Run Backtest"
5. Review: equity curve, trade list, win rate, profit factor

**Key metrics to check:**
- Win Rate ≥ 65% → good
- Profit Factor ≥ 1.5 → good
- Max Drawdown ≤ 10% → safe

---

### 📝 Paper Trade

**What:** Runs strategy on LIVE market data but places NO real orders.

**How to use:**
1. Connect to Fyers
2. Select instruments (checkboxes)
3. Set lots per instrument
4. Toggle "🧠 Enable Learning" (recommended ON)
5. Click "▶ Start Paper Trading"
6. Monitor positions, P&L, and trades in real-time

**Duration options:**
- ⏱ 1h test → quick validation
- ⏱ 4h test → half-day check
- 🌙 Until EOD → full session

**Important:** Paper trade for at least 1 week before going live.

---

### 🤖 Auto Trade

**What:** Places REAL orders through Fyers with REAL money.

**⚠️ WARNING: This uses real money. Test with Paper Trade first.**

**How to use:**
1. Ensure Paper Trade results are profitable
2. Select mode: PAPER (safe) or LIVE (real money)
3. Configure instruments and capital
4. Set risk limits (max daily loss, max positions)
5. Click "▶ Start"
6. Monitor via Dashboard tab

**Safety features:**
- Max 3 losses/day → auto-stops
- Max 2% daily drawdown → auto-stops
- Position size capped at 1.5% risk per trade
- Auto-close all positions at 15:20 (NSE) / 23:00 (MCX)

---

### ⚡ Optimize

**What:** Automatically finds the best parameter combination.

**3 Sub-tabs:**

| Sub-tab | What | When |
|---------|------|------|
| Compare | Run same data with different params side-by-side | Before going live |
| Optimize | Auto-iterate to find highest WR params | Weekly (weekends) |
| Report | Analyze recent trades, suggest improvements | After 50+ trades |

**Workflow:**
1. Select instrument + data period
2. Click "Run Optimization"
3. System iterates 5-10 times, tightening params each round
4. Shows best params found
5. Click "Apply" to save to your strategy

---

### 🔬 WR Lab

**What:** Deep analysis of what's causing wins and losses.

**5 Sub-tabs:**

| Sub-tab | What it shows |
|---------|--------------|
| Score Analysis | Win rate vs confidence score chart |
| Loss Autopsy | Deep-dive into every losing trade |
| Regime & Entry Filter | WR by regime × entry type matrix |
| Auto-Fix Engine | Iteratively tightens params until target WR |
| Parameter Sensitivity | How each param affects WR |

**Key insight:** Look for the score threshold where WR drops below 60%. Set your `min_score` just above that.

---

### 📚 Learning

**What:** Ingests trade data from ALL sources and adapts strategy rules.

**How to use:**
1. Click "🔄 Sync All Trade Data" → pulls from backtest, paper, auto, DB
2. Review per-strategy performance table
3. Click "🚀 Apply Learned Rules" → auto-updates your params
4. Or click "🚀 Auto-Scan & Start Learning" → fully automatic

**What it learns:**
- Blocks entry types with WR < 45%
- Boosts entry types with WR > 65%
- Blocks time slots that consistently lose
- Detects LONG vs SHORT bias
- Tightens regime-specific thresholds

---

### 📋 Reports

**What:** Daily trade reports and system logs.

**3 Sub-tabs:**

| Sub-tab | Content |
|---------|---------|
| Live Trades | Today's completed trades with P&L |
| Daily Reports | Auto-generated EOD markdown reports |
| System Logs | Raw log files for debugging |

---

## Supported Instruments

| Instrument | Exchange | Lot Size | Session |
|------------|----------|----------|---------|
| NIFTY | NSE | 75 | 09:15–15:30 |
| BANKNIFTY | NSE | 35 | 09:15–15:30 |
| FINNIFTY | NSE | 65 | 09:15–15:30 |
| MIDCPNIFTY | NSE | 140 | 09:15–15:30 |
| SENSEX | BSE | 20 | 09:15–15:30 |
| CRUDEOIL | MCX | 100 | 09:00–23:30 |
| NATURALGAS | MCX | 1250 | 09:00–23:30 |

---

## Console Commands

After `pip install -e .`:

```bash
uimp-backtest --help      # Run backtests from CLI
uimp-live --help          # Start live trader from CLI
uimp-optimize --help      # Auto-optimize parameters
```

---

## Recommended Daily Workflow

```
MORNING (before 09:15):
  1. Open Dashboard → check yesterday's report
  2. Smart Brain → click "⚡ Run Once" to sync overnight data
  3. Paper Trade → start session

DURING MARKET (09:15–15:30):
  4. Monitor Dashboard for P&L
  5. Smart Brain loop runs automatically every 30 min

END OF DAY (after 15:30):
  6. Reports → review daily summary
  7. Learning → sync trades, check adapted rules

WEEKEND:
  8. Optimize → run fresh optimization with week's data
  9. WR Lab → analyze losses, block weak setups
  10. Smart Brain → "Evolve Now" to breed better variants
```

---

## Risk Disclaimer

⚠️ **No trading system guarantees profits.** This software helps analyze markets and manage trades, but:
- Past backtest results do not predict future performance
- Markets are unpredictable and can move against any strategy
- Always start with Paper Trade before using real money
- Never risk more than you can afford to lose
- The "Smart Brain" adapts to past patterns — it cannot predict black swan events

---

## Design System

| Element | Color |
|---------|-------|
| Background | `#1C1C1C` (soft black) |
| Text | `#F5E8D8` (warm beige) |
| Primary buttons | `#FF6F61` (muted coral) |
| Highlights | `#DAA520` (golden yellow) |
| Hover | `#FF4500` (burnt orange) |
| Font | DM Sans + IBM Plex Mono |
