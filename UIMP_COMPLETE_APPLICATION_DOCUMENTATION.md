# UIMP Complete Application Documentation

Last updated: 2026-05-19  
Application: Unified Indian Markets Platform, also called UIMP  
Primary file: `/Users/logan/BK/BKCode/outputs/uimp_v7_unified.py`  
Launcher: `/Users/logan/BK/BKCode/outputs/uimp_app.py`

## 1. Purpose Of This Document

This document is the single end-to-end reference for the current UIMP application. It covers the product purpose, architecture, tech stack, runtime model, broker integration, paper trading, live auto trading, backtesting, strategy logic, risk controls, logs, reporting, known limitations, and operational workflows.

The most important part of this application is the trading strategy and how the same strategy is used across backtest, paper trade, and auto trade. That is documented in depth here, including signal generation, filters, precision profile, option selection, risk controls, and live execution behavior.

This document describes the current local application state as inspected in the repository on 2026-05-19. Trading systems change often, so when the code changes, this document should be updated together with the strategy defaults and operational behavior.

## 2. Executive Summary

UIMP is a Streamlit-based trading platform for Indian markets. It combines:

- Historical backtesting.
- Paper trading.
- Live auto trading through FYERS.
- Market data and order callbacks through WebSockets.
- Option chain, PCR, OI, spread, quote freshness, and liquidity checks.
- Risk controls for option buying strategies.
- Strategy optimization and win-rate analysis tooling.
- Learning engine and trade memory.
- Reports, logs, and dashboard monitoring.

The current strategy is a high-precision option buying strategy. It is designed to avoid low-quality trades rather than maximize raw trigger count. The current default profile focuses on:

- NIFTY/BANKNIFTY/FINNIFTY/MIDCPNIFTY/SENSEX/BANKEX index options.
- MCX futures/direct symbols for crude and natural gas.
- Trend-following and breakout continuation entries.
- Strong confluence, score, regime, HTF, and option-chain validation.
- Limited entry types: `TL BREAK` and `MOM ENTRY` in high-precision mode.
- Blocked weak entry type by default: `ZONE PULL`.
- Realistic cost modeling in backtests.
- Live order confirmation before protective orders.
- WebSocket market data and order updates where broker access supports it.

Important: UIMP can help build discipline, consistency, automation, and analysis, but it cannot guarantee profit. Backtest results are not live guarantees. Indian F&O is high risk, and live brokerage behavior, liquidity, slippage, spreads, margin, fills, exchange rules, and sudden market reversals can materially change the outcome.

## 3. Product Scope

UIMP is built as a complete trading workstation for one user or a small trading desk. It is not only a script that fires orders. It is a full Streamlit app with multiple work areas:

- Auth and broker connection.
- Strategy editor.
- Backtest tab.
- Paper Trade tab.
- Auto Trade tab.
- Optimize tab.
- WR Lab tab.
- Learning tab.
- Reports tab.

The application can be used in several maturity stages:

1. Research a strategy in backtest.
2. Validate it in paper trading.
3. Monitor its behavior with logs and dashboards.
4. Enable auto paper mode.
5. Enable real live mode only after confidence, risk, and broker readiness checks.

The design intent is that paper and live use the same core execution engine. That is important because a backtest-only strategy can look good but fail when moved to live if the execution path is different. UIMP avoids that by using the `LiveTrader` engine for both paper and real trading, with the order manager switching between simulated and broker orders.

## 4. What This Application Is Not

UIMP is not:

- A guarantee of 95 percent win rate in live markets.
- A replacement for broker risk checks.
- A replacement for manual trade supervision.
- A certified exchange/broker OMS.
- A multi-user production platform with role-based access control.
- A cloud-native distributed trading service.
- A complete tick-level option backtesting engine.

The backtest engine is realistic compared with a naive OHLC backtest, but it still has limitations. It mostly uses spot/index candles with option premium simulation, cost models, and slippage/theta assumptions. Real option candle backtesting would be stronger, especially for instruments with wide spreads or fast premium decay.

## 5. High-Level Architecture

```mermaid
flowchart TD
    User["User in Streamlit UI"]
    Launcher["uimp_app.py launcher"]
    UI["uimp_v7_unified.py Streamlit app"]
    Store["StrategyStore and session state"]
    Backtest["uimp_v7_fyers_backtest.py"]
    Live["uimp_v7_live_trader.py LiveTrader"]
    Orders["OrderManager"]
    Fyers["FYERS REST API"]
    MWS["FYERS Market WebSocket"]
    OWS["FYERS Order WebSocket"]
    Logs["CSV, JSON, JSONL logs and reports"]
    Learn["uimp_v9_learning_engine.py"]

    User --> Launcher
    Launcher --> UI
    UI --> Store
    UI --> Backtest
    UI --> Live
    Live --> Orders
    Orders --> Fyers
    Live --> MWS
    Live --> OWS
    Live --> Logs
    Backtest --> Logs
    Live --> Learn
    Learn --> Logs
```

The launcher starts Streamlit. Streamlit renders the tabs and orchestrates the user workflows. The backtest module handles historical simulations. The live trader module handles paper and live execution. The FYERS wrapper and WebSocket bridges handle market data, quotes, option chain, orders, orderbook, positions, trades, and callbacks.

The application relies on Streamlit session state for interactive UI state, JSON files for persistent runtime status, CSV/JSONL files for trade/feed logs, and Markdown reports for daily summaries.

## 6. Tech Stack

### Language And Runtime

- Python 3.10 or newer.
- Local environment currently uses Python 3.12 in the virtual environment.
- Main app is Streamlit.
- Package metadata is in `pyproject.toml`.

### Main Dependencies

From `pyproject.toml` and `requirements.txt`:

- `streamlit` - app UI and interactive dashboard.
- `pandas` - candles, trades, logs, reports, calculations.
- `numpy` - indicator and numeric calculations.
- `plotly` - charts.
- `matplotlib` - optional visualizations.
- `scipy` - optimization/statistical support.
- `requests` - REST API calls and utilities.
- `fyers-apiv3` - FYERS API integration.
- `schedule` - scheduling support.

### Application Style

UIMP is currently a single-machine desktop/local web app. It is designed to run on `127.0.0.1:8502` by default and can be launched with:

```bash
python uimp_app.py
```

The launcher internally calls:

```bash
python -m streamlit run uimp_v7_unified.py
```

### Environment Variables

The launcher supports these environment variables:

- `UIMP_PORT` - Streamlit port, default is `8502`.
- `UIMP_ADDRESS` - optional server address.
- `UIMP_HEADLESS` - Streamlit headless mode, default is true.
- `UIMP_LOG_DIR` - custom log directory.
- `UIMP_CONFIG_FILE` - custom FYERS config path.
- `UIMP_TOKEN_FILE` - custom FYERS token path.

## 7. Main File And Module Map

### Core Files

| File | Responsibility |
| --- | --- |
| `uimp_app.py` | Starts the Streamlit application. |
| `uimp_v7_unified.py` | Main Streamlit UI, tab rendering, session state, orchestration. |
| `uimp_v7_live_trader.py` | Core paper/live trading engine, signal execution, FYERS order handling, WebSockets, logs. |
| `uimp_v7_fyers_backtest.py` | Historical data fetching and backtest engine. |
| `uimp_v7_strategy_store.py` | Strategy configuration storage and parameter management. |
| `uimp_v7_strategy_filters.py` | Conservative/aggressive guardrail presets and entry filters. |
| `uimp_v7_options.py` | Option-specific helpers and option chain related utilities. |
| `uimp_v9_learning_engine.py` | Trade memory, learning, adaptive decision engine. |
| `uimp_v9_trading_agent.py` | Agent orchestration support for trade decisions. |
| `README.md` | Startup, config, Docker, and quick reference. |
| `pyproject.toml` | Python package and dependency metadata. |

### Documentation And Improvement Files

| File | Purpose |
| --- | --- |
| `docs/ARCHITECTURE.md` | Existing architectural overview. |
| `docs/STRATEGY_ANALYSIS.md` | Existing strategy analysis and option strategy description. |
| `docs/OPTIONS_ALGO_IMPROVEMENT_PLAN.md` | Options algo improvement plan and risk recommendations. |
| `docs/improvements/TECH_STACK_ANALYSIS.md` | Existing technical stack analysis. |
| `BUSINESS_LOGIC_IMPROVISATION.md` | Business logic improvement notes. |

