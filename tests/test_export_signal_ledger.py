import csv
import sqlite3

import pytest

from tools.export_signal_ledger import EVENT_COLUMNS, export_signal_ledger


def _make_ledger(path):
    with sqlite3.connect(path) as connection:
        columns = ", ".join(
            f"{column} TEXT" if column in {"event_type", "bot", "symbol", "tf", "direction", "result", "reason"}
            else f"{column} INTEGER" if column in {"event_id", "signal_id", "event_ts", "quote_ts", "decision_ts"}
            else f"{column} REAL"
            for column in EVENT_COLUMNS
        )
        connection.execute(f"CREATE TABLE signal_events ({columns})")
        rows = [
            (1, 10, "SIGNAL_RECORDED", 100, 95, 90, "Gold", "XAU/USD", "5m", "CALL", 2000.5, None, "PENDING", "initial"),
            (2, 10, "SIGNAL_EVALUATED", 200, 95, 90, "Gold", "XAU/USD", "5m", "CALL", 2000.5, 2001.0, "WIN", "evaluated"),
            (3, 20, "SIGNAL_RECORDED", 300, 295, 290, "Forex", "EUR/USD", "1min", "PUT", 1.1, None, "PENDING", "initial"),
        ]
        placeholders = ",".join("?" for _ in EVENT_COLUMNS)
        connection.executemany(
            f"INSERT INTO signal_events VALUES ({placeholders})", rows
        )


def test_export_signal_ledger_filters_and_orders_rows_read_only(tmp_path):
    db = tmp_path / "signals.sqlite3"
    output = tmp_path / "exports" / "ledger.csv"
    _make_ledger(db)

    count = export_signal_ledger(
        db, output, bots=("Gold",), since=100, until=250
    )

    assert count == 2
    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert tuple(rows[0].keys()) == EVENT_COLUMNS
    assert [int(row["event_id"]) for row in rows] == [1, 2]
    assert [row["event_type"] for row in rows] == [
        "SIGNAL_RECORDED", "SIGNAL_EVALUATED"
    ]
    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM signal_events"
        ).fetchone()[0] == 3


def test_export_refuses_overwrite_unless_explicit(tmp_path):
    db = tmp_path / "signals.sqlite3"
    output = tmp_path / "ledger.csv"
    _make_ledger(db)
    output.write_text("existing", encoding="utf-8")

    with pytest.raises(FileExistsError):
        export_signal_ledger(db, output)
    assert output.read_text(encoding="utf-8") == "existing"

    assert export_signal_ledger(db, output, overwrite=True) == 3
    assert output.read_text(encoding="utf-8").startswith("event_id,signal_id")


def test_export_rejects_missing_ledger_and_database_overwrite(tmp_path):
    db = tmp_path / "empty.sqlite3"
    output = tmp_path / "ledger.csv"
    with sqlite3.connect(db):
        pass

    with pytest.raises(ValueError, match="ledger table"):
        export_signal_ledger(db, output)
    assert not output.exists()

    with pytest.raises(ValueError, match="differ"):
        export_signal_ledger(db, db, overwrite=True)


def test_export_validates_time_range(tmp_path):
    db = tmp_path / "signals.sqlite3"
    output = tmp_path / "ledger.csv"
    _make_ledger(db)

    with pytest.raises(ValueError, match="later"):
        export_signal_ledger(db, output, since=200, until=100)



def test_export_neutralizes_formula_leading_text_cells(tmp_path):
    db = tmp_path / "signals.sqlite3"
    output = tmp_path / "ledger.csv"
    _make_ledger(db)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE signal_events SET reason=? WHERE event_id=1",
            ("=HYPERLINK('https://attacker.invalid','open')",),
        )
        connection.execute(
            "UPDATE signal_events SET reason=? WHERE event_id=2",
            ("  @SUM(1+1)",),
        )

    assert export_signal_ledger(db, output) == 3
    with output.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["reason"].startswith("'=HYPERLINK(")
    assert rows[1]["reason"].startswith("'  @SUM(")
    # Numeric columns remain numeric text, not apostrophe-prefixed strings.
    assert rows[0]["entry_price"] == "2000.5"
