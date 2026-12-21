"""Isolated, read-only market diagnostics. Never imports or starts either Telegram bot."""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import importlib.util
import json
import math
import os
from pathlib import Path
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gold_bot.safety import market_diagnostics_readonly_scope
from gold_bot.provider import diagnostic_readonly_get_scope, request_bytes
from gold_bot.market_data_provider import fetch_preferred_gold_candles
CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
NEWS_URL = "https://news.google.com/rss/search?"
USER_AGENT = "trading-bots-pro-read-only-diagnostics/1.0"
MAX_DIAGNOSTIC_RESPONSE_BYTES = 5 * 1024 * 1024


class DiagnosticError(RuntimeError):
    """Safe-to-display diagnostic error without request URLs or credentials."""


class ProviderRateLimitError(DiagnosticError):
    """A read-only provider explicitly rejected the request due to rate limiting."""


def load_env_file(path: str | Path) -> None:
    """Load simple KEY=VALUE entries without overriding existing environment."""
    env_path = Path(path).expanduser()
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise DiagnosticError("Could not read the selected environment file.") from exc
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key.replace("_", "a").isalnum() and key[0].isalpha():
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))


def _read_url(url: str, *, provider: str = "Read-only provider", opener=None, timeout: int = 10) -> bytes:
    """Read a diagnostics feed through the shared provider boundary.

    The optional opener exists only for deterministic unit tests. Production
    calls use request_bytes, which enforces the context-local host/path/GET
    allowlist and the shared rate, deduplication, circuit, and size controls.
    """
    provider_ids = {
        "Twelve Data": "twelve_data",
        "Economic calendar": "economic_calendar",
        "Google News": "market_news",
    }
    provider_id = provider_ids.get(provider)
    if provider_id is None:
        raise DiagnosticError("Unsupported read-only diagnostics provider.")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        if opener is None:
            payload = request_bytes(provider_id, request, timeout=timeout)
        else:
            with opener(request, timeout=timeout) as response:
                payload = response.read(MAX_DIAGNOSTIC_RESPONSE_BYTES + 1)
        if not isinstance(payload, bytes):
            raise DiagnosticError("Read-only provider returned an invalid response body.")
        if len(payload) > MAX_DIAGNOSTIC_RESPONSE_BYTES:
            raise DiagnosticError("Read-only data response exceeded the configured size limit.")
        return payload
    except urllib.error.HTTPError as exc:
        # HTTPError URLs may contain credentials; expose only provider and status.
        if exc.code == 429:
            raise ProviderRateLimitError(f"{provider} rate limited the request (HTTP 429).") from None
        raise DiagnosticError(f"{provider} returned HTTP {exc.code}.") from None
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
        # Do not include exception text: it can contain the API URL and key.
        raise DiagnosticError(f"{provider} request failed; check connectivity/provider status.") from None


def fetch_candles(symbol: str, interval: str, api_key: str, *, opener=None) -> list[dict]:
    if not api_key:
        raise DiagnosticError("Twelve Data key is not configured.")
    query = urllib.parse.urlencode({
        "symbol": symbol,
        "interval": interval,
        "outputsize": 80,
        "apikey": api_key,
        "timezone": "Asia/Baghdad",
    })
    raw = _read_url("https://api.twelvedata.com/time_series?" + query, provider="Twelve Data", opener=opener)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DiagnosticError("Twelve Data returned invalid JSON.") from exc
    if not isinstance(payload, dict) or payload.get("status") == "error":
        raise DiagnosticError("Twelve Data rejected the read-only request.")
    values = payload.get("values")
    if not isinstance(values, list) or len(values) < 4:
        raise DiagnosticError("Twelve Data returned too few candles.")
    candles = list(reversed(values))
    required = ("datetime", "open", "high", "low", "close")
    for candle in candles:
        if not isinstance(candle, dict) or any(key not in candle for key in required):
            raise DiagnosticError("Twelve Data candle data has an invalid shape.")
        try:
            numbers = [float(candle[key]) for key in required[1:]]
            stamp = dt.datetime.fromisoformat(str(candle["datetime"]).replace("Z", "+00:00"))
        except (TypeError, ValueError, OverflowError) as exc:
            raise DiagnosticError("Twelve Data candle data contains invalid values.") from exc
        if not all(math.isfinite(value) for value in numbers):
            raise DiagnosticError("Twelve Data candle data contains non-finite prices.")
        if stamp.tzinfo is None:
            # Twelve Data returns wall-clock strings in the requested Baghdad timezone.
            stamp = stamp.replace(tzinfo=dt.timezone(dt.timedelta(hours=3)))
        candle["datetime"] = stamp.isoformat()
    return candles


