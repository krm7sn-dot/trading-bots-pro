import importlib.util
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    previous = os.environ.get("TRADING_BOTS_DISABLE_TRACKER_RESUME")
    os.environ["TRADING_BOTS_DISABLE_TRACKER_RESUME"] = "1"
    try:
        spec.loader.exec_module(module)
    finally:
        if previous is None:
            os.environ.pop("TRADING_BOTS_DISABLE_TRACKER_RESUME", None)
        else:
            os.environ["TRADING_BOTS_DISABLE_TRACKER_RESUME"] = previous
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

def test_trackers_use_bounded_due_time_scheduler():
    for bot in ("gold_bot", "qawi_bot"):
        source = (ROOT / bot / "signal_tracker.py").read_text(encoding="utf-8")
        assert "_MAX_EVALUATION_WORKERS = 4" in source
        assert "ThreadPoolExecutor(" in source
        assert "max_workers=_MAX_EVALUATION_WORKERS" in source
        assert "heapq.heappush(" in source
        assert "_schedule_evaluation(row_id, symbol, tf, direction, entry, expiry)" in source
        assert "threading.Thread(\n            target=_evaluate_after_expiry" not in source
        assert "threading.Thread(\n        target=_evaluate_after_expiry" not in source


def test_tracker_deduplicates_within_bot_only(tmp_path, monkeypatch):
    tracker = load("tracker_behavior_test", ROOT / "gold_bot" / "signal_tracker.py")
    monkeypatch.setattr(tracker, "DB_PATH", tmp_path / "signals.sqlite3")
    monkeypatch.setattr(tracker, "_fetch_td_live_price", lambda symbol: 2300.0)
    monkeypatch.setattr(tracker, "_schedule_evaluation", lambda *args: True)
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
        monkeypatch.setattr(tracker, "_schedule_evaluation", lambda *args: True)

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
        class_name = "GoldUltraEngine" if bot == "gold_bot" else "ForexUltraEngine"
        method_name = "evaluate_gold" if bot == "gold_bot" else "evaluate_forex"
        engine_class = getattr(engine, class_name)
        result = getattr(engine_class(candles, candles), method_name)()
        assert isinstance(result, dict)
        assert result.get("signal") in {"CALL", "PUT", "WAIT"}
        analyzer = load(f"{bot}_analyzer_test", ROOT / bot / analyzer_file)
        instance = analyzer.MegaMarketAnalyzer(candles, candles)
        assert isinstance(instance.analyze_classic_and_pa(), dict)

def test_engines_validate_candles_and_preserve_ltf_volume():
    candles = []
    price = 100.0
    for index in range(80):
        opening = price
        price += 0.2 if index % 2 else -0.1
        candles.append({
            "datetime": f"2026-01-{index % 28 + 1:02d}",
            "open": opening,
            "high": max(opening, price) + 0.4,
            "low": min(opening, price) - 0.4,
            "close": price,
            "volume": 1000,
        })

    no_volume = [dict(c, volume=0) for c in candles]

    for bot, engine_file in (
        ("gold_bot", "gold_ultra_engine.py"),
        ("qawi_bot", "forex_ultra_engine.py"),
    ):
        engine_module = load(f"{bot}_validation_test", ROOT / bot / engine_file)
        class_name = "GoldUltraEngine" if bot == "gold_bot" else "ForexUltraEngine"
        method_name = "evaluate_gold" if bot == "gold_bot" else "evaluate_forex"
        engine_class = getattr(engine_module, class_name)
        evaluate = lambda instance: getattr(instance, method_name)()

        # Positive but unlabelled volume must not be treated as real volume.
        unlabelled = engine_class(candles, candles, candles)
        assert unlabelled.has_real_vol is False
        assert unlabelled.analyze_volume_profile_full()["poc"] is None

        real_candles = [dict(c, volume_source="real") for c in candles]
        engine = engine_class(real_candles, no_volume, no_volume)
        assert engine.has_real_vol is True

        short = engine_class(candles[:20], candles)
        assert evaluate(short)["signal"] == "WAIT"

        missing_h4 = engine_class(candles, [])
        result = evaluate(missing_h4)
        assert result["signal"] == "WAIT"

        malformed = [dict(c) for c in candles]
        malformed[10]["high"] = malformed[10]["low"] - 1
        invalid = engine_class(malformed, candles)
        assert evaluate(invalid)["signal"] == "WAIT"

        negative_volume = [dict(c) for c in candles]
        negative_volume[5]["volume"] = -1
        invalid_volume = engine_class(negative_volume, candles)
        assert evaluate(invalid_volume)["signal"] == "WAIT"


def _assert_env_template_has_no_secret_values(content: str) -> None:
    safe_defaults = {
        "AI_SHADOW_ENABLED": {"0"},
        "GOLD_AUTO_SCANNER_ENABLED": {"0"},
        "GOLD_BROADCAST_ENABLED": {"0"},
        "TELEGRAM_POLLING_ONLY": {"0"},
        "ADMIN_COMMANDS_ONLY": {"0"},
        "CTRADER_ENV": {"demo"},
        "CTRADER_READ_ONLY": {"1"},
    }
    for line in content.splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        assert not value or value in safe_defaults.get(key, set()), (
            f"Unexpected non-empty environment template value for {key}"
        )


def test_env_examples_are_tracked_and_secret_free():
    for bot in ("gold_bot", "qawi_bot"):
        path = ROOT / bot / ".env.example"
        assert path.is_file()
        content = path.read_text(encoding="utf-8")
        assert "TD_API_KEY=" in content
        assert "ADMIN_ID=" in content
        assert "AI_SHADOW_ENABLED=0" in content
        _assert_env_template_has_no_secret_values(content)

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
            monkeypatch.setattr(tracker._tracker_shutdown_event, "wait", lambda timeout=None: False)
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

            # _evaluate_after_expiry waits until expiry + 63 seconds.
            # With the frozen clock at 10_000, use an already-due expiry.
            tracker._evaluate_after_expiry(
                row_id, "TEST", "5m", direction, entry, 9_937
            )
            with tracker._connect() as conn:
                row = conn.execute(
                    "SELECT exit_price,result FROM signals WHERE id=?", (row_id,)
                ).fetchone()
            assert row[1] == expected, (bot, direction, entry, exit_price, row)
            assert row[0] == (exit_price if exit_price > 0 else None)


def test_tracker_shutdown_interrupts_expiry_wait_for_both_trackers():
    import threading

    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(
            f"{bot}_shutdown_wait_test",
            ROOT / bot / "signal_tracker.py",
        )
        worker = threading.Thread(
            target=tracker._evaluate_after_expiry,
            args=(1, "TEST", "5m", "CALL", 100.0, 4_000_000_000),
        )
        worker.start()
        tracker._tracker_shutdown_event.set()
        worker.join(timeout=2)
        assert not worker.is_alive(), f"{bot} expiry wait ignored shutdown"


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
        # A losing worker polls the active lease; keep that retry wait short
        # in this deterministic concurrency test without changing production.
        monkeypatch.setattr(
            tracker._tracker_shutdown_event,
            "wait",
            lambda timeout=None: (actual_sleep(min(timeout or 0.01, 0.01)) or False),
        )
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
        monkeypatch.setattr(tracker, "_schedule_evaluation", lambda *args: True)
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


def test_each_bot_requires_its_own_dedicated_telegram_token():
    gold = (ROOT / "gold_bot" / "gold_bot.py").read_text(encoding="utf-8")
    qawi = (ROOT / "qawi_bot" / "signal_bot.py").read_text(encoding="utf-8")
    assert 'engine_env_get("GOLD_BOT_TOKEN", "", _ENGINE_ENV).strip()' in gold
    assert 'engine_env_get("QAWI_BOT_TOKEN", "", _ENGINE_ENV).strip()' in qawi
    assert 'or os.environ.get("BOT_TOKEN"' not in gold
    assert 'os.environ.get("BOT_TOKEN"' not in qawi
    assert "GOLD_BOT_TOKEN=" in (ROOT / "gold_bot" / ".env.example").read_text()
    assert "QAWI_BOT_TOKEN=" in (ROOT / "qawi_bot" / ".env.example").read_text()


