import math

def _ema_series(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out

def _ehlers_super_smoother(values: list[float], period: int = 10) -> list[float]:
    n = len(values)
    if n < 3:
        return list(values)
    a1 = math.exp(-1.414 * math.pi / period)
    b1 = 2.0 * a1 * math.cos(1.414 * math.pi / period)
    c2 = b1
    c3 = -a1 * a1
    c1 = 1.0 - c2 - c3
    out = [values[0], values[1]]
    for i in range(2, n):
        val = c1 * (values[i] + values[i - 1]) / 2.0 + c2 * out[i - 1] + c3 * out[i - 2]
        out.append(val)
    return out

def calc_osgfc(closed: list[dict], depth: int = 10, smooth_p: int = 10, atr_p: int = 21, atr_mult: float = 0.628) -> dict:
    """One-Sided Gaussian Filter w/ ATR Channels (Non-Repainting)."""
    closes = [float(c["close"]) for c in closed]
    if len(closes) < max(depth, smooth_p, atr_p) + 5:
        return {"trend": "NEUTRAL", "in_channel": True, "line": closes[-1] if closes else 0.0}

    # Multi-pass EMA approximates One-Sided Gaussian Filter cleanly
    g = list(closes)
    passes = max(2, min(4, depth // 3))
    sub_p = max(2, int(depth / math.sqrt(passes)))
    for _ in range(passes):
        g = _ema_series(g, sub_p)
    filt = _ehlers_super_smoother(g, smooth_p)

    # ATR calculation
    trs = []
    for i in range(1, len(closed)):
        h, l, pc = float(closed[i]["high"]), float(closed[i]["low"]), float(closed[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs[-atr_p:]) / atr_p

    curr_line = filt[-1]
    prev_line = filt[-2]
    curr_close = closes[-1]
    upper = curr_line + atr * atr_mult
    lower = curr_line - atr * atr_mult

    if curr_line > prev_line and curr_close >= curr_line:
        trend = "BULL"
    elif curr_line < prev_line and curr_close <= curr_line:
        trend = "BEAR"
    else:
        trend = "NEUTRAL"

    in_channel = lower <= curr_close <= upper
    return {"trend": trend, "in_channel": in_channel, "line": curr_line, "upper": upper, "lower": lower}

def calc_nw_envelope(closed: list[dict], bandwidth: float = 8.0, mult: float = 3.0, window: int = 50) -> dict:
    """Causal (Non-Repainting) Nadaraya-Watson Gaussian Kernel Envelope."""
    closes = [float(c["close"]) for c in closed[-window:]]
    n = len(closes)
    if n < 15:
        return {"overbought": False, "oversold": False, "mid": closes[-1] if closes else 0.0}

    # Causal kernel estimate for recent bars to compute MAD without lookahead bias
    estimates = []
    for idx in range(max(5, n - 20), n):
        num = 0.0
        den = 0.0
        for j in range(idx + 1):
            dist = idx - j
            w = math.exp(-(dist * dist) / (2.0 * bandwidth * bandwidth))
            num += closes[j] * w
            den += w
        estimates.append(num / den if den > 0 else closes[idx])

    recent_closes = closes[-len(estimates):]
    mad = sum(abs(c - e) for c, e in zip(recent_closes, estimates)) / len(estimates)
    mid = estimates[-1]
    upper = mid + mad * mult
    lower = mid - mad * mult
    curr = closes[-1]

    return {
        "overbought": curr >= upper,
        "oversold": curr <= lower,
        "mid": mid,
        "upper": upper,
        "lower": lower,
    }

def calc_bigbeluga_smc(closed: list[dict], swing_len: int = 15) -> dict:
    """BigBeluga SMC core logic: Recent Liquidity Sweep (x) or FVG alignment."""
    n = len(closed)
    if n < swing_len + 5:
        return {"bull_ok": False, "bear_ok": False, "tag": "بيانات غير كافية"}

    recent = closed[-(swing_len + 3):-3]
    last3 = closed[-3:]

    swing_high = max(float(c["high"]) for c in recent)
    swing_low = min(float(c["low"]) for c in recent)

    # Check Liquidity Sweep in last 3 candles
    bull_sweep = any(float(c["low"]) < swing_low and float(c["close"]) > swing_low for c in last3)
    bear_sweep = any(float(c["high"]) > swing_high and float(c["close"]) < swing_high for c in last3)

    # Check FVG in last 5 candles
    bull_fvg = False
    bear_fvg = False
    for i in range(n - 1, max(n - 6, 1), -1):
        c1_h = float(closed[i - 2]["high"])
        c1_l = float(closed[i - 2]["low"])
        c3_h = float(closed[i]["high"])
        c3_l = float(closed[i]["low"])
        if c3_l > c1_h:
            bull_fvg = True
        if c3_h < c1_l:
            bear_fvg = True

    bull_ok = bull_sweep or bull_fvg
    bear_ok = bear_sweep or bear_fvg

    tags = []
    if bull_sweep: tags.append("Sweep قاع (x)")
    if bear_sweep: tags.append("Sweep قمة (x)")
    if bull_fvg: tags.append("FVG صاعد")
    if bear_fvg: tags.append("FVG هابط")

    return {
        "bull_ok": bull_ok,
        "bear_ok": bear_ok,
        "tag": " + ".join(tags) if tags else "بدون Sweep/FVG",
    }

def evaluate_triple_filter(candles: list[dict], base_signal: str) -> tuple[str, str]:
    """
    Evaluates a base signal (CALL/PUT/WAIT) using all 3 indicators:
    1. OSGFC Trend & Channel
    2. Nadaraya-Watson Non-Repainting Overextension Safety
    3. BigBeluga SMC (Liquidity Sweep / FVG)
    Returns (v3_signal, summary_line)
    """
    closed = candles[:-1] if len(candles) > 35 else candles
    if len(closed) < 30:
        return "WAIT", "🧪 [V3 ثلاثي]: بيانات غير كافية"

    osg = calc_osgfc(closed)
    nw = calc_nw_envelope(closed)
    smc = calc_bigbeluga_smc(closed)

    if base_signal == "CALL":
        c1 = osg["trend"] == "BULL"
        c2 = not nw["overbought"]
        c3 = smc["bull_ok"]
        score = sum([c1, c2, c3])
        # Strict: requires Trend + NW Safety + SMC confirmation (all 3)
        if c1 and c2 and c3:
            return "CALL", f"🧪 [V3 ثلاثي]: ✅ **CALL مؤكد** (OSGFC صاعد | NW آمن | {smc['tag']})"
        reasons = []
        if not c1: reasons.append("OSGFC غير صاعد")
        if not c2: reasons.append("تشبع NW علوي")
        if not c3: reasons.append("لا يوجد Sweep/FVG صاعد")
        return "WAIT", f"🧪 [V3 ثلاثي]: ⛔ **مرفوض ({score}/3)** ({'، '.join(reasons)})"

    if base_signal == "PUT":
        c1 = osg["trend"] == "BEAR"
        c2 = not nw["oversold"]
        c3 = smc["bear_ok"]
        score = sum([c1, c2, c3])
        if c1 and c2 and c3:
            return "PUT", f"🧪 [V3 ثلاثي]: ✅ **PUT مؤكد** (OSGFC هابط | NW آمن | {smc['tag']})"
        reasons = []
        if not c1: reasons.append("OSGFC غير هابط")
        if not c2: reasons.append("تشبع NW سفلي")
        if not c3: reasons.append("لا يوجد Sweep/FVG هابط")
        return "WAIT", f"🧪 [V3 ثلاثي]: ⛔ **مرفوض ({score}/3)** ({'، '.join(reasons)})"

    # Even if base is WAIT, check if V3 detects an independent clean setup
    if osg["trend"] == "BULL" and not nw["overbought"] and smc["bull_ok"]:
        return "CALL", f"🧪 [V3 ثلاثي]: ⚡ **CALL مستقل** (OSGFC صاعد + {smc['tag']})"
    if osg["trend"] == "BEAR" and not nw["oversold"] and smc["bear_ok"]:
        return "PUT", f"🧪 [V3 ثلاثي]: ⚡ **PUT مستقل** (OSGFC هابط + {smc['tag']})"

    return "WAIT", f"🧪 [V3 ثلاثي]: ⏳ **WAIT** (OSGFC: {osg['trend']} | {smc['tag']})"
