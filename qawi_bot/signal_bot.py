from unified_bot.config import current_engine_environment, engine_env_get, parse_bool
from qawi_bot.signal_tracker import DB_PATH, fetch_stats_snapshot, record_signal, start_tracker, shutdown_tracker
from unified_bot.safety import SafetyGate
from unified_bot.provider import request_json
from unified_bot.market_data import normalize_candles, CandleNormalizationError
from unified_bot.lifecycle import cancel_and_wait
from unified_bot.persistence import SignalPersistenceError
from unified_bot.atomic_json import atomic_write_json
from unified_bot.health import build_health_snapshot, format_health_report
from unified_bot.telegram_outbox import persist_signal_and_dispatch, telegram_message, run_outbox_worker
from qawi_bot.otc_storage import load_otc_data, save_otc_data
from qawi_bot.risk_engine import check_candle_freshness, evaluate_daily_risk, format_daily_risk_report, validate_risk_config
from qawi_bot.ai_validator import analyze_market_with_gemini
from qawi_bot.market_intelligence import build_market_snapshot
from qawi_bot import news_radar as forex_news_radar
import asyncio
import sys, os, logging
from qawi_bot.forex_ultra_engine import ForexUltraEngine
from qawi_bot import forex_news as fn
import json
import os
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

_BG_TASKS = set()
_OUTBOX_TASK = None

def bg(fn, *args):
    # تشغيل دالة ثقيلة بالخلفية دون تأخير إرسال الإشارة، مع الاحتفاظ بمرجع المهمة
    import asyncio as _aio, logging as _lg
    t = _aio.create_task(_aio.to_thread(fn, *args))
    _BG_TASKS.add(t)
    def _done(x):
        _BG_TASKS.discard(x)
        if not x.cancelled() and x.exception():
            _lg.error("background task failed (%s)", type(x.exception()).__name__)
    t.add_done_callback(_done)

PROJECT_DIR = Path(__file__).resolve().parent

_ENGINE_ENV = current_engine_environment("forex")
RUNTIME_DIR = Path(
    engine_env_get("QAWI_RUNTIME_DATA_DIR", "", _ENGINE_ENV).strip() or str(PROJECT_DIR)
).expanduser().resolve()
TOKEN = engine_env_get("QAWI_BOT_TOKEN", "", _ENGINE_ENV).strip()
TD_KEY = engine_env_get("TD_API_KEY", "", _ENGINE_ENV)
STICKERS_FILE = RUNTIME_DIR / "stickers.json"


def _ensure_runtime_directory() -> None:
    RUNTIME_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and RUNTIME_DIR != PROJECT_DIR:
        os.chmod(RUNTIME_DIR, 0o700)


PAIRS = [
    "USD/JPY", "EUR/USD",
    "CAD/JPY", "AUD/JPY",
    "AUD/USD", "AUD/CAD",
    "GBP/USD", "GBP/AUD",
    "GBP/CAD", "GBP/CHF",
    "GBP/JPY", "USD/CAD",
    "USD/CHF", "EUR/GBP",
    "CHF/JPY", "EUR/AUD",
    "EUR/CAD", "EUR/CHF",
]
DEFAULT_PAIR = "EUR/USD"
SUPPORTED_PAIRS = PAIRS
TIMEFRAMES = ["1min", "5min", "15min", "30min", "1H", "4H"]
ADMIN_ID = int(engine_env_get("ADMIN_ID", "", _ENGINE_ENV)) if engine_env_get("ADMIN_ID", "", _ENGINE_ENV).strip().isdigit() else None
ADMIN_COMMANDS_ONLY = parse_bool(
    engine_env_get("ADMIN_COMMANDS_ONLY", "0", _ENGINE_ENV),
    name="ADMIN_COMMANDS_ONLY",
    default=False,
)

def is_admin(update: Update) -> bool:
    return bool(ADMIN_ID and update.effective_user and update.effective_user.id == ADMIN_ID)

def load_stickers() -> dict:
    if STICKERS_FILE.exists():
        try:
            data = json.loads(STICKERS_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {"CALL": "", "PUT": "", "WAIT": ""}
        except (OSError, json.JSONDecodeError):
            logging.exception("Could not read stickers.json; using empty defaults")
    return {"CALL": "", "PUT": "", "WAIT": ""}

def _atomic_write_json(path: Path, data) -> None:
    """Write private JSON atomically with per-destination writer serialization."""
    _ensure_runtime_directory()
    atomic_write_json(path, data)

def save_stickers(data: dict) -> None:
    _atomic_write_json(STICKERS_FILE, data)

stickers = load_stickers()

def ema(values: list[float], period: int) -> float:
    k = 2 / (period + 1)
    result = values[0]
    for price in values[1:]:
        result = price * k + result * (1 - k)
    return result

def rsi(values: list[float], period: int = 14) -> float:
    gains = [max(values[i] - values[i - 1], 0.0) for i in range(1, len(values))]
    losses = [max(values[i - 1] - values[i], 0.0) for i in range(1, len(values))]
    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period
    if avg_loss == 0:
        return 100.0
    return 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))

import time

_CACHE: dict[tuple[str, str], tuple[float, str, str]] = {}
CACHE_SECONDS = 5


def _apply_forex_risk(direction: str, report: str, symbol: str) -> tuple[str, str]:
    if direction not in ("CALL", "PUT"):
        return direction, report
    config_valid, config_reason = validate_risk_config(tuple(PAIRS))
    if not config_valid:
        return "WAIT", report + "\n\n⛔ RISK_CONFIG_INVALID: " + config_reason
    risk = evaluate_daily_risk(DB_PATH, ("Zaqora FX", "Marshal.Bot", "Marshal.Bot_OCR"), required_symbols=(symbol,))
    if not risk["allowed"]:
        return "WAIT", report + "\n\n⛔ Zaqora FX — حظر المخاطر: " + risk["reason"]
    risk_report = format_daily_risk_report(risk, "Zaqora FX")
    if "Zaqora FX — ملخص المخاطر اليومي" not in report:
        report += risk_report
    return direction, report

