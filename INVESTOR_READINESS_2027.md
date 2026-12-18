# Trading Bots Pro — 2027 Product & Investor Readiness Roadmap

> Status: planning baseline, 18 December 2026. This document describes work to be completed; it is not a claim that the capabilities, returns, certifications, or investor commitments already exist.

## Product vision

Build a reliable, transparent, risk-first market research and signal platform with two separately operated strategies:
- **Gold** — XAU-focused analysis and signal lifecycle tracking.
- **Qawi FX** — foreign-exchange analysis and signal lifecycle tracking.

The product should earn trust through independently reproducible evidence, operational resilience, clear risk disclosures, and measurable user value—not through profit guarantees or exaggerated AI claims.

## Verified baseline

The repository currently contains two Telegram bots, separate analysis/tracking modules and databases by default, SQLite persistence, recovery of pending signals, bounded signal-evaluation scheduling, API-key-safe error logging, and a pytest suite. The local Termux checkout reported **40 passing tests** on commit `c2bd2fa` on 18 December 2026.

Known limitations that must remain visible:
- The current `ai_validator.py` components are deterministic/local validators, not a connected LLM/AI service.
- A professional historical backtest with realistic execution costs has not yet been demonstrated.
- Existing signal outcome tracking is not proof of executable fills or investor-grade performance. Price timestamps/precision and data-provider limitations must be documented.
- Live Telegram and market-data connectivity must be monitored separately from unit-test results.
- No audited return history, external audit, regulatory authorization, or investor commitment is claimed by this repository.

## Product principles

1. **Risk before signal volume.** Never optimize for the number of alerts at the expense of risk controls.
2. **No silent strategy changes.** Every strategy change must be versioned, reviewed, tested, and compared against a frozen baseline.
3. **No fabricated performance.** Publish all eligible signals, including losses, cancellations, stale-data events, and no-trade periods.
4. **AI is advisory until validated.** AI must not bypass deterministic risk gates or autonomously place trades.
5. **Fail safely.** Stale, incomplete, inconsistent, or unavailable market data must result in no signal or an explicit degraded state.
6. **Security by default.** Secrets stay outside Git; logs and reports must redact credentials and personal data.
7. **Investor claims require evidence.** Label simulated, paper, and live results separately.

## Roadmap and release gates

### Phase 0 — Stabilize the live foundation (Dec 2026–Jan 2027)
- Deploy the current bounded scheduler and security fixes in a controlled restart window.
- Verify both bots independently: process health, Telegram polling, provider errors, database writes, restart recovery, and scheduler backlog.
- Add a health/status snapshot that does not expose tokens, chat IDs, account identifiers, or raw exception URLs.
- Add structured, redacted logs, rotation, uptime checks, and actionable alerts.
- Document configuration, backup/restore, incident response, and rollback procedures.

**Gate:** no production rollout until smoke tests pass, both bots complete an observation period without unexplained crashes, and restore/recovery is tested.

### Phase 1 — Evidence-grade performance measurement (Jan–Feb 2027)
- Define an immutable signal event schema: strategy version, instrument, timeframe, decision timestamp, data timestamp, entry reference, expiry, outcome, and reason for invalidation.
- Preserve a complete append-only signal ledger; never overwrite historical outcomes when a strategy changes.
- Build a reproducible backtest harness with point-in-time data, no look-ahead bias, spread, slippage, fees, latency assumptions, missing-data handling, and realistic execution rules.
- Use chronological train/validation/test splits and walk-forward evaluation. Keep a final untouched holdout period.
- Report trade count, win rate with sample size, expectancy, profit factor, max drawdown, average win/loss, exposure, turnover, and performance by instrument/session/regime.
- Compare against simple baselines and report uncertainty; do not select only favorable periods.

**Gate:** independent reproduction of results from raw event/data exports and a documented methodology review. No public performance claim before this gate.