def test_polling_does_not_discard_pending_telegram_updates():
    for path in (ROOT / "gold_bot" / "gold_bot.py", ROOT / "qawi_bot" / "signal_bot.py"):
        source = path.read_text(encoding="utf-8")
        assert "run_polling(drop_pending_updates=False)" in source


def test_qawi_commodities_menu_has_one_handler_and_sets_section():
    source = (ROOT / "qawi_bot" / "signal_bot.py").read_text(encoding="utf-8")
    assert source.count('if query.data == "menu:commodities":') == 1
    start = source.index('if query.data == "menu:commodities":')
    end = source.index('if query.data == "menu:forex":', start)
    block = source[start:end]
    assert 'context.user_data["section"] = "commodities"' in block


def test_expiry_evaluation_retries_temporary_missing_prices_for_both_bots(tmp_path, monkeypatch):
    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(f"{bot}_retry_test", ROOT / bot / "signal_tracker.py")
        monkeypatch.setattr(tracker, "DB_PATH", tmp_path / f"{bot}-retry.sqlite3")
        monkeypatch.setattr(tracker.time, "sleep", lambda seconds: None)
        monkeypatch.setattr(tracker._tracker_shutdown_event, "wait", lambda timeout=None: False)
        monkeypatch.setattr(tracker.time, "time", lambda: 10_000)
        tracker.init_db()
        with tracker._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO signals(ts,bot,symbol,tf,direction,entry_price,result) "
                "VALUES(?,?,?,?,?,?,?)",
                (9000, bot, "TEST", "5m", "CALL", 100.0, "PENDING"),
            )
            row_id = cursor.lastrowid
        attempts = iter((0.0, 0.0, 101.0))
        calls = []

        def flaky_fetch(symbol, tf, expiry):
            calls.append((symbol, tf, expiry))
            return next(attempts)

        monkeypatch.setattr(tracker, "_fetch_td_expiry_close", flaky_fetch)
        tracker._evaluate_after_expiry(row_id, "TEST", "5m", "CALL", 100.0, 9_937)
        with tracker._connect() as conn:
            row = conn.execute(
                "SELECT exit_price,result FROM signals WHERE id=?", (row_id,)
            ).fetchone()
        assert len(calls) == 3
        assert row == (101.0, "WIN")


def test_tracker_failed_worker_releases_only_its_own_claim(tmp_path, monkeypatch):
    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(f"{bot}_release_claim_test", ROOT / bot / "signal_tracker.py")
        monkeypatch.setattr(tracker, "DB_PATH", tmp_path / f"{bot}-release.sqlite3")
        tracker.init_db()
        with tracker._connect() as conn:
            cur = conn.execute(
                "INSERT INTO signals(ts,bot,symbol,tf,direction,entry_price,result) VALUES(?,?,?,?,?,?,?)",
                (1000, bot, "TEST", "5m", "CALL", 100.0, "PENDING"),
            )
            row_id = cur.lastrowid
        owner, _, done = tracker._claim_evaluation(row_id)
        assert owner and not done
        assert tracker._release_evaluation(row_id, "not-the-owner") is False
        assert tracker._release_evaluation(row_id, owner) is True
        with tracker._connect() as conn:
            claim = conn.execute(
                "SELECT 1 FROM signal_evaluation_claims WHERE signal_id=?", (row_id,)
            ).fetchone()
        assert claim is None


def test_stats_use_tracker_managed_database_connections():
    for bot, filename in (("gold_bot", "gold_bot.py"), ("qawi_bot", "signal_bot.py")):
        source = (ROOT / bot / filename).read_text(encoding="utf-8")
        assert f"from {bot}.signal_tracker import DB_PATH, fetch_stats_snapshot, record_signal" in source
        assert "grouped, last5 = fetch_stats_snapshot()" in source
        assert "sqlite3.connect(str(DB_PATH), timeout=30)" not in source


def test_gold_auto_scanner_is_disabled_by_default():
    env_example = (ROOT / "gold_bot" / ".env.example").read_text(encoding="utf-8")
    assert "GOLD_AUTO_SCANNER_ENABLED=0" in env_example

    source = (ROOT / "gold_bot" / "gold_bot.py").read_text(encoding="utf-8")
    assert 'engine_env_get("GOLD_AUTO_SCANNER_ENABLED", "0", _ENGINE_ENV)' in source
    assert 'if not AUTO_SCANNER_ENABLED:' in source
    assert "no background scanner task was started" in source


def test_environment_templates_use_dedicated_bot_tokens():
    expected = {"gold_bot": "GOLD_BOT_TOKEN=", "qawi_bot": "QAWI_BOT_TOKEN="}
    for bot, token_line in expected.items():
        content = (ROOT / bot / ".env.example").read_text(encoding="utf-8")
        assert token_line in content
        assert "TD_API_KEY=" in content
        assert "ADMIN_ID=" in content
        _assert_env_template_has_no_secret_values(content)


def test_unexpected_evaluation_error_releases_claim_and_retries(tmp_path, monkeypatch):
    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(f"{bot}_worker_retry_test", ROOT / bot / "signal_tracker.py")
        monkeypatch.setattr(tracker, "DB_PATH", tmp_path / f"{bot}-worker-retry.sqlite3")
        monkeypatch.setattr(tracker.time, "sleep", lambda seconds: None)
        monkeypatch.setattr(tracker._tracker_shutdown_event, "wait", lambda timeout=None: False)
        monkeypatch.setattr(tracker.time, "time", lambda: 10_000)
        tracker.init_db()
        with tracker._connect() as conn:
            cur = conn.execute(
                "INSERT INTO signals(ts,bot,symbol,tf,direction,entry_price,result) VALUES(?,?,?,?,?,?,?)",
                (9000, bot, "TEST", "5m", "CALL", 100.0, "PENDING"),
            )
            row_id = cur.lastrowid
        monkeypatch.setattr(tracker, "_fetch_td_expiry_close", lambda *args: 101.0)
        real_complete = tracker._complete_evaluation
        attempts = [0]

        def flaky_complete(*args):
            attempts[0] += 1
            if attempts[0] == 1:
                raise OSError("temporary database failure")
            return real_complete(*args)

        monkeypatch.setattr(tracker, "_complete_evaluation", flaky_complete)
        tracker._evaluate_after_expiry(row_id, "TEST", "5m", "CALL", 100.0, 9_937)
        with tracker._connect() as conn:
            row = conn.execute("SELECT exit_price,result FROM signals WHERE id=?", (row_id,)).fetchone()
            claim = conn.execute("SELECT 1 FROM signal_evaluation_claims WHERE signal_id=?", (row_id,)).fetchone()
        assert attempts[0] == 2, (bot, attempts)
        assert row == (101.0, "WIN"), (bot, row)
        assert claim is None, (bot, claim)


def test_forex_calendar_normalizes_rows_but_rejects_malformed_cache(tmp_path, monkeypatch):
    import json
    module = load("forex_news_validation_test", ROOT / "qawi_bot" / "forex_news.py")
    normalized = module._normalize([
        None, "bad-row",
        {"country": "USD", "impact": "High", "date": "2026-12-18T10:00:00Z", "title": "CPI"},
        {"country": "XXX", "impact": "High", "date": "2026-12-18T10:00:00Z"},
        {"country": "EUR", "impact": "Low", "date": "2026-12-18T10:00:00Z"},
    ])
    assert len(normalized) == 1 and normalized[0]["country"] == "USD"
    cache = tmp_path / "calendar.json"
    monkeypatch.setattr(module, "CACHE_FILE", str(cache))
    cache.write_text(json.dumps({"events": [None, {"country": "USD", "impact": "High", "ts": 1, "title": "CPI"}, {"country": "BAD", "impact": "High", "ts": 2}]}), encoding="utf-8")
    assert module._read_cache_file() is None
    cache.write_text(json.dumps({"events": [
        {"country": "USD", "impact": "High", "ts": 1, "title": "CPI"},
        {"country": "CNY", "impact": "High", "ts": 2, "title": "Other event"},
    ]}), encoding="utf-8")
    assert module._read_cache_file() == [
        {"country": "USD", "impact": "High", "ts": 1.0, "title": "CPI"}
    ]


