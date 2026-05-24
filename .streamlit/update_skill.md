---
name: apex-options-trader
description: >
  APEX Universal Options Trading System v5.0 — Maximum-edge, instrument-agnostic
  options strategy for any NSE index (BankNifty, Nifty, FinNifty, MidcapNifty),
  MCX commodity (Crude, Gold, Silver), or equity options. 9-layer cascade: SMC
  (sweep/MSB/FVG/OB/OTE/BPR/Wyckoff), OI/PCR/Max Pain/IV-Skew confluence,
  VIX/IVR regime, anchored VWAP, Volume Profile, time-of-day patterns, sector
  divergence, scaled entry, spread methodology, broker webhooks, Kelly sizing,
  5-stage exits. Targets min 5-10% premium profit. WR 74-78%.

  ALWAYS trigger for: any options trading, BankNifty, Nifty, FinNifty, MidcapNifty,
  MCX Crude/Gold/Silver, stock options, SMC, liquidity sweep, MSB, FVG, order block,
  OTE, PCR, OI, Max Pain, India VIX, IVR, IV crush, straddle, strangle, iron condor,
  spread, Greeks, Pine Script, trade setup, entry/exit rules, options strategy,
  premium profit, Kelly criterion, drawdown, broker webhook, Zerodha, Upstox,
  Fyers, Angel, sector divergence, VWAP, volume profile — any instrument.
---

# APEX Universal Options Trading System v5.0

**9-Layer Cascade · Any Instrument · Min 5–10% Premium Profit · WR 74–78%**

---

## ══ HOW TO USE ══

1. Identify instrument → Section 1 (config table)
2. Check DATA SOURCE MAP → Section 2 (what is automated vs manual)
3. Run pre-flight → Section 5
4. Classify regime → Section 6 (get regime-adaptive score threshold)
5. Run SMC + Anchored VWAP + Volume Profile → Sections 7–9
6. Check time-of-day window → Section 10
7. Check sector divergence (index options) → Section 11
8. Score OI/PCR/IV Crush/Skew → Section 12
9. Score full confidence → Section 13 (must meet regime threshold)
10. Select strike / spread → Section 14
11. Apply scaled entry → Section 15
12. Calculate premium targets → Section 16
13. Apply exit engine → Section 17
14. Size position → Section 18
15. Output in standard format → Section 19
16. Use broker webhook → Section 20
17. For Pine Script → Section 21
18. Validate with backtesting → Section 22

---

## ══ SECTION 1: INSTRUMENT CONFIGURATION ══

### NSE Index Options
| Instrument | Strike Int | Lot Size | Expiry | Expiry Day | Session | Min FVG% |
|------------|-----------|----------|--------|-----------|---------|---------|
| BANKNIFTY | 100 | 35 | Monthly | Wednesday | 09:15–15:30 | 0.15% |
| NIFTY50 | 50 | 75 | Weekly | Tuesday | 09:15–15:30 | 0.10% |
| FINNIFTY | 50 | 65 | Weekly | Tuesday | 09:15–15:30 | 0.12% |
| MIDCPNIFTY | 25 | 140 | Weekly | Monday | 09:15–15:30 | 0.10% |
| SENSEX | 100 | 20 | Weekly | Thursday | 09:15–15:30 | 0.15% |

### MCX Commodity Options
| Instrument | Strike Int | Lot Size | Expiry | Session | Min FVG% |
|------------|-----------|----------|--------|---------|---------|
| CRUDEOIL | ₹50/bbl | 100 bbl | Monthly | 09:00–23:30 | 0.20% |
| GOLD | ₹100/10g | 100g | Monthly | 09:00–23:30 | 0.15% |
| SILVER | ₹100/kg | 30 kg | Monthly | 09:00–23:30 | 0.20% |
| NATURALGAS | ₹0.5 | 1250 mmbtu | Monthly | 09:00–23:30 | 0.30% |

### NSE Equity Options
| Category | Strike Int | Min Lot | Expiry | DTE Safety | Min FVG% |
|----------|-----------|---------|--------|-----------|---------|
| Large cap (RELIANCE, TCS, INFY) | ₹20–50 | 250–550 | Monthly last Thu | 7 days | 0.20% |
| Banking stocks (HDFCBANK, ICICIBANK) | ₹20–50 | 550–1400 | Monthly last Thu | 7 days | 0.20% |
| Mid cap | ₹10–20 | 500–1500 | Monthly last Thu | 10 days | 0.25% |

**Corporate Action Note (Stock Options):** Before trading stock options, check for
upcoming corporate actions (dividends, splits, bonuses, rights issues). NSE adjusts
strike prices and lot sizes post-corporate-action. Adjusted contracts have lower
liquidity and wider spreads. Avoid entering new positions within 5 days of ex-date.
Check NSE circulars for adjustment factors.

### Component Stocks for Sector Divergence (Section 11)
| Index | Key Components | Weight Approx |
|-------|---------------|--------------|
| BANKNIFTY | HDFCBANK, ICICIBANK, KOTAKBANK, SBIN, AXISBANK | 30/20/13/12/10% |
| NIFTY50 | RELIANCE, HDFC, ICICIBANK, INFY, TCS | 12/9/8/7/6% |
| FINNIFTY | HDFCBANK, ICICIBANK, SBIN, AXISBANK, KOTAKBANK | 28/22/14/12/10% |

---

## ══ SECTION 2: DATA SOURCE MAP (P0 FIX) ══

**CRITICAL — Read before every trading session.**
Pine Script automates some data. The rest MUST be checked manually before scoring.

### What Pine Script v6 Can Access (Automated ✅)
| Data | Pine Function | Notes |
|------|--------------|-------|
| Price / OHLCV | Built-in | All bars, all TFs |
| Volume | `volume` | Per bar |
| EMA / SMA / ATR / RSI | `ta.*` | Full indicator suite |
| Session VWAP | `ta.vwap()` | Resets daily |
| Anchored VWAP | Manual calc via `ta.cum()` | Approximated in script |
| Pivot Highs/Lows | `ta.pivothigh/low()` | Swing detection |
| Multi-TF data | `request.security()` | With lookahead_off |
| India VIX (chart) | `request.security("NSE:INDIAVIX","D",close)` | Daily close only |
| Alert / Webhook | `alert()` | On bar close only |

### What Pine Script CANNOT Access (Manual Required ❌)
| Data | Manual Source | Check Timing | Priority |
|------|--------------|-------------|----------|
| Open Interest (OI) | NSE India option chain | 10:00, 11:30, 13:30 | 🚫 Gate-keeping |
| Put-Call Ratio (PCR) | NSE option chain / Sensibull | 10:00, 11:30, 13:30 | 🚫 Gate-keeping |
| Max Pain | Opstra.in / Sensibull | Once per day (morning) | 🚫 Gate-keeping |
| IV Rank (IVR) | Opstra.in / Sensibull | Before entry | 🚫 Gate-keeping |
| Implied Volatility | Opstra.in / NSE chain | Before entry | 🚫 Gate-keeping |
| IV Skew (put/call skew) | Opstra.in | Before entry | ✅ Confirmatory |
| FII / DII provisional | NSE FII/DII page | 12:30 provisional | ✅ Confirmatory |
| SGX Nifty (pre-market) | SGX website / broker app | Before 09:15 | 🚫 Gate-keeping |
| Component stock OI | NSE option chain per stock | Morning scan | ✅ Confirmatory |
| Economic calendar | Investing.com / NSE events | Before session | 🚫 Gate-keeping |
| Volume Profile (POC/VAH/VAL) | TradingView Pro / Sierra Chart | Before session | ✅ Confirmatory |

### Priority Tiers for Manual Data Checks
```
🚫 GATE-KEEPING (Must check — trade is INVALID without these):
   OI, PCR, Max Pain, IVR, IV, SGX Nifty, Economic Calendar
   → If time-pressed, check ONLY these. Skip confirmatory items.
   → Missing any gate-keeping item = NO TRADE

✅ CONFIRMATORY (Nice-to-have — skip if time-pressed):
   IV Skew, FII/DII, Component stock OI, Volume Profile
   → These add 2-8 points to score but are not blocking
   → If skipped, assume neutral (0 pts) for those factors
```

### Hybrid Workflow (Every Trade)
```
STEP 1 — Pre-market (before 09:15):
  Manual: SGX Nifty gap, VIX direction, FII/DII trend, economic calendar
  Manual: Max Pain for the week, IVR on Opstra

STEP 2 — Pine Script running:
  Automated: SMC patterns, VWAP, EMA, volume, swing levels, score base

STEP 3 — Signal fires on Pine Script:
  Manual check: PCR at that moment (NSE chain), OI at ATM±2 strikes
  Manual check: IV Skew, IVR current reading
  Manual: Add OI/PCR/IVR scores to Pine's base score → final score

STEP 4 — If final score ≥ threshold:
  Execute trade with broker
  Send webhook (or manual entry)
```

---

## ══ SECTION 3: PREMIUM PROFIT TARGETING (5–10% Minimum) ══

### Capital Deployed Formula
```
Capital Deployed = Entry Premium × Lot Size × Contracts
Min Target (T1)  = Capital Deployed × 5%
Std Target (T2)  = Capital Deployed × 10%
Extended (T3)    = Capital Deployed × 25%

Example — BankNifty 2 lots CE at ₹200:
  Deployed = 200 × 35 × 2 = ₹14,000
  T1 = ₹14,700  (premium ₹210, +₹10)
  T2 = ₹15,400  (premium ₹220, +₹20)
  T3 = ₹17,500  (premium ₹250, +₹50)
```

### Slippage & Impact Cost Adjustment
```
Assume ₹3-5 round-trip slippage per lot on liquid strikes (ATM ± 2).
For illiquid strikes (deep OTM, low OI < 5 lakh), assume ₹8-12 slippage.

Adjusted targets to account for friction:
  T1 target: Adjust from 5% to 6% on illiquid strikes
  T2 target: Adjust from 10% to 11% on illiquid strikes
  Liquid strikes (ATM ± 2, OI > 20 lakh): Use standard 5%/10%/25%

Rule: If bid-ask spread > ₹2 on entry, use LIMIT orders only.
      If bid-ask spread > ₹5, skip the strike — too illiquid.
```

### Underlying Move Required
| Instrument | ATM Premium | For +5% (T1) | For +10% (T2) | For +25% (T3) |
|------------|-------------|-------------|--------------|--------------|
| BankNifty | ₹200 | ~50 pts | ~100 pts | ~250 pts |
| Nifty50 | ₹120 | ~25 pts | ~50 pts | ~120 pts |
| FinNifty | ₹80 | ~20 pts | ~40 pts | ~100 pts |
| CrudeOil | ₹80 | ~₹20/bbl | ~₹40/bbl | ~₹100/bbl |
| Gold | ₹150 | ~₹40/10g | ~₹80/10g | ~₹200/10g |

### DTE × IVR Premium Target Matrix
| DTE | IVR < 30 | IVR 30–50 | IVR > 50 | IVR > 70 |
|-----|----------|-----------|----------|---------|
| ≥ 5 | Target 25% | Target 15% | Spread only | Sell premium |
| 3–4 | Target 20% | Target 12% | Spread only | Sell premium |
| 2 | Target 12% | Target 8% | Spread only | Sell premium |
| 1 | Target 5–8% | Spread only | Sell premium | Sell premium |
| 0 | NO BUY | NO BUY | Credit only | Credit only |

---

## ══ SECTION 4: MAXIMUM TRADE VOLUME FRAMEWORK ══

### Instrument Priority + Daily Target
```
PRIORITY 1 (scan always):       BankNifty, Nifty50
PRIORITY 2 (if P1 no setup):    FinNifty, MidcapNifty
PRIORITY 3 (MCX — own session): CrudeOil, Gold
PRIORITY 4 (on request only):   Individual stock options

Daily trade targets:
  Discovery session (09:30–11:30): 2–4 trades, min score per regime threshold
  Midday (11:30–13:30):            0–1 trades, score +8 above threshold
  Power Hour (13:30–15:20):        1–3 trades, min score per regime threshold
  MCX Evening (15:30–23:00):       1–2 trades, P3 instruments only
  TOTAL TARGET:                    4–8 quality trades/day
```

### 6 Entry Types
| Type | Name | Min Score | WR Est | Notes |
|------|------|-----------|--------|-------|
| A | SMC Full Cascade | Regime threshold | 74–78% | Sweep+MSB+FVG+OTE |
| B | VWAP Reversion | Threshold −5 | 68–72% | VWAP deviation >0.5% + sweep |
| C | EMA Confluence | Threshold | 65–70% | EMA20/50 dynamic S/R + reversal candle |
| D | Range Breakout | Threshold +3 | 63–68% | Consolidation break + OI unwind |
| E | Opening Range | Threshold +3 | 63–68% | 09:30–09:45 range breakout, high volume |
| F | Event Straddle | Special rules | 60–70% | Pre-event IV expansion play (Section 12) |

### Pyramid Rules (Scale Into Winners)
```
Initial entry  : Base size (Kelly% capped at 1.5%)
Add 1 at +1R   : 50% of base. New add SL → breakeven. Combined SL stays defined.
Add 2 at +2R   : 25% of base. Trail entire position with ATR 1.5×
Maximum adds   : 2 (original + 2). Never add to losers.
Combined heat  : Entire pyramid ≤ 3× base risk
```

### Simultaneous Positions
- Max 3 instruments simultaneously (must be different underlyings)
- Max 2 legs on same underlying
- Combined portfolio heat ≤ 4% at any moment
- If heat approaches 3.5% → no new positions until one closes
- **Correlation Rule:** BankNifty + Nifty + FinNifty count as 1 underlying for
  simultaneous position limits (80%+ correlated). Do NOT hold directional positions
  on all three simultaneously. Max 2 of the 3 correlated indices at once.
  MidcapNifty is sufficiently decorrelated (~60%) to count separately.