### Phase 2 — Risk engine and paper trading (Feb–Mar 2027)
- Introduce configurable, centrally enforced limits: maximum concurrent exposure, daily loss stop, drawdown stop, signal frequency limits, stale-data rejection, and cooldowns.
- Keep the risk layer separate from strategy scoring. A signal can be rejected by risk controls even when the strategy score is high.
- Run paper trading with realistic costs and record every intended entry/exit, missed fill, rejection, and outage.
- Add kill switch and safe mode; test restart, duplicate-event, provider outage, and database-lock scenarios.

**Gate:** a predeclared paper-trading observation period, risk-limit tests, and no unresolved critical operational/security defects.

### Phase 3 — Optional AI research assistant (Mar–Apr 2027)
- Only after baseline measurement, add a provider-agnostic, opt-in AI explanation/research service.
- AI may summarize market context, explain a signal, classify news, and flag conflicting evidence.
- AI must return structured, schema-validated outputs with source/time metadata and confidence/uncertainty.
- Deterministic strategy and risk controls remain authoritative. AI cannot invent prices, fabricate sources, change risk limits, or execute orders.
- Add timeouts, retry budgets, caching, cost ceilings, prompt-injection defenses, privacy controls, and a deterministic fallback.
- Run shadow-mode comparisons before exposing AI output to users. Disclose provider, data handling, and cost.

**Gate:** measurable improvement in a predeclared evaluation set, no critical hallucination/security failures, and explicit user opt-in. If not met, keep AI disabled.

### Phase 4 — User and investor product (Apr–Jun 2027)
- Build a read-only performance dashboard with verified, timestamped, downloadable metrics and clear simulated/paper/live labels.
- Add subscription/access controls only after threat modeling, privacy review, and support processes.
- Prepare a bilingual Arabic/English product site, product demo, architecture diagram, risk policy, methodology note, and incident/uptime summary.
- Prepare an investor data room: cap table and ownership records (provided by founders), product roadmap, architecture, security controls, cost model, customer discovery, retention/usage evidence, and independently reproducible performance evidence.
- Conduct jurisdiction-specific legal/compliance review before offering investment products, personalized advice, copy trading, custody, or managing third-party funds.

**Gate:** investor materials reviewed for factual accuracy; no unsupported return claims; legal/compliance review completed for the intended business model and markets.

## Performance reporting standard

Every report must:
- State date range, timezone, instruments, strategy version, sample size, and data source.
- Separate backtest, paper trading, and live execution.
- Include all eligible signals and explain exclusions.
- Show gross and net results with spread, fees, slippage, and assumptions.
- Include drawdown and losing streaks, not only win rate.
- State that historical/simulated performance does not guarantee future results.
- Be reproducible from a versioned export and calculation script.

## Security and operations checklist

- [ ] Rotate any credentials that may have appeared in logs or shared output.
- [ ] Keep `.env`, databases, backups, logs, and user data out of Git.
- [ ] Use least-privilege Telegram administration and separate bot credentials.
- [ ] Redact secrets and personal identifiers in logs and support bundles.
- [ ] Encrypt backups where supported; test restoration regularly.
- [ ] Monitor process liveness, provider latency/errors, scheduler queue depth, and database health.
- [ ] Document incident response, rollback, and safe shutdown.
- [ ] Pin and review dependencies; run automated security/dependency checks.
- [ ] Never connect live brokerage execution without a separate authorization, sandbox tests, and risk review.

## Investor positioning

**Defensible positioning:** “A risk-first, transparent market-signal research platform for gold and FX, built around auditable signal history, disciplined evaluation, and operational reliability.”

Do not claim:
- guaranteed returns, a fixed win rate, or risk-free trading;
- audited or independently verified performance unless it has actually been audited;
- AI-powered decision-making while the AI integration is absent or disabled;
- regulatory approval, client assets, partnerships, or investor commitments that do not exist.

## Immediate next engineering priorities

1. Verify the new scheduler under realistic signal load and restart/recovery conditions.
2. Add an append-only, versioned signal ledger and data-quality metadata without altering existing trading rules.
3. Build a reproducible backtest/evaluation package and test it against synthetic edge cases.
4. Add operational health reporting and safe alerting.
5. Establish paper-trading evidence before any investor-facing performance presentation.

---
*This roadmap is an engineering and product-planning document, not financial, legal, or investment advice.*