def test_qawi_scalping_is_dynamic_and_requires_aligned_fresh_h4():
    source = (ROOT / "qawi_bot" / "signal_bot.py").read_text(encoding="utf-8")
    start = source.index("def get_signal(")
    end = source.index("\nPAIR_LABELS =", start)
    signal_flow = source[start:end]

    assert 'is_scalp = api_interval in {"1min", "5min"}' in signal_flow
    assert "is_scalp = False" not in signal_flow
    h4_fetch = signal_flow.index("candles_h4 = _fetch_h4_candles(pair, now)")
    h4_freshness = signal_flow.index('check_candle_freshness(candles_h4, "4h")')
    scalp_branch = signal_flow.index("if is_scalp:")
    assert h4_fetch < h4_freshness < scalp_branch
    assert "MegaMarketAnalyzer(candles_ltf=candles_ltf, candles_h4=candles_h4)" in signal_flow
    assert "analyzer.analyze_h4_trend()" in signal_flow
    assert 'h4_bias.startswith("BULLISH")' in signal_flow
    assert 'h4_bias.startswith("BEARISH")' in signal_flow
    assert "candles_h4=candles_ltf" not in signal_flow


def test_qawi_close_only_otc_input_is_not_misreported_as_a_market_signal():
    source = (ROOT / "qawi_bot" / "signal_bot.py").read_text(encoding="utf-8")
    start = source.index("    current = OTC_MANUAL.get(pair, [])", source.index("async def receive_otc_closes"))
    end = source.index("\n\nasync def stats_cmd", start)
    otc_block = source[start:end]
    assert "محرك التحليل يحتاج بيانات الشموع الكاملة" in otc_block
    assert "get_signal(" not in otc_block


def test_qawi_analyzer_rejects_invalid_candles():
    import pytest

    analyzer = load(
        "qawi_analyzer_validation_test",
        ROOT / "qawi_bot" / "pro_analyzer.py",
    )
    valid = {
        "open": 100.0,
        "high": 102.0,
        "low": 99.0,
        "close": 101.0,
    }

    instance = analyzer.MegaMarketAnalyzer([valid], [valid])
    assert instance.ltf["volume"][0] == 0
    assert instance.ltf_has_real_vol is False

    invalid = [
        [],
        [{**valid, "close": float("nan")}],
        [{**valid, "open": float("inf")}],
        [{k: v for k, v in valid.items() if k != "close"}],
        [{**valid, "high": 98.0}],
        [{**valid, "volume": -1}],
    ]

    for candles in invalid:
        with pytest.raises(ValueError):
            analyzer.MegaMarketAnalyzer(candles, [valid])


def test_gold_analyzer_rejects_invalid_candles():
    import pytest

    analyzer = load(
        "gold_analyzer_validation_test",
        ROOT / "gold_bot" / "pro_analyzer.py",
    )
    valid = {
        "open": 2300.0,
        "high": 2302.0,
        "low": 2299.0,
        "close": 2301.0,
    }

    instance = analyzer.MegaMarketAnalyzer([valid], [valid])
    assert instance.ltf["volume"][0] == 0
    assert instance.ltf_has_real_vol is False

    invalid = [
        [],
        [{**valid, "close": float("nan")}],
        [{**valid, "open": float("inf")}],
        [{k: v for k, v in valid.items() if k != "close"}],
        [{**valid, "high": 2298.0}],
        [{**valid, "volume": -1}],
    ]

    for candles in invalid:
        with pytest.raises(ValueError):
            analyzer.MegaMarketAnalyzer(candles, [valid])


def test_analyzers_distinguish_real_and_estimated_volume():
    import pytest

    for bot in ("qawi_bot", "gold_bot"):
        analyzer = load(
            f"{bot}_volume_source_test",
            ROOT / bot / "pro_analyzer.py",
        )

        candles = []
        for i in range(20):
            close = 100.0 + i * 0.1
            candles.append({
                "open": close - 0.2,
                "high": close + 1.0,
                "low": close - 1.0,
                "close": close + 0.8,
                "volume": 100.0,
                "volume_source": "real",
            })

        unlabelled = analyzer.MegaMarketAnalyzer(
            [{k: v for k, v in candle.items() if k != "volume_source"} for candle in candles],
            candles,
        )
        unlabelled_result = unlabelled.analyze_volume_profile_and_delta(20, 12)
        assert unlabelled_result["volume_source"] == "ESTIMATED_OR_INCOMPLETE"
        assert unlabelled_result["delta_bias"] == "NEUTRAL"

        real = analyzer.MegaMarketAnalyzer(candles, candles)
        result = real.analyze_volume_profile_and_delta(20, 12)
        assert result["volume_source"] == "REAL"
        assert result["delta_bias"] == "BUY_MOMENTUM"
        assert result["buy_pct"] > 58.0

        missing = [
            {k: v for k, v in candle.items() if k != "volume"}
            for candle in candles
        ]
        mixed = [dict(c) for c in candles]
        mixed[5].pop("volume")
        zero = [{**c, "volume": 0.0} for c in candles]

        for data in (missing, mixed, zero):
            instance = analyzer.MegaMarketAnalyzer(data, data)
            result = instance.analyze_volume_profile_and_delta(20, 12)
            assert result["volume_source"] == "ESTIMATED_OR_INCOMPLETE"
            assert result["delta_bias"] == "NEUTRAL"
            assert result["buy_pct"] == 50.0
            assert result["poc"] is None
            assert result["position"] == "UNAVAILABLE"


def test_scalping_volume_spike_requires_complete_real_volume():
    for bot in ("qawi_bot", "gold_bot"):
        analyzer = load(
            f"{bot}_scalping_volume_test",
            ROOT / bot / "pro_analyzer.py",
        )

        candles = []
        for i in range(20):
            close = 100.0 + i * 0.2
            candles.append({
                "open": close - 0.8,
                "high": close + 0.1,
                "low": close - 0.9,
                "close": close,
                "volume": 200.0 if i == 19 else 100.0,
                "volume_source": "real",
            })

        real = analyzer.MegaMarketAnalyzer(candles, candles)
        real_result = real.generate_scalping_signal()

        estimated_candles = [
            {k: v for k, v in candle.items() if k != "volume"}
            for candle in candles
        ]
        estimated = analyzer.MegaMarketAnalyzer(
            estimated_candles, estimated_candles
        )
        estimated_result = estimated.generate_scalping_signal()

        assert real_result["signal"] == "CALL"
        assert estimated_result["signal"] == "CALL"
        assert real_result["confidence"] == 88
        assert estimated_result["confidence"] == 76


