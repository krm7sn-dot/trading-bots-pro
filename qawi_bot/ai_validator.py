"""Lightweight signal sanity check; this module does not call an AI provider."""
from __future__ import annotations

VALID_SIGNALS = {"CALL", "PUT", "WAIT"}

def verify_signal_with_gemini(symbol: str, tf: str, signal: str, context_text: str) -> str:
    """Backward-compatible validator. Invalid/unknown directions fail closed to WAIT."""
    direction = str(signal or "WAIT").strip().upper()
    if direction not in VALID_SIGNALS:
        return "WAIT"
    if not str(symbol or "").strip() or not str(tf or "").strip():
        return "WAIT"
    return direction
