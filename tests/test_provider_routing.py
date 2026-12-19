"""Regression tests for market-data provider coordinator routing."""
import importlib


def test_gold_candles_use_shared_provider_coordinator(monkeypatch):
    module = importlib.import_module("gold_bot.gold_bot")
    calls = []
    monkeypatch.setattr(module, "TD_KEY", "test-key")
    monkeypatch.setattr(module, "request_json", lambda provider, request, *, timeout: (calls.append((provider, timeout, request.full_url)) or {"values": [{"close": str(i)} for i in range(10)]}))
    candles = module.fetch_gold_candles("5min", 10)
    assert len(candles) == 10
    assert calls[0][0:2] == ("twelve_data", 10)
    assert "symbol=XAU%2FUSD" in calls[0][2]


def test_forex_h4_candles_use_shared_provider_coordinator(monkeypatch):
    module = importlib.import_module("qawi_bot.signal_bot")
    calls = []
    monkeypatch.setattr(module, "TD_KEY", "test-key")
    monkeypatch.setattr(module, "_H4_CACHE", {})
    monkeypatch.setattr(module, "request_json", lambda provider, request, *, timeout: (calls.append((provider, timeout, request.full_url)) or {"values": [{"close": str(i)} for i in range(20)]}))
    candles = module._fetch_h4_candles("EUR/USD", 123.0)
    assert len(candles) == 20
    assert calls[0][0:2] == ("twelve_data", 8)
    assert "symbol=EUR%2FUSD" in calls[0][2]


def test_gold_price_comparison_uses_shared_provider_coordinator(monkeypatch):
    module = importlib.import_module("gold_bot.news_filter")
    calls = []
    monkeypatch.setattr(module, "_get_td_key", lambda: "test-key")
    monkeypatch.setattr(module, "_PRICE_SNAP_CACHE", {"ts": 0.0, "text": ""})
    monkeypatch.setattr(module, "request_json", lambda provider, request, *, timeout: (calls.append((provider, timeout, request.full_url)) or {"values": [{"close": "2050.0"}, {"close": "2040.0"}]}))
    result = module.get_gold_price_comparison()
    assert result
    assert calls[0][0:2] == ("twelve_data", 8)
    assert "symbol=XAU%2FUSD" in calls[0][2]



def test_forex_primary_candles_use_shared_provider_coordinator(monkeypatch):
    module = importlib.import_module("qawi_bot.signal_bot")
    calls = []
    candles = [
        {
            "datetime": f"2026-12-20 00:{i:02d}:00",
            "open": "1.1000",
            "high": "1.1010",
            "low": "1.0990",
            "close": "1.1005",
            "volume": "100",
        }
        for i in range(70)
    ]
    monkeypatch.setattr(module, "TD_KEY", "test-key")
    monkeypatch.setattr(module, "_CACHE", {})
    monkeypatch.setattr(
        module,
        "request_json",
        lambda provider, request, *, timeout: (
            calls.append((provider, timeout, request.full_url)) or {"values": candles}
        ),
    )
    monkeypatch.setattr(module, "check_candle_freshness", lambda *args: (True, ""))
    monkeypatch.setattr(module, "_fetch_h4_candles", lambda pair, now: candles[:20])
    monkeypatch.setattr(module.fn, "is_pair_in_news_danger", lambda *args: False)

    class _Analyzer:
        def __init__(self, *args, **kwargs):
            pass

        def evaluate_forex(self):
            return {"signal": "WAIT", "confidence": 0, "notes": []}

    monkeypatch.setattr(module, "ForexUltraEngine", _Analyzer)

    direction, _ = module.get_signal("EUR/USD", "5min")

    assert direction == "WAIT"
    assert len(calls) == 1
    assert calls[0][0:2] == ("twelve_data", 8)
    assert "symbol=EUR%2FUSD" in calls[0][2]
