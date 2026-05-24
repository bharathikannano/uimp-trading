# Graph Report - .  (2026-05-07)

## Corpus Check
- 23 files · ~157,803 words
- Verdict: corpus is large enough that graph structure adds value.

## Summary
- 710 nodes · 1986 edges · 46 communities detected
- Extraction: 59% EXTRACTED · 41% INFERRED · 0% AMBIGUOUS · INFERRED: 815 edges (avg confidence: 0.51)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- [[_COMMUNITY_Orchestration & Portfolio Core|Orchestration & Portfolio Core]]
- [[_COMMUNITY_Compliance & Health Monitoring|Compliance & Health Monitoring]]
- [[_COMMUNITY_Unified Dashboard UI|Unified Dashboard UI]]
- [[_COMMUNITY_Signal & Regime Intelligence|Signal & Regime Intelligence]]
- [[_COMMUNITY_Trade Optimization & Analysis|Trade Optimization & Analysis]]
- [[_COMMUNITY_Live Trader Core & Setup|Live Trader Core & Setup]]
- [[_COMMUNITY_Trade Execution & Greeks|Trade Execution & Greeks]]
- [[_COMMUNITY_Order Management & Learning|Order Management & Learning]]
- [[_COMMUNITY_Backtesting Engine|Backtesting Engine]]
- [[_COMMUNITY_Legacy Live Dashboard|Legacy Live Dashboard]]
- [[_COMMUNITY_V9 Learning & Adaptation|V9 Learning & Adaptation]]
- [[_COMMUNITY_Auto Parameter Tuning|Auto Parameter Tuning]]
- [[_COMMUNITY_Legacy Backtest System|Legacy Backtest System]]
- [[_COMMUNITY_Market Microstructure Analysis|Market Microstructure Analysis]]
- [[_COMMUNITY_Architecture Documentation|Architecture Documentation]]
- [[_COMMUNITY_Status Reporting|Status Reporting]]
- [[_COMMUNITY_Optimization Scripts|Optimization Scripts]]
- [[_COMMUNITY_Cost & Expectancy Model|Cost & Expectancy Model]]
- [[_COMMUNITY_Options Analytics Evolution|Options Analytics Evolution]]
- [[_COMMUNITY_Trade Logging|Trade Logging]]
- [[_COMMUNITY_Self-Learning Feedback Loop|Self-Learning Feedback Loop]]
- [[_COMMUNITY_Legacy Dashboard|Legacy Dashboard]]
- [[_COMMUNITY_Capital Protection Architecture|Capital Protection Architecture]]
- [[_COMMUNITY_Trade Memory Persistence|Trade Memory Persistence]]
- [[_COMMUNITY_Options Spread Strategies|Options Spread Strategies]]
- [[_COMMUNITY_Ultra-Selective Filtering|Ultra-Selective Filtering]]
- [[_COMMUNITY_Skill Integration|Skill Integration]]
- [[_COMMUNITY_Confidence Scoring|Confidence Scoring]]
- [[_COMMUNITY_Conviction Scoring|Conviction Scoring]]
- [[_COMMUNITY_Singleton|Singleton]]
- [[_COMMUNITY_Singleton|Singleton]]
- [[_COMMUNITY_Singleton|Singleton]]
- [[_COMMUNITY_Singleton|Singleton]]
- [[_COMMUNITY_Cooldown Logic|Cooldown Logic]]
- [[_COMMUNITY_Liquidity Filters|Liquidity Filters]]
- [[_COMMUNITY_Expected Value|Expected Value]]
- [[_COMMUNITY_DTE Logic|DTE Logic]]
- [[_COMMUNITY_Strike Selection|Strike Selection]]
- [[_COMMUNITY_Market Breadth|Market Breadth]]
- [[_COMMUNITY_VWAP Strategy|VWAP Strategy]]
- [[_COMMUNITY_Gamma Scalper|Gamma Scalper]]
- [[_COMMUNITY_Risk Management|Risk Management]]
- [[_COMMUNITY_Strategy Description|Strategy Description]]
- [[_COMMUNITY_Trade Frequency|Trade Frequency]]
- [[_COMMUNITY_Hard Constraints|Hard Constraints]]
- [[_COMMUNITY_Trade Log|Trade Log]]

