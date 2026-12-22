# ADMIN_COMMANDS_ONLY

## Purpose

`ADMIN_COMMANDS_ONLY=1` starts a restricted Telegram command interface for
the standalone Zaqora Gold bot. It is intended for administrative status
checks only, not for market analysis or signal delivery.

## Required settings

Set both:

- `ADMIN_COMMANDS_ONLY=1`
- `UNIFIED_DRY_RUN=1`

A positive numeric `ADMIN_ID` and `GOLD_BOT_TOKEN` are also required.
A Twelve Data API key is not required in this mode.

The mode refuses to start if `UNIFIED_DRY_RUN` is disabled. The dedicated
`SafetyGate.require_admin_polling` exception permits Telegram polling only
when this mode is explicitly enabled and dry-run remains enabled. Telegram
polling necessarily connects to Telegram to receive updates; it does not enable
market-data, calendar, image, or AI providers.

## Allowed Telegram commands

Only the configured `ADMIN_ID` may use:

- `/start`
- `/health`
- `/stats`

Unauthorized users receive an explicit denial. Other commands are rejected.
The application does not register callback-query, photo, sticker, or free-text
handlers in this mode. The start response has no analysis keyboard.

## Disabled behavior

While active, the Gold bot:

- Does not start signal trackers, outbox workers, scanners, or broadcast tasks.
- Does not run market analysis or signal generation.
- Does not accept analysis buttons, photos, or stickers.
- Does not invoke Gemini shadow analysis.
- Does not persist or dispatch signals or trades.

The `/health` and `/stats` commands are limited to local operational and
historical read paths. They do not request live quotes or write signal rows.

## Windows PowerShell startup

From the repository root, with the private Gold environment configured:

```powershell
$env:ADMIN_COMMANDS_ONLY = "1"
$env:UNIFIED_DRY_RUN = "1"
py -m gold_bot.gold_bot
```

This starts Telegram polling for the restricted admin interface only. It does
not start live market-data access or trading. Do not set
`UNIFIED_DRY_RUN=0` while this mode is active.

## Tests

`tests/test_admin_commands_only.py` uses fake application/update objects and
direct async handler calls. It does not call real `run_polling`, connect to
Telegram, or invoke external providers.
