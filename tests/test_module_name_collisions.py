"""Static and runtime regression coverage for Gold/Forex module isolation.

These tests inspect/import tracker modules only; they never start either bot,
Telegram polling, scanners, broadcasts, or market-data requests.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
BOT_DIRS = (ROOT / "gold_bot", ROOT / "qawi_bot")
ENTRYPOINTS = (ROOT / "gold_bot" / "gold_bot.py", ROOT / "qawi_bot" / "signal_bot.py")


def _python_files():
    return sorted(path for folder in BOT_DIRS for path in folder.glob("*.py"))


def test_duplicate_module_basenames_are_explicitly_catalogued():
    by_name = {}
    for path in _python_files():
        by_name.setdefault(path.name, []).append(path.relative_to(ROOT).as_posix())

    duplicates = {name: sorted(paths) for name, paths in by_name.items() if len(paths) > 1}
    assert duplicates == {
        "ai_validator.py": ["gold_bot/ai_validator.py", "qawi_bot/ai_validator.py"],
        "market_intelligence.py": ["gold_bot/market_intelligence.py", "qawi_bot/market_intelligence.py"],
        "news_radar.py": ["gold_bot/news_radar.py", "qawi_bot/news_radar.py"],
        "pro_analyzer.py": ["gold_bot/pro_analyzer.py", "qawi_bot/pro_analyzer.py"],
        "risk_engine.py": ["gold_bot/risk_engine.py", "qawi_bot/risk_engine.py"],
        "signal_tracker.py": ["gold_bot/signal_tracker.py", "qawi_bot/signal_tracker.py"],
    }


def test_both_entrypoints_import_colliding_modules_without_package_qualification():
    colliding = {
        "signal_tracker", "risk_engine", "ai_validator",
        "market_intelligence", "news_radar",
    }
    for path in ENTRYPOINTS:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".", 1)[0])
        assert colliding <= imported, f"{path.relative_to(ROOT)} no longer exposes the expected collision surface"


def test_sys_path_mutation_is_limited_to_test_setup():
    mutations = []
    for path in sorted(ROOT.rglob("*.py")):
        if any(part in {".git", ".venv", "venv"} for part in path.parts):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                value = node.func.value
                if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
                    if value.value.id == "sys" and value.attr == "path":
                        mutations.append(path.relative_to(ROOT).as_posix())
    assert sorted(set(mutations)) == ["tests/conftest.py", "tests/test_ai_shadow.py"]


def test_sys_modules_reuses_first_unqualified_tracker_import_in_one_process():
    """Reproduce the real top-level name collision without starting either bot."""
    script = """
import importlib
import sys
from pathlib import Path

root = Path(sys.argv[1])
gold = str(root / "gold_bot")
forex = str(root / "qawi_bot")
sys.path[:0] = [gold, forex]
first = importlib.import_module("signal_tracker")
first_file = Path(first.__file__).resolve()
sys.path[:2] = [forex, gold]
second = importlib.import_module("signal_tracker")
assert second is first
assert Path(second.__file__).resolve() == first_file
assert first_file.parent.name == "gold_bot"
print("same_module_object=True")
print("resolved_file=" + str(first_file))
"""
    env = os.environ.copy()
    env.pop("SIGNAL_DB_PATH", None)
    result = subprocess.run(
        [sys.executable, "-c", script, str(ROOT)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    assert "same_module_object=True" in result.stdout
    assert "resolved_file=" in result.stdout


@pytest.mark.parametrize("folder", BOT_DIRS, ids=("gold", "forex"))
def test_duplicate_modules_are_present_as_distinct_source_files(folder):
    # Compatibility guard: the current repository intentionally keeps both
    # engines' implementations separate; this test does not import bot code.
    for name in ("signal_tracker.py", "risk_engine.py", "ai_validator.py",
                 "market_intelligence.py", "news_radar.py", "pro_analyzer.py"):
        assert (folder / name).is_file()
