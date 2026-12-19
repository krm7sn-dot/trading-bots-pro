import json
import threading
import urllib.request

import pytest

from unified_bot.provider import CircuitOpenError, ProviderCoordinator


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


def _request(url="https://provider.invalid/data"):
    return urllib.request.Request(url)


def test_provider_coordinator_deduplicates_identical_recent_requests(monkeypatch):
    calls = []
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda request, timeout: (calls.append(request.full_url) or _Response({"ok": True})),
    )
    coordinator = ProviderCoordinator(min_interval=0, dedupe_ttl=10)
    first = coordinator.request_json("gemini", _request(), timeout=1)
    second = coordinator.request_json("gemini", _request(), timeout=1)
    assert first == second == {"ok": True}
    assert len(calls) == 1



def test_provider_coordinator_does_not_share_dedupe_across_auth_headers(monkeypatch):
    calls = []
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda request, timeout: (calls.append(request.get_header("X-goog-api-key")) or _Response({"count": len(calls)})),
    )
    coordinator = ProviderCoordinator(min_interval=0, dedupe_ttl=10)
    first = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1/models/test:generateContent",
        data=b'{"same":true}',
        headers={"Content-Type": "application/json", "x-goog-api-key": "gold-secret"},
        method="POST",
    )
    second = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1/models/test:generateContent",
        data=b'{"same":true}',
        headers={"Content-Type": "application/json", "x-goog-api-key": "forex-secret"},
        method="POST",
    )
    assert coordinator.request_json("gemini", first, timeout=1) == {"count": 1}
    assert coordinator.request_json("gemini", second, timeout=1) == {"count": 2}
    assert calls == ["gold-secret", "forex-secret"]


def test_provider_coordinator_rate_limits_calls(monkeypatch):
    now = [0.0]
    sleeps = []

    def sleep(delay):
        sleeps.append(delay)
        now[0] += delay

    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: _Response({"ok": True}))
    coordinator = ProviderCoordinator(
        min_interval=2, dedupe_ttl=0, clock=lambda: now[0], sleeper=sleep,
    )
    coordinator.request_json("twelve_data", _request("https://provider.invalid/one"), timeout=1)
    coordinator.request_json("twelve_data", _request("https://provider.invalid/two"), timeout=1)
    assert sleeps == [2]


def test_provider_coordinator_opens_and_recovers_circuit(monkeypatch):
    now = [100.0]
    calls = []

    def fail(request, timeout):
        calls.append(request.full_url)
        raise OSError("provider unavailable")

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    coordinator = ProviderCoordinator(
        min_interval=0, failure_threshold=2, cooldown=10,
        clock=lambda: now[0], sleeper=lambda delay: None,
    )
    with pytest.raises(OSError):
        coordinator.request_json("gemini", _request("https://provider.invalid/a"), timeout=1)
    with pytest.raises(OSError):
        coordinator.request_json("gemini", _request("https://provider.invalid/b"), timeout=1)
    with pytest.raises(CircuitOpenError):
        coordinator.request_json("gemini", _request("https://provider.invalid/c"), timeout=1)
    assert len(calls) == 2

    now[0] += 11
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: _Response({"recovered": True}))
    assert coordinator.request_json("gemini", _request("https://provider.invalid/d"), timeout=1) == {"recovered": True}


def test_provider_coordinator_does_not_share_dedupe_between_providers(monkeypatch):
    calls = []
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda request, timeout: (calls.append(request.full_url) or _Response({"count": len(calls)})),
    )
    coordinator = ProviderCoordinator(min_interval=0, dedupe_ttl=10)
    assert coordinator.request_json("gemini", _request(), timeout=1) == {"count": 1}
    assert coordinator.request_json("twelve_data", _request(), timeout=1) == {"count": 2}
    assert len(calls) == 2


@pytest.mark.parametrize("provider", ["gemini", "twelve_data"])
def test_public_provider_boundary_blocks_network_in_dry_run(monkeypatch, provider):
    from unified_bot import provider as provider_module
    from unified_bot.safety import SafetyGateBlocked

    calls = []
    monkeypatch.setenv("UNIFIED_DRY_RUN", "1")
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda *args, **kwargs: (calls.append(True) or _Response({"unexpected": True})),
    )
    with pytest.raises(SafetyGateBlocked):
        provider_module.request_json(provider, _request(), timeout=1)
    assert calls == []


@pytest.mark.parametrize(
    ("module_name", "prefix"),
    [("gold_bot.ai_validator", "GOLD"), ("qawi_bot.ai_validator", "QAWI")],
)
@pytest.mark.parametrize(("specific", "expected"), [("0", "0"), ("1", "1")])
def test_ai_shadow_engine_setting_matrix(monkeypatch, module_name, prefix, specific, expected):
    import importlib

    monkeypatch.setenv("ZAQORA_UNIFIED_MODE", "1")
    monkeypatch.setenv("AI_SHADOW_ENABLED", "1" if specific == "0" else "0")
    monkeypatch.setenv(f"{prefix}_AI_SHADOW_ENABLED", specific)
    module = importlib.import_module(module_name)
    assert module._engine_setting("AI_SHADOW_ENABLED", "0") == expected