## God Nodes (most connected - your core abstractions)
1. `TradeMemory` - 145 edges
2. `LearningEngine` - 138 edges
3. `AdaptiveDecisionEngine` - 136 edges
4. `LiveTrader` - 63 edges
5. `TradeFeedLog` - 53 edges
6. `PortfolioManager` - 49 edges
7. `MasterOrchestrator` - 49 edges
8. `PerformanceAnalytics` - 46 edges
9. `AuditTrail` - 44 edges
10. `ComplianceEngine` - 44 edges

## Surprising Connections (you probably didn't know these)
- `Skill Risk Management (1.5% max, cooldowns, drawdown)` --semantically_similar_to--> `Capital Protection Layers (4 layers)`  [INFERRED] [semantically similar]
  indian-options-trader/SKILL.md → docs/ARCHITECTURE.md
- `Defined-Risk Spread Strategies` --semantically_similar_to--> `Iron Condor Strategy (IVR>50, rangebound, DTE 7-15)`  [INFERRED] [semantically similar]
  docs/OPTIONS_ALGO_IMPROVEMENT_PLAN.md → indian-options-trader/references/strategy-rules.md
- `Defined-Risk Spread Strategies` --semantically_similar_to--> `Bull Call Spread / Bear Put Spread Strategy`  [INFERRED] [semantically similar]
  docs/OPTIONS_ALGO_IMPROVEMENT_PLAN.md → indian-options-trader/references/strategy-rules.md
- `Strategy B: Range-Day Credit Spread` --semantically_similar_to--> `Iron Condor Strategy (IVR>50, rangebound, DTE 7-15)`  [INFERRED] [semantically similar]
  docs/OPTIONS_ALGO_IMPROVEMENT_PLAN.md → indian-options-trader/references/strategy-rules.md
- `Capital Preservation First Principle` --semantically_similar_to--> `Rationale: Optimize for Net Expectancy After Costs`  [INFERRED] [semantically similar]
  indian-options-trader/SKILL.md → docs/OPTIONS_ALGO_IMPROVEMENT_PLAN.md

## Hyperedges (group relationships)
- **Self-Learning Feedback Loop System** — skill_learning_loop, changelog_v90_learning_engine, strategy_rules_dynamic_updates, strategy_rules_memory_structures, changelog_v92_skill_integration [EXTRACTED 0.90]
- **Multi-Layer Risk and Capital Protection Framework** — architecture_capital_protection, skill_risk_management, strategy_analysis_risk_management, architecture_trading_agents, skill_hard_constraints [INFERRED 0.82]
- **Options Strategy Variants (Buy + Sell + Spread)** — strategy_rules_library, improvement_defined_risk_spreads, improvement_strategy_a_trend_buyer, improvement_strategy_b_range_credit, strategy_rules_iron_condor, strategy_rules_bull_call_spread [INFERRED 0.78]

## Communities

### Community 0 - "Orchestration & Portfolio Core"
Cohesion: 0.05
Nodes (88): Timestamped activity feed for every trade event.     Saves to a JSONL file per d, Central strategy configuration that syncs across all tabs., Load strategy from disk if exists., Persist current strategy to disk., Update specific params and save., StrategyStore, TradeFeedLog, AuditTrail (+80 more)

### Community 1 - "Compliance & Health Monitoring"
Cohesion: 0.04
Nodes (28): Record a heartbeat from a component., Check all component health based on heartbeats., Test Fyers API endpoints and record latency., Get comprehensive system health report., Start the orchestrator., Stop the orchestrator and generate reports., Record completed trade across all systems., Periodic health check across all systems. (+20 more)

### Community 2 - "Unified Dashboard UI"
Cohesion: 0.15
Nodes (47): _expand_csv(), _extract_tf_metrics(), fetch_data(), generate_eod_report(), get_market_status(), get_orchestrator(), get_profile_key(), get_strategy_store() (+39 more)