This document consolidates and updates those separate notes into one current reference.

## 8. Runtime Application Flow

The runtime flow is:

1. User launches `uimp_app.py`.
2. `uimp_app.py` starts Streamlit with `uimp_v7_unified.py`.
3. `uimp_v7_unified.py` initializes page layout, CSS, session state, saved token, strategy store, and tabs.
4. If a valid FYERS token exists, the app tries to auto-connect.
5. User chooses a workflow:
   - Run backtest.
   - Start paper trade.
   - Start auto paper.
   - Start live trade.
   - Optimize strategy.
   - Review logs/reports.
   - Use learning or WR lab.
6. For backtest:
   - App fetches historical data.
   - Runs `run_backtest`.
   - Shows charts, metrics, trades, and exports.
7. For paper/live:
   - App creates a `LiveTrader`.
   - Trader starts in a background thread.
   - Trader writes compact status and logs.
   - Streamlit refreshes dashboard views.
8. For live:
   - Real orders go through FYERS.
   - Market WebSocket gives quote updates.
   - Order WebSocket receives order/trade/position callbacks.
   - Protective SL/TP orders are placed after confirmed entry fill.
9. Reports and logs are saved for later review.

## 9. Main UI Areas

### Auth / Broker Connection

The app supports FYERS login and token handling. Token/config paths can be controlled by environment variables. When a token is already validated, the app attempts to reconnect automatically.

Broker connection matters because nearly every live and paper workflow depends on at least one of:

- Historical candles.
- Quotes.
- Option chain.
- Orderbook.
- Positions.
- Fund/margin data.
- WebSocket subscriptions.

### Strategy Editor

The Strategy Editor manages the shared strategy parameters. The current default profile is high-precision and option-buying focused.

Important design principle: paper and simple auto trade should use the same precision strategy profile unless the user intentionally changes advanced parameters.

### Backtest Tab

The Backtest tab validates the strategy on historical data. It supports:

- Instrument selection.
- Timeframe selection.
- Capital and risk.
- Realistic mode.
- High-precision strategy mode.
- Trade logs and performance metrics.
- CSV export.

Backtest is the research layer. It should be used before paper and live. However, backtest alone is not enough because live quotes, spreads, and fills can differ.

### Paper Trade Tab

The Paper Trade tab uses the live trading engine with simulated order fills. This is closer to live behavior than a backtest because it runs in real time, consumes live data, and goes through the same signal loop.

Paper trade is the main safety layer before real live trading.

### Auto Trade Tab

The Auto Trade tab supports automated strategy execution. It can run:

- Auto paper mode.
- Real live mode.

The current simple auto path is aligned with paper/backtest high-precision defaults:

- Entry types: `TL BREAK`, `MOM ENTRY`.
- Precision profile: enabled.
- Risk default: 2 percent.
- `max_trades_today`: not forced for paper.
- Conservative extra time-of-day caps: not forced unless explicitly selected elsewhere.

### Optimize Tab

The Optimize tab helps test parameters and strategy variations. It is useful for research, but optimization must be handled carefully. Over-optimized parameters can fit old data and fail in live markets.

### WR Lab Tab

The WR Lab is for win-rate and trade quality analysis. It helps inspect what types of trades work, where they fail, and how the strategy behaves by time, condition, and entry type.

### Learning Tab

The Learning tab is backed by the learning engine. It stores recent trade outcomes and can block or elevate strategies/conditions based on actual performance patterns.

### Reports Tab

The Reports tab generates and displays trading reports. End-of-day reports include:

- Trade count.
- Wins/losses.
- Gross P&L.
- Charges.
- Net P&L.
- Capital used.
- Trade table.
- Daily summary.

## 10. Broker Integration: FYERS

FYERS support in the application includes:

- Automated order placement.
- Historical data fetching.
- Live market data through WebSocket.
- REST quote fallback.
- Option chain fetching.
- Position and orderbook management.
- Order placement, modify, cancel, and exit.
- Real-time order/trade/position callbacks through order WebSocket.
- Python integration through `fyers-apiv3`.
- Options and futures automation for supported instruments.

### REST API Usage

REST calls are used for:

- Quotes.
- Historical candles.
- Option chain.
- Order placement.
- Orderbook.
- Positions.
- Funds/margins where available.
- Modifying and cancelling orders.

### Market WebSocket Usage

The market WebSocket is handled by `FyersMarketDataBridge` in `uimp_v7_live_trader.py`.

It is used for:

- Subscribing to live symbols.
- Receiving `SymbolUpdate` events.
- Caching latest quotes.
- Reducing REST quote dependency.
- Improving quote freshness for option entry/exit decisions.

If the WebSocket receives invalid symbols, the app logs them and removes them from the subscription set. Invalid symbol examples often come from expired or incorrectly formatted option symbols.

### Order WebSocket Usage

The order WebSocket is started only in real live mode. Paper mode does not need broker order callbacks.

It subscribes to:

- Orders.
- Trades.
- Positions.
- General updates.

It is used for:

- Confirming real order events.
- Tracking fills.
- Updating protective order state.
- Logging order/trade/position callbacks.
- Detecting live broker execution changes faster than polling.

If order WebSocket authentication fails, the likely causes are:

- Expired token.
- Token accepted for REST but not accepted for WebSocket.
- Broker session invalidated.
- Incorrect app/client credentials.
- FYERS WebSocket session issue.
- Local network drop.

## 11. Supported Instruments

The current `INSTRUMENTS` map in `uimp_v7_live_trader.py` includes:

| Instrument | Spot Symbol | Option Prefix / Mode | Lot Size | Strike Gap | Session |
| --- | --- | --- | ---: | ---: | --- |
| NIFTY | `NSE:NIFTY50-INDEX` | `NSE:NIFTY` | 75 | 50 | NSE |
| BANKNIFTY | `NSE:NIFTYBANK-INDEX` | `NSE:BANKNIFTY` | 35 | 100 | NSE |
| FINNIFTY | `NSE:FINNIFTY-INDEX` | `NSE:FINNIFTY` | 65 | 50 | NSE |
| MIDCPNIFTY | `NSE:MIDCPNIFTY-INDEX` | `NSE:MIDCPNIFTY` | 140 | 25 | NSE |
| SENSEX | `BSE:SENSEX-INDEX` | `BSE:SENSEX` | 20 | 100 | BSE |
| BANKEX | `BSE:BANKEX-INDEX` | `BSE:BANKEX` | 30 | 100 | BSE |
| CRUDEOIL | MCX dynamic | Futures/direct | 100 | N/A | MCX |
| NATURALGAS | MCX dynamic | Futures/direct | 1250 | N/A | MCX |
| CRUDEOILM | MCX dynamic | Futures/direct | 10 | N/A | MCX |
| NATGASM | MCX dynamic | Futures/direct | 250 | N/A | MCX |

## 12. Market Sessions

Session handling matters because the strategy blocks or allows entries by market time.

### NSE And BSE

Default Indian equity/index session behavior:

- Open: 09:15 IST.
- Entry start: 09:30 IST.
- Entry end: 15:15 IST.
- Close: 15:30 IST.
- EOD/session close handling: around 15:15 onward.

The strategy avoids the very early opening window by default because spreads, volatility, and false breakouts are often higher there.

### MCX

MCX session behavior:

- Open: 09:00 IST.
- Main close: 23:30 IST.
- Session close handling: around 23:20 IST.
- Morning activity window: 09:00-11:30.
- Afternoon/evening activity window: 14:00-23:20.
- Chop window: 12:00-13:45.

## 13. Strategy Philosophy

The strategy is currently built around one core idea:

Strong trades should have multiple confirmations before risking capital.

It is not trying to take every possible movement. It is trying to take trades where:

- Trend and regime are supportive.
- Signal type is historically stronger.
- Candle structure confirms continuation or breakout.
- Higher timeframe context agrees.
- Option chain data does not contradict the trade.
- Liquidity and spread are acceptable.
- Quote is fresh enough.
- Risk limits allow the trade.

This naturally produces fewer trades than a raw signal generator. A lower trade count is not automatically a problem. It can mean the filter stack is doing its job. However, if the trade count is too low, it should be reviewed with:

- Backtest trade count by day.
- Paper trigger logs.
- Block reason logs.
- Instrument list.
- Timeframe.
- Entry type filters.
- HTF/PCR/OI veto settings.
- Market regime distribution.

## 14. Current Default Strategy Profile

