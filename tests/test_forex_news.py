from qawi_bot import forex_news


def test_forex_news_summary_does_not_claim_no_events_when_calendar_unavailable(monkeypatch):
    monkeypatch.setattr(forex_news, "fetch_forex_calendar", lambda: [])
    monkeypatch.setattr(
        forex_news,
        "_MEM",
        {"ts": 0.0, "events": [], "available": False, "retry_ts": 0.0},
    )

    summary = forex_news.build_forex_news_summary()

    assert "غير متاح" in summary
    assert "لا توجد أخبار" not in summary


def test_forex_news_summary_reports_empty_calendar_only_when_available(monkeypatch):
    monkeypatch.setattr(forex_news, "fetch_forex_calendar", lambda: [])
    monkeypatch.setattr(
        forex_news,
        "_MEM",
        {"ts": 1.0, "events": [], "available": True, "retry_ts": 0.0},
    )

    summary = forex_news.build_forex_news_summary()

    assert "لا توجد أخبار عالية التأثير" in summary
