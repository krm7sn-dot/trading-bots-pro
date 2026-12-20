# Operations Runbook

This runbook applies to the standalone Gold and Qawi Forex Telegram applications. It does not authorize live brokerage execution.

## Safe defaults and release gates

- `UNIFIED_DRY_RUN=1` is the default. In this mode standalone applications exit before Telegram polling, tracker startup, or the Outbox worker.
- Keep `GOLD_AUTO_SCANNER_ENABLED=0` and `GOLD_BROADCAST_ENABLED=0` until the scanner and subscriber list have been reviewed separately.
- Directional signals fail closed when required risk costs are missing or invalid. The templates intentionally leave risk-cost settings empty; do not copy guessed costs into production.
- For every required symbol, configure the correct `spread_price` and `commission_bps_round_turn` from the actual broker/account terms. Gold requires XAU/USD; Forex requires every supported symbol used by its risk gate.
- CI success verifies dependency consistency, compiles all Python sources, and runs mocked tests on Python 3.10–3.14 (3.13 included). It does not prove Telegram credentials, provider connectivity, market-data quality, or live execution.

Do not change `UNIFIED_DRY_RUN` to `0` until configuration, risk costs, backup/restore, and private-chat smoke checks are complete and an operator has explicitly approved live Telegram connectivity.

## Admin health checks

Send `/health` from the configured administrator account in either the standalone Gold/Forex bot or the unified Telegram application. In unified mode it reports the selected engine, or both engines if none is selected.

The report contains:
- Runtime mode and SQLite quick-check status.
- Outbox pending, inflight, delivered, and dead-letter counts.
- Age of the oldest pending/inflight delivery.
- Outbox worker state.
- Risk-configuration readiness and a sanitized reason when directional signals are blocked.

The report intentionally excludes Telegram chat IDs, message payloads, idempotency keys, tokens, local database paths, and raw exception text.

Use `/stats` for signal outcome summaries. Signal outcome tracking is not a broker fill ledger or proof of executable trading performance.

## Outbox delivery behavior

- Signal persistence and recipient delivery intents are committed in one SQLite transaction.
- The running standalone application drains a bounded batch after enqueue and runs a lifecycle-managed worker to retry due deliveries and recover expired leases.
- Dispatchers renew every still-owned lease while a batch is being sent, preventing slow Telegram sends or later items in a sequential batch from expiring and being claimed by another worker. Expired leases cannot be revived by a stale owner.
- Failed text deliveries use exponential retry and eventually enter the dead-letter state after the configured attempt limit.
- Delivery is **at least once**, not exactly once. If Telegram accepts a message and the process crashes before the local acknowledgement commits, the message can be sent again after recovery.
- Review the `/health` pending and dead counts. Do not delete or edit Outbox rows manually while the bot is running.

## Database locations

By default, standalone databases are separate:
- Gold: `gold_bot/data/signals.sqlite3`
- Qawi Forex: `qawi_bot/data/signals.sqlite3`

The effective path can be overridden with `GOLD_SIGNAL_DB_PATH`, `QAWI_SIGNAL_DB_PATH`, or, in standalone mode, `SIGNAL_DB_PATH`. In unified mode the engine-specific paths are used. Back up the actual configured paths, not just the defaults.

The signal ledger and delivery Outbox share the same database file, so backing up that SQLite database preserves both.

The Docker Compose deployment also stores Gold stickers, subscriber IDs and uploaded images, plus Forex stickers and OTC close data, beneath the corresponding data/runtime directories. These paths are inside the existing named data volumes and survive container recreation. Standalone local deployments default to the traditional per-bot project directories; optional GOLD_RUNTIME_DATA_DIR and QAWI_RUNTIME_DATA_DIR settings can relocate them.

SQLite's online backup API does not include these separate runtime files. Back them up separately: preserve the complete Gold runtime directory and Forex runtime directory, including the images subdirectory. In Docker Compose, back up the contents of each named data volume (or use a stopped-container volume backup procedure) so the database and runtime state are captured together. Restore the runtime directories to their configured paths before restarting the application.

