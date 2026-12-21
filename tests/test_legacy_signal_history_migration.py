from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "legacy_signal_migration", ROOT / "tools" / "migrate_legacy_signal_history.py"
)
migration = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(migration)


def _make_source(path: Path, include_unknown: bool = False) -> None:
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, bot TEXT,
            symbol TEXT, tf TEXT, direction TEXT, entry_price REAL,
            exit_price REAL, result TEXT, reason TEXT, decision_ts INTEGER
        );
        CREATE TABLE signal_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            signal_id INTEGER NOT NULL, event_type TEXT NOT NULL,
            event_ts INTEGER NOT NULL, quote_ts INTEGER, decision_ts INTEGER,
            bot TEXT, symbol TEXT, tf TEXT, direction TEXT,
            entry_price REAL, exit_price REAL, result TEXT, reason TEXT
        );
        CREATE TABLE signal_evaluation_claims (
            signal_id INTEGER PRIMARY KEY, owner TEXT NOT NULL,
            lease_until INTEGER NOT NULL
        );
    """)
    signals = [
        (10, 100, "Zaqora", "XAU/USD", "5m", "CALL", 2000, 2001, "WIN", "gold", 99),
        (11, 101, "Zaqora_Radar", "XAU/USD", "5m", "PUT", 2002, 2001, "WIN", "radar", 100),
        (12, 102, "Marshal.Bot", "EUR/USD", "1min", "CALL", 1.1, 1.2, "WIN", "forex", 101),
    ]
    if include_unknown:
        signals.append((13, 103, "Unknown.Bot", "BTC/USD", "1m", "CALL", 1, 2, "WIN", "unknown", 102))
    conn.executemany("INSERT INTO signals VALUES (?,?,?,?,?,?,?,?,?,?,?)", signals)
    events = [
        (20, 10, "LEGACY_SNAPSHOT", 110, 100, 99, "Zaqora", "XAU/USD", "5m", "CALL", 2000, 2001, "WIN", "gold"),
        (21, 11, "LEGACY_SNAPSHOT", 111, 101, 100, "Zaqora_Radar", "XAU/USD", "5m", "PUT", 2002, 2001, "WIN", "radar"),
        (22, 12, "LEGACY_SNAPSHOT", 112, 102, 101, "Marshal.Bot", "EUR/USD", "1min", "CALL", 1.1, 1.2, "WIN", "forex"),
    ]
    conn.executemany("INSERT INTO signal_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", events)
    conn.commit()
    conn.close()


def test_dry_run_is_read_only_and_splits_records(tmp_path):
    source = tmp_path / "legacy.sqlite3"
    gold = tmp_path / "gold" / "signals.sqlite3"
    forex = tmp_path / "forex" / "signals.sqlite3"
    _make_source(source)
    before = source.read_bytes()

    result = migration.migrate(source, gold, forex)

    assert result["mode"] == "DRY_RUN"
    assert result["plan"]["targets"]["gold"]["signals"] == 2
    assert result["plan"]["targets"]["gold"]["events"] == 2
    assert result["plan"]["targets"]["forex"]["signals"] == 1
    assert result["plan"]["targets"]["forex"]["events"] == 1
    assert source.read_bytes() == before
    assert not gold.exists()
    assert not forex.exists()


def test_apply_preserves_ids_events_and_source(tmp_path):
    source = tmp_path / "legacy.sqlite3"
    gold = tmp_path / "gold" / "signals.sqlite3"
    forex = tmp_path / "forex" / "signals.sqlite3"
    _make_source(source)
    before = source.read_bytes()

    result = migration.migrate(source, gold, forex, apply=True)

    assert result["mode"] == "APPLIED"
    assert Path(result["backup"]).is_file()
    assert source.read_bytes() == before
    for path, expected_ids in ((gold, [10, 11]), (forex, [12])):
        conn = sqlite3.connect(path)
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert [r[0] for r in conn.execute("SELECT id FROM signals ORDER BY id")] == expected_ids
        assert conn.execute("SELECT COUNT(*) FROM signal_events").fetchone()[0] == len(expected_ids)
        assert conn.execute("SELECT COUNT(*) FROM signal_evaluation_claims").fetchone()[0] == 0
        conn.close()


def test_unknown_bot_refuses_without_creating_targets(tmp_path):
    source = tmp_path / "legacy.sqlite3"
    gold = tmp_path / "gold.sqlite3"
    forex = tmp_path / "forex.sqlite3"
    _make_source(source, include_unknown=True)

    try:
        migration.migrate(source, gold, forex, apply=True)
    except ValueError as exc:
        assert "Unassigned legacy signals" in str(exc)
    else:
        raise AssertionError("Unknown bot must block migration")
    assert not gold.exists()
    assert not forex.exists()


def test_existing_target_is_never_overwritten(tmp_path):
    source = tmp_path / "legacy.sqlite3"
    gold = tmp_path / "gold.sqlite3"
    forex = tmp_path / "forex.sqlite3"
    _make_source(source)
    gold.write_bytes(b"do not overwrite")

    try:
        migration.migrate(source, gold, forex, apply=True)
    except ValueError as exc:
        assert "Refusing to overwrite" in str(exc)
    else:
        raise AssertionError("Existing target must block migration")
    assert gold.read_bytes() == b"do not overwrite"
    assert not forex.exists()



def test_orphaned_evaluation_claim_refuses_migration(tmp_path):
    source = tmp_path / "legacy.sqlite3"
    gold = tmp_path / "gold.sqlite3"
    forex = tmp_path / "forex.sqlite3"
    _make_source(source)
    conn = sqlite3.connect(source)
    conn.execute(
        "INSERT INTO signal_evaluation_claims(signal_id, owner, lease_until) "
        "VALUES (?, ?, ?)",
        (999, "orphan-worker", 999999),
    )
    conn.commit()
    conn.close()

    try:
        migration.migrate(source, gold, forex, apply=True)
    except ValueError as exc:
        assert "evaluation claims" in str(exc)
    else:
        raise AssertionError("Orphaned evaluation claim must block migration")
    assert not gold.exists()
    assert not forex.exists()