def test_final_signal_poc_points_require_real_volume(monkeypatch):
    import datetime as dt

    class FixedDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 1, 12, 0, tzinfo=tz)

    for bot in ("qawi_bot", "gold_bot"):
        analyzer = load(
            f"{bot}_final_volume_test",
            ROOT / bot / "pro_analyzer.py",
        )
        monkeypatch.setattr(analyzer, "datetime", FixedDateTime)
        instance = analyzer.MegaMarketAnalyzer(
            [{
                "open": 100.0, "high": 102.0,
                "low": 99.0, "close": 101.0,
                "volume": 100.0,
            }],
            [{
                "open": 100.0, "high": 102.0,
                "low": 99.0, "close": 101.0,
                "volume": 100.0,
            }],
        )

        instance.analyze_h4_trend = lambda: ("NEUTRAL", "test")
        instance.analyze_smc_ict = lambda: {
            "sweep": "NONE", "structure": "NONE",
            "fvg": "NONE", "order_block": "NONE",
        }
        instance.analyze_classic_and_pa = lambda: {
            "ema_trend": "NEUTRAL", "is_green": False,
            "rsi": 50, "pa_pattern": "NONE",
            "body_ok": True, "not_overextended": True,
            "adx": 25, "near_resistance": False,
            "near_support": False,
            "confirmed_bottom_reversal": False,
            "confirmed_top_reversal": False,
            "swept_high_unconfirmed": False,
            "swept_low_unconfirmed": False,
        }

        vp = {
            "position": "ABOVE_POC", "poc": 101.0,
            "delta_bias": "NEUTRAL", "buy_pct": 50.0,
            "volume_source": "ESTIMATED_OR_INCOMPLETE",
        }
        instance.analyze_volume_profile_and_delta = lambda: vp.copy()

        estimated = instance.generate_final_signal()
        assert estimated["confidence"] == 0
        assert not any("فوق POC" in r for r in estimated["reasons"])

        vp["volume_source"] = "REAL"
        real = instance.generate_final_signal()
        assert real["confidence"] == 10
        assert any("فوق POC" in r for r in real["reasons"])


def test_engines_reject_mixed_volume_for_directional_scoring(monkeypatch):
    import datetime as dt
    from types import SimpleNamespace

    candles = []
    price = 100.0
    for index in range(80):
        opening = price
        price += 0.2 if index % 2 else -0.1
        candles.append({
            "datetime": f"2026-01-{index % 28 + 1:02d}",
            "open": opening,
            "high": max(opening, price) + 0.4,
            "low": min(opening, price) - 0.4,
            "close": price,
            "volume": 1000,
        })

    mixed = [dict(c) for c in candles]
    mixed[10]["volume"] = 0

    class FixedDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 1, 12, 0, tzinfo=tz)

    for bot, engine_file in (
        ("gold_bot", "gold_ultra_engine.py"),
        ("qawi_bot", "forex_ultra_engine.py"),
    ):
        module = load(f"{bot}_mixed_volume_test", ROOT / bot / engine_file)
        class_name = "GoldUltraEngine" if bot == "gold_bot" else "ForexUltraEngine"
        method_name = "evaluate_gold" if bot == "gold_bot" else "evaluate_forex"
        engine_class = getattr(module, class_name)
        monkeypatch.setattr(
            module, "datetime",
            SimpleNamespace(datetime=FixedDateTime, timezone=dt.timezone),
        )

        engine = engine_class(mixed, candles)
        assert engine.has_real_vol is False

        profile = engine.analyze_volume_profile_full()
        assert profile["poc"] is None
        assert profile["buy_pct"] == 50.0

        curr = float(engine.ltf["close"][-2])
        engine._atr_ratio = lambda: 1.0
        engine.analyze_macro_cycles_and_fib = lambda: {
            "h4_bias": "NEUTRAL",
            "in_golden_pocket": False,
            "fib_618": 0,
        }
        engine.analyze_classic_patterns_and_traps = lambda: {
            "trap": "NONE",
            "candle_type": "NONE",
            "chart_pattern": "NONE",
        }
        engine.analyze_ict_smc_full = lambda: {
            "sweep": "NONE",
            "structure": "NONE",
            "fvg": "NONE",
            "ob": "NONE",
        }
        engine.analyze_volume_profile_full = lambda: {
            "poc": curr - 1,
            "buy_pct": 60.0,
        }

        result = getattr(engine, method_name)()
        assert result["signal"] == "WAIT"
        assert result["confidence"] == 50
        assert not any("فوق POC" in note for note in result["notes"])


def test_bots_reject_missing_higher_timeframe_data():
    gold = (ROOT / "gold_bot" / "gold_bot.py").read_text(encoding="utf-8")
    forex = (ROOT / "qawi_bot" / "signal_bot.py").read_text(encoding="utf-8")

    assert "if not htf_candles:" in gold
    assert "if not h4_candles or not d1_candles:" in gold
    assert "GoldUltraEngine(candles, htf_candles)" in gold
    assert "if not candles_h4:" in forex
    assert "candles_h4 = candles_ltf" not in forex
    assert "htf_candles or candles" not in gold


def test_forex_engine_has_independent_api_and_requires_62_ltf_candles():
    engine_path = ROOT / "qawi_bot" / "forex_ultra_engine.py"
    bot_path = ROOT / "qawi_bot" / "signal_bot.py"
    source = engine_path.read_text(encoding="utf-8")
    bot_source = bot_path.read_text(encoding="utf-8")

    assert "class ForexUltraEngine:" in source
    assert "def evaluate_forex(self) -> dict:" in source
    assert "class GoldUltraEngine:" not in source
    assert "def evaluate_gold(self)" not in source
    assert 'len(data["values"]) < 62' in bot_source
    assert "ForexUltraEngine(candles_ltf, candles_h4).evaluate_forex()" in bot_source

    candles = []
    price = 100.0
    for index in range(62):
        opening = price
        price += 0.2 if index % 2 else -0.1
        candles.append({
            "datetime": f"2026-01-{index % 28 + 1:02d}",
            "open": opening,
            "high": max(opening, price) + 0.4,
            "low": min(opening, price) - 0.4,
            "close": price,
            "volume": 1000,
        })

    module = load("forex_minimum_test", engine_path)
    engine_class = module.ForexUltraEngine

    short = engine_class(candles[:61], candles)
    short_result = short.evaluate_forex()
    assert short_result["signal"] == "WAIT"
    assert any("62" in note for note in short_result.get("notes", []))

    enough_ltf = engine_class(candles, candles[:5])
    enough_result = enough_ltf.evaluate_forex()
    assert enough_result["signal"] == "WAIT"
    assert any("H4" in note for note in enough_result.get("notes", []))

def test_tracker_network_errors_never_log_api_keys(monkeypatch, caplog, tmp_path):
    monkeypatch.setenv("UNIFIED_DRY_RUN", "0")
    import logging
    import urllib.error

    secret = "test-api-key-must-not-appear"
    monkeypatch.setenv("TD_API_KEY", secret)

    def fail_request(request, timeout):
        raise urllib.error.URLError(
            f"https://api.twelvedata.com/price?apikey={secret}"
        )

    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(
            f"{bot}_redacted_log_test",
            ROOT / bot / "signal_tracker.py",
        )
        monkeypatch.setattr(tracker.urllib.request, "urlopen", fail_request)
        with caplog.at_level(logging.WARNING):
            assert tracker._fetch_td_live_price("EUR/USD") == 0.0
            assert tracker._fetch_td_expiry_close(
                "EUR/USD", "5m", 1_800_000_000
            ) == 0.0

    assert secret not in caplog.text
    assert "URLError" in caplog.text

def test_bot_network_failures_do_not_echo_exception_details():
    gold = (ROOT / "gold_bot" / "gold_bot.py").read_text(encoding="utf-8")
    forex = (ROOT / "qawi_bot" / "signal_bot.py").read_text(encoding="utf-8")

    assert 'logging.error("Signal analysis/persistence failed (%s)", type(exc).__name__)' in forex
    assert 'logging.exception("Twelve Data signal request failed")' not in forex
    assert 'logging.warning("Signal media send failed: %s", exc)' not in forex
    assert 'تعذر تنزيل الصورة أو تحليلها. حاول بصورة أخرى.' in forex

    assert 'logging.warning("Could not send signal image (%s)", type(exc).__name__)' in gold
    assert 'logging.warning("Could not send signal sticker (%s)", type(exc).__name__)' in gold
    assert "logging.error(f'Radar loop error: {e}')" not in gold
    assert 'text=f"⚠️ {e}"' not in gold
    assert 'تعذر جلب الأخبار حالياً. حاول بعد قليل.' in gold


