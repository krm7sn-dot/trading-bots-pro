from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from unified_bot.application import (
    _start_engines,
    _stop_engines,
    build_application,
    health_handler,
    route_callback,
    route_message,
    unified_start,
)
from unified_bot.config import load_config


ROOT = Path(__file__).resolve().parents[1]


def test_unified_config_requires_one_token_admin_and_market_data_key():
    config = load_config({
        "ZAQORA_BOT_TOKEN": "test-token",
        "ADMIN_ID": "77",
        "TD_API_KEY": "test-market-key",
    })
    assert config.token == "test-token"
    assert config.admin_id == 77
    assert config.td_api_key == "test-market-key"

    with pytest.raises(ValueError, match="ZAQORA_BOT_TOKEN"):
        load_config({"ADMIN_ID": "77", "TD_API_KEY": "key"})
    with pytest.raises(ValueError, match="ADMIN_ID"):
        load_config({
            "ZAQORA_BOT_TOKEN": "test-token",
            "ADMIN_ID": "0",
            "TD_API_KEY": "key",
        })
    with pytest.raises(ValueError, match="TD_API_KEY"):
        load_config({"ZAQORA_BOT_TOKEN": "test-token", "ADMIN_ID": "77"})


class FakeMessage:
    def __init__(self, *, text=None, sticker=None, photo=None):
        self.text = text
        self.sticker = sticker
        self.photo = photo
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.message = FakeMessage()
        self.answers = []

    async def answer(self, text=None):
        self.answers.append(text)


class FakeContext:
    def __init__(self):
        self.user_data = {}


class FakeEngine:
    DEFAULT_PAIR = "EUR/USD"

    def __init__(self):
        self.calls = []
        self.lifecycle = []

    def gold_reply_keyboard(self):
        return "gold-keyboard"

    def forex_keyboard(self, pair):
        return f"forex-keyboard:{pair}"

    def timeframes_reply_keyboard(self, pair):
        return f"forex-timeframes:{pair}"

    async def start(self, update, context):
        self.calls.append(("start", update, context))

    async def on_button(self, update, context):
        self.calls.append(("button", update.callback_query.data))

    async def save_custom_media(self, update, context):
        self.calls.append(("gold-message", update.message.text, bool(update.message.photo), bool(update.message.sticker)))

    async def save_sticker(self, update, context):
        self.calls.append(("forex-sticker", update.message.sticker))

    async def scan_pairs_photo(self, update, context):
        self.calls.append(("forex-photo", update.message.photo))

    async def receive_otc_closes(self, update, context):
        self.calls.append(("forex-text", update.message.text))

    async def stats_cmd(self, update, context):
        self.calls.append(("stats", "engine"))

    async def health_cmd(self, update, context):
        self.calls.append(("health", "engine"))

    async def post_init(self, app):
        self.lifecycle.append("start")

    async def post_shutdown(self, app):
        self.lifecycle.append("stop")


def _engines():
    return SimpleNamespace(gold=FakeEngine(), forex=FakeEngine())


def _update(user_id=77, *, message=None, callback=None):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        message=message,
        callback_query=callback,
    )


def test_callback_router_keeps_gold_and_forex_actions_separate():
    engines = _engines()
    context = FakeContext()

    gold_update = _update(callback=FakeQuery("gold_5m"))
    asyncio.run(route_callback(gold_update, context, engines, 77))
    assert context.user_data["active_engine"] == "gold"
    assert engines.gold.calls == [("button", "gold_5m")]
    assert engines.forex.calls == []

    forex_update = _update(callback=FakeQuery("pair:EUR/USD"))
    asyncio.run(route_callback(forex_update, context, engines, 77))
    assert context.user_data["active_engine"] == "forex"
    assert engines.forex.calls == [("button", "pair:EUR/USD")]
    assert engines.gold.calls == [("button", "gold_5m")]


def test_engine_selection_callbacks_choose_one_module_keyboard():
    engines = _engines()
    context = FakeContext()

    gold_query = FakeQuery("engine:gold")
    asyncio.run(route_callback(_update(callback=gold_query), context, engines, 77))
    assert context.user_data["active_engine"] == "gold"
    assert gold_query.answers == [None]
    assert engines.gold.calls == []
    assert engines.gold is not engines.forex

    forex_query = FakeQuery("engine:forex")
    asyncio.run(route_callback(_update(callback=forex_query), context, engines, 77))
    assert context.user_data["active_engine"] == "forex"
    assert forex_query.answers == [None]
    assert forex_query.message.replies[0][1]["reply_markup"] == "forex-timeframes:EUR/USD"


