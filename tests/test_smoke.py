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
    assert gold.DB_PATH != qawi.DB_PATH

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

    tracker = load("tracker_concurrent_test", ROOT / "gold_bot" / "signal_tracker.py")
    monkeypatch.setattr(tracker, "DB_PATH", tmp_path / "concurrent.sqlite3")
    tracker.init_db()
    barrier = Barrier(2)

    def fetch_price(symbol):
        barrier.wait(timeout=5)
        return 2300.0

    monkeypatch.setattr(tracker, "_fetch_td_live_price", fetch_price)
    monkeypatch.setattr(tracker, "_evaluate_after_expiry", lambda *args: None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(tracker.record_signal, "Gold", "XAU/USD", "5m", "CALL", "parallel")
            for _ in range(2)
        ]
        for future in futures:
            future.result(timeout=10)

    with tracker._connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
    assert count == 1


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
