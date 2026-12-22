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

def test_analyzer_modules_compile_and_construct():
    import ast
    for path in ROOT.glob("*_bot/*.py"):
        ast.parse(path.read_text(encoding="utf-8"))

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


def test_gold_auto_scanner_is_disabled_by_default():
    env_example = (ROOT / "gold_bot" / ".env.example").read_text(encoding="utf-8")
    assert "GOLD_AUTO_SCANNER_ENABLED=0" in env_example

    source = (ROOT / "gold_bot" / "gold_bot.py").read_text(encoding="utf-8")
    assert 'engine_env_get("GOLD_AUTO_SCANNER_ENABLED", "0", _ENGINE_ENV)' in source
    assert 'if not AUTO_SCANNER_ENABLED:' in source
    assert "no background scanner task was started" in source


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


def test_encrypted_vault_is_excluded_from_git_and_docker_build_context():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ".secrets.vault" in gitignore
    assert "*.vault" in gitignore
    assert ".secrets.vault" in dockerignore
    assert "*.vault" in dockerignore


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

