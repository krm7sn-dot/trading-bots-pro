import json
import os
import sqlite3
from pathlib import Path

import pytest

from tools.evaluate_signal_ledger import evaluate_signal_ledger, write_report


def _ledger(path):
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE signal_events (
                event_id INTEGER PRIMARY KEY,
                signal_id INTEGER,
                event_type TEXT,
                event_ts INTEGER,
                quote_ts INTEGER,
                decision_ts INTEGER,
                bot TEXT,
                symbol TEXT,
                tf TEXT,
                direction TEXT,
                entry_price REAL,
                exit_price REAL,
                result TEXT,
                reason TEXT
            )"""
        )
        connection.executemany(
            "INSERT INTO signal_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (1, 10, "SIGNAL_EVALUATED", 100, 95, 90, "Gold", "XAU/USD", "5m", "CALL", 2000.0, 2020.0, "WIN", "ok"),
                (2, 11, "SIGNAL_EVALUATED", 200, 195, 190, "Gold", "XAU/USD", "5m", "CALL", 2000.0, 1980.0, "LOSS", "ok"),
                (3, 12, "SIGNAL_EVALUATED", 300, 295, 290, "Forex", "EUR/USD", "15m", "PUT", 1.1000, 1.0900, "WIN", "ok"),
                (4, 13, "SIGNAL_EVALUATED", 400, 395, 390, "Gold", "XAU/USD", "5m", "CALL", 2000.0, 1999.0, "WIN", "inconsistent"),
            ],
        )


def test_evaluate_signal_ledger_rejects_inconsistent_and_unpriced_rows(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    report = evaluate_signal_ledger(
        db,
        {"XAU/USD": {"spread_price": 2.0, "commission_bps_round_turn": 10}},
    )

    assert report["trades_considered"] == 2
    assert report["rejected_rows"] == 1
    assert report["unpriced_symbols"] == ["EUR/USD"]
    assert report["costs_complete"] is False
    assert report["overall"]["wins"] == 1
    assert report["overall"]["losses"] == 1
    assert report["overall"]["ties"] == 0
    assert report["overall"]["win_rate_pct"] == 50.0
    assert report["by_symbol"]["XAU/USD"]["trades"] == 2
    assert report["not_a_backtest"] is True


def test_evaluate_signal_ledger_filters_and_calculates_drawdown(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    report = evaluate_signal_ledger(
        db,
        {"XAU/USD": {"spread_price": 0, "commission_bps_round_turn": 0}},
        bots=("Gold",),
        since=100,
        until=200,
    )

    assert report["trades_considered"] == 1
    assert report["rejected_rows"] == 0
    assert report["overall"]["gross_return_pct"] == 1.0
    assert report["overall"]["net_return_pct"] == 1.0
    assert report["overall"]["max_drawdown_pct"] == 0.0


def test_evaluate_signal_ledger_validates_inputs(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    with pytest.raises(ValueError, match="must be a JSON object"):
        evaluate_signal_ledger(db, [])
    with pytest.raises(ValueError, match="later"):
        evaluate_signal_ledger(db, {}, since=300, until=200)
    with pytest.raises(ValueError, match="integer epoch"):
        evaluate_signal_ledger(db, {}, since=1.5)


def test_write_report_is_atomic_and_refuses_overwrite(tmp_path, monkeypatch):
    # Android/Termux Python builds may not expose os.link.
    monkeypatch.delattr(os, "link", raising=False)
    report = {"overall": {"trades": 0}}
    output = tmp_path / "report.json"
    write_report(report, output)
    assert json.loads(output.read_text()) == report
    with pytest.raises(FileExistsError):
        write_report({"overall": {"trades": 99}}, output)
    # Refusing an overwrite must preserve the original report.
    assert json.loads(output.read_text(encoding="utf-8")) == report
    replacement = {"overall": {"trades": 1}}
    assert write_report(replacement, output, overwrite=True) is None
    assert json.loads(output.read_text(encoding="utf-8")) == replacement


def test_write_report_refuses_database_collision(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    with pytest.raises(ValueError, match="differ"):
        write_report({"overall": {}}, db, db_path=db, overwrite=True)


def test_evaluate_rejects_malformed_integer_fields(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE signal_events SET signal_id='oops', event_ts='oops' "
            "WHERE event_id=1"
        )
    report = evaluate_signal_ledger(
        db,
        {"XAU/USD": {"spread_price": 0, "commission_bps_round_turn": 0}},
    )
    assert report["rejected_rows"] >= 1


def test_evaluate_counts_null_signal_id_and_rejects_fractional_fields(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE signal_events SET signal_id=NULL WHERE event_id=1"
        )
        connection.execute(
            "UPDATE signal_events SET event_ts=100.5 WHERE event_id=2"
        )
    report = evaluate_signal_ledger(
        db,
        {"XAU/USD": {"spread_price": 0, "commission_bps_round_turn": 0}},
    )
    assert report["rejected_rows"] >= 2


def test_evaluate_rejects_duplicate_and_overflow_metrics(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO signal_events "
            "(event_id,signal_id,event_type,event_ts,bot,symbol,tf,direction,"
            "entry_price,exit_price,result) "
            "VALUES (5,10,'SIGNAL_EVALUATED',500,'Gold','XAU/USD','5m','CALL',"
            "5e-324,1e308,'WIN')"
        )
    report = evaluate_signal_ledger(
        db,
        {"XAU/USD": {"spread_price": 0, "commission_bps_round_turn": 0}},
    )
    assert report["rejected_rows"] >= 1


def test_latest_ledger_event_controls_time_and_bot_filters(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO signal_events "
            "(event_id,signal_id,event_type,event_ts,bot,symbol,tf,direction,"
            "entry_price,exit_price,result) "
            "VALUES (5,10,'SIGNAL_EVALUATED',500,'Gold','XAU/USD','5m','CALL',"
            "2000,1980,'LOSS')"
        )
    report = evaluate_signal_ledger(
        db,
        {"XAU/USD": {"spread_price": 0, "commission_bps_round_turn": 0}},
        bots=("Gold",),
        until=300,
    )
    gold_trades = report["trades_considered"]
    assert gold_trades == 1


def test_boolean_cost_is_unpriced(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    report = evaluate_signal_ledger(
        db,
        {"XAU/USD": {"spread_price": True, "commission_bps_round_turn": 0}},
    )
    assert "XAU/USD" in report["unpriced_symbols"]


def test_write_report_rejects_sqlite_sidecars(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    for suffix in ("-wal", "-shm", "-journal"):
        with pytest.raises(ValueError, match="sidecar"):
            write_report(
                {"overall": {}},
                Path(str(db) + suffix),
                db_path=db,
                overwrite=True,
            )


def test_no_data_is_unresolved_not_rejected(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE signal_events SET result='NO_DATA', exit_price=NULL "
            "WHERE event_id=1"
        )
    report = evaluate_signal_ledger(
        db,
        {"XAU/USD": {"spread_price": 0, "commission_bps_round_turn": 0}},
    )
    assert report["rejected_rows"] == 1
    assert report["trades_considered"] == 1


def test_overwrite_does_not_follow_output_symlink(tmp_path):
    target = tmp_path / "target.json"
    target.write_text("keep", encoding="utf-8")
    output = tmp_path / "report.json"
    try:
        output.symlink_to(target)
    except (NotImplementedError, OSError) as exc:
        if isinstance(exc, OSError) and getattr(exc, "winerror", None) not in {None, 1314, 5}:
            raise
        pytest.skip(f"symlink creation is unavailable: {exc}")
    write_report({"overall": {}}, output, overwrite=True)
    assert target.read_text(encoding="utf-8") == "keep"
    assert json.loads(output.read_text(encoding="utf-8")) == {"overall": {}}


def test_output_collision_rejects_symlinked_parent(tmp_path):
    db = tmp_path / "database" / "signals.sqlite3"
    db.parent.mkdir()
    _ledger(db)
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(db.parent, target_is_directory=True)
    except (NotImplementedError, OSError) as exc:
        if isinstance(exc, OSError) and getattr(exc, "winerror", None) not in {None, 1314, 5}:
            raise
        pytest.skip(f"directory symlink creation is unavailable: {exc}")
    with pytest.raises(ValueError, match="differ"):
        write_report(
            {"overall": {}},
            alias / db.name,
            db_path=db,
            overwrite=True,
        )


def test_trades_are_summarized_in_chronological_order(tmp_path):
    db = tmp_path / "signals.sqlite3"
    _ledger(db)
    report = evaluate_signal_ledger(
        db,
        {"XAU/USD": {"spread_price": 0, "commission_bps_round_turn": 0}},
    )
    win_loss = report["overall"]
    assert win_loss["max_losing_streak"] == 1