The current profile is a high-precision option buying profile.

### Current Main Defaults

| Parameter | Current Default | Meaning |
| --- | ---: | --- |
| `risk_pct` | 2.0 | Risk budget per trade as percent of capital. |
| `capital` | 100000 | Default account capital reference. |
| `min_score` | 50 | Base signal score threshold. |
| `min_confluence` | 3 | Base confluence threshold. |
| `min_conf_tl` | 3 | Minimum confluence for trendline break. |
| `min_adx` | 12 | Minimum ADX strength. |
| `sl_atr_mult` | 2.0 | Spot ATR stop multiplier. |
| `tp1_mult` | 2.0 | First spot target multiplier. |
| `tp2_mult` | 3.0 | Second spot target multiplier. |
| `max_mult` | 4.5 | Extended target multiplier. |
| `tp_mode` | `pct` | Option target mode uses premium percent levels. |
| `tp1_pct` | 5.0 | First option premium target. |
| `tp2_pct` | 10.0 | Second option premium target. |
| `trail_atr_mult` | 1.2 | Trailing stop sensitivity. |
| `max_daily_losses` | 5 | Daily loss stop count. |
| `daily_loss_limit_pct` | 3.0 | Daily loss limit as percent of capital. |
| `max_circuit_breaker_pct` | 5.0 | Hard circuit breaker. |
| `max_option_loss_pct` | 20.0 | Option premium max loss guard. |
| `high_precision_mode` | true | Enables strict precision gating. |
| `precision_entry_types` | `TL BREAK`, `MOM ENTRY` | Allowed precision entries. |
| `precision_regimes` | `TRENDING` | Preferred regime in precision mode. |
| `precision_convictions` | `HIGH`, `EXTREME` | Required conviction tiers. |
| `precision_start_hhmm` | 930 | Precision mode start time. |
| `precision_end_hhmm` | 1430 | Precision mode end time. |
| `precision_min_score` | 45 | Precision-specific score floor. |
| `precision_min_conf` | 5 | Precision-specific confluence floor. |
| `blocked_entry_types` | `ZONE PULL` | Blocks weaker pullback zone entries. |
| `enable_market_ws` | true | Enable market data WebSocket. |
| `enable_order_ws` | true | Enable order callback WebSocket in live mode. |
| `respect_available_funds` | true | Live/paper config can check available funds. |
| `fund_buffer_pct` | 5.0 | Fund buffer before placing trades. |
| `allow_premium_sell_mode` | false | Premium selling is disabled by default. |

### What High-Precision Mode Means

High-precision mode is a strict gate. A signal must pass more than a basic buy/sell condition.

The current high-precision gate prefers:

- Entry type: `TL BREAK` or `MOM ENTRY`.
- Regime: `TRENDING`.
- Conviction: `HIGH` or `EXTREME`.
- Time window: 09:30 to 14:30 IST.
- Score at or above precision floor.
- Confluence at or above precision floor.
- Strong candle/trend confirmation.
- OI/PCR validation where enabled and available.
- Higher timeframe and cross-timeframe validation where enabled.

### Why The Trade Count May Be Lower

A high-precision strategy intentionally rejects many possible trades. Reasons include:

- Entry type not allowed.
- Regime not trending.
- Score too low.
- Confluence too low.
- HTF anchor veto.
- Cross-timeframe disagreement.
- PCR/OI invalid or contradictory.
- Spread too high.
- Option quote stale.
- Liquidity not acceptable.
- Max daily risk or loss guard active.
- Existing same-direction or conflicting position.
- Time outside precision window.

So if NIFTY has only 54 or 83 trades in a backtest, the count may be consistent with the strict profile. More positions in visual charts do not always mean more valid executable trades after cost, spread, quote, timing, and risk filters.

## 15. Strategy Signal Pipeline

The live strategy signal pipeline is implemented primarily in `uimp_v7_live_trader.py`.

High-level flow:

```mermaid
flowchart TD
    Data["Fetch recent candles"]
    Ind["Compute indicators"]
    SMC["Compute SMC state"]
    Regime["Detect market regime"]
    OI["Fetch option chain, PCR, OI walls"]
    Signal["Generate raw signal"]
    Score["Score and confluence"]
    Conviction["Assign conviction"]
    Precision["High precision gate"]
    HTF["HTF and cross-TF validation"]
    Risk["Risk, daily loss, quote, spread, funds"]
    Execute["Place paper/live order"]

    Data --> Ind
    Ind --> SMC
    Ind --> Regime
    Regime --> OI
    OI --> Signal
    Signal --> Score
    Score --> Conviction
    Conviction --> Precision
    Precision --> HTF
    HTF --> Risk
    Risk --> Execute
```

Each stage can block a trade. This is why trigger logs are essential. A visible market move is not enough; the engine needs all required stages to pass.

## 16. Data Inputs Used By The Strategy

### Candle Data

The strategy consumes OHLCV candle data:

- Open.
- High.
- Low.
- Close.
- Volume.
- Timestamp.

For backtest, candles are historical. For paper/live, candles are refreshed during the trading loop.

### Live Quotes

Live quotes are used for:

- Option premium.
- Entry price.
- Exit price.
- Spread.
- Quote age.
- Bid/ask validation.
- Fallback pricing if WebSocket has no latest quote.

Market WebSocket is preferred when available. REST quotes are used as fallback.

### Option Chain

Option chain data is used for:

- Open interest.
- PCR.
- Resistance/support walls.
- Option selection.
- Liquidity analysis.
- Directional bias validation.
- OI-based entry veto.

### Broker State

In live mode, broker state is used for:

- Existing positions.
- Pending orders.
- Orderbook status.
- Funds/margins.
- Order fill confirmation.
- Protective order status.

## 17. Indicator Stack

The strategy computes several indicators, including:

- EMA.
- RSI.
- MACD.
- ATR.
- Supertrend.
- ADX/DMI.
- VWAP-related levels where available.
- TRAMA optional filter.
- Volume and candle features.

The goal is not to use one indicator as a magic signal. The app combines multiple pieces into a confluence score.

### EMA

EMA is used for trend direction, dynamic support/resistance, and continuation context.

Typical usage:

- Price above faster/medium EMA supports bullish continuation.
- Price below faster/medium EMA supports bearish continuation.
- EMA bounce can create an entry type, though current precision profile generally favors `TL BREAK` and `MOM ENTRY`.

### RSI

RSI is used as a momentum and guard signal. The `rsi_guard` default is enabled. It helps avoid trades where momentum is too weak or already extended in an unfavorable way.

### MACD

MACD is used as a trend/momentum confirmation signal. It can help confirm direction when combined with EMA and candle structure.

### ATR

ATR is central to risk logic:

- Stop distance.
- Target distance.
- Trailing stop.
- Volatility filter.
- Slippage cap in backtest.
- Instrument-specific profile multiplier.

### Supertrend

Supertrend is used as an additional trend confirmation. It is not the only decision-maker but contributes to trend and confluence logic.

### ADX/DMI

ADX/DMI helps identify strength and direction:

- ADX indicates trend strength.
- DMI direction supports long/short bias.
- Current minimum ADX default is relatively permissive at 12, but the high-precision gate adds other filters.

## 18. Smart Money Concept Layer

The strategy has a Smart Money Concept layer, usually called SMC in the code and docs.

SMC logic can include:

- Break of structure.
- Change of character.
- Liquidity sweep.
- Swing highs and lows.
- Zones.
- Pullback areas.
- Trendline break context.

In the current practical profile, SMC is most useful as part of confluence and signal classification. It helps classify entries such as:

- Trendline break.
- Retest.
- Zone pullback.
- Momentum entry.
- EMA bounce.

The current profile blocks `ZONE PULL` by default because it was weaker and more loss-prone in prior analysis.

## 19. Market Regime Detection

Market regime detection attempts to answer: what type of market is this?

Common regimes include:

- Trending.
- Ranging/choppy.
- Breakout.
- Pre-expiry behavior.
- Volatile or abnormal movement.

The current high-precision profile prefers `TRENDING`. This is because option buying generally performs better when there is enough directional follow-through to overcome:

- Spread.
- Brokerage and taxes.
- Premium decay.
- Slippage.
- False breakouts.

Ranging markets are dangerous for option buying because premium can decay even when spot moves slightly in the expected direction.

## 20. Option Chain, PCR, And OI Logic

