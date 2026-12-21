"""Security regression tests for ADMIN_COMMANDS_ONLY in both standalone bots.

These tests construct handler objects and call callbacks directly; they never start
Telegram polling, open network connections, or run market providers.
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


@pytest.fixture(params=["gold", "forex"])
def bot(request, monkeypatch):
    if request.param == "gold":
        from gold_bot import gold_bot as module
    else:
        from qawi_bot import signal_bot as module
    monkeypatch.setattr(module, "ADMIN_ID", 424242)
    monkeypatch.setattr(module, "ADMIN_COMMANDS_ONLY", True)
    return request.param, module


def run(coro):
    return asyncio.run(coro)


def test_admin_mode_registers_only_three_commands_and_command_rejection(bot):
    _, module = bot
    app = FakeApplication()
    module.register_handlers(app)

    commands = [handler for handler in app.handlers if isinstance(handler, CommandHandler)]
    messages = [handler for handler in app.handlers if isinstance(handler, MessageHandler)]
    assert {command for handler in commands for command in handler.commands} == {
        "start", "health", "stats"
    }
    assert len(commands) == 3
    assert len(messages) == 1
    assert not any(isinstance(handler, CallbackQueryHandler) for handler in app.handlers)


def test_non_admin_is_rejected_by_all_three_allowed_commands(bot):
    _, module = bot
    for handler in (module.start, module.health_cmd, module.stats_cmd):
        message = FakeMessage()
        update = FakeUpdate(999999, message)
        run(handler(update, SimpleNamespace(user_data={})))
        assert len(message.replies) == 1
        assert "متاح" in message.replies[0][0] or "خاص" in message.replies[0][0]


def test_admin_start_exposes_no_analysis_keyboard(bot):
    _, module = bot
    message = FakeMessage()
    update = FakeUpdate(module.ADMIN_ID, message)
    run(module.start(update, SimpleNamespace(user_data={})))
    assert len(message.replies) == 1
    text, kwargs = message.replies[0]
    assert "وضع الإدارة فقط" in text
    assert "health" in text and "stats" in text
    assert "reply_markup" not in kwargs


def test_admin_health_and_stats_are_available_without_market_access(bot, monkeypatch):
    _, module = bot
    monkeypatch.setattr(module, "validate_risk_config", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(
        module, "build_health_snapshot",
        lambda *_a, **_k: {"mode": "dry_run", "database": "ok", "outbox": "not_initialized",
                           "pending": 0, "inflight": 0, "delivered": 0, "dead": 0,
                           "oldest_queued_age_seconds": None, "worker": "not_started",
                           "risk_config": "valid", "risk_reason": ""},
    )
    monkeypatch.setattr(module, "format_health_report", lambda *_a, **_k: "HEALTH_OK")
    monkeypatch.setattr(module, "fetch_stats_snapshot", lambda: ([], []))
    monkeypatch.setattr(module, "evaluate_daily_risk", lambda *_a, **_k: {"allowed": True})
    monkeypatch.setattr(module, "format_daily_risk_report", lambda *_a, **_k: "RISK_READ_ONLY")
    message = FakeMessage()
    update = FakeUpdate(module.ADMIN_ID, message)
    context = SimpleNamespace(user_data={})

    run(module.health_cmd(update, context))
    run(module.stats_cmd(update, context))

    assert message.replies[0][0] == "HEALTH_OK"
    assert "إحصائيات الأداء" in message.replies[1][0]
    assert "RISK_READ_ONLY" in message.replies[1][0]


def test_admin_mode_skips_tracker_outbox_and_scanner_startup(bot, monkeypatch):
    _, module = bot
    def forbidden(*_args, **_kwargs):
        pytest.fail("admin-only startup must not start persistence workers")
    monkeypatch.setattr(module, "start_tracker", forbidden)
    monkeypatch.setattr(module, "run_outbox_worker", forbidden)
    if hasattr(module, "AUTO_SCANNER_ENABLED"):
        monkeypatch.setattr(module, "AUTO_SCANNER_ENABLED", False)
    run(module.post_init(SimpleNamespace(bot=object())))


def test_admin_mode_blocks_analysis_ai_and_market_data(bot, monkeypatch):
    kind, module = bot
    monkeypatch.setattr(module, "analyze_market_with_gemini", lambda *_a, **_k: pytest.fail("Gemini called"))
    if kind == "gold":
        def guarded_market_fetch(*_args, **kwargs):
            assert kwargs.get("admin_commands_only") is True
            return []
        monkeypatch.setattr(module, "fetch_preferred_gold_candles", guarded_market_fetch)
        assert module.fetch_gold_candles("5min") == []
        direction, report = module.analyze_gold("5m")
    else:
        monkeypatch.setattr(module, "request_json", lambda *_a, **_k: pytest.fail("market provider called"))
        direction, report = module.get_signal("EUR/USD", "1min")
    assert direction == "WAIT"
    assert "الإدارة فقط" in report
    assert module._run_gold_market_ai("5m", "CALL", "report", {}) is None if kind == "gold" else module._run_forex_market_ai("EUR/USD", "1min", "CALL", "note", {}) is None


def test_admin_mode_ignores_callbacks_and_media_without_writes(bot, monkeypatch):
    kind, module = bot
    query = FakeCallbackQuery()
    update = FakeUpdate(module.ADMIN_ID, FakeMessage(), query)
    run(module.on_button(update, SimpleNamespace(user_data={})))
    assert query.answers and "محظورة" in query.answers[0]

    if kind == "gold":
        monkeypatch.setattr(module, "_atomic_write_json", lambda *_a, **_k: pytest.fail("media write attempted"))
        media_update = FakeUpdate(module.ADMIN_ID, SimpleNamespace(sticker=SimpleNamespace(file_id="x"), text=None))
        run(module.save_custom_media(media_update, SimpleNamespace()))
    else:
        monkeypatch.setattr(module, "save_stickers", lambda *_a, **_k: pytest.fail("sticker write attempted"))
        media_update = FakeUpdate(module.ADMIN_ID, SimpleNamespace(sticker=SimpleNamespace(file_id="x"), photo=None, text=None))
        run(module.save_sticker(media_update, SimpleNamespace()))
        run(module.scan_pairs_photo(media_update, SimpleNamespace()))
        run(module.receive_otc_closes(media_update, SimpleNamespace()))


def test_admin_only_polling_gate_requires_dry_run_and_explicit_mode():
    from gold_bot.safety import SafetyGate as GoldSafetyGate, SafetyGateBlocked as GoldBlocked
    from qawi_bot.safety import SafetyGate as QawiSafetyGate, SafetyGateBlocked as QawiBlocked

    assert GoldSafetyGate is not QawiSafetyGate
    for gate, blocked in (
        (GoldSafetyGate, GoldBlocked),
        (QawiSafetyGate, QawiBlocked),
    ):
        gate.require_admin_polling(
            admin_commands_only=True, environ={"UNIFIED_DRY_RUN": "1"}
        )
        with pytest.raises(blocked):
            gate.require_admin_polling(
                admin_commands_only=True, environ={"UNIFIED_DRY_RUN": "0"}
            )
        with pytest.raises(blocked):
            gate.require_admin_polling(
                admin_commands_only=False, environ={"UNIFIED_DRY_RUN": "1"}
            )

def test_admin_only_unknown_commands_are_rejected_for_admin_and_non_admin(bot):
    _, module = bot
    for user_id in (module.ADMIN_ID, 999999):
        message = FakeMessage()
        update = FakeUpdate(user_id, message)
        run(module.admin_only_reject_command(update, SimpleNamespace()))
        assert len(message.replies) == 1
        assert "الأوامر المتاحة" in message.replies[0][0] or "المسؤول" in message.replies[0][0]


def test_admin_only_main_uses_fake_polling_and_does_not_require_market_key(bot, monkeypatch):
    kind, module = bot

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

    monkeypatch.setattr(module, "ADMIN_COMMANDS_ONLY", True)
    monkeypatch.setattr(module, "ADMIN_ID", 424242)
    monkeypatch.setattr(module, "BOT_TOKEN" if kind == "gold" else "TOKEN", "test-token")
    monkeypatch.setattr(module, "TD_KEY", "")
    monkeypatch.setattr(module, "_configure_standalone_safety", lambda: None)
    monkeypatch.setattr(module, "_unified_dry_run_enabled", lambda: True)
    gate_calls = []
    monkeypatch.setattr(
        module.SafetyGate, "require_admin_polling",
        lambda **kwargs: gate_calls.append(kwargs),
    )
    if kind == "gold":
        monkeypatch.setattr(module, "ApplicationBuilder", FakeBuilder)
    else:
        monkeypatch.setattr(module, "Application", SimpleNamespace(builder=FakeBuilder))
    with pytest.raises(StopBeforePolling):
        module.main()
    assert gate_calls == [{"admin_commands_only": True}]
