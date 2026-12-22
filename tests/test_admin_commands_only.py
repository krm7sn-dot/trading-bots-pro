"""Security regression tests for the standalone Gold admin-only interface.

These tests call fake handlers directly; they never start Telegram polling,
open network connections, or invoke live market providers.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler


class FakeMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


class FakeUpdate:
    def __init__(self, user_id, message=None, callback_query=None):
        self.effective_user = SimpleNamespace(id=user_id)
        self.effective_message = message
        self.message = message
        self.callback_query = callback_query


class FakeCallbackQuery:
    def __init__(self):
        self.answers = []

    async def answer(self, text=None):
        self.answers.append(text)


class FakeApplication:
    def __init__(self):
        self.handlers = []

    def add_handler(self, handler):
        self.handlers.append(handler)


@pytest.fixture
def bot(monkeypatch):
    from gold_bot import gold_bot as module

    monkeypatch.setattr(module, "ADMIN_ID", 424242)
    monkeypatch.setattr(module, "ADMIN_COMMANDS_ONLY", True)
    return module


def run(coro):
    return asyncio.run(coro)


def test_admin_mode_registers_only_three_commands_and_command_rejection(bot):
    app = FakeApplication()
    bot.register_handlers(app)

    commands = [handler for handler in app.handlers if isinstance(handler, CommandHandler)]
    messages = [handler for handler in app.handlers if isinstance(handler, MessageHandler)]
    assert {command for handler in commands for command in handler.commands} == {
        "start", "health", "stats"
    }
    assert len(commands) == 3
    assert len(messages) == 1
    assert not any(isinstance(handler, CallbackQueryHandler) for handler in app.handlers)


def test_non_admin_is_rejected_by_all_three_allowed_commands(bot):
    for handler in (bot.start, bot.health_cmd, bot.stats_cmd):
        message = FakeMessage()
        update = FakeUpdate(999999, message)
        run(handler(update, SimpleNamespace(user_data={})))
        assert len(message.replies) == 1
        assert "متاح" in message.replies[0][0] or "خاص" in message.replies[0][0]


def test_admin_start_exposes_no_analysis_keyboard(bot):
    message = FakeMessage()
    run(bot.start(FakeUpdate(bot.ADMIN_ID, message), SimpleNamespace(user_data={})))
    assert len(message.replies) == 1
    text, kwargs = message.replies[0]
    assert "وضع الإدارة فقط" in text
    assert "health" in text and "stats" in text
    assert "reply_markup" not in kwargs


def test_admin_health_and_stats_are_available_without_market_access(bot, monkeypatch):
    monkeypatch.setattr(bot, "validate_risk_config", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(
        bot,
        "build_health_snapshot",
        lambda *_a, **_k: {
            "mode": "dry_run", "database": "ok", "outbox": "not_initialized",
            "pending": 0, "inflight": 0, "delivered": 0, "dead": 0,
            "oldest_queued_age_seconds": None, "worker": "not_started",
            "risk_config": "valid", "risk_reason": "",
        },
    )
    monkeypatch.setattr(bot, "format_health_report", lambda *_a, **_k: "HEALTH_OK")
    monkeypatch.setattr(bot, "fetch_stats_snapshot", lambda: ([], []))
    monkeypatch.setattr(bot, "evaluate_daily_risk", lambda *_a, **_k: {"allowed": True})
    monkeypatch.setattr(bot, "format_daily_risk_report", lambda *_a, **_k: "RISK_READ_ONLY")
    message = FakeMessage()
    update = FakeUpdate(bot.ADMIN_ID, message)
    context = SimpleNamespace(user_data={})

    run(bot.health_cmd(update, context))
    run(bot.stats_cmd(update, context))

    assert message.replies[0][0] == "HEALTH_OK"
    assert "إحصائيات الأداء" in message.replies[1][0]
    assert "RISK_READ_ONLY" in message.replies[1][0]


def test_admin_mode_skips_tracker_outbox_and_scanner_startup(bot, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("admin-only startup must not start persistence workers")

    monkeypatch.setattr(bot, "start_tracker", forbidden)
    monkeypatch.setattr(bot, "run_outbox_worker", forbidden)
    monkeypatch.setattr(bot, "AUTO_SCANNER_ENABLED", False, raising=False)
    run(bot.post_init(SimpleNamespace(bot=object())))


def test_admin_mode_blocks_analysis_ai_and_market_data(bot, monkeypatch):
    monkeypatch.setattr(
        bot, "analyze_market_with_gemini",
        lambda *_a, **_k: pytest.fail("Gemini called"),
    )

    def guarded_market_fetch(*_args, **kwargs):
        assert kwargs.get("admin_commands_only") is True
        return []

    monkeypatch.setattr(bot, "fetch_preferred_gold_candles", guarded_market_fetch)
    assert bot.fetch_gold_candles("5min") == []
    direction, report = bot.analyze_gold("5m")
    assert direction == "WAIT"
    assert "الإدارة فقط" in report
    assert bot._run_gold_market_ai("5m", "CALL", "report", {}) is None


def test_admin_mode_ignores_callbacks_and_media_without_writes(bot, monkeypatch):
    query = FakeCallbackQuery()
    update = FakeUpdate(bot.ADMIN_ID, FakeMessage(), query)
    run(bot.on_button(update, SimpleNamespace(user_data={})))
    assert query.answers and "محظورة" in query.answers[0]

    monkeypatch.setattr(
        bot, "_atomic_write_json",
        lambda *_a, **_k: pytest.fail("media write attempted"),
    )
    media_update = FakeUpdate(
        bot.ADMIN_ID,
        SimpleNamespace(sticker=SimpleNamespace(file_id="x"), text=None),
    )
    run(bot.save_custom_media(media_update, SimpleNamespace()))


def test_admin_only_polling_gate_requires_dry_run_and_explicit_mode():
    from gold_bot.safety import SafetyGate, SafetyGateBlocked

    SafetyGate.require_admin_polling(
        admin_commands_only=True, environ={"UNIFIED_DRY_RUN": "1"}
    )
    with pytest.raises(SafetyGateBlocked):
        SafetyGate.require_admin_polling(
            admin_commands_only=True, environ={"UNIFIED_DRY_RUN": "0"}
        )
    with pytest.raises(SafetyGateBlocked):
        SafetyGate.require_admin_polling(
            admin_commands_only=False, environ={"UNIFIED_DRY_RUN": "1"}
        )


def test_admin_only_unknown_commands_are_rejected_for_admin_and_non_admin(bot):
    for user_id in (bot.ADMIN_ID, 999999):
        message = FakeMessage()
        update = FakeUpdate(user_id, message)
        run(bot.admin_only_reject_command(update, SimpleNamespace()))
        assert len(message.replies) == 1
        assert "الأوامر المتاحة" in message.replies[0][0] or "المسؤول" in message.replies[0][0]


def test_admin_only_main_uses_fake_polling_and_does_not_require_market_key(bot, monkeypatch):
    class StopBeforePolling(Exception):
        pass

    class FakeBuilder:
        def token(self, *_a, **_k): return self
        def connect_timeout(self, *_a, **_k): return self
        def read_timeout(self, *_a, **_k): return self
        def write_timeout(self, *_a, **_k): return self
        def post_init(self, *_a, **_k): return self
        def post_shutdown(self, *_a, **_k): return self
        def build(self): return FakeApplicationWithPollingStop()

    class FakeApplicationWithPollingStop(FakeApplication):
        def run_polling(self, **_kwargs):
            raise StopBeforePolling()

    monkeypatch.setattr(bot, "ADMIN_COMMANDS_ONLY", True)
    monkeypatch.setattr(bot, "ADMIN_ID", 424242)
    monkeypatch.setattr(bot, "BOT_TOKEN", "test-token")
    monkeypatch.setattr(bot, "TD_KEY", "")
    monkeypatch.setattr(bot, "_configure_standalone_safety", lambda: None)
    monkeypatch.setattr(bot, "_unified_dry_run_enabled", lambda: True)
    gate_calls = []
    monkeypatch.setattr(
        bot.SafetyGate, "require_admin_polling",
        lambda **kwargs: gate_calls.append(kwargs),
    )
    monkeypatch.setattr(bot, "ApplicationBuilder", FakeBuilder)

    with pytest.raises(StopBeforePolling):
        bot.main()
    assert gate_calls == [{"admin_commands_only": True}]
