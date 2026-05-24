# UIMP Architecture and Efficiency Improvement Plan

Date: 2026-05-24
Scope: Current `src/uimp` application, `uimp_core` incremental architecture, tests, runtime artifacts, and live/backtest execution paths.

## Executive Summary

UIMP has already moved in the right direction: it uses a `src/uimp` package layout, has console entry points, has a growing test suite, and includes important foundation pieces such as `StateStore`, `TradeDB`, `BrokerAdapter`, `PaperBroker`, and `FyersBroker`.

The remaining problem is that those foundations are still partly secondary. The highest-risk behavior still lives inside two large modules:

| File | Size | Primary issue |
| --- | ---: | --- |
| `src/uimp/ui/unified.py` | 12,184 lines | Streamlit monolith: UI, orchestration, auth, persistence reads, deployment flow, reports, and monitoring are coupled together. |
| `src/uimp/engine/live_trader.py` | 9,508 lines | Trading engine monolith: broker API, market data, indicators, SMC, signals, risk, order management, persistence, learning, and status output are coupled together. |
| `src/uimp/engine/backtest.py` | 3,546 lines | Backtest loop duplicates live signal/indicator concepts and contains a 2,344-line `run_backtest()` function. |

Priority should not be a rewrite. The fastest, safest improvement path is to make the already-created architecture pieces primary through small adapters and parity tests, while extracting pure strategy and data logic from the monoliths.

Expected benefits:

- Lower live-trading risk by isolating order placement, state mutation, and broker sync.
- Faster backtests by consolidating vectorized indicator pipelines and avoiding repeated pandas row access in tight loops.
- Faster UI interactions by moving heavy work out of Streamlit reruns and reading from stable snapshots.
- Easier strategy iteration because live and backtest will call the same signal and risk modules.
- Better install/deploy reliability by packaging `uimp_core` instead of relying on project-root imports.

## Current Architecture Snapshot

Current package layout:

```text
src/uimp/
  common/          shared config/constants
  engine/          backtest and live trader
  orchestrator/    portfolio/compliance/orchestration
  scripts/         optimize and sweep CLIs
  strategy/        learning and entry filters
  ui/              Streamlit app

uimp_core/
  execution/broker BrokerAdapter, PaperBroker, FyersBroker
  state/           StateStore, TradeDB
```

Current dependency shape:

```mermaid
flowchart TD
    UI["src/uimp/ui/unified.py"] --> Live["src/uimp/engine/live_trader.py"]
    UI --> Backtest["src/uimp/engine/backtest.py"]
    UI --> Orch["src/uimp/orchestrator/orchestrator.py"]
    UI --> TradeDB["uimp_core/state/trade_db.py"]
    Live --> Strategy["src/uimp/strategy/*"]
    Live --> Common["src/uimp/common + paths"]
    Live --> StateStore["uimp_core/state/store.py"]
    Live --> TradeDB
    Backtest --> Strategy
    Backtest --> Common
    Orch --> Common
```

Target dependency shape:

```mermaid
flowchart TD
    UI["Streamlit UI modules"] --> App["Application services"]
    CLI["CLI scripts"] --> App
    App --> Core["Trading core"]
    App --> State["StateStore + TradeDB"]
    Core --> Signals["signals/risk/indicators/smc"]
    Core --> Data["market data services"]
    Core --> Broker["BrokerAdapter"]
    Broker --> Fyers["FyersBroker"]
    Broker --> Paper["PaperBroker"]
    Backtest["Backtest runner"] --> Core
    Live["Live runner"] --> Core
```

## Evidence and Metrics

Collected from the current workspace:

| Metric | Current value | Why it matters |
| --- | ---: | --- |
| Total Python in `src/uimp`, `uimp_core`, `tests` | 33,080 lines | Manageable overall, but concentrated in few files. |
| `src/uimp/ui/unified.py` functions | 137 | Too many UI concerns in one rerun script. |
| `src/uimp/engine/live_trader.py` functions/classes | 59 functions, 11 classes | Multiple bounded contexts in one module. |
| Largest function | `run_backtest()` at 2,344 lines | Difficult to test, profile, or safely change. |
| Largest live function | `generate_signal()` at 1,320 lines | Strategy behavior is hard to reason about and hard to share with backtest. |
| Largest class | `LiveTrader` at 3,743 lines | Trading session, lifecycle, persistence, execution, recovery, and diagnostics are tangled. |
| `st.session_state` references | 326 | UI state is deeply coupled to business flow. |
| `unsafe_allow_html=True` uses | 109 | UI maintenance and injection risk. |
| Broad `except Exception` uses | 126 in live, 107 in UI, 19 in backtest | Failures can be hidden during live operation. |
| Direct `iloc[` in hot engines | 41 live, 49 backtest | Potential pandas overhead in loops. |

