from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "gold_bot" / "gold_bot.py").read_text(encoding="utf-8")


def test_polling_only_requires_dry_run_and_does_not_start_workers():
    main = SOURCE[SOURCE.index('if __name__ == "__main__":'):]
    assert 'if TELEGRAM_POLLING_ONLY and not _unified_dry_run_enabled()' in main
    assert 'if _unified_dry_run_enabled() and not TELEGRAM_POLLING_ONLY' in main
    assert 'if not TELEGRAM_POLLING_ONLY:\n        SafetyGate.require_polling()' in main
    post_init = SOURCE[SOURCE.index("async def post_init"):SOURCE.index("async def post_shutdown")]
    assert 'if _unified_dry_run_enabled()' in post_init
    assert 'start_tracker()' in post_init


def test_polling_only_timeframe_text_is_acknowledged_without_market_analysis():
    handler = SOURCE[SOURCE.index("async def save_custom_media"):SOURCE.index("async def ", SOURCE.index("async def save_custom_media") + 10)]
    guard = handler.index("if TELEGRAM_POLLING_ONLY:")
    analyze = handler.index("analyze_gold(")
    assert guard < analyze
    assert "لم يتم جلب بيانات السوق أو تحليلها" in handler


def test_polling_only_health_and_callback_return_before_live_paths():
    callback = SOURCE[SOURCE.index("async def on_button"):SOURCE.index("async def health_cmd")]
    health = SOURCE[SOURCE.index("async def health_cmd"):SOURCE.index("async def stats_cmd")]
    assert callback.index("if TELEGRAM_POLLING_ONLY:") < callback.index("SafetyGate.require_telegram_send()")
    assert "تم استلام ضغط الزر" in callback
    assert health.index("if TELEGRAM_POLLING_ONLY:") < health.index("validate_risk_config(")
    assert "التحليل والإشارات: محظورة" in health
