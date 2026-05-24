# UI Improvements for Paper & Auto Trade — UIMP Analysis

**Date:** 2026-05-11  
**Scope:** Paper trading UX, auto-trade deployment flow, live monitoring dashboard  
**Files Analyzed:**
- `src/uimp_v7_unified.py` (4,265 lines) — current unified Streamlit dashboard
- `src/uimp_v7_live_trader.py` (5,080 lines) — live trading engine
- `uimp_v10_live.py` (757 lines) — V10 aggressive scalper
- `legacy/uimp_v7_live_dashboard.py` (936 lines) — previous live dashboard
- `docs/ARCHITECTURE.md`, `docs/OPTIONS_ALGO_IMPROVEMENT_PLAN.md`

---

## Current State Summary

| Component | Status | Gaps |
|---|---|---|
| **Paper Mode** | CLI `--paper` flag + Streamlit "Deploy Paper" button | No visual safety gate before switching to live |
| **Auto Trade** | Background `LiveTrader` threads, Pause/Resume/Stop | No kill-switch confirmation, no state recovery visual |
| **Live Monitor** | 6 metric cards, feed log, agent panels, position cards | No execution quality tracking, no slippage dashboard |
| **Backtest Gate** | Quick 5-day backtest required for REAL deploy | No paper-to-live migration wizard |
| **Multi-TF** | Parallel paper on 1/3/5/15min | No visual comparison chart |
| **V10 Scalper** | CLI-only, writes `v10_live_status.json` | No Streamlit UI at all |

---

## 1. Safety-First Paper/Live Toggle

### Problem
Switching from paper to live is a single button click (`Deploy REAL`). There is no **two-step confirmation**, no **risk acknowledgment**, and no **visual differentiation** of the current mode in the header.

### Recommended Improvements

- **Color-coded mode banner** — Persistent top bar: green tint for paper, red tint for live, with animated pulse dot.
- **Two-step live unlock** — `Deploy REAL` opens a modal checklist:
  - Quick backtest passed (positive P&L + WR >= 40%)
  - F&O segment enabled confirmation
  - Capital confirmation
  - Type "LIVE" to confirm
- **Mode lock** — After 3 consecutive losses in live mode, auto-suggest switching back to paper with a one-click revert.
- **Session watermark** — Every trade log row shows `PAPER` or `LIVE` badge; export CSV includes mode column.

**Implementation file:** `src/uimp_v7_unified.py` lines ~2036–2042 (deploy gate logic already exists; extend with modal).

---

## 2. Paper-to-Live Migration Wizard

### Problem
Users must manually compare paper results against backtests to decide when to go live. There is no guided transition.

### Recommended Improvements

Add a 4-step wizard tab:

| Step | UI Element | Purpose |
|---|---|---|
| 1. **Paper Baseline** | Auto-capture 5+ days of paper metrics | Establish expected slippage, fill quality |
| 2. **Slippage Audit** | Side-by-side table: expected entry vs actual fill per trade | Detect if live fills would be acceptable |
| 3. **Readiness Gate** | Checklist: `WR >= 40%`, `avg slippage <= 2 pts`, `no API errors` | Block live until all green |
| 4. **Graduated Live** | First day: 1 lot only, auto-stop after 2 trades | Reduce first-live risk |

**Data source:** `uimp_live_logs/` CSVs + `live_status.json` per-instrument history.

---

## 3. Execution Quality Dashboard (Slippage & Fill Tracker)

### Problem
The live trader logs entries/exits but does not surface **execution quality** in the UI. Slippage is invisible until manual log review.

### Recommended Improvements

New tab: **Execution Quality**

- **Slippage gauge** — Circular gauge showing avg slippage (pts) vs acceptable threshold.
- **Fill scatter plot** — Expected price (x) vs actual fill (y); points above diagonal = positive slippage, below = negative.
- **Per-instrument spread heatmap** — Instrument × time-of-day grid, color = avg bid-ask spread.
- **Order status timeline** — For live mode: pending → placed → filled → modified trail → exited, with timestamps.