## Key Findings

### 1. The new architecture exists but is not yet the main path

`StateStore`, `TradeDB`, and broker adapters are present. However:

- `StateStore` is described in code as a secondary sync from `LiveTrader`.
- `TradeDB` is a secondary sink alongside CSV logs.
- `LiveTrader.OrderManager` still talks to the Fyers-like client directly instead of accepting a `BrokerAdapter`.
- `uimp_core` is outside `src`, and `pyproject.toml` only discovers `src/uimp*`, so installed package behavior depends on running from the repo root unless packaging is adjusted.

Impact: the app has two architectures at once. This slows future work and makes safety features harder to prove.

### 2. Strategy parity is still fragile

Live and backtest both contain indicator, SMC, signal, and exit concepts. Comments say they match, but the enforcement is mostly manual.

Risk: a strategy improvement can land in live but not backtest, or vice versa. For a trading app, this is one of the highest-impact architecture risks because backtest results become less predictive of live behavior.

### 3. Streamlit is doing too much

The UI file owns authentication, deployment, state restoration, status loading, EOD reports, strategy editor, auto-trade wizard, paper setup, monitors, optimizers, learning dashboards, and visual rendering.

Risk: Streamlit reruns become expensive, UI interactions can accidentally mutate trading state, and simple UI edits carry live-trading blast radius.

### 4. State has multiple truths

Current state can exist in:

- `st.session_state`
- `LiveTrader.states`
- `live_session_state_*.json`
- `live_status_*.json`
- `StateStore` snapshot JSON
- CSV logs
- SQLite `trades.db`

Risk: the dashboard can show stale state, recovery can restore a slightly different version of a session, and test setup must fake too many surfaces.

### 5. Efficiency wins are available without a rewrite

The code already has performance hooks:

- Optional `numba` for SuperTrend.
- Optional `polars` for parts of backtest indicators.
- Fast row dictionaries in `run_backtest()`.
- SQLite for trade queries.

The next gains should come from:

- One shared indicator pipeline used by live and backtest.
- History cache using Parquet/Arrow.
- Vectorizing remaining SMC/pivot calculations where possible.
- Batching broker/history calls by instrument/timeframe.
- Moving heavy UI computations behind cached service functions.

## Target Architecture

### Proposed module boundaries

```text
src/uimp/
  app/
    auth_service.py
    deployment_service.py
    monitoring_service.py
    report_service.py
  core/
    models.py
    trading_session.py
    position_manager.py
    risk.py
    charges.py
  data/
    history.py
    cache.py
    symbols.py
    market_data.py
  indicators/
    pipeline.py
    trend.py
    momentum.py
    volatility.py
    volume.py
  signals/
    context.py
    candidates.py
    scoring.py
    filters.py
    exits.py
  smc/
    pivots.py
    zones.py
    divergence.py
    state.py
  execution/
    order_service.py
    broker/
      base.py
      fyers.py
      paper.py
  state/
    store.py
    trade_db.py
  engine/
    live_runner.py
    backtest_runner.py
  ui/
    pages/
    components/
    unified.py
```

This does not require moving everything at once. It can be built through compatibility wrappers, keeping current entry points working.

### Core contracts to introduce first

Use typed dataclasses or Pydantic-style models for:

- `Instrument`
- `CandleFrame`
- `SignalContext`
- `SignalCandidate`
- `TradePlan`
- `PositionState`
- `RiskDecision`
- `OrderIntent`
- `OrderResult`
- `TradeRecord`
- `SessionSnapshot`

These contracts let live, backtest, UI, broker adapters, and reports exchange stable objects instead of informal dicts.

## Improvement Plan

### Phase 0: Baseline and Safety Gates

Duration: 1-2 days

Goal: make future refactors measurable and prevent accidental strategy changes.

