from types import SimpleNamespace

import pytest

from unified_bot.ctrader_readonly import (
    CTraderConfigurationError, CTraderReadOnlyConfig, canonical_symbol,
    select_symbol, trendbar_to_ohlcv, validate_bars,
)


def test_config_requires_demo_readonly_and_all_credentials():
    env = {
        "CTRADER_ENV": "demo", "CTRADER_READ_ONLY": "1",
        "CTRADER_CLIENT_ID": "app", "CTRADER_CLIENT_SECRET": "secret",
        "CTRADER_ACCESS_TOKEN": "access", "CTRADER_ACCOUNT_ID": "123",
    }
    assert CTraderReadOnlyConfig.from_env(env).account_id == 123
    with pytest.raises(CTraderConfigurationError):
        CTraderReadOnlyConfig.from_env({**env, "CTRADER_ENV": "live"})
    with pytest.raises(CTraderConfigurationError):
        CTraderReadOnlyConfig.from_env({**env, "CTRADER_READ_ONLY": "0"})


@pytest.mark.parametrize(("raw", "expected"), [
    ("XAUUSD", "XAUUSD"), ("XAU/USD", "XAUUSD"), ("GOLD", "XAUUSD"),
    ("EUR/USD", "EURUSD"), ("EURUSD", "EURUSD"), ("GBPUSD", None),
])
def test_symbol_aliases(raw, expected):
    assert canonical_symbol(raw) == expected


def test_symbol_lookup_must_be_unambiguous():
    one = SimpleNamespace(symbolName="EURUSD", symbolId=7)
    assert select_symbol([one], "EUR/USD") is one
    with pytest.raises(ValueError):
        select_symbol([one, SimpleNamespace(symbolName="EUR/USD", symbolId=8)], "EURUSD")


def test_trendbar_conversion_uses_relative_price_deltas_and_tick_volume():
    bar = SimpleNamespace(
        low=110000, deltaOpen=1000, deltaHigh=3000, deltaClose=2000,
        utcTimestampInMinutes=17900000, volume=456,
    )
    result = trendbar_to_ohlcv(bar, digits=5)
    assert result["open"] == 1.11
    assert result["high"] == 1.13
    assert result["low"] == 1.1
    assert result["close"] == 1.12
    assert result["volume"] == 456
    assert result["volume_source"] == "ctrader_tick_volume"


def test_validate_bars_rejects_short_duplicate_or_invalid_data():
    sample = {"datetime": "2026-12-20 00:00:00", "open": 1.1, "high": 1.2,
              "low": 1.0, "close": 1.1, "volume": 10}
    with pytest.raises(ValueError):
        validate_bars([sample], minimum=2)
    with pytest.raises(ValueError):
        validate_bars([sample, sample], minimum=2)
    bad = {**sample, "high": 0.9}
    with pytest.raises(ValueError):
        validate_bars([sample, {**bad, "datetime": "2026-12-20 01:00:00"}], minimum=2)
