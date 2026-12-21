"""One Telegram Application with strict routing to isolated Gold/Forex engines."""
from __future__ import annotations

import importlib
import logging
import os
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from unified_bot.config import (
    load_config, load_root_environment, load_engine_config,
    engine_environment_scope, parse_bool,
)
from unified_bot.safety import SafetyGate


def _is_admin(update: Update, admin_id: int) -> bool:
    user = update.effective_user
    return bool(user and user.id == admin_id)


def _load_engines(gold_config, forex_config) -> SimpleNamespace:
    # The aggregator passes each immutable snapshot into a package-local scope.
    # Neither standalone package imports this aggregator or the other engine.
    from gold_bot.config import engine_environment_scope as gold_environment_scope
    from gold_bot.safety import SafetyGate as GoldSafetyGate
    from qawi_bot.config import engine_environment_scope as qawi_environment_scope
    from qawi_bot.safety import SafetyGate as QawiSafetyGate

    with engine_environment_scope(gold_config):
        with gold_environment_scope(gold_config.values):
            GoldSafetyGate.configure_environment(gold_config.values)
            gold = importlib.import_module("gold_bot.gold_bot")

    with engine_environment_scope(forex_config):
        with qawi_environment_scope(forex_config.values):
            QawiSafetyGate.configure_environment(forex_config.values)
            forex = importlib.import_module("qawi_bot.signal_bot")

    return SimpleNamespace(gold=gold, forex=forex)


def _validate_engine_database_paths(engines: Any) -> None:
    gold_db = getattr(engines.gold, "DB_PATH", None)
    forex_db = getattr(engines.forex, "DB_PATH", None)
    if gold_db is None or forex_db is None:
        return  # Lightweight lifecycle/router test doubles have no database.
    gold_path = os.path.realpath(str(gold_db))
    forex_path = os.path.realpath(str(forex_db))
    if gold_path == forex_path:
        raise ValueError("Gold and Forex SQLite database paths must resolve to different files.")


def _home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🥇 Gold", callback_data="engine:gold")],
        [InlineKeyboardButton("💱 Forex", callback_data="engine:forex")],
    ])


async def unified_start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    admin_id: int,
    admin_commands_only: bool = False,
) -> None:
    if not _is_admin(update, admin_id):
        if update.message:
            await update.message.reply_text("⛔ هذا البوت خاص.")
        return
    context.user_data.pop("active_engine", None)
    if admin_commands_only:
        await update.message.reply_text(
            "وضع الإدارة فقط مفعّل. الأوامر المتاحة: /start /health /stats"
        )
        return
    await update.message.reply_text(
        "مرحباً بك في Zaqora Trading. اختر محرك التحليل:",
        reply_markup=_home_keyboard(),
    )


async def route_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    engines: Any,
    admin_id: int,
    admin_commands_only: bool = False,
) -> None:
    query = update.callback_query
    if query is None:
        return
    if admin_commands_only:
        await query.answer("الأزرار والتحليل محظوران في وضع الإدارة فقط.")
        return
    if not _is_admin(update, admin_id):
        await query.answer("غير مصرح.")
        return

    data = str(query.data or "")
    if data == "engine:gold":
        context.user_data["active_engine"] = "gold"
        await query.answer()
        await query.message.reply_text(
            "🥇 اختر إطار الذهب:",
            reply_markup=engines.gold.gold_reply_keyboard(),
        )
        return
    if data == "engine:forex":
        context.user_data["active_engine"] = "forex"
        pair = context.user_data.get("pair", engines.forex.DEFAULT_PAIR)
        await query.answer()
        await query.message.reply_text(
            f"💱 اختر إطار التحليل للزوج {pair}:",
            reply_markup=engines.forex.timeframes_reply_keyboard(pair),
        )
        return

    if data.startswith("gold_") or data == "toggle_radar":
        context.user_data["active_engine"] = "gold"
        await engines.gold.on_button(update, context)
        return

    if data.startswith(("menu:", "pair:", "sig:")):
        context.user_data["active_engine"] = "forex"
        await engines.forex.on_button(update, context)
        return

    await query.answer("طلب غير معروف.")


async def route_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    engines: Any,
    admin_id: int,
    admin_commands_only: bool = False,
) -> None:
    if admin_commands_only or not _is_admin(update, admin_id) or update.message is None:
        return

    active = context.user_data.get("active_engine")
    if active == "gold":
        await engines.gold.save_custom_media(update, context)
        return
    if active == "forex":
        message = update.message
        if message.sticker:
            await engines.forex.save_sticker(update, context)
        elif message.photo:
            await engines.forex.scan_pairs_photo(update, context)
        elif message.text:
            await engines.forex.receive_otc_closes(update, context)
        return

    await update.message.reply_text(
        "اختر Gold أو Forex أولاً من /start.",
        reply_markup=_home_keyboard(),
    )


async def health_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    engines: Any,
    admin_id: int,
) -> None:
    if not _is_admin(update, admin_id) or update.message is None:
        return
    active = context.user_data.get("active_engine")
    if active == "gold":
        await engines.gold.health_cmd(update, context)
    elif active == "forex":
        await engines.forex.health_cmd(update, context)
    else:
        await engines.gold.health_cmd(update, context)
        await engines.forex.health_cmd(update, context)


async def _route_stats(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    engines: Any,
    admin_id: int,
    selected: str | None = None,
) -> None:
    if not _is_admin(update, admin_id):
        return
    active = selected or context.user_data.get("active_engine")
    if active == "gold":
        await engines.gold.stats_cmd(update, context)
    elif active == "forex":
        await engines.forex.stats_cmd(update, context)
    elif update.message:
        await update.message.reply_text("اختر المحرك أولاً، أو استخدم /goldstats أو /forexstats.")


