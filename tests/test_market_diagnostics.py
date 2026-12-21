import ast
import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "market_diagnostics.py"


def load_diagnostics():
    spec = importlib.util.spec_from_file_location("market_diagnostics_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_offline_preflight_never_makes_network_requests(monkeypatch, capsys):
    module = load_diagnostics()

    def forbidden(*args, **kwargs):
        raise AssertionError("offline preflight attempted a network request")

    monkeypatch.setattr(module, "_read_url", forbidden)
    monkeypatch.delenv("TD_API_KEY", raising=False)
    monkeypatch.delenv("TWELVE_DATA_API_KEY", raising=False)

    assert module.main([]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["mode"] == "offline_preflight"
    assert result["twelve_data_key_configured"] is False
    assert result["live_requests"] == "not performed"
    assert result["telegram"] == "not imported or contacted"
    assert result["trading"] == "not imported or executed"
    assert result["scanner"] == "not started"


def test_live_mode_requires_two_explicit_flags(monkeypatch, capsys):
    module = load_diagnostics()
    monkeypatch.setenv("TD_API_KEY", "test-secret")
    assert module.main(["--live"]) == 2
    output = capsys.readouterr()
    assert "--confirm-read-only" in output.err
    assert "test-secret" not in output.out + output.err


def test_live_mode_without_key_does_not_start_requests(monkeypatch, capsys):
    module = load_diagnostics()
    monkeypatch.delenv("TD_API_KEY", raising=False)
    monkeypatch.delenv("TWELVE_DATA_API_KEY", raising=False)

    def forbidden(*args, **kwargs):
        raise AssertionError("request must not start without a key")

    monkeypatch.setattr(module, "run_live_diagnostic", forbidden)
    assert module.main(["--live", "--confirm-read-only"]) == 2
    assert "key is not configured" in capsys.readouterr().err


def test_candle_parser_reverses_provider_order_and_rejects_bad_shape(monkeypatch):
    module = load_diagnostics()
    payload = {
        "values": [
            {"datetime": "2026-12-19 10:10:00", "open": "2", "high": "3", "low": "1", "close": "2.5"},
            {"datetime": "2026-12-19 10:05:00", "open": "2", "high": "3", "low": "1", "close": "2.4"},
            {"datetime": "2026-12-19 10:00:00", "open": "2", "high": "3", "low": "1", "close": "2.3"},
            {"datetime": "2026-12-19 09:55:00", "open": "2", "high": "3", "low": "1", "close": "2.2"},
        ]
    }
    monkeypatch.setattr(module, "_read_url", lambda *a, **k: json.dumps(payload).encode())
    rows = module.fetch_candles("XAU/USD", "5min", "not-printed")
    assert len(rows) == 4
    assert rows[0]["datetime"] == "2026-12-19T09:55:00+03:00"
    assert rows[-1]["datetime"] == "2026-12-19T10:10:00+03:00"

    monkeypatch.setattr(module, "_read_url", lambda *a, **k: b'{"status":"error","message":"bad key"}')
    try:
        module.fetch_candles("XAU/USD", "5min", "not-printed")
    except module.DiagnosticError as exc:
        assert "not-printed" not in str(exc)
    else:
        raise AssertionError("provider error response was accepted")


def test_diagnostic_module_has_no_telegram_or_trading_imports():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "telegram" not in imported
    assert "broker" not in imported
    source = SCRIPT.read_text(encoding="utf-8")
    assert "run_polling" not in source
    assert "send_message" not in source
    assert "auto_scanner_loop" not in source
    assert "place_order" not in source


def test_read_only_diagnostic_response_size_is_bounded_without_leaking_url():
    module = load_diagnostics()

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size=-1):
            payload = b"x" * (module.MAX_DIAGNOSTIC_RESPONSE_BYTES + 1)
            return payload if size < 0 else payload[:size]

    with pytest.raises(module.DiagnosticError, match="size limit"):
        module._read_url(
            "https://provider.invalid/path?apikey=secret",
            opener=lambda request, timeout: Response(),
        )



def test_http_429_is_identified_without_exposing_request_url():
    module = load_diagnostics()
    secret_url = "https://calendar.invalid/feed?token=do-not-print"

    def rate_limited(request, timeout):
        raise module.urllib.error.HTTPError(
            secret_url, 429, "Too Many Requests", hdrs=None, fp=None
        )

    with pytest.raises(module.ProviderRateLimitError, match="Economic calendar.*429") as error:
        module._read_url(secret_url, provider="Economic calendar", opener=rate_limited)

    assert "do-not-print" not in str(error.value)
    assert secret_url not in str(error.value)


def test_calendar_rate_limit_degrades_diagnostics_and_keeps_event_risk_unknown(monkeypatch):
    module = load_diagnostics()
    candles = [
        {"datetime": f"2026-12-20T{hour:02d}:00:00+03:00",
         "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.1}
        for hour in range(10, 14)
    ]

    monkeypatch.setattr(
        module, "fetch_preferred_gold_candles",
        lambda timeframe, count, **kwargs: [
            {**candle, "data_provider": "twelve_data"} for candle in candles
        ],
    )
    monkeypatch.setattr(
        module, "fetch_calendar",
        lambda **kwargs: (_ for _ in ()).throw(
            module.ProviderRateLimitError("Economic calendar rate limited the request (HTTP 429).")
        ),
    )
    monkeypatch.setattr(module, "fetch_headlines", lambda *args, **kwargs: [])

    class Validator:
        @staticmethod
        def build_market_snapshot(*args, **kwargs):
            return {
                "data_quality": {"ltf_closed_bars": 3, "htf_closed_bars": 3,
                                 "fresh_headline_count": 0},
                "economic_events": [],
                "event_risk": "unknown",
            }

    monkeypatch.setattr(module, "_load_market_intelligence", lambda: Validator)
    result = module.run_live_diagnostic("XAU/USD", "5min", "test-key")

    assert result["status"] == "degraded"
    assert result["calendar_status"] == "rate_limited"
    assert result["event_risk"] == "unknown"
    assert result["calendar_events"] == 0
    assert result["market_data_route"] == "cTrader Primary -> Twelve Data Fallback"
    assert result["ltf_provider"] == "twelve_data"
    assert result["trading"] == "not imported or executed"
    assert result["scanner"] == "not started"