**Backend needed:** Modify `OrderManager` (`src/uimp_v7_live_trader.py:2715`) to capture `expected_price`, `fill_price`, `spread_at_entry`, `time_to_fill_ms` in every order dict. Store in CSV alongside trade log.

---

## 4. Real-Time Risk Dashboard (Circuit Breaker Visual)

### Problem
Circuit breakers exist in code (`daily_pnl <= -5%` hard stop, `-3%` entry block) but are not visible until they trigger. Users get no early warning.

### Recommended Improvements

- **Risk thermometer** — Vertical bar: green (0% to -2%), yellow (-2% to -3%), red (-3% to -5%). Shows current daily drawdown % in real time.
- **Circuit breaker status card** — Large card with 3 states: `NORMAL`, `ENTRY_BLOCKED`, `HARD_STOP`. Color transitions before trigger.
- **Consecutive loss streak alert** — Badge turns red after 2 losses, with auto-pause offer.
- **Regime-aware risk** — When `MarketRegimeDetector` flags VOLATILE, overlay a warning banner: "Volatility detected — position size reduced 50%."

**Data source:** `status['agents']['risk_guardian']` already exists (`src/uimp_v7_unified.py:2518`). Surface more fields in UI.

---

## 5. V10 Scalper Streamlit UI

### Problem
`uimp_v10_live.py` is CLI-only. It writes status to `~/uimp_live_logs/v10_live_status.json` but has no dashboard. Users must tail log files.

### Recommended Additions

Create a minimal **V10 Monitor** page (or embed in unified dashboard):

- **Score vs Signal meter** — Real-time gauge: current score (0–100) with green zone (`>= 20`) and red zone. Shows why a signal was taken or rejected.
- **Trailing SL ladder** — Visual ladder of the 8 trail levels (`trail_levels` in `uimp_v10_live.py:62–71`). Highlights current locked level with animation.
- **Equity micro-chart** — Tiny sparkline of `current_equity` updated every minute.
- **Session countdown** — Countdown timer to `force_close` (15:10 IST) with color change in last 10 minutes.

---

## 6. Strategy Preset Selector + One-Click Deploy

### Problem
Parameters are exposed as many sliders. There is no visual preset gallery, and switching strategies requires manual slider adjustment.

### Recommended Improvements

- **Preset cards** — 4–6 cards (Trend Day Buyer, Range Day Spread, Scalper, Conservative, Aggressive) with thumbnail metrics (typical WR, avg trades/day).
- **Preset comparison table** — Side-by-side parameter diff before deploy.
- **One-click paper deploy** — Hover card → "Paper 1h" button that auto-runs for 1 hour then pauses with summary.
- **Custom preset save** — After tuning sliders, "Save as My Strategy" with name + description. Stored in `~/.uimp_strategies.json`.

**Backend needed:** Extend `StrategyStore` (`src/uimp_v7_live_trader.py`) with named preset serialization.

---

## 7. Multi-Timeframe Visual Comparison

### Problem
Multi-TF mode runs parallel traders but the UI shows separate status files. No single combined view of all timeframes.

### Recommended Improvements

- **TF comparison matrix** — Table: TF | Net PnL | Trades | WR | Active Pos | Status
- **Best TF badge** — Auto-detect highest WR TF, show "BEST" badge.
- **Correlogram** — Small heatmap showing signal agreement across TFs (e.g., 5min LONG + 15min LONG = strong conviction).
- **Aggregate equity curve** — Combined PnL from all TFs on one chart with per-TF area fills.

**Data source:** `live_status_{N}min.json` files already written; just needs combined rendering.

---

## 8. Trade Feed Streaming + Filtering

### Problem
Feed log exists but is a static HTML block. No real-time streaming feel, no filters by instrument or event type.

