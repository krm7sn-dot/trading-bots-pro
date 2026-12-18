import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def test_local_validators_accept_only_supported_directions():
    for bot in ("gold_bot", "qawi_bot"):
        mod = load(f"{bot}_validator", ROOT / bot / "ai_validator.py")
        assert mod.verify_signal_with_gemini("XAU/USD", "5m", "CALL", "") == "CALL"
        assert mod.verify_signal_with_gemini("XAU/USD", "5m", "UNKNOWN", "") == "WAIT"
        assert mod.verify_signal_with_gemini("", "5m", "CALL", "") == "WAIT"

def test_analyzer_modules_compile_and_construct():
    import ast
    for path in ROOT.glob("*_bot/*.py"):
        ast.parse(path.read_text(encoding="utf-8"))

def test_trackers_use_distinct_default_databases():
    gold = load("gold_tracker_test", ROOT / "gold_bot" / "signal_tracker.py")
    qawi = load("qawi_tracker_test", ROOT / "qawi_bot" / "signal_tracker.py")
    assert gold._DEFAULT_DB == ROOT / "gold_bot" / "data" / "signals.sqlite3"
    assert qawi._DEFAULT_DB == ROOT / "qawi_bot" / "data" / "signals.sqlite3"
    assert gold._DEFAULT_DB != qawi._DEFAULT_DB

def test_tracker_deduplicates_within_bot_only(tmp_path, monkeypatch):
    tracker = load("tracker_behavior_test", ROOT / "gold_bot" / "signal_tracker.py")
    monkeypatch.setattr(tracker, "DB_PATH", tmp_path / "signals.sqlite3")
    monkeypatch.setattr(tracker, "_fetch_td_live_price", lambda symbol: 2300.0)
    monkeypatch.setattr(tracker, "_evaluate_after_expiry", lambda *args: None)
    tracker.record_signal("Gold", "XAU/USD", "5m", "CALL", "test")
    tracker.record_signal("Gold", "XAU/USD", "5m", "CALL", "duplicate")
    tracker.record_signal("Qawi", "XAU/USD", "5m", "CALL", "other bot")
    with tracker._connect() as conn:
        rows = conn.execute("SELECT bot, COUNT(*) FROM signals GROUP BY bot ORDER BY bot").fetchall()
    assert rows == [("Gold", 1), ("Qawi", 1)]

def test_tracker_deduplicates_concurrent_requests_atomically(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    for bot, folder, bot_name in (
        ("gold_bot", "gold_bot", "Gold"),
        ("qawi_bot", "qawi_bot", "Qawi"),
    ):
        tracker = load(
            f"{bot}_concurrent_test",
            ROOT / folder / "signal_tracker.py",
        )
        monkeypatch.setattr(tracker, "DB_PATH", tmp_path / f"{bot}-concurrent.sqlite3")
        tracker.init_db()
        barrier = Barrier(2)

        def fetch_price(symbol):
            barrier.wait(timeout=5)
            return 2300.0

        monkeypatch.setattr(tracker, "_fetch_td_live_price", fetch_price)
        monkeypatch.setattr(tracker, "_evaluate_after_expiry", lambda *args: None)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(tracker.record_signal, bot_name, "XAU/USD", "5m", "CALL", "parallel")
                for _ in range(2)
            ]
            for future in futures:
                future.result(timeout=10)

        with tracker._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
        assert count == 1, bot


def test_analysis_engines_accept_ohlc_sample():
    candles = []
    price = 2300.0
    for index in range(80):
        opening = price
        price += 0.35 if index % 3 else -0.2
        candles.append({
            "datetime": f"2026-01-{index % 28 + 1:02d}",
            "open": opening,
            "high": max(opening, price) + 0.5,
            "low": min(opening, price) - 0.5,
            "close": price,
            "volume": 1000,
        })
    for bot, engine_file, analyzer_file in (
        ("gold_bot", "gold_ultra_engine.py", "pro_analyzer.py"),
        ("qawi_bot", "forex_ultra_engine.py", "pro_analyzer.py"),
    ):
        engine = load(f"{bot}_engine_test", ROOT / bot / engine_file)
        result = engine.GoldUltraEngine(candles, candles).evaluate_gold()
        assert isinstance(result, dict)
        assert result.get("signal") in {"CALL", "PUT", "WAIT"}
        analyzer = load(f"{bot}_analyzer_test", ROOT / bot / analyzer_file)
        instance = analyzer.MegaMarketAnalyzer(candles, candles)
        assert isinstance(instance.analyze_classic_and_pa(), dict)