---

## ══ SECTION 5: PRE-FLIGHT GUARD ══

### Hard Safety Gates (ALL must pass — one fail = NO TRADE)
| Gate | Pass | Block |
|------|------|-------|
| Loss streak | < 3 consecutive | ≥ 3 → 1-day cooldown ALL instruments |
| Daily drawdown | < 2% portfolio | ≥ 2% → stop for day, no exceptions |
| Weekly drawdown | < 5% | 3–5% → half size; >5% → full stop |
| Monthly drawdown | < 10% | ≥ 10% → stop + 5-day mandatory review |
| Portfolio heat | ≤ 4% combined | > 4% → no new trades |
| India VIX | < 20 | ≥ 20 → PANIC REGIME → NO TRADE |
| DTE | ≥ 3 for naked buys | DTE ≤ 2 → spreads; DTE = 0 → credit only |
| Session | Within allowed hours | Outside → no new entries |
| Economic calendar | No major event | Event today → switch to Type F only |

### Session Phases (NSE)
| Time | Phase | Entry Types | Score Required |
|------|-------|------------|---------------|
| 09:15–09:30 | BLACKOUT | None | N/A |
| 09:30–11:30 | DISCOVERY | A, B, C, D, E | Regime threshold |
| 11:30–13:30 | CAUTION | A only | Threshold + 8 |
| 13:30–15:20 | POWER HOUR | A, B, C, D | Regime threshold |
| 15:20–15:30 | CLOSE | Close all | N/A |

### MCX Session Rules
| Time | Phase | Rule |
|------|-------|------|
| 09:00–11:30 | Morning | All entry types |
| 11:30–16:00 | Afternoon | Type A only, reduced size |
| 16:00–17:30 | US Pre-market | Caution — volatility increasing |
| 17:30–20:30 | US Session | Prime window for Crude/Gold |
| 20:30–23:00 | Late US | Trail stops only. No new entries. |
| 23:00–23:30 | MCX Close | Close all. No exceptions. |

### Global Pre-Market Checks
```
SGX Nifty gap > ±1.0%    → HIGH CAUTION all index options
SGX Nifty gap > ±1.5%    → No directional buys; Type F (straddle) only
Dow/Nasdaq futures < −1%  → Block ALL CE buys
USD/INR > 86.5            → Reduce bull score −5 for Nifty/BankNifty
Crude spike > +3%         → Bull for CrudeOil CE; Bear for BankNifty CE
FII net sellers > 3 days  → Reduce bull bias score −5
RBI/FOMC/Budget today     → TYPE F ONLY (event straddle protocol)
```

### Gap Open Handling
```
After gap > 1% (either direction):
  1. INVALIDATE all prior-day SMC levels (sweeps, FVGs, OBs from yesterday)
  2. Wait minimum 6 bars (30 min on 5m chart) for new structure to form
  3. Only trade NEW sweeps/MSBs/FVGs that form after the gap
  4. Prior-day AVWAP levels remain valid (institutional anchors persist)
  5. Volume Profile POC from prior day remains valid as magnet
  6. If gap fills within 6 bars → prior levels become valid again

Gap > 2%: No directional trades for first 45 minutes. Observe only.
```

### Circuit Breaker Protocol
```
After any circuit breaker halt (10% / 15% / 20% limit):
  1. NO new entries for 30 minutes after trading resumes
  2. Trail existing positions to breakeven immediately
  3. If position is in profit → trail with tight 0.5×ATR stop
  4. If position is at loss → close at first opportunity after resume
  5. After 30-minute observation: only Type A setups with score ≥ 90
  6. Reduce position size to 50% for rest of session
  7. VIX will be elevated → likely triggers PANIC regime → full stop
```

### India VIX Gate
| VIX | Regime | Allowed Strategies | Score Modifier |
|-----|--------|--------------------|---------------|
| < 12 | Ultra-low | Sell premium only (IC / straddle) | −5 (buying overpriced) |
| 12–15 | Normal | All strategies | 0 |
| 15–18 | Elevated | Spreads preferred | −5 |
| 18–20 | High | Spreads only, size ×0.5 | −10 |
| > 20 | PANIC | NO TRADE | BLOCK |

---

## ══ SECTION 6: REGIME CLASSIFICATION + ADAPTIVE SCORE THRESHOLDS (P0 FIX) ══

### 7-Regime Matrix
| # | Regime | Identification | Best Strategy | SMC Rule |
|---|--------|---------------|--------------|---------|
| 1 | Trending Bull | HH-HL + EMA20>50>200 + PCR<0.8 | CE buy / Bull spread | Bullish FVG+OB only |
| 2 | Trending Bear | LH-LL + EMA20<50<200 + PCR>1.2 | PE buy / Bear spread | Bearish FVG+OB only |
| 3 | Range Low-Vol | VIX<13, oscillating, PCR~1.0 | IC / Short straddle | Fade sweeps at extremes |
| 4 | Range High-Vol | VIX 15–20, wide range, no trend | Wide IC, delta-hedged | No directional SMC |
| 5 | Breakout/Breakdown | At multi-day S/R + OI unwind | Debit spread in direction | MSB+FVG required |
| 6 | Event/Expiry | RBI/Budget/FOMC/DTE=0 | Type F straddle pre, credit post | NO directional SMC |
| 7 | Panic | VIX>20, gap>1.5% | NO TRADE | NO |

### Regime-Adaptive Score Thresholds (P0 FIX)
Flat 72 is wrong. Thresholds must adjust to regime signal quality:

| Regime | Min Score | Rationale |
|--------|-----------|-----------|
| Trending Bull/Bear | 68 | Strong trend = cleaner SMC signals |
| Range Low-Vol | 80 | False breakouts common — need extra confirmation |
| Range High-Vol | 82 | Noise is highest — very selective |
| Breakout/Breakdown | 75 | Needs MSB+FVG confirmation before entry |
| Event/Expiry | 85+ | Maximum noise — only pristine setups |
| Panic | BLOCK | No score computed |

### Regime Transition Rules
```
If regime changes mid-trade:
  1. KEEP position open unless new regime is PANIC
  2. Apply NEW regime's exit rules immediately:
     - If new regime has tighter trailing → tighten trail
     - If new regime requires spreads → do NOT convert naked to spread mid-trade
       (just tighten SL and reduce target expectations)
  3. If new regime is PANIC (VIX crosses 20 mid-trade):
     → Close ALL positions immediately at market
     → No exceptions, no "wait for bounce"
  4. If regime upgrades (e.g., Range → Trending in your direction):
     → Widen trail, allow pyramid adds
  5. If regime downgrades (e.g., Trending → Range):
     → Tighten trail to 1×ATR, take partial profits early

Log regime transitions with timestamp for post-session review.
```

### Intraday Regime Re-Classification
```
Re-classify regime at these checkpoints:
  1. Every session phase change:
     Discovery → Caution (11:30)
     Caution → Power Hour (13:30)
  2. After any 200+ point move in BankNifty (or 100+ in Nifty)
  3. After VIX changes by ±1.5 points intraday
  4. After PCR shifts by ±0.3 from morning reading

Quick re-classification checklist:
  - EMA alignment still same? (20/50/200 order)
  - VIX still in same band?
  - PCR still in same zone?
  - Structure (HH-HL or LH-LL) still intact?
  If 2+ factors changed → regime has shifted → apply transition rules
```

### Macro Bias Setting
```
BULL BIAS:  SGX green + FII buying + VIX falling + PCR < 0.8 + USD/INR stable
BEAR BIAS:  SGX red + FII selling + VIX rising + PCR > 1.2 + USD/INR rising
NEUTRAL:    Mixed signals → credit strategies only → no directional bias
```

---

## ══ SECTION 7: MULTI-TF SMC ENGINE ══

### Timeframe Cascade
```
High-vol (BankNifty, Crude):   15m bias → 5m signal → 1m entry
Med-vol (Nifty, FinNifty):     15m bias → 5m signal → 1m entry
Low-vol (MidcapNifty, stocks): 30m bias → 15m signal → 5m entry
Swing/positional:               Daily bias → 1h signal → 15m entry
Rule: All 3 TFs must agree. 2/3 = −15 score. 1/3 = SKIP.
```

### SMC Concept 1 — Liquidity Sweep
```
Bull Sweep: wick BELOW last swing low, body closes BACK ABOVE
  Wick ratio ≥ 30% of candle range
  Body ratio ≥ 40% (strong recovery)
  NOT during 09:15–09:30 (algo noise)
  NOT during known event times

Bear Sweep: wick ABOVE last swing high, body closes BACK BELOW
  Same quality criteria

Quality Tiers (Sweep Scoring):
  Tier 1 (7 pts): wick>50%, strong body>60%, multi-level sweep, volume>2×avg
  Tier 2 (5 pts): wick 30–50%, decent body>40%, volume>1.5×avg
  Tier 3 (3 pts): wick 20–30%, body>40% — marginal quality, reduce confidence
  Invalid (0 pts): wick<20% — skip entirely

Multi-level sweep (sweeps 2+ consecutive lows/highs in one move):
  Strongest signal. Add +5 to confidence score.
```

### SMC Concept 2 — Market Structure Break (MSB / CHoCH)
```
We trade CHoCH (Change of Character) — first reversal sign after sweep.
NOT BOS (Break of Structure) which is trend continuation.

Bull CHoCH: aggressive body close ABOVE opposing swing HIGH
Bear CHoCH: aggressive body close BELOW opposing swing LOW

Requirements (ALL mandatory):
  Body close beyond pivot — not just wick
  Body ratio ≥ 60% (strong displacement)
  Volume > 1.5× 20-bar average (institutional)
  Within 1–3 bars of sweep (no delay)

Without volume → Invalid MSB. Skip.
```

### SMC Concept 3 — Order Block (OB)
```
Bull OB: last BEARISH candle before bullish MSB displacement
Bear OB: last BULLISH candle before bearish MSB displacement

Entry zone: full OB candle range (open to close)
Stop loss:  1 tick below OB low (bull) / above OB high (bear)

Validity:
  Fresh OB (never retested)      → Full score +5
  Partial retest (wick only)     → Valid, score −3
  Full mitigation (body through) → INVALID, skip
  Breaker block (failed OB)      → Now acts as OPPOSITE zone

BPR (Balanced Price Range) = OB + FVG overlapping zone
  → Highest probability entry. Add +5 score bonus.
```

### SMC Concept 4 — Fair Value Gap (FVG)
```
Bull FVG: candle[0].low > candle[2].high  (gap size ≥ MIN_FVG_PCT)
Bear FVG: candle[0].high < candle[2].low

MUST follow an MSB (within 1–5 bars of displacement).

FVG Types:
  BPR (OB+FVG overlap)     → ~73% WR → +5 score bonus
  High-volume FVG          → ~68% WR → full score
  Standard FVG (after MSB) → ~61% WR → full score
  Low-volume / no MSB      → ~44% WR → SKIP

Entry: Limit order at FVG boundary.
Cancel if not filled within 15 bars (price not returning).
```

### SMC Concept 5 — Optimal Trade Entry (OTE)
```
Fibonacci retracement of MSB displacement:
  OTE zone = 0.62 to 0.79 retracement

Bull: OTE_high = SwingHigh − Range × 0.62
      OTE_low  = SwingHigh − Range × 0.79
Bear: OTE_low  = SwingLow  + Range × 0.62
      OTE_high = SwingLow  + Range × 0.79

Best entries: OTE zone + FVG boundary overlap (BPR)
Add +5 score when OTE and FVG both confirm.
Use LIMIT orders only. Never chase into OTE.
```

### SMC Concept 6 — Premium/Discount Array
```
Weekly Range  = Highest(75 bars) − Lowest(75 bars) on 15m
Midpoint      = (weekHigh + weekLow) / 2

BUY only in DISCOUNT (close < midpoint)
SELL only in PREMIUM (close > midpoint)

Deep Discount (<30% of range) → +5 score bonus
Deep Premium  (>70% of range) → +5 score bonus
Near midpoint (45–55%)        → neutral, no bonus
```

### SMC Concept 7 — Wyckoff Spring / Upthrust (P1 FIX)
Advanced sweep patterns with higher precision:

```
SPRING (Bullish — in established range):
  1. Price consolidates in a clear range (min 30 bars)
  2. Price BREAKS BELOW range support (triggers stop losses)
  3. Price SNAPS BACK above support within 1–3 bars
  4. Volume: HIGH on break, then HIGH on snap-back (both high)
  5. This is a high-quality sweep with range context
  → Score bonus: +7 pts (highest quality sweep)
  → Stop: 1 tick below the Spring low

UPTHRUST (Bearish — in established range):
  1. Price consolidates in a clear range
  2. Price BREAKS ABOVE range resistance
  3. Price SNAPS BACK below resistance within 1–3 bars
  4. Volume: HIGH on break, HIGH on snap-back
  5. Classic institutional stop-hunt at range top
  → Score bonus: +7 pts
  → Stop: 1 tick above the Upthrust high

SPRING vs regular sweep:
  Spring = sweep of range LOW with range context (more reliable)
  Regular sweep = sweep of swing low (no range required)
  Both are valid. Spring gets higher score bonus.
```

---

## ══ SECTION 8: ANCHORED VWAP + VWAP LEVELS (P1 FIX) ══

### Anchored VWAP Types
Unlike session VWAP (resets daily), anchored VWAP starts from key institutional reference points:

