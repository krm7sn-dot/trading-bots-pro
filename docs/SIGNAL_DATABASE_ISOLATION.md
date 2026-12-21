# Signal database isolation

Gold and Forex must never write signal history to the same SQLite file.

## Supported settings

Configure each engine with its own environment variable:

- Gold: `GOLD_SIGNAL_DB_PATH`
- Forex/Qawi: `QAWI_SIGNAL_DB_PATH`

If an engine-specific path is not set, the tracker uses its own default:

- `gold_bot/data/signals.sqlite3`
- `qawi_bot/data/signals.sqlite3`

The legacy generic `SIGNAL_DB_PATH` is intentionally ignored by both trackers. It is process-wide and cannot safely identify which engine owns the database. Update old configuration files to the engine-specific names; the tracked `.env.example` files show the supported keys.

## Existing database files

This change does not migrate, rename, copy, delete, or open an existing legacy database. In particular, a file previously configured through `SIGNAL_DB_PATH` may contain history from either or both engines. Keep it unchanged until its ownership and any required backup or migration have been reviewed separately.

The unified application continues to validate that the resolved Gold and Forex database paths are different before accepting the engines.
