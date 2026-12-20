from unified_bot.market_education import build_methodology_context


def _candles(count=24, start=100.0):
    rows = []
    for index in range(count):
        close = start + index * 0.4
        rows.append({
            "open": close - 0.1,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": 100 + index,
        })
    return rows


def test_methodology_context_is_bounded_and_descriptive_only():
    ltf = _candles()
    htf = _candles(26, 200.0)
    before_ltf = [dict(row) for row in ltf]
    before_htf = [dict(row) for row in htf]

    result = build_methodology_context(ltf, htf)

    assert result["status"] == "descriptive"
    assert "لا تغيّر CALL/PUT/WAIT" in result["disclaimer"]
    assert set(result["methods"]) == {
        "price_action", "dow_structure", "ict_smc_liquidity",
        "trend_following", "wyckoff_context", "elliott_wave",
    }
    assert all(isinstance(value, str) and value for value in result["methods"].values())
    assert ltf == before_ltf
    assert htf == before_htf


def test_methodology_context_fails_closed_on_missing_candles():
    result = build_methodology_context([], _candles())
    assert result["status"] == "insufficient_data"
    assert result["methods"] == {}


def test_wyckoff_note_does_not_claim_volume_confirmation_when_missing():
    ltf = _candles()
    htf = _candles(26)
    for row in htf:
        row.pop("volume")
    result = build_methodology_context(ltf, htf)
    assert "الحجم الحقيقي غير متاح" in result["methods"]["wyckoff_context"]