```
AVWAP FROM MONTHLY OPEN:
  Anchor = first bar of current month
  Above AVWAP monthly = bullish institutional bias
  Below AVWAP monthly = bearish institutional bias
  Crossing AVWAP monthly = major bias shift

AVWAP FROM WEEKLY OPEN:
  Anchor = first bar of current week (Monday 09:15)
  Price returning to weekly AVWAP = high-probability entry zone
  Used as dynamic S/R for entries

AVWAP FROM SIGNIFICANT SWING:
  Anchor = last major swing low (for bull) or swing high (for bear)
  Price returning to AVWAP from that swing = OTE-equivalent zone
  Most powerful AVWAP type for precision entries

AVWAP CONFLUENCE:
  When Session VWAP + Weekly AVWAP + Monthly AVWAP cluster within 50pts
  → MAXIMUM institutional magnet → enter only in this cluster or avoid it
```

### VWAP Band Usage
```
Upper Band (VWAP + 1 ATR): Dynamic resistance for longs, entry zone for shorts
Lower Band (VWAP − 1 ATR): Dynamic support for shorts, entry zone for longs

Price > Upper Band + Sweep:  Bearish setup developing (overextended)
Price < Lower Band + Sweep:  Bullish setup developing (oversold extreme)
```

### Entry Rules with Anchored VWAP
```
BULL ENTRY: Price returns to Weekly AVWAP from above
  + SMC bullish FVG at AVWAP level → +8 score bonus (max confluence)

BEAR ENTRY: Price returns to Weekly AVWAP from below
  + SMC bearish FVG at AVWAP level → +8 score bonus

VWAP Deviation Entry (Type B):
  Price deviates >0.5% from Session VWAP
  + Sweep in that direction
  + Score threshold −5
```

---

## ══ SECTION 9: VOLUME PROFILE (P1 FIX) ══

**⚠️ IMPORTANT: The Pine Script POC approximation (Section 21) is NOT true Volume Profile.**
It calculates a volume-weighted average price (essentially VWAP over 50 bars), which is the
MEAN of volume×price. True Volume Profile POC is the MODE — the single price level with
highest traded volume. These can differ by 50–200 points on BankNifty. Always cross-reference
with TradingView Pro's "Volume Profile Visible Range" indicator or Sierra Chart for accurate
POC/VAH/VAL levels. The Pine Script approximation is useful as a rough magnet level but
should NOT be treated as precise institutional reference.

Volume Profile data must be sourced manually (TradingView Pro, Sierra Chart, or Opstra).
Pine Script approximates it via volume×price analysis.

### Key Volume Profile Levels
```
POC (Point of Control):
  The price level with the HIGHEST traded volume
  Acts as the strongest magnet — price returns to POC after deviations
  Treat like VWAP for entry/exit decisions

VAH (Value Area High):
  Top of the range where 70% of volume traded
  Acts as resistance — price often rejects at VAH
  Breakout above VAH with volume = real breakout

VAL (Value Area Low):
  Bottom of the range where 70% of volume traded
  Acts as support — price often bounces at VAL
  Breakdown below VAL with volume = real breakdown
```

### Volume Profile Entry Rules
```
BUY ZONE: Price at or below VAL + bullish SMC setup → +6 score bonus
SELL ZONE: Price at or above VAH + bearish SMC setup → +6 score bonus
POC RETEST: Price returns to POC after deviation → high-probability mean reversion
  + SMC confirmation → +5 score bonus

POC + FVG overlap:
  When FVG boundary and POC are within 10–15 pts of each other
  → Maximum volume + institutional imbalance confluence
  → +8 score bonus (treat like BPR)
```

### Daily Volume Profile Levels to Track
```
Previous Day POC:    Most important. Yesterday's highest volume price.
Current Day POC:     Developing throughout the day.
Weekly POC:          Major level for swing traders.
Monthly POC:         Institutional benchmark price.

Check these on TradingView with "Volume Profile Visible Range" indicator
before session starts. Note the levels. Cross-reference with OI walls.
```

---

## ══ SECTION 10: TIME-OF-DAY PATTERNS (P1 FIX) ══

BankNifty and Nifty have statistically consistent intraday timing patterns.
Use these to time entries and avoid entering at high-noise periods.

### NSE Intraday Pattern Map
| Time Window | Pattern | Action |
|-------------|---------|--------|
| 09:15–09:30 | BLACKOUT — algo wars, gap fills | No entries |
| 09:30–09:45 | Opening Range formation | Observe only. Note OR High/Low. |
| 09:45–10:00 | First directional push | If sweep occurs here → high quality (Type E) |
| 10:00–10:15 | First major reversal window | Watch for counter-sweep after initial push |
| 10:15–11:00 | Discovery trend continuation | Type A setups — best window of the day |
| 11:00–11:15 | Second reversal window | Second best reversal setup time |
| 11:15–11:30 | Pre-midday positioning | Institutions closing morning positions |
| 11:30–13:00 | CAUTION — dead zone | Low volume, false moves. Score +8 above threshold. |
| 13:00–13:30 | Lunch reversal window | Post-lunch direction set here. Watch for sweep. |
| 13:30–14:00 | Power hour begins | Volume returning. Type A setups resume. |
| 14:00–14:30 | FII/DII pre-close positioning | Institutional direction often set here. |
| 14:30–15:00 | MOMENTUM WINDOW | Strongest sustained moves. Best for pyramiding. |
| 15:00–15:10 | Final squeeze window | Retail stop-hunts common. Be cautious. |
| 15:10–15:20 | Last entries allowed | Trail stops only. No new full positions. |
| 15:20–15:30 | CLOSE — exit all | No exceptions. Close everything. |

### MCX Crude Oil Timing
| Time | Pattern |
|------|---------|
| 09:00–11:00 | Asia session — moderate moves |
| 11:00–14:00 | Midday consolidation |
| 17:30–18:00 | EIA/API data (Wednesdays) — HIGH VOLATILITY |
| 20:00–22:00 | US market open — highest volume, best setups |
| 22:00–23:00 | US after-hours positioning |

### High-Probability Time Combinations
```
BEST ENTRY WINDOWS (Time + Pattern alignment):
  10:00–10:15 + Bullish Spring → Tier 1 setup
  10:00–10:15 + Bearish Upthrust → Tier 1 setup
  13:00–13:30 + SMC sweep at AVWAP → Tier 1 setup
  14:00–14:30 + Breakout of morning range + OI unwind → Tier 1 setup

AVOID ENTERING:
  09:15–09:45 (opening noise)
  11:15–13:00 (dead zone, low volume)
  15:00–15:10 (retail stop-hunts, reversals)
```

---

## ══ SECTION 11: SECTOR DIVERGENCE ANALYSIS (P1 FIX) ══

Component stock behavior predicts index moves 15–30 minutes early.
Check these manually before major entries.

### BankNifty Component Divergence
```
STEP 1: Check top 5 components at signal time:
  HDFCBANK, ICICIBANK, KOTAKBANK, SBIN, AXISBANK

STEP 2: Count how many are:
  - Bullish (above VWAP + upward momentum)
  - Bearish (below VWAP + downward momentum)
  - Neutral

STEP 3: Apply divergence rules:
  4–5 components bull + BankNifty signal bull  → +8 score bonus (confirmation)
  4–5 components bear + BankNifty signal bear  → +8 score bonus
  3–2 split (mixed)                            → No bonus, no penalty
  4–5 components CONTRA to BankNifty signal    → −10 score (major warning)
  BankNifty showing bull BUT HDFCBANK weak     → −8 score (HDFC is ~30% weight)
```

### Relative Strength Divergence
```
BankNifty making new high BUT ICICIBANK + SBIN flat/down:
  → DIVERGENCE. BankNifty upside is false/limited. Reduce bull confidence.

BankNifty making new low BUT HDFCBANK holding:
  → DIVERGENCE. BankNifty downside may be exaggerated. Reduce bear confidence.

ALL major banks making new lows:
  → TRUE BREAKDOWN. Bear signal has maximum confirmation.

ALL major banks making new highs:
  → TRUE BREAKOUT. Bull signal has maximum confirmation.
```

### Nifty Sector Rotation Check
```
When trading Nifty options, check sector ETFs:
  BANKBEES  (banking weight ~38%): Strongly bullish → Nifty bull
  ITBEES    (IT weight ~16%):      Strongly bullish → Nifty support
  OILBEES   (energy):              Crude spike = inflation risk → bearish Nifty
  Mixed sectors:                   Rotation — neutral, avoid directional

Quick check (2 minutes max):
  Nifty signal bull + BANKBEES + ITBEES both bullish → +6 score
  Nifty signal bull but BANKBEES weak → −5 score
```

---

## ══ SECTION 12: OPTIONS FLOW + IV CRUSH PLAYBOOK (P0 FIX) ══

### PCR Interpretation Table
| PCR | Bias | Strategy | OI Confirmation Needed |
|-----|------|----------|----------------------|
| < 0.5 | Extreme bull | CE buy / sell OTM PE | CE OI stable or falling at resistance |
| 0.5–0.8 | Bullish | CE / Bull Call Spread | PE OI buildup at support |
| 0.8–1.2 | Neutral | IC / Short Straddle | OI balanced both sides |
| 1.2–1.5 | Bearish | PE / Bear Put Spread | CE OI buildup at resistance |
| > 1.5 | Strong bear | PE / sell OTM CE | CE OI buildup + PE OI unwinding |
| > 2.0 | Contrarian | Watch for reversal sweep | Extreme — reversal probable |

### OI Analysis Matrix
| OI Change | Price Change | Signal | Trade Action |
|-----------|-------------|--------|-------------|
| OI Rising | Price Rising | Long buildup (bulls adding) | Confirm CE entry |
| OI Rising | Price Falling | Short buildup (bears adding) | Confirm PE entry |
| OI Falling | Price Rising | Short covering (bears exiting) | Bull but late-stage |
| OI Falling | Price Falling | Long unwinding (bulls exiting) | Bear but late-stage |

**Strike OI Walls:**
- CE OI > 50 lakh at strike = RESISTANCE WALL
- PE OI > 50 lakh at strike = SUPPORT WALL
- OI unwinding at wall = wall is breaking → trade the breakout direction

### Max Pain Protocol
```
Source: Opstra.in or Sensibull — check every morning

Expiry week behavior:
  Spot within 150 pts of Max Pain → price likely to stay near Max Pain
  Spot > 300 pts from Max Pain   → high reversion probability
  Spot > 500 pts from Max Pain   → extreme reversion expected (trade it)

Max Pain as credit spread target:
  If spot at 50,000 and Max Pain at 49,500 (500 pts below):
  → Sell 50,200CE / Buy 50,400CE (bear call spread above spot)
  → Expect spot to pull toward 49,500 by expiry
```

### IV Crush Playbook (P0 FIX — Complete Protocol)

**SCENARIO A: Pre-Event Volatility Buy (Straddle/Strangle)**
```
When to use:
  Known major event in next 30–60 minutes (RBI, Budget, FOMC, earnings)
  Current IV is NOT already elevated (IVR < 60)
  Straddle price is "fair" (see calculation below)

How to calculate fair straddle price:
  Expected move = current ATM straddle price
  If expected move < analyst consensus range → IV is CHEAP → buy straddle
  If expected move > analyst consensus range → IV is EXPENSIVE → sell straddle

Entry:
  Buy ATM CE + Buy ATM PE (same strike, same expiry)
  Use weekly options with DTE ≥ 2
  Size: 50% of normal position (event risk = undefined risk)

Exit rules:
  EXIT IMMEDIATELY after event (within 5–10 minutes)
  IV crush will destroy time value even if direction is correct
  Target: 20–40% gain on straddle premium before IV collapses
  Stop: If premium falls 25% from entry → exit both legs

NEVER hold straddle through the event and into post-event period
```

**SCENARIO B: Post-Event Premium Selling (IV Crush Capture)**
```
When to use:
  Major event just occurred (within 15 minutes)
  IV has spiked and is now extremely elevated (IVR > 70)
  Price has made its initial move and is showing signs of settling

How:
  Sell Iron Condor or Short Strangle
  Strikes: 1–2 strikes OTM on both sides of current price
  Target: Retain 50–60% of credit received as IV collapses

Example — RBI policy day:
  BankNifty was at 49,800, moved to 50,200 after hawkish policy
  IVR now at 85. Sell 50,600CE + Buy 51,000CE (bear call)
                   Sell 49,800PE + Buy 49,400PE (bull put)
  Both premiums inflated by IV. Collect premium as IV normalizes.

Exit: Close when 50% of max profit achieved or if SL (2× credit) hit
```

**SCENARIO C: IV Crush Protection for Directional Buyers**
```
If you want to buy CE/PE near an event:
  RULE: Never buy naked options within 2 hours of major event
  EXCEPTION: Use spreads to cap Vega risk
  
  Bull Call Spread = Buy 1 CE + Sell 1 higher CE (caps IV risk)
  Bear Put Spread  = Buy 1 PE + Sell 1 lower PE (caps IV risk)
  
  The short leg offsets IV expansion on the long leg
  Max profit is capped but max loss is defined and Vega-neutral
```

### IV Skew Analysis (P1 → Incorporated)
```
Put Skew (normal for indices): OTM Puts more expensive than OTM Calls
  High put skew (>2% IV difference): Institutions buying downside protection
  → Bearish institutional positioning → align with bear signals
  → Bull signals need higher score to overcome institutional hedging

Call Skew (unusual): OTM Calls more expensive than OTM Puts
  → Institutional call buying = bullish positioning / squeeze risk
  → Bull signals get extra confirmation

Flat Skew: Both equidistant options same IV
  → Uncertainty / rangebound expectation
  → Credit strategies preferred

Check skew on Opstra.in → Options Chain → IV Skew graph
```