Tasks:

1. Add a current architecture inventory script under `scripts/` or `tests/tools/` that reports file sizes, largest functions, broad exceptions, and key coupling metrics.
2. Add golden parity fixtures for a small OHLCV dataset:
   - indicator columns
   - SMC state output
   - generated signal candidates
   - backtest trade sequence
3. Add a smoke test that imports all console entry points after `pip install -e .`.
4. Add a test proving `uimp_core` is importable from an installed environment, not only from the project root.
5. Decide the compatibility policy for legacy root scripts: keep wrappers for one release, then document removal.

Exit criteria:

- Baseline metrics are committed.
- Tests fail if live/backtest signal outputs diverge on fixtures.
- Installed package can import `uimp_core` or `uimp_core` is moved under `src`.

### Phase 1: Package and State Consolidation

Duration: 3-5 days

Goal: make the existing `uimp_core` primitives real primary dependencies.

Tasks:

1. Move `uimp_core` under `src/uimp_core` or update `pyproject.toml` to package it explicitly.
2. Change `LiveTrader` construction to accept a `StateStore` instance.
3. Make `StateStore` the write path for session, instrument, position, and execution state.
4. Keep legacy `live_status_*.json` as a projection generated from `StateStore`, not an independent source.
5. Make `TradeDB` the primary read path for trade history in the UI.
6. Keep CSV export as an explicit export/report feature, not primary persistence.
7. Replace direct JSON writes in new code with one persistence service using atomic writes.

Exit criteria:

- UI monitors can render from `StateStore` snapshot and `TradeDB`.
- One documented source of truth exists for session state.
- CSV and old JSON files are compatibility projections only.

### Phase 2: Broker Adapter as Primary Execution API

Duration: 3-6 days

Goal: isolate execution risk and make paper/real behavior testable.

Tasks:

1. Refactor `OrderManager` to depend on `BrokerAdapter`, not the raw Fyers client.
2. Move Fyers-specific order payloads into `FyersBroker`.
3. Move paper order simulation into `PaperBroker`.
4. Make fill confirmation, SL/TP placement, order cancellation, and order modification adapter-driven.
5. Add contract tests that run the same order lifecycle against `PaperBroker` and a stubbed `FyersBroker`.
6. Add failure-mode tests:
   - rejected entry
   - entry filled but SL placement failed
   - TP filled and SL replacement required
   - stale quote
   - broker auth failure

Exit criteria:

- `LiveTrader` no longer needs to know Fyers order payload details.
- Paper and real order paths share the same lifecycle service.
- Broker failures produce structured state events and block unsafe continuation.

### Phase 3: Shared Strategy Core

Duration: 1-2 weeks

Goal: live and backtest must call the same strategy functions.

Tasks:

1. Extract indicator calculations from `live_trader.py` and `backtest.py` to `src/uimp/indicators/pipeline.py`.
2. Extract SMC state to `src/uimp/smc/state.py`.
3. Split `generate_signal()` into:
   - session gate
   - market context builder
   - candidate generation
   - scoring
   - precision/APEX filters
   - final `TradePlan`
4. Split `run_backtest()` into:
   - data preparation
   - signal iteration
   - fill model
   - position lifecycle
   - metrics/report assembly
5. Create a live/backtest parity harness:
   - same candles
   - same params
   - same expected signal candidates
   - deterministic fill model
6. Keep old functions as wrappers during migration:
   - `compute_indicators()`
   - `compute_smc_state()`
   - `generate_signal()`
   - `run_backtest()`

Exit criteria:

- Strategy changes happen in one module.
- Backtest and live parity tests protect signal behavior.
- Largest function drops below 300-500 lines.

### Phase 4: Data and Performance Layer

Duration: 1 week

Goal: reduce latency and backtest runtime without changing trading behavior.

Tasks:

1. Add a market history cache:
   - Parquet if `pyarrow` is installed.
   - CSV fallback for compatibility.
   - key by broker, symbol, interval, date range.
2. Batch historical fetches by symbol/date range and avoid repeated per-widget fetches.
3. Cache option-chain and VIX reads behind a `MarketDataService` with explicit TTLs.
4. Standardize indicator columns and dtype expectations to avoid DataFrame fragmentation.
5. Profile backtest with `cProfile` or `pyinstrument` before and after extraction.
6. Convert the hottest remaining row loops to NumPy arrays or numba kernels only after tests prove parity.
7. Add performance tests with broad thresholds, for example:
   - 1 year 5-minute NIFTY indicator build under target seconds.
   - backtest fixture under target seconds.