def test_message_router_dispatches_by_active_engine_and_message_type():
    engines = _engines()
    context = FakeContext()

    context.user_data["active_engine"] = "gold"
    gold_message = FakeMessage(text="5m", photo=["gold-photo"])
    asyncio.run(route_message(_update(message=gold_message), context, engines, 77))
    assert engines.gold.calls == [("gold-message", "5m", True, False)]
    assert engines.forex.calls == []

    context.user_data["active_engine"] = "forex"
    sticker = object()
    photo = object()
    asyncio.run(route_message(_update(message=FakeMessage(sticker=sticker)), context, engines, 77))
    asyncio.run(route_message(_update(message=FakeMessage(photo=photo)), context, engines, 77))
    asyncio.run(route_message(_update(message=FakeMessage(text="100.2")), context, engines, 77))
    assert engines.forex.calls == [
        ("forex-sticker", sticker),
        ("forex-photo", photo),
        ("forex-text", "100.2"),
    ]


def test_router_denies_non_admin_and_requires_engine_selection():
    engines = _engines()
    context = FakeContext()
    denied_query = FakeQuery("gold_5m")
    asyncio.run(route_callback(_update(user_id=88, callback=denied_query), context, engines, 77))
    assert denied_query.answers == ["غير مصرح."]
    assert engines.gold.calls == [] and engines.forex.calls == []

    message = FakeMessage(text="5m")
    asyncio.run(route_message(_update(message=message), context, engines, 77))
    assert len(message.replies) == 1
    assert "اختر Gold أو Forex" in message.replies[0][0]
    assert engines.gold.calls == [] and engines.forex.calls == []


def test_unified_start_clears_engine_selection_and_shows_home_menu():
    context = FakeContext()
    context.user_data["active_engine"] = "forex"
    message = FakeMessage()
    asyncio.run(unified_start(_update(message=message), context, 77))
    assert "active_engine" not in context.user_data
    assert "Zaqora Trading" in message.replies[0][0]
    keyboard = message.replies[0][1]["reply_markup"]
    callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
    assert callbacks == ["engine:gold", "engine:forex"]


def test_lifecycle_starts_and_stops_both_engines_without_polling():
    engines = _engines()
    app = object()
    asyncio.run(_start_engines(app, engines))
    assert engines.gold.lifecycle == ["start"]
    assert engines.forex.lifecycle == ["start"]

    asyncio.run(_stop_engines(app, engines))
    assert engines.gold.lifecycle == ["start", "stop"]
    assert engines.forex.lifecycle == ["start", "stop"]


def test_application_registers_one_router_and_engine_commands(monkeypatch):
    monkeypatch.setenv("ZAQORA_UNIFIED_MODE", "0")
    monkeypatch.setenv("ADMIN_COMMANDS_ONLY", "0")
    monkeypatch.setenv("ADMIN_ID", "1")
    engines = _engines()
    app = build_application(
        token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
        admin_id=77,
        engines=engines,
    )
    handlers = app.handlers[0]
    command_names = {
        name
        for handler in handlers
        if hasattr(handler, "commands")
        for name in handler.commands
    }
    assert {"start", "gold", "forex", "stats", "health", "goldstats", "forexstats"} <= command_names
    assert sum(type(handler).__name__ == "CallbackQueryHandler" for handler in handlers) == 1
    assert sum(type(handler).__name__ == "MessageHandler" for handler in handlers) == 1
    assert app.running is False