### Community 3 - "Signal & Regime Intelligence"
Cohesion: 0.06
Nodes (25): MarketRegimeDetector, Calculate implied volatility using Newton-Raphson method.         atr_hint: if p, Select optimal strike based on market regime.         Returns best strike price, Monitors drawdown, position exposure, and auto-tightens stops when risk threshol, Run all risk checks. Returns list of new alerts., Tracks real-time signal conversion rates. Auto-disables consistently losing entr, Record a completed trade result. result: 'WIN', 'LOSS', or 'BE'., Evaluate and auto-disable losing entry types/instruments. Returns actions taken. (+17 more)

### Community 4 - "Trade Optimization & Analysis"
Cohesion: 0.08
Nodes (27): generate_report(), load_feed_log(), load_trades(), UIMP V7.3 — Autonomous Trade Optimizer Agent ===================================, Load trade CSVs from ~/uimp_live_logs for the specified date range.     Returns, Load the JSONL feed log for signal rejection analysis., Analyzes trade data and generates optimization recommendations., Run all analysis modules and collect recommendations. (+19 more)

### Community 5 - "Live Trader Core & Setup"
Cohesion: 0.1
Nodes (41): black_scholes_delta(), _bs_option_price(), _calc_supertrend(), _calc_trama(), _cdf(), compute_indicators(), fetch_live_quote(), format_option_symbol() (+33 more)

### Community 6 - "Trade Execution & Greeks"
Cohesion: 0.09
Nodes (23): calc_all_greeks(), calculate_charges(), clear_session_state(), get_next_expiry(), iv_crush_risk(), LiveTrader, Get the next weekly expiry date for the instrument., Calculate all Indian F&O trading charges.      Args:         buy_value:   total (+15 more)

### Community 7 - "Order Management & Learning"
Cohesion: 0.1
Nodes (25): GreeksEngine, OrderManager, IV percentile: where current IV sits vs historical IV values.         iv_history, Classify theta decay severity based on DTE.         T is in years. Returns "LOW", Determine if this is a good gamma scalp opportunity.         High gamma near ATM, Estimate IV crush risk (0.0 to 1.0).         High risk near expiry with high IV., Manages Fyers orders for option trading., Place market entry order.         side: 1=BUY, -1=SELL         For options: we a (+17 more)

### Community 8 - "Backtesting Engine"
Cohesion: 0.18
Nodes (27): calc_adx_dmi(), calc_atr(), calc_ema(), calc_iv_proxy(), calc_iv_proxy_precompute(), calc_macd(), calc_rsi(), calc_supertrend() (+19 more)

### Community 9 - "Legacy Live Dashboard"
Cohesion: 0.12
Nodes (24): get_market_status(), load_all_history(), load_status(), load_today_trades(), main(), UIMP V7.1 — All-in-One Live Trading Dashboard ==================================, Load all historical trade CSVs for accuracy tracking., Save a snapshot of today's session for historical reference. (+16 more)

### Community 10 - "V9 Learning & Adaptation"
Cohesion: 0.11
Nodes (14): build_trade_record(), classify_market_condition(), detect_trade_mistake(), UIMP V9.2 — Self-Learning Trading Engine =======================================, Get win rate for a strategy. Returns 50.0 if no data., Get current consecutive loss count for strategy., Get win rate for a market condition. Returns 50.0 if no data., Get win rate for a time bucket. (+6 more)

### Community 11 - "Auto Parameter Tuning"
Cohesion: 0.12
Nodes (12): AutoApplier, Applies optimizer recommendations to the live trader code., Create timestamped backup before any changes., Rollback to backup if validation fails., Validate the patched file parses correctly., Apply a list of recommendations, validating after each., Apply a parameter value change to DEFAULT_PARAMS., Apply a code-level logic change. (+4 more)

### Community 12 - "Legacy Backtest System"
Cohesion: 0.16
Nodes (22): calc_adx_dmi(), calc_atr(), calc_ema(), calc_macd(), calc_rsi(), calc_supertrend(), calc_trama(), compute_indicators() (+14 more)

### Community 13 - "Market Microstructure Analysis"
Cohesion: 0.12
Nodes (18): analyze_oi(), compute_smc_state(), detect_market_regime(), fetch_historical(), fetch_option_chain(), generate_signal(), Detect current market regime from indicators.     Returns: dict with regime, con, Compute Smart Money Concept state: pivots, trendlines, BOS, order blocks,     FV (+10 more)

