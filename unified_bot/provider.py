"""Shared synchronous provider protection for Twelve Data and Gemini.

The coordinator is process-local: it bounds request rate, coalesces identical
concurrent/recent requests, and opens a per-provider circuit after repeated
failures. It never logs credentials or request payloads.
"""
from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass, field
import hashlib
import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from unified_bot.safety import SafetyGate


_TRANSIENT_HTTP_STATUS = frozenset({429, 500, 502, 503, 504})


def _counts_toward_provider_circuit(exc: BaseException) -> bool:
    """Count network failures and transient HTTP statuses, not client errors."""
    if isinstance(exc, urllib.error.HTTPError):
        status = exc.code
        try:
            exc.close()
        except OSError:
            pass
        return status in _TRANSIENT_HTTP_STATUS
    return isinstance(exc, (urllib.error.URLError, TimeoutError, OSError))


class CircuitOpenError(RuntimeError):
    """Raised while a provider circuit is cooling down."""


@dataclass
class _ProviderState:
    lock: threading.RLock = field(default_factory=threading.RLock)
    next_allowed: float = 0.0
    failures: int = 0
    opened_until: float = 0.0
    inflight: dict[str, Future] = field(default_factory=dict)
    cache: dict[str, tuple[float, Any]] = field(default_factory=dict)


class ProviderCoordinator:
    def __init__(
        self, *, min_interval: float = 1.0, failure_threshold: int = 5,
        cooldown: float = 30.0, dedupe_ttl: float = 2.0,
        clock=time.monotonic, sleeper=time.sleep,
    ):
        if min_interval < 0 or failure_threshold < 1 or cooldown <= 0 or dedupe_ttl < 0:
            raise ValueError("Invalid provider coordinator limits.")
        self.min_interval = min_interval
        self.failure_threshold = failure_threshold
        self.cooldown = cooldown
        self.dedupe_ttl = dedupe_ttl
        self.clock = clock
        self.sleeper = sleeper
        self._states: dict[str, _ProviderState] = {}
        self._states_lock = threading.Lock()

    def _state(self, provider: str) -> _ProviderState:
        with self._states_lock:
            return self._states.setdefault(provider, _ProviderState())

    @staticmethod
    def _request_key(request: urllib.request.Request) -> str:
        body = request.data or b""
        # Include a digest of every header so credentials and tenant-specific
        # headers partition cache/in-flight entries without exposing their values.
        headers = b"\0".join(
            name.lower().encode() + b":" + value.encode()
            for name, value in sorted(request.header_items(), key=lambda item: item[0].lower())
        )
        material = b"\0".join((
            request.get_method().encode(),
            request.full_url.encode(),
            hashlib.sha256(body).digest(),
            hashlib.sha256(headers).digest(),
        ))
        return hashlib.sha256(material).hexdigest()

    def request_bytes(self, provider: str, request: urllib.request.Request, *, timeout: float) -> bytes:
        if not provider or timeout <= 0:
            raise ValueError("Provider name and positive timeout are required.")
        state = self._state(provider)
        key = self._request_key(request)
        now = self.clock()
        with state.lock:
            if state.opened_until > now:
                raise CircuitOpenError(f"{provider} circuit is open.")
            cached = state.cache.get(key)
            if cached and cached[0] > now:
                return cached[1]
            if cached:
                state.cache.pop(key, None)
            future = state.inflight.get(key)
            owner = future is None
            if owner:
                future = Future()
                state.inflight[key] = future
        if not owner:
            return future.result()

        try:
            with state.lock:
                delay = max(0.0, state.next_allowed - self.clock())
                state.next_allowed = max(state.next_allowed, self.clock()) + self.min_interval
            if delay:
                self.sleeper(delay)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = response.read()
            if not isinstance(payload, bytes):
                raise TypeError("Provider response body must be bytes.")
        except BaseException as exc:
            # Always release coalesced waiters, including on process-level
            # interrupts, but only transport failures should trip the circuit.
            with state.lock:
                if _counts_toward_provider_circuit(exc):
                    state.failures += 1
                    if state.failures >= self.failure_threshold:
                        state.opened_until = self.clock() + self.cooldown
                        state.failures = 0
                state.inflight.pop(key, None)
                if not future.done():
                    future.set_exception(exc)
            raise
        else:
            with state.lock:
                state.failures = 0
                state.opened_until = 0.0
                if self.dedupe_ttl:
                    state.cache[key] = (self.clock() + self.dedupe_ttl, payload)
                state.inflight.pop(key, None)
                future.set_result(payload)
            return payload

    def request_json(self, provider: str, request: urllib.request.Request, *, timeout: float) -> dict:
        payload = self.request_bytes(provider, request, timeout=timeout)
        try:
            result = json.loads(payload.decode("utf-8"))
            if not isinstance(result, dict):
                raise ValueError("Provider response must be a JSON object.")
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            # Preserve the previous contract: malformed JSON is not cached.
            state = self._state(provider)
            with state.lock:
                state.cache.pop(self._request_key(request), None)
            raise
        return result

DEFAULT_PROVIDER_COORDINATOR = ProviderCoordinator()


def request_json(provider: str, request: urllib.request.Request, *, timeout: float) -> dict[str, Any]:
    """Execute a guarded JSON request through the shared process coordinator."""
    if provider == "gemini":
        SafetyGate.require_ai_provider()
    elif provider == "twelve_data":
        SafetyGate.require_market_data()
    else:
        raise ValueError("Unsupported provider.")
    return DEFAULT_PROVIDER_COORDINATOR.request_json(provider, request, timeout=timeout)


def request_bytes(provider: str, request: urllib.request.Request, *, timeout: float) -> bytes:
    """Fetch a non-JSON response through the guarded shared coordinator."""
    if provider not in {"economic_calendar", "forex_calendar", "market_news", "news_translation", "gold_quote"}:
        raise ValueError("Unsupported external-data provider.")
    SafetyGate.require_external_access("external_http")
    return DEFAULT_PROVIDER_COORDINATOR.request_bytes(provider, request, timeout=timeout)


def request_json_data(provider: str, request: urllib.request.Request, *, timeout: float) -> Any:
    """Fetch and decode any JSON value, including arrays, through the coordinator."""
    if provider not in {"economic_calendar", "forex_calendar", "gold_quote", "news_translation"}:
        raise ValueError("Unsupported external-data provider.")
    payload = request_bytes(provider, request, timeout=timeout)
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        # Invalid JSON must not be replayed from the raw-byte dedupe cache.
        state = DEFAULT_PROVIDER_COORDINATOR._state(provider)
        with state.lock:
            state.cache.pop(DEFAULT_PROVIDER_COORDINATOR._request_key(request), None)
        raise
