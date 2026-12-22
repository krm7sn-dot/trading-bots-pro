from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _gold_tracker_path(env: dict[str, str], config_root: Path) -> Path:
    script = """
import sys
from pathlib import Path
repo = Path(sys.argv[1])
config_root = Path(sys.argv[2])
sys.path.insert(0, str(repo))
import gold_bot.config as config
config.GOLD_ENV_FILE = config_root / "gold_bot" / ".env"
from gold_bot import signal_tracker
print(signal_tracker.DB_PATH)
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(ROOT), str(config_root)],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=15, check=True,
    )
    return Path(result.stdout.strip())


def test_gold_tracker_ignores_legacy_shared_database_override(tmp_path):
    legacy_db = tmp_path / "trades_history.db"
    sentinel = b"existing user database must remain untouched"
    legacy_db.write_bytes(sentinel)
    env = os.environ.copy()
    env.pop("GOLD_SIGNAL_DB_PATH", None)
    env.pop("SIGNAL_DB_PATH", None)
    env["TRADING_BOTS_DISABLE_TRACKER_RESUME"] = "1"
    gold_db = _gold_tracker_path(env, tmp_path / "empty-config")
    assert gold_db == (ROOT / "gold_bot" / "data" / "signals.sqlite3").resolve()
    assert legacy_db.read_bytes() == sentinel


def test_gold_tracker_honors_its_database_override(tmp_path):
    env = os.environ.copy()
    env.pop("SIGNAL_DB_PATH", None)
    expected = tmp_path / "gold" / "signals.sqlite3"
    env["GOLD_SIGNAL_DB_PATH"] = str(expected)
    env["TRADING_BOTS_DISABLE_TRACKER_RESUME"] = "1"
    assert _gold_tracker_path(env, tmp_path / "empty-config") == expected.resolve()
