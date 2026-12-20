"""Evidence-only trading methodology notes for the AI market snapshot.

These are descriptive research lenses, not entry signals or strategy votes.
No school can alter CALL/PUT/WAIT, sizing, stops, targets, or risk gates.
"""
from __future__ import annotations

import math
from typing import Any


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _closed_rows(candles: Any) -> list[dict]:
    if not isinstance(candles, (list, tuple)):
        return []
    rows = []
    for item in candles:
        if not isinstance(item, dict):
            continue
        row = {key: _number(item.get(key)) for key in ("open", "high", "low", "close")}
        if any(value is None for value in row.values()):
            continue
        if row["high"] < max(row["open"], row["close"], row["low"]):
            continue
        if row["low"] > min(row["open"], row["close"], row["high"]):
            continue
        volume = _number(item.get("volume"))
        if volume is not None and volume >= 0:
            row["volume"] = volume
        rows.append(row)
    # Keep parity with the signal engines: the final provider candle may be open.
    return rows[:-1] if len(rows) >= 3 else rows


def _ema(values: list[float], period: int) -> float:
    alpha = 2.0 / (period + 1.0)
    result = values[0]
    for value in values[1:]:
        result = alpha * value + (1.0 - alpha) * result
    return result


def _price_action(rows: list[dict]) -> str:
    if len(rows) < 2:
        return "بيانات غير كافية لقراءة شموع السعر."
    prev, last = rows[-2], rows[-1]
    body = abs(last["close"] - last["open"])
    span = max(last["high"] - last["low"], 1e-12)
    upper = last["high"] - max(last["open"], last["close"])
    lower = min(last["open"], last["close"]) - last["low"]
    if last["close"] > prev["high"] and last["close"] > last["open"]:
        return "إغلاق صاعد تجاوز قمة الشمعة السابقة؛ يحتاج متابعة وثبات."
    if last["close"] < prev["low"] and last["close"] < last["open"]:
        return "إغلاق هابط كسر قاع الشمعة السابقة؛ يحتاج متابعة وثبات."
    if lower / span >= 0.45 and last["close"] >= last["open"]:
        return "رفض سعري من الأسفل؛ ليس تأكيد انعكاس منفرداً."
    if upper / span >= 0.45 and last["close"] <= last["open"]:
        return "رفض سعري من الأعلى؛ ليس تأكيد انعكاس منفرداً."
    if body / span <= 0.12:
        return "شمعة تردد/جسم صغير؛ الاتجاه غير محسوم."
    return "لا يوجد نموذج شموع قوي ضمن القواعد المحدودة."


def _structure(rows: list[dict]) -> str:
    if len(rows) < 6:
        return "بيانات غير كافية لتقييم بنية القمم والقيعان."
    closes = [row["close"] for row in rows[-12:]]
    first, last = closes[0], closes[-1]
    if last > first and sum(b > a for a, b in zip(closes, closes[1:])) >= 7:
        return "ميل صاعد في الإغلاقات؛ لا يثبت وحده تسلسل قمم/قيعان داو."
    if last < first and sum(b < a for a, b in zip(closes, closes[1:])) >= 7:
        return "ميل هابط في الإغلاقات؛ لا يثبت وحده تسلسل قمم/قيعان داو."
    return "بنية مختلطة/عرضية؛ لا يوجد تسلسل اتجاهي واضح."


def _liquidity_context(rows: list[dict]) -> str:
    if len(rows) < 12:
        return "بيانات غير كافية لفحص سحب السيولة."
    previous = rows[-11:-1]
    last = rows[-1]
    prior_high = max(row["high"] for row in previous)
    prior_low = min(row["low"] for row in previous)
    if last["high"] > prior_high and last["close"] < prior_high:
        return "اختراق قمة النطاق السابق ثم إغلاق داخله: احتمال سحب سيولة علوي، غير مؤكد."
    if last["low"] < prior_low and last["close"] > prior_low:
        return "كسر قاع النطاق السابق ثم إغلاق داخله: احتمال سحب سيولة سفلي، غير مؤكد."
    if last["close"] > prior_high:
        return "إغلاق فوق قمة النطاق السابق؛ احتمال كسر بنية يحتاج إعادة اختبار."
    if last["close"] < prior_low:
        return "إغلاق تحت قاع النطاق السابق؛ احتمال كسر بنية يحتاج إعادة اختبار."
    return "لا يظهر سحب سيولة أو كسر نطاق وفق نافذة الفحص المحدودة."


def _trend_context(rows: list[dict]) -> str:
    closes = [row["close"] for row in rows]
    if len(closes) < 20:
        return "بيانات أقل من 20 شمعة؛ قراءة المتوسطات محدودة."
    fast = _ema(closes[-20:], 20)
    slow = _ema(closes[-min(50, len(closes)):], min(50, len(closes)))
    if closes[-1] > fast > slow:
        return "اتساق صاعد بين الإغلاق وEMA20 وEMA50."
    if closes[-1] < fast < slow:
        return "اتساق هابط بين الإغلاق وEMA20 وEMA50."
    return "المتوسطات غير متوافقة؛ احتمال تذبذب أو انتقال نظام."


def _wyckoff_context(rows: list[dict]) -> str:
    if len(rows) < 20:
        return "بيانات غير كافية لتحديد نطاق تجميع/تصريف."
    recent = rows[-20:]
    high = max(row["high"] for row in recent)
    low = min(row["low"] for row in recent)
    width = high - low
    if width <= 0:
        return "نطاق سعري غير صالح."
    position = (recent[-1]["close"] - low) / width
    has_volume = all("volume" in row for row in recent)
    volume_note = (
        "الحجم متاح لكنه لا يكفي وحده لإثبات التجميع/التصريف."
        if has_volume else
        "الحجم الحقيقي غير متاح؛ لا يمكن تأكيد قراءة الحجم."
    )
    if position >= 0.8:
        zone = "الإغلاق قرب أعلى نطاق العشرين شمعة؛ قد يكون قوة أو مقاومة."
    elif position <= 0.2:
        zone = "الإغلاق قرب أدنى نطاق العشرين شمعة؛ قد يكون ضعفاً أو دعماً."
    else:
        zone = "الإغلاق داخل منتصف النطاق؛ لا يوجد حسم من الموقع وحده."
    return zone + " " + volume_note


def build_methodology_context(ltf_candles: Any, htf_candles: Any) -> dict:
    """Return compact, bounded evidence notes from independent analysis lenses."""
    ltf = _closed_rows(ltf_candles)
    htf = _closed_rows(htf_candles)
    if not ltf or not htf:
        return {
            "status": "insufficient_data",
            "disclaimer": "تعليمي/وصفي فقط؛ ليس توصية تداول ولا يغيّر الإشارة.",
            "methods": {},
        }
    methods = {
        "price_action": _price_action(ltf),
        "dow_structure": _structure(htf),
        "ict_smc_liquidity": _liquidity_context(ltf),
        "trend_following": _trend_context(htf),
        "wyckoff_context": _wyckoff_context(htf),
        "elliott_wave": "غير مفعّل: ترقيم الموجات يحتاج قواعد/مراجعة إضافية ولا يُستنتج آلياً هنا.",
    }
    return {
        "status": "descriptive",
        "disclaimer": "عدسات تحليل مستقلة وليست تصويتاً أو إشارة دخول؛ قد تتعارض ولا تغيّر CALL/PUT/WAIT.",
        "methods": methods,
    }