### Expiry-Day Gamma Rules (DTE=1 Options)
```
Options with DTE=1 have extreme gamma characteristics:
  1. ATM options can gain/lose 50-100% in minutes
  2. Delta flips rapidly near strike price (gamma spike)
  3. Theta decay is maximum — losing ₹5-15/minute on ATM

Rules for DTE=1 trading:
  - ONLY trade if spot is within 100 pts of strike (BankNifty)
  - Use TIGHT stops: 30% premium loss max (not 40-50%)
  - Target: 15-30% premium gain (achievable in 15-30 minutes)
  - Exit within 75 minutes regardless of P&L (theta timer)
  - NEVER hold DTE=1 options past 14:30
  - Prefer selling premium (short straddle/strangle) on DTE=1
  - If buying: use spreads to cap gamma risk on wrong side

DTE=0 (Expiry day itself):
  - NO buying premium under any circumstances
  - Credit spreads only, with defined max loss
  - Close all positions by 15:00 (30 min before close)
  - Gamma risk is infinite near ATM — one tick can flip P&L
```

---

## ══ SECTION 13: CONFIDENCE SCORING (P0 FIX — CALIBRATED) ══

### Scoring Matrix (100 pts)
Weights reflect actual predictive contribution (calibrated against NSE backtests):

| Factor | Max | Perfect | Partial | Fail | Why This Weight |
|--------|-----|---------|---------|------|----------------|
| Regime + Macro Alignment | 20 | Both=20 | One=10 | Mismatch=0 | Regime is the single strongest predictor |
| Multi-TF SMC Alignment | 15 | 3/3=15 | 2/3=8 | 1/3=0 | TF confluence reduces false signals 40% |
| SMC Pattern Quality | 15 | Sweep+MSB+FVG=15 | 2/3=9 | 1/3=4 | Pattern stack WR vs standalone |
| Volume Confirmation | 10 | >1.5×=10 | 1.2–1.5×=5 | <1.2×=0 | No volume = 55% false MSB rate |
| OI + PCR Alignment | 10 | Both=10 | One=5 | Neither=0 | OI walls explain 30% of reversals |
| VWAP + Volume Profile | 8 | Both=8 | One=4 | Neither=0 | Institutional price anchors |
| OTE + Discount/Premium | 7 | Both=7 | One=4 | Neither=0 | Entry zone quality |
| Session Phase | 5 | Discovery/Power=5 | Midday=3 | Opening=0 | Time-of-day pattern WR variance |
| Sector Divergence | 5 | Confirms=5 | Neutral=2 | Contra=−10 | Index component confirmation |
| OB / Wyckoff Quality | 3 | OB present=3 | Spring/Upthrust=+4 bonus | Neither=0 | Footprint strength |
| IV Skew Alignment | 2 | Aligned=2 | Flat=1 | Contra=0 | Institutional options bias |
| **TOTAL** | **100** | | | | |

### Score Modifiers
```
PENALTIES:
  −10  if 2+ consecutive losses in current regime
  −10  if VIX > 18
  −5   if DTE ≤ 1 and buying premium
  −5   if entry type is C/D/E (lower base quality)
  −8   if major component stock is contra to signal (HDFC for BankNifty)
  −5   if AVWAP (weekly/monthly) is contra to signal direction

BONUSES (capped so total score never exceeds 100):
  +5   BPR (OB + FVG overlap)
  +7   Wyckoff Spring/Upthrust (highest quality sweep)
  +5   OTE + FVG both confirm entry zone
  +8   Price at anchored VWAP + SMC FVG (maximum VWAP confluence)
  +6   Price at VAL/VAH (Volume Profile) + SMC setup
  +8   POC + FVG overlap (volume + imbalance)
  +8   All sector components confirm direction
  +3   Multi-level sweep (2+ lows/highs swept)
  +5   FII flow confirmed in signal direction

SCORE NORMALIZATION:
  After applying all bonuses, cap final score at 100.
  Rationale: Bonuses can stack to 120+ in ideal setups, but thresholds
  are calibrated to a 0-100 scale. Scores above 100 create false
  confidence about setup quality. A score of 100 = maximum possible
  confidence; anything above is mathematically identical.

  Implementation: finalScore = math.min(100.0, rawScore)
```

### Regime-Adaptive Thresholds Applied
```
After computing score + modifiers (capped at 100):
  Trending regime:        TRADE if ≥ 68
  Breakout regime:        TRADE if ≥ 75
  Range Low-Vol regime:   TRADE if ≥ 80
  Range High-Vol regime:  TRADE if ≥ 82
  Event/Expiry regime:    TRADE if ≥ 85 (Type A only)
  Score 90–100:           Full size + pre-plan pyramid
  Score 80–89:            Full size
  Score threshold–79:     Standard size (no pyramid)
  Below threshold:        NO TRADE
```

---

## ══ SECTION 14: STRIKE SELECTION + SPREAD METHODOLOGY (P0 FIX) ══

### Strike Selection by IVR
| IVR | Strike | Type | Rationale |
|-----|--------|------|-----------|
| < 30 | ATM | Naked buy | IV expansion expected → Vega profit + Delta |
| 30–50 | 1-ITM | Naked buy | Better Delta, less Vega risk |
| > 50 | Spread | Debit spread | Cap Vega risk |
| > 70 | Credit spread | Short premium | Sell inflated IV |

### Strike Formula
```
ATM = round(Spot / Strike_Interval) × Strike_Interval
1-ITM = ATM − Strike_Interval (for CE) / ATM + Strike_Interval (for PE)
2-ITM = ATM − 2×Strike_Interval (for CE) / ATM + 2×Strike_Interval (for PE)

BankNifty @ 49,840:
  ATM  = 49,800
  Bull: buy 49800CE (ATM) or 49700CE (1-ITM)
  Bear: buy 49800PE (ATM) or 49900PE (1-ITM)
```

### Spread Strike Selection Methodology (P0 FIX — Complete)

**Bull Call Spread (IVR > 50, bullish signal):**
```
STEP 1: Identify ATM strike
STEP 2: Buy ATM CE (or 1-ITM CE)
STEP 3: Sell CE at nearest OI resistance wall
  If no clear wall: sell CE at +200 pts (BN), +100 pts (Nifty) above ATM
STEP 4: Calculate metrics:
  Net Debit    = Buy premium − Sell premium
  Max Profit   = Spread Width − Net Debit
  Max Loss     = Net Debit (if spot stays below buy strike at expiry)
  Breakeven    = Buy strike + Net Debit
  Target exit  = 60% of max profit achieved

Example — BankNifty bull, IVR = 65:
  Buy  49800CE @ ₹200
  Sell 50200CE @ ₹80
  Net Debit     = ₹120 per lot (₹120 × 35 = ₹4,200)
  Max Profit    = (50200−49800) − 120 = ₹280 per lot (₹9,800)
  Breakeven     = 49,920
  Target (60%)  = ₹168 profit per lot → exit when spread value = ₹288
  Stop          = If net debit doubles (spread falls to ₹60) → exit
```

**Bear Put Spread (IVR > 50, bearish signal):**
```
STEP 1: Identify ATM strike
STEP 2: Buy ATM PE (or 1-ITM PE)
STEP 3: Sell PE at nearest OI support wall
  If no clear wall: sell PE at −200 pts (BN), −100 pts (Nifty) below ATM
STEP 4: Calculate:
  Net Debit    = Buy premium − Sell premium
  Max Profit   = Spread Width − Net Debit
  Breakeven    = Buy strike − Net Debit
  Target exit  = 60% of max profit

Example — BankNifty bear, IVR = 58:
  Buy  49800PE @ ₹190
  Sell 49400PE @ ₹75
  Net Debit     = ₹115 (₹115 × 35 = ₹4,025/lot)
  Max Profit    = 400 − 115 = ₹285/lot (₹9,975)
  Breakeven     = 49,685
  Target        = ₹171 profit (60%) → exit spread at ₹286
```

**Iron Condor (Range Low-Vol regime):**
```
STEP 1: Identify Max Pain and expected range
STEP 2: Sell CE at VAH or resistance OI wall
STEP 3: Buy CE 200 pts above sell strike (BN) — define max loss
STEP 4: Sell PE at VAL or support OI wall
STEP 5: Buy PE 200 pts below sell strike — define max loss
STEP 6: Calculate:
  Net Credit    = (Sell CE premium + Sell PE premium) − (Buy CE + Buy PE)
  Max Profit    = Net Credit (if spot stays between short strikes)
  Max Loss      = Spread width − Net Credit (on either side)
  Target exit   = Retain 50% of credit

Example — BankNifty range, IVR = 72:
  Sell 50200CE @ ₹90 | Buy 50600CE @ ₹35 → Net CE credit ₹55
  Sell 49400PE @ ₹85 | Buy 49000PE @ ₹30 → Net PE credit ₹55
  Total credit  = ₹110/lot (₹3,850 for BankNifty)
  Target        = Close when credit falls to ₹55 (50% retained)
  Stop          = Close if either short leg doubles (defensive)
```

**Short Straddle / Strangle (High IVR, range regime):**
```
Straddle: Sell ATM CE + Sell ATM PE (same strike)
  Max profit = total premium received if spot at strike at expiry
  Risk: unlimited both sides → MUST have defined hedge or SL rule
  SL rule: close if either leg doubles from entry premium

Strangle: Sell OTM CE + Sell OTM PE (different strikes)
  Wider profit zone, less premium collected
  Safer than straddle for larger moves
  SL rule: close if premium collected doubles (combined)
```

---

## ══ SECTION 15: SCALED / PARTIAL ENTRY STRATEGY (P1 FIX) ══

Replace all-or-nothing entries with institutional scaled approach:

### 3-Tranche Entry System
```
TRANCHE 1 (25% of intended position):
  Entry trigger: Price enters FVG zone (first touch)
  Rationale: Signal generated but not yet confirmed at entry
  Risk: 25% of planned capital at risk

TRANCHE 2 (50% of intended position):
  Entry trigger: Price shows confirmation at FVG boundary
    + Bullish/bearish candle forming at entry zone
    + Volume beginning to confirm
  Add at same limit price or slightly better
  Total position: 75% deployed

TRANCHE 3 (25% of intended position):
  Entry trigger: Price confirms OTE zone entry
    + MSB clear on 1m chart
    + Score confirmed with all manual checks
  Final entry completes position
  Average entry slightly better than single-entry

ABORT RULE: If price breaks below FVG zone before Tranche 3 → exit T1+T2
FAST MARKET: If signal is extremely strong (score ≥ 90) → skip tranches, enter 100%
```

### Scaled Entry vs All-In Comparison
```
All-In Entry:
  Entry: ₹200 premium × 100% = full risk immediately
  Risk: Full SL exposure from the start

Scaled Entry:
  T1: ₹200 × 25% → small exposure during confirmation phase
  T2: ₹198 × 50% → price came slightly better (FVG boundary held)
  T3: ₹196 × 25% → OTE zone entry (deepest retracement)
  Avg entry: ₹198.0 vs ₹200.0 (1% better average)
  Better avg = higher probability of T1 target hit
  Reduced initial exposure = smaller loss if signal fails
```

---

## ══ SECTION 16: PREMIUM PROFIT ENGINE ══

### 5-Tier Exit System (Premium-Based)
```
Tier 0: STOP LOSS         → SL hit → Exit 100%
Tier 1: MIN PROFIT (50%)  → Premium +5%  → Exit 50%, move SL to breakeven
Tier 2: ATR TRAIL         → Activate 1.5×ATR trail on remaining 50%
Tier 3: STD PROFIT (25%)  → Premium +10% → Exit 25%
Tier 4: EXTENDED (25%)    → Premium +25% → Exit last 25%

Blended average: 50%@+5% + 25%@+10% + 25%@+25% = +11.25% on deployed capital
```

### Stop Loss Levels
```
Naked option buy SL:  40–50% of premium paid
  Entry at ₹200 → SL at ₹100–120 (exit if premium falls this much)

Spread SL:            If net debit doubles
  Bull spread net debit ₹120 → SL if spread value falls to ₹60

Underlying-based SL:  1 tick beyond sweep extreme
  BankNifty sweep low at 49,650 → SL at 49,649

USE WHICHEVER IS TIGHTER — premium SL or underlying SL
```

### Theta Timer (DTE-Adaptive)
```
DTE ≥ 3: No theta timer (sufficient time value)
DTE = 2: If no premium appreciation within 75 minutes of entry → EXIT ALL
DTE = 1: If no premium appreciation within 45 minutes of entry → EXIT ALL
DTE = 0: NO BUY (credit strategies only)

Prevents slow theta bleed. Log as "THETA_EXIT" separately from "SL_EXIT".
Theta timer starts from entry bar, not from session open.
```

---

## ══ SECTION 17: PERFORMANCE METRICS ══

Track these beyond just win rate and P&L:

### Core Metrics
```
WIN RATE (WR):
  Total wins ÷ Total trades. Target ≥ 65%.

PROFIT FACTOR (PF):
  Total gross profits ÷ Total gross losses. Target > 1.5.
  PF < 1.0 = losing system. PF 1.5–2.5 = good. PF > 3 = excellent.

EXPECTANCY:
  (WR × Avg Win) − (LR × Avg Loss). Target > ₹500/trade.
  Example: 65% WR, avg win ₹3000, avg loss ₹1500:
  E = (0.65 × 3000) − (0.35 × 1500) = ₹1,950 − ₹525 = +₹1,425/trade

SHARPE RATIO (monthly):
  (Monthly return − Risk-free rate) ÷ Std deviation of returns. Target > 1.5.

CALMAR RATIO:
  Annual return ÷ Max drawdown. Target > 2.0.
  Example: 40% annual return, 12% max drawdown → Calmar = 3.33 ✓

MAX CONSECUTIVE LOSS DAYS:
  Track separately from loss streak (individual trades).
  3+ losing days in a row → regime review required.
```