Option chain intelligence is important in this app. It is used to prevent the strategy from blindly buying calls or puts against strong option market evidence.

### PCR

PCR means put-call ratio. It is used as a sentiment and positioning measure.

Basic interpretation:

- High put OI can indicate support or crowding, depending on context.
- High call OI can indicate resistance or crowding, depending on context.
- PCR extremes can be useful but must not be interpreted mechanically.

The app has `require_pcr_validity` enabled by default. That means the strategy can demand valid PCR/chain information before trusting option-chain signals.

### OI Walls

OI walls are strikes with significant open interest. They can act as:

- Resistance.
- Support.
- Magnet zones.
- Rejection areas.
- Breakout confirmation levels.

The strategy can use OI walls to decide whether a trade has room to move.

### OI Entry Veto

The default config includes OI entry veto behavior:

- `oi_entry_veto_enabled = True`.
- `oi_entry_veto_score = 1.5`.

This means option-chain evidence can block a trade if it strongly contradicts the signal.

### OI Cache

The app caches OI/option-chain data. Current default:

- `oi_cache_ttl_sec = 1800`.

This avoids excessive option-chain calls but means OI data is not necessarily tick-by-tick. For very fast markets, shorter cache intervals may improve responsiveness but increase API usage.

## 21. Entry Types

The strategy recognizes several entry types, but not all are enabled in the current precision profile.

### TL BREAK

`TL BREAK` means trendline break. It is one of the current preferred entry types.

Why it is favored:

- It can capture breakout continuation.
- It works better when aligned with a trending regime.
- It tends to produce clearer invalidation.
- It can be confirmed with volume, candle close, ADX, and HTF bias.

Typical requirements:

- Price breaks a meaningful trendline or structure.
- Candle confirmation is strong enough.
- Score/confluence passes threshold.
- Regime supports continuation.
- Option chain does not contradict.

### MOM ENTRY

`MOM ENTRY` means momentum entry. It is also one of the current preferred entry types.

Why it is favored:

- It captures strong continuation.
- It can enter after directional force appears.
- It performs better when the market is trending and not mean-reverting.

Risk:

- It can enter late if not guarded.
- It can fail during sudden reversal after a strong candle.

Current safeguards:

- Precision time window.
- Score/confluence floor.
- Conviction gate.
- Reversal detection.
- Quote/spread/liquidity validation.
- HTF/cross-TF checks.

### RETEST

`RETEST` can be useful after a breakout retests a level. It is not the main precision focus right now, but can be used in broader strategy variants.

Benefits:

- Better entry price than chasing momentum.
- Clear invalidation level.

Risks:

- Retest can fail.
- Market can move without retesting, causing missed trades.
- In fast option markets, waiting for retest can lose premium opportunity.

### EMA BOUNCE

`EMA BOUNCE` looks for price continuation from moving average support/resistance.

Benefits:

- Works in clean trends.
- Simple structure.

Risks:

- Fails in chop.
- Can overtrade if the market repeatedly touches EMA without follow-through.

### ZONE PULL

`ZONE PULL` means zone pullback. It is currently blocked by default.

Reason:

- Past analysis showed it can be weaker for the current option-buying precision profile.
- Pullback entries can become traps in choppy markets.
- Option decay punishes slow pullbacks.

It can still exist in the code for experimentation, but it is not part of the current preferred default.

## 22. Score, Confluence, And Conviction

The strategy does not act only on a single condition. It builds a score and confluence.

### Score

Score represents quality of signal evidence. It can include:

- Trend alignment.
- Momentum confirmation.
- Candle strength.
- SMC confirmation.
- Regime suitability.
- Option-chain confirmation.
- Volume or volatility context.

Current important thresholds:

- Base `min_score`: 50.
- Precision `precision_min_score`: 45.
- Entry-type/regime specific floors can be higher.

Examples of stricter floors in the signal logic:

- Breakout: around 65.
- Pre-expiry: around 60.
- Trending momentum entry: around 60.
- Trending EMA bounce: around 65.

### Confluence

Confluence means number or strength of confirming factors. Current important thresholds:

- Base `min_confluence`: 3.
- Trendline minimum `min_conf_tl`: 3.
- Precision `precision_min_conf`: 5.

### Conviction

Conviction tiers include:

- Low.
- Medium.
- High.
- Extreme.

Current precision profile requires:

- `HIGH`, or
- `EXTREME`.

This is one reason lower-confidence signals visible on charts do not become trades.

## 23. Direction Logic

The strategy supports long and short market direction. For index option buying:

- Bullish direction maps to buying CE.
- Bearish direction maps to buying PE.

Important distinction:

- A "short" signal in paper trade usually means bearish direction, not necessarily selling option premium.
- Premium selling mode is disabled by default.
- For options, the default execution is buy CE for long and buy PE for short.

This explains why the UI may show "FINNIFTY SHORT" in paper trade: it usually means the strategy wanted bearish exposure through PE buying, not naked option selling.

## 24. Option Selection

Option selection uses:

- Underlying/spot price.
- Instrument strike gap.
- Expiry logic.
- Direction.
- Option chain availability.
- Quote validity.
- Spread.
- Liquidity.
- Premium and risk constraints.

For index options:

- Bullish signal selects a call option.
- Bearish signal selects a put option.
- Strike is selected based on spot, configured gap, expiry, and chain data.

The application must generate a valid FYERS symbol. Invalid symbols cause WebSocket errors like:

```text
Please provide a valid symbol
```

Common causes:

- Wrong expiry format.
- Expired contract.
- Instrument weekly expiry changed.
- Strike not listed.
- BSE/NSE prefix mismatch.
- Subscription attempted before chain validation.

The current app tries to remove invalid symbols from market WebSocket subscriptions after FYERS reports them.

## 25. Trade Execution Pipeline

The live/paper execution pipeline is handled by `LiveTrader._execute_entry`.

```mermaid
sequenceDiagram
    participant Loop as Trader Loop
    participant Signal as Signal Engine
    participant Risk as Risk Checks
    participant Quote as Quote/Option Chain
    participant OM as OrderManager
    participant Broker as FYERS
    participant Log as Logs/Status

    Loop->>Signal: Generate direction and entry type
    Signal->>Risk: Validate score, confluence, HTF, OI, regime
    Risk->>Quote: Validate option symbol, quote, spread, liquidity
    Quote->>OM: Send entry request
    alt Paper
        OM->>OM: Simulate immediate fill
    else Live
        OM->>Broker: place_order
        Broker-->>OM: order id
        OM->>Broker: poll/order callback for fill
    end
    OM-->>Risk: confirmed fill
    Risk->>OM: place protective SL and TP
    Risk->>Log: write position, feed log, trade log, status
```

Key principle: in real live mode, protective SL/TP orders are placed after entry fill confirmation, not before. This prevents the app from placing orphan protective orders when entry fails.

## 26. Order Manager

`OrderManager` abstracts paper and real order behavior.

### Paper Mode

In paper mode:

- No real broker order is placed.
- The app generates paper order IDs.
- Fills are simulated immediately.
- Paper trades are logged and reflected in internal position state.
- Order WebSocket is not used.

### Live Mode

In live mode:

- Orders are placed through FYERS.
- Entry order ID is captured.
- Fill is confirmed through orderbook/callbacks.
- SL and TP orders are placed after fill.
- Modify/cancel actions go through broker API.
- Exit all can be called for a symbol/position.

### Product Type

The app uses intraday product type for live order flow.

### Protective Orders

The app supports:

- Stop-loss orders.
- SL-L or SL-M selection.
- TP limit orders.
- Modification and cancellation.

Config:

- `use_sl_limit_protection = True`.
- `sl_limit_buffer_pct = 2.0`.

For very low premiums, the app can prefer SL-M because SL-L may be unreliable or rejected.

## 27. Paper Vs Auto Vs Live Strategy Parity

This is one of the most important areas.

### Backtest

Backtest uses `uimp_v7_fyers_backtest.py`. It has its own simulation engine but has been aligned with the live precision profile:

- Risk default is 2 percent.
- High precision mode is enabled by default.
- Entry types are restricted to the precision set.
- `ZONE PULL` is blocked.
- OI proxy is disabled by default in high precision unless explicitly enabled.
- Realistic costs, theta, and slippage are modeled.

### Paper Trade

Paper trade uses `LiveTrader` in paper mode. That means it runs the real-time loop but uses simulated order fills.

Paper mode is useful because:

- It sees current market data.
- It runs the same live signal generator.
- It uses the same position and exit logic.
- It logs real-time block reasons and status.

### Auto Paper

Auto paper also uses the live trading engine. The simple auto path has been updated to mirror paper/backtest precision defaults:

- Same precision entry types.
- Same risk default.
- Same high-precision time window.
- Same core filters.
- No forced `max_trades_today` cap for paper by default.

### Real Live

Real live uses the same `LiveTrader` logic, but `OrderManager` sends orders to FYERS.

Additional live requirements:

- Valid token.
- Broker connection.
- Quote validity.
- Fund/margin availability.
- Existing position/order checks.
- Real order fill confirmation.
- Order WebSocket callbacks where supported.

### Why Paper Can Trigger But Live Does Not

Paper and live can differ even with the same strategy. Reasons include:

- Live token/session invalid.
- Funds unavailable or unreadable.
- Existing live position conflict.
- Pending live order conflict.
- Option quote stale in live.
- Spread too wide.
- FYERS rejects order.
- Real fill not confirmed.
- Live broker orderbook unavailable.
- WebSocket/order callback disconnected.
- Contract symbol valid in paper simulation but invalid at broker.
- Live mode has additional graduated-live safety caps.

So the question "is the strategy the same?" has this answer:

The strategy profile is intended to be the same across backtest, paper, and simple auto. The execution environment is different. Live has broker and capital checks that paper does not always have.

## 28. Backtest Engine

The backtest engine lives in `uimp_v7_fyers_backtest.py`.

It supports:

- Historical data fetch.
- Indicator calculation.
- Signal generation.
- Realistic next-bar entry.
- Risk-based P&L.
- Costs.
- Slippage.
- Theta modeling.
- Trailing stop behavior.
- High-precision mode.
- CSV export.

### Realistic Mode

Realistic mode is important. It attempts to avoid overly optimistic backtests by modeling:

- Entry on next bar.
- Spread.
- Slippage.
- Theta decay.
- Brokerage and transaction costs.
- Premium movement approximation.

### Cost Model

The current backtest includes modeled option trading cost:

- `OPTION_COST_PER_LOT = 350.0`.
- `THETA_COST_PER_LOT_PER_BAR = 8.0`.

These are approximations. They help prevent tiny theoretical wins from showing as real wins.

### Risk-Based P&L

Backtest trade P&L is risk-budget based. If capital is Rs 25,000 and risk is 2 percent, the risk budget is Rs 500. With modeled cost around Rs 350 per lot, the strategy must move enough to overcome cost. Very low risk budgets can make backtests look worse because transaction cost becomes too large relative to the intended risk.

### High-Precision Backtest

High precision in backtest means:

- Fewer but cleaner trades.
- Stronger filters.
- OI proxy disabled by default unless explicitly requested.
- Next-bar confirmation used to avoid same-candle hindsight.
- Same-candle trailing upgrades are prevented.

### Current Verified Local Backtest Snapshot

A recent local NIFTY focused backtest at Rs 25,000 capital, realistic mode, and OI proxy disabled produced:

- 83 trades.
- 83 wins.
- 0 losses.
- 100 percent backtest win rate.
- Final capital around Rs 36,674.
- Entry types: 56 `TL BREAK`, 27 `MOM ENTRY`.

This is a local historical result, not a live guarantee. It should be treated as an engineering validation that the current backtest run is profitable under its assumptions, not proof that live results will match.

## 29. Backtest Limitations

Backtest is essential, but it has limitations:

- It may use spot/index candles rather than actual option candle data for every selected option.
- Option premium behavior is approximated in places.
- Bid/ask spread can change faster than candle data.
- Real fills may be worse than modeled fills.
- Sudden reversals can happen inside a candle.
- Option chain data may not be historically complete.
- Slippage and theta assumptions may be too optimistic or too pessimistic depending on market.
- API data quality can vary.
- Historical performance can be overfit.

Because of these limitations, strong workflow is:

1. Backtest.
2. Paper trade.
3. Review logs.
4. Run auto paper.
5. Start tiny live size.
6. Scale only after live evidence.

## 30. Live Trader Loop

The live trader loop is in `LiveTrader.run`.

At a high level it does:

1. Start real-time streams.
2. Check market/session status.
3. Refresh instrument data.
4. Compute indicators.
5. Check open position exits.
6. Generate new entry signals.
7. Validate strategy filters.
8. Validate option chain and quotes.
9. Place entry orders.
10. Place protective orders.
11. Write logs and status.
12. Sleep until next poll/cycle.
13. Repeat until stopped, session ends, or risk limit triggers.

The loop also watches:

- Stop requested by user.
- Stop after minutes.
- Max trades setting if enabled.
- Circuit breaker.
- Daily loss limit.
- Existing position state.
- End-of-day exit.

## 31. Position State

When the trader opens a position, it stores a detailed position object.

Important fields include:

- Instrument.
- Direction.
- Entry type.
- Option symbol.
- Strike.
- Option type.
- Delta if available.
- Entry premium.
- Quantity.
- Lots.
- Lot size.
- Capital deployed.
- Total capital.
- Capital percent.
- Entry order ID.
- SL order ID.
- TP order ID.
- Spot entry.
- Spot stop.
- Spot targets.
- Option stop.
- Option targets.
- Score.
- Confluence.
- RSI.
- ADX.
- ATR.
- Regime.
- IV/VIX/Greeks where available.
- Bid/ask/spread.
- OI walls.
- OI bias.
- Market condition.
- Learning/adaptive decision info.
- Conviction.
- Scale multiplier.

This is why "Capital Used" can be shown in positions, reports, and logs. The engine tracks capital deployed and capital percent at position entry.

## 32. Exit Logic

Exit logic can be triggered by:

- Stop loss.
- Target.
- Trailing stop.
- Reversal detection.
- Max option loss.
- End-of-day.
- Manual stop.
- Circuit breaker.
- Broker/order failure recovery.

The exit path:

1. Fetch latest option quote.
2. Use option premium if available.
3. Fall back to spot delta estimate only when necessary.
4. Cancel protective orders if needed.
5. Exit broker position in live mode.
6. Calculate gross P&L.
7. Calculate charges.
8. Calculate net P&L.
9. Write trade to logs.
10. Update daily stats, loss streak, win/loss state.

The app records net result after charges, which is more realistic than gross-only reporting.

## 33. Charges And Net P&L

The `calculate_charges` function models Indian trading charges. It considers:

- Buy value.
- Sell value.
- Exchange.
- Futures/option mode.
- Brokerage/taxes/fees.

For strategy evaluation, net P&L is more important than gross P&L. A strategy with many tiny gross wins can become a loser after:

- Brokerage.
- STT.
- Exchange transaction charges.
- GST.
- SEBI charges.
- Stamp duty.
- Slippage.
- Spread.
- Theta.

This is one reason the app now warns when risk budget is too small relative to expected round-trip cost.

## 34. Risk Management

Risk management is central to UIMP.

### Per-Trade Risk

Current default:

- `risk_pct = 2.0`.

This means the app sizes risk using 2 percent of configured capital. It does not mean every trade will lose exactly 2 percent, because option premium, lot size, fill price, and stop behavior matter.

### Daily Loss Limit

Current default:

- `daily_loss_limit_pct = 3.0`.

If daily losses exceed this limit, the app can stop taking trades.

### Circuit Breaker

Current default:

- `max_circuit_breaker_pct = 5.0`.

This is a harder risk stop.

### Max Daily Loss Count

Current default:

- `max_daily_losses = 5`.

This stops repeated losses even if the percentage limit is not reached.

### Entry Drawdown Guard

Current default:

- `max_entry_drawdown_pct = 3.0`.

This protects against entering when drawdown conditions are already unfavorable.

### Max Option Loss

Current default:

- `max_option_loss_pct = 20.0`.

This helps cap option premium damage if the premium moves sharply against the position.

### Available Funds

Current default:

- `respect_available_funds = True`.
- `fund_buffer_pct = 5.0`.

Meaning: if broker funds are readable, the app can avoid placing trades that exceed available funds plus buffer. However, the user requested not to over-restrict trades purely because of funds when the trade is otherwise possible. The correct behavior is to use available funds as a live safety check, not as a strategy quality signal.

### Liquidity And Spread

Defaults:

- `liquidity_check = True`.
- `max_spread_pct = 3.0`.
- `require_valid_option_quote = True`.
- `max_option_quote_age_sec = 10`.

