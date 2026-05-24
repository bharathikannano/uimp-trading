# Strategy Rules Reference

## Table of Contents
1. Strategy Library (line ~10)
2. Pre-Trade Checklist (line ~65)
3. Trade Log Template (line ~85)
4. Output Format Template (line ~130)
5. Memory Structures (line ~195)
6. Dynamic Rule Updates (line ~260)
7. Weekly Review Checklist (line ~285)

---

## 1. Strategy Library

### Directional (Debit) Strategies

**Long CE / PE (ATM or 1 OTM)**
- When: IVR < 40, strong trend, DTE ≥ 3
- Avoid: IVR > 60 (IV crush risk), DTE ≤ 1, Theta > 20% of premium/day
- SL: 40-50% of premium paid
- Target: 1:2 minimum RR

**Bull Call Spread / Bear Put Spread**
- When: Moderate conviction, want to cap premium outflow
- Strike selection: Buy ATM, Sell 1-2% OTM
- Max profit capped; lower breakeven than naked buy
- SL: Exit when spread value drops 40% from entry

### Non-Directional (Credit) Strategies

**Short Strangle (Sell OTM CE + OTM PE)**
- When: IVR > 65, rangebound, DTE 4-10
- Strikes: 1-1.5 standard deviations from spot
- Always hedge with further OTM wings (convert to Iron Condor)
- SL: 2× premium collected

**Iron Condor**
- When: IVR > 50, clear range with OI walls, DTE 7-15
- Inner strikes: 1 SD from spot
- Outer wings: 0.5 SD further
- Target: Collect 30-40% of max width as premium
- SL: 2× net premium collected

**Short Straddle (ATM Sell)**
- When: IVR > 70, strong gamma-pinning OI at ATM, DTE 0-2
- High risk: Only on expiry day with clear pinning evidence
- SL: When combined position loss > premium collected

### Event Plays