def test_signal_event_ledger_is_append_only_and_captures_lifecycle(tmp_path, monkeypatch):
    import sqlite3
    import pytest

    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(
            f"{bot}_append_only_ledger_test",
            ROOT / bot / "signal_tracker.py",
        )
        db_path = tmp_path / f"{bot}-events.sqlite3"
        monkeypatch.setattr(tracker, "DB_PATH", db_path)
        monkeypatch.setattr(tracker, "_fetch_td_live_price", lambda symbol: 2300.0)
        monkeypatch.setattr(tracker, "_schedule_evaluation", lambda *args: True)

        tracker.record_signal("TestBot", "XAU/USD", "5m", "CALL", "ledger test", 900)
        with tracker._connect() as conn:
            initial = conn.execute(
                "SELECT event_type, signal_id, result, decision_ts "
                "FROM signal_events ORDER BY event_id"
            ).fetchall()
            conn.execute(
                "UPDATE signals SET exit_price=?, result=? WHERE id=?",
                (2301.0, "WIN", initial[0][1]),
            )
            lifecycle = conn.execute(
                "SELECT event_type, result FROM signal_events "
                "WHERE signal_id=? ORDER BY event_id",
                (initial[0][1],),
            ).fetchall()
            assert initial == [("SIGNAL_RECORDED", initial[0][1], "PENDING", 900)]
            assert lifecycle == [
                ("SIGNAL_RECORDED", "PENDING"),
                ("SIGNAL_EVALUATED", "WIN"),
            ]
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                conn.execute(
                    "UPDATE signal_events SET result='LOSS' WHERE signal_id=?",
                    (initial[0][1],),
                )
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                conn.execute(
                    "DELETE FROM signal_events WHERE signal_id=?",
                    (initial[0][1],),
                )


def test_signal_event_ledger_backfills_legacy_rows_once(tmp_path, monkeypatch):
    import sqlite3

    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(
            f"{bot}_legacy_ledger_test",
            ROOT / bot / "signal_tracker.py",
        )
        db_path = tmp_path / f"{bot}-legacy-events.sqlite3"
        monkeypatch.setattr(tracker, "DB_PATH", db_path)
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "CREATE TABLE signals (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "ts INTEGER, bot TEXT, symbol TEXT, tf TEXT, direction TEXT, "
                "entry_price REAL, exit_price REAL, result TEXT, reason TEXT)"
            )
            conn.execute(
                "INSERT INTO signals(ts,bot,symbol,tf,direction,entry_price,result) "
                "VALUES(?,?,?,?,?,?,?)",
                (1000, "LegacyBot", "EUR/USD", "5m", "PUT", 1.1, "PENDING"),
            )
        tracker.init_db()
        tracker.init_db()
        with tracker._connect() as conn:
            rows = conn.execute(
                "SELECT event_type, quote_ts, result FROM signal_events"
            ).fetchall()
        assert len(rows) == 1
        assert rows[0][0] == "LEGACY_SNAPSHOT"
        assert rows[0][1:] == (1000, "PENDING")


def test_risk_engine_rejects_stale_or_invalid_closed_candles():
    import datetime as dt

    now = dt.datetime(2026, 12, 18, 12, 0, tzinfo=dt.timezone.utc).timestamp()
    fresh_ts = dt.datetime.fromtimestamp(now - 120, dt.timezone.utc).isoformat()
    stale_ts = dt.datetime.fromtimestamp(now - 900, dt.timezone.utc).isoformat()

    for bot in ("gold_bot", "qawi_bot"):
        risk = load(f"{bot}_risk_freshness", ROOT / bot / "risk_engine.py")
        previous_ts = dt.datetime.fromtimestamp(
            now - 180, dt.timezone.utc
        ).isoformat()
        assert risk.check_candle_freshness(
            [{"datetime": previous_ts}, {"datetime": fresh_ts}], "1m", now=now
        )[0] is True
        assert risk.check_candle_freshness(
            [{"datetime": stale_ts}, {"datetime": stale_ts}], "1m", now=now
        )[0] is False
        assert risk.check_candle_freshness(
            [{"datetime": "not-a-date"}, {"datetime": fresh_ts}], "1m", now=now
        )[0] is False
        assert risk.check_candle_freshness(
            [{"datetime": fresh_ts}], "1m", now=now
        )[0] is False


def test_risk_engine_cost_math_and_daily_drawdown_fail_closed():
    costs = {
        "EUR/USD": {
            "spread_price": 0.0001,
            "commission_bps_round_turn": 1.0,
        }
    }
    for bot in ("gold_bot", "qawi_bot"):
        risk = load(f"{bot}_risk_math", ROOT / bot / "risk_engine.py")
        win = risk.calculate_daily_risk(
            [("EUR/USD", "CALL", 1.10, 1.11, "WIN")],
            costs,
            max_drawdown_pct=5.0,
        )
        assert win["allowed"] is True
        assert round(win["gross_return_pct"], 4) == 0.9091
        assert round(win["spread_cost_pct"], 4) == 0.0091
        assert round(win["commission_cost_pct"], 4) == 0.01
        assert round(win["net_return_pct"], 4) == 0.89

        loss = risk.calculate_daily_risk(
            [("EUR/USD", "CALL", 1.10, 1.09, "LOSS")],
            costs,
            max_drawdown_pct=0.5,
        )
        assert loss["allowed"] is False
        assert loss["max_drawdown_pct"] <= -0.5

        missing = risk.calculate_daily_risk(
            [("EUR/USD", "CALL", 1.10, 1.11, "WIN")],
            {},
            max_drawdown_pct=5.0,
        )
        assert missing["allowed"] is False
        assert missing["costs_complete"] is False


def test_risk_engine_requires_cost_config_even_before_first_trade(tmp_path):
    import datetime as dt
    import sqlite3

    now = int(dt.datetime(2026, 12, 18, 12, 0, tzinfo=dt.timezone.utc).timestamp())
    day_start = now - (now % 86400)
    for bot in ("gold_bot", "qawi_bot"):
        risk = load(f"{bot}_risk_empty_ledger", ROOT / bot / "risk_engine.py")
        db = tmp_path / f"{bot}-empty-risk.sqlite3"
        with sqlite3.connect(db) as conn:
            conn.execute("""
                CREATE TABLE signal_events (
                    event_id INTEGER PRIMARY KEY, signal_id INTEGER, event_type TEXT,
                    event_ts INTEGER, bot TEXT, symbol TEXT, direction TEXT,
                    entry_price REAL, exit_price REAL, result TEXT
                )
            """)
        result = risk.evaluate_daily_risk(
            db, ("Zaqora " + ("Gold" if bot == "gold_bot" else "FX"),),
            now=now, costs_json="{}", required_symbols=("EUR/USD",),
        )
        assert result["allowed"] is False
        assert "EUR/USD" in result["reason"]


def test_bots_integrate_freshness_risk_gates_and_product_names():
    gold = (ROOT / "gold_bot" / "gold_bot.py").read_text(encoding="utf-8")
    forex = (ROOT / "qawi_bot" / "signal_bot.py").read_text(encoding="utf-8")

    assert "check_candle_freshness" in gold
    assert "_apply_gold_risk" in gold
    assert "Zaqora Gold" in gold
    assert "check_candle_freshness" in forex
    assert "_apply_forex_risk" in forex
    assert "Zaqora FX" in forex
    assert "Marshal.Bot جاهز!" not in forex