def fetch_calendar(*, opener=None) -> list[dict]:
    raw = _read_url(CALENDAR_URL, provider="Economic calendar", opener=opener)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DiagnosticError("Economic calendar returned invalid JSON.") from exc
    if not isinstance(payload, list):
        raise DiagnosticError("Economic calendar response is not a list.")
    events = []
    for item in payload:
        if not isinstance(item, dict):
            raise DiagnosticError("Economic calendar contains an invalid row.")
        country, impact, title, date = (
            item.get("country"), item.get("impact"), item.get("title"), item.get("date")
        )
        if (not isinstance(country, str) or len(country) != 3 or not country.isalpha()
                or not country.isupper() or impact not in ("High", "Medium", "Low", "Holiday")
                or not isinstance(title, str) or not title.strip()
                or not isinstance(date, str) or len(date) < 16):
            raise DiagnosticError("Economic calendar contains an invalid row.")
        try:
            stamp = dt.datetime.fromisoformat(date.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=dt.timezone.utc)
        except (ValueError, OverflowError) as exc:
            raise DiagnosticError("Economic calendar contains an invalid timestamp.") from exc
        events.append({
            "title": title.strip()[:200],
            "country": country,
            "impact": impact.lower(),
            "ts": stamp.timestamp(),
        })
    return events


def fetch_headlines(symbol: str, *, opener=None, now_ts: float | None = None) -> list[dict]:
    now = now_ts if now_ts is not None else dt.datetime.now(dt.timezone.utc).timestamp()
    query = urllib.parse.urlencode({
        "q": f'"{symbol}" when:6h',
        "hl": "en-US", "gl": "US", "ceid": "US:en",
    })
    raw = _read_url(NEWS_URL + query, provider="Google News", opener=opener)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise DiagnosticError("News provider returned invalid RSS.") from exc
    items = []
    for item in root.findall(".//item")[:20]:
        title = item.findtext("title")
        published = item.findtext("pubDate")
        link = item.findtext("link") or ""
        if not title or not published:
            continue
        try:
            stamp = email.utils.parsedate_to_datetime(published)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=dt.timezone.utc)
            published_ts = stamp.timestamp()
        except (TypeError, ValueError, OverflowError):
            continue
        source = ""
        source_node = item.find("source")
        if source_node is not None and source_node.text:
            source = source_node.text.strip()
        if not source:
            source = urllib.parse.urlparse(link).hostname or "Google News"
        items.append({
            "title": title.strip()[:300],
            "source": source[:120],
            "published_at": published_ts,
            "fetched_at": now,
        })
    return items


