from __future__ import annotations

import importlib
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest


BAGHDAD = ZoneInfo("Asia/Baghdad")


def make_candles(count: int, interval_seconds: int, closed_bar_age_seconds: int) -> list[dict]:
    """Build deterministic-shaped OHLC bars; the penultimate bar is closed."""
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    closed_bar_time = now - timedelta(seconds=closed_bar_age_seconds)
    first_time = closed_bar_time - timedelta(seconds=(count - 2) * interval_seconds)
    candles = []
    price = 1.1000
    for index in range(count):
        opening = price
        price += 0.0002 if index % 2 else -0.0001
        candles.append({
            "datetime": (first_time + timedelta(seconds=index * interval_seconds))
                .astimezone(BAGHDAD).strftime("%Y-%m-%d %H:%M:%S"),
            "open": opening,
            "high": max(opening, price) + 0.0003,
            "low": min(opening, price) - 0.0003,
            "close": price,
            "volume": 1000,
        })
    return candles


def test_gold_analysis_rejects_stale_ltf_before_engine_or_signal(monkeypatch):
    gold = importlib.import_module("gold_bot.gold_bot")
    monkeypatch.setattr(gold, "_CACHE", {})
    stale = make_candles(70, 300, 3600)
    monkeypatch.setattr(gold, "fetch_gold_candles", lambda *_args, **_kwargs: stale)
    monkeypatch.setattr(
        gold, "get_htf_gold",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("HTF must not be fetched for stale LTF")),
    )

    direction, report = gold.analyze_gold("5m")

    assert direction == "WAIT"
    assert "Stale market data" in report


def test_qawi_analysis_rejects_stale_ltf_before_h4_or_signal(monkeypatch):
    qawi = importlib.import_module("qawi_bot.signal_bot")
    monkeypatch.setattr(qawi, "_CACHE", {})
    stale = make_candles(70, 60, 3600)
    monkeypatch.setattr(qawi, "request_json", lambda *_args, **_kwargs: {"values": list(reversed(stale))})
    monkeypatch.setattr(
        qawi, "_fetch_h4_candles",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("H4 must not be fetched for stale LTF")),
    )

    direction, note = qawi.get_signal("EUR/USD", "1min")

    assert direction == "WAIT"
    assert "Stale market data" in note


@pytest.mark.parametrize("h4_count", [0, 10, 19])
def test_qawi_scalping_rejects_missing_or_insufficient_h4(monkeypatch, h4_count):
    qawi = importlib.import_module("qawi_bot.signal_bot")
    monkeypatch.setattr(qawi, "_CACHE", {})
    ltf = make_candles(70, 60, 60)
    h4 = make_candles(h4_count, 4 * 3600, 4 * 3600) if h4_count else []
    monkeypatch.setattr(qawi, "request_json", lambda *_args, **_kwargs: {"values": list(reversed(ltf))})
    monkeypatch.setattr(qawi, "_fetch_h4_candles", lambda *_args, **_kwargs: h4)
    monkeypatch.setattr(qawi.fn, "is_pair_in_news_danger", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(
        qawi, "MegaMarketAnalyzer",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("scalping engine must not run without 20 H4 bars")),
    )

    direction, note = qawi.get_signal("EUR/USD", "1min")

    assert direction == "WAIT"
    assert "H4" in note


def test_dry_run_validation_environment_is_fail_closed():
    assert os.environ.get("UNIFIED_DRY_RUN") == "1"
    for name in (
        "GOLD_BROADCAST_ENABLED",
        "GOLD_AUTO_SCANNER_ENABLED",
        "QAWI_BROADCAST_ENABLED",
        "QAWI_AUTO_SCANNER_ENABLED",
    ):
        assert os.environ.get(name) == "0"
