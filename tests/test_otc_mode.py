import asyncio
from types import SimpleNamespace

from qawi_bot import signal_bot


class FakeMessage:
    def __init__(self, text):
        self.text = text
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


def _update(text):
    message = FakeMessage(text)
    return SimpleNamespace(
        message=message,
        effective_chat=SimpleNamespace(id=123),
    ), message


def _enable_handler(monkeypatch):
    monkeypatch.setattr(signal_bot, "is_admin", lambda update: True)
    monkeypatch.setattr(signal_bot, "ADMIN_COMMANDS_ONLY", False)
    monkeypatch.setattr(
        signal_bot.SafetyGate, "require_telegram_send", lambda: None
    )


def test_close_only_mode_blocks_live_market_fallback(monkeypatch):
    _enable_handler(monkeypatch)
    update, message = _update("1")
    context = SimpleNamespace(user_data={
        "pair": "EUR/USD",
        "otc_close_only_mode": True,
    })

    def unexpected_live_analysis(*args, **kwargs):
        raise AssertionError("live market analysis must not run in close-only mode")

    monkeypatch.setattr(signal_bot, "get_signal", unexpected_live_analysis)
    asyncio.run(signal_bot.receive_otc_closes(update, context))

    assert len(message.replies) == 1
    assert "إغلاق فقط" in message.replies[0][0]
    assert "لم يتم استخدام بيانات سوق خارجي" in message.replies[0][0]


def test_manual_close_input_enters_close_only_mode(monkeypatch):
    _enable_handler(monkeypatch)
    monkeypatch.setattr(signal_bot, "OTC_MANUAL", {})
    monkeypatch.setattr(signal_bot, "save_otc", lambda data: None)
    update, message = _update("1.1010 1.1020 1.1030")
    context = SimpleNamespace(user_data={"pair": "EUR/USD"})

    asyncio.run(signal_bot.receive_otc_closes(update, context))

    assert context.user_data["otc_close_only_mode"] is True
    assert "3/25" in message.replies[0][0]


def test_selecting_pair_exits_close_only_mode(monkeypatch):
    _enable_handler(monkeypatch)
    update, message = _update("EURUSD")
    context = SimpleNamespace(user_data={"otc_close_only_mode": True})

    asyncio.run(signal_bot.receive_otc_closes(update, context))

    assert context.user_data["pair"] == "EUR/USD"
    assert context.user_data["otc_close_only_mode"] is False
    assert message.replies


def test_saved_close_only_data_remains_guarded_after_context_restart(monkeypatch):
    _enable_handler(monkeypatch)
    monkeypatch.setattr(signal_bot, "OTC_MANUAL", {"EUR/USD": [1.1, 1.2]})
    update, message = _update("5")
    # A fresh Telegram user_data mapping has no in-memory mode flag.
    context = SimpleNamespace(user_data={"pair": "EUR/USD"})

    monkeypatch.setattr(
        signal_bot, "get_signal",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("must not fall back to live market data")
        ),
    )
    asyncio.run(signal_bot.receive_otc_closes(update, context))

    assert "إغلاق فقط" in message.replies[0][0]