def test_unified_mode_uses_independent_database_paths_even_with_legacy_override():
    script = """
import os
import sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
os.environ["ZAQORA_UNIFIED_MODE"] = "1"
os.environ["SIGNAL_DB_PATH"] = str(root / "legacy-shared.sqlite3")
os.environ["GOLD_SIGNAL_DB_PATH"] = str(root / "gold-custom.sqlite3")
os.environ["QAWI_SIGNAL_DB_PATH"] = str(root / "forex-custom.sqlite3")
from gold_bot.signal_tracker import DB_PATH as gold_db
from qawi_bot.signal_tracker import DB_PATH as forex_db
assert gold_db == root / "gold-custom.sqlite3"
assert forex_db == root / "forex-custom.sqlite3"
assert gold_db != forex_db
print("engine_databases_are_separate=True")
"""
    env = os.environ.copy()
    env.pop("GOLD_SIGNAL_DB_PATH", None)
    env.pop("QAWI_SIGNAL_DB_PATH", None)
    env.pop("ZAQORA_UNIFIED_MODE", None)
    result = subprocess.run(
        [sys.executable, "-c", script, str(ROOT)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    assert "engine_databases_are_separate=True" in result.stdout


def test_risk_and_ai_settings_are_namespaced_in_unified_mode(monkeypatch):
    monkeypatch.setenv("ZAQORA_UNIFIED_MODE", "1")
    monkeypatch.setenv("RISK_COSTS_JSON", '{"legacy": true}')
    monkeypatch.setenv("GOLD_RISK_COSTS_JSON", '{"XAU/USD": {"spread_price": 0.5}}')
    monkeypatch.setenv("QAWI_RISK_COSTS_JSON", '{"EUR/USD": {"spread_price": 0.0001}}')
    monkeypatch.setenv("GOLD_AI_SHADOW_ENABLED", "1")
    monkeypatch.setenv("QAWI_AI_SHADOW_ENABLED", "0")
    monkeypatch.setenv("AI_SHADOW_ENABLED", "1")

    import importlib

    gold_risk = importlib.reload(importlib.import_module("gold_bot.risk_engine"))
    forex_risk = importlib.reload(importlib.import_module("qawi_bot.risk_engine"))
    gold_ai = importlib.reload(importlib.import_module("gold_bot.ai_validator"))
    forex_ai = importlib.reload(importlib.import_module("qawi_bot.ai_validator"))

    gold_risk_setting = gold_risk._engine_setting
    forex_risk_setting = forex_risk._engine_setting
    gold_ai_setting = gold_ai._engine_setting
    forex_ai_setting = forex_ai._engine_setting

    assert gold_risk_setting("RISK_COSTS_JSON") != forex_risk_setting("RISK_COSTS_JSON")
    assert gold_risk_setting("RISK_COSTS_JSON").startswith('{"XAU/USD"')
    assert forex_risk_setting("RISK_COSTS_JSON").startswith('{"EUR/USD"')
    assert gold_ai_setting("AI_SHADOW_ENABLED", "0") == "1"
    assert forex_ai_setting("AI_SHADOW_ENABLED", "0") == "0"


def test_real_engine_modules_build_one_application_without_starting_services(monkeypatch):
    monkeypatch.delenv("ADMIN_COMMANDS_ONLY", raising=False)
    script = """
import sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from unified_bot.application import build_application
import os
os.environ["TD_API_KEY"] = "test-only-key"
app = build_application(
    token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
    admin_id=77,
)
from gold_bot import gold_bot as gold
from qawi_bot import signal_bot as forex
from gold_bot.signal_tracker import DB_PATH as gold_db
from qawi_bot.signal_tracker import DB_PATH as forex_db
assert gold.ADMIN_ID == 77
assert forex.ADMIN_ID == 77
assert gold_db != forex_db
assert app.running is False
assert "gold_bot.gold_bot" in sys.modules
assert "qawi_bot.signal_bot" in sys.modules
assert sum(type(handler).__name__ == "CallbackQueryHandler"
           for handler in app.handlers[0]) == 1
print("single_application_built_without_polling=True")
"""
    env = os.environ.copy()
    for key in (
        "ZAQORA_BOT_TOKEN", "ADMIN_ID", "TD_API_KEY",
        "SIGNAL_DB_PATH", "GOLD_SIGNAL_DB_PATH", "QAWI_SIGNAL_DB_PATH",
        "ZAQORA_UNIFIED_MODE",
    ):
        env.pop(key, None)
    result = subprocess.run(
        [sys.executable, "-c", script, str(ROOT)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert "single_application_built_without_polling=True" in result.stdout


def test_gold_shutdown_cancels_scanner_and_outbox_worker(monkeypatch):
    monkeypatch.setenv("UNIFIED_DRY_RUN", "0")
    from gold_bot import gold_bot as gold

    monkeypatch.setattr(gold, "AUTO_SCANNER_ENABLED", True)
    monkeypatch.setattr(gold, "ADMIN_COMMANDS_ONLY", False)
    monkeypatch.setattr(gold, "_AUTO_SCANNER_TASK", None)
    monkeypatch.setattr(gold, "_OUTBOX_TASK", None)
    monkeypatch.setattr(gold, "_BG_TASKS", set())
    lifecycle = []
    monkeypatch.setattr(gold, "start_tracker", lambda: lifecycle.append("start"))
    monkeypatch.setattr(gold, "shutdown_tracker", lambda: lifecycle.append("stop"))

    async def exercise():
        scanner_started = asyncio.Event()
        scanner_cancelled = asyncio.Event()
        outbox_started = asyncio.Event()
        outbox_cancelled = asyncio.Event()
        background_finished = asyncio.Event()

        async def fake_scanner(app):
            scanner_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                scanner_cancelled.set()
                raise

        async def fake_outbox_worker(db_path, bot):
            outbox_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                outbox_cancelled.set()
                raise

        async def fake_background():
            await asyncio.sleep(0)
            background_finished.set()

        class FakeApp:
            bot = object()

        app = FakeApp()
        monkeypatch.setattr(gold, "auto_scanner_loop", fake_scanner)
        monkeypatch.setattr(gold, "run_outbox_worker", fake_outbox_worker)
        await gold.post_init(app)
        await scanner_started.wait()
        await outbox_started.wait()
        first_scanner_task = gold._AUTO_SCANNER_TASK
        first_outbox_task = gold._OUTBOX_TASK

        # Repeated initialization must not create duplicate lifecycle tasks.
        await gold.post_init(app)
        assert gold._AUTO_SCANNER_TASK is first_scanner_task
        assert gold._OUTBOX_TASK is first_outbox_task

        background_task = asyncio.create_task(fake_background())
        gold._BG_TASKS.add(background_task)
        await gold.post_shutdown(app)

        assert first_scanner_task.done() and first_scanner_task.cancelled()
        assert first_outbox_task.done() and first_outbox_task.cancelled()
        assert scanner_cancelled.is_set()
        assert outbox_cancelled.is_set()
        assert background_finished.is_set()
        assert lifecycle == ["start", "start", "stop"]

    asyncio.run(exercise())


def test_forex_lifecycle_starts_and_stops_outbox_worker(monkeypatch):
    monkeypatch.setenv("UNIFIED_DRY_RUN", "0")
    from qawi_bot import signal_bot as forex

    monkeypatch.setattr(forex, "_OUTBOX_TASK", None)
    monkeypatch.setattr(forex, "ADMIN_COMMANDS_ONLY", False)
    monkeypatch.setattr(forex, "validate_risk_config", lambda pairs: (True, "ok"))
    lifecycle = []
    monkeypatch.setattr(forex, "start_tracker", lambda: lifecycle.append("start"))
    monkeypatch.setattr(forex, "shutdown_tracker", lambda: lifecycle.append("stop"))

    async def exercise():
        worker_started = asyncio.Event()
        worker_cancelled = asyncio.Event()

        async def fake_worker(db_path, bot):
            worker_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                worker_cancelled.set()
                raise

        class FakeApp:
            bot = object()

        app = FakeApp()
        monkeypatch.setattr(forex, "run_outbox_worker", fake_worker)
        await forex.post_init(app)
        await worker_started.wait()
        task = forex._OUTBOX_TASK
        await forex.post_shutdown(app)

        assert task.done() and task.cancelled()
        assert worker_cancelled.is_set()
        assert lifecycle == ["start", "stop"]

    asyncio.run(exercise())


def test_forex_shutdown_waits_for_background_tasks_before_tracker_close(monkeypatch):
    from qawi_bot import signal_bot as forex
    monkeypatch.setattr(forex, "ADMIN_COMMANDS_ONLY", False)

    monkeypatch.setattr(forex, "_BG_TASKS", set())
    lifecycle = []
    monkeypatch.setattr(forex, "shutdown_tracker", lambda: lifecycle.append("stop"))

    async def exercise():
        finished = asyncio.Event()

        async def fake_background():
            await asyncio.sleep(0)
            finished.set()

        task = asyncio.create_task(fake_background())
        forex._BG_TASKS.add(task)
        await forex.post_shutdown(object())
        assert finished.is_set()
        assert lifecycle == ["stop"]

    asyncio.run(exercise())


def test_real_engine_build_requires_market_data_key(monkeypatch):
    from unified_bot import application as unified_application

    monkeypatch.setattr(unified_application, "load_root_environment", lambda: {})
    monkeypatch.delenv("TD_API_KEY", raising=False)
    monkeypatch.setenv("ZAQORA_UNIFIED_MODE", "0")
    with pytest.raises(ValueError, match="TD_API_KEY"):
        unified_application.build_application(
            token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
            admin_id=77,
        )


def test_unified_config_parses_dry_run_strictly():
    base = {
        "ZAQORA_BOT_TOKEN": "test-token",
        "ADMIN_ID": "77",
        "TD_API_KEY": "test-market-key",
    }
    assert load_config(base).dry_run is True
    assert load_config({**base, "UNIFIED_DRY_RUN": "1"}).dry_run is True
    assert load_config({**base, "UNIFIED_DRY_RUN": "false"}).dry_run is False
    with pytest.raises(ValueError, match="UNIFIED_DRY_RUN"):
        load_config({**base, "UNIFIED_DRY_RUN": "sometimes"})
    with pytest.raises(ValueError, match="UNIFIED_DRY_RUN"):
        load_config({**base, "UNIFIED_DRY_RUN": ""})


def test_unified_dry_run_skips_engine_lifecycle(monkeypatch):
    from unified_bot import application as unified_application

    monkeypatch.setenv("UNIFIED_DRY_RUN", "1")
    monkeypatch.setenv("ZAQORA_UNIFIED_MODE", "0")
    engines = _engines()
    app = unified_application.build_application(
        token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
        admin_id=77,
        engines=engines,
    )
    asyncio.run(app.post_init(app))
    assert engines.gold.lifecycle == []
    assert engines.forex.lifecycle == []
    assert app.running is False


def test_unified_dry_run_main_never_starts_polling(monkeypatch):
    from unified_bot import application as unified_application

    class PollingMustNotStart:
        def run_polling(self, **kwargs):
            raise AssertionError("polling must not start in dry-run mode")

    monkeypatch.setenv("UNIFIED_DRY_RUN", "1")
    monkeypatch.setattr(
        unified_application, "build_application",
        lambda **kwargs: PollingMustNotStart(),
    )
    unified_application.main()


def test_standalone_engine_post_init_skips_tracker_in_dry_run(monkeypatch):
    from gold_bot import gold_bot as gold
    from qawi_bot import signal_bot as forex

    monkeypatch.setenv("UNIFIED_DRY_RUN", "1")
    monkeypatch.setattr(gold, "start_tracker", lambda: (_ for _ in ()).throw(AssertionError("Gold tracker started")))
    monkeypatch.setattr(forex, "start_tracker", lambda: (_ for _ in ()).throw(AssertionError("Forex tracker started")))

    asyncio.run(gold.post_init(object()))
    asyncio.run(forex.post_init(object()))


def test_forex_standalone_main_exits_without_polling_in_dry_run(monkeypatch):
    from qawi_bot import signal_bot as forex
    monkeypatch.setattr(forex, "ADMIN_COMMANDS_ONLY", False)

    monkeypatch.setenv("UNIFIED_DRY_RUN", "true")
    monkeypatch.setattr(forex, "Application", None, raising=False)
    forex.main()


def test_engine_startup_failure_rolls_back_partially_initialized_engine():
    class FailingEngine(FakeEngine):
        async def post_init(self, app):
            self.lifecycle.append("partial-start")
            raise RuntimeError("startup failed after partial allocation")

    engines = SimpleNamespace(gold=FakeEngine(), forex=FailingEngine())
    with pytest.raises(RuntimeError, match="startup failed"):
        asyncio.run(_start_engines(object(), engines))
    assert engines.gold.lifecycle == ["start", "stop"]
    assert engines.forex.lifecycle == ["partial-start", "stop"]


def test_unified_health_routes_selected_engine_or_both(monkeypatch):
    engines = _engines()
    update = _update(message=FakeMessage())
    context = FakeContext()

    context.user_data["active_engine"] = "gold"
    asyncio.run(health_handler(update, context, engines, 77))
    assert engines.gold.calls == [("health", "engine")]
    assert engines.forex.calls == []

    context.user_data["active_engine"] = "forex"
    asyncio.run(health_handler(update, context, engines, 77))
    assert engines.forex.calls == [("health", "engine")]

    context.user_data.pop("active_engine")
    asyncio.run(health_handler(update, context, engines, 77))
    assert engines.gold.calls == [("health", "engine"), ("health", "engine")]
    assert engines.forex.calls == [("health", "engine"), ("health", "engine")]


def test_unified_health_rejects_non_admin():
    engines = _engines()
    update = _update(user_id=999, message=FakeMessage())
    asyncio.run(health_handler(update, FakeContext(), engines, 77))
    assert engines.gold.calls == []
    assert engines.forex.calls == []


def test_unified_application_rejects_resolved_database_path_collision(tmp_path):
    from pathlib import Path
    from types import SimpleNamespace
    from unified_bot.application import _validate_engine_database_paths

    shared = tmp_path / "shared.sqlite3"
    engines = SimpleNamespace(
        gold=SimpleNamespace(DB_PATH=shared),
        forex=SimpleNamespace(DB_PATH=shared.parent / "." / shared.name),
    )
    with pytest.raises(ValueError, match="must resolve to different files"):
        _validate_engine_database_paths(engines)



def test_engine_config_scopes_are_immutable_and_do_not_mutate_process_environment(tmp_path):
    from unified_bot.config import (
        EngineConfig, engine_environment_scope, current_engine_environment,
        load_engine_config, load_root_environment,
    )

    env_file = tmp_path / ".env"
    env_file.write_text("ROOT_ONLY=from-file\n", encoding="utf-8")
    before = dict(os.environ)
    root = load_root_environment(env_file)
    assert root["ROOT_ONLY"] == "from-file"
    assert dict(os.environ) == before

    base = {
        "ADMIN_ID": "77",
        "TD_API_KEY": "test-key",
        "GOLD_AI_SHADOW_ENABLED": "1",
        "QAWI_AI_SHADOW_ENABLED": "0",
        "ZAQORA_UNIFIED_MODE": "1",
    }
    gold = load_engine_config("gold", base)
    forex = load_engine_config("forex", base)
    assert gold.values["ZAQORA_ENGINE_NAME"] == "gold"
    assert forex.values["ZAQORA_ENGINE_NAME"] == "forex"
    assert gold.values["GOLD_AI_SHADOW_ENABLED"] == "1"
    assert forex.values["QAWI_AI_SHADOW_ENABLED"] == "0"

    with engine_environment_scope(gold):
        assert current_engine_environment()["ZAQORA_ENGINE_NAME"] == "gold"
    with engine_environment_scope(forex):
        assert current_engine_environment()["ZAQORA_ENGINE_NAME"] == "forex"
    assert dict(os.environ) == before


def test_real_unified_build_keeps_process_environment_unchanged_and_isolates_engines():
    script = """
import os
import sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
before = dict(os.environ)
from unified_bot.application import build_application
app = build_application()
assert dict(os.environ) == before
assert "ZAQORA_UNIFIED_MODE" not in os.environ
from gold_bot import gold_bot as gold
from qawi_bot import signal_bot as forex
from gold_bot.ai_validator import _engine_setting as gold_ai
from qawi_bot.ai_validator import _engine_setting as forex_ai
from gold_bot.signal_tracker import DB_PATH as gold_db
from qawi_bot.signal_tracker import DB_PATH as forex_db
assert gold.ADMIN_ID == 77 and forex.ADMIN_ID == 77
assert gold_db == Path(os.environ["GOLD_SIGNAL_DB_PATH"]).resolve()
assert forex_db == Path(os.environ["QAWI_SIGNAL_DB_PATH"]).resolve()
assert gold_db != forex_db
assert gold_ai("AI_SHADOW_ENABLED", "0") == "1"
assert forex_ai("AI_SHADOW_ENABLED", "0") == "0"
assert app.running is False
print("isolated_engine_config_without_global_env_mutation=True")
"""
    env = os.environ.copy()
    for key in (
        "ZAQORA_BOT_TOKEN", "ADMIN_ID", "TD_API_KEY", "UNIFIED_DRY_RUN",
        "SIGNAL_DB_PATH", "GOLD_SIGNAL_DB_PATH", "QAWI_SIGNAL_DB_PATH",
        "ZAQORA_UNIFIED_MODE", "GOLD_AI_SHADOW_ENABLED",
        "QAWI_AI_SHADOW_ENABLED", "AI_SHADOW_ENABLED",
    ):
        env.pop(key, None)
    env.update({
        "ZAQORA_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
        "ADMIN_ID": "77",
        "TD_API_KEY": "test-only-key",
        "UNIFIED_DRY_RUN": "1",
        "GOLD_SIGNAL_DB_PATH": str(ROOT / "tmp-gold-isolated.sqlite3"),
        "QAWI_SIGNAL_DB_PATH": str(ROOT / "tmp-forex-isolated.sqlite3"),
        "GOLD_AI_SHADOW_ENABLED": "1",
        "QAWI_AI_SHADOW_ENABLED": "0",
        "AI_SHADOW_ENABLED": "1",
    })
    result = subprocess.run(
        [sys.executable, "-c", script, str(ROOT)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    assert result.returncode == 0, (
        "Unified build subprocess failed:\n"
        + result.stdout
        + "\n"
        + result.stderr
    )
    assert "isolated_engine_config_without_global_env_mutation=True" in result.stdout


def test_standalone_engines_configure_safety_from_dotenv_snapshot(monkeypatch):
    from gold_bot import gold_bot as gold
    from qawi_bot import signal_bot as forex

    # A process-level value intentionally wins over the configured snapshot.
    # Clear it here so this test exercises the standalone dotenv fallback and
    # remains deterministic on developer machines and CI runners.
    monkeypatch.delenv("UNIFIED_DRY_RUN", raising=False)
    assert gold.SafetyGate is not forex.SafetyGate
    monkeypatch.setattr(gold.SafetyGate, "_default_environment", None)
    monkeypatch.setattr(forex.SafetyGate, "_default_environment", None)
    for module in (gold, forex):
        snapshot = {"UNIFIED_DRY_RUN": "0"}
        monkeypatch.setattr(module, "_ENGINE_ENV", snapshot)
        module._configure_standalone_safety()
        assert module.SafetyGate.dry_run_enabled() is False

    # Each standalone engine keeps its own fail-closed safety snapshot.
    monkeypatch.setenv("UNIFIED_DRY_RUN", "1")
    assert gold.SafetyGate.dry_run_enabled() is True
    assert forex.SafetyGate.dry_run_enabled() is True
    monkeypatch.setenv("UNIFIED_DRY_RUN", "0")
    assert gold.SafetyGate.dry_run_enabled() is False
    assert forex.SafetyGate.dry_run_enabled() is False


def test_admin_commands_only_registers_only_allowed_unified_commands(monkeypatch):
    from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler

    monkeypatch.setenv("UNIFIED_DRY_RUN", "1")
    engines = _engines()
    app = build_application(
        token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
        admin_id=77,
        engines=engines,
        environ={"UNIFIED_DRY_RUN": "1", "ADMIN_COMMANDS_ONLY": "1"},
    )

    handlers = app.handlers[0]
    command_names = {
        name
        for handler in handlers
        if isinstance(handler, CommandHandler)
        for name in handler.commands
    }
    assert command_names == {"start", "health", "stats"}
    assert sum(isinstance(handler, MessageHandler) for handler in handlers) == 1
    assert not any(isinstance(handler, CallbackQueryHandler) for handler in handlers)
    assert app.running is False
    assert engines.gold.lifecycle == []
    assert engines.forex.lifecycle == []


def test_admin_commands_only_router_does_not_dispatch_callbacks_or_messages():
    engines = _engines()
    context = FakeContext()
    context.user_data["active_engine"] = "gold"

    query = FakeQuery("gold_5m")
    asyncio.run(
        route_callback(
            _update(callback=query), context, engines, 77,
            admin_commands_only=True,
        )
    )
    assert query.answers == ["الأزرار والتحليل محظوران في وضع الإدارة فقط."]
    assert context.user_data["active_engine"] == "gold"
    assert engines.gold.calls == []
    assert engines.forex.calls == []

    message = FakeMessage(text="5m", photo=["should-not-be-routed"])
    asyncio.run(
        route_message(
            _update(message=message), context, engines, 77,
            admin_commands_only=True,
        )
    )
    assert message.replies == []
    assert engines.gold.calls == []
    assert engines.forex.calls == []


def test_admin_commands_only_start_clears_engine_and_shows_no_keyboard():
    context = FakeContext()
    context.user_data["active_engine"] = "forex"
    message = FakeMessage()

    asyncio.run(
        unified_start(
            _update(message=message), context, 77,
            admin_commands_only=True,
        )
    )

    assert "active_engine" not in context.user_data
    assert len(message.replies) == 1
    assert "وضع الإدارة فقط" in message.replies[0][0]
    assert "reply_markup" not in message.replies[0][1]

