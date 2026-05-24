# UIMP Architecture Refactor Plan — Detailed Documentation

**Date:** 2026-05-11  
**Scope:** Full application architecture analysis + recommended target architecture  
**Current Version Analyzed:** UIMP V9.3 (options cost model + staged trailing SL)  
**Files Surveyed:** 12 core files, ~22,000+ lines of Python

---

## Table of Contents

1. [Current Architecture Analysis](#1-current-architecture-analysis)
2. [Pain Points & Root Causes](#2-pain-points--root-causes)
3. [Target Architecture (Recommended)](#3-target-architecture-recommended)
4. [Component Deep-Dive](#4-component-deep-dive)
5. [Data Flow Diagrams](#5-data-flow-diagrams)
6. [State & Persistence Model](#6-state--persistence-model)
7. [Deployment Architecture](#7-deployment-architecture)
8. [Technology Stack](#8-technology-stack)
9. [Migration Roadmap](#9-migration-roadmap)
10. [Risk & Mitigation](#10-risk--mitigation)

---

## 1. Current Architecture Analysis

### 1.1 File Structure (as-is)

```
outputs/
├── src/
│   ├── uimp_v7_fyers_backtest.py    (~1,770 lines)  → Backtest engine
│   ├── uimp_v7_live_trader.py       (~5,080 lines)  → Live trading engine
│   ├── uimp_v7_unified.py           (~4,265 lines)  → Streamlit dashboard
│   ├── uimp_v7_orchestrator.py      (~1,523 lines)  → Institutional orchestration
│   ├── uimp_v7_optimizer.py         (~1,043 lines)  → Trade analyzer agent
│   └── uimp_v9_learning_engine.py     (~953 lines)  → Self-learning engine
├── uimp_v10_live.py                   (~757 lines)  → V10 aggressive scalper
├── run_optimize_85.py               (~165 lines)  → Optimizer runner
├── legacy/                           → Old dashboards & reports
├── docs/                             → Markdown docs
├── logs/                             → Backtest CSVs
└── venv/                             → Python environment

~/uimp_live_logs/
├── uimp_live_{INST}_{DATE}.csv     → Per-instrument daily trades
├── uimp_feed_{DATE}.jsonl          → Activity feed
├── live_status.json                → Real-time dashboard state
├── live_session_state.json         → Refresh recovery
├── session_config_{DATE}.json      → Startup config
├── history/                        → EOD snapshots
├── reports/                        → Auto-generated markdown
└── optimizer/                      → Daily analysis reports
```

### 1.2 Current Layering

The codebase has **implicit layers** but no enforced boundaries:

```
┌─────────────────────────────────────────────────────────────┐
│  UI Layer (Streamlit)                                       │
│  ├── uimp_v7_unified.py        ──► 4,265 lines (monolith)   │
│  └── legacy dashboards         ──► 1,977 lines (orphaned)  │
├─────────────────────────────────────────────────────────────┤
│  Strategy / Signal Layer                                    │
│  ├── uimp_v7_live_trader.py    ──► 5,080 lines (god class) │
│  ├── uimp_v7_fyers_backtest.py ──► 1,770 lines (duplicated) │
│  └── uimp_v10_live.py          ──► 757 lines (fork)          │
├─────────────────────────────────────────────────────────────┤
│  Orchestration Layer (partially used)                       │
│  └── uimp_v7_orchestrator.py   ──► 1,523 lines (imported   │
│                                     but UI bypasses it)      │
├─────────────────────────────────────────────────────────────┤
│  Intelligence Layer                                         │
│  ├── uimp_v9_learning_engine.py ──► 953 lines             │
│  └── uimp_v7_optimizer.py       ──► 1,043 lines            │
├─────────────────────────────────────────────────────────────┤
│  Broker Adapter (Fyers)                                     │
│  └── Embedded in live_trader.py  ──► OrderManager class   │
└─────────────────────────────────────────────────────────────┘
```

### 1.3 Coupling Matrix

| File A | File B | Coupling Type | Severity |
|--------|--------|--------------|----------|
| `uimp_v7_unified.py` | `uimp_v7_live_trader.py` | Direct class import, session_state mutation | 🔴 Critical |
| `uimp_v7_unified.py` | `uimp_v7_fyers_backtest.py` | Direct function import | 🟡 High |
| `uimp_v7_live_trader.py` | `uimp_v9_learning_engine.py` | Optional import (graceful degrade) | 🟢 Low |
| `uimp_v7_live_trader.py` | `uimp_v7_orchestrator.py` | Unused in main flow | 🟡 Dead code |
| `uimp_v10_live.py` | None (isolated) | Standalone | 🟢 Good |
| `uimp_v7_fyers_backtest.py` | `uimp_v7_live_trader.py` | Indicator logic duplicated | 🔴 Critical |

**Key Finding:** `compute_indicators()` and `compute_smc_state()` exist in **both** backtest and live trader with near-identical code. Any indicator change must be made twice.

### 1.4 Threading Model

```
Main Thread (Streamlit)
    └── st.rerun() polling loop every 5–10s

Background Threads (spawned on deploy)
    ├── Trader Thread      ──► LiveTrader.run()  (per TF)
    ├── Status Writer      ──► Writes JSON every 5s
    ├── Optimizer Agent    ──► Scheduled 15:30 IST
    └── (V10) No threads   ──► Single-threaded CLI loop
```

**Risk:** Streamlit's `st.session_state` is **not thread-safe**. Background threads mutate it, and `st.rerun()` reads it — race conditions possible on position state.

---

## 2. Pain Points & Root Causes

### 2.1 Monolithic Files

| File | Lines | Responsibilities | Problem |
|------|-------|------------------|---------|
| `uimp_v7_live_trader.py` | 5,080 | Signal engine, order management, position tracking, broker API, persistence, agents, option chain | God class — testability = 0, cognitive load = max |
| `uimp_v7_unified.py` | 4,265 | Auth, backtest UI, live monitor, algo deploy, multi-TF, feed log, position cards, EOD reports | Streamlit monolith — any UI change risks breaking unrelated tab |
| `uimp_v7_fyers_backtest.py` | 1,770 | Data fetch, indicators, SMC, scoring, entry/exit, trade log, charges, equity curve | Duplicates live trader logic; no shared module |

### 2.2 Broker Lock-in

**Current:** Fyers API is hard-coded throughout (`fyersModel`, `fyers.quotes()`, `fyers.positions()`).

**Impact:** Switching to Zerodha, Angel One, or Interactive Brokers requires rewriting `OrderManager`, `calculate_charges()`, and symbol resolution across multiple files.

### 2.3 State Management

**Current:** Three competing state stores:
1. `st.session_state` — UI ephemeral state
2. `live_session_state.json` — Disk persistence for refresh recovery
3. `live_status.json` — Dashboard read-only feed

**Problem:** No single source of truth. A position can be:
- Active in `st.session_state['trader'].states[inst]['position']`
- Serialized differently in `live_session_state.json`
- Displayed stale in `live_status.json` if writer thread lags

### 2.4 Backtest / Live Divergence

**Current:** Backtest and live have separate entry/exit logic.

**Example:** V9.3 introduced "staged trailing SL" and "option-level cost model." These were applied to:
- `uimp_v7_fyers_backtest.py` ✅
- `uimp_v7_live_trader.py` ✅
- `uimp_v10_live.py` ❌ (still uses old logic)

**Impact:** V10 scalper backtests are not comparable to V7 backtests. Strategy selection is apples-to-oranges.

### 2.5 Dashboard Anti-Patterns

| Anti-Pattern | Location | Effect |
|--------------|----------|--------|
| `unsafe_allow_html=True` everywhere | `uimp_v7_unified.py` | XSS risk if any user input reaches HTML |
| `st.rerun()` polling | Live monitor tabs | 10s full page redraw = flicker + CPU waste |
| CSS injection via `st.markdown` | All dashboard files | Streamlit upgrades can break custom CSS |
| Direct thread mutation of `session_state` | `_start_trading()` | Race conditions, state desync |

---

## 3. Target Architecture (Recommended)

### 3.1 Guiding Principles

1. **Single source of truth** — One state store, all consumers read from it
2. **Share signal logic** — Backtest and live use identical entry/exit functions
3. **Broker abstraction** — Adapter pattern; Fyers is one implementation
4. **Event-driven** — Pub/sub between components, not direct coupling
5. **Headless core** — UI is a thin layer over a runnable Python API
6. **Testable units** — Every module can be unit-tested in isolation

### 3.2 Target Folder Structure

```
uimp/
├── pyproject.toml                 # Poetry / pip package definition
├── README.md
├── config/
│   ├── default.yaml               # All tunable params in one place
│   ├── charges_2026.yaml          # NSE/BSE/MCX cost tables
│   └── strategies/
│       ├── conservative.yaml
│       ├── aggressive.yaml
│       ├── scalper.yaml
│       └── custom/                # User-saved presets
│
├── uimp_core/                     # *** SHARED ENGINE (pip installable) ***
│   ├── __init__.py
│   ├── data/
│   │   ├── __init__.py
│   │   ├── fetcher.py             # Broker-agnostic OHLCV fetch
│   │   ├── resampler.py           # 1min → 5min → 15min → etc
│   │   └── cache.py               # Local parquet cache for history
│   │
│   ├── indicators/
│   │   ├── __init__.py
│   │   ├── trend.py               # EMA, SuperTrend, TRAMA
│   │   ├── momentum.py            # RSI, MACD, ADX/DMI
│   │   ├── volatility.py          # ATR, Bollinger
│   │   ├── volume.py              # Volume ratio, VWAP
│   │   └── pipeline.py            # compute_indicators() orchestrator
│   │
│   ├── smc/
│   │   ├── __init__.py
│   │   ├── zones.py               # OB/FVG detection
│   │   ├── trendlines.py          # Pivot-based TL construction
│   │   ├── bos.py                 # Break of structure
│   │   ├── divergence.py          # RSI divergence
│   │   └── state.py               # compute_smc_state() orchestrator
│   │
│   ├── signals/
│   │   ├── __init__.py
│   │   ├── scoring.py             # Score engine (17 components)
│   │   ├── entries.py             # 5 entry type generators
│   │   ├── exits.py               # Exit condition checker
│   │   ├── confluence.py          # Confluence calculator
│   │   └── regime.py              # TRENDING/RANGING/VOLATILE
│   │
│   ├── options/
│   │   ├── __init__.py
│   │   ├── chain.py               # Option chain fetch / strike select
│   │   ├── pricing.py             # Premium estimation (delta model)
│   │   ├── costs.py               # Option-level cost model
│   │   └── greeks.py              # Delta, gamma, theta estimation
│   │
│   ├── risk/
│   │   ├── __init__.py
│   │   ├── position_sizing.py     # Kelly, fixed fractional, regime-aware
│   │   ├── circuit_breakers.py    # Daily/weekly drawdown guards
│   │   └── trailing_sl.py         # Staged trailing SL engine
│   │
│   ├── execution/
│   │   ├── __init__.py
│   │   ├── broker/
│   │   │   ├── __init__.py
│   │   │   ├── base.py            # Abstract BrokerAdapter
│   │   │   ├── fyers.py           # Fyers API implementation
│   │   │   └── paper.py           # Simulated broker (paper mode)
│   │   ├── order_manager.py       # Order lifecycle (place/modify/cancel)
│   │   ├── slippage_model.py      # Expected vs actual fill tracker
│   │   └── quality.py             # Execution quality analytics
│   │
│   ├── backtest/
│   │   ├── __init__.py
│   │   ├── engine.py              # run_backtest() using shared signals/
│   │   ├── realistic.py           # Slippage, spread, theta simulation
│   │   └── report.py              # HTML/Markdown report generation
│   │
│   ├── live/
│   │   ├── __init__.py
│   │   ├── trader.py              # LiveTrader (orchestrates cycle)
│   │   ├── cycle.py               # Single iteration: fetch → signal → exec
│   │   ├── state_machine.py       # Per-instrument position FSM
│   │   └── scheduler.py           # Market hours, cron, session mgmt
│   │
│   ├── agents/
│   │   ├── __init__.py
│   │   ├── risk_guardian.py
│   │   ├── signal_scorer.py
│   │   ├── regime_detector.py
│   │   └── optimizer.py           # EOD analysis agent
│   │
│   ├── learning/
│   │   ├── __init__.py
│   │   ├── memory.py              # TradeMemory (V9 engine)
│   │   ├── engine.py              # Pattern detection, rule adaptation
│   │   └── decision.py            # Confidence scoring, strategy gating
│   │
│   ├── state/
│   │   ├── __init__.py
│   │   ├── store.py               # Atomic JSON store (single source of truth)
│   │   ├── events.py              # EventBus (from orchestrator)
│   │   └── persistence.py         # Auto-save / recovery
│   │
│   └── utils/
│       ├── __init__.py
│       ├── time.py                # IST helpers, market hours
│       ├── symbols.py             # Symbol resolution (NIFTY, BANKNIFTY, MCX)
│       ├── logging.py             # Structured JSONL logging
│       └── config_loader.py       # YAML → dataclass config
│
├── uimp_api/                      # REST API (FastAPI) — headless core
│   ├── __init__.py
│   ├── main.py
│   ├── routers/
│   │   ├── status.py              # GET /status, /status/{instrument}
│   │   ├── trades.py              # GET /trades, POST /manual_exit
│   │   ├── backtest.py            # POST /backtest (async job)
│   │   ├── deploy.py              # POST /deploy, /pause, /stop
│   │   └── config.py              # GET/PUT /config
│   └── deps.py                    # Dependency injection (state store)
│
├── uimp_dashboard/                # Streamlit UI — thin layer over API
│   ├── __init__.py
│   ├── app.py                     # Entry point: streamlit run app.py
│   ├── pages/
│   │   ├── 01_auth.py
│   │   ├── 02_backtest.py
│   │   ├── 03_algo_deploy.py
│   │   ├── 04_live_monitor.py
│   │   ├── 05_v10_monitor.py
│   │   └── 06_reports.py
│   └── components/
│       ├── metric_card.py
│       ├── position_card.py
│       ├── feed_log.py
│       ├── risk_thermometer.py
│       ├── execution_quality.py
│       └── chart_helpers.py
│
├── uimp_cli/                      # CLI entry points
│   ├── __init__.py
│   ├── live.py                    # python -m uimp_cli.live --paper
│   ├── backtest.py                # python -m uimp_cli.backtest
│   ├── optimize.py                # python -m uimp_cli.optimize
│   └── v10.py                     # python -m uimp_cli.v10 --paper
│
├── tests/
│   ├── unit/
│   │   ├── test_indicators.py
│   │   ├── test_scoring.py
│   │   ├── test_entries.py
│   │   ├── test_exits.py
│   │   ├── test_position_sizing.py
│   │   └── test_charges.py
│   ├── integration/
│   │   ├── test_backtest_live_parity.py   # Same signal → same result
│   │   ├── test_broker_paper.py
│   │   └── test_state_recovery.py
│   └── fixtures/
│       └── nifty_5min_sample.csv
│
└── scripts/
    ├── setup_fyers_auth.py
    └── migrate_legacy_logs.py
```

### 3.3 System Component Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              UIMP PLATFORM                                   │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│   ┌─────────────┐     ┌─────────────┐     ┌─────────────────────────────┐  │
│   │  uimp_cli   │     │  uimp_api   │     │    uimp_dashboard           │  │
│   │  (terminal) │     │  (FastAPI)  │     │    (Streamlit)             │  │
│   │             │     │             │     │                             │  │
│   │  live.py    │     │  /deploy    │◄────│  HTTP GET/POST              │  │
│   │  backtest.py│     │  /status    │────►│  pages/*.py                 │  │
│   │  v10.py     │     │  /backtest  │     │  components/*.py            │  │
│   └──────┬──────┘     └──────┬──────┘     └─────────────────────────────┘  │
│          │                   │                                             │
│          └───────────────────┼─────────────────────────────────────────────┘
│                              │
│                              ▼
│   ┌─────────────────────────────────────────────────────────────────────┐ │
│   │                        uimp_core (shared engine)                     │ │
│   │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐         │ │
│   │  │  data/   │  │indicators│  │  smc/    │  │ signals/ │         │ │
│   │  │ fetcher  │  │ pipeline │  │  state  │  │entries/  │         │ │
│   │  │  cache   │  │  trend   │  │  zones  │  │ exits/   │         │ │
│   │  │ resample │  │ momentum │  │trendlines│  │ scoring  │         │ │
│   │  └────┬─────┘  └────┬─────┘  └────┬─────┘  └────┬─────┘         │ │
│   │       │             │             │             │                  │ │
│   │  ┌────┴─────────────┴─────────────┴─────────────┴────────────┐   │ │
│   │  │                    options/  risk/  execution/            │   │ │
│   │  │  ┌────────┐  ┌─────────────┐  ┌─────────────────────────┐  │   │ │
│   │  │  │ chain  │  │ circuit_    │  │ broker/  order_manager  │  │   │ │
│   │  │  │pricing │  │ breakers    │  │ base.py  slippage_model │  │   │ │
│   │  │  │ costs  │  │ trailing_sl │  │ fyers.py  quality       │  │   │ │
│   │  │  └────────┘  └─────────────┘  │ paper.py                │  │   │ │
│   │  └───────────────────────────────┴─────────────────────────┘  │   │ │
│   │                           │                                    │   │ │
│   │       ┌───────────────────┼───────────────────┐               │   │ │
│   │       ▼                   ▼                   ▼               │   │ │
│   │  ┌──────────┐      ┌──────────┐      ┌──────────┐            │   │ │
│   │  │ backtest/│      │  live/   │      │  state/  │            │   │ │
│   │  │ engine   │      │ trader   │      │ store.py │            │   │ │
│   │  │ realistic│      │ cycle    │      │ events   │            │   │ │
│   │  │ report   │      │scheduler │      │persist   │            │   │ │
│   │  └──────────┘      └──────────┘      └──────────┘            │   │ │
│   └─────────────────────────────────────────────────────────────────┘   │
│                              │                                          │
│                              ▼                                          │
│                    ┌─────────────────┐                                  │
│                    │   Data Stores   │                                  │
│                    │  ┌───────────┐  │                                  │
│                    │  │ Parquet   │  │  Cached OHLCV history          │
│                    │  │  Cache    │  │                                  │
│                    │  ├───────────┤  │                                  │
│                    │  │  Atomic   │  │  Single source of truth          │
│                    │  │  State    │  │  (live_state.json)               │
│                    │  ├───────────┤  │                                  │
│                    │  │ Append-   │  │  Trade + feed logs               │
│                    │  │ Only Log  │  │  (JSONL)                         │
│                    │  └───────────┘  │                                  │
│                    └─────────────────┘                                  │
│                              │                                          │
│                              ▼                                          │
│                    ┌─────────────────┐                                  │
│                    │   Fyers API     │                                  │
│                    │  (or PaperBroker)│                                  │
│                    └─────────────────┘                                  │
│                                                                         │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## 4. Component Deep-Dive

### 4.1 `uimp_core/data/fetcher.py`

**Responsibility:** Abstract data fetching.

```python
class DataFetcher(ABC):
    @abstractmethod
    def fetch(self, symbol: str, resolution: str, days: int) -> pd.DataFrame: ...

class FyersDataFetcher(DataFetcher):
    def __init__(self, client: fyersModel.FyersModel): ...

class CachedDataFetcher(DataFetcher):
    """Wraps any fetcher with local parquet cache."""
    def __init__(self, upstream: DataFetcher, cache_dir: Path): ...
```

**Why:** Backtest fetches 1yr of 5min data repeatedly. Caching saves API quota and speeds iteration.

### 4.2 `uimp_core/execution/broker/base.py`

```python
class BrokerAdapter(ABC):
    @abstractmethod
    def place_market_order(self, symbol: str, qty: int, side: Side) -> OrderResult: ...
    @abstractmethod
    def place_sl_order(self, symbol: str, qty: int, trigger: float) -> OrderResult: ...
    @abstractmethod
    def modify_order(self, order_id: str, new_trigger: float) -> bool: ...
    @abstractmethod
    def get_positions(self) -> list[Position]: ...
    @abstractmethod
    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]: ...

class PaperBroker(BrokerAdapter):
    """Simulated fills with configurable slippage model."""
```

**Why:** Fyers is one broker. This lets you test with Zerodha/Angel without touching strategy code.

### 4.3 `uimp_core/state/store.py`

**The single source of truth.**

```python
class StateStore:
    """Thread-safe, atomic, observable state store."""

    def __init__(self, path: Path):
        self._state: dict = self._load()
        self._lock = threading.RLock()
        self._subscribers: list[Callable] = []

    def get(self, key: str, default=None):
        with self._lock:
            return self._state.get(key, default)

    def update(self, key: str, value):
        with self._lock:
            self._state[key] = value
            self._persist()
        self._notify(key, value)

    def snapshot(self) -> dict:
        with self._lock:
            return deepcopy(self._state)
```

**Why:** Replaces scattered `st.session_state` + `live_status.json` + `live_session_state.json` with one atomic store. Dashboard, CLI, and API all read from the same file.

### 4.4 `uimp_core/signals/` — Shared Signal Library

**Current pain:** `compute_indicators()` and `generate_signal()` are duplicated.

**Target:** One shared module imported by both `backtest/engine.py` and `live/trader.py`.

```python
# uimp_core/signals/entries.py
def generate_signal(
    df: pd.DataFrame,
    smc: SMCState,
    params: StrategyParams,
    regime: MarketRegime,
    enabled_types: list[EntryType] | None = None,
) -> Signal | None:
    """Pure function. Same inputs → same outputs. Testable."""
```

**Verification:** `tests/integration/test_backtest_live_parity.py` runs identical data through backtest and live signal generators and asserts equal outputs.

### 4.4a Shared Signal Pipeline Diagram

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                        SHARED SIGNAL PIPELINE                                │
│                    (uimp_core/signals + uimp_core/indicators)               │
├──────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌─────────────────┐                                                        │
│  │   OHLCV Data    │                                                        │
│  │  (any source)   │                                                        │
│  └────────┬────────┘                                                        │
│           │                                                                 │
│           ▼                                                                 │
│  ┌──────────────────────────────────────────────────────────────────────┐   │
│  │                    INDICATOR PIPELINE (vectorized)                    │   │
│  │  ┌────────┐  ┌────────┐  ┌────────┐  ┌────────┐  ┌────────┐     │   │
│  │  │  EMA   │  │SuperTrend│ │  ATR   │  │  ADX   │  │  RSI   │     │   │
│  │  │ EMA21  │  │  TRAMA  │ │ Bollinger│ │  MACD  │  │ VWAP   │     │   │
│  │  └────────┘  └────────┘  └────────┘  └────────┘  └────────┘     │   │
│  └─────────────────────────────┬────────────────────────────────────┘   │
│                                │                                          │
│                                ▼                                          │
│  ┌──────────────────────────────────────────────────────────────────────┐ │
│  │                    SMC STATE (Smart Money Concepts)                   │ │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐          │ │
│  │  │  Zones   │  │ Trendlines│  │   BOS    │  │ Divergence│          │ │
│  │  │(OB/FVG)  │  │(pivot TL) │  │(structure)│ │(RSI div)  │          │ │
│  │  └──────────┘  └──────────┘  └──────────┘  └──────────┘          │ │
│  └─────────────────────────────┬──────────────────────────────────────┘ │
│                                │                                          │
│                                ▼                                          │
│  ┌──────────────────────────────────────────────────────────────────────┐ │
│  │                    SCORE ENGINE (17 components)                       │ │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐            │ │
│  │  │  Trend   │  │ Momentum │  │ Volume   │  │  SMC     │            │ │
│  │  │Alignment │  │ Override │  │  Spike   │  │  Score   │            │ │
│  │  └──────────┘  └──────────┘  └──────────┘  └──────────┘            │ │
│  │                          ↓                                          │ │
│  │                    Total Score (0-100)                                │ │
│  └─────────────────────────────┬──────────────────────────────────────┘ │
│                                │                                          │
│           ┌────────────────────┼────────────────────┐                    │
│           │                    │                    │                    │
│           ▼                    ▼                    ▼                    │
│  ┌──────────────┐     ┌──────────────┐     ┌──────────────┐           │
│  │   ENTRIES    │     │    EXITS     │     │   REGIME     │           │
│  │  ┌────────┐  │     │  ┌────────┐  │     │  ┌────────┐  │           │
│  │  │TL Break│  │     │ │ SESSION│  │     │ │TRENDING│  │           │
│  │  │Zone Pull│  │     │ │  STALE │  │     │ │RANGING │  │           │
│  │  │ Retest │  │     │ │ST_FLIP │  │     │ │VOLATILE│  │           │
│  │  │EMA Bnc │  │     │ │ Trail  │  │     │ └────────┘  │           │
│  │  │MOM Ent │  │     │ │Circuit │  │     │             │           │
│  │  └────────┘  │     │ │ Breaker│  │     │             │           │
│  └──────┬───────┘     │ └────────┘  │     └─────────────┘           │
│         │             └──────┬───────┘                                 │
│         │                    │                                          │
│         └────────────────────┼────────────────────┐                    │
│                              ▼                    ▼                    │
│                    ┌─────────────────┐  ┌─────────────────┐            │
│                    │   BACKTEST      │  │   LIVE TRADER   │            │
│                    │   ENGINE        │  │   (real-time)   │            │
│                    │   (batch)       │  │   (streaming)   │            │
│                    └─────────────────┘  └─────────────────┘            │
│                              │                    │                    │
│                              └────────────────────┘                    │
│                                           │                          │
│                                           ▼                          │
│                              ┌─────────────────────┐                 │
│                              │   IDENTICAL LOGIC   │                 │
│                              │   Same signals      │                 │
│                              │   Same exits        │                 │
│                              │   Same scoring      │                 │
│                              └─────────────────────┘                 │
└──────────────────────────────────────────────────────────────────────┘
```

### 4.5 `uimp_api/` — Headless REST API

**Why Streamlit is not enough:**
- Cannot run scheduled jobs (optimizer at 15:30)
- Cannot serve multiple users
- `st.rerun()` polling is inefficient

**FastAPI endpoints:**

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/status` | Full system snapshot |
| GET | `/status/{instrument}` | Per-instrument state |
| POST | `/deploy` | Start paper/live trading |
| POST | `/pause` | Pause all traders |
| POST | `/stop` | Stop and flatten |
| POST | `/backtest` | Queue async backtest job |
| GET | `/backtest/{job_id}` | Poll results |
| GET | `/trades` | Trade history with filters |
| POST | `/config` | Update strategy params |

**Dashboard becomes:** `requests.get("http://localhost:8000/status")` + React/Streamlit rendering.

---

## 5. Data Flow Diagrams

### 5.1 Live Trading Cycle (Target)

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Scheduler │────▶│   Fetcher   │────▶│ Indicators  │────▶│  SMC State  │
│  (cron/loop)│     │ (cached)    │     │  (pipeline) │     │  (zones,TL) │
└─────────────┘     └─────────────┘     └─────────────┘     └──────┬──────┘
                                                                   │
┌─────────────┐     ┌─────────────┐     ┌─────────────┐           │
│   Broker    │◀────│   Order     │◀────│   Position  │◀──────────┤
│  (Fyers/    │     │   Manager   │     │   FSM       │           │
│   Paper)    │     │             │     │             │           │
└──────┬──────┘     └─────────────┘     └─────────────┘           │
       │                                                            │
       │     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
       └────▶│   State     │◀────│   Agents    │◀────│   Signals   │◀┘
            │   Store     │     │(risk,score,  │     │(entries/   │
            │ (atomic)    │     │ regime)      │     │ exits)     │
            └──────┬──────┘     └─────────────┘     └─────────────┘
                   │
                   ▼
            ┌─────────────┐
            │  EventBus   │────▶ Dashboard / API / Logs
            │  (pub/sub)  │
            └─────────────┘
```

### 5.2 Backtest Flow (Target)

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Config    │────▶│   Cached    │────▶│   Shared    │
│   (YAML)    │     │   History   │     │  Indicators │
└─────────────┘     └─────────────┘     └──────┬──────┘
                                               │
┌─────────────┐     ┌─────────────┐     ┌────┴──────┐
│   Report    │◀────│  Realistic  │◀────│  Shared   │
│  (HTML/MD)  │     │   Costs     │     │  Signals  │
└─────────────┘     └─────────────┘     │ (entries/ │
                                          │  exits)   │
                                          └───────────┘
```

**Key:** Backtest and live use **identical** `uimp_core/signals/` modules. Only the data source and execution layer differ.

---

## 6. State & Persistence Model

### 6.1 State Schema (Single JSON File)

```json
{
  "version": "2.0",
  "last_updated": "2026-05-11T15:23:01+05:30",
  "session": {
    "date": "2026-05-11",
    "mode": "PAPER",
    "running": true,
    "strategy_name": "Conservative",
    "instruments": ["NIFTY", "BANKNIFTY"]
  },
  "instruments": {
    "NIFTY": {
      "symbol": "NSE:NIFTY50-INDEX",
      "market_open": true,
      "position": {
        "active": true,
        "direction": "LONG",
        "entry_type": "TL BREAK",
        "entry_price": 23450.0,
        "current_sl": 23420.0,
        "trail_stage": 2,
        "peak_premium_pct": 8.5,
        "bars_held": 6,
        "option_symbol": "NSE:NIFTY26MAY23450CE",
        "qty": 75
      },
      "daily_stats": {
        "trades": 2,
        "wins": 1,
        "losses": 0,
        "gross_pnl": 1250.0,
        "charges": 378.0,
        "net_pnl": 872.0
      },
      "last_candle_time": "15:20:00",
      "last_candle": { "open": 23480, "high": 23510, "low": 23460, "close": 23495, "volume": 45000 }
    }
  },
  "risk": {
    "daily_drawdown_pct": -0.87,
    "circuit_breaker_active": false,
    "entry_blocked": false,
    "consecutive_losses": 0
  },
  "agents": {
    "risk_guardian": { "tightened": false, "recent_alerts": [] },
    "signal_scorer": { "disabled_types": [], "entry_types": {} },
    "regime_detector": { "dominant": "TRENDING", "regimes": {} }
  },
  "execution_quality": {
    "avg_slippage_pts": 1.2,
    "avg_spread_pct": 0.015,
    "orders": []
  }
}
```

### 6.1a StateStore Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          STATE STORE (Single Source of Truth)               │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│   ┌─────────────────────────────────────────────────────────────────────┐  │
│   │                        StateStore (Python class)                     │  │
│   │  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌────────────┐ │  │
│   │  │  _state     │  │_instrument_ │  │ _feed_buffer │  │_order_map  │ │  │
│   │  │  dict       │  │  states     │  │ deque(1000) │  │ dict       │ │  │
│   │  │             │  │  dict       │  │             │  │            │ │  │
│   │  │ O(1) lookup│  │ O(1) access │  │ O(1) append │  │ O(1) lookup│ │  │
│   │  └─────────────┘  └─────────────┘  └─────────────┘  └────────────┘ │  │
│   │  ┌─────────────┐  ┌─────────────┐                                 │  │
│   │  │_active_pos  │  │_trade_log   │                                 │  │
│   │  │ set()       │  │_buffer      │                                 │  │
│   │  │ O(1) test   │  │ list[]      │                                 │  │
│   │  └─────────────┘  └─────────────┘                                 │  │
│   │                           │                                        │  │
│   │                           ▼                                        │  │
│   │  ┌─────────────────────────────────────────────────────────────┐  │  │
│   │  │                    PERSISTENCE LAYER                         │  │  │
│   │  │                                                              │  │  │
│   │  │   HOT PATH (<10ms)              COLD PATH (background)       │  │  │
│   │  │   ┌─────────────────┐         ┌──────────────────────┐     │  │  │
│   │  │   │ DeltaLog (JSONL)│         │ Full Snapshot (JSON) │     │  │  │
│   │  │   │ ┌─────────────┐ │         │ ┌──────────────────┐ │     │  │  │
│   │  │   │ │{"op":"set", │ │         │ │ Atomic write:   │ │     │  │  │
│   │  │   │ │ "key":"k",  │ │         │ │ tmp → fsync →   │ │     │  │  │
│   │  │   │ │ "val":"v"} │ │         │ │ rename          │ │     │  │  │
│   │  │   │ │ append-only │ │         │ │ O(1) metadata   │ │     │  │  │
│   │  │   │ └─────────────┘ │         │ └──────────────────┘ │     │  │  │
│   │  │   │ O(1) per write  │         │ Every entry/exit     │     │  │  │
│   │  │   └─────────────────┘         └──────────────────────┘     │  │  │
│   │  └─────────────────────────────────────────────────────────────┘  │  │
│   └─────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│   CONSUMERS (read-only snapshots):                                         │
│   ┌────────────┐  ┌────────────┐  ┌────────────┐  ┌────────────┐          │
│   │ Dashboard  │  │   CLI      │  │   API      │  │   Agents   │          │
│   │ (Streamlit)│  │ (terminal) │  │ (FastAPI)  │  │(risk,score)│          │
│   │            │  │            │  │            │  │            │          │
│   │ snapshot() │  │ snapshot() │  │ snapshot() │  │ snapshot() │          │
│   └────────────┘  └────────────┘  └────────────┘  └────────────┘          │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

### 6.2 Persistence Rules

| Trigger | Action | Performance |
|---------|--------|-------------|
| Every entry/exit | Full state snapshot to disk | ~5ms (JSON, <100KB) |
| Every 5s (status writer) | Incremental delta write | ~1ms (only changed keys) |
| EOD | Rotate to `history/YYYY-MM-DD.json`, reset | Batch |
| Circuit breaker | Snapshot + halt flag + alert | Immediate |

### 6.3 Recovery Flow

```
Process starts
    │
    ▼
Check state file exists?
    ├── No → Fresh start
    └── Yes → Check date match?
            ├── No → Archive old, fresh start
            └── Yes → Validate integrity (schema version, required keys)
                    ├── Invalid → Backup + fresh start + alert
                    └── Valid → Load into StateStore
                              → Resume trader threads
                              → Emit "SESSION_RESTORED" event
```

### 6.3a Position Finite State Machine

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                     POSITION LIFECYCLE (Finite State Machine)               │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│                              ┌─────────┐                                    │
│                              │  IDLE   │                                    │
│                              │ (no pos)│                                    │
│                              └────┬────┘                                    │
│                                   │ signal + validate_entry()               │
│                                   ▼                                         │
│                    ┌─────────────────────────────┐                         │
│                    │        ENTERING               │                         │
│                    │  (order placed, not filled) │                         │
│                    └─────────────┬───────────────┘                         │
│                                  │ fill confirmed / rejected                │
│                    ┌─────────────┴───────────────┐                         │
│                    │                               │                         │
│                    ▼                               ▼                         │
│         ┌─────────────────┐              ┌─────────────────┐                │
│         │    ACTIVE       │              │  ENTRY_FAILED   │                │
│         │  (position open)│              │  (back to IDLE) │                │
│         └────────┬────────┘              └─────────────────┘                │
│                  │                                                          │
│         ┌────────┼────────┐                                                 │
│         │        │        │                                                 │
│         ▼        ▼        ▼                                                 │
│   ┌────────┐ ┌────────┐ ┌──────────┐                                       │
│   │ TP1_HIT│ │ TP2_HIT│ │ TRAIL_SL │                                       │
│   │(lock 5%)│ │(lock 8%)│ │(stage ↑) │                                       │
│   └───┬────┘ └───┬────┘ └────┬─────┘                                       │
│       │          │           │                                               │
│       └──────────┼───────────┘                                               │
│                  │                                                           │
│         ┌────────┼────────┐                                                  │
│         │        │        │                                                  │
│         ▼        ▼        ▼                                                  │
│   ┌────────┐ ┌────────┐ ┌──────────┐                                        │
│   │ SL_HIT │ │ST_FLIP │ │ SESSION  │                                        │
│   │ (loss) │ │ (exit) │ │  CLOSE   │                                        │
│   └───┬────┘ └────┬───┘ └────┬─────┘                                        │
│       │           │          │                                               │
│       └───────────┼──────────┘                                               │
│                   │                                                          │
│                   ▼                                                          │
│          ┌─────────────────┐                                                │
│          │   EXITING         │                                                │
│          │ (order to close)  │                                                │
│          └─────────┬─────────┘                                                │
│                    │ fill confirmed                                            │
│                    ▼                                                          │
│          ┌─────────────────┐                                                │
│          │    CLOSED       │──────→ Record trade → Update stats → Cooldown  │
│          │ (back to IDLE)  │                                                │
│          └─────────────────┘                                                │
│                                                                             │
│   STATE GUARDS (valid transitions only):                                   │
│   - ENTERING → ACTIVE requires fill_price > 0                             │
│   - ACTIVE → EXITING requires any exit condition true                      │
│   - EXITING → CLOSED requires order status = FILLED                        │
│   - No re-entry during cooldown (5-25 bars depending on last outcome)    │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 7. Deployment Architecture

### 7.1 Local Development

```
┌─────────────────────────────────────────┐
│              Local Machine              │
│  ┌─────────────┐   ┌─────────────┐    │
│  │  Streamlit  │◄──│  FastAPI    │    │
│  │  Dashboard  │   │  (port 8000)│   │
│  │  (port 8501)│   └──────┬──────┘   │
│  └─────────────┘          │           │
│                           ▼           │
│                    ┌─────────────┐    │
│                    │  uimp_core  │    │
│                    │  (state +   │    │
│                    │   engine)   │    │
│                    └──────┬──────┘    │
│                           │           │
│                    ┌──────┴──────┐    │
│                    │ Fyers API   │    │
│                    │ (Internet)  │    │
│                    └─────────────┘    │
└─────────────────────────────────────────┘
```

### 7.2 VPS / Cloud Deployment

```
┌──────────────────────────────────────────────┐
│                 VPS / Cloud                    │
│                                                │
│  ┌────────────┐      ┌────────────────────┐  │
│  │   Nginx    │─────▶│  uimp_api (Docker) │  │
│  │  (reverse  │◀─────│  FastAPI + core    │  │
│  │   proxy)   │      └────────────────────┘  │
│  └─────┬──────┘             │                  │
│        │                    │                  │
│        │             ┌──────┴──────┐          │
│        │             │  SQLite/    │          │
│        │             │  Postgres   │          │
│        │             │  (trades)   │          │
│        │             └─────────────┘          │
│        │                                       │
│  ┌─────┴──────┐      ┌────────────────────┐   │
│  │  Streamlit │◀─────│  uimp_dashboard    │   │
│  │  (optional │      │  (Docker)          │   │
│  │   remote)  │      └────────────────────┘   │
│  └────────────┘                                 │
│                                                │
│  ┌─────────────────────────────────────────┐ │
│  │  systemd / cron: scheduler, optimizer,   │ │
│  │  EOD reports (headless Python scripts) │ │
│  └─────────────────────────────────────────┘ │
│                                                │
└────────────────────────────────────────────────┘
```

### 7.3 Container Strategy

```dockerfile
# Dockerfile.uimp_core
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml .
RUN pip install -e ".[core]"
COPY uimp_core/ ./uimp_core/
CMD ["python", "-m", "uimp_api.main"]

# Dockerfile.uimp_dashboard
FROM python:3.12-slim
WORKDIR /app
RUN pip install -e ".[dashboard]"
COPY uimp_dashboard/ ./uimp_dashboard/
CMD ["streamlit", "run", "uimp_dashboard/app.py", "--server.port=8501"]
```

**Docker Compose:**
```yaml
services:
  api:
    build:
      context: .
      dockerfile: Dockerfile.uimp_core
    ports: ["8000:8000"]
    volumes: ["./data:/app/data"]
    environment:
      - FYERS_APP_ID=${FYERS_APP_ID}
      - FYERS_TOKEN=${FYERS_TOKEN}

  dashboard:
    build:
      context: .
      dockerfile: Dockerfile.uimp_dashboard
    ports: ["8501:8501"]
    depends_on: [api]
```

---

## 8. Technology Stack

| Layer | Current | Target | Rationale |
|-------|---------|--------|-----------|
| **Language** | Python 3.12 | Python 3.12 | Keep |
| **Package Manager** | venv + pip | Poetry | Reproducible lockfile, dev deps |
| **DataFrames** | pandas | pandas + polars (optional) | Polars 10x faster for large backtests |
| **Caching** | None | pyarrow/parquet | Local cache for 1yr 5min = ~2MB |
| **API** | None | FastAPI | Headless operation, async, auto-docs |
| **UI** | Streamlit monolith | Streamlit pages + FastAPI backend | Thin UI layer, reusable API |
| **State** | Scattered JSON | Atomic JSON + SQLite | ACID for trade records |
| **Events** | Direct coupling | EventBus (from orchestrator) + redis (cloud) | Decoupled agents |
| **Tests** | None | pytest + hypothesis | Regression prevention |
| **CI/CD** | None | GitHub Actions | Automated tests on PR |
| **Deployment** | Manual | Docker + docker-compose | Reproducible deploys |

---

## 9. Migration Roadmap

### Phase 1: Foundation (Week 1–2)
**Goal:** Extract shared signal logic without breaking existing files.

- [ ] Create `uimp_core/signals/` package
- [ ] Move `compute_indicators()` from backtest → `uimp_core/indicators/`
- [ ] Move `compute_smc_state()` from backtest → `ump_core/smc/`
- [ ] Move `generate_signal()` and `check_exits()` → `uimp_core/signals/`
- [ ] Make backtest import from `uimp_core` (keep live trader untouched for now)
- [ ] Add `tests/integration/test_backtest_live_parity.py` (will fail initially)

### Phase 2: Broker Abstraction (Week 3)
**Goal:** Decouple from Fyers.

- [ ] Create `uimp_core/execution/broker/base.py`
- [ ] Extract Fyers-specific code from live trader → `fyers.py`
- [ ] Create `paper.py` with configurable slippage model
- [ ] Wire `LiveTrader` to use `BrokerAdapter` interface
- [ ] Add `tests/integration/test_broker_paper.py`

### Phase 3: State Unification (Week 4)
**Goal:** One source of truth.

- [ ] Create `uimp_core/state/store.py`
- [ ] Replace `live_session_state.json` + `live_status.json` with unified store
- [ ] Update dashboard to read from StateStore (not session_state threads)
- [ ] Add auto-recovery tests

### Phase 4: API Layer (Week 5–6)
**Goal:** Headless operation.

- [ ] Scaffold FastAPI app with `/status`, `/deploy`, `/backtest`
- [ ] Move dashboard from direct imports to API calls
- [ ] Add async backtest job queue (background tasks)
- [ ] Deploy locally with docker-compose

### Phase 5: UI Refactor (Week 7–8)
**Goal:** Modular, safe, non-flickering dashboard.

- [ ] Split `uimp_v7_unified.py` into Streamlit multipage app
- [ ] Implement safety gates (typed confirmation for live)
- [ ] Add execution quality panel, risk thermometer
- [ ] Add V10 monitor page

### Phase 6: Hardening (Week 9–10)
**Goal:** Production reliability.

- [ ] Unit tests for all `uimp_core/` modules (target: 80% coverage)
- [ ] Property-based tests for signal generation (`hypothesis`)
- [ ] Cost-stress backtests (1.5x, 2x costs)
- [ ] Paper-to-live migration wizard
- [ ] Documentation + runbook

---

## 10. Risk & Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Refactor breaks live trading | Medium | Critical | **Parallel run:** Keep legacy files, run new + old side-by-side in paper mode for 2 weeks. Compare trade logs byte-for-byte. |
| Performance regression (JSON state) | Low | Medium | Benchmark state read/write before/after. Fallback to SQLite if JSON > 50ms. |
| Fyers API changes | Medium | High | Broker abstraction means only `fyers.py` changes. Test with mock adapter. |
| Team resistance to new structure | Medium | Medium | Phase 1 is additive (new package), not destructive. Legacy files remain untouched until parity proven. |
| Over-engineering | Medium | Medium | Strict rule: no microservices. Monorepo + Docker. API is optional for solo users. |
| Data loss during state migration | Low | Critical | Migration script: `scripts/migrate_legacy_logs.py` reads old format, writes new. Always backup first. |

---

## Appendix A: Current vs Target — File Mapping

| Current File | Target Location | Notes |
|--------------|-----------------|-------|
| `src/uimp_v7_fyers_backtest.py` | `uimp_core/indicators/*`, `uimp_core/smc/*`, `uimp_core/backtest/*` | Split into modules |
| `src/uimp_v7_live_trader.py` | `uimp_core/live/*`, `uimp_core/execution/*` | OrderManager → broker adapter |
| `src/uimp_v7_unified.py` | `uimp_dashboard/pages/*.py` | Multipage Streamlit |
| `src/uimp_v7_orchestrator.py` | `uimp_core/state/events.py`, `uimp_core/agents/*` | Already good — relocate |
| `src/uimp_v7_optimizer.py` | `uimp_core/agents/optimizer.py` | Relocate |
| `src/uimp_v9_learning_engine.py` | `uimp_core/learning/*` | Relocate + expand |
| `uimp_v10_live.py` | `uimp_cli/v10.py` + `uimp_dashboard/pages/05_v10_monitor.py` | CLI stays; add API + UI |
| `run_optimize_85.py` | `uimp_cli/optimize.py` | Relocate |

## Appendix B: Decision Log

| Decision | Alternatives Considered | Rationale |
|----------|------------------------|-----------|
| Monorepo vs multi-repo | Multi-repo (separate core/dashboard) | Monorepo: single PR can change signal + UI. Simpler for solo developer. |
| FastAPI vs Flask | Flask, Django, no API | FastAPI: async native, auto-generated OpenAPI docs, Pydantic validation. |
| Streamlit vs React | React + Next.js, Dash, Gradio | Streamlit: fastest for data apps. Keep but thin it. React considered for v2 if team grows. |
| Parquet vs HDF5 | HDF5, Feather, raw CSV | Parquet: compression, columnar, pandas/polars native. |
| JSON vs SQLite state | SQLite, Redis, YAML | JSON: human-readable for debugging. SQLite considered for v2 if concurrent writers scale. |
| Poetry vs pip | pip + requirements.txt, conda | Poetry: lockfile guarantees reproducibility. Dev/prod dependency separation. |

---

## 11. Performance-First Design Principles

In live trading, **latency is profit**. A 200ms delay between signal generation and order placement can turn a winning entry into slippage. The architecture must treat performance as a first-class constraint, not an afterthought.

### 11.1 Latency Budget (End-to-End)

| Stage | Budget | Current Estimate | Target |
|-------|--------|------------------|--------|
| Fetch 5min candle | — | 300–800ms | 300ms (cached warm) |
| Indicator computation | **<50ms** | 20–100ms | 20ms (vectorized) |
| SMC state + scoring | **<30ms** | 10–50ms | 10ms |
| Signal validation | **<10ms** | 5–20ms | 5ms |
| Broker order placement | — | 150–400ms | 150ms |
| State persistence | **<10ms** | 50–200ms | 5ms (delta write) |
| **Total per cycle** | **<500ms** | 500–1500ms | **<300ms** |

> Rule: Any operation exceeding its budget must be async, batched, or moved out of the hot path.

### 11.2 Hot Path vs Cold Path

```
┌─────────────────────────────────────────────────────────────┐
│  HOT PATH  (every 5min cycle, must be <300ms total)        │
│  ├── Fetch latest candle                                    │
│  ├── Append to rolling window                               │
│  ├── Update indicators (vectorized, incremental)            │
│  ├── Check exits + generate signal                          │
│  ├── Validate entry (price drift, SL proximity)             │
│  ├── Place/modify/cancel orders                             │
│  └── Delta state write (append-only)                        │
├─────────────────────────────────────────────────────────────┤
│  WARM PATH  (every 1–5 cycles, can be 100–500ms)            │
│  ├── Regime detection (ADX, ATR expansion)                  │
│  ├── Agent checks (risk guardian, signal scorer)            │
│  └── Learning engine adaptation                             │
├─────────────────────────────────────────────────────────────┤
│  COLD PATH  (async, background thread)                      │
│  ├── Full state snapshot to disk                            │
│  ├── Dashboard status JSON write                            │
│  ├── EOD report generation                                  │
│  └── Optimizer analysis                                     │
└─────────────────────────────────────────────────────────────┘
```

### 11.2a Latency Budget Timeline (per 5-minute cycle)

```
Cycle Start (t=0ms)
    │
    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  t=0        t=20ms      t=50ms      t=80ms      t=200ms      t=300ms      │
│   │           │           │           │            │            │        │
│   ▼           ▼           ▼           ▼            ▼            ▼        │
│  ┌─┐         ┌─┐         ┌─┐         ┌─┐          ┌─┐          ┌─┐      │
│  │F│         │I│         │S│         │V│          │B│          │D│      │
│  │e│         │n│         │i│         │a│          │r│          │e│      │
│  │t│         │d│         │g│         │l│          │o│          │l│      │
│  │c│         │i│         │n│         │i│          │k│          │t│      │
│  │h│         │c│         │a│         │d│          │e│          │a│      │
│  │ │         │a│         │l│         │a│          │r│          │ │      │
│  │ │         │t│         │ │         │t│          │ │          │ │      │
│  │ │         │o│         │ │         │i│          │ │          │ │      │
│  │ │         │r│         │ │         │o│          │ │          │ │      │
│  │ │         │s│         │ │         │n│          │ │          │ │      │
│  │ │         │ │         │ │         │ │          │ │          │ │      │
│  └─┘         └─┘         └─┘         └─┘          └─┘          └─┘      │
│   │           │           │           │            │            │        │
│   ▼           ▼           ▼           ▼            ▼            ▼        │
│ 300ms        20ms        30ms        10ms        150ms          5ms      │
│ (cached)   (vectorized) (pure fn)  (SL check)  (network)   (append)     │
│                                                                            │
│ HOT PATH total: 80ms  ─────────────────────────────┘                      │
│ ASYNC I/O total: 150ms ───────────────────────────────┘                    │
│ DELTA WRITE: 5ms ─────────────────────────────────────────────┘              │
│                                                                            │
│ BUDGET: <300ms total ████████████████████████████████████░░░ 90% used    │
└────────────────────────────────────────────────────────────────────────────┘

Legend:
  F = Fetch candle (cached warm path)
  I = Indicators (vectorized numpy/pandas)
  S = Signal generation + SMC state (pure functions)
  V = Validation (price drift, SL proximity check)
  B = Broker order placement (async HTTP, parallel with next cycle prep)
  D = Delta state write (append-only JSONL)
```

### 11.3 Async-By-Default for I/O

All I/O operations (broker API calls, disk writes, dashboard polling) must be async or offloaded to threads. The main trading loop must **never block** on:
- Network requests (use `aiohttp` / `httpx` async clients)
- File system sync (`fsync` only on cold-path snapshots)
- Logging (use `logging.handlers.QueueHandler` + background thread)
- Dashboard rendering (separate process)

### 11.4 Pre-Allocation & Object Pooling

| Anti-Pattern | Performance Hit | Fix |
|--------------|----------------|-----|
| Creating new `dict`/`list` per candle | GC pressure, 50–100µs alloc | Pre-allocate ring buffers, mutate in place |
| `pd.DataFrame.append()` (row-wise) | O(n²), 10–50ms per append | Pre-allocate numpy array, maintain write pointer |
| String concatenation for symbols | 5–10µs per concat | Intern symbol strings at startup, use object pool |
| New `datetime` objects per tick | 2–5µs each | Use integer timestamps (Unix ms), format only for display |

---

## 12. DSA Recommendations by Component

### 12.1 StateStore — `O(1)` Everything

**Current:** `st.session_state` dict + JSON file. Thread-unsafe, full rewrite on every update.

**Target:**

```python
class StateStore:
    """
    Data Structures:
    - _state: dict[str, Any]          → O(1) key lookup
    - _instrument_states: dict[str, InstrumentState] → O(1) per-instrument access
    - _feed_buffer: deque(maxlen=1000) → O(1) append, O(1) popleft, bounded memory
    - _trade_log_buffer: list[TradeRecord] → O(1) append, batch flush to disk
    - _order_map: dict[str, Order]    → O(1) order_id lookup
    - _active_positions: set[str]      → O(1) membership test (which symbols have position)
    """
```

**Persistence strategy (atomic, O(1) metadata):**
```python
def _atomic_write(path: Path, data: dict):
    """
    Algorithm: Write to temp file, fsync, rename.
    Complexity: O(n) for data size (unavoidable), O(1) for atomic commit.
    Never corrupts original file on crash.
    """
    tmp = path.with_suffix('.tmp')
    with open(tmp, 'w') as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)  # O(1) atomic metadata update
```

**Delta writes for hot path:**
```python
class DeltaLog:
    """
    Structure: Append-only JSONL file.
    Each line = one mutation: {"op": "set", "key": "NIFTY.position.sl", "val": 23420.0}
    Recovery: Replay log on top of base snapshot.
    Complexity: Write = O(1) append. Recovery = O(deltas) but cold-path only.
    """
```

### 12.2 Signal Pipeline — Vectorized `O(n)`

**Current:** pandas DataFrame with `.iterrows()` and Python loops in some places.

**Target:** All indicator operations are vectorized over the full DataFrame.

```python
# uimp_core/indicators/trend.py
def calc_ema_vec(prices: np.ndarray, span: int) -> np.ndarray:
    """
    Algorithm: Exponential weighted moving average (EWMA).
    Complexity: O(n) for n bars. Single pass.
    Memory: O(n) output array.
    """
    # pandas ewm is already vectorized Cython — use it directly
    return pd.Series(prices).ewm(span=span, adjust=False).mean().values

def calc_supertrend_vec(h: np.ndarray, l: np.ndarray, c: np.ndarray,
                        period: int = 10, mult: float = 3.0) -> tuple[np.ndarray, np.ndarray]:
    """
    Algorithm: Rolling ATR → upper/lower bands → direction flip detection.
    Complexity: O(n) single pass after ATR calc.
    Memory: O(n) for ATR, ub, lb, st, direction arrays.
    NOTE: The existing iterative SuperTrend loop CANNOT be fully vectorized
    due to path dependence (today's band depends on yesterday's close + band).
    However, we minimize Python overhead by using numba @njit for the loop.
    """
```

**Numba for unavoidable loops:**
```python
from numba import njit

@njit(cache=True)
def _supertrend_loop(ub, lb, close, out_st, out_dir):
    """
    Algorithm: Iterative state update.
    Complexity: O(n) — unavoidable due to path dependence.
    Speed: numba JIT compiles to machine code. ~50x faster than raw Python loop.
    """
    n = len(close)
    for i in range(1, n):
        # ... SuperTrend logic ...
        pass
```

### 12.3 OrderManager — Hash Map + Min-Heap

```python
class OrderManager:
    """
    Data Structures:
    - _orders: dict[str, Order]          → O(1) lookup by order_id
    - _pending_expiry: list[tuple[float, str]] → Min-heap by expiry time
      → O(log n) insert, O(1) peek, O(log n) pop for timeout checks
    - _symbol_orders: dict[str, set[str]] → O(1) find all orders for a symbol
    """
```

**Why min-heap for timeouts?**
- Every cycle, check if any pending orders expired.
- With a list: scan all orders = O(n).
- With a min-heap: check only earliest = O(1) peek, O(log n) pop if expired.
- At 5min cycle with 20 orders: heap saves ~20 dict lookups per cycle.

### 12.4 EventBus — Topic Hash Map + Ring Buffer

```python
class EventBus:
    """
    Data Structures:
    - _subscribers: dict[str, list[Callable]] → O(1) topic lookup, O(m) notify m subscribers
    - _history: deque(maxlen=1000)            → O(1) append, bounded memory, auto-evict old
    - _event_counter: int (atomic increment)  → No lock needed with threading.Lock wrapper
    """
```

**Bounded memory guarantee:** `deque(maxlen=1000)` ensures feed history never exceeds 1000 events. Old events auto-dropped in O(1). Current code uses `deque(maxlen=1000)` — keep this.

### 12.5 Trade Log — Append-Only File + B-Tree Index

```python
class TradeLog:
    """
    Data Structures:
    - _daily_file: Append-only JSONL → O(1) per trade write (no seek, no rewrite)
    - _in_memory_index: dict[str, list[int]] → O(1) find file offsets by instrument/date
      (for dashboard filtering without full scan)
    - _running_totals: dict[str, DailyStats] → O(1) update cumulative P&L per instrument
    """
```

**Why append-only?**
- Opening a file, seeking to end, writing 200 bytes = O(1).
- Opening, rewriting entire JSON = O(n) where n = all trades.
- At 50 trades/day, append-only is ~100x faster.

### 12.6 Backtest Engine — Event Queue + Sorted Containers

```python
class BacktestEngine:
    """
    Data Structures:
    - _prices: np.ndarray (OHLCV) → Vectorized indicator calc = O(n)
    - _signals: list[SignalEvent] → Pre-computed signals, sorted by bar index
    - _orders: heapq of OrderEvent → O(log n) insert, O(1) peek next execution
    - _positions: dict[str, Position] → O(1) lookup per instrument
    - _equity_curve: list[float] → O(1) append per bar
    """
```

**Why event queue?**
- Current backtest iterates bars → checks exits → checks entries sequentially.
- Event-driven: process all market events (candle, signal, order fill, SL trigger) in timestamp order.
- Correctly models "SL hit mid-bar" vs "entry at bar close."
- Heapq ensures O(log n) ordering of simultaneous events.

### 12.7 Data Cache — Time-Series Column Store

```python
class DataCache:
    """
    Data Structures:
    - _store: dict[str, pd.DataFrame] → Symbol → DataFrame lookup O(1)
    - Each DataFrame: datetime-indexed → O(log n) row lookup by timestamp (B-tree under hood)
    - On-disk: Parquet (columnar) → O(1) column projection, O(k) read for k rows
    """
```

**Why parquet over CSV?**
- CSV: O(n) read to parse, loads all columns even if only `close` needed.
- Parquet: metadata stores column offsets → read only required columns = O(k) where k = rows read.
- Compression: 1yr 5min NIFTY = ~12MB CSV → ~2MB parquet.

### 12.8 Option Chain — Hash Map + Filtered Views

```python
class OptionChain:
    """
    Data Structures:
    - _chain: dict[float, StrikeData] → O(1) strike lookup
    - _strikes: sorted list[float] → O(log n) find nearest ATM (bisect)
    - _by_type: dict[str, set[float]] → O(1) get all CE or PE strikes
    - _liquidity_heap: list[tuple[float, float]] → Max-heap by (volume, OI) for best strike selection
    """
```

**Strike selection algorithm:**
```python
def select_strike(chain: OptionChain, spot: float, target_delta: float) -> float:
    """
    Algorithm:
    1. Find ATM via bisect_left on sorted strikes = O(log n)
    2. Scan outward ±3 strikes to find delta closest to target = O(1) (bounded scan)
    3. Filter by liquidity (min volume, max spread) = O(1)
    Total: O(log n) where n = number of strikes (~20-40). Effectively O(1).
    """
```

### 12.9 DSA Cheat Sheet for Trading Systems

| Component | Recommended DS | Time Complexity | Space Complexity | Why |
|-----------|---------------|-----------------|------------------|-----|
| Instrument lookup | Hash map (dict) | O(1) avg | O(n) | Fast symbol resolution |
| Price history query | B-tree index (DataFrame) | O(log n) | O(n) | Range queries, time-series alignment |
| Rolling window calc | Deque / Ring buffer | O(1) push/pop | O(w) window size | Bounded memory, incremental update |
| Signal ordering | Sorted list / Heap | O(log n) insert | O(n) | Time-priority event processing |
| Feed history | Deque(maxlen=k) | O(1) append | O(k) | Auto-eviction, bounded growth |
| Order lookup | Hash map | O(1) | O(n) | Fast order_id → order resolution |
| Order timeout check | Min-heap | O(1) peek | O(n) | Check only nearest expiry |
| Position membership | Hash set | O(1) | O(n) | "Do we have a position on NIFTY?" |
| Trade log write | Append-only file | O(1) amortized | O(1) extra | No rewrite, crash-safe |
| State persistence | Atomic file write (tmp+rename) | O(n) data size | O(1) extra | Never corrupts on crash |
| String keys | String interning / Enum | O(1) compare | O(n) distinct | Avoid repeated string hashing |
| Hot objects | `__slots__` classes | Faster attr access | Less memory | Avoid per-instance `__dict__` |

### 12.9a Data Structure Visual Diagrams

#### Hash Map (dict) — Instrument Lookup

```
┌─────────────────────────────────────────────────────────────┐
│  Instrument Lookup Table                                   │
│  ┌─────────────────────────────────────────────────────┐   │
│  │  Hash Function: hash("NIFTY") → bucket index 3    │   │
│  │                                                     │   │
│  │  Bucket 0: ["BANKNIFTY"] → InstrumentConfig       │   │
│  │  Bucket 1: []                                        │   │
│  │  Bucket 2: ["SENSEX"] → InstrumentConfig          │   │
│  │  Bucket 3: ["NIFTY"] ────→ InstrumentConfig ◄────── │   │
│  │  Bucket 4: []                                        │   │
│  │  Bucket 5: ["CRUDEOIL"] → InstrumentConfig        │   │
│  │                                                     │   │
│  │  Lookup "NIFTY": hash → bucket 3 → scan 1 item    │   │
│  │  Time: O(1) average, O(n) worst-case (collision)    │   │
│  └─────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────┘
```

#### Ring Buffer (deque) — Rolling Window / Feed History

```
┌─────────────────────────────────────────────────────────────┐
│  Circular Buffer (window=5 bars)                           │
│                                                             │
│     ┌───┐ ┌───┐ ┌───┐ ┌───┐ ┌───┐                        │
│     │15 │ │16 │ │17 │ │18 │ │19 │  ← newest at write_ptr  │
│     └───┘ └───┘ └───┘ └───┘ └───┘                        │
│       0     1     2     3     4                           │
│                                                             │
│  Write pointer at index 0 (wraps):                         │
│  Push 20 → overwrite index 0 → write_ptr = 1              │
│                                                             │
│     ┌───┐ ┌───┐ ┌───┐ ┌───┐ ┌───┐                        │
│     │20 │ │16 │ │17 │ │18 │ │19 │                        │
│     └───┘ └───┘ └───┘ └───┘ └───┘                        │
│       0     1     2     3     4                           │
│                                                             │
│  Time: O(1) push, O(1) pop, O(w) read full window         │
│  Space: O(w) — bounded, never grows                       │
└─────────────────────────────────────────────────────────────┘
```

#### Min-Heap — Order Timeout Check

```
┌─────────────────────────────────────────────────────────────┐
│  Pending Orders Min-Heap (by expiry timestamp)             │
│                                                             │
│           ┌─────────────┐                                   │
│           │  10:05:30   │  ← earliest expiry (root)         │
│           │  order_42   │                                   │
│           └──────┬──────┘                                   │
│         ┌──────┴──────┐                                   │
│    ┌────┴────┐    ┌───┴─────┐                             │
│    │10:05:45 │    │10:06:00 │                              │
│    │ order_7 │    │ order_13│                              │
│    └────┬────┘    └────┬────┘                             │
│  ┌──────┴──┐      ┌────┴────┐                            │
│  │10:06:15 │      │10:06:30  │                             │
│  │ order_3 │      │ order_9  │                             │
│  └─────────┘      └─────────┘                             │
│                                                             │
│  Check expiry: peek root = O(1)                             │
│  If expired: pop root + percolate down = O(log n)          │
│  Insert new: percolate up = O(log n)                      │
│  vs. linear scan all = O(n)                               │
└─────────────────────────────────────────────────────────────┘
```

#### Event Queue (heapq) — Backtest Event-Driven Engine

```
┌─────────────────────────────────────────────────────────────┐
│  Event Priority Queue (sorted by timestamp)                │
│                                                             │
│  ┌───────────────────────────────────────────────────────┐  │
│  │  Priority │  Timestamp  │  Event Type  │  Payload   │  │
│  ├───────────────────────────────────────────────────────┤  │
│  │     1     │  09:35:00   │  CANDLE      │  NIFTY ohlc│  │
│  │     2     │  09:35:00   │  SIGNAL      │  LONG TL   │  │
│  │     3     │  09:35:02   │  ORDER_FILL  │  entry@23500│  │
│  │     4     │  09:35:15   │  CANDLE      │  NIFTY ohlc│  │
│  │     5     │  09:35:15   │  SL_TRIGGER  │  stop@23480 │  │
│  │     6     │  09:35:15   │  ORDER_FILL  │  exit@23478 │  │
│  └───────────────────────────────────────────────────────┘  │
│                                                             │
│  Process: pop minimum priority event → handle → repeat     │
│  Insert: push with auto-sort = O(log n)                     │
│  Next event: peek minimum = O(1)                            │
│                                                             │
│  This models "SL hit 2 seconds into bar" correctly          │
│  vs. sequential bar-by-bar which misses intra-bar events    │
└─────────────────────────────────────────────────────────────┘
```

#### Append-Only Log — Trade Records

```
┌─────────────────────────────────────────────────────────────┐
│  Trade Log File (append-only JSONL)                        │
│                                                             │
│  ┌───────────────────────────────────────────────────────┐  │
│  │  Offset │  Record                                      │  │
│  ├───────────────────────────────────────────────────────┤  │
│  │   0     │  {"ts":"09:35","inst":"NIFTY","pnl":+850}   │  │
│  │   156   │  {"ts":"10:15","inst":"BN","pnl":-420}     │  │
│  │   312   │  {"ts":"11:05","inst":"NIFTY","pnl":+1200}  │  │
│  │   468   │  {"ts":"14:20","inst":"BN","pnl":-380}     │  │
│  │   ...   │  ...                                         │  │
│  │  EOF    │  ← write pointer (O(1) seek to end)        │  │
│  └───────────────────────────────────────────────────────┘  │
│                                                             │
│  Write: seek to EOF, write 150 bytes = O(1)                │
│  vs. rewrite: load 10MB JSON, parse, mutate, dump = O(n)   │
│  Memory: O(1) — only in-memory index if filtering needed  │
└─────────────────────────────────────────────────────────────┘
```

---

## 13. Memory & GC Management

Python's garbage collector is a latency risk. The trading loop must minimize allocations in the hot path.

### 13.1 `__slots__` for Hot Classes

```python
class Signal:
    """
    Without __slots__: each instance has a __dict__ (hash table) + overhead = ~72 bytes.
    With __slots__: fixed array of attributes = ~56 bytes, faster access, no GC dict scan.
    """
    __slots__ = ('instrument', 'direction', 'entry_type', 'score', 'conf',
                 'entry_price', 'sl_price', 'tp1_price', 'tp2_price',
                 'timestamp', 'bars_projected')
```

**Apply `__slots__` to:** `Signal`, `Position`, `Order`, `TradeRecord`, `Candle` — all high-frequency objects.

### 13.2 Pre-Allocated Buffers

```python
class IndicatorBuffer:
    """
    Instead of creating new Series every cycle, maintain a rolling window buffer.
    Algorithm: Circular array with write pointer.
    Complexity: O(1) update (overwrite oldest), O(w) read for full window.
    """
    def __init__(self, window: int):
        self._buf = np.zeros(window, dtype=np.float64)
        self._ptr = 0
        self._window = window

    def push(self, val: float):
        self._buf[self._ptr] = val
        self._ptr = (self._ptr + 1) % self._window

    def view(self) -> np.ndarray:
        """Return contiguous view from oldest to newest. O(1)."""
        return np.roll(self._buf, -self._ptr)
```

### 13.3 Avoid Implicit Copies

| Operation | Implicit Copy? | Cost | Fix |
|-----------|---------------|------|-----|
| `df.loc[row, 'col'] = val` | No | O(1) | Safe |
| `df['new'] = series` | No | O(n) | Acceptable (one-time) |
| `df.copy()` | Yes | O(n) | Only when truly needed |
| `df.iloc[-50:]` | Yes (slice copy) | O(k) | Use `.iloc[-50:].copy()` explicitly or view |
| `pd.concat([df1, df2])` | Yes | O(n+m) | Batch, don't concat in hot loop |
| `np.array(series)` | Yes | O(n) | Use `.values` or `.to_numpy()` |

### 13.4 GC Tuning for Trading

```python
import gc

# In live trader startup:
gc.set_threshold(700, 10, 10)  # Less frequent gen2 collections
# Or for ultra-low latency:
# gc.disable()  # Only if you fully control object lifecycle (advanced)
```

---

## 14. Concurrency Model (Lock-Free Where Possible)

### 14.1 The Problem with Current Threading

Current code spawns:
- 1 trader thread per timeframe
- 1 status writer thread per timeframe
- All mutate shared `st.session_state` or JSON files

**Race condition example:**
```
Trader thread:     reads position['sl'] = 23420
Trader thread:     computes new SL = 23450
Status thread:     writes position['sl'] = 23420 to JSON
Trader thread:     writes position['sl'] = 23450 to session_state
Dashboard:         reads JSON → shows stale 23420
```

### 14.2 Target: Single-Writer, Multi-Reader with Immutable Snapshots

```python
class AtomicState:
    """
    Pattern: Single-writer lock + immutable snapshot for readers.
    Algorithm:
    - Writer acquires lock, mutates dict in place, releases.
    - Readers call .snapshot() → deepcopy under lock → read copy lock-free.
    Complexity: Write = O(1) lock + O(m) mutation. Read = O(n) copy + O(1) per access.
    """
    def __init__(self):
        self._lock = threading.RLock()
        self._data: dict = {}

    def update(self, key: str, value):
        with self._lock:
            self._data[key] = value

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)
```

**Dashboard reads:** Call `.snapshot()` once per refresh cycle. All subsequent rendering uses the copy — no lock contention, no mid-render mutations.

### 14.3 Lock-Free Alternatives (Advanced)

For sub-millisecond updates, consider:
- **`atomicwrites` library** — already used pattern (tmp + rename)
- **`mmap` for shared state** — map JSON file to memory, readers see OS-cached version
- **Message passing (queue-based)** — Trader thread pushes events to `queue.Queue`. Status writer dequeues and batches writes. No shared mutable state.

**Recommended for Phase 1:** Queue-based message passing. Simple, correct, no shared state.

```python
# uimp_core/state/messaging.py
from queue import Queue

_state_queue: Queue[StateEvent] = Queue()

def publish_event(event: StateEvent):
    _state_queue.put_nowait(event)

class StateWriterThread(threading.Thread):
    def run(self):
        while True:
            event = _state_queue.get()  # Blocks until event available
            self._apply_delta(event)
            self._maybe_flush_to_disk()
```

### 14.3a Concurrency / Threading Model Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                    TARGET CONCURRENCY MODEL (Queue-Based)                     │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│   MAIN PROCESS                                                              │
│   ┌─────────────────────────────────────────────────────────────────────┐  │
│   │                                                                     │  │
│   │  ┌─────────────────────────────────────────────────────────────┐   │  │
│   │  │           TRADING LOOP (single thread, <300ms/cycle)       │   │  │
│   │  │                                                              │   │  │
│   │  │  1. Fetch candle (cached) ──────────────────────┐             │   │  │
│   │  │  2. Update indicators (vectorized)             │             │   │  │
│   │  │  3. Generate signal (pure function)            ├── HOT PATH  │   │  │
│   │  │  4. Validate entry                             │             │   │  │
│   │  │  5. Place order (async fire-and-forget) ───────┘             │   │  │
│   │  │  6. Publish state event to queue ──────► queue.Queue         │   │  │
│   │  │                                                              │   │  │
│   │  └─────────────────────────────────────────────────────────────┘   │  │
│   │                              │                                     │  │
│   │                              │ publish(StateEvent)                 │  │
│   │                              ▼                                     │  │
│   │  ┌─────────────────────────────────────────────────────────────┐   │  │
│   │  │              STATE WRITER THREAD (background)                │   │  │
│   │  │                                                              │   │  │
│   │  │  while True:                                               │   │  │
│   │  │      event = queue.get()  ◄──── blocks here when empty     │   │  │
│   │  │      apply_delta_to_state()                                  │   │  │
│   │  │      if batch_size >= 10 or time_since_flush > 5s:         │   │  │
│   │  │          flush_delta_log_to_disk()  ◄── O(1) append          │   │  │
│   │  │      if every_60s:                                         │   │  │
│   │  │          write_full_snapshot()  ◄── atomic tmp+rename      │   │  │
│   │  │                                                              │   │  │
│   │  └─────────────────────────────────────────────────────────────┘   │  │
│   │                                                                     │  │
│   │  ┌─────────────────────────────────────────────────────────────┐   │  │
│   │  │              BROKER CALLBACK THREAD (background)             │   │  │
│   │  │                                                              │   │  │
│   │  │  async def on_order_fill(order_id, fill_price):             │   │  │
│   │  │      publish_event(ORDER_FILLED, {id, price, ts})          │   │  │
│   │  │      # Never blocks trading loop                            │   │  │
│   │  │                                                              │   │  │
│   │  └─────────────────────────────────────────────────────────────┘   │  │
│   │                                                                     │  │
│   │  ┌─────────────────────────────────────────────────────────────┐   │  │
│   │  │              SCHEDULER THREAD (background)                   │   │  │
│   │  │                                                              │   │  │
│   │  │  - Market open detection                                     │   │  │
│   │  │  - 5-minute cron trigger                                     │   │  │
│   │  │  - EOD report @ 15:30                                       │   │  │
│   │  │  - Optimizer @ 15:35                                          │   │  │
│   │  │                                                              │   │  │
│   │  └─────────────────────────────────────────────────────────────┘   │  │
│   │                                                                     │  │
│   └─────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│   SEPARATE PROCESS (optional)                                              │
│   ┌─────────────────────────────────────────────────────────────────────┐  │
│   │              DASHBOARD / STREAMLIT (port 8501)                     │  │
│   │                                                                     │  │
│   │  - Read-only: polls StateStore.snapshot() every 5s                │  │
│   │  - No shared mutable state with trading loop                      │  │
│   │  - Survives trading process restart                                │  │
│   │                                                                     │  │
│   └─────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
│   KEY SAFETY PROPERTIES:                                                    │
│   ┌─────────────────────────────────────────────────────────────────────┐  │
│   │  ✓ Trading loop NEVER waits for disk I/O                           │  │
│   │  ✓ Trading loop NEVER waits for network (async orders)             │  │
│   │  ✓ No shared mutable state (message passing via queue)             │  │
│   │  ✓ Dashboard cannot crash trader (separate process)              │  │
│   │  ✓ State corruption isolated to one file (delta + snapshot)      │  │
│   └─────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Bottom Line

The current UIMP codebase is **functionally impressive** but **architecturally fragile**. It evolved organically from a backtest script into a live trading platform, accumulating technical debt:

1. **Duplicated signal logic** → Backtest/live divergence
2. **God classes** → Untestable, unmaintainable
3. **Broker lock-in** → Single point of external dependency failure
4. **Scattered state** → Race conditions, recovery bugs
5. **UI monolith** → Any change risks everything

The target architecture solves these with:
- **`uimp_core/`** — Shared, tested, broker-agnostic engine
- **`uimp_api/`** — Headless REST API for automation
- **`uimp_dashboard/`** — Thin, safe, multipage Streamlit
- **Atomic state store** — Single source of truth
- **Broker adapter** — Fyers today, Zerodha tomorrow

**Recommended start:** Phase 1 (extract shared signals) is low-risk, high-value, and creates the foundation for everything else. Begin there.