def _run_forex_market_ai(pair, timeframe, direction, note, context):
    """Shadow-only market analysis using existing candles and fresh in-memory caches."""
    if ADMIN_COMMANDS_ONLY:
        return None
    if direction not in ("CALL", "PUT") or not isinstance(context, dict):
        return None
    if _ENGINE_ENV.get("ZAQORA_UNIFIED_MODE") == "1":
        shadow_enabled = engine_env_get("QAWI_AI_SHADOW_ENABLED", "0", _ENGINE_ENV)
    else:
        shadow_enabled = (
            engine_env_get("QAWI_AI_SHADOW_ENABLED", "", _ENGINE_ENV)
            or engine_env_get("AI_SHADOW_ENABLED", "0", _ENGINE_ENV)
        )
    gemini_enabled = shadow_enabled.strip() == "1"

    try:
        now = time.time()
        headlines = []
        radar = getattr(forex_news_radar, "_CACHE", {})
        if isinstance(radar, dict):
            age = now - float(radar.get("ts", 0) or 0)
            cached = radar.get("headlines", [])
            if 0 <= age < 180 and isinstance(cached, list):
                headlines = [item for item in cached[:8] if isinstance(item, dict)]

        events = []
        calendar = getattr(fn, "_MEM", {})
        if isinstance(calendar, dict):
            age = now - float(calendar.get("ts", 0) or 0)
            cached = calendar.get("events")
            calendar_ttl = max(
                0.0, float(getattr(fn, "CACHE_TTL", 1800)) - 60.0
            )
            if 0 <= age < calendar_ttl and isinstance(cached, list):
                events = [item for item in cached[:30] if isinstance(item, dict)]

        analysis_tf = context.get("timeframe", timeframe)
        snapshot = build_market_snapshot(
            symbol=pair,
            timeframe=analysis_tf,
            signal=direction,
            technical_report=note,
            ltf_candles=context.get("ltf", []),
            htf_candles=context.get("htf", []),
            htf_timeframe=context.get("htf_timeframe", "4h"),
            headlines=headlines,
            calendar_events=events,
        )
        if not isinstance(snapshot, dict):
            return None
        analysis = (
            analyze_market_with_gemini(pair, analysis_tf, direction, snapshot)
            if gemini_enabled else None
        )
        result = dict(analysis) if isinstance(analysis, dict) else {}
        result["trading_methodologies"] = snapshot.get("trading_methodologies", {})
        result["news_headlines"] = snapshot.get("news_headlines", [])
        result["economic_events"] = snapshot.get("economic_events", [])
        return result if any(result.values()) else None
    except Exception as exc:
        logging.warning(
            "Forex shadow market analysis unavailable (%s)",
            type(exc).__name__,
        )
        return None


def _append_forex_ai_report(note, analysis):
    if not isinstance(analysis, dict):
        return note
    lines = []
    if "market_regime" in analysis:
        lines.extend([
            "🧠 تحليل Gemini — وضع المراقبة فقط",
            f"نظام السوق: {analysis.get('market_regime', 'unclear')}",
            f"الانحياز التحليلي: {analysis.get('directional_bias', 'neutral')}",
            f"تقييم الإشارة الحالية: {analysis.get('signal_assessment', 'uncertain')}",
            f"الثقة التحليلية: {analysis.get('confidence', 0)}% (ليست احتمال ربح)",
            f"مخاطر الأحداث: {analysis.get('event_risk', 'unknown')}",
        ])
        drivers = analysis.get("key_drivers", [])
        if isinstance(drivers, list) and drivers:
            lines.append("العوامل المؤثرة:")
            lines.extend(f"• {str(item)[:160]}" for item in drivers[:5])
        for label, key in (
            ("السيناريو الصاعد", "bullish_scenario"),
            ("السيناريو الهابط", "bearish_scenario"),
            ("شرط إبطال التحليل", "invalidation_condition"),
            ("الخلاصة", "summary"),
        ):
            value = analysis.get(key)
            if isinstance(value, str) and value.strip():
                lines.append(f"{label}: {value.strip()}")
    methodology = analysis.get("trading_methodologies", {})
    methods = methodology.get("methods", {}) if isinstance(methodology, dict) else {}
    labels = {
        "price_action": "حركة السعر", "ict_smc": "ICT / SMC",
        "wyckoff": "وايكوف", "trend_momentum": "الاتجاه والزخم",
        "volume_profile": "ملف الحجم",
    }
    if isinstance(methods, dict) and methods:
        lines.extend(["", "📚 المدارس التحليلية الخمس — قراءة وصفية"])
        for key, label in labels.items():
            value = methods.get(key)
            if isinstance(value, str) and value:
                lines.append(f"• {label}: {value}")
        disclaimer = methodology.get("disclaimer")
        if isinstance(disclaimer, str) and disclaimer:
            lines.append(f"تنبيه: {disclaimer}")
    headlines = analysis.get("news_headlines", [])
    if isinstance(headlines, list) and headlines:
        lines.extend(["", "📰 الأخبار الحديثة (عناوين فقط)"])
        for item in headlines[:3]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "")[:180]
            source = str(item.get("source") or "مصدر غير محدد")[:80]
            age = item.get("age_seconds")
            age_text = f" — قبل {max(0, int(age)) // 60} دقيقة" if isinstance(age, (int, float)) else ""
            topic = str(item.get("topic") or "markets")[:24]
            published = str(item.get("published_at_baghdad") or "")[:25]
            time_text = f" — بغداد {published}" if published else ""
            lines.append(f"• {title} [{source} | {topic}]{age_text}{time_text}")
    events = analysis.get("economic_events", [])
    if isinstance(events, list) and events:
        lines.extend(["", "🗓️ التقويم الاقتصادي — توقيت بغداد"])
        for item in events[:3]:
            if isinstance(item, dict):
                lines.append(
                    f"• {item.get('currency', '')} | {item.get('impact', '')} | "
                    f"{item.get('title', '')[:100]} | {item.get('timestamp_baghdad', '')}"
                )
    return note if not lines else note + "\n" + "\n".join(lines)




def adx(closed: list[dict], period: int = 14) -> float:
    if len(closed) < period + 2:
        return 0.0
    trs, plus_dm, minus_dm = [], [], []
    for i in range(1, len(closed)):
        h = float(closed[i]["high"])
        l = float(closed[i]["low"])
        pc = float(closed[i - 1]["close"])
        ph = float(closed[i - 1]["high"])
        pl = float(closed[i - 1]["low"])
        tr = max(h - l, abs(h - pc), abs(l - pc))
        up = h - ph
        dn = pl - l
        trs.append(tr)
        plus_dm.append(up if up > dn and up > 0 else 0.0)
        minus_dm.append(dn if dn > up and dn > 0 else 0.0)
    atr = sum(trs[:period])
    p_sm = sum(plus_dm[:period])
    m_sm = sum(minus_dm[:period])
    dxs = []
    for i in range(period, len(trs)):
        atr = atr - (atr / period) + trs[i]
        p_sm = p_sm - (p_sm / period) + plus_dm[i]
        m_sm = m_sm - (m_sm / period) + minus_dm[i]
        p_di = 100.0 * (p_sm / max(atr, 1e-9))
        m_di = 100.0 * (m_sm / max(atr, 1e-9))
        denom = p_di + m_di
        dxs.append(100.0 * abs(p_di - m_di) / denom if denom > 0 else 0.0)
    return sum(dxs[-period:]) / max(len(dxs[-period:]), 1)

