# Legacy signal history migration

The standalone trackers now use separate Gold and Forex SQLite files. A legacy
`SIGNAL_DB_PATH` database may contain records from both engines and must not be
copied wholesale into either destination.

## Ownership map

The migration tool uses this explicit historical ownership map:

- Gold: `Zaqora`, `Zaqora_Radar`
- Forex: `Marshal.Bot`

Unknown bot names, orphaned events or evaluation claims, mismatched event ownership, missing schema
columns, corrupt source databases, or existing destination files block migration.

## Safe workflow

1. Stop both bots and any process that may write to the legacy database.
2. Keep the original legacy database in place.
3. Run the preview from the repository root:

   ```bash
   .venv/bin/python -m tools.migrate_legacy_signal_history
   ```

   Preview is read-only. It does not create destination files or a backup.
4. Review the counts and ownership in the JSON output. Expected current history
   is 13 Gold signals and 1 Forex signal, with events partitioned by signal ID.
5. Only after reviewing the preview and confirming both destination paths are
   correct, run the explicit write mode:

   ```bash
   .venv/bin/python -m tools.migrate_legacy_signal_history --apply
   ```

   Write mode creates a timestamped SQLite backup beside the source using the
   SQLite backup API, then creates the two destinations. Existing destinations
   are never overwritten. Signal IDs, event IDs, event timestamps, and claim
   rows are preserved. Importing historical rows does not synthesize new
   `SIGNAL_RECORDED` events.
6. Check the reported counts and integrity results. Keep the backup and original
   legacy database until the migrated history has been independently verified.

The tool does not start bots, poll Telegram, contact market-data providers, or
evaluate pending signals. The migration is intentionally separate from bot
startup. Do not start either bot until the preview and, if approved, the
migration have been reviewed.
