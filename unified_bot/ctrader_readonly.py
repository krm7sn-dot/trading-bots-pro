"""Read-only cTrader Open API helpers and isolated diagnostics support."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

PERIODS = ("M1", "M5", "M15", "M30", "H1", "H4")
SYMBOL_ALIASES = {"XAUUSD": frozenset({"XAUUSD", "GOLD"}), "EURUSD": frozenset({"EURUSD"})}


class CTraderConfigurationError(ValueError):
    """Missing or unsafe cTrader configuration."""


@dataclass(frozen=True)
class CTraderReadOnlyConfig:
    client_id: str
    client_secret: str
    access_token: str
    account_id: int
    environment: str = "demo"
    read_only: bool = True

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None):
        env = os.environ if environ is None else environ
        if str(env.get("CTRADER_ENV", "demo")).strip().lower() != "demo":
            raise CTraderConfigurationError("Only CTRADER_ENV=demo is supported.")
        if str(env.get("CTRADER_READ_ONLY", "1")).strip().lower() not in {"1", "true", "yes", "on"}:
            raise CTraderConfigurationError("CTRADER_READ_ONLY must remain enabled.")
        client_id = str(env.get("CTRADER_CLIENT_ID", "")).strip()
        client_secret = str(env.get("CTRADER_CLIENT_SECRET", "")).strip()
        access_token = str(env.get("CTRADER_ACCESS_TOKEN", "")).strip()
        account_text = str(env.get("CTRADER_ACCOUNT_ID", "")).strip()
        if not all((client_id, client_secret, access_token, account_text.isdigit())):
            raise CTraderConfigurationError(
                "CTRADER_CLIENT_ID, CTRADER_CLIENT_SECRET, CTRADER_ACCESS_TOKEN and numeric CTRADER_ACCOUNT_ID are required."
            )
        account_id = int(account_text)
        if account_id <= 0:
            raise CTraderConfigurationError("CTRADER_ACCOUNT_ID must be positive.")
        return cls(client_id, client_secret, access_token, account_id)


def canonical_symbol(value: str) -> str | None:
    normalized = "".join(ch for ch in str(value).upper() if ch.isalnum())
    for canonical, aliases in SYMBOL_ALIASES.items():
        if normalized in aliases:
            return canonical
    return None


def select_symbol(symbols: list[Any], requested: str) -> Any:
    target = canonical_symbol(requested)
    matches = [
        item for item in symbols
        if canonical_symbol(getattr(item, "symbolName", getattr(item, "name", ""))) == target
    ]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one cTrader symbol for {target or requested}; found {len(matches)}.")
    return matches[0]


def trendbar_to_ohlcv(bar: Any, *, digits: int = 5) -> dict[str, Any]:
    """Convert cTrader relative trendbar prices to decimal OHLC and tick volume."""
    low_raw = int(bar.low)
    scale = Decimal(100000)
    low = Decimal(low_raw) / scale
    values = {
        "open": Decimal(low_raw + int(bar.deltaOpen)) / scale,
        "high": Decimal(low_raw + int(bar.deltaHigh)) / scale,
        "low": low,
        "close": Decimal(low_raw + int(bar.deltaClose)) / scale,
    }
    quantum = Decimal(1).scaleb(-int(digits))
    prices = {key: float(Decimal(value).quantize(quantum, rounding=ROUND_HALF_UP)) for key, value in values.items()}
    start = datetime.fromtimestamp(int(bar.utcTimestampInMinutes) * 60, tz=timezone.utc)
    return {"datetime": start.strftime("%Y-%m-%d %H:%M:%S"), **prices,
            "volume": int(bar.volume), "volume_source": "ctrader_tick_volume"}


def validate_bars(bars: list[dict[str, Any]], *, minimum: int = 20) -> list[dict[str, Any]]:
    if len(bars) < minimum:
        raise ValueError(f"Incomplete cTrader history: expected at least {minimum} bars, received {len(bars)}.")
    ordered = sorted(bars, key=lambda item: item["datetime"])
    if len({item["datetime"] for item in ordered}) != len(ordered):
        raise ValueError("cTrader history contains duplicate candle timestamps.")
    for item in ordered:
        if not all(item.get(key) is not None for key in ("open", "high", "low", "close", "volume")):
            raise ValueError("cTrader history contains incomplete OHLCV candles.")
        if item["high"] < max(item["open"], item["close"], item["low"]):
            raise ValueError("cTrader candle has an invalid high.")
        if item["low"] > min(item["open"], item["close"], item["high"]):
            raise ValueError("cTrader candle has an invalid low.")
    return ordered