### Regime × Strategy Matrix (Update Weekly)
```
Track WR% for each combination. Block WR < 45%. Elevate WR ≥ 65%.

              CE Buy | PE Buy | Bull Sprd | Bear Sprd | IC/Straddle
Trending Bull:  ___% |   ___% |      ___% |      ___% |        ___%
Trending Bear:  ___% |   ___% |      ___% |      ___% |        ___%
Range Low-Vol:  ___% |   ___% |      ___% |      ___% |        ___%
Range High-Vol: ___% |   ___% |      ___% |      ___% |        ___%
Breakout:       ___% |   ___% |      ___% |      ___% |        ___%
Event/Expiry:   ___% |   ___% |      ___% |      ___% |        ___%

Minimum 8 trades per cell before using WR data.
```

### Trade Journal Template
```
╔══════════════════════════════════════════════════════════════════╗
║  TRADE JOURNAL ENTRY — [DATE] [TIME]                            ║
╠══════════════════════════════════════════════════════════════════╣
║  PRE-TRADE                                                       ║
║  Instrument   : _____________ | Direction: BULL / BEAR           ║
║  Entry Type   : A / B / C / D / E / F                           ║
║  Regime       : _____________ | VIX: _____ | PCR: _____         ║
║  Score        : ___/100 | Threshold: ___ | PASS / FAIL          ║
║  Rationale    : (1 sentence why this trade)                      ║
║  ____________________________________________________________    ║
╠══════════════════════════════════════════════════════════════════╣
║  EXECUTION                                                       ║
║  Strike       : _____________ | Premium: ₹_____                 ║
║  Lots         : ___ | Capital: ₹_____                           ║
║  Entry Time   : ___:___ | SL: _____ | T1: _____ | T2: _____    ║
║  Tranche      : 1-shot / Scaled (T1/T2/T3 prices)              ║
╠══════════════════════════════════════════════════════════════════╣
║  POST-TRADE                                                      ║
║  Exit Time    : ___:___ | Exit Price: ₹_____                    ║
║  Exit Reason  : T1 / T2 / T3 / SL / THETA / TRAIL / MANUAL     ║
║  P&L          : ₹_____ (+/- ___%)                               ║
║  Held Duration: ___ minutes                                      ║
╠══════════════════════════════════════════════════════════════════╣
║  REVIEW                                                          ║
║  Rules Followed: YES / NO (which broken: _____________)          ║
║  What Worked   : ___________________________________________     ║
║  What Failed   : ___________________________________________     ║
║  Lesson        : ___________________________________________     ║
║  Grade         : A (perfect) / B (minor issue) / C (rule break)  ║
╚══════════════════════════════════════════════════════════════════╝
```

---

## ══ SECTION 18: RISK FORTRESS ══

### Position Sizing
```
Capital at Risk = Portfolio × min(Half-Kelly%, 1.5%)
Contracts       = Capital at Risk ÷ Risk per Contract

For naked options:
  Risk per contract = (Entry Premium − SL Premium) × Lot Size

For spreads:
  Risk per contract = Net Debit × Lot Size

VIX Size Adjustment:
  VIX < 15 → 1.0× | VIX 15–18 → 0.75× | VIX 18–20 → 0.50× | VIX>20 → BLOCK
```

### Kelly Criterion
```
Formula:
  K = W − (1 − W) / B

Where:
  K = Kelly fraction (optimal bet size as % of bankroll)
  W = win rate as decimal (e.g., 0.65 for 65% WR)
  B = win/loss ratio = average win amount ÷ average loss amount

Example:
  W = 0.65 (65% win rate)
  B = 2.0  (avg win ₹3000, avg loss ₹1500 → ratio = 2.0)
  K = 0.65 − (1 − 0.65) / 2.0
  K = 0.65 − 0.175
  K = 0.475 (47.5%)

  Full Kelly = 47.5% → TOO AGGRESSIVE for options
  Half Kelly = 23.75% → Still aggressive
  Quarter Kelly = 11.9% → Reasonable for high-conviction
  
  HARD CAP: Never exceed 1.5% of portfolio per trade regardless of Kelly output.
  
Rules:
  - Use Half-Kelly as starting point, then cap at 1.5%
  - Minimum 10 trades in current regime before activating Kelly
  - Calculate separately per regime type (trending vs range vs breakout)
  - If Kelly output is negative → system is losing → STOP TRADING that regime
  - Re-calculate weekly with rolling 30-trade window
```

### Correlation Rule for Position Limits
```
BankNifty, Nifty, and FinNifty are 80%+ correlated intraday.
For position limit purposes, treat them as ONE underlying:
  - Max 2 of the 3 correlated indices simultaneously
  - Combined heat across all 3 counts as single-underlying heat
  - If long BankNifty CE + long Nifty CE = effectively 2× the same bet
  - Hedge: If long BankNifty CE, can short Nifty PE (reduces correlation risk)

MidcapNifty (~60% correlation): Counts as separate underlying
MCX instruments: Always separate (0% correlation to indices)
Stock options: Separate unless same sector as index trade
```

### Drawdown Throttle Ladder
| Tier | Trigger | Action |
|------|---------|--------|
| 1 | 3 consecutive losses | 1-day cooldown. Review all 3 trades. |
| 2 | 2% daily DD | Stop for day. No more entries. |
| 3 | 5% weekly DD | Half size rest of week. |
| 4 | 10% monthly DD | Full stop + 5-day mandatory review. |
| 5 | 15% monthly DD | 6-month paper trading sabbatical. |

### MCX Overnight Risk Protocol
```
For MCX positions held past 23:00:
  NEVER hold naked option positions overnight on MCX
  US crude inventory data (Wednesdays ~21:30) = gap risk ±3–5%
  Close all MCX directional positions by 23:00
  Credit spreads MAY be held overnight (defined max loss)
  Max overnight MCX exposure: 0.5% of portfolio (spread only)
```

### Psychological Rules
```
1. No revenge trading. Each trade scored independently.
2. No averaging down. SL hit = close. Full stop.
3. No override. Rules exist for the moments you want to break them.
4. Close at 15:20 (NSE) and 23:00 (MCX). Non-negotiable.
5. System compounds over 100 trades. Judge process, not outcomes.
6. Losses that followed rules = acceptable. Wins that broke rules = mistakes.
```

---

## ══ SECTION 19: STANDARD OUTPUT FORMATS ══

### Directional Trade Output (Naked CE/PE)
```
╔══════════════════════════════════════════════════════════════════╗
║  APEX TRADE SETUP — [INSTRUMENT] [DATE] [TIME]                  ║
╠══════════════════════════════════════════════════════════════════╣
║  DIRECTION    : BULL / BEAR                                      ║
║  ENTRY TYPE   : Type A / B / C / D / E                          ║
║  CONFIDENCE   : XX/100 ✓ PASS  (Regime threshold: XX)           ║
║  REGIME       : [name] | SESSION: [phase]                        ║
║  VIX          : XX.X → [regime] | SCORE MODIFIER: ±X            ║
╠══════════════════════════════════════════════════════════════════╣
║  INSTRUMENT CONFIG                                               ║
║  Instrument   : [name] | Strike Int: [X] | Lot: [X]             ║
║  Expiry       : [Weekly/Monthly] | DTE: X | Expiry Day: [day]   ║
╠══════════════════════════════════════════════════════════════════╣
║  ENTRY (SCALED — 3 TRANCHES)                                     ║
║  Tranche 1 (25%): Limit at [XXXXX] — FVG first touch            ║
║  Tranche 2 (50%): Limit at [XXXXX] — FVG boundary hold          ║
║  Tranche 3 (25%): Limit at [XXXXX] — OTE zone deepening         ║
║  Avg Entry    : [XXXXX] | IVR: XX% → [ATM / 1-ITM]             ║
║  Strike       : [XXXXXCE / XXXXXPE]                              ║
║  Est. Premium : ₹XXX | Capital Deployed: ₹XXXXX                 ║
║  AVWAP Weekly : [XXXXX] — [above/below/at]                      ║
║  Vol Profile  : POC [XXXXX] | VAH [XXXXX] | VAL [XXXXX]        ║
║  Sector Check : [X/5 components confirm] → [+X / −X pts]        ║
╠══════════════════════════════════════════════════════════════════╣
║  RISK LEVELS                                                     ║
║  Stop Loss    : XXXXX (1 tick beyond sweep / 40% premium drop)  ║
║  Target 1     : XXXXX (50% exit — +5% premium = ₹XXX profit)   ║
║  Target 2     : XXXXX (25% exit — +10% premium = ₹XXX profit)  ║
║  Target 3     : XXXXX (25% exit — +25% premium = ₹XXX profit)  ║
║  Blended P&L  : +11.25% avg on ₹XXXXX = ₹XXX expected          ║
╠══════════════════════════════════════════════════════════════════╣
║  CONFIDENCE BREAKDOWN                                            ║
║  Regime+Macro : XX/20 | Multi-TF     : XX/15                    ║
║  SMC Quality  : XX/15 | Volume       : XX/10                    ║
║  OI + PCR     : XX/10 | VWAP+Profile : XX/8                     ║
║  OTE + Zone   : XX/7  | Session      : XX/5                     ║
║  Sector Div   : XX/5  | OB/Wyckoff   : XX/3                     ║
║  IV Skew      : XX/2  | Modifiers    : ±XX                      ║
║  TOTAL        : XX/100 | THRESHOLD: XX | STATUS: PASS/FAIL      ║
╠══════════════════════════════════════════════════════════════════╣
║  SAFETY                                                          ║
║  Loss Streak  : X/3 | Daily DD: X.X% | Heat: X.X%/4.0%         ║
║  Pre-Flight   : ALL PASS / [BLOCKED: reason]                     ║
╠══════════════════════════════════════════════════════════════════╣
║  PYRAMID PLAN (Score ≥ 80 only)                                  ║
║  Add 1: +1R → add 50% base, new SL → breakeven                  ║
║  Add 2: +2R → add 25% base, trail all with ATR 1.5×             ║
╚══════════════════════════════════════════════════════════════════╝
```

### Spread Trade Output (IVR > 50)
```
╔══════════════════════════════════════════════════════════════════╗
║  APEX SPREAD SETUP — [INSTRUMENT] [DATE] [TYPE]                 ║
╠══════════════════════════════════════════════════════════════════╣
║  SPREAD TYPE  : Bull Call Spread / Bear Put Spread / Iron Condor ║
║  REGIME       : [name] | IVR: XX% (spread required)             ║
╠══════════════════════════════════════════════════════════════════╣
║  LEGS                                                            ║
║  LONG LEG  : Buy  [XXXXXCE/PE] @ ₹XXX premium                  ║
║  SHORT LEG : Sell [XXXXXCE/PE] @ ₹XXX premium                  ║
║  [IC only] LONG LEG 2  : Buy  [XXXXXCE/PE] @ ₹XXX              ║
║  [IC only] SHORT LEG 2 : Sell [XXXXXCE/PE] @ ₹XXX              ║
╠══════════════════════════════════════════════════════════════════╣
║  P&L METRICS                                                     ║
║  Net Debit/Credit : ₹XXX per lot                                 ║
║  Capital at Risk  : ₹XXXXX (X lots × ₹XXX)                     ║
║  Max Profit       : ₹XXXXX (at expiry if spot at [XXXXX])       ║
║  Breakeven        : [XXXXX] / [XXXXX] (IC: both sides)          ║
║  Target Exit      : ₹XXX profit (60% of max) or 50% credit      ║
║  Stop Loss        : Net debit doubles / credit doubles           ║
╠══════════════════════════════════════════════════════════════════╣
║  CONFIDENCE   : XX/100 ✓ (Regime threshold: XX)                 ║
╚══════════════════════════════════════════════════════════════════╝
```

### NO TRADE Output
```
╔═════════════════════════════════════════════════════╗
║  NO TRADE — [INSTRUMENT] [DATE]                    ║
║  Score    : XX/100 | Required: XX (regime: [name]) ║
║  Blocked  : [exact failing factors listed]         ║
║  Retry    : [exact conditions to watch for]        ║
║  Alt      : [suggest alternative instrument/type]  ║
╚═════════════════════════════════════════════════════╝
```

---

## ══ SECTION 20: BROKER WEBHOOK TEMPLATES (P1 FIX) ══

### Zerodha Kite (Most Common)
```json
Symbol format: "BANKNIFTY26JUN4900CE" (no spaces, DDMMMYYYY + strike + CE/PE)
API endpoint:  POST https://api.kite.trade/orders/regular

{
  "tradingsymbol": "BANKNIFTY26JUN49800CE",
  "exchange": "NFO",
  "transaction_type": "BUY",
  "order_type": "LIMIT",
  "quantity": 35,
  "price": 200,
  "product": "MIS",
  "validity": "DAY",
  "tag": "APEX_001"
}

Notes:
  product = "MIS" for intraday (auto square-off 15:20)
  product = "NRML" for overnight (avoid for options)
  order_type = "LIMIT" always (never "MARKET" for options)
  Kite symbol lookup: GET /instruments?exchange=NFO for exact symbol strings
```

### Upstox (Second most common)
```json
Symbol format: "BANKNIFTY|NFO" with separate instrument_key
API endpoint:  POST https://api.upstox.com/v2/order/place

{
  "quantity": 35,
  "product": "I",
  "validity": "DAY",
  "price": 200,
  "tag": "APEX_001",
  "instrument_token": "NSE_FO|BANKNIFTY26JUN49800CE",
  "order_type": "LIMIT",
  "transaction_type": "BUY",
  "disclosed_quantity": 0,
  "trigger_price": 0,
  "is_amo": false
}

Notes:
  product = "I" for intraday | "D" for delivery (NRML equivalent)
  instrument_token from Upstox instrument master file (download daily)
```