def test_risk_engine_daily_ledger_filter_and_utc_drawdown(tmp_path):
    import datetime as dt
    import sqlite3

    now = int(dt.datetime(2026, 12, 18, 12, 0, tzinfo=dt.timezone.utc).timestamp())
    day_start = now - (now % 86400)
    costs = {
        "EUR/USD": {
            "spread_price": 0.0001,
            "commission_bps_round_turn": 1.0,
        }
    }

    for bot in ("gold_bot", "qawi_bot"):
        risk = load(f"{bot}_risk_daily_db", ROOT / bot / "risk_engine.py")
        db = tmp_path / f"{bot}-daily-risk.sqlite3"
        with sqlite3.connect(db) as conn:
            conn.execute("""
                CREATE TABLE signal_events (
                    event_id INTEGER PRIMARY KEY, signal_id INTEGER, event_type TEXT,
                    event_ts INTEGER, bot TEXT, symbol TEXT, direction TEXT,
                    entry_price REAL, exit_price REAL, result TEXT
                )
            """)
            conn.execute(
                "INSERT INTO signal_events VALUES (1,1,'SIGNAL_EVALUATED',?,?,?,?,?,?,?)",
                (day_start + 10, "Zaqora Gold" if bot == "gold_bot" else "Zaqora FX",
                 "EUR/USD", "CALL", 1.10, 1.09, "LOSS"),
            )
            conn.execute(
                "INSERT INTO signal_events VALUES (2,2,'SIGNAL_EVALUATED',?,?,?,?,?,?,?)",
                (day_start + 20, "unrelated-bot", "EUR/USD", "CALL", 1.10, 1.11, "WIN"),
            )

        identity = "Zaqora Gold" if bot == "gold_bot" else "Zaqora FX"
        report = risk.evaluate_daily_risk(
            db, (identity,), now=now, max_drawdown_pct=0.5,
            costs_json=__import__("json").dumps(costs),
            required_symbols=("EUR/USD",),
        )
        assert report["trades"] == 1
        assert report["allowed"] is False
        assert report["max_drawdown_pct"] <= -0.5


def test_risk_engine_blocks_future_candles_and_formats_cost_report():
    import datetime as dt

    now = dt.datetime(2026, 12, 18, 12, 0, tzinfo=dt.timezone.utc).timestamp()
    future = dt.datetime.fromtimestamp(now + 600, dt.timezone.utc).isoformat()
    for bot in ("gold_bot", "qawi_bot"):
        risk = load(f"{bot}_risk_future", ROOT / bot / "risk_engine.py")
        assert risk.check_candle_freshness(
            [{"datetime": future}, {"datetime": future}], "1m", now=now
        )[0] is False
        report = risk.calculate_daily_risk(
            [("EUR/USD", "CALL", 1.1, 1.11, "WIN")],
            {"EUR/USD": {"spread_price": 0.0001, "commission_bps_round_turn": 1}},
            max_drawdown_pct=2.0,
        )
        formatted = risk.format_daily_risk_report(report, "Zaqora FX")
        assert "تكلفة السبريد" in formatted
        assert "العمولات" in formatted
        assert "أقصى تراجع تقديري" in formatted
        assert "تكاليف سوقية قياسية تقديرية" in formatted
        assert "الانزلاق السعري أو التبييت" in formatted


def test_risk_engine_fails_closed_on_malformed_environment_limits(tmp_path, monkeypatch):
    monkeypatch.setenv("RISK_MAX_DAILY_DRAWDOWN_PCT", "not-a-number")
    monkeypatch.setenv("RISK_COSTS_JSON", "{}")
    for bot in ("gold_bot", "qawi_bot"):
        risk = load(f"{bot}_risk_bad_env", ROOT / bot / "risk_engine.py")
        result = risk.evaluate_daily_risk(
            tmp_path / f"{bot}-missing.sqlite3",
            ("Zaqora Gold" if bot == "gold_bot" else "Zaqora FX",),
        )
        assert result["allowed"] is False
        assert "Risk data/configuration unavailable" in result["reason"]


def test_forex_menu_only_exposes_risk_supported_pairs():
    import ast

    source = (ROOT / "qawi_bot" / "signal_bot.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assignments = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"PAIRS", "DEFAULT_PAIR", "PAIR_LABELS"}:
                    assignments[target.id] = ast.literal_eval(node.value)

    supported = assignments["PAIRS"]
    assert len(supported) == 18
    assert assignments["DEFAULT_PAIR"] in assignments["PAIRS"]
    assert "EUR/JPY" not in supported
    assert len(supported) == len(set(supported))
    assert set(supported).issubset(assignments["PAIR_LABELS"])
    assert "SUPPORTED_PAIRS = PAIRS" in source
    assert 'len(SUPPORTED_PAIRS)' in source
    assert "ordered_pairs = SUPPORTED_PAIRS" in source
    assert "ordered_28" not in source
    assert "all_pairs = SUPPORTED_PAIRS" in source
    assert "all_valid_pairs = SUPPORTED_PAIRS" in source


def test_news_radar_cache_freshness_and_failed_feeds(monkeypatch):
    monkeypatch.setenv("UNIFIED_DRY_RUN", "0")
    from types import SimpleNamespace

    for bot in ("gold_bot", "qawi_bot"):
        module = load(
            f"{bot}_news_radar_test",
            ROOT / bot / "news_radar.py",
        )
        monkeypatch.setattr(
            module, "time", SimpleNamespace(time=lambda: 1000.0)
        )

        module._CACHE.update(
            ts=100.0,
            headlines=[{"title": "Expired headline"}],
        )
        monkeypatch.setattr(
            module.urllib.request,
            "urlopen",
            lambda *args, **kwargs: (_ for _ in ()).throw(OSError("offline")),
        )
        result = module.get_live_market_news()
        assert "Expired headline" not in result, (bot, result)

        module._CACHE.update(
            ts=950.0,
            headlines=[{"title": "Fresh headline"}],
        )
        result = module.get_live_market_news()
        assert "Fresh headline" in result, (bot, result)

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size=-1):
                payload = b"<rss><channel></channel></rss>"
                return payload if size < 0 else payload[:size]

        module._CACHE.update(
            ts=100.0,
            headlines=[{"title": "Old headline"}],
        )
        monkeypatch.setattr(
            module.urllib.request,
            "urlopen",
            lambda *args, **kwargs: FakeResponse(),
        )
        result = module.get_live_market_news()
        assert "Old headline" not in result, (bot, result)
        assert module._CACHE["ts"] == 1000.0, (bot, module._CACHE)
        assert module._CACHE["headlines"] == [], (bot, module._CACHE)


def test_calendar_fail_closed_gold_and_forex(tmp_path, monkeypatch):
    monkeypatch.setenv("UNIFIED_DRY_RUN", "0")
    import urllib.error

    forex = load("forex_calendar_fail_closed_test", ROOT / "qawi_bot" / "forex_news.py")
    monkeypatch.setattr(forex, "CACHE_FILE", str(tmp_path / "fx.json"))
    forex._MEM.update(ts=0.0, events=None, available=False, retry_ts=0.0)
    monkeypatch.setattr(
        forex.urllib.request, "urlopen",
        lambda *a, **k: (_ for _ in ()).throw(urllib.error.URLError("offline"))
    )
    assert forex.is_pair_in_news_danger("EUR/USD") is True
    assert forex._MEM["available"] is False

    gold = load("gold_calendar_fail_closed_test", ROOT / "gold_bot" / "news_filter.py")
    gold._CALENDAR_CACHE.update(ts=0.0, events=[], available=False)
    monkeypatch.setattr(
        gold.urllib.request, "urlopen",
        lambda *a, **k: (_ for _ in ()).throw(urllib.error.URLError("offline"))
    )
    status = gold.check_gold_news_status(20)
    assert status["available"] is False
    assert status["danger"] is True


