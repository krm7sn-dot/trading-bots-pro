# FX_CALENDAR_V1 — تقويم اقتصادي حقيقي (ForexFactory عبر faireconomy) بدل عناوين الأخبار
import os, json, time, datetime, logging, math
from pathlib import Path
import urllib.request
from unified_bot.provider import request_json_data

CAL_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CACHE_FILE = str(Path(__file__).resolve().parent / "data" / "fx_calendar_cache.json")
CACHE_TTL = 1800
CURRENCIES = ("USD", "EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD")
_MEM = {"ts": 0.0, "events": None, "available": False, "retry_ts": 0.0}


def _calendar_row(item):
    if not isinstance(item, dict):
        return None
    cur, imp, title, date = (
        item.get("country"), item.get("impact"),
        item.get("title"), item.get("date"),
    )
    if (not isinstance(cur, str) or len(cur) != 3 or not cur.isalpha()
            or not cur.isupper() or imp not in ("High", "Medium", "Low", "Holiday")
            or not isinstance(title, str) or not title.strip()
            or not isinstance(date, str) or len(date) < 16
            or date[10] not in ("T", " ")):
        return None
    try:
        parsed = datetime.datetime.fromisoformat(date.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        ts = parsed.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    return {"title": title, "country": cur, "impact": imp, "ts": ts}


def _normalize(raw):
    if not isinstance(raw, list):
        return []
    rows = (_calendar_row(item) for item in raw)
    return [
        row for row in rows if row is not None
        and row["country"] in CURRENCIES and row["impact"] in ("High", "Medium")
    ]


_DISK_CACHE_FETCHED_AT = 0.0


def _read_cache_file():
    global _DISK_CACHE_FETCHED_AT
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            payload = json.load(f)

        events = payload.get("events") if isinstance(payload, dict) else None
        if not isinstance(events, list):
            return None

        fetched_at = payload.get("fetched_at") if isinstance(payload, dict) else None
        try:
            fetched_at = float(fetched_at)
            if not math.isfinite(fetched_at) or fetched_at <= 0:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            fetched_at = os.path.getmtime(CACHE_FILE)

        valid = []
        for event in events:
            if not isinstance(event, dict):
                return None
            country, impact, timestamp, title = (
                event.get("country"), event.get("impact"),
                event.get("ts"), event.get("title"),
            )
            if (not isinstance(country, str) or len(country) != 3
                    or not country.isalpha() or not country.isupper()
                    or impact not in ("High", "Medium", "Low", "Holiday")
                    or not isinstance(title, str) or not title.strip()
                    or isinstance(timestamp, bool)):
                return None
            try:
                timestamp = float(timestamp)
            except (TypeError, ValueError, OverflowError):
                return None
            if not math.isfinite(timestamp):
                return None
            if country not in CURRENCIES or impact not in ("High", "Medium"):
                continue
            valid.append({
                "title": title,
                "country": country,
                "impact": impact,
                "ts": timestamp,
            })

        _DISK_CACHE_FETCHED_AT = fetched_at
        return valid
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        logging.warning("Could not read forex calendar cache", exc_info=True)
        return None


def fetch_forex_calendar(force_fresh: bool = False) -> list:
    now = time.time()

    if not force_fresh:
        mem_age = now - float(_MEM.get("ts") or 0)
        if _MEM.get("available") and _MEM.get("events") is not None and 0 <= mem_age < CACHE_TTL:
            return _MEM["events"]

        retry_age = now - float(_MEM.get("retry_ts") or 0)
        if 0 <= retry_age < 60:
            return _MEM.get("events") or [] if _MEM.get("available") else []

        if not _MEM.get("invalid_response"):
            try:
                ev = _read_cache_file()
                disk_age = now - _DISK_CACHE_FETCHED_AT
                if ev is not None and 0 <= disk_age < CACHE_TTL:
                    _MEM.update(ts=_DISK_CACHE_FETCHED_AT, events=ev, available=True, retry_ts=0.0)
                    return ev
            except Exception:
                pass

    try:
        req = urllib.request.Request(CAL_URL, headers={"User-Agent": "Mozilla/5.0"})
        raw = request_json_data("economic_calendar", req, timeout=8)
        if not isinstance(raw, list):
            raise ValueError("invalid calendar response")
        if any(_calendar_row(item) is None for item in raw):
            raise ValueError("calendar contains invalid rows")

        events = _normalize(raw)
        fetched_at = time.time()
        try:
            Path(CACHE_FILE).parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"fetched_at": fetched_at, "events": events}, f, ensure_ascii=False)
            os.replace(tmp, CACHE_FILE)
        except Exception as cache_error:
            logging.warning("Could not persist calendar cache: %s", cache_error)

        _MEM.update(ts=fetched_at, events=events, available=True, retry_ts=0.0, invalid_response=False)
        return events

    except ValueError:
        _MEM.update(ts=0.0, events=None, available=False, retry_ts=time.time(), invalid_response=True)
        return []

    except Exception as e:
        logging.warning("forex calendar fetch failed: %s", e)
        if _MEM.get("invalid_response"):
            _MEM.update(available=False, retry_ts=time.time())
            return []
        stale = _MEM.get("events")
        stale_ts = float(_MEM.get("ts") or 0)

        if stale is None:
            try:
                stale = _read_cache_file()
                stale_ts = _DISK_CACHE_FETCHED_AT
            except Exception:
                stale = None

        stale_age = now - stale_ts
        if stale is not None and 0 <= stale_age < CACHE_TTL:
            _MEM.update(ts=stale_ts, events=stale, available=True, retry_ts=time.time())
            return stale

        _MEM.update(events=[], available=False, retry_ts=time.time())
        return []


def is_pair_in_news_danger(pair: str, window_mins: int = 20) -> bool:
    # يحجب قبل وبعد أي خبر عالي التأثير لإحدى عملتي الزوج بمقدار window_mins
    cur = set(pair.upper().replace(" ", "").split("/"))
    now = time.time()
    events = fetch_forex_calendar()
    if not _MEM.get("available"):
        return True
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if ev.get("impact") == "High" and ev.get("country") in cur:
            try:
                if abs(float(ev["ts"]) - now) <= window_mins * 60:
                    return True
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
    return False


def build_forex_news_summary() -> str:
    now = time.time()
    tz = datetime.timezone(datetime.timedelta(hours=3))
    events = fetch_forex_calendar()
    if not _MEM.get("available"):
        return "⚠️ التقويم الاقتصادي غير متاح حالياً؛ لا يمكن تأكيد خلو الساعات الـ12 القادمة من الأخبار عالية التأثير."
    rows = [e for e in events
            if e["impact"] == "High" and -3600 <= e["ts"] - now <= 12 * 3600]
    if not rows:
        return "✅ لا توجد أخبار عالية التأثير خلال الـ 12 ساعة القادمة."
    rows.sort(key=lambda e: e["ts"])
    lines = ["📰 أخبار عالية التأثير (بتوقيت بغداد):", ""]
    for e in rows[:8]:
        t = datetime.datetime.fromtimestamp(e["ts"], tz).strftime("%H:%M")
        mins = int((e["ts"] - now) / 60)
        when = f"بعد {mins}د" if mins >= 0 else f"قبل {-mins}د"
        lines.append(f"🔴 [{e['country']}] {e['title']} — {t} ({when})")
    return "\n".join(lines)


