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
- CTRADER_REFRESH_TOKEN: retain securely for token renewal; rotate the access/refresh values when renewed.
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

For Gold/Qawi-specific env files, use --env-file gold_bot/.env or --env-file qawi_bot/.env after placing the cTrader variables in that file. The default request includes H4 and checks for at least 20 returned bars. It prints only symbol IDs, candle counts, latest candle timestamps, latest closes, and tick-volume values; it never prints credentials or OAuth tokens.

A successful symbol lookup does not guarantee that every broker offers the same spelling. The diagnostic resolves the actual symbol name from the authenticated IC Markets account and fails if a requested symbol is missing or ambiguous.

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
- This first integration stage verifies cTrader connectivity and OHLCV history independently. It does not yet switch Gold/Qawi production candle routing away from Twelve Data. That routing must only be enabled after live Demo symbol/bar validation and a separate provider-fallback test pass.
- cTrader trendbar volume is tick volume. It is labeled ctrader_tick_volume; it is not represented as exchange-traded volume.
- cTrader symbol IDs and display names are broker/account specific.
- cTrader documents limits of 5 historical requests per second and 50 non-historical requests per second per connection. This diagnostic serializes requests.

References: https://help.ctrader.com/open-api/ ; https://help.ctrader.com/open-api/account-authentication/ ; https://help.ctrader.com/open-api/symbol-data/