def test_env_examples_are_tracked_and_secret_free():
    for bot in ("gold_bot", "qawi_bot"):
        path = ROOT / bot / ".env.example"
        assert path.is_file()
        content = path.read_text(encoding="utf-8")
        assert "TD_API_KEY=" in content
        assert "ADMIN_ID=" in content
        assert all(not line.split("=", 1)[1].strip() for line in content.splitlines() if "=" in line)

def test_gitignore_keeps_env_templates_trackable():
    rules = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in rules
    assert ".env.*" in rules
    assert "*.json" not in rules
    assert "gold_bot/stickers.json" in rules
    assert "qawi_bot/otc_closes.json" in rules
    assert "!.env.example" in rules
    assert "!.env.template" in rules

def test_stats_report_ties_separately_for_both_bots():
    for path in (ROOT / "gold_bot" / "gold_bot.py", ROOT / "qawi_bot" / "signal_bot.py"):
        source = path.read_text(encoding="utf-8")
        assert 'res == "TIE"' in source
        assert "tot_tie" in source
        assert "⚖️ التعادل" in source
        assert "tot_decisive = tot_w + tot_l" in source


def test_tracker_uses_last_completed_minute_at_or_before_expiry():
    tracker = load("tracker_candle_test", ROOT / "gold_bot" / "signal_tracker.py")
    expiry = 10_000  # 02:46:40 UTC
    values = [
        {"datetime": "1970-01-01 02:44:00", "close": "100"},
        {"datetime": "1970-01-01 02:45:00", "close": "101"},
        {"datetime": "1970-01-01 02:46:00", "close": "102"},
        {"datetime": "1970-01-01 02:47:00", "close": "103"},
    ]
    # 02:46–02:47 closes after expiry and must not be used (no future leakage).
    assert tracker._select_expiry_candle(values, expiry, 10_300, "5m") == 101.0
    # A bar that has not completed by evaluation time cannot be used.
    assert tracker._select_expiry_candle(values, expiry, 9_890, "5m") == 0.0
    # Old data (e.g. a weekend/market closure) must produce NO_DATA.
    stale = [{"datetime": "1970-01-01 02:40:00", "close": "99"}]
    assert tracker._select_expiry_candle(stale, expiry, 10_300, "5m") == 0.0


def test_monthly_expiry_uses_calendar_month():
    tracker = load("tracker_month_test", ROOT / "gold_bot" / "signal_tracker.py")
    import datetime as dt
    start = int(dt.datetime(2026, 1, 31, 12, tzinfo=dt.timezone.utc).timestamp())
    end = dt.datetime.fromtimestamp(tracker._expiry_timestamp(start, "1M"), tz=dt.timezone.utc)
    assert end == dt.datetime(2026, 2, 28, 12, tzinfo=dt.timezone.utc)


def test_expiry_candle_boundaries_match_for_both_trackers():
    import datetime as dt

    expiry = int(dt.datetime(2026, 12, 18, 0, 44, tzinfo=dt.timezone.utc).timestamp())
    now = expiry + 63
    candles = [
        {"datetime": "2026-12-18 00:42:00", "close": "100"},
        {"datetime": "2026-12-18 00:43:00", "close": "101"},
        {"datetime": "2026-12-18 00:44:00", "close": "999"},
    ]
    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(f"{bot}_expiry_boundary_test", ROOT / bot / "signal_tracker.py")
        # The 00:44 bar closes after expiry and must never leak into the result.
        assert tracker._select_expiry_candle(candles, expiry, now, "5m") == 101.0
        assert tracker._select_expiry_candle(candles, expiry, expiry - 1, "5m") == 100.0