### Recommended Improvements

- **Auto-refresh** — Use `st.empty()` + `st.rerun()` loop with 5–10s refresh while running.
- **Event type filters** — Toggle chips: `SIGNAL | ENTRY | EXIT | TP_HIT | TRAIL | ERROR`
- **Instrument filter** — Dropdown to isolate one instrument.
- **Audio cue option** — Browser notification on ENTRY/EXIT (optional toggle).
- **Export filtered feed** — Download visible feed as JSONL.

---

## 9. Position Cards — Enhanced Detail

### Problem
Current position cards show static fields (entry, SL, TP1, score). They do not show **live premium P&L**, **staged trailing SL progress**, or **time in trade**.

### Recommended Improvements

- **Live P&L badge** — Real-time `current_premium - entry_premium` with color animation (green pulse when profitable).
- **Staged SL progress bar** — 4 segments: Stage 0 (breakeven lock) → Stage 4 (70% peak trail). Highlight current stage.
- **Time-in-trade countdown** — Circular progress: 0 → `max_hold_bars`, turns yellow at 75%, red at 90%.
- **Theta burn indicator** — Estimated theta cost per bar remaining, shown as small downward arrow next to P&L.

---

## 10. EOD Report & Session Replay

### Problem
EOD reports are markdown files on disk. No visual summary or session replay.

### Recommended Improvements

- **EOD card** — After market close, auto-show summary card with: trades, WR, net P&L, best/worst trade, execution quality score.
- **Session replay slider** — Scrub through the day: slider moves time, chart updates to show entry/exit points at that moment.
- **Day-over-day comparison** — Small multiples of last 5 days' equity curves.
- **Accuracy tab enrichment** — Already exists (`legacy/uimp_v7_live_dashboard.py:681`); add score vs outcome scatter plot.

---

## Quick-Wins (1–2 Day Implementation)

| # | Change | File | Lines |
|---|---|---|---|
| 1 | Add `mode` badge to every trade log row | `src/uimp_v7_unified.py` | Trade log dataframe renderer |
| 2 | Color top border red when `algo_mode == 'REAL'` | `src/uimp_v7_unified.py` | ~2286–2314 header bar |
| 3 | Lock `Deploy REAL` behind typed confirmation | `src/uimp_v7_unified.py` | ~2036–2042 gate logic |
| 4 | Auto-refresh live monitor every 10s | `src/uimp_v7_unified.py` | `_render_algo_monitor()` wrapper |
| 5 | Add V10 status reader to unified dashboard | `src/uimp_v7_unified.py` | New tab reading `v10_live_status.json` |
| 6 | Show `live-dot` pulse animation for running state | CSS already defined | Ensure class applied correctly |

---

## Structural Refactors (1–2 Week)

1. **Split dashboard into modules:**
   ```
   dashboard/
     app.py              # streamlit entry
     components/
       auth.py
       backtest.py
       live_monitor.py
       algo_deploy.py
       risk_panel.py
       feed_log.py
       position_cards.py
   ```
   The unified file is already ~4,300 lines; splitting will improve maintainability.

2. **Shared state layer:** Replace scattered `st.session_state` keys with a `SessionStore` class that persists to `live_session_state.json` atomically.

3. **WebSocket-style updates:** Instead of `st.rerun()` polling every 5–10s, use `st.empty()` placeholders and only mutate changed DOM nodes. Reduces flicker.

---

## Bottom Line

The existing Streamlit dashboard is functional but **safety and visibility are the biggest gaps** for paper/auto trading:

- **Safety:** Add a typed confirmation gate, color-coded mode banner, and graduated live transition.
- **Visibility:** Add execution quality tracking, real-time risk thermometer, and position-level staged SL progress.
- **Completeness:** Give V10 its own monitor page and add preset strategy cards.

These changes make the difference between a "works in terminal" algo and a "confidently deployable" trading platform.
