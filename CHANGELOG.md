# Changelog

## 1.1.0
- Separated Gold and Qawi SQLite databases and scoped duplicate suppression by bot.
- Added WAL mode, busy timeout, database indexes, and robust pending-signal recovery.
- Removed process-wide IPv4 DNS monkey-patches.
- Made Telegram admin checks fail-closed and compare Telegram user IDs.
- Added required startup validation for each bot's token, Twelve Data key, and admin ID.
- Ensured signal reports are sent as text even when sticker/photo delivery succeeds.
- Replaced the hard-coded Termux news patcher with a safe deprecated stub.
- Replaced invalid RSS homepage URLs with RSS endpoints and hardened FX calendar cache handling.
- Moved persistent files and caches into each project's own directory.
- Added environment templates, installation instructions, and smoke tests.

## Known limitations
- Live Telegram/Twelve Data connectivity has not been exercised in this build environment.
- AI validator is deterministic input validation, not a Gemini integration.
- OCR requires a separate Tesseract installation on the host machine.
