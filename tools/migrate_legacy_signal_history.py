from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

SIGNAL_COLUMNS = (
    "id", "ts", "bot", "symbol", "tf", "direction", "entry_price",
    "exit_price", "result", "reason", "decision_ts",
)
EVENT_COLUMNS = (
    "event_id", "signal_id", "event_type", "event_ts", "quote_ts",
    "decision_ts", "bot", "symbol", "tf", "direction", "entry_price",
    "exit_price", "result", "reason",
)
CLAIM_COLUMNS = ("signal_id", "owner", "lease_until")
BOT_OWNERS = {
    "gold": ("Zaqora", "Zaqora_Radar"),
    "forex": ("Marshal.Bot",),
}


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _read_source(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise ValueError(f"Source database does not exist: {path}")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.execute("PRAGMA query_only=ON")
    integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
    if integrity != "ok":
        conn.close()
        raise ValueError(f"Source database integrity check failed: {integrity}")
    tables = _table_names(conn)
    required = {"signals", "signal_events", "signal_evaluation_claims"}
    if not required.issubset(tables):
        conn.close()
        raise ValueError(f"Source database is missing tables: {sorted(required - tables)}")
    for table, required_columns in (
        ("signals", SIGNAL_COLUMNS),
        ("signal_events", EVENT_COLUMNS),
        ("signal_evaluation_claims", CLAIM_COLUMNS),
    ):
        missing = set(required_columns) - _columns(conn, table)
        if missing:
            conn.close()
            raise ValueError(f"Source table {table} is missing columns: {sorted(missing)}")
    return conn


def _target_is_empty(path: Path) -> bool:
    if path.exists():
        raise ValueError(f"Refusing to overwrite existing target database: {path}")
    return True


def _selected_rows(conn: sqlite3.Connection, bots: tuple[str, ...]) -> list[tuple]:
    marks = ",".join("?" for _ in bots)
    return conn.execute(
        f"SELECT {','.join(SIGNAL_COLUMNS)} FROM signals WHERE bot IN ({marks}) ORDER BY id",
        bots,
    ).fetchall()


def _event_rows(conn: sqlite3.Connection, signal_ids: list[int]) -> list[tuple]:
    if not signal_ids:
        return []
    marks = ",".join("?" for _ in signal_ids)
    return conn.execute(
        f"SELECT {','.join(EVENT_COLUMNS)} FROM signal_events "
        f"WHERE signal_id IN ({marks}) ORDER BY event_id",
        signal_ids,
    ).fetchall()


def _claim_rows(conn: sqlite3.Connection, signal_ids: list[int]) -> list[tuple]:
    if not signal_ids:
        return []
    marks = ",".join("?" for _ in signal_ids)
    return conn.execute(
        f"SELECT {','.join(CLAIM_COLUMNS)} FROM signal_evaluation_claims "
        f"WHERE signal_id IN ({marks}) ORDER BY signal_id",
        signal_ids,
    ).fetchall()


def _create_target_schema(conn: sqlite3.Connection) -> None:
    # Deliberately create the base schema without signal triggers: importing a
    # historical signal must not synthesize a new SIGNAL_RECORDED event.
    conn.execute(
        """CREATE TABLE signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, bot TEXT,
            symbol TEXT, tf TEXT, direction TEXT, entry_price REAL,
            exit_price REAL, result TEXT, reason TEXT, decision_ts INTEGER
        )"""
    )
    conn.execute(
        """CREATE TABLE signal_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            signal_id INTEGER NOT NULL, event_type TEXT NOT NULL,
            event_ts INTEGER NOT NULL, quote_ts INTEGER, decision_ts INTEGER,
            bot TEXT, symbol TEXT, tf TEXT, direction TEXT,
            entry_price REAL, exit_price REAL, result TEXT, reason TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE signal_evaluation_claims (
            signal_id INTEGER PRIMARY KEY, owner TEXT NOT NULL,
            lease_until INTEGER NOT NULL
        )"""
    )
    conn.execute(
        "CREATE INDEX idx_signal_events_signal_time "
        "ON signal_events(signal_id, event_ts, event_id)"
    )
    conn.execute(
        "CREATE INDEX idx_signals_bot_recent "
        "ON signals(bot, symbol, tf, direction, ts)"
    )
    conn.execute("CREATE INDEX idx_signals_pending ON signals(result, ts)")


def _insert_rows(conn: sqlite3.Connection, table: str, columns: tuple[str, ...], rows: list[tuple]) -> None:
    if not rows:
        return
    marks = ",".join("?" for _ in columns)
    conn.executemany(
        f"INSERT INTO {table} ({','.join(columns)}) VALUES ({marks})",
        rows,
    )


def build_plan(source: Path, gold_target: Path, forex_target: Path) -> dict:
    source = source.expanduser().resolve()
    gold_target = gold_target.expanduser().resolve()
    forex_target = forex_target.expanduser().resolve()
    if source in (gold_target, forex_target) or gold_target == forex_target:
        raise ValueError("Source and target database paths must all be different.")
    _target_is_empty(gold_target)
    _target_is_empty(forex_target)
    conn = _read_source(source)
    try:
        plan = {"source": str(source), "targets": {}}
        assigned_ids: set[int] = set()
        for engine, bots, target in (
            ("gold", BOT_OWNERS["gold"], gold_target),
            ("forex", BOT_OWNERS["forex"], forex_target),
        ):
            signals = _selected_rows(conn, bots)
            ids = [int(row[0]) for row in signals]
            if assigned_ids.intersection(ids):
                raise ValueError("A signal was assigned to more than one engine.")
            assigned_ids.update(ids)
            events = _event_rows(conn, ids)
            claims = _claim_rows(conn, ids)
            if any(int(row[1]) not in set(ids) for row in events):
                raise ValueError(f"Found an event without an owned {engine} signal.")
            expected_bots = set(bots)
            if any(row[6] not in expected_bots for row in events):
                raise ValueError(f"Found an event with mismatched bot ownership for {engine}.")
            plan["targets"][engine] = {
                "path": str(target),
                "bots": list(bots),
                "signals": len(signals),
                "events": len(events),
                "claims": len(claims),
                "signal_ids": ids,
            }
        all_known_bots = set(BOT_OWNERS["gold"] + BOT_OWNERS["forex"])
        unknown = conn.execute(
            "SELECT bot, COUNT(*) FROM signals WHERE bot IS NULL OR bot NOT IN (?, ?, ?) "
            "GROUP BY bot ORDER BY bot",
            tuple(BOT_OWNERS["gold"] + BOT_OWNERS["forex"]),
        ).fetchall()
        plan["unassigned_signals"] = [
            {"bot": row[0], "count": row[1]} for row in unknown
        ]
        known_bot_params = tuple(BOT_OWNERS["gold"] + BOT_OWNERS["forex"])
        plan["unassigned_event_count"] = conn.execute(
            "SELECT COUNT(*) FROM signal_events WHERE signal_id NOT IN "
            "(SELECT id FROM signals WHERE bot IN (?, ?, ?))",
            known_bot_params,
        ).fetchone()[0]
        plan["unassigned_claim_count"] = conn.execute(
            "SELECT COUNT(*) FROM signal_evaluation_claims "
            "WHERE signal_id NOT IN "
            "(SELECT id FROM signals WHERE bot IN (?, ?, ?))",
            known_bot_params,
        ).fetchone()[0]
        plan["source_counts"] = {
            "signals": conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0],
            "events": conn.execute("SELECT COUNT(*) FROM signal_events").fetchone()[0],
            "claims": conn.execute("SELECT COUNT(*) FROM signal_evaluation_claims").fetchone()[0],
        }
        plan["assigned_signal_count"] = len(assigned_ids)
        return plan
    finally:
        conn.close()


