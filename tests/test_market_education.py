from unified_bot.market_education import build_methodology_context


def _candles(count=80, start=100.0, step=0.4, real_volume=False):
    rows = []
    for index in range(count):
        close = start + index * step
        row = {
            "open": close - 0.1,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": 100 + index,
        }
        if real_volume:
            row["volume_source"] = "real"
        rows.append(row)
    return rows


def test_five_methodologies_are_bounded_descriptive_and_do_not_mutate_candles():
    ltf, htf = _candles(), _candles(80, start=200.0)
    before_ltf, before_htf = [dict(row) for row in ltf], [dict(row) for row in htf]
    result = build_methodology_context(ltf, htf)
    assert result["status"] == "descriptive"
    assert "لا تغيّر CALL/PUT/WAIT" in result["disclaimer"]
    assert set(result["methods"]) == {
        "price_action", "ict_smc", "wyckoff", "trend_momentum", "volume_profile"
    }
    assert all(isinstance(value, str) and value for value in result["methods"].values())
    assert "غير متاح" in result["methods"]["volume_profile"]
    assert ltf == before_ltf and htf == before_htf


def test_volume_profile_requires_explicit_real_volume_source():
    result = build_methodology_context(_candles(), _candles(80, start=200.0))
    assert "حجم اصطناعي" in result["methods"]["volume_profile"]
    assert "الحجم الحقيقي غير متاح" in result["methods"]["wyckoff"]


def test_volume_profile_uses_only_explicitly_real_volume():
    result = build_methodology_context(
        _candles(real_volume=True), _candles(80, start=200.0, real_volume=True)
    )
    assert "POC=" in result["methods"]["volume_profile"]
    assert "حجم حقيقي موثق" in result["methods"]["volume_profile"]


def test_methodology_context_fails_closed_on_missing_candles():
    result = build_methodology_context([], _candles())
    assert result["status"] == "insufficient_data"
    assert result["methods"] == {}
