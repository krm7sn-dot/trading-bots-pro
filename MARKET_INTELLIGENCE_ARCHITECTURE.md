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


## Trading methodology context (implemented)

Both Gold and Forex market snapshots now attach bounded, deterministic notes from independent research lenses: price action, Dow-style structure context, ICT/SMC liquidity context, trend-following EMA alignment, and a limited Wyckoff range/volume context. Elliott-wave output is explicitly marked unavailable rather than inventing a wave count. These notes are descriptive evidence for Gemini and the user; they are not votes, entry signals, or strategy weights. Missing real volume is disclosed, not synthesized. The final technical signal and existing risk gates remain authoritative.

## News and calendar handling

RSS headlines remain source-labelled and timestamp-checked before entering the AI snapshot. Economic-calendar events are filtered to the currencies relevant to the instrument and bounded to the surrounding event window. Headline text is untrusted input; a headline alone cannot establish causality or a market direction. When feed freshness or candle freshness cannot be established, the AI layer must be skipped or clearly report limited evidence.


## Five deterministic methodology lenses (expanded)

- **Price action:** closed-candle rejection, breakout and follow-through context.
- **ICT / SMC:** confirmed swing structure, candidate BOS/CHOCH, liquidity sweeps and three-candle FVG context. Candidate labels are not entry signals.
- **Wyckoff:** bounded range location and possible Spring/Upthrust; volume confirmation is withheld unless every examined bar explicitly declares a real-volume source.
- **Trend and momentum:** EMA alignment and bounded RSI context from closed candles.
- **Volume Profile:** POC and approximate 70% value area only when all included bars carry explicitly identified real volume. Synthetic or unlabelled volume is rejected.

All five lenses are descriptive-only and are displayed in Arabic for Gold and non-OTC Forex reports. They do not vote, change CALL/PUT/WAIT, modify the existing Gold 2.4 / Forex 2.2 thresholds, or bypass H4/D1 and risk gates.

## News provenance and time handling

RSS records retain publisher domain, article URL when supplied, publication/fetch timestamps, and a bounded topic label (including geopolitics, central banks, inflation, employment, commodities and FX). Cross-feed duplicates are collapsed by canonical URL or normalized title. AI snapshots label this as headline-only evidence: article bodies are not fetched, headline sentiment is not treated as fact, and a headline alone cannot establish causality. Economic events include Baghdad-local timestamps. Expired or future-inconsistent headlines remain excluded.

## Safety and rollout

Gemini remains disabled unless the existing AI shadow setting is explicitly enabled. Deterministic school context and cached news/calendar metadata can still be included in Arabic signal reports without a Gemini request. All network/provider access remains outside the deterministic methodology module; offline tests use fixtures. No signal thresholds, weights, sizing, stops, targets, or risk decisions are modified.