def _load_market_intelligence():
    path = ROOT / "gold_bot" / "market_intelligence.py"
    spec = importlib.util.spec_from_file_location("diagnostic_market_intelligence", path)
    if spec is None or spec.loader is None:
        raise DiagnosticError("Could not load the deterministic market-data validator.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_live_diagnostic(symbol: str, timeframe: str, api_key: str, *, opener=None) -> dict:
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    # Reuse the exact Gold runtime route: cTrader Primary, Twelve Data
    # Fallback. The caller must pass the explicit read-only SafetyGate first.
    lower = fetch_preferred_gold_candles(
        timeframe, 80, environ=os.environ, minimum_candles=62
    )
    higher = fetch_preferred_gold_candles(
        "4h", 80, environ=os.environ, minimum_candles=20
    )
    if not lower or not higher:
        raise DiagnosticError(
            "cTrader Primary and Twelve Data Fallback could not provide fresh candles."
        )
    lower_provider = lower[-1].get("data_provider", "unknown")
    higher_provider = higher[-1].get("data_provider", "unknown")
    try:
        calendar = fetch_calendar(opener=opener)
        calendar_status = "ok"
    except ProviderRateLimitError:
        # Diagnostics may still report candle/news health, but missing calendar
        # data remains explicitly unknown and is never treated as no event risk.
        calendar = []
        calendar_status = "rate_limited"
    headlines = fetch_headlines(symbol, opener=opener, now_ts=now)
    validator = _load_market_intelligence()
    snapshot = validator.build_market_snapshot(
        symbol, timeframe, "OBSERVE", "Read-only diagnostics; no trade signal generated.",
        ltf_candles=lower, htf_candles=higher,
        headlines=headlines, calendar_events=calendar, now_ts=now,
        htf_timeframe="4h",
    )
    if snapshot is None:
        raise DiagnosticError("Market candles failed freshness/quality validation.")
    return {
        "mode": "live_read_only",
        "symbol": symbol,
        "timeframe": timeframe,
        "market_data_route": "cTrader Primary -> Twelve Data Fallback",
        "ltf_provider": lower_provider,
        "htf_provider": higher_provider,
        "volume_profile": "disabled (cTrader tick volume and Twelve Data are not exchange-traded volume)",
        "status": "ok" if calendar_status == "ok" else "degraded",
        "calendar_status": calendar_status,
        "ltf_closed_bars": snapshot["data_quality"]["ltf_closed_bars"],
        "htf_closed_bars": snapshot["data_quality"]["htf_closed_bars"],
        "fresh_headlines": snapshot["data_quality"]["fresh_headline_count"],
        "calendar_events": len(snapshot["economic_events"]),
        "event_risk": snapshot["event_risk"],
        "telegram": "not imported or contacted",
        "trading": "not imported or executed",
        "scanner": "not started",
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Safe, read-only market diagnostics (no Telegram/trading).")
    parser.add_argument("--live", action="store_true", help="perform external read-only market/news/calendar requests")
    parser.add_argument("--confirm-read-only", action="store_true", help="required together with --live")
    parser.add_argument("--env-file", help="optional local KEY=VALUE file; never printed")
    parser.add_argument("--symbol", default="XAU/USD")
    parser.add_argument("--timeframe", default="5min", choices=("1min", "5min", "15min", "30min", "1h", "4h", "1day", "1week", "1month"))
    args = parser.parse_args(argv)
    try:
        if args.env_file:
            load_env_file(args.env_file)
        api_key = os.environ.get("TD_API_KEY") or os.environ.get("TWELVE_DATA_API_KEY", "")
        if not args.live:
            print(json.dumps({
                "mode": "offline_preflight",
                "status": "ok",
                "ctrader_configured": all(os.environ.get(key) for key in (
                    "CTRADER_CLIENT_ID", "CTRADER_CLIENT_SECRET",
                    "CTRADER_ACCESS_TOKEN", "CTRADER_ACCOUNT_ID",
                )) and os.environ.get("CTRADER_ENV", "demo").strip().lower() == "demo"
                    and os.environ.get("CTRADER_READ_ONLY", "1").strip().lower()
                    in {"1", "true", "yes", "on"},
                "twelve_data_key_configured": bool(api_key),
                "market_data_route": "cTrader Primary -> Twelve Data Fallback",
                "volume_profile": "disabled for cTrader tick volume and Twelve Data",
                "live_requests": "not performed",
                "telegram": "not imported or contacted",
                "trading": "not imported or executed",
                "scanner": "not started",
                "next_step": "Use --live --confirm-read-only only when you explicitly approve external read-only requests.",
            }, ensure_ascii=False, indent=2))
            return 0
        if not args.confirm_read_only:
            raise DiagnosticError("--live requires the additional --confirm-read-only confirmation.")
        if not api_key:
            raise DiagnosticError("Twelve Data fallback key is not configured; no key value is displayed.")
        try:
            # The CLI's two explicit flags establish a context-local capability
            # for this read-only diagnostic call only. The global dry-run flag
            # remains unchanged, and the provider layer still enforces exact
            # HTTPS host/path/GET allowlists for every HTTP request.
            with market_diagnostics_readonly_scope():
                with diagnostic_readonly_get_scope():
                    result = run_live_diagnostic(args.symbol, args.timeframe, api_key)
        except DiagnosticError:
            raise
        except Exception as exc:
            raise DiagnosticError(
                f"Live diagnostics blocked or failed safely ({type(exc).__name__})."
            ) from None
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "ok" else 2
    except DiagnosticError as exc:
        print(json.dumps({"status": "failed", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