### Community 14 - "Architecture Documentation"
Cohesion: 0.13
Nodes (16): Algo Trade Tab (Builder, Presets, Quick Backtest, Deploy), compute_indicators() - 40+ Indicator Columns, 5 Entry Types (TL Break, Zone Pull, Retest, EMA Bounce, MOM), Exit Conditions (6 types in priority order), Optimizer Agent (12 analysis modules), Signal Flow Pipeline (8 stages), compute_smc_state() - Smart Money Concepts, Trading Agents (Risk Guardian, Signal Quality, Market Regime) (+8 more)

### Community 15 - "Status Reporting"
Cohesion: 0.22
Nodes (6): Get recent feed entries, optionally filtered by instrument., Get current status for dashboard., Save live status to JSON for dashboard to read.     suffix: optional suffix for, Background thread to write status every N seconds., save_live_status(), status_writer_thread()

### Community 16 - "Optimization Scripts"
Cohesion: 0.31
Nodes (8): analyze_and_adjust(), fetch_real_data(), main(), UIMP V10 — Auto-Optimization Loop (Target: 85% WR) =============================, Analyze backtest results and adjust parameters to improve WR.     Strategy: prog, Main optimization loop — iterate until 85% WR or max iterations, Fetch real 5-min data from Fyers API using raw HTTP (no SDK needed), run_optimization_loop()

### Community 17 - "Cost & Expectancy Model"
Cohesion: 0.22
Nodes (9): Rationale: Spot notional costs were 10x too high, destroying wins, V9.1: Fix Only Losses Few Trades (3 critical bugs), V9.3: Option-Level Cost Model Fix (10x cost reduction), Optimize for Expectancy Not Win Rate, Full Net-Cost Model Using Current 2026 Charges, NSE STT Changes Effective 2026-04-01 (0.15% on option sale), Rationale: Optimize for Net Expectancy After Costs, SEBI: 93% of Individual F&O Traders Lost Money (FY22-FY24) (+1 more)

### Community 18 - "Options Analytics Evolution"
Cohesion: 0.22
Nodes (9): UIMP V8.1 Trading System Architecture, V8.2: Greeks Engine, OI Intelligence & Market Regime, IV Expansion/Crush Prediction Gate, Rebuild Backtest Around Actual Option Candles, Options Algo Improvement Plan, Fyers API Integration (Auth, Data, Orders), UIMP V7.1 User Guide and Setup, GreeksEngine (Black-Scholes, IV, Delta, Gamma, Theta) (+1 more)

### Community 19 - "Trade Logging"
Cohesion: 0.32
Nodes (4): Logs trades to CSV for analysis., Log trade exit to compact CSV., Save current state for dashboard to read., TradeLogger

### Community 20 - "Self-Learning Feedback Loop"
Cohesion: 0.4
Nodes (6): Rationale: Trade-Log-Outcome-Analysis-RuleUpdate feedback loop, V9.0: Self-Learning Trading Engine, Walk-Forward and Out-of-Sample Validation, Skill Learning Loop (Trade-Log-Outcome-Analysis-Update), Dynamic Rule Updates (Elevation, Blocking, Penalty, Expiry), Memory Structures (Performance Matrix, Condition Stats, Mistakes, Rules)

### Community 21 - "Legacy Dashboard"
Cohesion: 0.4
Nodes (1): UIMP V7 — Streamlit Backtesting Dashboard (v2) =================================

### Community 22 - "Capital Protection Architecture"
Cohesion: 0.4
Nodes (5): Capital Protection Layers (4 layers), Institutional Orchestration Layer (V8.0), V8.0: Institutional-Grade Orchestration Engine, Dynamic Position Sizing (multi-factor), Skill Risk Management (1.5% max, cooldowns, drawdown)

### Community 23 - "Trade Memory Persistence"
Cohesion: 0.5
Nodes (2): Persist memory to disk., Record a completed trade and update all statistics.          trade_record dict m