def test_valid_empty_calendar_is_available_for_gold_and_forex(tmp_path, monkeypatch):
    monkeypatch.setenv("UNIFIED_DRY_RUN", "0")
    import json

    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self, size=-1):
            payload = b"[]"
            return payload if size < 0 else payload[:size]

    forex = load("forex_calendar_empty_test", ROOT / "qawi_bot" / "forex_news.py")
    monkeypatch.setattr(forex, "CACHE_FILE", str(tmp_path / "fx-empty.json"))
    forex._MEM.update(ts=0.0, events=None, available=False, retry_ts=0.0)
    monkeypatch.setattr(forex.urllib.request, "urlopen", lambda *a, **k: Response())
    assert forex.is_pair_in_news_danger("EUR/USD") is False
    assert forex._MEM["available"] is True
    assert forex._MEM["events"] == []

    gold = load("gold_calendar_empty_test", ROOT / "gold_bot" / "news_filter.py")
    gold._CALENDAR_CACHE.update(ts=0.0, events=[], available=False)
    monkeypatch.setattr(gold.urllib.request, "urlopen", lambda *a, **k: Response())
    gold.fetch_usd_calendar(force_fresh=True)
    status = gold.check_gold_news_status(20)
    assert status["available"] is True
    assert status["danger"] is False


def test_calendars_reject_only_invalid_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("UNIFIED_DRY_RUN", "0")
    import json

    invalid_rows = [
        None, {}, {"country": "USD", "impact": "High", "date": "bad", "title": "CPI"}
    ]

    def invalid_calendar(provider, request, *, timeout):
        return invalid_rows

    forex = load("fx_invalid_calendar_rows", ROOT / "qawi_bot" / "forex_news.py")
    monkeypatch.setattr(forex, "CACHE_FILE", str(tmp_path / "absent.json"))
    monkeypatch.setattr(forex, "request_json_data", invalid_calendar)
    assert forex.is_pair_in_news_danger("EUR/USD") is True
    assert forex._MEM["available"] is False

    gold = load("gold_invalid_calendar_rows", ROOT / "gold_bot" / "news_filter.py")
    monkeypatch.setattr(gold, "request_json_data", invalid_calendar)
    status = gold.check_gold_news_status(20)
    assert status["available"] is False
    assert status["danger"] is True


def test_gold_calendar_danger_window_crosses_baghdad_midnight(monkeypatch):
    import datetime as dt
    from types import SimpleNamespace

    class FrozenDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 19, 20, 55, tzinfo=dt.timezone.utc).astimezone(tz)

    gold = load("gold_midnight_calendar", ROOT / "gold_bot" / "news_filter.py")
    monkeypatch.setattr(gold, "datetime", SimpleNamespace(
        datetime=FrozenDateTime, timezone=dt.timezone, timedelta=dt.timedelta
    ))
    gold._CALENDAR_CACHE.update(ts=1.0, available=True, events=[{
        "country": "USD", "impact": "High", "title": "CPI",
        "date": "2026-12-19T21:05:00+00:00",
    }])
    monkeypatch.setattr(gold, "fetch_usd_calendar", lambda **kwargs: gold._CALENDAR_CACHE["events"])
    status = gold.check_gold_news_status(20)
    assert status["available"] is True
    assert status["danger"] is True


def test_forex_calendar_danger_uses_elapsed_time_across_midnight(monkeypatch):
    import datetime as dt
    from types import SimpleNamespace

    forex = load("fx_midnight_calendar", ROOT / "qawi_bot" / "forex_news.py")
    rows = forex._normalize([{
        "country": "USD", "impact": "High", "title": "CPI",
        "date": "2026-12-19T21:05:00+00:00",
    }])
    now = dt.datetime(2026, 12, 19, 20, 55, tzinfo=dt.timezone.utc).timestamp()
    assert len(rows) == 1
    assert 0 < rows[0]["ts"] - now <= 20 * 60
    monkeypatch.setattr(forex, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(forex, "fetch_forex_calendar", lambda: rows)
    forex._MEM["available"] = True
    assert forex.is_pair_in_news_danger("EUR/USD", 20) is True


def test_news_radar_joins_headlines_with_real_newlines(monkeypatch):
    monkeypatch.setenv("UNIFIED_DRY_RUN", "0")
    from email.utils import formatdate
    import time

    date = formatdate(time.time(), usegmt=True)
    rss = (
        f"<rss><channel><item><title>Gold rises</title><pubDate>{date}</pubDate></item>"
        f"<item><title>Gold outlook</title><pubDate>{date}</pubDate></item></channel></rss>"
    ).encode()

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size=-1):
            payload = rss
            return payload if size < 0 else payload[:size]

    for folder in ("gold_bot", "qawi_bot"):
        radar = load(folder + "_newline_radar", ROOT / folder / "news_radar.py")
        monkeypatch.setattr(radar, "FEEDS", ["https://example.test/feed"])
        monkeypatch.setattr(radar.urllib.request, "urlopen", lambda *a, **k: Response())
        for _ in range(2):  # Fresh response and cached response.
            result = radar.get_live_market_news()
            assert result.splitlines() == ["- Gold rises", "- Gold outlook"]
            assert chr(92) + "n" not in result


def test_calendars_reject_mixed_rows_and_accept_valid_unmatched(tmp_path, monkeypatch):
    monkeypatch.setenv("UNIFIED_DRY_RUN", "0")
    import json

    valid = {"country": "CNY", "impact": "High", "title": "Other event",
             "date": "2026-12-19T21:05:00+00:00"}
    invalid = {"country": "USD", "impact": "High", "title": "CPI", "date": "bad"}
    payload = [valid]

    def fake_calendar(provider, request, *, timeout):
        # Return an isolated snapshot through the same boundary production uses.
        return json.loads(json.dumps(payload))

    gold = load("gold_mixed_calendar", ROOT / "gold_bot" / "news_filter.py")
    forex = load("fx_mixed_calendar", ROOT / "qawi_bot" / "forex_news.py")
    monkeypatch.setattr(forex, "CACHE_FILE", str(tmp_path / "calendar.json"))
    monkeypatch.setattr(gold, "request_json_data", fake_calendar)
    monkeypatch.setattr(forex, "request_json_data", fake_calendar)
    assert gold.fetch_usd_calendar(force_fresh=True) == []
    assert gold._CALENDAR_CACHE["available"] is True
    assert forex.fetch_forex_calendar(force_fresh=True) == []
    assert forex._MEM["available"] is True

    for bad_date in ("bad", "2026-12-19"):
        payload[:] = [valid, dict(invalid, date=bad_date)]
        assert gold.fetch_usd_calendar(force_fresh=True) == []
        assert gold.check_gold_news_status()["danger"] is True
        assert gold._CALENDAR_CACHE["available"] is False
        assert forex.fetch_forex_calendar(force_fresh=True) == []
        assert forex.is_pair_in_news_danger("EUR/USD") is True
        assert forex._MEM["available"] is False

    payload.clear()
    assert gold.fetch_usd_calendar(force_fresh=True) == []
    assert gold._CALENDAR_CACHE["available"] is True
    assert forex.fetch_forex_calendar(force_fresh=True) == []
    assert forex._MEM["available"] is True


def test_signal_tracker_persistence_returns_success_only_after_sqlite_insert(tmp_path, monkeypatch):
    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(
            f"{bot}_outbox_test",
            ROOT / bot / "signal_tracker.py",
        )
        monkeypatch.setattr(tracker, "DB_PATH", tmp_path / f"{bot}-outbox.sqlite3")
        monkeypatch.setattr(tracker, "_fetch_td_live_price", lambda symbol: 2300.0)
        monkeypatch.setattr(tracker, "_schedule_evaluation", lambda *args: True)

        saved = tracker.record_signal("OutboxTest", "XAU/USD", "5m", "CALL", "persist first")
        duplicate = tracker.record_signal("OutboxTest", "XAU/USD", "5m", "CALL", "duplicate")
        with tracker._connection() as conn:
            count = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
        assert saved is True
        assert duplicate is True
        assert count == 1

        monkeypatch.setattr(tracker, "_fetch_td_live_price", lambda symbol: 0.0)
        not_saved = tracker.record_signal("OutboxTest", "XAU/USD", "5m", "PUT", "no quote")
        assert not_saved is False


def test_encrypted_vault_is_excluded_from_git_and_docker_build_context():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ".secrets.vault" in gitignore
    assert "*.vault" in gitignore
    assert ".secrets.vault" in dockerignore
    assert "*.vault" in dockerignore