These are essential for live option buying. A signal can be correct and still lose money if the option spread is too wide.

### Existing Positions

The app can inspect existing broker positions. Existing positions can block or warn live trade start depending on mode and safety rules.

Reason:

- Avoid accidental duplicate exposure.
- Avoid conflicting manual positions.
- Avoid unmanaged positions.

If a harmless unrelated position blocks live start, the app should distinguish between:

- Same instrument same strategy position.
- Manual unrelated position.
- Closed/zero quantity position.
- Stale broker position record.

## 35. Reversal And Sudden Opposite Moves

The user specifically asked why the strategy was not aware when the market suddenly turned opposite.

No strategy can detect every sudden reversal before damage. But UIMP includes several mechanisms:

- Reversal detection enabled.
- Minimum reversal bars.
- Confirmation count.
- OI-based reversal score.
- Exit-at-loss behavior.
- Trailing stop.
- Option max loss.
- Circuit breaker.
- HTF validation.
- Regime detection.
- Candle confirmation.

Current reversal defaults include:

- Reversal enabled.
- Minimum bars: 1.
- Confirmation count: 3.
- OI score: 1.5.
- Require OI: false.
- Exit at loss: true.

Why sudden reversals can still hurt:

- The reversal can occur inside a candle before candle close.
- WebSocket quote may lag or disconnect.
- Option spread may widen during reversal.
- Stop order may slip.
- Market can move through SL.
- Signal confirmation waits to avoid false exits.
- A fast V-shaped reversal can trigger late.

Improvement areas:

- Use lower timeframe confirmation for reversal.
- Add live tick momentum decay.
- Add PCR/OI shift detection.
- Add option premium velocity stop.
- Add bid/ask spread expansion guard.
- Add candle-in-progress danger detection.
- Add volatility spike exit.

## 36. Higher Timeframe And Cross-Timeframe Checks

Current defaults include:

- `use_true_htf = True`.
- `htf_resolution = 15`.
- `htf_warmup_days = 12`.
- `mandatory_anchor_veto = True`.
- `cross_tf_consensus = True`.
- `cross_tf_signal_ttl_sec = 180`.

Meaning:

- A lower timeframe signal can be blocked if higher timeframe context disagrees.
- Cross-timeframe consensus helps prevent trades against broader structure.
- Signal TTL prevents stale signals from being used too late.

This improves quality but reduces trade count.

## 37. Strategy Filters Presets

`uimp_v7_strategy_filters.py` defines preset guardrails.

### Conservative Preset

The conservative preset can include:

- Opening minutes blocked.
- Last minutes blocked.
- Loss cooldown escalation.
- Score-weighted sizing.
- Multi-bar confirmation.

This reduces risk but can make trade count low.

### Aggressive Preset

The aggressive preset uses lighter restrictions:

- Shorter time blocks.
- Less cooldown.
- Less strict sizing.
- Less multi-bar confirmation.

This increases trade count but may reduce quality.

### Current Simple Auto Behavior

The simple auto path was updated to use the same precision profile as paper/backtest rather than confusing multiple strategy dropdowns. Advanced settings can still diverge intentionally, but the simple/default path should not surprise the user.

## 38. WebSocket Architecture

### Market WebSocket

Market WebSocket is used in both paper and live when enabled.

Responsibilities:

- Connect with FYERS token.
- Subscribe to active symbols.
- Receive live tick updates.
- Cache latest LTP/bid/ask/time.
- Provide quote data to strategy execution.
- Report invalid symbols.

If market WebSocket is disconnected, the app should fall back to REST quotes where possible, but freshness warnings become important.

### Order WebSocket

Order WebSocket is used only in real live mode.

Responsibilities:

- Subscribe to broker order updates.
- Subscribe to trades.
- Subscribe to positions.
- Subscribe to general events.
- Log callbacks.
- Update order status.

If order WebSocket is disconnected, the app can still poll orderbook, but real-time execution confidence is lower.

## 39. Logging Architecture

The app uses several logging layers.

### Trade Logs

Trade logs store completed trades. They are used for:

- Positions history.
- Reports.
- Learning engine.
- P&L review.
- Backtest validation.

### Feed Logs

`TradeFeedLog` writes compact JSONL entries such as:

- `WS_MARKET`.
- `WS_ORDER`.
- `WS_TRADE`.
- `WS_POSITION`.
- Signal events.
- Block reasons.
- Entry/exit events.

These logs are useful when the user asks:

- Why did paper trade trigger but live not?
- Why was a signal blocked?
- Did WebSocket receive ticks?
- Did order callback arrive?
- Was quote stale?

### Status Files

Status files store current running state for paper and auto lanes. Suffixes include:

- `_paper`.
- `_algo`.

Separate suffixes are important because paper and auto can run in parallel without overwriting each other's status.

### Reports

Reports are stored in the reports directory. EOD report generation includes capital used and trade summary.

## 40. State And Persistence

UIMP uses a combination of:

- Streamlit session state.
- JSON config files.
- JSON status files.
- CSV trade logs.
- JSONL feed logs.
- Markdown reports.
- Learning memory JSON.

### Streamlit Session State

Streamlit session state stores UI selections, current view state, auth flags, and running thread references. One known Streamlit rule is that a widget key cannot be modified after the widget is instantiated in the same run. The app has had fixes around this for keys such as `aps_real_ack`.

### Atomic JSON Writes

`atomic_write_json` writes JSON safely using:

- Temporary file.
- Flush/fsync.
- Atomic replace.

This reduces risk of corrupt status files if the process stops during write.

### Learning Memory

The learning engine stores trade memory in:

```text
~/.uimp_trade_memory.json
```

It keeps recent trades and strategy performance stats.

## 41. Reports And Capital Used

The application now tracks capital used/deployed in multiple places:

- Open position state.
- Completed trade logs.
- Reports.
- EOD summaries.
- Dashboard records.

Capital used is important because P&L alone is not enough. A Rs 1,000 profit on Rs 5,000 deployed is very different from Rs 1,000 profit on Rs 1,00,000 deployed.

Important fields:

- `capital_deployed`.
- `capital_total`.
- `capital_pct`.
- `entry_premium`.
- `qty`.
- `lot_size`.
- `lots`.

Capital used for option buying is typically:

```text
entry premium * quantity
```

This may differ from configured risk budget. Risk budget is intended loss exposure; deployed capital is premium capital committed.

## 42. Learning Engine

The learning engine lives in `uimp_v9_learning_engine.py`.

It includes:

- `TradeMemory`.
- `LearningEngine`.
- `AdaptiveDecisionEngine`.

### TradeMemory

TradeMemory persists:

- Recent trades.
- Strategy stats.
- Condition stats.
- Time-based stats.
- Daily stats.
- Adaptation log.

It keeps roughly the last 500 trades.

### LearningEngine

LearningEngine can:

- Detect repeated mistakes.
- Block strategies with poor win rate.
- Elevate strategies with strong win rate.
- Block bad time windows.
- Block bad conditions.
- Track direction bias.

Example behavior:

- Strategy with less than 45 percent win rate over enough trades can be blocked.
- Strategy with 65 percent or higher over enough trades can be elevated.

### AdaptiveDecisionEngine

AdaptiveDecisionEngine evaluates signals using weighted factors:

- Regime match.
- Trend alignment.
- OI confirmation.
- IV suitability.
- Price action.
- Session quality.
- Historical strategy win rate.
- Risk-reward.

It can reject or reduce confidence in trades that look weak under learned conditions.

## 43. Optimization And WR Lab

Optimization and WR Lab are research tools.

They should be used to:

- Compare parameter sets.
- Identify weak entry types.
- Measure time-of-day performance.
- Measure instrument-specific behavior.
- Compare high precision vs broader profiles.
- Understand why trade count changes.

They should not be used to blindly maximize backtest performance. A parameter set with excellent historical result can be overfit and fail live.

Recommended optimization principles:

- Prefer stable results across instruments and date windows.
- Penalize low trade count if it is too small to trust.
- Penalize high drawdown.
- Penalize cost-sensitive tiny wins.
- Validate in paper before live.
- Keep changes explainable.

## 44. Standalone Application Goal

The user wants the repo to become a standalone application that can run on any system.

Current supports:

- Python package metadata.
- Requirements file.
- Streamlit launcher.
- Docker-related docs/support in README.
- Environment-variable based config paths.

