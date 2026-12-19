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
import urllib.request
from typing import Any

from unified_bot.safety import SafetyGate


class CircuitOpenError(RuntimeError):
    """Raised while a provider circuit is cooling down."""


@dataclass
class _ProviderState:
    lock: threading.RLock = field(default_factory=threading.RLock)
    next_allowed: float = 0.0
    failures: int = 0
    opened_until: float = 0.0
    inflight: dict[str, Future] = field(default_factory=dict)
    cache: dict[str, tuple[float, dict]] = field(default_factory=dict)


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
        # Authentication headers are part of request identity, but their raw
        # values are never retained or logged. This prevents cross-engine
        # Gemini credentials from sharing cached/in-flight responses.
        auth_headers = b"\0".join(
            name.lower().encode() + b":" + hashlib.sha256(value.encode()).digest()
            for name, value in sorted(request.header_items(), key=lambda item: item[0].lower())
            if name.lower() in {"authorization", "x-goog-api-key", "x-api-key", "api-key"}
        )
        material = b"\0".join((
            request.get_method().encode(),
            request.full_url.encode(),
            hashlib.sha256(body).digest(),
            auth_headers,
        ))
        return hashlib.sha256(material).hexdigest()

    def request_json(self, provider: str, request: urllib.request.Request, *, timeout: float) -> dict:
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
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Provider response must be a JSON object.")
        except BaseException as exc:
            with state.lock:
                # Always release waiters, but do not count process-control
                # exceptions (KeyboardInterrupt/SystemExit) as provider outages.
                if isinstance(exc, Exception):
                    state.failures += 1
                    if state.failures >= self.failure_threshold:
                        state.opened_until = self.clock() + self.cooldown
                        state.failures = 0
                state.inflight.pop(key, None)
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