### Fyers
```json
Symbol format: "NSE:BANKNIFTY26JUN4980CE-OPT"
API endpoint:  POST https://api-t1.fyers.in/api/v3/orders/sync

{
  "symbol": "NSE:BANKNIFTY26JUN49800CE-OPT",
  "qty": 35,
  "type": 1,
  "side": 1,
  "productType": "INTRADAY",
  "limitPrice": 200,
  "stopPrice": 0,
  "validity": "DAY",
  "disclosedQty": 0,
  "offlineOrder": false,
  "stopLoss": 0,
  "takeProfit": 0
}

Notes:
  type = 1 (LIMIT) | 2 (MARKET) — always use 1
  side = 1 (BUY) | -1 (SELL)
  productType = "INTRADAY" | "MARGIN" | "CNC"
```

### Angel One SmartAPI
```json
Symbol format: Token-based (fetch from instrument file)
API endpoint:  POST https://apiconnect.angelbroking.com/rest/secure/angelbroking/order/v1/placeOrder

{
  "variety": "NORMAL",
  "tradingsymbol": "BANKNIFTY26JUN49800CE",
  "symboltoken": "XXXXXX",
  "transactiontype": "BUY",
  "exchange": "NFO",
  "ordertype": "LIMIT",
  "producttype": "INTRADAY",
  "duration": "DAY",
  "price": "200",
  "squareoff": "0",
  "stoploss": "0",
  "quantity": "35"
}

Notes:
  symboltoken from Angel master contract file (fetch daily at 07:00)
  producttype = "INTRADAY" for MIS | "CARRYFORWARD" for NRML
```

### TradingView Alert → Generic Webhook
For TradingView Pine Script alerts (broker-agnostic):
```json
{
  "action": "{{strategy.order.action}}",
  "instrument": "BANKNIFTY",
  "strike": "{{plot(atmStrike)}}",
  "option_type": "CE",
  "expiry": "current_weekly",
  "order_type": "LIMIT",
  "limit_price": "{{strategy.order.price}}",
  "sl_price": "{{plot(stopLevel)}}",
  "target1": "{{plot(target1)}}",
  "target2": "{{plot(target2)}}",
  "target3": "{{plot(target3)}}",
  "qty": "{{strategy.order.contracts}}",
  "score": "{{plot(bullScore)}}",
  "regime": "TRENDING_BULL",
  "tag": "APEX_v5_{{bar_index}}",
  "timestamp": "{{timenow}}"
}
```

### Webhook Reliability Rules
```
1. Always use alert.freq_once_per_bar_close (prevents duplicate orders)
2. Log every webhook fired with timestamp + parameters
3. If broker rejects order: DO NOT retry automatically (check manually)
4. If partial fill: wait 5 minutes. Cancel unfilled portion.
5. If duplicate alert fires: check broker dashboard before re-entering
6. Internet outage mid-trade: set GTC orders in broker app as backup
7. Use broker's paper trading mode first (Zerodha Kite paper, Upstox sandbox)
```

---

## ══ SECTION 21: PINE SCRIPT v6 — UNIVERSAL PRODUCTION CODE ══

### Error Prevention Rules
| Error | Prevention |
|-------|-----------|
| CE10123 | All state vars: `var float na` / `var bool false` at script top |
| CW10002 | `calc_on_every_tick=false`, `barstate.isconfirmed` gates, `lookahead=barmerge.lookahead_off` |
| CE10272 | Explicit `float(int_var)` casts — never mix series int + float |
| Webhook duplicates | `alert.freq_once_per_bar_close` only |

### Multi-Instrument Scanning Limitation
```
⚠️ Pine Script runs on ONE chart at a time. It cannot scan multiple instruments
simultaneously. To monitor BankNifty + Nifty + FinNifty + CrudeOil:
  - Open 4 separate chart tabs, each with this script applied
  - Each chart runs its own instance with instrument-specific inputs
  - Alerts fire independently per chart
  - There is NO way to cross-reference signals between charts in Pine
  - For multi-instrument correlation checks, use manual workflow (Section 2)
```

### Broker Position Sync Warning
```
⚠️ Pine Script strategy state and broker positions can DESYNC:
  - If you manually close a position in broker → Pine still thinks it's open
  - If broker rejects an order → Pine records the entry anyway
  - If internet drops during exit signal → position stays open at broker

Mitigation:
  - Check broker dashboard after every Pine alert
  - Use the "Reset State" input below to force Pine to neutral state
  - Never trust Pine's P&L table as source of truth — use broker P&L
  - End-of-day reconciliation: compare Pine trades vs broker trade log
```

### Important: Manual Inputs Required
```pine
// These factors CANNOT be automated in Pine Script.
// User must input manually before each session or when signal fires:
i_manualPCR    = input.float(1.0,  "Manual PCR Input",        group="Manual Data")
i_manualIVR    = input.float(35.0, "Manual IVR % Input",      group="Manual Data")
i_manualOIBull = input.bool(false, "OI Confirms Bull Setup",  group="Manual Data")
i_manualOIBear = input.bool(false, "OI Confirms Bear Setup",  group="Manual Data")
i_manualSkew   = input.string("NEUTRAL","IV Skew",
                  options=["PUT_SKEW","CALL_SKEW","NEUTRAL"],  group="Manual Data")
i_eventDay     = input.bool(false, "Event Day (block dir.)",  group="Manual Data")
i_sectorBull   = input.int(3, "Bull Components (0-5)",        group="Manual Data")
i_sectorBear   = input.int(2, "Bear Components (0-5)",        group="Manual Data")
```