To become stronger as a standalone application, recommended additions are:

- One command installer script for macOS/Windows/Linux.
- `.env.example` for FYERS and app settings.
- First-run setup wizard.
- Config validation screen.
- Local data directory abstraction.
- Health-check page.
- Better packaging command, such as `pipx install .` or executable wrapper.
- Docker Compose file with volume mounts for config/logs.
- Clear backup/restore instructions for logs and strategy store.

## 45. Important Recent Fixes And Behavior Changes

### Strategy Parity

The simple auto path was changed to align with paper/backtest precision profile. This reduces confusion from multiple strategy dropdowns and avoids accidental mismatch.

### Risk Default

Backtest and auto risk default are aligned around 2 percent.

### Max Trades In Paper

Paper mode is not forced to stop because of a live-style max-trades cap unless explicitly configured.

### Same-Candle Trail Fix

Backtest trailing logic was adjusted so a trade cannot upgrade trailing stop on the same candle as entry. This avoids unrealistic same-candle hindsight.

### OI Proxy In Backtest

OI proxy is disabled by default in high-precision backtest unless explicitly enabled. This avoids over-trusting synthetic OI behavior from OHLC data.

### WebSocket Event Filter

Event filter options must include default values such as `WS_MARKET`, or Streamlit can raise an exception. This class of issue is caused by widget default values not existing in the options list.

### Token Auto-Connect

The app attempts auto-connect when token is already validated.

## 46. Common Runtime Errors And Meaning

### `AttributeError: 'NoneType' object has no attribute 'get'`

Cause:

- A session state value expected to be a dict was `None`.

Example:

```python
st.session_state.get('algo_params', {}).get('capital', 100000)
```

If `algo_params` exists but is `None`, `.get` fails.

Fix pattern:

```python
algo_params = st.session_state.get('algo_params') or {}
capital = algo_params.get('capital', 100000)
```

### `st.session_state.<key> cannot be modified after widget is instantiated`

Cause:

- Streamlit widget key was created, then code tried to overwrite that key later in the same run.

Fix pattern:

- Initialize widget state before widget creation.
- Use a separate event/action key.
- Avoid assigning to a widget-owned key after rendering.

### `default value is not part of the options`

Cause:

- A `st.multiselect` default contains an item not present in `options`.

Fix pattern:

- Include all possible defaults in options.
- Or sanitize default list:

```python
default = [x for x in default if x in options]
```

### Market WebSocket Invalid Symbol

Example:

```text
Please provide a valid symbol
invalid_symbols: [...]
```

Causes:

- Bad expiry symbol.
- Expired option.
- Wrong strike.
- Wrong exchange prefix.
- Instrument weekly expiry mismatch.
- Symbol generated before chain validation.

### Order WebSocket Connection Lost

Causes:

- Network drop.
- FYERS WebSocket instability.
- Token/session issue.
- Idle timeout.
- Broker-side disconnect.

The app should reconnect or fall back to polling where possible.

### Broker Check Authentication Error

Example:

```text
Could not authenticate the user
```

Causes:

- Token expired.
- Token revoked.
- Wrong app credentials.
- REST and WebSocket session mismatch.
- FYERS login required again.

## 47. Why Today's Paper Loss Could Happen

The user reported concern about large paper capital loss. Possible reasons:

- Too many trades before risk caps were tightened.
- Cost too high relative to capital/risk.
- Sudden market reversal.
- Strategy allowed weaker entry types earlier.
- Paper logs not reflected correctly in positions earlier.
- Option premium moved faster than spot.
- Spread/slippage not modeled the same in paper.
- Stop logic not responding quickly enough.
- Existing data freshness issue caused stale decisions.
- Backtest looked strong but live session regime differed.

The current improvements aim to reduce those risks through:

- Stronger precision gate.
- Blocked weaker entry type.
- Risk default at 2 percent.
- Better backtest realism.
- OI/PCR validation.
- HTF validation.
- Quote freshness check.
- Spread and liquidity checks.
- Better capital used logging.
- Better paper/live strategy parity.

## 48. Why Backtest Can Fail

Backtest can fail because:

- Historical data fetch failed.
- Token expired.
- Instrument symbol invalid.
- No candles returned.
- Timeframe unsupported.
- CSV/log path issue.
- Strategy produced no trades.
- Cost model overwhelmed small risk budget.
- Widget/session value invalid.
- Backtest result file parsing failed.
- OI proxy/precision mismatch.

When backtest seems bad, check:

- Capital.
- Risk percent.
- Cost warning.
- Realistic mode.
- Entry type filters.
- Date range.
- Instrument.
- Timeframe.
- Trade count.
- Per-entry-type performance.
- Gross vs net P&L.

## 49. Why Positions May Not Reflect Paper Trade Logs

Possible causes:

- Paper trade completed and moved from open positions to completed logs.
- Dashboard reads one log file while trader writes another status file.
- Paper and auto suffixes were mixed.
- Session state did not refresh.
- Trade logger wrote completed trade but position state was cleared.
- File path/log directory mismatch.
- Capital fields missing in older records.

The correct design is:

- Open paper positions shown from active paper state.
- Completed paper trades shown from completed paper trade logs.
- Capital used shown in both active and completed records.
- Paper and live records not mixed unless explicitly requested.

## 50. Strategy Improvement Ideas

These are important improvement areas for the strategy:

### Use Real Option Candles For Backtest

The strongest improvement is to backtest on actual option premium candles, not only spot proxy. This improves:

- Premium decay realism.
- Spread behavior.
- Stop/target realism.
- Intracandle movement accuracy.

### Add Premium Velocity Reversal Detection

A sudden reversal often shows up as option premium velocity. Add checks such as:

- Premium drops X percent within Y seconds.
- Bid collapses while spot reversal starts.
- Spread expands beyond threshold.
- Premium fails to follow spot continuation.

### Add PCR/OI Shift Alerts

Instead of only static PCR/OI validation, track changes:

- PCR slope.
- OI build-up shift.
- Call writing/put writing change.
- Strike wall movement.
- Support/resistance wall flip.

### Add Market Breadth

For index trades, breadth helps avoid false index moves:

- Advancers/decliners.
- Sector participation.
- Bank/NIFTY divergence.
- Top-weight contribution.

### Add Volatility Regime Filter

Option buying depends on volatility. Use:

- India VIX.
- Intraday realized volatility.
- IV expansion/contraction.
- IV rank if available.

### Strengthen No-Trade Conditions

No trade is sometimes the best trade. More explicit no-trade conditions can include:

- Wide spread.
- Low volume.
- Post-large-candle exhaustion.
- Whipsaw count high.
- HTF inside range.
- Price near major OI wall with no breakout confirmation.

### Add Walk-Forward Validation

Optimization should use:

- In-sample period.
- Out-of-sample period.
- Rolling validation.
- Multiple instruments.
- Multiple market regimes.

## 51. Operational Workflow: First-Time Setup

1. Install Python 3.10 or newer.
2. Create virtual environment.
3. Install requirements:

```bash
pip install -r requirements.txt
```

4. Configure FYERS credentials.
5. Start app:

```bash
python uimp_app.py
```

6. Open:

```text
http://127.0.0.1:8502/
```

7. Login/connect FYERS.
8. Confirm broker status.
9. Run a backtest.
10. Start paper trade before live.

## 52. Operational Workflow: Backtest

Recommended backtest workflow:

1. Select instrument.
2. Select timeframe.
3. Use realistic mode.
4. Use current high-precision profile.
5. Set capital realistically.
6. Use risk around intended real risk.
7. Run test.
8. Review:
   - Net P&L.
   - Trade count.
   - Win rate.
   - Drawdown.
   - Entry type breakdown.
   - Day-wise performance.
   - Loss reasons.
9. Export CSV.
10. Compare with paper trade behavior.

## 53. Operational Workflow: Paper Trading

Recommended paper workflow:

1. Connect broker token.
2. Ensure market data is fresh.
3. Start paper trade.
4. Watch:
   - Market WebSocket tick time.
   - Last candle time.
   - Scan status.
   - Trigger logs.
   - Block reasons.
   - Open positions.
   - Completed paper trades.
5. Let it run for multiple sessions.
6. Review reports and logs.
7. Only then consider live.

## 54. Operational Workflow: Live Trading

Recommended live workflow:

