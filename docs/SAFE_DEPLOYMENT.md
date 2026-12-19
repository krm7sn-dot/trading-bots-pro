# Safe deployment and dry-run guide

## Unified dry-run mode

Set `UNIFIED_DRY_RUN=1` in the private root `.env` file before invoking the unified application.

In this mode:

- configuration and required credentials are validated;
- the unified Telegram application object may be built for configuration checks;
- Gold and Forex lifecycle hooks are not started;
- tracker schedulers and the Gold automatic scanner are not started;
- Telegram polling is not started;
- the process exits without sending Telegram messages or contacting market-data / Gemini providers.

The standalone Gold and Forex entry points also honor `UNIFIED_DRY_RUN` and return before starting polling. Invalid boolean values fail closed.

Set `UNIFIED_DRY_RUN=0` only when a live Telegram polling session has been separately approved. Dry-run is a startup safety mode, not a simulator for invoking individual engine handlers or provider functions directly.

## Docker

The image uses Python 3.12, installs the Python requirements and the Tesseract OCR system package used by Forex image-pair detection, runs as an unprivileged user, and defaults to `UNIFIED_DRY_RUN=1`. The Compose file uses a private `.env` file and separate named volumes for Gold and Forex SQLite data.

1. Copy `.env.example` to `.env` and populate required values privately.
2. Keep `UNIFIED_DRY_RUN=1` for a configuration-only container check.
3. Do not set `UNIFIED_DRY_RUN=0` until live polling has been explicitly approved.
4. Never bake `.env`, API keys, or Telegram tokens into the image.

## SQLite lifecycle

Tracker database operations use a dedicated connection context that commits or rolls back the transaction and always closes the SQLite connection. Gold and Forex retain independent database paths in unified mode.

## Dependency and CI checks

CI runs the test suite on Python 3.10, 3.11, 3.12, and 3.14 and executes `python -m pip check` after dependency installation.
