"""Unit tests for explicit persistence-before-delivery primitive.

These tests do not yet prove that Gold and Forex bot call sites invoke it.
"""
import asyncio
import pytest
from unified_bot.persistence import SignalPersistenceError, persist_before_delivery


def test_recording_failure_prevents_telegram_delivery():
    deliveries = []

    def persist(*args):
        raise RuntimeError("provider token must not appear in user-facing error")

    async def send_telegram():
        deliveries.append("sent")

    with pytest.raises(SignalPersistenceError, match="delivery blocked") as err:
        asyncio.run(persist_before_delivery(persist, send_telegram, "CALL"))
    assert deliveries == []
    assert "provider token" not in str(err.value)


def test_missing_commit_receipt_prevents_telegram_delivery():
    deliveries = []

    def skipped_record(*args):
        return None

    async def send_telegram():
        deliveries.append("sent")

    with pytest.raises(SignalPersistenceError, match="not confirmed"):
        asyncio.run(persist_before_delivery(skipped_record, send_telegram, "PUT"))
    assert deliveries == []


def test_successful_commit_receipt_precedes_delivery():
    steps = []

    def persist(*args):
        steps.append(("persist", args))
        return True

    async def send_telegram():
        steps.append(("send", None))
        return "message-id"

    result = asyncio.run(persist_before_delivery(persist, send_telegram, "CALL"))
    assert result == "message-id"
    assert steps == [("persist", ("CALL",)), ("send", None)]


def test_false_receipt_blocks_delivery():
    sent = []

    async def send_telegram():
        sent.append(True)

    with pytest.raises(SignalPersistenceError):
        asyncio.run(persist_before_delivery(lambda: False, send_telegram))
    assert not sent