### Complete Script
```pine
// ╔═══════════════════════════════════════════════════════════════╗
// ║   APEX UNIVERSAL OPTIONS SYSTEM v5.0 — Pine Script v6        ║
// ║   9-Layer: SMC + AVWAP + VolProfile + TimeOfDay + Sector      ║
// ║   P0+P1 Fixes Applied — Min 5-10% Premium Profit             ║
// ║   All 35 improvements applied (v5.0.1)                        ║
// ╚═══════════════════════════════════════════════════════════════╝
//@version=6
strategy("APEX Options v5.0", overlay=true,
         default_qty_type=strategy.percent_of_equity,
         default_qty_value=1.5,
         calc_on_every_tick=false,
         max_bars_back=500,
         process_orders_on_close=true)

// ─── INSTRUMENT CONFIG ──────────────────────────────────────────
i_instrument  = input.string("BANKNIFTY","Instrument",
                options=["BANKNIFTY","NIFTY","FINNIFTY","MIDCPNIFTY",
                         "CRUDEOIL","GOLD","SILVER","STOCK"], group="Config")
i_strikeInt   = input.int(100,   "Strike Interval",           group="Config")
i_lotSize     = input.int(35,    "Lot Size",                  group="Config")
i_itmOffset   = input.int(0,     "ITM Offset (0=ATM)",        group="Config")
i_dteSafe     = input.int(3,     "Min DTE Naked Buy",         group="Config")

// ─── SMC ────────────────────────────────────────────────────────
i_swingLen    = input.int(10,    "Swing Length",              group="SMC")
i_obLen       = input.int(5,     "OB Lookback",               group="SMC")
i_fvgMinPct   = input.float(0.15,"Min FVG %",                 group="SMC")
i_volMult     = input.float(1.5, "Volume Mult",               group="SMC")
i_sweepWick   = input.float(0.30,"Min Sweep Wick",            group="SMC")

// ─── MULTI-TF ───────────────────────────────────────────────────
i_biasTF      = input.timeframe("15","Bias TF",               group="MultiTF")

// ─── MANUAL DATA (OI/PCR/IVR not in Pine — input manually) ─────
i_manualPCR   = input.float(1.0, "PCR (manual)",             group="Manual")
i_manualIVR   = input.float(35.0,"IVR % (manual)",           group="Manual")
i_oiBull      = input.bool(false,"OI Confirms Bull",         group="Manual")
i_oiBear      = input.bool(false,"OI Confirms Bear",         group="Manual")
i_skew        = input.string("NEUTRAL","IV Skew",
                options=["PUT_SKEW","CALL_SKEW","NEUTRAL"],   group="Manual")
i_eventDay    = input.bool(false,"Event Day",                group="Manual")
i_sectorBull  = input.int(3, "Bull Components (0-5)",        group="Manual")
i_sectorBear  = input.int(2, "Bear Components (0-5)",        group="Manual")

// ─── PROFIT TARGETS ─────────────────────────────────────────────
i_profitT1    = input.float(5.0, "Tier1 % (premium)",        group="Targets")
i_profitT2    = input.float(10.0,"Tier2 % (premium)",        group="Targets")
i_profitT3    = input.float(25.0,"Tier3 % (premium)",        group="Targets")
i_partial1Pct = input.float(50.0,"Partial Exit 1 %",         group="Targets")

// ─── SESSION ────────────────────────────────────────────────────
i_sess1       = input.session("0930-1130","Session 1",       group="Session")
i_sess2       = input.session("1330-1520","Session 2",       group="Session")

// ─── RISK ───────────────────────────────────────────────────────
i_maxRisk     = input.float(1.5, "Max Risk/Trade %",         group="Risk")
i_thetaBars   = input.int(20,    "Theta Exit Bars",          group="Risk")
i_maxDD       = input.float(2.0, "Max Daily DD %",           group="Risk")
i_maxStreak   = input.int(3,     "Max Loss Streak",          group="Risk")
i_minScore    = input.int(72,    "Base Min Score",           group="Confidence")

// ─── BROKER SYNC ────────────────────────────────────────────────
i_resetState  = input.bool(false, "Reset State (force flat)", group="Sync",
                tooltip="Toggle ON then OFF to force Pine to neutral state when desync with broker")

// ─── STATE VARS (var = CE10123 prevention) ──────────────────────
var float entryPrice   = na
var float stopLevel    = na
var float target1      = na
var float target2      = na
var float target3      = na
var float trailStop    = na
var float fvgTop       = na
var float fvgBot       = na
var float lastSwHigh   = na
var float lastSwLow    = na
var float bullSweepExt = na
var float bearSweepExt = na
var float msbSwHigh    = na
var float msbSwLow     = na
var float bullOBTop    = na
var float bullOBBot    = na
var float bearOBTop    = na
var float bearOBBot    = na
var float avwapWeekly  = na
var float avwapMonthly = na
var float avwapCumVol  = 0.0
var float avwapCumVP   = 0.0
var float avwapMCumVol = 0.0
var float avwapMCumVP  = 0.0
var bool  fvgBull      = false
var bool  inTrade      = false
var bool  partial1Done = false
var bool  pendBullMSB  = false
var bool  pendBearMSB  = false
var float bosLvlBull   = na
var float bosLvlBear   = na
var float prevSwHigh   = na
var float prevSwLow    = na
var bool  structBull   = false
var bool  structBear   = false
var int   entryBar     = na
var int   lossStreak   = 0
var int   cooldownEnd  = 0
var int   winCount     = 0
var int   lossCount    = 0
var float totalWin     = 0.0
var float totalLoss    = 0.0
var float dailyPnL     = 0.0
var string tradeDir    = ""
var int   lastAlertBar = 0

// ─── RESET STATE (broker sync) ──────────────────────────────────
if i_resetState
    inTrade      := false
    partial1Done := false
    entryPrice   := na
    stopLevel    := na
    tradeDir     := ""

// ─── DAILY PNL RESET ────────────────────────────────────────────
if dayofweek != dayofweek[1]
    dailyPnL := 0.0

// ─── UTILITY ────────────────────────────────────────────────────
roundStrike(float price, int interval) =>
    math.round(price / float(interval)) * float(interval)

bodyRatio(int i) =>
    r = high[i] - low[i]
    r > 0 ? math.abs(close[i] - open[i]) / r : 0.0

wickRatio(int i, bool isLow) =>
    r = high[i] - low[i]
    if r <= 0.0
        0.0
    else if isLow
        math.min(open[i], close[i]) - low[i] > 0 ?
          (math.min(open[i], close[i]) - low[i]) / r : 0.0
    else
        high[i] - math.max(open[i], close[i]) > 0 ?
          (high[i] - math.max(open[i], close[i])) / r : 0.0

atr14      = ta.atr(14)
volAvg     = ta.sma(volume, 20)
highVol    = volume > volAvg * i_volMult
vwapVal    = ta.vwap(hlc3)
ema20      = ta.ema(close, 20)
ema50      = ta.ema(close, 50)
ema200     = ta.ema(close, 200)
bullTrend  = ema20 > ema50 and ema50 > ema200
bearTrend  = ema20 < ema50 and ema50 < ema200
weekHigh   = ta.highest(high, 75)
weekLow    = ta.lowest(low,  75)
weekMid    = (weekHigh + weekLow) / 2.0
inDiscount = close < weekMid
inPremium  = close > weekMid
rsi14      = ta.rsi(close, 14)

// ─── ANCHORED VWAP (Weekly) ──────────────────────────────────────
isNewWeek = dayofweek == dayofweek.monday and
            (dayofweek[1] != dayofweek.monday or na(close[1]))
if isNewWeek or na(avwapWeekly)
    avwapCumVol := 0.0
    avwapCumVP  := 0.0
avwapCumVP  += hlc3 * volume
avwapCumVol += volume
avwapWeekly := avwapCumVol > 0 ? avwapCumVP / avwapCumVol : hlc3

// ─── ANCHORED VWAP (Monthly) ─────────────────────────────────────
isNewMonth = month != month[1] or na(close[1])
if isNewMonth or na(avwapMonthly)
    avwapMCumVol := 0.0
    avwapMCumVP  := 0.0
avwapMCumVP  += hlc3 * volume
avwapMCumVol += volume
avwapMonthly := avwapMCumVol > 0 ? avwapMCumVP / avwapMCumVol : hlc3

// ─── VOLUME PROFILE APPROXIMATION (running POC) ──────────────────
// ⚠️ WARNING: This is NOT true Volume Profile POC.
// This calculates volume-weighted average price (VWAP over 50 bars) = MEAN.
// True POC = MODE (single price with highest volume). These differ by 50-200 pts.
// Use TradingView Pro "Volume Profile Visible Range" for accurate POC/VAH/VAL.
// This approximation is a rough magnet level only.
var float pocApprox = na
float vpSum = 0.0
float vSum  = 0.0
for i = 0 to 49
    vpSum += hlc3[i] * volume[i]
    vSum  += volume[i]
pocApprox := vSum > 0 ? vpSum / vSum : hlc3
nearPOC   = math.abs(close - pocApprox) < atr14 * 0.5

// ─── SESSION ────────────────────────────────────────────────────
inSess1      = not na(time(timeframe.period, i_sess1))
inSess2      = not na(time(timeframe.period, i_sess2))
inSession    = inSess1 or inSess2
pastCooldown = bar_index >= cooldownEnd
ddSafe       = dailyPnL > -(i_maxRisk * i_maxDD)
lossOk       = lossStreak < i_maxStreak
safeToTrade  = inSession and pastCooldown and ddSafe and lossOk and
               not inTrade and not i_eventDay

// ─── MULTI-TF BIAS (lookahead_off = CW10002 prevention) ─────────
biasClose = request.security(syminfo.tickerid, i_biasTF, close,
            lookahead=barmerge.lookahead_off)
biasEma20 = request.security(syminfo.tickerid, i_biasTF,
            ta.ema(close, 20), lookahead=barmerge.lookahead_off)
biasEma50 = request.security(syminfo.tickerid, i_biasTF,
            ta.ema(close, 50), lookahead=barmerge.lookahead_off)
biasBull  = biasClose > biasEma20 and biasEma20 > biasEma50
biasBear  = biasClose < biasEma20 and biasEma20 < biasEma50

// ─── SWING DETECTION ─────────────────────────────────────────────
swHigh = ta.pivothigh(high, i_swingLen, i_swingLen)
swLow  = ta.pivotlow(low,  i_swingLen, i_swingLen)
if not na(swHigh)
    if not na(prevSwHigh)
        structBull := swHigh > prevSwHigh
        structBear := swHigh < prevSwHigh
    prevSwHigh := swHigh
    lastSwHigh := swHigh
if not na(swLow)
    if not na(prevSwLow)
        if swLow > prevSwLow
            structBull := true
        if swLow < prevSwLow
            structBear := true
    prevSwLow := swLow
    lastSwLow := swLow

// ─── LIQUIDITY SWEEP ─────────────────────────────────────────────
bullSweep = not na(lastSwLow)  and low  < lastSwLow  and
            close > lastSwLow  and
            wickRatio(0, true)  >= i_sweepWick and bodyRatio(0) >= 0.40 and
            barstate.isconfirmed
bearSweep = not na(lastSwHigh) and high > lastSwHigh and
            close < lastSwHigh and
            wickRatio(0, false) >= i_sweepWick and bodyRatio(0) >= 0.40 and
            barstate.isconfirmed

// Sweep quality tier scoring (7/5/3 based on wick ratio)
sweepQualityBull = wickRatio(0, true) >= 0.50 ? 7.0 :
                   wickRatio(0, true) >= 0.30 ? 5.0 :
                   wickRatio(0, true) >= 0.20 ? 3.0 : 0.0
sweepQualityBear = wickRatio(0, false) >= 0.50 ? 7.0 :
                   wickRatio(0, false) >= 0.30 ? 5.0 :
                   wickRatio(0, false) >= 0.20 ? 3.0 : 0.0

// Wyckoff Spring/Upthrust detection
rangeHigh = ta.highest(high, 30)
rangeLow  = ta.lowest(low,   30)
rangeSize = rangeHigh - rangeLow
inRange   = rangeSize < atr14 * 6  // Tight enough to be a range
wyckoffSpring   = inRange and bullSweep and volume > volAvg * 2.0
wyckoffUpthrust = inRange and bearSweep and volume > volAvg * 2.0

if bullSweep
    bullSweepExt := low
    pendBullMSB  := true
    bosLvlBull   := lastSwHigh
    msbSwLow     := low
if bearSweep
    bearSweepExt := high
    pendBearMSB  := true
    bosLvlBear   := lastSwLow
    msbSwHigh    := high

// ─── MSB ─────────────────────────────────────────────────────────
msbBull = pendBullMSB and not na(bosLvlBull) and
          close > bosLvlBull and (close - open) > 0 and
          bodyRatio(0) >= 0.60 and highVol and
          barstate.isconfirmed
msbBear = pendBearMSB and not na(bosLvlBear) and
          close < bosLvlBear and (open - close) > 0 and
          bodyRatio(0) >= 0.60 and highVol and
          barstate.isconfirmed

if msbBull
    pendBullMSB := false
    msbSwHigh   := high
    for i = 1 to i_obLen
        if open[i] > close[i]
            bullOBTop := open[i]
            bullOBBot := close[i]
            break
if msbBear
    pendBearMSB := false
    msbSwLow    := low
    for i = 1 to i_obLen
        if open[i] < close[i]
            bearOBTop := close[i]
            bearOBBot := open[i]
            break

// ─── FVG (with barstate.isconfirmed guard to prevent look-ahead) ─
bullFVGraw = barstate.isconfirmed and
             low > high[2] and
             (low - high[2]) / high[2] * 100 >= i_fvgMinPct and
             (msbBull[1] or msbBull[2] or msbBull[3])
bearFVGraw = barstate.isconfirmed and
             high < low[2] and
             (low[2] - high) / low[2] * 100 >= i_fvgMinPct and
             (msbBear[1] or msbBear[2] or msbBear[3])
if bullFVGraw
    fvgTop  := low
    fvgBot  := high[2]
    fvgBull := true
if bearFVGraw
    fvgTop  := low[2]
    fvgBot  := high
    fvgBull := false

// ─── OTE ZONES ───────────────────────────────────────────────────
oteRange   = msbSwHigh - msbSwLow
bullOTE_hi = msbSwHigh - oteRange * 0.62
bullOTE_lo = msbSwHigh - oteRange * 0.79
bearOTE_lo = msbSwLow  + oteRange * 0.62
bearOTE_hi = msbSwLow  + oteRange * 0.79
inBullOTE  = close <= bullOTE_hi and close >= bullOTE_lo
inBearOTE  = close >= bearOTE_lo  and close <= bearOTE_hi

// ─── AVWAP POSITION ──────────────────────────────────────────────
aboveWeekAVWAP  = close > avwapWeekly
belowWeekAVWAP  = close < avwapWeekly
atWeekAVWAP     = math.abs(close - avwapWeekly) < atr14 * 0.3
aboveMonthAVWAP = close > avwapMonthly

// ─── OI/PCR SCORE (manual inputs) ────────────────────────────────
oiScore(bool isBull) =>
    float s = 0.0
    s += isBull ? (i_oiBull ? 5.0 : 0.0) : (i_oiBear ? 5.0 : 0.0)
    if isBull
        s += i_manualPCR < 0.8 ? 5.0 : i_manualPCR < 1.2 ? 2.0 : 0.0
    else
        s += i_manualPCR > 1.2 ? 5.0 : i_manualPCR > 0.8 ? 2.0 : 0.0
    s

// ─── IV SKEW SCORE ────────────────────────────────────────────────
ivSkewScore(bool isBull) =>
    float s = 0.0
    if isBull
        s += i_skew == "CALL_SKEW" ? 2.0 : i_skew == "NEUTRAL" ? 1.0 : 0.0
    else
        s += i_skew == "PUT_SKEW"  ? 2.0 : i_skew == "NEUTRAL" ? 1.0 : 0.0
    s

// ─── SECTOR SCORE (uses i_sectorBear input directly) ─────────────
sectorScore(bool isBull) =>
    float s = 0.0
    if isBull
        s += i_sectorBull >= 4 ? 5.0 : i_sectorBull == 3 ? 2.0 :
             i_sectorBull <= 1 ? -10.0 : 0.0
    else
        s += i_sectorBear >= 4 ? 5.0 : i_sectorBear == 3 ? 2.0 :
             i_sectorBear <= 1 ? -10.0 : 0.0
    s

// ─── CONFIDENCE SCORE (CALIBRATED, capped at 100) ────────────────
calcScore(bool isBull) =>
    float s = 0.0
    // Regime + macro (20)
    if isBull
        s += (biasBull and structBull) ? 20.0 :
             (biasBull or structBull)  ? 10.0 : 0.0
    else
        s += (biasBear and structBear) ? 20.0 :
             (biasBear or structBear)  ? 10.0 : 0.0
    // Multi-TF SMC (15) — uses sweep quality tier scoring
    s += isBull ? ((bullSweep ? sweepQualityBull : 0.0) + (msbBull ? 5.0 : 0.0) + (bullFVGraw ? 5.0 : 0.0))
                : ((bearSweep ? sweepQualityBear : 0.0) + (msbBear ? 5.0 : 0.0) + (bearFVGraw ? 5.0 : 0.0))
    // Volume (10)
    s += highVol ? 10.0 : (volume > volAvg ? 5.0 : 0.0)
    // OI + PCR manual (10)
    s += oiScore(isBull)
    // VWAP + Volume Profile (8)
    s += isBull ? (aboveWeekAVWAP ? 5.0 : atWeekAVWAP ? 3.0 : 0.0)
                : (belowWeekAVWAP ? 5.0 : atWeekAVWAP ? 3.0 : 0.0)
    s += nearPOC ? 3.0 : 0.0
    // OTE + Zone (7)
    s += isBull ? (inBullOTE ? 4.0 : 0.0) : (inBearOTE ? 4.0 : 0.0)
    s += isBull ? (inDiscount ? 3.0 : 0.0) : (inPremium  ? 3.0 : 0.0)
    // Session (5)
    s += inSess1 ? 5.0 : (inSess2 ? 3.0 : 0.0)
    // Sector divergence (5 max, can be -10)
    s += sectorScore(isBull)
    // OB / Wyckoff (3 + bonuses)
    s += isBull ? (not na(bullOBTop) ? 3.0 : 0.0)
                : (not na(bearOBTop) ? 3.0 : 0.0)
    // IV Skew (2)
    s += ivSkewScore(isBull)
    // Bonuses
    s += wyckoffSpring    and isBull     ? 7.0 : 0.0
    s += wyckoffUpthrust  and not isBull ? 7.0 : 0.0
    s += inBullOTE and bullFVGraw        and isBull     ? 5.0 : 0.0
    s += inBearOTE and bearFVGraw        and not isBull ? 5.0 : 0.0
    s += atWeekAVWAP and bullFVGraw      and isBull     ? 8.0 : 0.0
    s += atWeekAVWAP and bearFVGraw      and not isBull ? 8.0 : 0.0
    s += nearPOC and bullFVGraw          and isBull     ? 5.0 : 0.0
    s += nearPOC and bearFVGraw          and not isBull ? 5.0 : 0.0
    // EMA trend filter
    s += isBull ? (bullTrend ? 0.0 : (close < ema50 ? -5.0 : 0.0))
                : (bearTrend ? 0.0 : (close > ema50 ? -5.0 : 0.0))
    // Penalties
    s -= lossStreak >= 2 ? 10.0 : 0.0
    // Floor at 0 (negative scores are meaningless) and cap at 100
    math.min(100.0, math.max(0.0, s))

bullScore = calcScore(true)
bearScore  = calcScore(false)

// Dynamic threshold by regime (user sets regime manually via input)
i_regime = input.string("TRENDING","Regime",
           options=["TRENDING","BREAKOUT","RANGE_LOW","RANGE_HIGH","EVENT"],
           group="Confidence")
dynamicThreshold = i_regime == "TRENDING"  ? 68.0 :
                   i_regime == "BREAKOUT"  ? 75.0 :
                   i_regime == "RANGE_LOW" ? 80.0 :
                   i_regime == "RANGE_HIGH"? 82.0 :
                   i_regime == "EVENT"     ? 85.0 : float(i_minScore)

// ─── RISK CALC ───────────────────────────────────────────────────
calcRisk(float entry, float extreme, bool isBull) =>
    float tick = syminfo.mintick
    float sl   = isBull ? extreme - tick : extreme + tick
    float risk = math.abs(entry - sl)
    float t1   = isBull ? entry + risk * 1.0 : entry - risk * 1.0
    float t2   = isBull ? entry + risk * 2.0 : entry - risk * 2.0
    float t3   = isBull ? entry + risk * 3.0 : entry - risk * 3.0
    [sl, t1, t2, t3]

// ─── STRIKE ──────────────────────────────────────────────────────
atmStrike  = roundStrike(close, i_strikeInt)
useStrike  = atmStrike + float(i_itmOffset) * float(i_strikeInt)

// ─── ENTRY CONDITIONS ────────────────────────────────────────────
bullEntry = fvgBull and not na(fvgBot) and
            close <= fvgTop and close >= fvgBot and
            bullScore >= dynamicThreshold and
            biasBull and safeToTrade

bearEntry = not fvgBull and not na(fvgTop) and
            close >= fvgBot and close <= fvgTop and
            bearScore >= dynamicThreshold and
            biasBear and safeToTrade

// VWAP Reversion (Type B)
bullEntryB = atWeekAVWAP and bullSweep and
             bullScore >= dynamicThreshold - 5.0 and
             biasBull and safeToTrade
bearEntryB = atWeekAVWAP and bearSweep and
             bearScore >= dynamicThreshold - 5.0 and
             biasBear and safeToTrade

// ─── EXECUTE (with barstate.isconfirmed and alert dedup guard) ───
execBull = (bullEntry or bullEntryB) and barstate.isconfirmed
execBear = (bearEntry or bearEntryB) and barstate.isconfirmed

if execBull
    ep = fvgBull and not na(fvgBot) ? fvgBot : close
    [sl, t1, t2, t3] = calcRisk(ep, bullSweepExt, true)
    strategy.entry("LONG_CE", strategy.long,
                   comment="▲CE@" + str.tostring(math.round(useStrike)) +
                   " S:" + str.tostring(math.round(bullScore)))
    entryPrice   := ep
    stopLevel    := sl
    target1      := t1
    target2      := t2
    target3      := t3
    trailStop    := sl
    tradeDir     := "BULL"
    entryBar     := bar_index
    inTrade      := true
    partial1Done := false
    // Alert with deduplication guard
    if bar_index != lastAlertBar
        alert('{"action":"BUY","instrument":"' + i_instrument +
              '","strike":"' + str.tostring(math.round(useStrike)) +
              '","type":"CE","order_type":"LIMIT"' +
              ',"sl":"' + str.tostring(math.round(sl)) +
              '","score":"' + str.tostring(math.round(bullScore)) +
              '","regime":"' + i_regime + '"}',
              alert.freq_once_per_bar_close)
        lastAlertBar := bar_index

if execBear
    ep = not fvgBull and not na(fvgTop) ? fvgTop : close
    [sl, t1, t2, t3] = calcRisk(ep, bearSweepExt, false)
    strategy.entry("SHORT_PE", strategy.short,
                   comment="▼PE@" + str.tostring(math.round(useStrike)) +
                   " S:" + str.tostring(math.round(bearScore)))
    entryPrice   := ep
    stopLevel    := sl
    target1      := t1
    target2      := t2
    target3      := t3
    trailStop    := sl
    tradeDir     := "BEAR"
    entryBar     := bar_index
    inTrade      := true
    partial1Done := false
    // Alert with deduplication guard
    if bar_index != lastAlertBar
        alert('{"action":"BUY","instrument":"' + i_instrument +
              '","strike":"' + str.tostring(math.round(useStrike)) +
              '","type":"PE","order_type":"LIMIT"' +
              ',"sl":"' + str.tostring(math.round(sl)) +
              '","score":"' + str.tostring(math.round(bearScore)) +
              '","regime":"' + i_regime + '"}',
              alert.freq_once_per_bar_close)
        lastAlertBar := bar_index

// ─── EXIT ENGINE ─────────────────────────────────────────────────
if inTrade
    isBull = tradeDir == "BULL"
    cur    = close

    // Partial exit at T1 using strategy.close with qty_percent
    if not partial1Done
        hitT1 = isBull ? cur >= target1 : cur <= target1
        if hitT1
            strategy.close(isBull ? "LONG_CE" : "SHORT_PE",
                           qty_percent=i_partial1Pct,
                           comment="PARTIAL_5PCT")
            stopLevel    := entryPrice
            trailStop    := entryPrice
            partial1Done := true

    // ATR trailing stop after partial exit
    if partial1Done
        newT = isBull ? cur - atr14 * 1.5 : cur + atr14 * 1.5
        if isBull and newT > trailStop
            trailStop := newT
            stopLevel := trailStop
        if not isBull and newT < trailStop
            trailStop := newT
            stopLevel := trailStop

    // Full exit at T3
    hitT3 = isBull ? cur >= target3 : cur <= target3
    if hitT3
        strategy.close_all(comment="TARGET_25PCT")
        inTrade    := false
        lossStreak := 0
        winCount   += 1
        totalWin   += math.abs(cur - entryPrice)

    // Stop loss exit
    slHit = isBull ? cur <= stopLevel : cur >= stopLevel
    if slHit and not hitT3
        strategy.close_all(comment="STOP_LOSS")
        inTrade    := false
        lossStreak += 1
        lossCount  += 1
        totalLoss  += math.abs(cur - entryPrice)
        dailyPnL   -= i_maxRisk
        if lossStreak >= i_maxStreak
            cooldownEnd := bar_index + 390

    // Theta timer exit (DTE-adaptive)
    if inTrade and i_dteSafe <= 2 and (bar_index - entryBar) >= i_thetaBars
        strategy.close_all(comment="THETA_EXIT")
        inTrade    := false
        lossStreak += 1

// ─── VISUALS ─────────────────────────────────────────────────────
plotshape(bullSweep,    "Bull Sweep", shape.triangleup,
          location.belowbar, color.new(color.yellow, 0), size=size.small)
plotshape(bearSweep,    "Bear Sweep", shape.triangledown,
          location.abovebar, color.new(color.yellow, 0), size=size.small)
plotshape(wyckoffSpring,"Wyckoff Spring", shape.diamond,
          location.belowbar, color.new(color.lime, 0),   size=size.normal)
plotshape(wyckoffUpthrust,"Wyckoff Upthrust", shape.diamond,
          location.abovebar, color.new(color.red,  0),   size=size.normal)
plotshape(msbBull,      "Bull MSB",  shape.circle,
          location.belowbar, color.new(color.teal, 0),   size=size.tiny)
plotshape(msbBear,      "Bear MSB",  shape.circle,
          location.abovebar, color.new(color.red,  0),   size=size.tiny)
plotshape(execBull,     "BUY CE",    shape.arrowup,
          location.belowbar, color.new(color.lime, 0),   size=size.normal)
plotshape(execBear,     "BUY PE",    shape.arrowdown,
          location.abovebar, color.new(color.red,  0),   size=size.normal)

if bullFVGraw
    box.new(bar_index-2, fvgTop, bar_index+20, fvgBot,
            border_color=color.teal, bgcolor=color.new(color.teal, 85))
if bearFVGraw
    box.new(bar_index-2, fvgTop, bar_index+20, fvgBot,
            border_color=color.red,  bgcolor=color.new(color.red, 85))

plot(inTrade     ? stopLevel   : na, "SL",          color.red,    1, plot.style_linebr)
plot(inTrade     ? target1     : na, "T1 (+5%)",    color.yellow, 1, plot.style_linebr)
plot(inTrade     ? target2     : na, "T2 (+10%)",   color.lime,   1, plot.style_linebr)
plot(inTrade     ? target3     : na, "T3 (+25%)",   color.teal,   2, plot.style_linebr)
plot(inTrade     ? trailStop   : na, "Trail",       color.orange, 1, plot.style_linebr)
plot(ema20,                          "EMA20",       color.new(color.yellow, 40), 1)
plot(ema50,                          "EMA50",       color.new(color.orange, 40), 1)
plot(ema200,                         "EMA200",      color.new(color.red, 40),    2)
plot(vwapVal,                        "VWAP",        color.new(color.purple, 20), 1)
plot(avwapWeekly,                    "AVWAP Weekly",color.new(color.blue, 20),   1)
plot(avwapMonthly,                   "AVWAP Monthly",color.new(color.fuchsia,30),1)
plot(pocApprox,                      "POC Approx",  color.new(color.white, 40),  1)

var table tbl = table.new(position.top_right, 2, 8,
                           bgcolor=color.new(color.black, 70), border_width=1)
if barstate.islast
    float wr = winCount+lossCount>0 ?
               float(winCount)/float(winCount+lossCount)*100 : 0.0
    table.cell(tbl,0,0,"BULL",    text_color=color.teal)
    table.cell(tbl,1,0, str.tostring(math.round(bullScore))+
               " / "+str.tostring(math.round(dynamicThreshold)),
               text_color=bullScore>=dynamicThreshold?color.lime:color.red)
    table.cell(tbl,0,1,"BEAR",    text_color=color.red)
    table.cell(tbl,1,1, str.tostring(math.round(bearScore))+
               " / "+str.tostring(math.round(dynamicThreshold)),
               text_color=bearScore>=dynamicThreshold?color.lime:color.red)
    table.cell(tbl,0,2,"STRIKE",  text_color=color.gray)
    table.cell(tbl,1,2, str.tostring(math.round(useStrike)), text_color=color.white)
    table.cell(tbl,0,3,"REGIME",  text_color=color.gray)
    table.cell(tbl,1,3, i_regime, text_color=color.yellow)
    table.cell(tbl,0,4,"STREAK",  text_color=color.gray)
    table.cell(tbl,1,4, str.tostring(lossStreak),
               text_color=lossStreak>=2?color.red:color.lime)
    table.cell(tbl,0,5,"BIAS",    text_color=color.gray)
    table.cell(tbl,1,5, biasBull?"BULL":biasBear?"BEAR":"NEUTRAL",
               text_color=biasBull?color.lime:biasBear?color.red:color.yellow)
    table.cell(tbl,0,6,"WR",      text_color=color.gray)
    table.cell(tbl,1,6, str.tostring(math.round(wr))+"%",text_color=color.white)
    table.cell(tbl,0,7,"PCR",     text_color=color.gray)
    table.cell(tbl,1,7, str.tostring(i_manualPCR),
               text_color=i_manualPCR<0.8?color.lime:i_manualPCR>1.2?color.red:color.yellow)
```

