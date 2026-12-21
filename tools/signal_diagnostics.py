"""Read-only Gold signal diagnostics; never imports the Telegram bot entrypoint."""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

from unified_bot.config import current_engine_environment, engine_env_get, load_engine_config
from unified_bot.provider import diagnostic_readonly_get_scope, request_json, request_json_data
from gold_bot.signal_core import analyze_gold_multi_candles
from gold_bot.news_filter import check_gold_news_status, fetch_usd_calendar
from gold_bot.risk_engine import validate_risk_config

TIMEFRAMES = {
    "5min": "5min",
    "15min": "15min",
    "1h": "1h",
    "4h": "4h",
    "1day": "1day",
}


class DiagnosticError(RuntimeError):
    """Sanitized diagnostic failure."""


def _environment() -> tuple[object, str]:
    env = current_engine_environment("gold")
    # Diagnostics must remain fail-closed even when a dotenv file is present.
    dry_run = str(engine_env_get("UNIFIED_DRY_RUN", "1", env)).strip().lower()
    process_dry_run = os.environ.get("UNIFIED_DRY_RUN", "1").strip().lower()
    if dry_run not in {"1", "true", "yes", "on"} or process_dry_run not in {"1", "true", "yes", "on"}:
        raise DiagnosticError("UNIFIED_DRY_RUN must remain enabled (1) for diagnostics.")
    api_key = (
        engine_env_get("TD_API_KEY", "", env).strip()
        or engine_env_get("TWELVE_DATA_API_KEY", "", env).strip()
    )
    if not api_key:
        raise DiagnosticError("Twelve Data API key is not configured.")
    return env, api_key


def _fetch_candles(interval: str, api_key: str) -> list[dict]:
    query = urllib.parse.urlencode({
        "symbol": "XAU/USD",
        "interval": interval,
        "outputsize": 80,
        "apikey": api_key,
        "timezone": "Asia/Baghdad",
    })
    request = urllib.request.Request(
        "https://api.twelvedata.com/time_series?" + query,
        headers={"User-Agent": "Zaqora-Gold-read-only-diagnostics/1.0"},
        method="GET",
    )
    try:
        payload = request_json("twelve_data", request, timeout=10)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise DiagnosticError(f"Twelve Data HTTP {exc.code} for {interval}.") from None
    if payload.get("status") == "error" or not isinstance(payload.get("values"), list):
        raise DiagnosticError(f"Twelve Data returned invalid {interval} data.")
    values = payload["values"]
    if len(values) < 10:
        raise DiagnosticError(f"Twelve Data returned insufficient {interval} candles.")
    return list(reversed(values))


def _fetch_calendar() -> list[dict]:
    request = urllib.request.Request(
        "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
        headers={"User-Agent": "Zaqora-Gold-read-only-diagnostics/1.0"},
        method="GET",
    )
    try:
        payload = request_json_data("economic_calendar", request, timeout=8)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise DiagnosticError(f"Economic calendar HTTP {exc.code}.") from None
    if not isinstance(payload, list):
        raise DiagnosticError("Economic calendar returned an invalid response.")
    return payload


def run_diagnostic() -> dict:
    _, api_key = _environment()
    # ContextVar permission is limited to GET requests for the two named data
    # providers and is always revoked when this block exits.
    with diagnostic_readonly_get_scope():
        candles = {interval: _fetch_candles(interval, api_key) for interval in TIMEFRAMES}
        _fetch_calendar()
        news = check_gold_news_status(20)

    technical = analyze_gold_multi_candles(candles)
    # Validate the local Gold dotenv snapshot, not shell-exported overrides.
    # Sourcing a dotenv file can alter JSON quoting in the inherited environment.
    risk_env = load_engine_config("gold", {}).values
    risk_valid, risk_reason = validate_risk_config(("XAU/USD",), environ=risk_env)
    candidate = technical.get("signal", "WAIT")
    # No signal-history database is opened/read here, so daily drawdown cannot
    # be certified. Never turn a technical candidate into an approved signal.
    final_decision = "WAIT"
    if not news.get("available") or news.get("danger") or not risk_valid:
        final_decision = "WAIT"

    return {
        "mode": "read_only_signal_diagnostics",
        "symbol": "XAU/USD",
        "technical_candidate": candidate,
        "final_decision": final_decision,
        "reason": technical.get("reason"),
        "frames": technical.get("frames", {}),
        "price": technical.get("price"),
        "calendar_available": bool(news.get("available")),
        "news_danger": bool(news.get("danger")),
        "news_message": str(news.get("message", ""))[:240],
        "risk_config_valid": bool(risk_valid),
        "risk_config_reason": risk_reason,
        "risk_config_source": "gold_bot/.env dotenv snapshot (shell overrides excluded)",
        "daily_risk_history": "NOT_READ; final decision held at WAIT",
        "telegram": "not imported, started, or contacted",
        "radar_broadcast_tracker_outbox": "not imported or started",
        "database": "not opened or modified",
        "trading": "not imported or executed",
        "gemini": "not imported or contacted",
        "safety_gate": "UNIFIED_DRY_RUN remains enabled; scoped GET permission revoked",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Zaqora Gold signal diagnostics.")
    parser.add_argument("--confirm-read-only", action="store_true",
                        help="explicitly authorize read-only market/calendar GET requests")
    args = parser.parse_args(argv)
    if not args.confirm_read_only:
        parser.error("live provider access requires --confirm-read-only")
    try:
        print(json.dumps(run_diagnostic(), ensure_ascii=False, indent=2))
        return 0
    except DiagnosticError as exc:
        print(f"DIAGNOSTIC_BLOCKED: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        # Never print exception text: HTTP exceptions may contain credential URLs.
        print(f"DIAGNOSTIC_FAILED: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