Exit criteria:

- Repeated backtests on cached data avoid Fyers/history calls.
- Indicator pipeline has a measurable baseline.
- Performance improvements are parity-protected.

### Phase 5: Streamlit Decomposition

Duration: 1-2 weeks

Goal: keep Streamlit but make it a thin interface.

Tasks:

1. Split `src/uimp/ui/unified.py` into:
   - `ui/pages/dashboard.py`
   - `ui/pages/backtest.py`
   - `ui/pages/paper_trade.py`
   - `ui/pages/auto_trade.py`
   - `ui/pages/optimize.py`
   - `ui/pages/reports.py`
   - `ui/components/cards.py`
   - `ui/components/charts.py`
   - `ui/components/forms.py`
2. Move business operations into `src/uimp/app/*` services.
3. Replace direct `st.session_state` reads/writes with a small `UiSession` helper for UI-only state.
4. Stop mutating trading state from UI widgets; dispatch commands to application services.
5. Replace `time.sleep(10); st.rerun()` with `streamlit-autorefresh` if available, or one central refresh component.
6. Reduce `unsafe_allow_html=True` by moving styling into `.streamlit` theme/config and reusable components.
7. Add a UI smoke test that imports every page and renders service outputs using fake snapshots.

Exit criteria:

- `unified.py` becomes an app shell under 300 lines.
- UI pages do not import raw broker clients.
- UI reads snapshots and sends commands; it does not own trading state.

### Phase 6: Observability and Operations

Duration: 3-5 days

Goal: know when the app is healthy, degraded, or unsafe.

Tasks:

1. Standardize structured log fields:
   - `session_id`
   - `mode`
   - `instrument`
   - `strategy_id`
   - `order_id`
   - `event_type`
   - `latency_ms`
   - `error_code`
2. Add health checks:
   - broker auth valid
   - websocket connected or fallback active
   - latest candle age
   - StateStore write age
   - TradeDB write health
   - status projection age
3. Add alert thresholds in UI:
   - stale quote
   - stale candle
   - no StateStore update during active session
   - protective order missing
   - broker position mismatch
4. Add a daily startup checklist command:
   - config valid
   - token valid
   - market data available
   - paper broker lifecycle test passes
   - last session closed cleanly

Exit criteria:

- Runtime health is visible without reading raw logs.
- Critical execution mismatches become explicit red states.

## Efficiency Recommendations

### Highest-impact speed work

1. Shared indicator pipeline
   - Avoid duplicated calculations and drift.
   - Keep pandas output for compatibility.
   - Use optional polars/numba behind identical tests.

2. Historical data cache
   - Store fetched candles as Parquet.
   - Avoid repeated Fyers history requests from UI, backtest, optimizer, and preflight.

3. Backtest loop split
   - Convert hot loop inputs to arrays once.
   - Keep trade records as dataclasses, then convert to DataFrame at the end.
   - Avoid building large dicts repeatedly unless a candidate passes early gates.

4. UI cache discipline
   - Use services plus `st.cache_data` for expensive read-only report transforms.
   - Never cache live broker clients or mutable trader objects.

5. Option chain and VIX TTLs
   - Centralize TTL logic in `MarketDataService`.
   - Expose cache age in diagnostics so stale data is obvious.

### Efficiency anti-patterns to reduce

| Anti-pattern | Recommendation |
| --- | --- |
| Large pandas `.iloc` usage in loops | Pre-extract arrays or row dicts at loop boundary. |
| Repeated JSON parsing in UI | Query `TradeDB` or load one `StateStore` snapshot. |
| Multiple status files with overlapping meaning | Generate compatibility projections from one state store. |
| Streamlit full rerun sleep loop | Central auto-refresh component and cached services. |
| Broad exception swallowing | Replace with typed exceptions and state events. |

## Risk-Control Recommendations

This is a trading system, so architecture improvements should preserve operational safety.

1. Refactor behind wrappers.
   Keep public functions and entry points stable while internals move.

