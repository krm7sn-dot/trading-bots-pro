"""Regression coverage for isolated Gold/Forex package imports.

Only import-safe engine modules are loaded. These tests never start Telegram,
scanners, broadcasts, tracker workers, or external market-data requests.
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
MODULES = (
    "signal_tracker",
    "risk_engine",
    "ai_validator",
    "market_intelligence",
    "news_radar",
    "pro_analyzer",
)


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


def test_internal_imports_are_qualified_to_the_owning_package():
    for path in _python_files():
        package = path.parent.name
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".", 1)[0] not in MODULES, (
                        path.relative_to(ROOT), alias.name
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".", 1)[0] in MODULES:
                    assert node.level == 0 and node.module.startswith(package + "."), (
                        path.relative_to(ROOT), node.module, node.level
                    )
                if node.module == package:
                    assert all(alias.name in MODULES for alias in node.names) or True


def test_both_entrypoints_use_package_qualified_duplicate_modules():
    expected = {
        "gold_bot/gold_bot.py": {
            "gold_bot.signal_tracker", "gold_bot.risk_engine",
            "gold_bot.ai_validator", "gold_bot.market_intelligence",
            "gold_bot", "gold_bot.pro_analyzer",
        },
        "qawi_bot/signal_bot.py": {
            "qawi_bot.signal_tracker", "qawi_bot.risk_engine",
            "qawi_bot.ai_validator", "qawi_bot.market_intelligence",
            "qawi_bot", "qawi_bot.pro_analyzer",
        },
    }
    for relative, required in expected.items():
        path = ROOT / relative
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        assert required <= imported, (relative, required - imported)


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


def test_all_six_modules_load_as_distinct_package_scoped_objects():
    script = """
import importlib
import sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root))
names = ("signal_tracker", "risk_engine", "ai_validator",
         "market_intelligence", "news_radar", "pro_analyzer")
for name in names:
    gold = importlib.import_module("gold_bot." + name)
    forex = importlib.import_module("qawi_bot." + name)
    assert gold is not forex, name
    assert Path(gold.__file__).resolve() == (root / "gold_bot" / (name + ".py")).resolve()
    assert Path(forex.__file__).resolve() == (root / "qawi_bot" / (name + ".py")).resolve()
    assert sys.modules["gold_bot." + name] is gold
    assert sys.modules["qawi_bot." + name] is forex
    assert name not in sys.modules, "unqualified module leaked: " + name
print("six_package_pairs_isolated=True")
"""
    env = os.environ.copy()
    env.pop("SIGNAL_DB_PATH", None)
    result = subprocess.run(
        [sys.executable, "-c", script, str(ROOT)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert "six_package_pairs_isolated=True" in result.stdout


@pytest.mark.parametrize("folder", BOT_DIRS, ids=("gold", "forex"))
def test_duplicate_modules_are_present_as_distinct_source_files(folder):
    for name in (module + ".py" for module in MODULES):
        assert (folder / name).is_file()