def detect_last_fvg(closed: list[dict]) -> str:
    for i in range(len(closed) - 1, 1, -1):
        c1_high = float(closed[i - 2]["high"])
        c1_low = float(closed[i - 2]["low"])
        c3_high = float(closed[i]["high"])
        c3_low = float(closed[i]["low"])
        if c3_low > c1_high:
            return "FVG صاعد"
        if c3_high < c1_low:
            return "FVG هابط"
    return "بدون FVG قريب"

from qawi_bot.pro_analyzer import MegaMarketAnalyzer

_H4_CACHE: dict[str, tuple[float, list[dict]]] = {}

def _fetch_h4_candles(pair: str, now: float) -> list[dict]:
    if ADMIN_COMMANDS_ONLY:
        return []
    if pair in _H4_CACHE and (now - _H4_CACHE[pair][0]) < 1800:
        return _H4_CACHE[pair][1]
    params = urllib.parse.urlencode({
        "symbol": pair,
        "interval": "4h",
        "outputsize": 60,
        "apikey": TD_KEY,
        "timezone": "Asia/Baghdad",
    })
    url = f"https://api.twelvedata.com/time_series?{params}"
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = request_json("twelve_data", request, timeout=8)
    if "values" not in data or len(data["values"]) < 20:
        return []
    try:
        candles = normalize_candles(data["values"], "4h")
    except CandleNormalizationError as exc:
        logging.warning("Forex H4 candle payload rejected (%s)", type(exc).__name__)
        return []
    _H4_CACHE[pair] = (now, candles)
    return candles

def get_signal(pair: str, timeframe: str, context_out=None) -> tuple[str, str]:
    if ADMIN_COMMANDS_ONLY:
        return "WAIT", "وضع الإدارة فقط مفعّل؛ تحليل السوق والإشارات محظوران."
    tf_map = {
        "1": "1min", "1M": "1min", "1MIN": "1min",
        "1MIN": "1min", "5": "5min", "5M": "5min", "5MIN": "5min",
        "15": "15min", "15M": "15min", "15MIN": "15min",
        "30": "30min", "30M": "30min", "30MIN": "30min",
        "60": "1h", "1H": "1h", "1HR": "1h",
        "240": "4h", "4H": "4h", "4HR": "4h",
    }
    tf_key = str(timeframe).strip().upper()
    api_interval = tf_map.get(tf_key)
    if api_interval is None:
        return "WAIT", f"فريم غير مدعوم: {timeframe}"
    cache_key = (pair, timeframe)
    # Scalping is restricted to the two short execution frames. H4 confirmation
    # remains mandatory below for every Forex signal, including scalping.
    is_scalp = api_interval in {"1min", "5min"}
    ttl = 10 if is_scalp else CACHE_SECONDS
    now = time.monotonic()
    if cache_key in _CACHE and (now - _CACHE[cache_key][0]) < ttl:
        _, cached_direction, cached_note = _CACHE[cache_key]
        if cached_direction not in ("CALL", "PUT"):
            return cached_direction, cached_note
        # Re-fetch directional cache entries before they can pass a risk gate.

    params = urllib.parse.urlencode({
        "symbol": pair,
        "interval": api_interval,
        "outputsize": 70,
        "apikey": TD_KEY,
        "timezone": "Asia/Baghdad",
    })
    url = f"https://api.twelvedata.com/time_series?{params}"
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = request_json("twelve_data", request, timeout=8)

    if "values" not in data or len(data["values"]) < 62:
        return "WAIT", data.get("message", "تعذر جلب شموع كافية حالياً.")

    try:
        candles_ltf = normalize_candles(data["values"], api_interval)
    except CandleNormalizationError as exc:
        return "WAIT", "⛔ Zaqora FX: بيانات الشموع غير صالحة (" + type(exc).__name__ + ")."
    fresh, freshness_reason = check_candle_freshness(candles_ltf, api_interval)
    if not fresh:
        return "WAIT", "⛔ Zaqora FX: " + freshness_reason
    last_closed = candles_ltf[-2]

    # H4 is a hard prerequisite for both standard Forex and scalping signals.
    candles_h4 = _fetch_h4_candles(pair, now)
    if not candles_h4:
        return "WAIT", "بيانات H4 غير متاحة؛ تعذر تأكيد إشارة التداول."
    if not isinstance(candles_h4, list) or len(candles_h4) < 20:
        return "WAIT", "بيانات H4 غير كافية (يلزم 20 شمعة على الأقل)؛ تم إيقاف الإشارة."
    fresh, freshness_reason = check_candle_freshness(candles_h4, "4h")
    if not fresh:
        return "WAIT", "⛔ Zaqora FX: " + freshness_reason
    if fn.is_pair_in_news_danger(pair, 20):
        return "WAIT", "⚠️ حظر تداول تلقائي بسبب خبر اقتصادي قوي على الزوج"

    if is_scalp:
        analyzer = MegaMarketAnalyzer(candles_ltf=candles_ltf, candles_h4=candles_h4)
        h4_bias, h4_reason = analyzer.analyze_h4_trend()
        ultra = analyzer.generate_scalping_signal()
        scalp_direction = ultra.get("signal", "WAIT")
        h4_aligned = (
            (scalp_direction == "CALL" and h4_bias.startswith("BULLISH"))
            or (scalp_direction == "PUT" and h4_bias.startswith("BEARISH"))
        )
        if scalp_direction in ("CALL", "PUT") and not h4_aligned:
            ultra = {
                "signal": "WAIT",
                "confidence": 0,
                "reasons": [
                    "⛔ تم إلغاء السكالبينغ: اتجاه H4 غير مؤكد أو معاكس.",
                    h4_reason,
                ],
            }
        elif scalp_direction in ("CALL", "PUT"):
            ultra.setdefault("reasons", []).append(f"تأكيد H4: {h4_reason}")
    else:
        ultra = ForexUltraEngine(candles_ltf, candles_h4).evaluate_forex()

    direction = ultra.get("signal", "WAIT")
    confidence = ultra.get("confidence", 0)
    reasons_list = ultra.get("reasons") or ultra.get("notes") or []
    reasons_text = "\n".join(reasons_list[:4])

    note = (
        f"آخر شمعة مغلقة: {last_closed['datetime']}\n"
        f"Close: {float(last_closed['close']):.5f} | قوة الإشارة: {confidence}%\n"
        f"{reasons_text}"
    )

    _CACHE[cache_key] = (now, direction, note)
    if context_out is not None and direction in ("CALL", "PUT"):
        context_out.update({
            "timeframe": api_interval,
            "ltf": candles_ltf,
            "htf": candles_h4,
            "htf_timeframe": "4h",
        })
    return direction, note

