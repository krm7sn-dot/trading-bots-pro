"""Regression tests for persistence-gated signal delivery."""
import asyncio

import pytest

from unified_bot.persistence import SignalPersistenceError, persist_before_delivery


def test_record_failure_blocks_delivery_and_hides_exception_details():
    delivered = []

    def record(*args):
        raise RuntimeError("sensitive provider detail")

    async def deliver():
        delivered.append(True)

    with pytest.raises(SignalPersistenceError, match="delivery blocked") as error:
        asyncio.run(persist_before_delivery(record, deliver, "CALL"))

    assert delivered == []
    assert "sensitive provider detail" not in str(error.value)


@pytest.mark.parametrize("receipt", [None, False, 0])
def test_unconfirmed_record_blocks_delivery(receipt):
    delivered = []

    async def deliver():
        delivered.append(True)

    with pytest.raises(SignalPersistenceError, match="not confirmed"):
        asyncio.run(persist_before_delivery(lambda: receipt, deliver))

    assert delivered == []


def test_delivery_starts_only_after_true_commit_receipt():
    events = []

    def record(*args):
        events.append(("record", args))
        return True

    async def deliver():
        events.append(("deliver", None))
        return "telegram-message"

    result = asyncio.run(persist_before_delivery(record, deliver, "CALL", "XAU/USD"))

    assert result == "telegram-message"
    assert events == [
        ("record", ("CALL", "XAU/USD")),
        ("deliver", None),
    ]


def test_delivery_failure_does_not_rewrite_successful_persistence():
    events = []

    def record():
        events.append("committed")
        return True

    async def deliver():
        events.append("delivery-attempted")
        raise OSError("telegram unavailable")

    with pytest.raises(OSError, match="telegram unavailable"):
        asyncio.run(persist_before_delivery(record, deliver))

    assert events == ["committed", "delivery-attempted"]