## Backup

Use SQLite's online backup API. It produces a consistent standalone backup and avoids copying a live database's WAL sidecars as if they were a complete database.

Example for Gold (replace the source path if `GOLD_SIGNAL_DB_PATH` is configured):

```powershell
py -c "import sqlite3; src=sqlite3.connect(r'gold_bot/data/signals.sqlite3'); dst=sqlite3.connect(r'gold_bot/data/signals.backup.sqlite3'); src.backup(dst); dst.close(); src.close()"
```

Example for Qawi Forex:

```powershell
py -c "import sqlite3; src=sqlite3.connect(r'qawi_bot/data/signals.sqlite3'); dst=sqlite3.connect(r'qawi_bot/data/signals.backup.sqlite3'); src.backup(dst); dst.close(); src.close()"
```

Store backups outside the repository in a protected location. They may contain signal reports and Telegram delivery payloads; apply access controls and encryption appropriate to that data. Never commit databases or backups to Git.

## Verify a backup

Run SQLite quick_check against the backup:

```powershell
py -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(c.execute('PRAGMA quick_check').fetchone()[0]); c.close()" "gold_bot/data/signals.backup.sqlite3"
```

Expected output: `ok`. Repeat with the Qawi backup path.

A successful quick_check proves database structural integrity only; it does not prove that Telegram can deliver queued messages or that market data is current.

## Export the append-only signal ledger

Use the read-only exporter when preparing a reproducible research dataset:

```powershell
py -m tools.export_signal_ledger --db "gold_bot/data/signals.sqlite3" --output "exports/gold-events.csv" --bot "Zaqora Gold"
```

For Forex, use the Qawi database path and the bot name recorded in its signal events. The optional `--since` and `--until` filters are UTC epoch seconds; since is inclusive and until is exclusive. Use `--overwrite` only when replacing an existing export intentionally.

The exporter opens SQLite in read-only mode, orders events by event time and event ID, and exports recorded/evaluated event rows. The CSV is raw signal history, not an execution/fill ledger, a backtest, or proof of profitability. Store exports outside Git and protect them as operational data.
- Text cells beginning with spreadsheet formula characters are prefixed with an apostrophe during CSV export to reduce formula-injection risk when opening the file in spreadsheet software.

## Restore procedure

1. Stop the relevant bot application cleanly and confirm its process has exited.
2. Preserve the current database under a new filename before replacing anything.
3. Copy the verified backup to the exact configured database path.
4. Run `PRAGMA quick_check` against the restored database and require `ok`.
5. Start in dry-run mode first and inspect local logs and database health.
6. Only after explicit operational approval, enable Telegram polling. The Outbox worker starts with the standalone application lifecycle when the dry-run safety gate is disabled.

Do not restore a backup over a running bot. Restoring an older Outbox state can cause messages that were already delivered after the backup to be delivered again; this is another reason delivery is at-least-once.

## Incident response

- **Database health error:** stop the bot, preserve the database and logs, and restore only from a verified backup after investigating the cause.
- **Pending count rising:** inspect provider availability and sanitized application logs. Do not delete pending rows to make the count look healthy.
- **Dead-letter count rising:** identify the delivery failure class from logs, fix the underlying issue, and review the affected messages before any manual replay process is designed.
- **Risk configuration invalid:** keep directional signals blocked. Obtain actual broker costs and validate them; never invent values to clear the gate.
- **Stale or incomplete market data:** do not bypass freshness checks or substitute close-only OTC values for OHLC candles.
- **Credential exposure:** rotate the affected credential at its provider and update the local secret store. Do not paste the credential into issues, logs, or chat.

## What this runbook does not claim

- It does not prove profitability, broker execution, regulatory approval, or investor-grade performance.
- It does not make Telegram delivery exactly once.
- It does not start bots, polling, workers, market-data requests, or live trading during CI.
