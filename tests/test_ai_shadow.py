import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_validator(bot, name):
    path = ROOT / bot / "ai_validator.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def test_shadow_mode_is_off_by_default_and_preserves_signal(monkeypatch, tmp_path):
    monkeypatch.delenv("AI_SHADOW_ENABLED", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("AI_SHADOW_AUDIT_PATH", str(tmp_path / "audit.log"))
    for bot in ("gold_bot", "qawi_bot"):
        module = load_validator(bot, f"{bot}_shadow_off")
        monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network called")))
        assert module.verify_signal_with_gemini("EUR/USD", "5m", "CALL", "market context") == "CALL"
        assert module.verify_signal_with_gemini("EUR/USD", "5m", "PUT", "market context") == "PUT"
        assert module.verify_signal_with_gemini("EUR/USD", "5m", "UNKNOWN", "") == "WAIT"
        assert not (tmp_path / "audit.log").exists()


def test_missing_key_fails_open_to_original_direction_and_audits(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_SHADOW_ENABLED", "1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    audit = tmp_path / "missing-key.log"
    monkeypatch.setenv("AI_SHADOW_AUDIT_PATH", str(audit))
    module = load_validator("gold_bot", "gold_missing_key")
    assert module.verify_signal_with_gemini("XAU/USD", "5m", "CALL", "context") == "CALL"
    record = json.loads(audit.read_text().splitlines()[0])
    assert record["status"] == "unavailable"
    assert record["reason"] == "missing_api_key"


def test_gemini_shadow_result_is_audited_but_never_changes_direction(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_SHADOW_ENABLED", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-key")
    audit = tmp_path / "success.log"
    monkeypatch.setenv("AI_SHADOW_AUDIT_PATH", str(audit))
    payload = {"candidates": [{"content": {"parts": [{"text": json.dumps({
        "verdict": "contradicts", "confidence": 91, "rationale": "Momentum conflicts with the existing direction."
    })}]}}]}
    for bot in ("gold_bot", "qawi_bot"):
        module = load_validator(bot, f"{bot}_shadow_success")
        seen = {}

        def fake_urlopen(request, timeout):
            seen["timeout"] = timeout
            seen["headers"] = dict(request.header_items())
            seen["body"] = json.loads(request.data.decode())
            return FakeResponse(payload)

        monkeypatch.setattr(module.urllib.request, "urlopen", fake_urlopen)
        original = "CALL" if bot == "gold_bot" else "PUT"
        assert module.verify_signal_with_gemini("EUR/USD", "15m", original, "clean market context") == original
        assert seen["timeout"] == 8
        assert seen["headers"]["X-goog-api-key"] == "unit-test-key"
        prompt = seen["body"]["contents"][0]["parts"][0]["text"]
        assert "clean market context" in prompt
        assert "unit-test-key" not in prompt
        record = json.loads(audit.read_text().splitlines()[-1])
        assert record["status"] == "completed"
        assert record["verdict"] == "contradicts"
        assert record["signal"] == original


def test_malformed_provider_response_and_timeout_preserve_direction(monkeypatch, tmp_path):
    import urllib.error

    monkeypatch.setenv("AI_SHADOW_ENABLED", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-key")
    audit = tmp_path / "failures.log"
    monkeypatch.setenv("AI_SHADOW_AUDIT_PATH", str(audit))
    module = load_validator("qawi_bot", "qawi_shadow_failures")
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: FakeResponse({"candidates": []}))
    assert module.verify_signal_with_gemini("EUR/USD", "1m", "CALL", "ctx") == "CALL"
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(urllib.error.URLError("private-url")))
    assert module.verify_signal_with_gemini("EUR/USD", "1m", "PUT", "ctx") == "PUT"
    records = [json.loads(line) for line in audit.read_text().splitlines()]
    assert [row["status"] for row in records] == ["invalid_response", "unavailable"]
    assert "private-url" not in audit.read_text()