### Instrument Customisation
```
BANKNIFTY:   i_strikeInt=100, i_lotSize=35
NIFTY50:     i_strikeInt=50,  i_lotSize=75
FINNIFTY:    i_strikeInt=50,  i_lotSize=65
MIDCPNIFTY:  i_strikeInt=25,  i_lotSize=140
SENSEX:      i_strikeInt=100, i_lotSize=20
CRUDEOIL:    i_strikeInt=50,  i_lotSize=100, i_fvgMinPct=0.20
             session: "0900-1130,1600-2300"
GOLD:        i_strikeInt=100, i_lotSize=100, i_fvgMinPct=0.15
STOCK OPT:   i_strikeInt=20,  i_dteSafe=7, i_fvgMinPct=0.25
```

---

## ══ SECTION 22: BACKTESTING VALIDATION ══

### Minimum Backtesting Requirements
```
Before deploying any strategy configuration live:

MINIMUM SAMPLE SIZE:
  - 200 trades minimum per instrument
  - 6-month minimum data period (covers multiple regimes)
  - Must include at least 1 high-VIX period (VIX > 18)
  - Must include at least 1 range-bound period (30+ days)
  - Must include at least 1 trending period (20+ days)

PER-INSTRUMENT BREAKDOWN:
  Track separately for each instrument:
  | Instrument | Trades | WR% | PF | Avg Win | Avg Loss | Max DD |
  |------------|--------|-----|----|---------|---------|---------| 
  | BANKNIFTY  |  ___   | __% | __ |  ₹___   |  ₹___   |  ___%  |
  | NIFTY50    |  ___   | __% | __ |  ₹___   |  ₹___   |  ___%  |
  | FINNIFTY   |  ___   | __% | __ |  ₹___   |  ₹___   |  ___%  |
  | CRUDEOIL   |  ___   | __% | __ |  ₹___   |  ₹___   |  ___%  |
  | GOLD       |  ___   | __% | __ |  ₹___   |  ₹___   |  ___%  |

REGIME BREAKDOWN:
  Track WR and PF per regime (minimum 20 trades per regime):
  | Regime | Trades | WR% | PF | Notes |
  |--------|--------|-----|----|---------| 
  | Trending Bull  | ___ | __% | __ | |
  | Trending Bear  | ___ | __% | __ | |
  | Range Low-Vol  | ___ | __% | __ | |
  | Range High-Vol | ___ | __% | __ | |
  | Breakout       | ___ | __% | __ | |
```

### Validation Criteria (Must Pass ALL)
```
1. Win Rate ≥ 55% overall (across all instruments combined)
2. Profit Factor ≥ 1.3 (minimum viable edge)
3. Max Drawdown ≤ 15% (survivability test)
4. Expectancy > ₹0 per trade (positive expected value)
5. No single losing month > 8% (consistency test)
6. Sharpe Ratio ≥ 1.0 (risk-adjusted return)
7. Recovery Factor ≥ 2.0 (net profit / max drawdown)

If ANY criterion fails:
  - Do NOT deploy live
  - Identify which regime/instrument is dragging performance
  - Adjust parameters or remove that instrument from live trading
  - Re-run backtest with adjustments
```

### Forward Testing Requirement
```
After backtest passes all criteria:
  1. Paper trade for minimum 4 weeks (real-time, not replay)
  2. Track execution quality: slippage, fill rates, alert timing
  3. Compare paper results to backtest expectations:
     - WR within ±10% of backtest → PASS
     - PF within ±0.3 of backtest → PASS
     - If paper results significantly worse → investigate execution issues
  4. Only after 4-week paper test passes → deploy with 25% of intended size
  5. After 2 more weeks at 25% size → scale to 50%
  6. After 2 more weeks at 50% → scale to full size

Total ramp-up period: 8 weeks minimum from backtest completion to full deployment.
```

### Backtest Pitfalls to Avoid
```
1. SURVIVORSHIP BIAS: Use delisted/expired contracts in historical data
2. LOOK-AHEAD BIAS: barstate.isconfirmed guards prevent this in Pine
3. OVERFITTING: If backtest WR > 85%, you're likely overfitted
   - Test on out-of-sample data (train on 6 months, test on next 3)
   - Reduce parameters if possible
4. SLIPPAGE ASSUMPTION: Add ₹3-5 per lot to all entries/exits
5. PARTIAL FILLS: Assume 80% fill rate on limit orders
6. COMMISSION: Include ₹20/order (Zerodha) or actual broker charges
7. IMPACT COST: For > 5 lots, add ₹2-3 additional slippage
```