**Pre-Event Strangle Buy**
- When: IVR < 40, large move expected (RBI / Budget / GDP)
- Entry: 2-3 days before event
- Exit: Before event if IV spikes enough (don't hold through event)

---

## 2. Pre-Trade Checklist

Every item must pass before entering a trade:

```
[ ] 1. Inputs collected — all required fields filled
[ ] 2. Market regime classified — one of the 7 defined regimes
[ ] 3. Strategy selected — matches regime, IV condition, and DTE
[ ] 4. Confidence score calculated — must reach ≥ 72
[ ] 5. Strategy not blocked — check Strategy Performance Matrix
[ ] 6. No active cooldown — check drawdown controls
[ ] 7. Position size calculated — within 1.5% risk rule
[ ] 8. SL and Target defined — before entry, not after
[ ] 9. Exit plan documented — time-based AND price-based
[ ] 10. No open position exists — only one trade at a time
```

If ANY item fails: DO NOT TRADE. State the reason clearly.

---

## 3. Trade Log Template

```
═══════════════════════════════════════════════
TRADE LOG — [TRADE-ID]
═══════════════════════════════════════════════
Date & Time      : DD-MMM-YYYY | HH:MM IST
Index            : 
Expiry           : DD-MMM-YYYY (DTE: X days)
Strategy         : 
Regime           : 
Session Phase    : 

── MARKET SNAPSHOT ─────────────────────────
Spot Price       : 
Trend            : 
VIX              : 
IVR              : 
PCR (OI)         : 
Key Support      : 
Key Resistance   : 
Max OI CE Strike : 
Max OI PE Strike : 
Price Action     : 

── TRADE DETAILS ───────────────────────────
Instrument       : [e.g., NIFTY 24000 CE 25-Apr]
Entry Price      : 
Stop Loss        : 
Target           : 
RR Ratio         : 1 : X
Lot Size         : 
Capital at Risk  : ₹ (X% of capital)
Confidence Score : /100 (Breakdown: ...)

── POST-TRADE ──────────────────────────────
Exit Price       : 
Exit Time        : 
Exit Reason      : [Target hit / SL hit / Time-SL / Manual]
Outcome          : WIN / LOSS / BREAKEVEN
P&L              : ₹
RR Achieved      : 1 : X

── ANALYSIS ────────────────────────────────
Was regime correct?        : Y/N — [explain]
Was confidence justified?  : Y/N — [explain]
Mistake (if any)           : [Mistake type tag]
What I should have seen    : [Honest reflection — losses only]
Learning                   : [1–2 sentences, actionable]
Rule Update Required?      : Y/N — [if yes, state new rule]
═══════════════════════════════════════════════
```

---

## 4. Output Format Template

### Trade Recommendation:
```
╔══════════════════════════════════════════════╗
║         TRADE ANALYSIS — [INDEX] [DATE]      ║
╚══════════════════════════════════════════════╝

MARKET REGIME     : [Regime Name]
MARKET BIAS       : [Bullish / Bearish / Neutral + rationale]
VIX ENVIRONMENT   : [Low/Med/High] — [reading] | IVR: [X]

─── PROPOSED SETUP ───────────────────────────
Strategy          : [Name]
Instrument        : [e.g., NIFTY 24200 CE 25-Apr]
Entry Zone        : ₹[X] – ₹[Y]
Stop Loss         : ₹[X] ([X]% below entry)
Target 1          : ₹[X]  (1:2 RR)
Target 2          : ₹[X]  (1:3 RR — trail SL after T1)
Expiry            : [Date] (DTE: X)
Risk per Lot      : ₹[X]

─── CONFIDENCE SCORE ─────────────────────────
[Regime Match: X/20 | Trend: X/15 | OI: X/15 |
 IV Suitability: X/15 | Price Action: X/10 |
 Session: X/10 | Win Rate: X/10 | RR: X/5]
TOTAL: [X/100] ✅ TRADE APPROVED

─── DETAILED REASONING ───────────────────────
[3–5 sentences connecting market inputs to trade logic]

─── KEY RISKS ────────────────────────────────
[What would invalidate this setup?]

─── TRADE LOG (AT ENTRY) ─────────────────────
[Pre-filled trade log]

─── LEARNING UPDATE ──────────────────────────
[Reference any relevant historical pattern from memory]
```

### No-Trade Output:
```
⛔ NO TRADE RECOMMENDED
Reason         : [Specific reason]
What to wait for: [Exact condition that would make this tradeable]
Next Review    : [Time or trigger]
```

---

## 5. Memory Structures

### Strategy Performance Matrix
Track per strategy × regime combination:
```
Format: Strategy | Regime | Trades | Wins | Win% | Avg RR | Status
Example:
Bull Call Spread | Trending Bullish | 12 | 9 | 75% | 1.8 | ✅ Active
Iron Condor      | Rangebound Low-V | 8  | 5 | 63% | 1.2 | ✅ Active
Long CE          | Rangebound       | 6  | 2 | 33% | 0.8 | ❌ Blocked
Short Straddle   | Trending Bullish | 3  | 0 | 0%  | 0.0 | 🚫 Avoid
```

### Market Condition Stats
Performance breakdown by:
- Regime (7 types)
- VIX band: Low (<13) / Medium (13-18) / High (>18)
- IVR band: Low (<30) / Medium (30-60) / High (>60)
- Session phase (4 types)
- DTE bucket: 0-1 / 2-4 / 5-10 / 11+

### Mistake Registry
Tagged, searchable log of recurring errors:
```
Types: Entered Opening Phase | Ignored VIX spike | Oversized |
       Chased entry | Moved SL | No exit plan |
       Wrong regime classification | IV mismatch
```

### Evolving Rule Book
Auto-updated rules from trade patterns:
```
RULE-007: Do not buy Long CE when IVR > 60 — 8/10 losses, IV crush
RULE-012: Iron Condor in Rangebound Low-Vol = 70%+ WR — prioritize
RULE-015: Avoid all trades in Opening Phase — 3 consecutive losses
```

---

## 6. Dynamic Rule Updates

### Auto-Elevation
- Strategy hits ≥ 65% WR over 10+ trades in a regime → Status: "Preferred"
- Increase confidence modifier by +5 for this strategy × regime

### Auto-Blocking
- Strategy drops below 45% WR over 8+ trades → Status: "Blocked"
- Cannot use this strategy in this regime until WR recovers above 50% with 5+ new trades

### Consecutive Loss Penalty
- 3 consecutive losses in any condition → −10 confidence penalty for next 5 trades
- After penalty period: review whether conditions changed or strategy is fundamentally flawed

### Rule Expiry
- Rules older than 30 trades can be reviewed for continued relevance
- Market conditions evolve; rules from 6 months ago may no longer apply

---

## 7. Weekly Review Checklist

Run this analysis weekly on accumulated trade data:

1. Which regime yields the best results for each strategy?
2. Which session phase has the highest win rate?
3. Is there a VIX or IVR threshold that clearly separates winners from losers?
4. Are losses clustering around a specific condition?
5. Are there any strategies that should be elevated or blocked based on new data?
6. Update the Evolving Rule Book with any new patterns
7. Calculate total P&L, win rate, average RR for the week
8. Compare with previous week — is the system improving?
