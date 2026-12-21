"""Regression tests for the unified ADMIN_COMMANDS_ONLY security boundary.

No polling, network access, market providers, or engine lifecycle is started.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler

from unified_bot.application import (
    build_application,
    route_callback,
    route_message,
    unified_start,
)


class FakeMessage:
    def __init__(self, text=None, *, sticker=None, photo=None):
        self.text = text
        self.sticker = sticker
        self.photo = photo
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


class FakeQuery:
    def __init__(self, data="gold_5m"):
        self.data = data
        self.answers = []
        self.message = FakeMessage()

    async def answer(self, text=None):
        self.answers.append(text)


class FakeContext:
    def __init__(self):
        self.user_data = {}


class FakeEngine:
    DEFAULT_PAIR = "EUR/USD"

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if name in {"health_cmd", "stats_cmd"}:
            async def read_only_handler(update, context):
                self.calls.append((name,))
            return read_only_handler
        raise AttributeError(name)

    def gold_reply_keyboard(self):
        return "gold-keyboard"

    def timeframes_reply_keyboard(self, pair):
        return f"forex-keyboard:{pair}"

    async def start(self, update, context):
        self.calls.append(("start",))

    async def on_button(self, update, context):
        self.calls.append(("button",))

    async def save_custom_media(self, update, context):
        self.calls.append(("gold-message",))

    async def save_sticker(self, update, context):
        self.calls.append(("forex-sticker",))

    async def scan_pairs_photo(self, update, context):
        self.calls.append(("forex-photo",))

    async def receive_otc_closes(self, update, context):
        self.calls.append(("forex-text",))

    async def post_init(self, app):
        self.calls.append(("post_init",))

    async def post_shutdown(self, app):
        self.calls.append(("post_shutdown",))


def _engines():
    return SimpleNamespace(gold=FakeEngine(), forex=FakeEngine())


def _update(user_id=77, *, message=None, callback=None):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        message=message,
        callback_query=callback,
    )


def _build_admin_only_app():
    from unified_bot.safety import SafetyGate

    previous_environment = SafetyGate._default_environment
    engines = _engines()
    try:
        app = build_application(
            token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
            admin_id=77,
            engines=engines,
            environ={
                "UNIFIED_DRY_RUN": "1",
                "ADMIN_COMMANDS_ONLY": "1",
            },
        )
    finally:
        SafetyGate.configure_environment(previous_environment)
    return app, engines


def test_admin_only_registers_only_start_health_stats_and_command_rejection():
    app, _ = _build_admin_only_app()
    handlers = app.handlers[0]

    command_names = {
        name
        for handler in handlers
        if isinstance(handler, CommandHandler)
        for name in handler.commands
    }
    assert command_names == {"start", "health", "stats"}
    assert sum(isinstance(h, MessageHandler) for h in handlers) == 1
    assert not any(isinstance(h, CallbackQueryHandler) for h in handlers)


def test_admin_only_start_has_no_engine_selection_keyboard():
    _, _ = _build_admin_only_app()
    message = FakeMessage()
    context = FakeContext()
    context.user_data["active_engine"] = "forex"

    asyncio.run(
        unified_start(
            _update(message=message), context, 77, admin_commands_only=True
        )
    )

    assert "active_engine" not in context.user_data
    assert len(message.replies) == 1
    text, kwargs = message.replies[0]
    assert "وضع الإدارة فقط" in text
    assert "reply_markup" not in kwargs


def test_admin_only_callback_router_never_dispatches_to_either_engine():
    engines = _engines()
    query = FakeQuery("gold_5m")
    context = FakeContext()
    context.user_data["active_engine"] = "forex"

    asyncio.run(
        route_callback(
            _update(callback=query), context, engines, 77,
            admin_commands_only=True,
        )
    )

    assert query.answers == ["الأزرار والتحليل محظوران في وضع الإدارة فقط."]
    assert context.user_data["active_engine"] == "forex"
    assert engines.gold.calls == []
    assert engines.forex.calls == []


def test_admin_only_message_router_never_dispatches_or_changes_engine_state():
    engines = _engines()
    context = FakeContext()
    context.user_data["active_engine"] = "gold"
    messages = [
        FakeMessage("5m"),
        FakeMessage(sticker=object()),
        FakeMessage(photo=[object()]),
    ]

    for message in messages:
        asyncio.run(
            route_message(
                _update(message=message), context, engines, 77,
                admin_commands_only=True,
            )
        )

    assert context.user_data["active_engine"] == "gold"
    assert engines.gold.calls == []
    assert engines.forex.calls == []
    assert all(message.replies == [] for message in messages)


def test_admin_only_unknown_command_rejection_does_not_call_engines():
    app, engines = _build_admin_only_app()
    handlers = app.handlers[0]
    reject_handler = next(
        handler for handler in handlers
        if isinstance(handler, MessageHandler)
    )
    message = FakeMessage("/gold")
    asyncio.run(
        reject_handler.callback(
            _update(message=message), FakeContext()
        )
    )

    assert len(message.replies) == 1
    assert "الأوامر المتاحة" in message.replies[0][0]
    assert engines.gold.calls == []
    assert engines.forex.calls == []


def test_admin_only_unknown_command_rejects_non_admin_without_engine_dispatch():
    app, engines = _build_admin_only_app()
    reject_handler = next(
        handler for handler in app.handlers[0]
        if isinstance(handler, MessageHandler)
    )
    message = FakeMessage("/forex")
    asyncio.run(
        reject_handler.callback(
            _update(user_id=88, message=message), FakeContext()
        )
    )

    assert message.replies == [("⛔ غير مصرح.", {})]
    assert engines.gold.calls == []
    assert engines.forex.calls == []


def test_admin_only_dry_run_does_not_start_engine_lifecycle():
    app, engines = _build_admin_only_app()
    asyncio.run(app.post_init(app))
    assert engines.gold.calls == []
    assert engines.forex.calls == []
    assert app.running is False