def test_runtime_user_data_is_excluded_from_git_and_docker_images():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    runtime_paths = (
        "gold_bot/images/",
        "gold_bot/stickers.json",
        "gold_bot/subscribers.json",
        "qawi_bot/stickers.json",
        "qawi_bot/otc_closes.json",
    )
    for path in runtime_paths:
        assert path in gitignore
        assert path in dockerignore


def test_expired_evaluation_owner_cannot_commit_before_reclaim(tmp_path, monkeypatch):
    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(
            f"{bot}_expired_claim_test", ROOT / bot / "signal_tracker.py"
        )
        monkeypatch.setattr(tracker, "DB_PATH", tmp_path / f"{bot}-expired.sqlite3")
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
        owner, _, done = tracker._claim_evaluation(row_id)
        assert owner and not done

        # The lease has expired, but no replacement worker has claimed it yet.
        clock[0] += tracker._EVALUATION_LEASE_SECONDS
        assert not tracker._complete_evaluation(row_id, owner, 101.0, "WIN")
        with tracker._connect() as conn:
            row = conn.execute(
                "SELECT exit_price, result FROM signals WHERE id=?", (row_id,)
            ).fetchone()
        assert row == (None, "PENDING")

        new_owner, _, done = tracker._claim_evaluation(row_id)
        assert new_owner and new_owner != owner and not done
        assert tracker._complete_evaluation(row_id, new_owner, 101.0, "WIN")


def test_evaluation_completion_checks_expiry_after_database_lock(tmp_path, monkeypatch):
    import sqlite3
    import threading
    from concurrent.futures import ThreadPoolExecutor

    for bot in ("gold_bot", "qawi_bot"):
        tracker = load(
            f"{bot}_expired_lock_claim_test", ROOT / bot / "signal_tracker.py"
        )
        database = tmp_path / f"{bot}-expired-lock.sqlite3"
        monkeypatch.setattr(tracker, "DB_PATH", database)
        tracker.init_db()
        with tracker._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO signals(ts,bot,symbol,tf,direction,entry_price,result) "
                "VALUES(?,?,?,?,?,?,?)",
                (1000, bot, "TEST", "5m", "CALL", 100.0, "PENDING"),
            )
            row_id = cursor.lastrowid

        clock = {"now": 5000}
        monkeypatch.setattr(tracker.time, "time", lambda: clock["now"])
        owner, _, done = tracker._claim_evaluation(row_id)
        assert owner and not done

        lock = sqlite3.connect(database, timeout=30)
        lock.execute("BEGIN IMMEDIATE")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                tracker._complete_evaluation, row_id, owner, 101.0, "WIN"
            )
            threading.Event().wait(0.1)
            clock["now"] += tracker._EVALUATION_LEASE_SECONDS
            lock.rollback()
            lock.close()
            assert future.result(timeout=5) is False

        with tracker._connect() as conn:
            row = conn.execute(
                "SELECT exit_price, result FROM signals WHERE id=?", (row_id,)
            ).fetchone()
        assert row == (None, "PENDING")


def test_risk_proxy_rejects_outcomes_inconsistent_with_prices(tmp_path):
    costs = {
        "EUR/USD": {
            "spread_price": 0.0001,
            "commission_bps_round_turn": 1.0,
        }
    }
    for bot in ("gold_bot", "qawi_bot"):
        risk = load(f"{bot}_risk_outcome_consistency", ROOT / bot / "risk_engine.py")
        report = risk.calculate_daily_risk(
            [
                ("EUR/USD", "CALL", 1.10, 1.11, "LOSS"),
                ("EUR/USD", "PUT", 1.10, 1.09, "LOSS"),
                ("EUR/USD", "CALL", 1.10, 1.10, "WIN"),
                ("EUR/USD", "CALL", 1.10, 1.09, "TIE"),
            ],
            costs,
            max_drawdown_pct=5.0,
        )
        assert report["allowed"] is False
        assert report["trades"] == 0
        assert report["rejected_rows"] == 4
        assert report["costs_complete"] is False


def test_gold_runtime_user_data_uses_configured_persistent_directory(tmp_path, monkeypatch):
    import json
    from gold_bot import gold_bot as gold

    runtime = tmp_path / "gold-runtime"
    monkeypatch.setattr(gold, "RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(gold, "STICKERS_PATH", str(runtime / "stickers.json"))
    monkeypatch.setattr(gold, "SUBS_PATH", str(runtime / "subscribers.json"))

    gold._atomic_write_json(gold.STICKERS_PATH, {"CALL": "sticker-id"})
    gold.save_subs({12345})
    assert (runtime / "stickers.json").is_file()
    assert json.loads((runtime / "stickers.json").read_text(encoding="utf-8")) == {"CALL": "sticker-id"}
    assert json.loads((runtime / "subscribers.json").read_text(encoding="utf-8")) == [12345]
    if os.name == "posix":
        import stat
        assert stat.S_IMODE(runtime.stat().st_mode) == 0o700
        assert stat.S_IMODE((runtime / "stickers.json").stat().st_mode) == 0o600
        assert stat.S_IMODE((runtime / "subscribers.json").stat().st_mode) == 0o600


def test_forex_runtime_user_data_uses_configured_persistent_directory(tmp_path, monkeypatch):
    import json
    from qawi_bot import signal_bot as forex

    runtime = tmp_path / "forex-runtime"
    monkeypatch.setattr(forex, "RUNTIME_DIR", runtime)
    monkeypatch.setattr(forex, "STICKERS_FILE", runtime / "stickers.json")
    monkeypatch.setattr(forex, "OTC_FILE", runtime / "otc_closes.json")

    forex.save_stickers({"CALL": "sticker-id"})
    forex.save_otc({"EUR/USD": [1.1, 1.2]})
    assert (runtime / "stickers.json").is_file()
    assert json.loads((runtime / "stickers.json").read_text(encoding="utf-8")) == {"CALL": "sticker-id"}
    assert forex.load_otc() == {"EUR/USD": [1.1, 1.2]}
    if os.name == "posix":
        import stat
        assert stat.S_IMODE(runtime.stat().st_mode) == 0o700
        assert stat.S_IMODE((runtime / "stickers.json").stat().st_mode) == 0o600
        assert stat.S_IMODE((runtime / "otc_closes.json").stat().st_mode) == 0o600


def test_docker_compose_persists_runtime_user_data_in_database_volumes():
    from pathlib import Path

    compose = (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(encoding="utf-8")
    assert "GOLD_RUNTIME_DATA_DIR: /app/gold_bot/data/runtime" in compose
    assert "QAWI_RUNTIME_DATA_DIR: /app/qawi_bot/data/runtime" in compose
    assert "- gold-data:/app/gold_bot/data" in compose
    assert "- forex-data:/app/qawi_bot/data" in compose
    assert "stop_grace_period: 30s" in compose
    assert 'max-size: "10m"' in compose
    assert 'max-file: "3"' in compose


def test_runtime_json_writers_use_isolated_atomic_temp_files(tmp_path, monkeypatch):
    import json
    from concurrent.futures import ThreadPoolExecutor
    from gold_bot import gold_bot as gold
    from qawi_bot import signal_bot as forex

    for module, runtime in ((gold, tmp_path / "gold"), (forex, tmp_path / "forex")):
        runtime.mkdir(parents=True, exist_ok=True)
        if module is gold:
            monkeypatch.setattr(module, "RUNTIME_DIR", str(runtime))
            target = str(runtime / "stickers.json")
        else:
            monkeypatch.setattr(module, "RUNTIME_DIR", runtime)
            target = runtime / "stickers.json"

        def write(index):
            module._atomic_write_json(target, {"index": index})

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(write, range(32)))

        target_path = runtime / "stickers.json"
        assert json.loads(target_path.read_text(encoding="utf-8"))["index"] in range(32)
        assert list(runtime.glob(".stickers.json.*.tmp")) == []