def test_expiry_evaluation_classifies_results_for_both_trackers(tmp_path, monkeypatch):
    cases = (
        ("CALL", 100.0, 101.0, "WIN"),
        ("CALL", 100.0, 99.0, "LOSS"),
        ("PUT", 100.0, 99.0, "WIN"),
        ("PUT", 100.0, 101.0, "LOSS"),
        ("CALL", 100.0, 100.0, "TIE"),
        ("CALL", 100.0, 0.0, "NO_DATA"),
        ("PUT", 0.0, 99.0, "NO_DATA"),
    )
    for bot in ("gold_bot", "qawi_bot"):
        for index, (direction, entry, exit_price, expected) in enumerate(cases):
            tracker = load(
                f"{bot}_evaluation_{index}_test",
                ROOT / bot / "signal_tracker.py",
            )
            monkeypatch.setattr(tracker, "DB_PATH", tmp_path / f"{bot}-{index}.sqlite3")
            monkeypatch.setattr(tracker.time, "sleep", lambda seconds: None)
            monkeypatch.setattr(tracker.time, "time", lambda: 10_000)
            monkeypatch.setattr(
                tracker, "_fetch_td_expiry_close",
                lambda symbol, tf, expiry, price=exit_price: price,
            )
            tracker.init_db()
            with tracker._connect() as conn:
                cursor = conn.execute(
                    "INSERT INTO signals(ts,bot,symbol,tf,direction,entry_price,result) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (9000, bot, "TEST", "5m", direction, entry, "PENDING"),
                )
                row_id = cursor.lastrowid

            tracker._evaluate_after_expiry(
                row_id, "TEST", "5m", direction, entry, 10_000
            )
            with tracker._connect() as conn:
                row = conn.execute(
                    "SELECT exit_price,result FROM signals WHERE id=?", (row_id,)
                ).fetchone()
            assert row[1] == expected, (bot, direction, entry, exit_price, row)
            assert row[0] == (exit_price if exit_price > 0 else None)


def test_sensitive_telegram_handlers_require_admin_guard():
    import ast

    protected = {
        "gold_bot": (
            "start", "on_button", "save_custom_media", "stats_cmd",
        ),
        "qawi_bot": (
            "start", "on_button", "save_sticker", "scan_pairs_photo",
            "receive_otc_closes", "stats_cmd",
        ),
    }
    for bot, function_names in protected.items():
        path = ROOT / bot / ("gold_bot.py" if bot == "gold_bot" else "signal_bot.py")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        for name in function_names:
            node = functions[name]
            assert node.body and isinstance(node.body[0], ast.If), (bot, name)
            test = node.body[0].test
            first_check = test.values[0] if isinstance(test, ast.BoolOp) else test
            assert isinstance(first_check, ast.UnaryOp) and isinstance(first_check.op, ast.Not), (bot, name)
            call = first_check.operand
            assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "is_admin", (bot, name)


def test_pending_evaluation_claim_is_exclusive_and_recovers_after_restart(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(f"{bot}_claim_test", ROOT / bot / "signal_tracker.py")
        monkeypatch.setattr(tracker, "DB_PATH", tmp_path / f"{bot}-claims.sqlite3")
        tracker.init_db()
        with tracker._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO signals(ts,bot,symbol,tf,direction,entry_price,result) "
                "VALUES(?,?,?,?,?,?,?)",
                (1000, bot, "TEST", "5m", "CALL", 100.0, "PENDING"),
            )
            row_id = cursor.lastrowid

        clock = [5000]
        monkeypatch.setattr(tracker.time, "time", lambda: clock[0])
        barrier = Barrier(2)

        def claim_together():
            barrier.wait(timeout=5)
            return tracker._claim_evaluation(row_id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: claim_together(), range(2)))

        owners = [item[0] for item in results if item[0] is not None]
        waiting = [item for item in results if item[0] is None and not item[2]]
        assert len(owners) == 1, (bot, results)
        assert len(waiting) == 1, (bot, results)

        # Simulate a process crash: after the lease expires, a restarted worker
        # can take ownership. The old owner cannot commit over the new owner.
        clock[0] += tracker._EVALUATION_LEASE_SECONDS + 1
        new_owner, _, done = tracker._claim_evaluation(row_id)
        assert new_owner and new_owner != owners[0]
        assert not done
        assert tracker._complete_evaluation(row_id, owners[0], 101.0, "WIN") is False
        assert tracker._complete_evaluation(row_id, new_owner, 101.0, "WIN") is True

        with tracker._connect() as conn:
            row = conn.execute(
                "SELECT exit_price,result FROM signals WHERE id=?", (row_id,)
            ).fetchone()
            claim = conn.execute(
                "SELECT 1 FROM signal_evaluation_claims WHERE signal_id=?", (row_id,)
            ).fetchone()
        assert row == (101.0, "WIN"), (bot, row)
        assert claim is None, bot


