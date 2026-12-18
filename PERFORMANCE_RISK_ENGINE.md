# Performance & Risk Engine — Zaqora Gold / Zaqora FX

## Scope of this PR

This isolated PR adds a fail-closed protection layer around the existing signal pipeline. It does not alter indicator calculations, signal weights, confidence thresholds, timeframe selection, or direction generation.

### 1. Market-data freshness

- Validate the penultimate candle, which is treated as the last completed candle; never approve a directional signal if its timestamp is missing, malformed, too far in the past, or in the future.
- Default maximum age: two timeframe intervals plus 60 seconds.
- Check the lower timeframe and the higher-timeframe confirmation data for both bots; check all component timeframes in Gold multi-timeframe mode.
- Directional cached results are fetched again before approval so a cached CALL/PUT cannot bypass current freshness checks.

### 2. Daily loss / drawdown guard

- Read only append-only `SIGNAL_EVALUATED` events for the current UTC day and the relevant bot identity.
- Build a chronological signal-equity proxy using a fixed 1x starting-equity notional per evaluated signal (no compounding) and calculate peak-to-trough drawdown.
- Default threshold: `RISK_MAX_DAILY_DRAWDOWN_PCT=2.0`.
- Missing ledger data, invalid configuration, or a breached threshold returns WAIT and blocks recording/sending a directional signal.
- The gate runs after the existing local validator and immediately before recording/sending, including Gold radar and FX OCR paths.

**Important measurement boundary:** this is a signal-level proxy, not actual broker-account drawdown. Current records do not contain verified fills, position sizes, leverage, contract multipliers, funding, or account equity. Each evaluated signal is therefore treated as equal notional. Do not use this proxy as proof of actual account risk or investor-grade P&L.

### 3. Spread and commission reporting

Configure `RISK_COSTS_JSON` in each bot's local `.env` (never commit live values). Required schema:

```json
{
  "EUR/USD": {
    "spread_price": 0.0001,
    "commission_bps_round_turn": 1.0
  },
  "XAU/USD": {
    "spread_price": 0.30,
    "commission_bps_round_turn": 1.0
  }
}
```

The numbers above are examples only, not broker quotes or recommendations. Replace them with verified broker-specific values.

- `spread_price`: total round-trip spread cost in the symbol's quote-price units.
- `commission_bps_round_turn`: total round-trip commission in basis points of notional.
- Net signal return = direction-adjusted price return − spread cost percentage − round-trip commission percentage.
- A symbol without valid cost settings is blocked; the report marks costs incomplete rather than silently treating costs as zero.
- Reports show gross return, spread cost, commission, net return, and signal-proxy max drawdown.

**Accuracy boundary:** cost arithmetic is deterministic for the values configured, but it is only as accurate as those broker inputs. Fixed per-lot commissions, variable spreads, slippage, execution side, and actual fill prices require execution-level records and are not yet available. This PR does not claim to model them.

### Public-platform benchmark disclosure

For a multi-broker subscription platform, any shared Standard-account cost map is an explicitly **estimated market benchmark**, not a universal broker quote. User-facing net-return reports must disclose that actual costs vary by broker, account type, instrument specification, liquidity, and session. The current signal ledger does not include executable fills, slippage, swaps/financing, or user-specific fees; therefore net returns and drawdown remain estimated signal-level proxies, not verified customer P&L. The benchmark values must be versioned and periodically recalibrated against observed broker data before being presented as performance evidence.

### 4. Product names

- User-facing Gold identity: **Zaqora Gold**
- User-facing FX identity: **Zaqora FX**
- New signal rows use these bot labels; historical aliases remain included when reading the existing ledger.

## Configuration before deployment

Both `.env.example` files document:
- `RISK_MAX_DAILY_DRAWDOWN_PCT=2.0`
- `RISK_COSTS_JSON={}`

An empty cost map intentionally blocks directional signals until broker-calibrated values are supplied for each symbol being traded. Configure the real local `.env` files only after reviewing the PR; do not share or commit them.

## Test plan

1. Fresh closed candles pass; stale, future-dated, missing, malformed, and insufficient candles fail closed.
2. Timeframe-specific age windows are respected.
3. Gross return, spread cost, round-turn commission, net return, and peak-to-trough drawdown use deterministic arithmetic.
4. Missing/invalid cost configuration blocks a symbol, including before the first evaluated trade.
5. Drawdown threshold breach blocks; below-threshold results pass only with complete cost settings.
6. Database errors or missing ledger schema block rather than permit a signal.
7. Both bots apply freshness checks to their LTF/HTF data and apply the risk gate after validation, before signal recording/sending.
8. Branding assertions verify Zaqora Gold and Zaqora FX.
9. Existing regression suite remains green on Python 3.11 and 3.12.

## Explicitly out of scope

- No strategy/indicator/threshold changes.
- No bot restarts, live database migrations, or edits to local secrets.
- No automatic broker order placement.
- No assertion of profitability or real-money account drawdown.
- No merge or deployment without owner review and successful CI.

## Next phase

After this PR is reviewed, the next required foundation for true monetary risk is an execution/fill ledger containing broker, order ID, side, quantity, contract multiplier, bid/ask, fill timestamp, fees, and account-equity snapshots. Only then can the system report account-level P&L and drawdown rather than signal proxies.
