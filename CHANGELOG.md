# Changelog

## 2026-12-22 — Gold-only repository

- Extracted the standalone Zaqora Gold bot into this repository; Forex/Qawi and the shared runtime now live outside this project.
- Removed obsolete dual-bot backups, migration utilities, tests, deployment guides, and patch scripts.
- Kept Gold risk, signal persistence, provider safety gates, and read-only cTrader diagnostics.
- Added Gold-only admin-mode regression coverage to the Python 3.11–3.13 CI matrix.
- Kept scanner, broadcast, and AI shadow features disabled by default.
- No live Telegram polling, market-provider request, or trading action is started by CI.

## Earlier reliability work

- Added SQLite WAL mode, busy timeouts, indexes, and pending-signal recovery.
- Made Telegram administrator checks fail closed and compare numeric Telegram user IDs.
- Added atomic writes for runtime JSON data.
- Hardened risk validation, signal tracking, and provider response handling.
- Added environment templates, installation instructions, and offline regression tests.

## Known limitations

- Live Telegram and Twelve Data connectivity are not part of automated tests.
- cTrader remains a separate Demo/read-only diagnostic; it is not the production candle provider.
- OCR requires a separate Tesseract installation on the host machine.