### Community 24 - "Options Spread Strategies"
Cohesion: 0.5
Nodes (4): Defined-Risk Spread Strategies, Strategy B: Range-Day Credit Spread, Bull Call Spread / Bear Put Spread Strategy, Iron Condor Strategy (IVR>50, rangebound, DTE 7-15)

### Community 25 - "Ultra-Selective Filtering"
Cohesion: 0.67
Nodes (3): Rationale: Shift from many-trades to ultra-selective grab-small-wins, V8.3: High-Probability Strategy Overhaul (85%+ WR Targeting), Ultra-Selective Trading Philosophy

### Community 26 - "Skill Integration"
Cohesion: 0.67
Nodes (3): V9.2: Self-Learning v4 Skill Integration, Indian Options Trading Pro Skill (v4, Self-Learning), Strategy Library (Directional + Non-Directional + Event)

### Community 27 - "Confidence Scoring"
Cohesion: 0.67
Nodes (3): V9.3: Confidence Scoring Recalibrated to 72/100 Minimum, Skill Confidence Scoring (8 factors, min 72/100), Pre-Trade Checklist (10 mandatory items)

### Community 28 - "Conviction Scoring"
Cohesion: 1.0
Nodes (2): Score Engine (17 components, max ~100), V8.3 Conviction Filter (HIGH/EXTREME only)

### Community 29 - "Singleton"
Cohesion: 1.0
Nodes (1): Rolling Sharpe ratio from recent trades.

### Community 30 - "Singleton"
Cohesion: 1.0
Nodes (1): Sortino ratio (downside deviation only).

### Community 31 - "Singleton"
Cohesion: 1.0
Nodes (1): Max drawdown percentage.

### Community 32 - "Singleton"
Cohesion: 1.0
Nodes (1): Calmar ratio = annualized return / max drawdown.

### Community 33 - "Cooldown Logic"
Cohesion: 1.0
Nodes (1): Cooldown Logic (post-exit re-entry prevention)

### Community 34 - "Liquidity Filters"
Cohesion: 1.0
Nodes (1): Liquidity/Spread Filters Before Entry

### Community 35 - "Expected Value"
Cohesion: 1.0
Nodes (1): Expected Value Per Trade Gate

### Community 36 - "DTE Logic"
Cohesion: 1.0
Nodes (1): DTE-Specific Strategy Logic

### Community 37 - "Strike Selection"
Cohesion: 1.0
Nodes (1): Improved Strike Selection (OI, volume, spread)

### Community 38 - "Market Breadth"
Cohesion: 1.0
Nodes (1): Market Breadth and Index Internals

### Community 39 - "VWAP Strategy"
Cohesion: 1.0
Nodes (1): Strategy D: VWAP Reclaim/Rejection

### Community 40 - "Gamma Scalper"
Cohesion: 1.0
Nodes (1): Strategy E: Expiry-Day Gamma Scalper

### Community 41 - "Risk Management"
Cohesion: 1.0
Nodes (1): Multi-Layer Risk Management

### Community 42 - "Strategy Description"
Cohesion: 1.0
Nodes (1): High-confluence regime-aware options-focused momentum+SMC strategy

### Community 43 - "Trade Frequency"
Cohesion: 1.0
Nodes (1): V9.2.1: Trade Frequency & Profit Target Overhaul

### Community 44 - "Hard Constraints"
Cohesion: 1.0
Nodes (1): Skill Hard Constraints (9 non-negotiable rules)

### Community 45 - "Trade Log"
Cohesion: 1.0
Nodes (1): Trade Log Template (structured entry/exit/analysis)

## Knowledge Gaps
- **181 isolated node(s):** `Stores all trade history and maintains performance statistics.     Persists to J`, `Load memory from disk.`, `Persist memory to disk.`, `Record a completed trade and update all statistics.          trade_record dict m`, `Get win rate for a strategy. Returns 50.0 if no data.` (+176 more)
  These have ≤1 connection - possible missing edges or undocumented components.