def test_two_resumed_workers_call_expiry_provider_only_once(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    import time as real_time

    actual_sleep = real_time.sleep
    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(f"{bot}_worker_race_test", ROOT / bot / "signal_tracker.py")
        monkeypatch.setattr(tracker, "DB_PATH", tmp_path / f"{bot}-worker-race.sqlite3")
        tracker.init_db()
        with tracker._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO signals(ts,bot,symbol,tf,direction,entry_price,result) "
                "VALUES(?,?,?,?,?,?,?)",
                (1000, bot, "TEST", "5m", "CALL", 100.0, "PENDING"),
            )
            row_id = cursor.lastrowid

        calls = []
        calls_lock = threading.Lock()

        def fetch_once(symbol, tf, expiry):
            with calls_lock:
                calls.append((symbol, tf, expiry))
            actual_sleep(0.05)
            return 101.0

        monkeypatch.setattr(tracker, "_fetch_td_expiry_close", fetch_once)
        monkeypatch.setattr(tracker.time, "sleep", lambda seconds: actual_sleep(0.01))
        expiry = 1000 + tracker.TF_SECONDS["5m"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    tracker._evaluate_after_expiry,
                    row_id, "TEST", "5m", "CALL", 100.0, expiry
                )
                for _ in range(2)
            ]
            for future in futures:
                future.result(timeout=5)

        with tracker._connect() as conn:
            row = conn.execute(
                "SELECT exit_price,result FROM signals WHERE id=?", (row_id,)
            ).fetchone()
        assert len(calls) == 1, (bot, calls)
        assert row == (101.0, "WIN"), (bot, row)


def test_entry_timestamp_tracks_quote_receipt_and_signal_decision_for_both_bots(tmp_path, monkeypatch):
    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(
            f"{bot}_entry_timestamp_test",
            ROOT / bot / "signal_tracker.py",
        )
        monkeypatch.setattr(tracker, "DB_PATH", tmp_path / f"{bot}-entry-time.sqlite3")
        clock = [1000]
        monkeypatch.setattr(tracker.time, "time", lambda: clock[0])

        def delayed_quote(symbol):
            clock[0] += 7
            return 2300.25

        monkeypatch.setattr(tracker, "_fetch_td_live_price", delayed_quote)
        monkeypatch.setattr(tracker, "_evaluate_after_expiry", lambda *args: None)
        tracker.record_signal("TestBot", "TEST/USD", "5m", "CALL", "test", 990)

        with tracker._connect() as conn:
            row = conn.execute(
                "SELECT ts, decision_ts, entry_price FROM signals"
            ).fetchone()
        assert row == (1007, 990, 2300.25), (bot, row)


def test_existing_signal_databases_migrate_decision_timestamp(tmp_path, monkeypatch):
    import sqlite3

    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(
            f"{bot}_entry_migration_test",
            ROOT / bot / "signal_tracker.py",
        )
        db_path = tmp_path / f"{bot}-legacy.sqlite3"
        monkeypatch.setattr(tracker, "DB_PATH", db_path)
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "CREATE TABLE signals (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, bot TEXT, symbol TEXT, tf TEXT, direction TEXT, entry_price REAL, exit_price REAL, result TEXT, reason TEXT)"
            )
        tracker.init_db()
        with tracker._connect() as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(signals)")}
        assert "decision_ts" in columns, bot