async def _start_engines(app: Application, engines: Any) -> None:
    # Register each engine for rollback before invoking its initializer: a
    # failing post_init may already have allocated tasks, DB handles or clients.
    started = []
    try:
        for engine in (engines.gold, engines.forex):
            started.append(engine)
            await engine.post_init(app)
    except Exception:
        for engine in reversed(started):
            try:
                await engine.post_shutdown(app)
            except Exception:
                logging.exception("Unified engine rollback failed")
        raise


async def _stop_engines(app: Application, engines: Any) -> None:
    failures = []
    for engine_name, engine in (("Forex", engines.forex), ("Gold", engines.gold)):
        try:
            await engine.post_shutdown(app)
        except Exception as exc:
            failures.append((engine_name, type(exc).__name__))
            logging.error(
                "Unified %s engine shutdown failed (%s)",
                engine_name, type(exc).__name__,
            )
    if failures:
        logging.error("Unified shutdown completed with %s engine failure(s)", len(failures))


def build_application(
    token: str | None = None,
    admin_id: int | None = None,
    engines: Any | None = None,
    environ: Mapping[str, str] | None = None,
) -> Application:
    """Build one application without starting polling or making network calls."""
    root_environment = dict(environ) if environ is not None else load_root_environment()
    SafetyGate.configure_environment(root_environment)

    if token is None or admin_id is None:
        config = load_config(root_environment)
        token = token or config.token
        admin_id = config.admin_id if admin_id is None else admin_id
    if not token or admin_id is None or int(admin_id) <= 0:
        raise ValueError("A bot token and positive admin ID are required.")

    # Existing engine handlers retain their own authorization guards. Propagate
    # the unified admin identity before importing either module so both guards
    # enforce exactly the same principal as the shared router.
    admin_id = int(admin_id)
    root_environment["ADMIN_ID"] = str(admin_id)
    dry_run = SafetyGate.dry_run_enabled(root_environment)
    admin_commands_only = parse_bool(
        root_environment.get("ADMIN_COMMANDS_ONLY"),
        name="ADMIN_COMMANDS_ONLY",
        default=False,
    )

    if engines is None:
        if not root_environment.get("TD_API_KEY", "").strip():
            raise ValueError("TD_API_KEY is required to load the trading engines.")
        engines = _load_engines(
            load_engine_config("gold", root_environment),
            load_engine_config("forex", root_environment),
        )

    _validate_engine_database_paths(engines)

    async def post_init(app: Application) -> None:
        if dry_run:
            logging.info("UNIFIED_DRY_RUN is enabled; engine workers and external services remain stopped.")
            return
        await _start_engines(app, engines)

    async def post_shutdown(app: Application) -> None:
        if not dry_run:
            await _stop_engines(app, engines)

    async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await unified_start(
            update, context, int(admin_id),
            admin_commands_only=admin_commands_only,
        )

    async def gold_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_admin(update, int(admin_id)):
            return
        context.user_data["active_engine"] = "gold"
        await engines.gold.start(update, context)

    async def forex_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not _is_admin(update, int(admin_id)):
            return
        context.user_data["active_engine"] = "forex"
        await engines.forex.start(update, context)

    async def stats_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await _route_stats(update, context, engines, int(admin_id))

    async def health_status_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await health_handler(update, context, engines, int(admin_id))

    async def gold_stats_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await _route_stats(update, context, engines, int(admin_id), "gold")

    async def forex_stats_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await _route_stats(update, context, engines, int(admin_id), "forex")

    async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await route_callback(
            update, context, engines, int(admin_id),
            admin_commands_only=admin_commands_only,
        )

    async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await route_message(
            update, context, engines, int(admin_id),
            admin_commands_only=admin_commands_only,
        )

    async def admin_only_reject_command(
        update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if update.message is None:
            return
        if not _is_admin(update, int(admin_id)):
            await update.message.reply_text("⛔ غير مصرح.")
            return
        await update.message.reply_text(
            "وضع الإدارة فقط مفعّل. الأوامر المتاحة: /start /health /stats"
        )

    app = (
        Application.builder()
        .token(token)
        .connect_timeout(30)
        .read_timeout(30)
        .write_timeout(30)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.add_handler(CommandHandler("start", start_handler))
    app.add_handler(CommandHandler("stats", stats_handler))
    app.add_handler(CommandHandler("health", health_status_handler))
    if admin_commands_only:
        # Reject every other command without exposing engine commands or routers.
        app.add_handler(MessageHandler(filters.COMMAND, admin_only_reject_command))
    else:
        app.add_handler(CommandHandler("gold", gold_handler))
        app.add_handler(CommandHandler("forex", forex_handler))
        app.add_handler(CommandHandler("goldstats", gold_stats_handler))
        app.add_handler(CommandHandler("forexstats", forex_stats_handler))
        app.add_handler(CallbackQueryHandler(callback_handler))
        app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, message_handler))
    return app


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [ZAQORA] %(levelname)s %(name)s: %(message)s",
    )
    environment = load_root_environment()
    app = build_application(environ=environment)
    if parse_bool(environment.get("UNIFIED_DRY_RUN"), name="UNIFIED_DRY_RUN"):
        print("UNIFIED_DRY_RUN enabled: application configuration validated; polling and external services were not started.")
        return
    admin_commands_only = parse_bool(
        environment.get("ADMIN_COMMANDS_ONLY"),
        name="ADMIN_COMMANDS_ONLY",
        default=False,
    )
    if admin_commands_only:
        SafetyGate.require_admin_polling(
            admin_commands_only=True, environ=environment
        )
    else:
        SafetyGate.require_polling(environ=environment)
    print("Zaqora Trading unified Telegram application is ready.")
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