def migrate(source: Path, gold_target: Path, forex_target: Path, apply: bool = False) -> dict:
    plan = build_plan(source, gold_target, forex_target)
    if (
        plan["unassigned_signals"]
        or plan["unassigned_event_count"]
        or plan["unassigned_claim_count"]
    ):
        raise ValueError(
            "Unassigned legacy signals, events, or evaluation claims exist; "
            "refusing migration."
        )
    if not apply:
        return {"mode": "DRY_RUN", "plan": plan}

    source = Path(plan["source"])
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = source.with_name(source.name + f".pre-migration-{timestamp}.bak")
    if backup.exists():
        raise ValueError(f"Backup path already exists: {backup}")

    source_conn = _read_source(source)
    try:
        # SQLite backup API produces a consistent backup while leaving source read-only.
        backup_conn = sqlite3.connect(backup)
        try:
            source_conn.backup(backup_conn)
            backup_conn.commit()
        finally:
            backup_conn.close()

        created_targets: list[Path] = []
        try:
            for engine, target_key in (("gold", "gold"), ("forex", "forex")):
                target = Path(plan["targets"][target_key]["path"])
                bots = BOT_OWNERS[engine]
                signals = _selected_rows(source_conn, bots)
                ids = [int(row[0]) for row in signals]
                events = _event_rows(source_conn, ids)
                claims = _claim_rows(source_conn, ids)
                target.parent.mkdir(parents=True, exist_ok=True)
                target_conn = sqlite3.connect(target)
                created_targets.append(target)
                try:
                    with target_conn:
                        _create_target_schema(target_conn)
                        _insert_rows(target_conn, "signals", SIGNAL_COLUMNS, signals)
                        _insert_rows(target_conn, "signal_events", EVENT_COLUMNS, events)
                        _insert_rows(target_conn, "signal_evaluation_claims", CLAIM_COLUMNS, claims)
                    check = target_conn.execute("PRAGMA quick_check").fetchone()[0]
                    counts = {
                        "signals": target_conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0],
                        "events": target_conn.execute("SELECT COUNT(*) FROM signal_events").fetchone()[0],
                        "claims": target_conn.execute("SELECT COUNT(*) FROM signal_evaluation_claims").fetchone()[0],
                    }
                    expected = {
                        "signals": len(signals), "events": len(events), "claims": len(claims)
                    }
                    if check != "ok" or counts != expected:
                        raise RuntimeError(
                            f"{engine} target verification failed: integrity={check}, "
                            f"counts={counts}, expected={expected}"
                        )
                finally:
                    target_conn.close()
        except Exception:
            # Both destinations were confirmed absent before apply; remove only
            # files created by this invocation if either side fails.
            for created in created_targets:
                if created.exists():
                    created.unlink()
            raise
    finally:
        source_conn.close()

    return {
        "mode": "APPLIED",
        "backup": str(backup),
        "targets": {
            key: {
                "path": value["path"],
                "signals": value["signals"],
                "events": value["events"],
                "claims": value["claims"],
            }
            for key, value in plan["targets"].items()
        },
        "source_unchanged": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Safely split legacy shared signal history into isolated Gold and Forex databases."
    )
    parser.add_argument("--source", type=Path, default=Path.home() / "trades_history.db")
    parser.add_argument("--gold-db", type=Path, default=Path("gold_bot/data/signals.sqlite3"))
    parser.add_argument("--forex-db", type=Path, default=Path("qawi_bot/data/signals.sqlite3"))
    parser.add_argument("--apply", action="store_true", help="Write databases after backup; default is read-only dry-run.")
    args = parser.parse_args()
    try:
        result = migrate(args.source, args.gold_db, args.forex_db, apply=args.apply)
    except Exception as exc:
        print(f"MIGRATION_REFUSED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
