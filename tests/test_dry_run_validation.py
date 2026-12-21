from __future__ import annotations

import importlib
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest


BAGHDAD = ZoneInfo("Asia/Baghdad")


@pytest.fixture(autouse=True)
def _disable_admin_only_in_dry_run_tests(monkeypatch):
    monkeypatch.setenv("ADMIN_COMMANDS_ONLY", "0")
    for mod_name in ("gold_bot.gold_bot", "qawi_bot.signal_bot"):
        mod = importlib.import_module(mod_name)
        monkeypatch.setattr(mod, "ADMIN_COMMANDS_ONLY", False)


def make_candles(count: int, interval_seconds: int, closed_bar_age_seconds: int) -> list[dict]:
    """Build normalized OHLC bars; every returned candle is closed."""
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    closed_bar_time = now - timedelta(seconds=closed_bar_age_seconds)
    first_time = closed_bar_time - timedelta(seconds=(count - 1) * interval_seconds)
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


@pytest.mark.parametrize("h4_count", [0, 10, 19])
def test_gold_scalping_rejects_missing_or_insufficient_h4(monkeypatch, h4_count):
    gold = importlib.import_module("gold_bot.gold_bot")
    monkeypatch.setattr(gold, "_CACHE", {})
    ltf = make_candles(70, 300, 300)
    h4 = make_candles(h4_count, 4 * 3600, 4 * 3600) if h4_count else []
    monkeypatch.setattr(gold, "fetch_gold_candles", lambda *_args, **_kwargs: ltf)
    monkeypatch.setattr(gold, "get_htf_gold", lambda *_args, **_kwargs: h4)
    monkeypatch.setattr(
        gold, "MegaMarketAnalyzer",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("Gold scalp engine must not run without sufficient H4")),
    )

    direction, report = gold.analyze_gold("scalp")

    assert direction == "WAIT"
    assert "H4" in report


def test_gold_scalping_rejects_opposing_h4_bias(monkeypatch):
    gold = importlib.import_module("gold_bot.gold_bot")
    monkeypatch.setattr(gold, "_CACHE", {})
    ltf = make_candles(70, 300, 300)
    h4 = make_candles(60, 4 * 3600, 4 * 3600)
    monkeypatch.setattr(gold, "fetch_gold_candles", lambda *_args, **_kwargs: ltf)
    monkeypatch.setattr(gold, "get_htf_gold", lambda *_args, **_kwargs: h4)

    class FakeAnalyzer:
        def __init__(self, candles_ltf, candles_h4):
            assert candles_h4 is h4

        def analyze_h4_trend(self):
            return "BEARISH", "H4 bearish"

        def generate_scalping_signal(self):
            return {"signal": "CALL", "confidence": 80, "reasons": ["test scalp"]}

    monkeypatch.setattr(gold, "MegaMarketAnalyzer", FakeAnalyzer)
    direction, report = gold.analyze_gold("scalp")

    assert direction == "WAIT"
    assert "H4" in report
    assert "معاكس" in report


def test_gold_scalping_allows_h4_aligned_signal(monkeypatch):
    gold = importlib.import_module("gold_bot.gold_bot")
    monkeypatch.setattr(gold, "_CACHE", {})
    ltf = make_candles(70, 300, 300)
    h4 = make_candles(60, 4 * 3600, 4 * 3600)
    monkeypatch.setattr(gold, "fetch_gold_candles", lambda *_args, **_kwargs: ltf)
    monkeypatch.setattr(gold, "get_htf_gold", lambda *_args, **_kwargs: h4)

    class FakeAnalyzer:
        def __init__(self, candles_ltf, candles_h4):
            assert candles_h4 is h4

        def analyze_h4_trend(self):
            return "BULLISH", "H4 bullish"

        def generate_scalping_signal(self):
            return {"signal": "CALL", "confidence": 80, "reasons": ["test scalp"]}

    monkeypatch.setattr(gold, "MegaMarketAnalyzer", FakeAnalyzer)
    monkeypatch.setattr(gold, "_apply_gold_risk", lambda direction, report: (direction, report))
    direction, report = gold.analyze_gold("scalp")

    assert direction == "CALL"
    assert "تأكيد H4" in report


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
def test_gold_scalping_context_identifies_h4_timeframe(monkeypatch):
    gold = importlib.import_module("gold_bot.gold_bot")
    monkeypatch.setattr(gold, "_CACHE", {})
    ltf = make_candles(70, 300, 300)
    h4 = make_candles(60, 4 * 3600, 4 * 3600)
    monkeypatch.setattr(gold, "fetch_gold_candles", lambda *_args, **_kwargs: ltf)
    monkeypatch.setattr(gold, "get_htf_gold", lambda *_args, **_kwargs: h4)

    class FakeAnalyzer:
        def __init__(self, candles_ltf, candles_h4):
            assert candles_ltf is ltf
            assert candles_h4 is h4

        def analyze_h4_trend(self):
            return "BULLISH", "H4 bullish"

        def generate_scalping_signal(self):
            return {"signal": "CALL", "confidence": 80, "reasons": ["test scalp"]}

    monkeypatch.setattr(gold, "MegaMarketAnalyzer", FakeAnalyzer)
    monkeypatch.setattr(gold, "_apply_gold_risk", lambda direction, report: (direction, report))
    context = {}

    direction, _ = gold.analyze_gold("scalp", context)

    assert direction == "CALL"
    assert context["timeframe"] == "5min"
    assert context["htf_timeframe"] == "4h"
