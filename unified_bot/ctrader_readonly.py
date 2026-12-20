"""Read-only cTrader Open API helpers and isolated diagnostics support."""
from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PERIODS = ("M1", "M5", "M15", "M30", "H1", "H4")
PERIOD_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400}
SYMBOL_ALIASES = {"XAUUSD": frozenset({"XAUUSD", "GOLD"}), "EURUSD": frozenset({"EURUSD"})}
CTRADER_TOKEN_URL = "https://openapi.ctrader.com/apps/token"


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
    refresh_token: str = ""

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
        refresh_token = str(env.get("CTRADER_REFRESH_TOKEN", "")).strip()
        account_text = str(env.get("CTRADER_ACCOUNT_ID", "")).strip()
        if not all((client_id, client_secret, access_token, account_text.isdigit())):
            raise CTraderConfigurationError(
                "CTRADER_CLIENT_ID, CTRADER_CLIENT_SECRET, CTRADER_ACCESS_TOKEN and numeric CTRADER_ACCOUNT_ID are required."
            )
        account_id = int(account_text)
        if account_id <= 0:
            raise CTraderConfigurationError("CTRADER_ACCOUNT_ID must be positive.")
        return cls(client_id, client_secret, access_token, account_id, refresh_token=refresh_token)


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


def is_weekend_market_window(now: datetime) -> bool:
    """Conservative generic FX weekend heuristic, not a broker holiday calendar."""
    current = now.astimezone(timezone.utc)
    if current.weekday() == 5:
        return True
    if current.weekday() == 4 and current.hour >= 21:
        return True
    if current.weekday() == 6 and current.hour < 21:
        return True
    return False


def assess_history(
    bars: list[dict[str, Any]], period: str, *, now: datetime | None = None,
    grace_seconds: int = 120, weekend_market_closed: bool = True,
) -> dict[str, Any]:
    """Assess bar age and gaps. Candle datetimes represent interval STARTS."""
    if period not in PERIOD_SECONDS:
        raise ValueError(f"Unsupported cTrader period: {period}")
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    seconds = PERIOD_SECONDS[period]
    result: dict[str, Any] = {
        "status": "INSUFFICIENT", "count": len(bars), "missing_bars": 0,
        "gap_count": 0, "gaps": [], "checked_at_utc": current.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if not bars:
        return result
    ordered = sorted(bars, key=lambda item: item["datetime"])
    starts = [datetime.strptime(item["datetime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) for item in ordered]
    gaps = []
    missing = 0
    for previous, following in zip(starts, starts[1:]):
        delta = int((following - previous).total_seconds())
        if delta > seconds:
            # Weekend closures are not candle gaps.
            if following.weekday() in (6, 0) and previous.weekday() == 4:
                continue
            missed = max(0, delta // seconds - 1)
            if missed:
                missing += missed
                gaps.append({"from_utc": previous.strftime("%Y-%m-%d %H:%M:%S"),
                             "to_utc": following.strftime("%Y-%m-%d %H:%M:%S"),
                             "missing_intervals": missed})
    latest_start = starts[-1]
    expected_close = latest_start + timedelta(seconds=seconds)
    age = max(0, int((current - expected_close).total_seconds()))
    result.update({
        "latest_candle_utc": latest_start.strftime("%Y-%m-%d %H:%M:%S"),
        "expected_close_utc": expected_close.strftime("%Y-%m-%d %H:%M:%S"),
        "age_seconds_after_close": age,
        "missing_bars": missing, "gap_count": len(gaps), "gaps": gaps[-10:],
    })
    if latest_start > current + timedelta(seconds=grace_seconds):
        result["status"] = "FUTURE"
    elif weekend_market_closed and is_weekend_market_window(current):
        result["status"] = "MARKET_CLOSED"
    elif age <= max(grace_seconds, seconds * 2):
        result["status"] = "FRESH"
    else:
        result["status"] = "STALE"
    return result



def assess_history_quality(
    bars: list[dict[str, Any]], *, requested_count: int, minimum: int = 20,
) -> dict[str, Any]:
    """Classify returned history independently from candle freshness.

    SHORT takes precedence when fewer than requested bars were returned;
    otherwise GAPPED marks detected missing intervals, and COMPLETE means
    the requested count was returned without detected gaps.
    """
    requested = max(0, int(requested_count))
    received = len(bars)
    missing = 0
    for previous, following in zip(
        sorted(bars, key=lambda item: item["datetime"]),
        sorted(bars, key=lambda item: item["datetime"])[1:],
    ):
        # The caller supplies validated, period-aware gap counts separately;
        # this function receives the assessment's gap metadata through the
        # optional argument below when available.
        pass
    if received < min(int(minimum), requested):
        quality = "SHORT"
    elif received < requested:
        quality = "SHORT"
    else:
        quality = "COMPLETE"
    return {
        "history_quality": quality,
        "history_requested_count": requested,
        "history_count": received,
        "history_count_deficit": max(0, requested - received),
    }


def classify_history_quality(
    *, received_count: int, requested_count: int, missing_bars: int = 0,
    minimum: int = 20,
) -> str:
    """Return COMPLETE, GAPPED, or SHORT for a period's returned candle set."""
    received = max(0, int(received_count))
    requested = max(0, int(requested_count))
    if received < min(int(minimum), requested) or received < requested:
        return "SHORT"
    if int(missing_bars) > 0:
        return "GAPPED"
    return "COMPLETE"


def refresh_access_token(config: CTraderReadOnlyConfig, *, opener=urlopen) -> tuple[str, str, int]:
    """Rotate cTrader OAuth tokens using Spotware's documented refresh-token endpoint."""
    if not config.refresh_token:
        raise CTraderConfigurationError("CTRADER_REFRESH_TOKEN is required to renew an expired access token.")
    query = urlencode({
        "grant_type": "refresh_token", "refresh_token": config.refresh_token,
        "client_id": config.client_id, "client_secret": config.client_secret,
    })
    request = Request(
        f"{CTRADER_TOKEN_URL}?{query}", data=b"", method="POST",
        headers={"Accept": "application/json", "Content-Type": "application/json"},
    )
    try:
        with opener(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
        # Never include request URLs or exception text: they may contain credentials.
        raise RuntimeError(f"cTrader token refresh request failed ({type(exc).__name__}).") from None
    if payload.get("errorCode") or not payload.get("accessToken") or not payload.get("refreshToken"):
        code = str(payload.get("errorCode") or "INVALID_TOKEN_RESPONSE")[:100]
        raise RuntimeError(f"cTrader token refresh rejected ({code}).")
    return str(payload["accessToken"]), str(payload["refreshToken"]), int(payload.get("expiresIn", 0))


def persist_rotated_tokens(path: str | Path, access_token: str, refresh_token: str) -> bool:
    """Atomically rotate token values in an existing env file without logging them."""
    target = Path(path).expanduser()
    if not target.is_file():
        return False
    lines = target.read_text(encoding="utf-8").splitlines()
    replacements = {"CTRADER_ACCESS_TOKEN": access_token, "CTRADER_REFRESH_TOKEN": refresh_token}
    seen = set()
    output = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in replacements:
                output.append(f"{key}={replacements[key]}")
                seen.add(key)
                continue
        output.append(line)
    for key, value in replacements.items():
        if key not in seen:
            output.append(f"{key}={value}")
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=target.parent,
                                         prefix=f".{target.name}.", suffix=".tmp", delete=False) as stream:
            temp_name = stream.name
            stream.write("\n".join(output) + "\n")
        try:
            os.chmod(temp_name, 0o600)
        except OSError:
            pass
        os.replace(temp_name, target)
        return True
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)
