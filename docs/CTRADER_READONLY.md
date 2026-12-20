# cTrader Open API — Demo read-only setup

This integration uses Spotware's official Python SDK and the cTrader **Demo** protobuf endpoint. The diagnostic authenticates the application/account, lists broker symbols, and requests historical trendbars. It contains no order, position mutation, or trade-execution request.

## Environment variables

Set these in the local .env file (never commit a real .env):

~~~dotenv
CTRADER_ENV=demo
CTRADER_READ_ONLY=1
CTRADER_CLIENT_ID=
CTRADER_CLIENT_SECRET=
CTRADER_ACCESS_TOKEN=
CTRADER_REFRESH_TOKEN=
CTRADER_ACCOUNT_ID=
~~~

- CTRADER_CLIENT_ID and CTRADER_CLIENT_SECRET: cTrader Open API application credentials.
- CTRADER_ACCESS_TOKEN: OAuth access token returned after account authorization.
- CTRADER_REFRESH_TOKEN: required for automatic recovery from an expired/invalid access token. cTrader rotates both tokens on refresh.
- CTRADER_ACCOUNT_ID: cTID trader account ID (not the broker-facing account number).
- CTRADER_ENV is deliberately restricted to demo; CTRADER_READ_ONLY must be enabled.

The account must have been authorized for the application. The redirect URI used during OAuth must exactly match one registered in the cTrader application. Do not paste credentials or tokens into chat, source code, logs, or GitHub issues.

## Install

~~~powershell
py -m pip install -r requirements.txt
~~~

The project requirements include Spotware's ctrader-open-api SDK.

## Read-only smoke test

From the repository root, with the intended .env populated:

~~~powershell
py -m tools.ctrader_readonly_diagnostics --live --confirm-read-only --env-file .env --symbols XAUUSD EURUSD --periods M1 M5 M15 M30 H1 H4 --count 60
~~~

For Gold/Qawi-specific env files, use --env-file gold_bot/.env or --env-file qawi_bot/.env after placing the cTrader variables in that file. The default request includes H4 and checks for at least 20 returned bars. It prints symbol IDs, candle counts, latest candle timestamps, latest closes, tick volume, freshness status, and history-gap diagnostics. It never prints credentials or OAuth tokens.

### Freshness and history quality

- cTrader trendbar timestamps represent the **start** of the candle interval. Freshness is evaluated against the expected interval close, with a minimum 120-second grace and a two-period age allowance.
- Each timeframe reports `FRESH`, `STALE`, `FUTURE`, `MARKET_CLOSED`, or `INSUFFICIENT`, plus expected close, age, count deficit, and detected missing intervals.
- Each timeframe also reports an independent `history_quality`: `COMPLETE` means the requested candle count was returned with no detected gaps; `GAPPED` means the requested count was returned but one or more missing intervals were detected; `SHORT` means fewer than the requested count (or the minimum usable history) was returned. When both a count deficit and gaps exist, `SHORT` takes precedence; the gap details remain available in `missing_bars` and `gaps`.
- Freshness and history quality are separate dimensions: a timeframe can be `FRESH` and still be `SHORT` or `GAPPED`. Neither label alone authorizes a trading signal.
- `MARKET_CLOSED` is a generic weekend heuristic (Friday 21:00 UTC through Sunday 21:00 UTC), **not** a broker-specific trading-hours or holiday calendar. Treat it as an informational classification, not proof that the broker's instrument is closed. Holidays and symbol-specific sessions can require separate calendars.
- Gaps are reported as possible missing intervals. Weekends are excluded, but broker holidays, illiquid periods, and symbols with no incoming ticks can still produce legitimate gaps. cTrader only creates trendbars when ticks arrive.
- A successful connection or `FRESH` classification does not itself authorize a trading signal. Gold/Qawi must retain their independent provider-quality and risk gates.

### Automatic OAuth token renewal

If account authentication returns one of the recognized invalid/expired access-token errors and `CTRADER_REFRESH_TOKEN` is present, the diagnostic calls Spotware's documented `https://openapi.ctrader.com/apps/token` refresh endpoint over HTTPS. It then retries account authentication once using the new access token.

Spotware invalidates the previous access/refresh pair when rotating tokens. The diagnostic therefore atomically updates `CTRADER_ACCESS_TOKEN` and `CTRADER_REFRESH_TOKEN` in the selected existing `--env-file` and updates the current process environment. Keep that file private and backed up securely. If the env file cannot be updated, the output reports `tokens_persisted_to_env_file: false`; manually replace both values securely before the next run. If refresh credentials are missing or rejected, the diagnostic fails closed and does not print tokens.

Token renewal is only attempted after a recognized account-auth token error; it does not run on every diagnostic invocation. It does not change account ID, environment, or permissions.

A successful symbol lookup does not guarantee that every broker offers the same spelling. The diagnostic resolves the actual symbol name from the authenticated account and fails if a requested symbol is missing or ambiguous.

## GitHub Actions secrets

If a future protected workflow needs cTrader access, add these repository Actions secrets manually under Settings → Secrets and variables → Actions:

- CTRADER_CLIENT_ID
- CTRADER_CLIENT_SECRET
- CTRADER_ACCESS_TOKEN
- CTRADER_REFRESH_TOKEN
- CTRADER_ACCOUNT_ID

The non-secret flags CTRADER_ENV=demo and CTRADER_READ_ONLY=1 belong in workflow variables or deployment environment, not secrets. Current CI tests do not need credentials and must remain fully mocked/offline. Do not add cTrader credentials to GitHub Actions merely to run unit tests.

## Important limitations

- cTrader's Python SDK is asynchronous (Twisted); this command runs as a separate diagnostic process and does not start either Telegram bot.
- This stage verifies cTrader connectivity and OHLCV history independently. It does not switch Gold/Qawi production candle routing away from Twelve Data. Provider integration requires a separate change and provider-fallback tests.
- cTrader trendbar volume is tick volume. It is labeled `ctrader_tick_volume`; it is not represented as exchange-traded volume.
- cTrader symbol IDs and display names are broker/account specific.
- cTrader documents limits of 5 historical requests per second and 50 non-historical requests per second per connection. This diagnostic serializes requests.

References:
- [Spotware app and account authentication](https://help.ctrader.com/open-api/account-authentication/)
- [Spotware Open API messages](https://help.ctrader.com/open-api/messages/)
- [Spotware Open API FAQ](https://help.ctrader.com/open-api/faq/)
