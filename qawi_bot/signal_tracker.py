import os, re, sqlite3, time, threading, urllib.request, urllib.parse, json, logging
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [TRACKER] %(message)s")
_PROJECT_DIR = Path(__file__).resolve().parent

def _load_local_env():
    candidates = [_PROJECT_DIR / ".env"]
    if _PROJECT_DIR.name == "gold_bot":
        candidates.append(Path.home() / "gold_bot" / ".gold_env")
    for env_file in candidates:
        if not env_file.exists():
            continue
        try:
            for raw in env_file.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))
        except OSError:
            logging.warning("Could not read environment file %s", env_file)

_load_local_env()
_DEFAULT_DB = _PROJECT_DIR / "data" / "signals.sqlite3"
DB_PATH = Path(os.environ.get("SIGNAL_DB_PATH") or str(_DEFAULT_DB)).expanduser()
TF_SECONDS = {"1m":60,"1min":60,"5m":300,"5min":300,"15m":900,"15min":900,"30m":1800,"30min":1800,"1h":3600,"1H":3600,"4h":14400,"4H":14400,"1D":86400,"1d":86400,"1W":604800,"1w":604800,"1M":2592000}

def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn

def _td_key() -> str:
    return os.environ.get("TD_API_KEY") or os.environ.get("TWELVE_DATA_API_KEY", "")

def init_db():
    with _connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS signals (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, bot TEXT, symbol TEXT, tf TEXT, direction TEXT, entry_price REAL, exit_price REAL, result TEXT, reason TEXT)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_signals_bot_recent ON signals(bot, symbol, tf, direction, ts)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_signals_pending ON signals(result, ts)")

def _fetch_td_live_price(symbol: str) -> float:
    key = _td_key()
    if not key:
        logging.warning("TD_API_KEY missing; signal cannot be evaluated")
        return 0.0
    sym = symbol.upper().strip()
    if sym == "XAUUSD": sym = "XAU/USD"
    url = "https://api.twelvedata.com/price?" + urllib.parse.urlencode({"symbol": sym, "apikey": key})
    req = urllib.request.Request(url, headers={"User-Agent":"TradingBot/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return float(data["price"]) if data.get("price") is not None else 0.0
    except Exception as exc:
        logging.warning("Twelve Data price fetch failed for %s: %s", symbol, exc)
        return 0.0

def _evaluate_after_expiry(row_id: int, symbol: str, direction: str, entry_price: float, wait_sec: int):
    if wait_sec > 0: time.sleep(wait_sec + 2)
    exit_price = _fetch_td_live_price(symbol)
    if exit_price <= 0 or entry_price <= 0: result = "NO_DATA"
    elif (direction == "CALL" and exit_price > entry_price) or (direction == "PUT" and exit_price < entry_price): result = "WIN"
    elif exit_price == entry_price: result = "TIE"
    else: result = "LOSS"
    try:
        with _connect() as conn:
            conn.execute("UPDATE signals SET exit_price=?, result=? WHERE id=? AND result='PENDING'", (exit_price, result, row_id))
        logging.info("Signal #%s %s %s -> %s", row_id, symbol, direction, result)
    except Exception:
        logging.exception("Could not update signal #%s", row_id)

def resume_pending_signals():
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT id,ts,symbol,tf,direction,entry_price FROM signals WHERE result='PENDING'").fetchall()
    now = int(time.time())
    for row_id, ts, symbol, tf, direction, entry in rows:
        wait = max(0, int(ts + TF_SECONDS.get(tf, 300) - now))
        threading.Thread(target=_evaluate_after_expiry, args=(row_id,symbol,direction,entry,wait), daemon=True).start()

def record_signal(bot: str, symbol: str, tf: str, direction: str, reason: str = ""):
    tf = tf if tf == "1M" else str(tf).lower()
    direction = str(direction).upper()
    if direction not in ("CALL", "PUT"): return
    init_db(); now = int(time.time()); duration = TF_SECONDS.get(tf, 300)
    with _connect() as conn:
        duplicate = conn.execute("SELECT id FROM signals WHERE bot=? AND symbol=? AND tf=? AND direction=? AND ts>? LIMIT 1", (bot,symbol,tf,direction,now-int(duration*0.85))).fetchone()
        if duplicate: return
    entry = _fetch_td_live_price(symbol)
    if entry <= 0:
        logging.warning("Skipping %s: no valid entry price", symbol); return
    with _connect() as conn:
        cur = conn.execute("INSERT INTO signals(ts,bot,symbol,tf,direction,entry_price,result,reason) VALUES(?,?,?,?,?,?,?,?)", (now,bot,symbol,tf,direction,entry,"PENDING",str(reason)[:250]))
        row_id = cur.lastrowid
    threading.Thread(target=_evaluate_after_expiry, args=(row_id,symbol,direction,entry,duration), daemon=True).start()

resume_pending_signals()
