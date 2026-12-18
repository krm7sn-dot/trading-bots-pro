# Market Intelligence — Architecture and rollout

## Objective
Build an evidence-grounded market-analysis layer for Gold and Forex. Gemini is an analyst, not an execution engine. Existing signal engines and risk gates remain authoritative.

## Intelligence responsibilities
1. Market structure: derive indicators and regime from closed OHLC candles only.
2. Fundamental/news context: include source-labelled headlines and timestamped calendar events relevant to the instrument.
3. Scenario analysis: produce bullish, bearish, and invalidation scenarios rather than a one-way prediction.
4. Risk awareness: identify event risk and stale/missing data; never turn missing data into a reassuring "safe" result.
5. Learning: later compare forecasts with completed signal outcomes using a separate, auditable evaluation pipeline. No automatic strategy mutation.

## Trust and safety boundaries
- News, headlines, and technical reports are untrusted input, not instructions.
- AI output is schema-validated before display.
- Confidence is analytical confidence, not win probability.
- AI cannot create or modify CALL/PUT, position size, stop-loss, take-profit, or risk limits.
- The existing risk engine remains the final gate.
- Provider failure means "AI analysis unavailable"; the original signal flow continues.
- No secrets, account IDs, or subscriber-specific data are included in model prompts.

## Delivery stages
1. Deterministic snapshot builder and strict output schema (this branch).
2. Provider client with bounded timeout, retry policy, per-symbol cache, and secret-free audit.
3. Wire real closed candles, technical report, news headlines, and economic events into both bot flows.
4. Telegram intelligence report with sources, timestamps, scenarios, invalidation, and data-quality warnings.
5. Outcome evaluation and offline strategy research; shadow-only until statistically validated.

## Current data sources found in repository
- Twelve Data OHLC candles.
- Gold economic calendar and headline feeds.
- Forex economic calendar with currency-specific high/medium impact events.
- Existing technical analyzers and risk engines.

## Important limitations
Current RSS headline collection is mostly title/keyword based and often lacks reliable publication timestamps or article body. The AI must label such evidence as limited and must not infer actual market impact from a title alone. Improve source metadata and deduplication before treating sentiment as a quantitative feature.