PAIR_LABELS = {
    "XAU/USD": "🟡 🥇 XAUUSD",
    "XAG/USD": "⚪ 🥈 XAGUSD",
    "WTI/USD": "🛢️ WTIUSD",
    "BTC/USD": "🟠 ₿ Bitcoin",
    "EUR/USD": "🇪🇺🇺🇸 EURUSD",
    "USD/JPY": "🇺🇸🇯🇵 USDJPY",
    "GBP/USD": "🇬🇧🇺🇸 GBPUSD",
    "AUD/USD": "🇦🇺🇺🇸 AUDUSD",
    "USD/CAD": "🇺🇸🇨🇦 USDCAD",
    "USD/CHF": "🇺🇸🇨🇭 USDCHF",
    "NZD/USD": "🇳🇿🇺🇸 NZDUSD",
    "EUR/JPY": "🇪🇺🇯🇵 EURJPY",
    "GBP/JPY": "🇬🇧🇯🇵 GBPJPY",
    "AUD/JPY": "🇦🇺🇯🇵 AUDJPY",
    "NZD/JPY": "🇳🇿🇯🇵 NZDJPY",
    "CAD/JPY": "🇨🇦🇯🇵 CADJPY",
    "CHF/JPY": "🇨🇭🇯🇵 CHFJPY",
    "EUR/GBP": "🇪🇺🇬🇧 EURGBP",
    "EUR/AUD": "🇪🇺🇦🇺 EURAUD",
    "EUR/NZD": "🇪🇺🇳🇿 EURNZD",
    "EUR/CAD": "🇪🇺🇨🇦 EURCAD",
    "EUR/CHF": "🇪🇺🇨🇭 EURCHF",
    "GBP/AUD": "🇬🇧🇦🇺 GBPAUD",
    "GBP/NZD": "🇬🇧🇳🇿 GBPNZD",
    "GBP/CAD": "🇬🇧🇨🇦 GBPCAD",
    "GBP/CHF": "🇬🇧🇨🇭 GBPCHF",
    "AUD/NZD": "🇦🇺🇳🇿 AUDNZD",
    "AUD/CAD": "🇦🇺🇨🇦 AUDCAD",
    "AUD/CHF": "🇦🇺🇨🇭 AUDCHF",
    "NZD/CAD": "🇳🇿🇨🇦 NZDCAD",
    "NZD/CHF": "🇳🇿🇨🇭 NZDCHF",
    "CAD/CHF": "🇨🇦🇨🇭 CADCHF",
}

def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"💱 العملات ({len(SUPPORTED_PAIRS)} زوج فوركس)", callback_data="menu:forex")],
            ])

def pairs_keyboard() -> InlineKeyboardMarkup:
    ordered_pairs = SUPPORTED_PAIRS
    rows = [
        [
            InlineKeyboardButton(PAIR_LABELS[pr], callback_data=f"pair:{pr}")
            for pr in ordered_pairs[i : i + 3]
        ]
        for i in range(0, len(ordered_pairs), 3)
    ]
    rows.append([InlineKeyboardButton("⬅️ القائمة الرئيسية", callback_data="menu:pairs")])
    return InlineKeyboardMarkup(rows)

def commodities_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🟡 🥇 XAUUSD", callback_data="pair:XAU/USD"),
            InlineKeyboardButton("🟠 ₿ Bitcoin", callback_data="pair:BTC/USD"),
        ],
        [InlineKeyboardButton("⬅️ القائمة الرئيسية", callback_data="menu:pairs")],
    ])

def timeframe_keyboard(pair: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(f"{tf} 🟢 {pair}", callback_data=f"sig:{tf}")]
        for tf in TIMEFRAMES
    ]
    rows.append([
        InlineKeyboardButton("⬅️ Back", callback_data="menu:back"),
        InlineKeyboardButton("🔝 Main Menu", callback_data="menu:pairs"),
    ])
    return InlineKeyboardMarkup(rows)

def pairs_reply_keyboard() -> ReplyKeyboardMarkup:
    all_pairs = SUPPORTED_PAIRS
    short_pairs = [x.replace("/", "") for x in all_pairs]
    rows = [short_pairs[i:i+4] for i in range(0, len(short_pairs), 4)]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True)

_CURR_FLAGS = {"EUR":"🇪🇺","USD":"🇺🇸","GBP":"🇬🇧","JPY":"🇯🇵","AUD":"🇦🇺","CAD":"🇨🇦","CHF":"🇨🇭","NZD":"🇳🇿"}
def _pair_with_flags(pair: str) -> str:
    parts = pair.split("/")
    if len(parts) == 2:
        f1 = _CURR_FLAGS.get(parts[0].strip().upper(), "")
        f2 = _CURR_FLAGS.get(parts[1].strip().upper(), "")
        return f"{f1}{f2} {pair}".strip()
    return pair

def timeframes_reply_keyboard(pair: str = DEFAULT_PAIR) -> ReplyKeyboardMarkup:
    rows = [
        ["1m", "5m", "15m", "30m"],
        ["1h", "4h"],
        [_pair_with_flags(pair)],
    ]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        if update.message:
            await update.message.reply_text("⛔ عذراً، هذا البوت خاص. الوصول محصور بالمسؤول المعتمد.")
        return
    message = update.message
    if not message:
        return
    if ADMIN_COMMANDS_ONLY:
        await message.reply_text(
            "🛡️ Zaqora FX — وضع الإدارة فقط\n"
            "الأوامر المتاحة: /start و /health و /stats\n"
            "التحليل والإشارات والصور وطلبات السوق وGemini متوقفة."
        )
        return
    pair = context.user_data.setdefault("pair", DEFAULT_PAIR)
    await update.message.reply_text(
        f"🤖 Zaqora FX جاهز!\n📊 الزوج الحالي: {_pair_with_flags(pair)}\nاختر الفريم من الأزرار بالأسفل:",
        reply_markup=timeframes_reply_keyboard(pair),
    )