1. Confirm token valid.
2. Confirm broker session OK.
3. Confirm funds readable.
4. Confirm market WebSocket active.
5. Confirm order WebSocket active.
6. Confirm no unexpected open positions.
7. Confirm pending orders empty or intentional.
8. Start with smallest possible size.
9. Monitor first order manually.
10. Confirm protective SL/TP placement.
11. Stop immediately if:
    - Broker auth errors appear.
    - Quotes are stale.
    - Order WebSocket repeatedly disconnects.
    - Protective orders fail.
    - Spread is abnormal.
    - Position state differs from broker.

## 55. Health Checks

The app health checks include:

- Broker session.
- Funds available.
- Pending orders.
- Clock sync.
- Data freshness.
- Realistic backtest mode.
- WebSocket status.
- Existing positions.
- GTT status note.

### Funds Available Warning

If funds cannot be read, the app should warn. It should not treat missing funds data as proof that no funds exist. In live mode, however, unavailable funds data should be handled carefully because order rejection risk is real.

### Data Freshness Warning

If last bar is extremely old, it means:

- Historical data did not refresh.
- Wrong symbol/timeframe.
- Token/API issue.
- Local clock/timezone parsing issue.
- Market closed and stale data not identified as closed-session.

Fresh data is mandatory before trusting live decisions.

## 56. Security And Credentials

Sensitive data includes:

- FYERS client ID.
- Secret key.
- Access token.
- Refresh/session data.

Recommendations:

- Do not commit real tokens.
- Store credentials outside git.
- Use environment variables or local config files.
- Rotate token if leaked.
- Separate paper/test config from real config.
- Avoid sharing screenshots containing tokens.

## 57. Data Governance

Trading logs are valuable and sensitive. They contain:

- Strategy behavior.
- Instruments.
- Trade timing.
- P&L.
- Capital.
- Broker order IDs.

Recommendations:

- Back up logs.
- Keep separate logs per environment.
- Avoid overwriting paper/live logs.
- Keep completed trade logs immutable when possible.
- Use timestamps and session IDs.

## 58. Testing And Verification

Current useful local verification commands:

```bash
python -m py_compile uimp_v7_unified.py uimp_v7_live_trader.py uimp_v7_fyers_backtest.py
```

```bash
pytest -q tests --disable-warnings
```

Backtest command patterns depend on the local runner and app UI. The important rule is: do not claim strategy is fine until a real backtest has run and the result has been inspected.

## 59. Recommended Test Coverage

Important test areas:

- Strategy config parity between paper and auto.
- High-precision entry type filtering.
- Backtest next-bar entry behavior.
- No same-candle trailing upgrade.
- OI proxy disabled by default.
- Option symbol validation.
- WebSocket invalid symbol handling.
- Session state widget key safety.
- Capital used fields in logs.
- Paper position state to dashboard.
- Live order fill confirmation before SL/TP.
- Broker auth failure handling.
- Existing position classification.

## 60. Known Technical Limitations

Current limitations:

- Streamlit is single-user oriented.
- Large main file makes maintenance harder.
- Strategy and UI logic are still closely coupled in places.
- Live broker APIs can fail outside app control.
- Backtest does not fully replace tick-level option replay.
- Logs are mostly file-based, not database-first.
- Some docs were stale before this consolidated document.
- Standalone packaging can be improved.
- Error recovery can be made more formal.

## 61. Recommended Architecture Improvements

Future architecture should gradually separate:

- UI layer.
- Strategy engine.
- Risk engine.
- Data provider layer.
- Broker adapter layer.
- Execution engine.
- Persistence layer.
- Reporting layer.

Suggested future module layout:

```text
uimp/
  app/
    streamlit_app.py
    tabs/
  broker/
    fyers_client.py
    market_ws.py
    order_ws.py
  data/
    candles.py
    option_chain.py
    quotes.py
  strategy/
    indicators.py
    smc.py
    regime.py
    signals.py
    filters.py
  execution/
    live_trader.py
    order_manager.py
    risk.py
  backtest/
    engine.py
    fills.py
    costs.py
  learning/
    memory.py
    adaptive.py
  reporting/
    eod.py
    exports.py
```

This would make the app easier to test and safer to modify.

## 62. Strategy Improvement Roadmap

### Priority 1: Protect Capital

- Keep high-precision default.
- Keep weaker entry types blocked.
- Keep realistic cost warnings.
- Strengthen live stale-data block.
- Strengthen quote/spread block.
- Add premium velocity stop.
- Add stricter broker state reconciliation.

### Priority 2: Improve Backtest Realism

- Add real option candle backtesting.
- Add historical spread model.
- Add intrabar stop/target simulation.
- Add walk-forward validation.
- Add out-of-sample score.

### Priority 3: Improve Live Awareness

- Track live PCR/OI shifts.
- Track option premium momentum.
- Track spread expansion.
- Track tick-level reversal behavior.
- Track sector/breadth confirmation.

### Priority 4: Improve User Clarity

- Show one clear active strategy profile.
- Show paper vs auto parity status.
- Show why a trade was blocked.
- Show broker vs app position reconciliation.
- Show capital used everywhere.
- Show live order callback status.

### Priority 5: Standalone Packaging

- Add first-run setup wizard.
- Add cross-platform launcher.
- Add packaged binary or simple installer.
- Add `.env.example`.
- Add Docker Compose.
- Add backup/restore docs.

## 63. Glossary

| Term | Meaning |
| --- | --- |
| UIMP | Unified Indian Markets Platform. |
| FYERS | Broker/API used for market data and trading. |
| Paper trade | Simulated trading using live strategy logic but no real orders. |
| Live trade | Real broker orders. |
| Backtest | Historical simulation. |
| WebSocket | Persistent live connection for market/order updates. |
| OI | Open interest. |
| PCR | Put-call ratio. |
| HTF | Higher timeframe. |
| SMC | Smart Money Concept. |
| ATR | Average true range, volatility measure. |
| ADX | Trend strength indicator. |
| SL | Stop loss. |
| TP | Take profit. |
| SL-L | Stop-loss limit order. |
| SL-M | Stop-loss market order. |
| CE | Call option. |
| PE | Put option. |
| LTP | Last traded price. |
| Spread | Difference between best ask and best bid. |
| Capital used | Premium capital deployed in a position. |
| Risk budget | Intended maximum risk allocation for a trade. |

## 64. Practical Answers To The User's Recent Questions

### Is The Strategy Same For Auto And Paper?

The intended current behavior is yes for the simple/default path. Paper and simple auto use the same high-precision strategy profile:

- `TL BREAK` and `MOM ENTRY`.
- High precision enabled.
- Risk around 2 percent.
- Same precision time window.
- Same key score/confluence gates.

Advanced settings can intentionally diverge, so the UI should make the active profile clear.

### Why Is Trade Count Low?

Because the current profile is strict. It blocks many lower-quality signals. A trade count such as 54 or 83 for NIFTY can be normal if the filters are doing their job. To decide if it is too low, inspect block reasons and day-wise opportunity count.

### Why Did Paper Trigger But Real Did Not?

Most likely because live mode has additional real-world checks:

- Broker auth.
- Funds.
- Existing positions.
- Orderbook.
- Quote freshness.
- Spread.
- Valid tradable symbol.
- Order fill confirmation.
- WebSocket/order callback health.

### Why Did Paper Lose So Much?

Likely causes include cost/risk mismatch, weak earlier entry settings, sudden reversals, stale data, or paper state/log mismatch. Current strategy changes aim to reduce this by increasing precision and aligning paper/auto/backtest.

### Can PCR Or Other Techniques Improve It?

Yes. PCR, OI shift, IV/VIX, option premium velocity, market breadth, and cross-timeframe confirmation can improve decision quality. They should be used as filters and vetoes, not as standalone buy/sell signals.

### Can The App Guarantee No Losses?

No. The correct goal is to reduce avoidable losses, cap damage, avoid bad trades, and validate with backtest plus paper before live. No live F&O strategy can guarantee no losses.

## 65. Final Operating Principle

The safest way to use UIMP is:

1. Keep one clear strategy profile.
2. Backtest it with realistic costs.
3. Paper trade it in real market conditions.
4. Compare paper triggers with backtest expectations.
5. Review every block reason and loss reason.
6. Start live only with small size.
7. Stop live immediately on broker/auth/data/order inconsistency.
8. Improve the strategy from evidence, not from hope.

The current direction of the application is correct: fewer, higher-quality trades with stronger validation, better logs, broker-aware execution, and capital protection first.