- **Thin community `Conviction Scoring`** (2 nodes): `Score Engine (17 components, max ~100)`, `V8.3 Conviction Filter (HIGH/EXTREME only)`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Singleton`** (1 nodes): `Rolling Sharpe ratio from recent trades.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Singleton`** (1 nodes): `Sortino ratio (downside deviation only).`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Singleton`** (1 nodes): `Max drawdown percentage.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Singleton`** (1 nodes): `Calmar ratio = annualized return / max drawdown.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Cooldown Logic`** (1 nodes): `Cooldown Logic (post-exit re-entry prevention)`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Liquidity Filters`** (1 nodes): `Liquidity/Spread Filters Before Entry`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Expected Value`** (1 nodes): `Expected Value Per Trade Gate`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `DTE Logic`** (1 nodes): `DTE-Specific Strategy Logic`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Strike Selection`** (1 nodes): `Improved Strike Selection (OI, volume, spread)`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Market Breadth`** (1 nodes): `Market Breadth and Index Internals`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `VWAP Strategy`** (1 nodes): `Strategy D: VWAP Reclaim/Rejection`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Gamma Scalper`** (1 nodes): `Strategy E: Expiry-Day Gamma Scalper`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Risk Management`** (1 nodes): `Multi-Layer Risk Management`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Strategy Description`** (1 nodes): `High-confluence regime-aware options-focused momentum+SMC strategy`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Trade Frequency`** (1 nodes): `V9.2.1: Trade Frequency & Profit Target Overhaul`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Hard Constraints`** (1 nodes): `Skill Hard Constraints (9 non-negotiable rules)`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Trade Log`** (1 nodes): `Trade Log Template (structured entry/exit/analysis)`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `TradeMemory` connect `Signal & Regime Intelligence` to `Orchestration & Portfolio Core`, `Unified Dashboard UI`, `Live Trader Core & Setup`, `Trade Execution & Greeks`, `Order Management & Learning`, `Backtesting Engine`, `V9 Learning & Adaptation`, `Market Microstructure Analysis`, `Status Reporting`, `Trade Logging`, `Trade Memory Persistence`?**
  _High betweenness centrality (0.126) - this node is a cross-community bridge._
- **Why does `LearningEngine` connect `Order Management & Learning` to `Orchestration & Portfolio Core`, `Unified Dashboard UI`, `Signal & Regime Intelligence`, `Live Trader Core & Setup`, `Trade Execution & Greeks`, `Backtesting Engine`, `V9 Learning & Adaptation`, `Market Microstructure Analysis`, `Status Reporting`, `Trade Logging`?**
  _High betweenness centrality (0.096) - this node is a cross-community bridge._
- **Why does `AdaptiveDecisionEngine` connect `Order Management & Learning` to `Orchestration & Portfolio Core`, `Unified Dashboard UI`, `Signal & Regime Intelligence`, `Live Trader Core & Setup`, `Trade Execution & Greeks`, `Backtesting Engine`, `V9 Learning & Adaptation`, `Market Microstructure Analysis`, `Status Reporting`, `Trade Logging`?**
  _High betweenness centrality (0.088) - this node is a cross-community bridge._
- **Are the 131 inferred relationships involving `TradeMemory` (e.g. with `UIMP V7.1 — Unified Trading Platform ======================================= Sin` and `Get or create the shared StrategyStore instance.`) actually correct?**
  _`TradeMemory` has 131 INFERRED edges - model-reasoned connections that need verification._
- **Are the 131 inferred relationships involving `LearningEngine` (e.g. with `UIMP V7.1 — Unified Trading Platform ======================================= Sin` and `Get or create the shared StrategyStore instance.`) actually correct?**
  _`LearningEngine` has 131 INFERRED edges - model-reasoned connections that need verification._
- **Are the 131 inferred relationships involving `AdaptiveDecisionEngine` (e.g. with `UIMP V7.1 — Unified Trading Platform ======================================= Sin` and `Get or create the shared StrategyStore instance.`) actually correct?**
  _`AdaptiveDecisionEngine` has 131 INFERRED edges - model-reasoned connections that need verification._
- **Are the 44 inferred relationships involving `LiveTrader` (e.g. with `UIMP V7.1 — Unified Trading Platform ======================================= Sin` and `Get or create the shared StrategyStore instance.`) actually correct?**
  _`LiveTrader` has 44 INFERRED edges - model-reasoned connections that need verification._