# FX_CALENDAR_V1 — تقويم اقتصادي حقيقي (ForexFactory عبر faireconomy) بدل عناوين الأخبار
import os, json, time, datetime, logging
from pathlib import Path
import urllib.request

CAL_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CACHE_FILE = str(Path(__file__).resolve().parent / "data" / "fx_calendar_cache.json")
CACHE_TTL = 1800
CURRENCIES = ("USD", "EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD")
_MEM = {"ts": 0.0, "events": None}


def _normalize(raw):
    out = []
    if not isinstance(raw, list):
        return out
    for i in raw:
        cur, imp = i.get("country"), i.get("impact")
        if cur not in CURRENCIES or imp not in ("High", "Medium"):
            continue
        try:
            parsed = datetime.datetime.fromisoformat(str(i.get("date", "")).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=datetime.timezone.utc)
            ts = parsed.timestamp()
        except Exception:
            continue
        out.append({"title": i.get("title", ""), "country": cur, "impact": imp, "ts": ts})
    return out


def _read_cache_file():
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            return json.load(f).get("events")
    except Exception:
        return None


def fetch_forex_calendar(force_fresh: bool = False) -> list:
    now = time.time()
    if not force_fresh:
        if _MEM["events"] is not None and now - _MEM["ts"] < CACHE_TTL:
            return _MEM["events"]
        try:
            if now - os.path.getmtime(CACHE_FILE) < CACHE_TTL:
                ev = _read_cache_file()
                if ev is not None:
                    _MEM.update(ts=now, events=ev)
                    return ev
        except Exception:
            pass
    try:
        req = urllib.request.Request(CAL_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        events = _normalize(raw)
        if not events:
            raise ValueError("calendar empty or invalid")
        try:
            Path(CACHE_FILE).parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"events": events}, f, ensure_ascii=False)
            os.replace(tmp, CACHE_FILE)
        except Exception as cache_error:
            logging.warning("Could not persist calendar cache: %s", cache_error)
        _MEM.update(ts=now, events=events)
        return events
    except Exception as e:
        logging.warning("forex calendar fetch failed: %s", e)
        stale = _MEM["events"] or _read_cache_file() or []
        _MEM.update(ts=now - CACHE_TTL + 60, events=stale)  # إعادة المحاولة بعد دقيقة
        return stale


def is_pair_in_news_danger(pair: str, window_mins: int = 20) -> bool:
    # يحجب قبل وبعد أي خبر عالي التأثير لإحدى عملتي الزوج بمقدار window_mins
    cur = set(pair.upper().replace(" ", "").split("/"))
    now = time.time()
    for ev in fetch_forex_calendar():
        if ev["impact"] == "High" and ev["country"] in cur:
            if abs(ev["ts"] - now) <= window_mins * 60:
                return True
    return False


def build_forex_news_summary() -> str:
    now = time.time()
    tz = datetime.timezone(datetime.timedelta(hours=3))
    rows = [e for e in fetch_forex_calendar()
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


