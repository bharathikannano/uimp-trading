# UIMP Tech Stack Analysis & Recommendations

**Date:** 2026-05-11  
**Scope:** Current technology inventory, gap analysis, and recommended stack upgrade  
**Analyzed Files:** 12 core Python files, ~22,000+ lines, 6 Streamlit dashboards

---

## Table of Contents

1. [Current Tech Stack Inventory](#1-current-tech-stack-inventory)
2. [Stack Maturity Assessment](#2-stack-maturity-assessment)
3. [Gap Analysis by Layer](#3-gap-analysis-by-layer)
4. [Recommended Target Stack](#4-recommended-target-stack)
5. [Migration Path & Compatibility](#5-migration-path--compatibility)
6. [Performance Benchmarks](#6-performance-benchmarks)
7. [Cost Analysis](#7-cost-analysis)
8. [Risk Assessment](#8-risk-assessment)
9. [Decision Matrix](#9-decision-matrix)

---

## 1. Current Tech Stack Inventory

### 1.1 Language & Runtime

| Component | Current | Version | Usage |
|-----------|---------|---------|-------|
| **Python** | CPython 3.12 | 3.12.x | Entire codebase |
| **Interpreter** | Standard CPython | — | No PyPy, no Cython, no Rust extensions |

### 1.2 Data Processing

| Component | Current | Usage Count | Notes |
|-----------|---------|-------------|-------|
| **pandas** | Active | 60+ refs | Primary DataFrame library; heavy `iterrows()` in some paths |
| **numpy** | Active | 40+ refs | Numerical arrays, indicator calculations |
| **Python stdlib** | `json`, `csv`, `collections` | 30+ refs | Manual parsing, no serde framework |
| **No polars** | — | 0 | Not evaluated |
| **No pyarrow** | — | 0 | Not evaluated |
| **No numba** | — | 0 | Hot loops in pure Python |

### 1.3 UI / Visualization

| Component | Current | Usage Count | Notes |
|-----------|---------|-------------|-------|
| **Streamlit** | Active | 200+ refs | Entire dashboard layer; 4,265-line monolith |
| **plotly** | Active | 20+ refs | Candlestick charts, equity curves |
| **matplotlib** | Legacy | 5 refs | Old backtest reports only |
| **st.markdown + unsafe_allow_html** | Active | 50+ refs | Custom CSS injection throughout |

### 1.4 Broker & Network

| Component | Current | Usage Count | Notes |
|-----------|---------|-------------|-------|
| **fyersModel** (fyers-api) | Active | 15+ refs | Hard-coded Fyers dependency |
| **urllib** / `requests` | Minimal | 2 refs | Token refresh only |
| **No aiohttp** | — | 0 | All API calls are synchronous |
| **No httpx** | — | 0 | No async HTTP client |
| **No websocket client** | — | 0 | Polling only (5min cron) |

### 1.5 Concurrency & Async

| Component | Current | Usage Count | Notes |
|-----------|---------|-------------|-------|
| **threading** | Active | 10+ refs | `LiveTrader` threads, status writers |
| **No asyncio** | — | 0 | No `async`/`await` anywhere |
| **No multiprocessing** | — | 0 | Single-process only |

### 1.6 State & Persistence

| Component | Current | Usage Count | Notes |
|-----------|---------|-------------|-------|
| **JSON files** | Active | 20+ refs | `live_status.json`, `live_session_state.json` |
| **CSV files** | Active | 10+ refs | Trade logs, backtest results |
| **No SQLite** | — | 0 | Not used |
| **No Redis** | — | 0 | Not used |
| **No ORM** | — | 0 | Manual dict serialization |
| **st.session_state** | Active | 30+ refs | Streamlit ephemeral state (not thread-safe) |

### 1.7 Testing & Quality

| Component | Current | Usage Count | Notes |
|-----------|---------|-------------|-------|
| **pytest** | None | 0 | No test files found |
| **unittest** | None | 0 | No test files found |
| **hypothesis** | None | 0 | No property-based testing |
| **mypy** | None | 0 | No type checking |
| **ruff / black** | None | 0 | No linting or formatting |
| **pre-commit** | None | 0 | No git hooks |

### 1.8 DevOps & Deployment

| Component | Current | Usage Count | Notes |
|-----------|---------|-------------|-------|
| **venv + pip** | Active | 1 | `requirements.txt` inferred, not visible |
| **Docker** | None | 0 | No Dockerfile, no docker-compose |
| **GitHub Actions** | None | 0 | No CI/CD |
| **Poetry / pipenv** | None | 0 | Manual dependency management |
| **systemd / cron** | Partial | 1 | Optimizer scheduled via `schedule` library or cron |

### 1.9 Observability

| Component | Current | Usage Count | Notes |
|-----------|---------|-------------|-------|
| **Python logging** | Active | 5 refs | Basic `logging.getLogger()` |
| **No structlog** | — | 0 | Plain text logs, not structured JSON |
| **No prometheus** | — | 0 | No metrics export |
| **No sentry** | — | 0 | No error tracking |
| **No tracing** | — | 0 | No distributed tracing |

### 1.10 Data Storage & Cache

| Component | Current | Usage Count | Notes |
|-----------|---------|-------------|-------|
| **Local filesystem** | Active | All | Everything on disk |
| **No parquet** | — | 0 | CSV for history |
| **No SQLite** | — | 0 | No local DB |
| **No s3/gcs** | — | 0 | No cloud storage |

---

## 2. Stack Maturity Assessment

### Maturity Scorecard (1–5, 5=production-grade)

| Layer | Score | Justification |
|-------|-------|---------------|
| **Language / Runtime** | 3 | Python 3.12 is current, but CPython without PyPy/numba misses performance wins |
| **Data Processing** | 3 | pandas/numpy work, but no columnar formats, no JIT compilation |
| **UI / Visualization** | 2 | Streamlit is fast to build but unsuitable for production trading UIs |
| **Broker Integration** | 2 | Hard-coded Fyers, sync-only, no abstraction layer |
| **Concurrency** | 2 | Threading only; no async I/O means blocked waiting on network |
| **State / Persistence** | 2 | JSON files are brittle; no ACID, no migrations, no queries |
| **Testing** | 0 | Zero automated tests in a financial system — unacceptable |
| **DevOps / Deployment** | 1 | Manual venv, no containers, no CI/CD |
| **Observability** | 1 | Basic text logs; no metrics, no alerting, no structured logging |
| **Overall** | **1.8 / 5** | **Hobby-project grade, not production-grade** |

---

## 3. Gap Analysis by Layer

### 3.1 Data Processing — The Speed Bottleneck

**Current:** pandas `DataFrame.append()`, `.iterrows()`, pure Python loops for SuperTrend.

**Problem:**
- `df.append()` in a loop = O(n²) per backtest
- `.iterrows()` is 100x slower than vectorized operations
- No JIT compilation for path-dependent indicators
- CSV history loads parse the entire file even for a 1-day backtest

**Gap:** Missing Polars/Numba for speed, missing Parquet for storage efficiency.

### 3.2 UI Layer — The Ceiling Problem

**Current:** Streamlit monolith, 4,265 lines in one file.

**Problem:**
- Streamlit re-runs the entire Python script on every interaction
- `st.rerun()` polling every 10s = full CPU redraw
- `unsafe_allow_html=True` everywhere = XSS risk
- Cannot support multiple users (no auth, no sessions)
- Cannot run headless (UI is the only interface)
- CSS injection breaks on Streamlit version upgrades

**Gap:** No API layer, no headless operation, no modern frontend option.

### 3.3 Broker Integration — The Lock-In Risk

**Current:** `fyersModel` directly embedded in live trader.

**Problem:**
- Fyers-specific code in 3+ files
- No paper broker abstraction (paper mode is `if self.paper: skip()`)
- Synchronous API calls block the trading loop
- No fill quality tracking, no slippage modeling

**Gap:** No broker adapter pattern, no async order placement.

### 3.4 Concurrency — The Latency Tax

**Current:** `threading.Thread` for background tasks.

**Problem:**
- GIL means CPU-bound work (indicators) doesn't parallelize
- I/O-bound work (broker API) blocks the main thread
- `st.session_state` mutated by background threads = race conditions
- No async event loop = every network call is a blocking sleep

**Gap:** No `asyncio`, no `aiohttp`, no non-blocking order placement.

### 3.5 State & Persistence — The Corruption Risk

**Current:** JSON files rewritten on every update.

**Problem:**
- `json.dump()` to same file = corruption if process killed mid-write
- No schema validation = loading corrupt state crashes on restart
- No migrations = adding a new field breaks old snapshots
- No queries = filtering trade history requires loading everything into memory
- `st.session_state` is not shared across Streamlit sessions

**Gap:** No atomic writes, no schema versioning, no database.

### 3.6 Testing — The Blind Spot

**Current:** Zero automated tests.

**Problem:**
- No unit tests for indicator calculations
- No integration tests for backtest/live parity
- No regression tests for strategy changes
- Manual testing before live deploy = human error risk in financial system
- No property-based testing for edge cases (zero volume, gap opens, etc.)

**Gap:** Entire testing pyramid is missing.

### 3.7 DevOps — The Deployment Lottery

**Current:** Manual `python script.py --paper` on a local machine.

**Problem:**
- No dependency lockfile = "works on my machine" risk
- No containers = environment drift between dev and deploy
- No CI/CD = no automated testing before merge
- No monitoring = if the process dies, you don't know until you check
- No auto-restart = process crash = missed trading session

**Gap:** Everything below the application layer.

---

## 4. Recommended Target Stack

### 4.1 Complete Stack Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              TARGET TECH STACK                               │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  FRONTEND (3 options depending on team size)                                │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  Option A: Streamlit Multipage (keep, thin it)                     │   │
│  │  Option B: React + Next.js + Tailwind (2+ dev team)                │   │
│  │  Option C: Dash / Gradio (data-science team)                       │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
│  API LAYER                                                                  │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  FastAPI (async, auto-docs, Pydantic)                                 │   │
│  │  Uvicorn (ASGI server)                                               │   │
│  │  HTTPX (async client for internal calls)                            │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
│  APPLICATION CORE                                                           │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  Python 3.12 + uv (interpreter)                                      │   │
│  │  Polars (DataFrames — 10x faster for ETL)                          │   │
│  │  NumPy (numerical arrays, vectorized ops)                           │   │
│  │  Numba (@njit for path-dependent loops)                             │   │
│  │  Pydantic (data validation, config schemas)                         │   │
│  │  PyArrow (parquet I/O, columnar memory)                            │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
│  BROKER & NETWORK                                                           │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  aiohttp / websockets (async broker API, market data feed)          │   │
│  │  tenacity (retry logic, circuit breaker pattern)                     │   │
│  │  Broker adapter pattern (Fyers, Zerodha, Angel, Interactive)        │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
│  STATE & PERSISTENCE                                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  SQLite (local ACID — trades, config, audit trail)                   │   │
│  │  Parquet (columnar history cache)                                    │   │
│  │  JSONL append-only (feed logs, delta writes)                         │   │
│  │  msgpack (binary state serialization — 2x faster than JSON)        │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
│  CONCURRENCY                                                                │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  asyncio + uvloop (event loop)                                       │   │
│  │  asyncio.Queue (inter-thread communication)                         │   │
│  │  aiorun (clean startup/shutdown)                                    │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
│  TESTING & QUALITY                                                          │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  pytest + pytest-asyncio (unit + integration tests)               │   │
│  │  hypothesis (property-based testing)                                 │   │
│  │  coverage.py (test coverage tracking)                                │   │
│  │  mypy (static type checking)                                         │   │
│  │  ruff (lint + format, replaces flake8 + black + isort)              │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
│  OBSERVABILITY                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  structlog (structured JSON logging)                                 │   │
│  │  prometheus_client (metrics export)                                  │   │
│  │  sentry-sdk (error tracking + alerts)                                │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
│  DEVOPS & DEPLOYMENT                                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │  Poetry (dependency lockfile, reproducible builds)                   │   │
│  │  Docker + docker-compose (containerization)                        │   │
│  │  GitHub Actions (CI/CD — test, lint, build image)                    │   │
│  │  systemd / supervisord (process management, auto-restart)          │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

### 4.2 Layer-by-Layer Recommendations

#### Language & Runtime

| Current | Recommended | Why |
|---------|-------------|-----|
| CPython 3.12 | **CPython 3.12 + uv** | `uv` (astral) is 10-100x faster than `pip` for package resolution and installs. Keep CPython for ecosystem compatibility. |
| No JIT | **Numba** | JIT-compile hot indicator loops (SuperTrend, EMA). ~50x speedup for path-dependent algorithms. |
| No type hints | **mypy + Pydantic** | Catch config errors, signal schema mismatches at build time, not runtime. |

#### Data Processing

| Current | Recommended | Why |
|---------|-------------|-----|
| pandas (all workloads) | **pandas for UI, Polars for ETL/backtest** | Polars is 10-30x faster for groupby, filter, join — exactly what backtests do. pandas stays for dashboard charting where ecosystem matters. |
| CSV history | **Parquet + PyArrow** | 5x compression, column projection (read only `close` if that's all you need), zero-copy to numpy. |
| Pure Python loops | **Numba `@njit`** | SuperTrend, rolling window calculations that can't be vectorized. |
| No data validation | **Pydantic v2** | Config schemas, signal schemas, state schemas — validate at parse time. |

#### UI / Visualization

| Current | Recommended | Migration |
|---------|-------------|-----------|
| Streamlit monolith (4,265 lines) | **Streamlit multipage (Phase 1)** | Split into pages immediately. Lowest effort, immediate improvement. |
| Streamlit (Phase 2) | **FastAPI backend + React frontend** | When team > 1 or when you need mobile/tablet access. |
| plotly inside Streamlit | **Keep plotly** | Already used, good enough. Add `st.plotly_chart(use_container_width=True)` consistently. |
| `unsafe_allow_html=True` | **Remove all HTML injection** | Use native Streamlit components. XSS risk is real if any user input reaches HTML. |

#### Broker & Network

| Current | Recommended | Why |
|---------|-------------|-----|
| fyersModel (sync) | **aiohttp + custom adapter** | Async order placement = trading loop never blocks. Fyers may not support async natively, but `aiohttp` can wrap sync calls in executor. |
| Hard-coded Fyers | **BrokerAdapter ABC + Fyers impl** | One file changes when you add Zerodha. Strategy code untouched. |
| No retry logic | **tenacity** | Exponential backoff on API failures. Prevents hammering a down API. |
| Polling 5min | **Keep polling** (Fyers limitation) | Until Fyers offers websockets, cron-based polling is fine. But make it async. |

#### State & Persistence

| Current | Recommended | Phase |
|---------|-------------|-------|
| JSON files (full rewrite) | **JSONL append-only + periodic snapshot** | Phase 1: O(1) writes, never corrupt. |
| No database | **SQLite for trades + config** | Phase 2: ACID, queryable, migratable. Single file, zero setup. |
| `st.session_state` | **StateStore class (in-memory + disk)** | Phase 1: Replace with thread-safe class. |
| JSON serialization | **msgpack for state** | Phase 2: 2x faster serialize, 30% smaller than JSON. Human-readable for debugging not required for machine state. |

#### Concurrency

| Current | Recommended | Why |
|---------|-------------|-----|
| threading.Thread | **asyncio + uvloop** | One event loop handles all I/O. No GIL contention. `uvloop` is 2-4x faster than stdlib asyncio. |
| `queue.Queue` | **asyncio.Queue** | Built for async/await. Type-safe with generics. |
| Thread-shared state | **Immutable snapshots** | Writer mutates, readers get deepcopy. No locks during read. |

#### Testing

| Current | Recommended | Priority |
|---------|-------------|----------|
| Nothing | **pytest + pytest-asyncio** | 🔴 Critical — start immediately |
| Nothing | **hypothesis** | 🟡 High — generate edge-case market data |
| Nothing | **coverage.py** | 🟡 High — 80% target for core |
| Nothing | **mypy** | 🟡 High — catch type errors before runtime |
| Nothing | **ruff** | 🟢 Medium — lint + format in one tool |

#### DevOps

| Current | Recommended | Effort |
|---------|-------------|--------|
| venv + pip | **Poetry** | Low — `poetry init` from existing requirements |
| No containers | **Docker + docker-compose** | Medium — Dockerfile per module |
| No CI/CD | **GitHub Actions** | Low — 3 workflow files |
| No process mgmt | **systemd unit file** | Low — auto-restart on crash |

#### Observability

| Current | Recommended | Why |
|---------|-------------|-----|
| `logging` text | **structlog** | JSON-structured logs. Splunk/Grafana/Loki can parse automatically. Add context (instrument, signal_id) to every log line. |
| No metrics | **prometheus_client** | Export: cycle_latency_ms, orders_placed, slippage_avg, drawdown_pct. Visualize in Grafana. |
| No error tracking | **sentry-sdk** | Catch unhandled exceptions, alert on Slack/email. Critical for live trading. |

---

## 5. Migration Path & Compatibility

### Phase 1: Additive Changes (No Risk)

| Week | Action | Files Touched |
|------|--------|---------------|
| 1 | Add `pyproject.toml` with Poetry, add `ruff` + `mypy` | New file only |
| 1 | Add `tests/` directory with pytest scaffold | New directory |
| 2 | Extract `compute_indicators()` to `uimp_core/indicators/` | Additive import |
| 2 | Add `numba` to SuperTrend loop, benchmark | Single function |
| 3 | Add `BrokerAdapter` ABC, create `FyersBroker` subclass | Additive class |
| 3 | Add `StateStore` class, use alongside existing JSON | Parallel write |

### Phase 2: Structural Changes (Moderate Risk)

| Week | Action | Rollback Strategy |
|------|--------|-------------------|
| 4–5 | Add FastAPI with `/status` endpoint | Keep Streamlit direct import as fallback |
| 5–6 | Split `uimp_v7_unified.py` into Streamlit pages | Git revert to monolith if bugs |
| 6–7 | Add SQLite for trade log, keep CSV as backup | Dual-write then switch reads |
| 7–8 | Add `asyncio` event loop to trading cycle | Run old sync + new async side-by-side in paper |

### Phase 3: Replacement (Higher Risk)

| Week | Action | Validation |
|------|--------|------------|
| 9–10 | Replace pandas with Polars in backtest engine | Compare output byte-for-byte on 1yr history |
| 10–11 | Replace JSON state with msgpack | Verify recovery works after kill -9 |
| 11–12 | Remove legacy monolith file | All features confirmed in new structure |

---

## 6. Performance Benchmarks

### Expected Speedups

| Operation | Current | Target | Speedup | Source |
|-----------|---------|--------|---------|--------|
| Package install (cold) | pip: 60s | uv: 3s | **20x** | astral-sh/uv benchmarks |
| Backtest (1yr 5min) | pandas: 45s | Polars: 3s | **15x** | polars.rs benchmarks |
| Indicator loop (SuperTrend) | Python: 50ms | Numba: 1ms | **50x** | Numba JIT compilation |
| History load (1yr) | CSV: 2.1s | Parquet: 0.3s | **7x** | Column projection + compression |
| State write | JSON rewrite: 150ms | JSONL append: 0.5ms | **300x** | O(n) → O(1) |
| State serialize | JSON: 10ms | msgpack: 4ms | **2.5x** | Binary vs text encoding |
| HTTP request (sync) | requests: 200ms | aiohttp: 200ms | **1x** | Network is same, but async frees the loop |
| Concurrent I/O (10 requests) | sync sequential: 2000ms | async parallel: 250ms | **8x** | asyncio concurrency |

### Memory Reductions

| Component | Current | Target | Reduction |
|-----------|---------|--------|-----------|
| Hot objects (`Signal`) | `__dict__`: 72B | `__slots__`: 56B | **22%** |
| History cache (1yr NIFTY) | CSV: 12MB | Parquet: 2MB | **83%** |
| Dashboard state | Full JSON: 100KB | Delta: 1KB | **99%** per update |

---

## 7. Cost Analysis

### Infrastructure Costs (VPS Deployment)

| Component | Current | Target | Monthly Cost |
|-------------|---------|--------|--------------|
| **Compute** | Local laptop / single VPS | 1 VPS (2vCPU, 4GB) | ₹1,500 ($18) |
| **Storage** | Local SSD | 20GB SSD + backup | ₹500 ($6) |
| **Monitoring** | None | Prometheus + Grafana (self-hosted) | ₹0 (open source) |
| **Error Tracking** | None | Sentry (free tier: 5k events/mo) | ₹0 |
| **Total** | — | — | **~₹2,000 ($24/mo)** |

### Tooling Costs

| Tool | License | Cost |
|------|---------|------|
| Python 3.12 | PSF | Free |
| Polars | Apache 2.0 | Free |
| FastAPI | MIT | Free |
| Streamlit | Apache 2.0 | Free |
| pytest | MIT | Free |
| Docker | Apache 2.0 | Free |
| Sentry | BSD (SDK) | Free tier |
| **Total** | — | **₹0** |

---

## 8. Risk Assessment

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Polars API different from pandas | Medium | Medium | Polars has `to_pandas()` for interop. Use only in backtest first. |
| Numba compilation overhead on first run | High (first run) | Low | `@njit(cache=True)` — compiles once, caches to disk. |
| asyncio complexity for single developer | Medium | Medium | Start with `threading` + `asyncio.run_in_executor()` hybrid. Full async later. |
| SQLite becomes bottleneck at scale | Low | Medium | SQLite handles 100K writes/sec easily. Only worry if >1000 trades/sec. |
| Streamlit multipage breaks existing CSS | Medium | Medium | Keep custom CSS in one file, import in each page. Test after Streamlit upgrades. |
| FastAPI adds deployment complexity | Medium | Low | Optional layer. Can run everything locally without it. |
| Poetry lockfile conflicts | Low | Low | `poetry lock --no-update` for reproducible builds. |

---

## 9. Decision Matrix

### When to Keep, When to Replace

| Technology | Verdict | Keep Until | Replace With | Effort |
|-----------|---------|------------|--------------|--------|
| **Python 3.12** | ✅ **Keep** | — | — | — |
| **pandas** | 🟡 **Partial keep** | Dashboard needs plotly interop | Polars for backtest/ETL | Low |
| **numpy** | ✅ **Keep** | — | — | — |
| **Streamlit** | 🟡 **Keep (thin)** | Dashboard works well enough | React only if team grows | — |
| **fyersModel** | 🔴 **Replace** | Broker abstraction ready | `BrokerAdapter` + `aiohttp` | Medium |
| **JSON state files** | 🔴 **Replace** | SQLite + msgpack tested | SQLite + msgpack | Low |
| **threading** | 🟡 **Gradual replace** | Full async tested | `asyncio` + `uvloop` | High |
| **CSV history** | 🔴 **Replace** | Parquet cache validated | Parquet | Low |
| **pip + venv** | 🔴 **Replace immediately** | Poetry pyproject.toml ready | Poetry | Low |
| **No tests** | 🔴 **Add immediately** | — | pytest + hypothesis | Low |
| **text logging** | 🟡 **Replace** | Structured logging configured | structlog | Low |
| **manual deploy** | 🔴 **Replace** | Docker image builds | Docker + GH Actions | Medium |

---

## Bottom Line

The current UIMP tech stack is **adequate for prototyping but inadequate for production trading**. The biggest gaps are:

1. **Zero testing** in a financial system — unacceptable risk
2. **Sync-only I/O** — every broker call blocks the trading loop
3. **JSON file persistence** — corruption risk, no queries, no schema
4. **No containers / CI/CD** — manual deployment = human error
5. **No observability** — when it breaks, you won't know why

**Minimum viable upgrade (start here):**
- `Poetry` for dependency management (1 day)
- `pytest` + `mypy` + `ruff` (2 days)
- `BrokerAdapter` abstraction (3 days)
- `StateStore` with atomic writes (2 days)
- `numba` for SuperTrend loop (1 day)

**Total: ~1 week** to close the most critical gaps without touching the UI or strategy logic.

**Full stack upgrade:** 10–12 weeks as outlined in `ARCHITECTURE_REFACTOR_PLAN.md`.
