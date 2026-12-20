"""Export the append-only signal event ledger without mutating its database.

The CSV is a source-data export, not an execution/fill ledger or a backtest.
"""
from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Iterable


SPREADSHEET_TEXT_COLUMNS = frozenset({
    "event_type", "bot", "symbol", "tf", "direction", "result", "reason",
})


def _spreadsheet_safe_value(column: str, value):
    """Neutralize formula-leading untrusted text before spreadsheet CSV use."""
    if column not in SPREADSHEET_TEXT_COLUMNS or not isinstance(value, str):
        return value
    if value.lstrip(" \\t\\r\\n").startswith(("=", "+", "-", "@")) or value.startswith(("\\t", "\\r", "\\n")):
        return "'" + value
    return value


EVENT_COLUMNS = (
    "event_id", "signal_id", "event_type", "event_ts", "quote_ts",
    "decision_ts", "bot", "symbol", "tf", "direction", "entry_price",
    "exit_price", "result", "reason",
)


def export_signal_ledger(
    db_path: str | Path,
    output_path: str | Path,
    *,
    bots: Iterable[str] = (),
    since: int | None = None,
    until: int | None = None,
    overwrite: bool = False,
) -> int:
    """Write ordered event rows to CSV using a read-only SQLite connection.

    since is inclusive and until is exclusive; both are UTC epoch seconds.
    Returns the number of exported events.
    """
    database = Path(db_path).expanduser().resolve()
    output = Path(output_path).expanduser().resolve()
    if database == output:
        raise ValueError("output path must differ from database path")
    if since is not None and since < 0:
        raise ValueError("since must be a non-negative epoch timestamp")
    if until is not None and until < 0:
        raise ValueError("until must be a non-negative epoch timestamp")
    if since is not None and until is not None and since > until:
        raise ValueError("since must not be later than until")
    if output.exists() and not overwrite:
        raise FileExistsError("output already exists; pass overwrite=True to replace it")

    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.", suffix=".tmp", dir=str(output.parent)
    )
    os.close(fd)
    temporary = Path(temporary_name)
    count = 0
    try:
        uri = database.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA busy_timeout=5000")
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='signal_events'"
            ).fetchone()
            if exists is None:
                raise ValueError("signal_events ledger table is not present")
            actual_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(signal_events)")
            }
            missing = set(EVENT_COLUMNS) - actual_columns
            if missing:
                raise ValueError("signal_events schema is missing required columns")

            clauses = []
            parameters: list[object] = []
            if since is not None:
                clauses.append("event_ts >= ?")
                parameters.append(int(since))
            if until is not None:
                clauses.append("event_ts < ?")
                parameters.append(int(until))
            bot_list = tuple(str(bot) for bot in bots if str(bot))
            if bot_list:
                clauses.append("bot IN (" + ",".join("?" for _ in bot_list) + ")")
                parameters.extend(bot_list)
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            query = (
                "SELECT " + ", ".join(EVENT_COLUMNS)
                + " FROM signal_events" + where
                + " ORDER BY event_ts, event_id"
            )
            cursor = connection.execute(query, parameters)
            with temporary.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=EVENT_COLUMNS)
                writer.writeheader()
                for row in cursor:
                    writer.writerow({
                        column: _spreadsheet_safe_value(column, row[column])
                        for column in EVENT_COLUMNS
                    })
                    count += 1

        if output.exists() and not overwrite:
            raise FileExistsError("output already exists; pass overwrite=True to replace it")
        os.replace(temporary, output)
        return count
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Export append-only signal_events to CSV. This is raw signal history, "
            "not a broker fill ledger, backtest, or profitability report."
        )
    )
    parser.add_argument("--db", required=True, help="Path to the SQLite signal database")
    parser.add_argument("--output", required=True, help="Destination CSV path")
    parser.add_argument("--bot", action="append", default=[], help="Filter by bot name; repeatable")
    parser.add_argument("--since", type=int, help="Inclusive UTC epoch seconds")
    parser.add_argument("--until", type=int, help="Exclusive UTC epoch seconds")
    parser.add_argument("--overwrite", action="store_true", help="Replace an existing output CSV")
    args = parser.parse_args()
    try:
        count = export_signal_ledger(
            args.db,
            args.output,
            bots=args.bot,
            since=args.since,
            until=args.until,
            overwrite=args.overwrite,
        )
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.error(str(exc))
    print(f"Exported {count} signal events to {Path(args.output)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