2. Add parity tests before extraction.
   No signal module should be moved until there is a fixture proving old and new outputs match.

3. Migrate paper mode first.
   Make PaperBroker and StateStore primary in paper mode before touching real mode.

4. Use feature flags.
   Example flags:
   - `UIMP_USE_STATESTORE_PRIMARY`
   - `UIMP_USE_BROKER_ADAPTER_PRIMARY`
   - `UIMP_USE_SHARED_SIGNAL_CORE`
   - `UIMP_USE_PARQUET_CACHE`

5. Keep a rollback path.
   Each phase should be reversible by config until it has passed paper sessions.

## Proposed Priority Backlog

### P0: Must do before more feature work

- Package `uimp_core` correctly.
- Add live/backtest parity fixtures.
- Make `BrokerAdapter` primary in paper mode.
- Make `StateStore` primary in paper mode.
- Add tests for unsafe order lifecycle failure modes.

### P1: High ROI

- Extract indicator pipeline.
- Extract signal candidate/scoring modules.
- Move UI business operations into app services.
- Add history cache.
- Replace repeated trade-history CSV/JSON reads with `TradeDB`.

### P2: Clean-up and maintainability

- Split Streamlit pages/components.
- Reduce `unsafe_allow_html=True`.
- Replace broad `except Exception` in critical execution paths.
- Move root-level legacy wrappers behind documented deprecation.
- Remove committed caches, virtualenvs, generated logs, and egg-info artifacts from the working tree once safely backed up/ignored.

## Suggested Implementation Order

1. Package and test foundation.
2. Paper-mode StateStore primary path.
3. Paper-mode BrokerAdapter primary path.
4. Shared indicator pipeline.
5. Shared signal core.
6. Backtest runner split.
7. UI services and page split.
8. Live real-mode rollout behind feature flags.
9. Performance cache and profiling.
10. Observability and startup checklist.

## Success Metrics

Architecture metrics:

- `src/uimp/ui/unified.py` under 300 lines.
- No production module over 1,500 lines.
- No function over 300 lines except generated/report formatting code.
- `LiveTrader` under 800 lines or replaced by smaller session services.
- `run_backtest()` wrapper under 150 lines.
- `generate_signal()` wrapper under 150 lines.

Reliability metrics:

- 100% pass on live/backtest parity fixture tests.
- Paper and Fyers broker adapters pass the same contract tests.
- State recovery test covers active position, no position, and partial-order states.
- Protective-order missing state is surfaced as a critical health event.

Efficiency metrics:

- Cached backtest avoids network calls for repeated symbol/date/interval.
- Indicator pipeline runtime tracked in tests or benchmark script.
- UI dashboard refresh reads one snapshot plus bounded DB queries.
- Option-chain calls per instrument respect one central TTL.

## Near-Term Concrete File Moves

Recommended first extraction targets:

| Current code | New location | Reason |
| --- | --- | --- |
| `calculate_charges()` in `live_trader.py` | `src/uimp/core/charges.py` | Shared by backtest/live/reports; easy low-risk extraction. |
| `_calc_trama()`, `_calc_supertrend()`, `compute_indicators()` | `src/uimp/indicators/pipeline.py` | Biggest parity and speed leverage. |
| `compute_smc_state()` | `src/uimp/smc/state.py` | Shared strategy behavior and test isolation. |
| `generate_signal()` sections | `src/uimp/signals/*` | Reduces 1,320-line high-risk function. |
| `LiveTrader` state persistence methods | `src/uimp/state/session_store.py` or `uimp_core/state` | Makes state ownership explicit. |
| `OrderManager` | `src/uimp/execution/order_service.py` | Broker-agnostic order lifecycle. |
| UI trade/history loaders | `src/uimp/app/monitoring_service.py` | Keeps Streamlit as presentation only. |

## Final Recommendation

Do not start with a framework rewrite or a new frontend. The current codebase has enough good foundation to improve quickly from inside:

1. Turn secondary architecture primitives into primary paths.
2. Enforce live/backtest parity with tests.
3. Extract pure strategy/data logic before touching UI shape.
4. Thin Streamlit after the core is stable.
5. Add performance caching and profiling only after behavior is locked.

This sequence gives the highest safety-to-effort ratio and avoids the classic trap of making the app prettier while the execution core remains hard to verify.