async def save_sticker(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        return
    if ADMIN_COMMANDS_ONLY:
        return
    if not update.message or not update.message.sticker:
        return
    fid = update.message.sticker.file_id
    if not stickers.get("CALL"):
        stickers["CALL"] = fid
        message = "تم حفظ ملصق CALL. أرسل ملصق PUT الآن."
    elif not stickers.get("PUT"):
        stickers["PUT"] = fid
        message = "تم حفظ ملصق PUT. أرسل ملصق WAIT الآن."
    elif not stickers.get("WAIT"):
        stickers["WAIT"] = fid
        message = "تم حفظ ملصق WAIT. اكتمل إعداد الملصقات الثلاثة."
    else:
        message = "الملصقات الثلاثة (CALL / PUT / WAIT) محفوظة مسبقاً. عدّل stickers.json إذا أردت استبدالها."
    save_stickers(stickers)
    pair = context.user_data.get("pair", DEFAULT_PAIR)
    await update.message.reply_text(message, reply_markup=timeframes_reply_keyboard(pair))

async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        return
    query = update.callback_query
    if ADMIN_COMMANDS_ONLY:
        if query:
            await query.answer("🛡️ وضع الإدارة فقط: أزرار التحليل والإشارات محظورة.")
        return
    SafetyGate.require_telegram_send()
    query = update.callback_query
    await query.answer()

    if query.data == "menu:commodities":
        context.user_data["section"] = "commodities"
        await query.message.edit_text("اختر السلعة أو العملة الرقمية:", reply_markup=commodities_keyboard())
        return

    if query.data == "menu:forex":
        context.user_data["section"] = "forex"
        await query.message.edit_text("اختر زوج العملات:", reply_markup=pairs_keyboard())
        return

    if query.data == "menu:back":
        sec = context.user_data.get("section", "main")
        if sec == "commodities":
            await query.message.edit_text("اختر السلعة أو العملة الرقمية:", reply_markup=commodities_keyboard())
        elif sec == "forex":
            await query.message.edit_text("اختر زوج العملات:", reply_markup=pairs_keyboard())
        else:
            await query.message.edit_text("اختر القسم:", reply_markup=pairs_reply_keyboard())
        return

    if query.data == "menu:pairs":
        await query.message.reply_text("اختر زوج العملات:", reply_markup=pairs_reply_keyboard())
        return

    if query.data.startswith("pair:"):
        selected = query.data.split(":", 1)[1]
        context.user_data["pair"] = selected
        await query.message.reply_text(
            f"الزوج النشط: {selected}\nاضغط على الفريم لتحليل آخر شمعة مغلقة:",
            reply_markup=timeframe_keyboard(selected),
        )
        return

    pair = context.user_data.get("pair", DEFAULT_PAIR)
    timeframe = query.data.split(":", 1)[1]
    try:
        ai_context = {}
        direction, note = await asyncio.to_thread(
            get_signal, pair, timeframe, ai_context
        )
        direction, note = await asyncio.to_thread(
            _apply_forex_risk, direction, note, pair
        )
        if direction in ("CALL", "PUT"):
            analysis = await asyncio.to_thread(
                _run_forex_market_ai, pair, timeframe, direction, note, ai_context
            )
            note = _append_forex_ai_report(note, analysis)
            direction, note = await asyncio.to_thread(
                _apply_forex_risk, direction, note, pair
            )
    except Exception as exc:
        # Never log exception text or traceback: provider URLs may contain API credentials.
        logging.error("Signal analysis/persistence failed (%s)", type(exc).__name__)
        await query.message.reply_text("تعذر تأكيد بيانات السوق أو حفظ الإشارة؛ لم يتم إرسالها.")
        return

    def forex_outbox_messages(chat_id: int):
        messages = [telegram_message(chat_id, text=f"{timeframe} 🟢 {pair}")]
        sticker_id = stickers.get(direction, "")
        if direction in ("CALL", "PUT", "WAIT") and sticker_id:
            if sticker_id.startswith("CAAC"):
                messages.append(telegram_message(chat_id, sticker=sticker_id))
            else:
                messages.append(telegram_message(chat_id, photo=sticker_id))
        messages.extend([
            telegram_message(chat_id, text=f"{direction} — {pair} ({timeframe})\n{note}"),
            telegram_message(chat_id, text="اختر المدة التالية:", reply_markup=timeframe_keyboard(pair)),
        ])
        return messages

    if direction in ("CALL", "PUT"):
        try:
            await persist_signal_and_dispatch(
                record_signal, str(DB_PATH), context.bot,
                delivery_key=f"chat:{query.message.chat_id}",
                messages=forex_outbox_messages(query.message.chat_id),
                record_args=("Zaqora FX", pair, timeframe, direction, note, int(time.time())),
            )
        except SignalPersistenceError:
            logging.error("Forex signal persistence was not confirmed; delivery blocked.")
            await query.message.reply_text("تعذر حفظ الإشارة بأمان؛ لم يتم إرسالها.")
        return
    await query.message.reply_text(f"{timeframe} 🟢 {pair}")
    sticker_id = stickers.get(direction, "")
    if direction in ("CALL", "PUT", "WAIT") and sticker_id:
        try:
            await (query.message.reply_sticker(sticker=sticker_id) if sticker_id.startswith("CAAC") else query.message.reply_photo(photo=sticker_id))
        except Exception as exc:
            logging.warning("Signal media send failed (%s)", type(exc).__name__)
    await query.message.reply_text(f"{direction} — {pair} ({timeframe})\n{note}")
    await query.message.reply_text("اختر المدة التالية:", reply_markup=timeframe_keyboard(pair))


import re
import subprocess
import tempfile

QUOTE_FIX = {
    "US": "USD", "USE": "USD", "USO": "USD",
    "JP": "JPY", "JPV": "JPY",
    "GB": "GBP", "AU": "AUD", "NZ": "NZD",
    "CA": "CAD", "CH": "CHF", "EU": "EUR", "MX": "MXN",
}
MAJOR_CODES = {"EUR", "USD", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "MXN"}

def pick_best_pair_from_image(img_path: str) -> tuple[str | None, int, list[tuple[str, int]]]:
    out = subprocess.run(
        ["tesseract", img_path, "stdout", "--psm", "6"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    lines = out.stdout.splitlines()
    found: list[tuple[str, int]] = []
    seen: set[str] = set()
    for i, line in enumerate(lines):
        upper = line.upper()
        if re.search(r"[O0][T7][C(\[]|\([O0]|\b(?:INR|ARS|NGN|BDT|PHP|PKR|BRL|TRY|IDR|COP|EGP|DZD)\b", upper):
            continue
        m = re.search(r"\b([A-Z]{3})\s*/\s*([A-Z0-9]{2,3})\b", upper)
        if not m:
            continue
        base = m.group(1)
        quote = QUOTE_FIX.get(m.group(2), m.group(2))
        if base not in MAJOR_CODES or quote not in MAJOR_CODES or base == quote:
            continue
        pair = f"{base}/{quote}"
        if pair in seen:
            continue
        seen.add(pair)
        window = line + " " + (lines[i + 1] if i + 1 < len(lines) else "")
        pcts = [int(x) for x in re.findall(r"(\d{2,3})\s*%", window) if 50 <= int(x) <= 100]
        payout = max(pcts) if pcts else 0
        found.append((pair, payout))
    if not found:
        return None, 0, []
    found.sort(key=lambda item: item[1], reverse=True)
    return found[0][0], found[0][1], found

async def scan_pairs_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        return
    if ADMIN_COMMANDS_ONLY:
        return
    SafetyGate.require_telegram_send()
    if not update.message or not update.message.photo:
        return
    photo = update.message.photo[-1]
    if not stickers.get("WAIT"):
        stickers["WAIT"] = photo.file_id
        save_stickers(stickers)
        await update.message.reply_text("تم حفظ صورة WAIT بشكل دائم في stickers.json.")
        return
    tg_file = await photo.get_file()
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        await tg_file.download_to_drive(tmp_path)
        best_pair, best_payout, all_real = pick_best_pair_from_image(tmp_path)
    except Exception as exc:
        await update.message.reply_text("تعذر تنزيل الصورة أو تحليلها. حاول بصورة أخرى.")
        return
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    if not best_pair:
        await update.message.reply_text(
            "لم أجد أزواجاً حقيقية (بدون OTC) واضحة في الصورة. أرسل لقطة شاشة واضحة لقائمة الأزواج."
        )
        return

    context.user_data["pair"] = best_pair
    summary = " | ".join(f"{pr} ({pc}%)" if pc else pr for pr, pc in all_real[:5])
    ai_context = {}
    direction, note = await asyncio.to_thread(
        get_signal, best_pair, "1min", ai_context
    )
    direction, note = await asyncio.to_thread(
        _apply_forex_risk, direction, note, best_pair
    )
    if direction in ("CALL", "PUT"):
        analysis = await asyncio.to_thread(
            _run_forex_market_ai, best_pair, "1min", direction, note, ai_context
        )
        note = _append_forex_ai_report(note, analysis)
        direction, note = await asyncio.to_thread(
            _apply_forex_risk, direction, note, best_pair
        )
    def best_pair_outbox_messages(chat_id: int):
        messages = [telegram_message(
            chat_id,
            text=(
                f"الأزواج الحقيقية المقروءة: {summary}\n"
                f"الاختيار الأعلى عائداً: {best_pair}"
                + (f" ({best_payout}%)" if best_payout else "")
                + f"\n\n1min 🟢 {best_pair}"
            ),
        )]
        sticker_id = stickers.get(direction, "")
        if direction in ("CALL", "PUT", "WAIT") and sticker_id:
            if sticker_id.startswith("CAAC"):
                messages.append(telegram_message(chat_id, sticker=sticker_id))
            else:
                messages.append(telegram_message(chat_id, photo=sticker_id))
        messages.extend([
            telegram_message(chat_id, text=f"الإشارة: {direction} — {best_pair} (1min)\n{note}"),
            telegram_message(chat_id, text="اختر المدة التالية أو أرسل لقطة جديدة:", reply_markup=timeframe_keyboard(best_pair)),
        ])
        return messages

    if direction in ("CALL", "PUT"):
        try:
            await persist_signal_and_dispatch(
                record_signal, str(DB_PATH), context.bot,
                delivery_key=f"chat:{update.effective_chat.id}",
                messages=best_pair_outbox_messages(update.effective_chat.id),
                record_args=("Zaqora FX", best_pair, "1min", direction, note, int(time.time())),
            )
        except SignalPersistenceError:
            logging.error("Forex signal persistence was not confirmed; delivery blocked.")
            await update.message.reply_text("تعذر حفظ الإشارة بأمان؛ لم يتم إرسالها.")
        return
    await update.message.reply_text(
        f"الأزواج الحقيقية المقروءة: {summary}\n"
        f"الاختيار الأعلى عائداً: {best_pair}"
        + (f" ({best_payout}%)" if best_payout else "")
        + f"\n\n1min 🟢 {best_pair}"
    )
    sticker_id = stickers.get(direction, "")
    if direction in ("CALL", "PUT", "WAIT") and sticker_id:
        try:
            await (update.message.reply_sticker(sticker=sticker_id) if sticker_id.startswith("CAAC") else update.message.reply_photo(photo=sticker_id))
        except Exception as exc:
            logging.warning("Signal media send failed (%s)", type(exc).__name__)
    await update.message.reply_text(f"الإشارة: {direction} — {best_pair} (1min)\n{note}")
    await update.message.reply_text("اختر المدة التالية أو أرسل لقطة جديدة:", reply_markup=timeframe_keyboard(best_pair))



OTC_FILE = RUNTIME_DIR / "otc_closes.json"

def load_otc() -> dict[str, list[float]]:
    return load_otc_data(OTC_FILE)

def save_otc(data: dict[str, list[float]]) -> None:
    _ensure_runtime_directory()
    save_otc_data(OTC_FILE, data)

OTC_MANUAL: dict[str, list[float]] = load_otc()

async def receive_otc_closes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        return
    if ADMIN_COMMANDS_ONLY:
        return
    SafetyGate.require_telegram_send()
    if not update.message or not update.message.text:
        return
    txt = update.message.text.strip()
    if "تغيير الزوج" in txt or txt.startswith("🔄") or any(txt.startswith(fl) for fl in _CURR_FLAGS.values()):
        await update.message.reply_text("💱 اختر زوج العملات:", reply_markup=pairs_reply_keyboard())
        return
    upper_txt = txt.upper().replace(" ", "").replace("⚡", "")
    all_valid_pairs = SUPPORTED_PAIRS
    pair_map = {x.replace("/", ""): x for x in all_valid_pairs}
    pair_map.update({x: x for x in all_valid_pairs})
    if upper_txt in pair_map:
        chosen = pair_map[upper_txt]
        context.user_data["pair"] = chosen
        context.user_data["otc_close_only_mode"] = False
        await update.message.reply_text(f"{_pair_with_flags(chosen)}", reply_markup=timeframes_reply_keyboard(chosen))
        return
    tf_aliases = {"1":"1min","1M":"1min","1MIN":"1min","5":"5min","5M":"5min","5MIN":"5min","15":"15min","15M":"15min","15MIN":"15min","30":"30min","30M":"30min","30MIN":"30min","60":"1H","1H":"1H","1HR":"1H","240":"4H","4H":"4H","4HR":"4H"}
    if upper_txt in tf_aliases:
        pair = context.user_data.get("pair", DEFAULT_PAIR)
        close_only_mode = context.user_data.get(
            "otc_close_only_mode", pair in OTC_MANUAL
        )
        if close_only_mode:
            await update.message.reply_text(
                "بيانات OTC المحفوظة تحتوي أسعار إغلاق فقط، ولا تكفي لإصدار إشارة موثوقة. "
                "لم يتم استخدام بيانات سوق خارجي. اختر الزوج مجدداً للعودة إلى تحليل السوق الحقيقي."
            )
            return
        tf = tf_aliases[upper_txt]
        ai_context = {}
        direction, note = await asyncio.to_thread(
            get_signal, pair, tf, ai_context
        )
        direction, note = await asyncio.to_thread(
            _apply_forex_risk, direction, note, pair
        )
        if direction in ("CALL", "PUT"):
            analysis = await asyncio.to_thread(
                _run_forex_market_ai, pair, tf, direction, note, ai_context
            )
            note = _append_forex_ai_report(note, analysis)
            direction, note = await asyncio.to_thread(
                _apply_forex_risk, direction, note, pair
            )
        def otc_outbox_messages(chat_id: int):
            messages = []
            sid = stickers.get(direction, "")
            if direction in ("CALL", "PUT", "WAIT") and sid:
                if sid.startswith("CAAC"):
                    messages.append(telegram_message(chat_id, sticker=sid))
                else:
                    messages.append(telegram_message(chat_id, photo=sid))
            messages.append(telegram_message(
                chat_id, text=f"{direction} — {pair} ({tf})\n{note}",
                reply_markup=timeframes_reply_keyboard(pair),
            ))
            return messages

        if direction in ("CALL", "PUT"):
            try:
                await persist_signal_and_dispatch(
                    record_signal, str(DB_PATH), context.bot,
                    delivery_key=f"chat:{update.effective_chat.id}",
                    messages=otc_outbox_messages(update.effective_chat.id),
                    record_args=("Zaqora FX", pair, tf, direction, note, int(time.time())),
                )
            except SignalPersistenceError:
                logging.error("Forex OTC signal persistence was not confirmed; delivery blocked.")
                await update.message.reply_text("تعذر حفظ الإشارة بأمان؛ لم يتم إرسالها.")
            return
        sid = stickers.get(direction, "")
        if direction in ("CALL", "PUT", "WAIT") and sid:
            try:
                await (update.message.reply_sticker(sticker=sid) if sid.startswith("CAAC") else update.message.reply_photo(photo=sid))
            except Exception as exc:
                logging.warning("Signal media send failed (%s)", type(exc).__name__)
        await update.message.reply_text(
            f"{direction} — {pair} ({tf})\n{note}",
            reply_markup=timeframes_reply_keyboard(pair),
        )
        return

    pair = context.user_data.get("pair", DEFAULT_PAIR)

    if txt.lower() in ("reset", "مسح"):
        OTC_MANUAL.pop(pair, None)
        save_otc(OTC_MANUAL)
        context.user_data["otc_close_only_mode"] = False
        await update.message.reply_text(f"تم مسح إغلاقات {pair}.")
        return

    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", txt)]
    if not nums:
        return

    current = OTC_MANUAL.get(pair, [])
    current = nums[-60:] if len(nums) >= 25 else (current + nums)[-60:]
    OTC_MANUAL[pair] = current
    save_otc(OTC_MANUAL)
    context.user_data["otc_close_only_mode"] = True

    if len(current) < 25:
        await update.message.reply_text(f"المحفوظ لـ {pair}: {len(current)}/25 إغلاق.")
        return

    # These are close-only OTC values, not OHLC candles. The production signal
    # engine requires real open/high/low/close data; do not silently fetch a
    # Twelve Data quote and present it as an analysis of the submitted OTC data.
    await update.message.reply_text(
        f"تم حفظ {len(current)} إغلاقاً يدوياً لـ {pair}.\n"
        "لكن لا يمكن إصدار إشارة OTC موثوقة من أسعار الإغلاق وحدها؛ "
        "محرك التحليل يحتاج بيانات الشموع الكاملة (Open/High/Low/Close). "
        "لم يتم إصدار إشارة أو استخدام مصدر أسعار بديل."
    )


async def health_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        if update.message:
            await update.message.reply_text("⛔ هذا الأمر متاح للمسؤول المعتمد فقط.")
        return
    message = update.message
    if not message:
        return
    risk_valid, risk_reason = validate_risk_config(tuple(PAIRS))
    worker_status = (
        "running" if _OUTBOX_TASK is not None and not _OUTBOX_TASK.done()
        else "stopped" if _OUTBOX_TASK is not None
        else "not_started"
    )
    snapshot = await asyncio.to_thread(
        build_health_snapshot,
        DB_PATH,
        mode="dry_run" if _unified_dry_run_enabled() else "live",
        worker_status=worker_status,
        risk_status="valid" if risk_valid else "invalid",
        risk_reason=risk_reason,
    )
    await message.reply_text(
        format_health_report("Zaqora FX", snapshot)
    )


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        if update.message:
            await update.message.reply_text("⛔ هذا الأمر متاح للمسؤول المعتمد فقط.")
        return
    message = update.message
    if not message:
        return
    grouped, last5 = fetch_stats_snapshot()

    summary = {}
    tot_w = tot_l = tot_tie = tot_p = tot_nd = 0
    for b, tf, res, cnt in grouped:
        key = f"{b} | {tf}"
        summary.setdefault(key, {"WIN": 0, "LOSS": 0, "TIE": 0, "PENDING": 0, "NO_DATA": 0})
        summary[key][res] = summary[key].get(res, 0) + cnt
        if res == "WIN": tot_w += cnt
        elif res == "LOSS": tot_l += cnt
        elif res == "TIE": tot_tie += cnt
        elif res == "PENDING": tot_p += cnt
        elif res == "NO_DATA": tot_nd += cnt

    # Win rate excludes ties; ties are displayed separately and are not losses.
    tot_decisive = tot_w + tot_l
    overall_wr = (tot_w / tot_decisive * 100.0) if tot_decisive > 0 else 0.0
    lines = [
        "📊 **إحصائيات الأداء التفصيلية (التعادل مستبعد من نسبة الفوز)**",
        "",
        f"✅ إجمالي الربح: **{tot_w}** | ❌ الخسارة: **{tot_l}** | ⚖️ التعادل: **{tot_tie}**",
        f"⏳ قيد التقييم: **{tot_p}** | ⚠️ بدون بيانات: **{tot_nd}**",
        f"🎯 نسبة الفوز: **{overall_wr:.1f}%** ({tot_w}/{tot_decisive} صفقة حاسمة)",
        "",
        "📂 الأداء حسب البوت والفريم (⚪ = أقل من 100 صفقة حاسمة):",
    ]
    if not summary:
        lines.append("• لا توجد صفقات مسجلة بعد.")
    for k, d in summary.items():
        decisive = d["WIN"] + d["LOSS"]
        wr = (d["WIN"] / decisive * 100.0) if decisive > 0 else 0.0
        flag = "🟢" if wr >= 55.6 and decisive >= 100 else ("🔴" if decisive >= 100 else "⚪")
        lines.append(f"{flag} **{k}**: {wr:.1f}% ({d['WIN']}W / {d['LOSS']}L / ⚖️{d['TIE']}T | ⏳{d['PENDING']})")

    lines.append("")
    lines.append("📌 **آخر 5 صفقات:**")
    for b, sym, tf, dr, ep, xp, r in last5:
        lines.append(f"• {sym} ({tf}) {dr}: {ep} -> {xp or '...'} [**{r}**]")

    daily_risk = evaluate_daily_risk(DB_PATH, ("Zaqora FX", "Marshal.Bot", "Marshal.Bot_OCR"))
    lines.append(format_daily_risk_report(daily_risk, "Zaqora FX"))
    await message.reply_text("\n".join(lines).replace("**", ""))


def _configure_standalone_safety() -> None:
    SafetyGate.configure_environment(_ENGINE_ENV)


def _unified_dry_run_enabled() -> bool:
    return SafetyGate.dry_run_enabled()


async def post_init(app) -> None:
    global _OUTBOX_TASK
    if ADMIN_COMMANDS_ONLY:
        logging.info("ADMIN_COMMANDS_ONLY enabled; Forex tracker, outbox, and AI remain disabled.")
        return
    if _unified_dry_run_enabled():
        logging.info("UNIFIED_DRY_RUN enabled; Forex tracker and outbox worker remain stopped.")
        return
    risk_valid, risk_reason = validate_risk_config(tuple(PAIRS))
    if not risk_valid:
        logging.error("RISK_CONFIG_INVALID: %s; directional Forex signals will be blocked until costs are configured.", risk_reason)
    start_tracker()
    if _OUTBOX_TASK is None or _OUTBOX_TASK.done():
        _OUTBOX_TASK = asyncio.create_task(
            run_outbox_worker(str(DB_PATH), app.bot),
            name="forex-telegram-outbox",
        )

async def post_shutdown(app) -> None:
    global _OUTBOX_TASK
    if ADMIN_COMMANDS_ONLY:
        _OUTBOX_TASK = None
        return
    outbox_task = _OUTBOX_TASK
    _OUTBOX_TASK = None
    try:
        await cancel_and_wait(
            (outbox_task, *_BG_TASKS),
            engine="Forex",
            timeout=15.0,
            cancel=(outbox_task,),
        )
    finally:
        shutdown_tracker()

async def admin_only_reject_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return
    if not is_admin(update):
        await message.reply_text("⛔ عذراً، الوصول محصور بالمسؤول المعتمد.")
    else:
        await message.reply_text(
            "🛡️ وضع الإدارة فقط مفعّل. الأوامر المتاحة: /start و /health و /stats."
        )


def register_handlers(app) -> None:
    """Register only the minimal command surface when admin-only mode is active."""
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("health", health_cmd))
    if ADMIN_COMMANDS_ONLY:
        app.add_handler(MessageHandler(filters.COMMAND, admin_only_reject_command))
        return
    app.add_handler(MessageHandler(filters.Sticker.ALL, save_sticker))
    app.add_handler(MessageHandler(filters.PHOTO, scan_pairs_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, receive_otc_closes))
    app.add_handler(CallbackQueryHandler(on_button))


def main() -> None:
    _configure_standalone_safety()
    if ADMIN_COMMANDS_ONLY:
        if not _unified_dry_run_enabled():
            raise SystemExit("ADMIN_COMMANDS_ONLY requires UNIFIED_DRY_RUN=1.")
    elif _unified_dry_run_enabled():
        print("UNIFIED_DRY_RUN enabled: Forex polling and workers were not started.")
        return
    if not TOKEN:
        raise SystemExit("QAWI_BOT_TOKEN is missing. Set the dedicated QAWI_BOT_TOKEN in qawi_bot/.env.")
    if not ADMIN_ID:
        raise SystemExit("ADMIN_ID is required; set your Telegram numeric user ID in .env.")
    if not TD_KEY and not ADMIN_COMMANDS_ONLY:
        raise SystemExit("TD_API_KEY is missing. Copy .env.example to .env and set it.")
    app = Application.builder().token(TOKEN).connect_timeout(30).read_timeout(30).write_timeout(30).post_init(post_init).post_shutdown(post_shutdown).build()
    register_handlers(app)
    print("Zaqora FX is running in restricted admin-only mode..." if ADMIN_COMMANDS_ONLY else "Zaqora FX is running...")
    if ADMIN_COMMANDS_ONLY:
        SafetyGate.require_admin_polling(admin_commands_only=True)
    else:
        SafetyGate.require_polling()
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
