import pytest

from gold_bot.config import (
    current_engine_environment,
    engine_environment_scope,
    engine_env_get,
    load_gold_environment,
    parse_bool,
)


def test_gold_env_file_is_used_without_root_env(tmp_path):
    env_file = tmp_path / "gold.env"
    env_file.write_text("GOLD_SETTING=from-gold\nSHARED_SETTING=gold-value\n", encoding="utf-8")
    env = load_gold_environment(environ={"PROCESS_SETTING": "from-process"}, env_file=env_file)
    assert env["GOLD_SETTING"] == "from-gold"
    assert env["SHARED_SETTING"] == "gold-value"
    assert env["PROCESS_SETTING"] == "from-process"
    assert "ROOT_ONLY_SETTING" not in env


def test_process_environment_overrides_gold_env(tmp_path):
    env_file = tmp_path / "gold.env"
    env_file.write_text("SHARED_SETTING=from-gold\n", encoding="utf-8")
    env = load_gold_environment(environ={"SHARED_SETTING": "from-process"}, env_file=env_file)
    assert env["SHARED_SETTING"] == "from-process"


def test_gold_environment_does_not_mutate_supplied_mapping(tmp_path):
    env_file = tmp_path / "gold.env"
    env_file.write_text("FILE_SETTING=value\n", encoding="utf-8")
    supplied = {"PROCESS_SETTING": "value"}
    load_gold_environment(environ=supplied, env_file=env_file)
    assert supplied == {"PROCESS_SETTING": "value"}


def test_gold_engine_environment_rejects_unknown_engine():
    with pytest.raises(ValueError, match="Only the Gold engine"):
        current_engine_environment("another_engine")


@pytest.mark.parametrize(("value", "expected"), [
    ("1", True), ("true", True), ("yes", True), ("on", True),
    ("0", False), ("false", False), ("no", False), ("off", False),
])
def test_parse_bool_preserves_existing_behavior(value, expected):
    assert parse_bool(value, name="TEST_FLAG") is expected


@pytest.mark.parametrize("value", ["", "maybe", "2"])
def test_parse_bool_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        parse_bool(value, name="TEST_FLAG")


def test_engine_env_get_uses_supplied_snapshot():
    assert engine_env_get("GOLD_SETTING", "default", {"GOLD_SETTING": "snapshot"}) == "snapshot"


def test_engine_env_get_prefers_active_gold_scope_over_process_environment(monkeypatch):
    monkeypatch.setenv("GOLD_SCOPE_SETTING", "from-process")
    with engine_environment_scope({"GOLD_SCOPE_SETTING": "from-gold-scope"}):
        assert engine_env_get("GOLD_SCOPE_SETTING") == "from-gold-scope"
        assert engine_env_get("GOLD_SCOPE_SETTING", environ={"GOLD_SCOPE_SETTING": "explicit"}) == "explicit"
    assert engine_env_get("GOLD_SCOPE_SETTING") == "from-process"


def test_engine_env_get_falls_back_to_gold_environment_file(tmp_path, monkeypatch):
    import gold_bot.config as gold_config
    env_file = tmp_path / "gold.env"
    env_file.write_text("GOLD_FILE_ONLY=from-gold-file\n", encoding="utf-8")
    monkeypatch.setattr(gold_config, "GOLD_ENV_FILE", env_file)
    monkeypatch.delenv("GOLD_FILE_ONLY", raising=False)
    assert engine_env_get("GOLD_FILE_ONLY") == "from-gold-file"


def test_gold_scope_preserves_explicit_snapshot(tmp_path):
    supplied = {
        "GOLD_BOT_TOKEN": "gold-token",
        "TD_API_KEY": "market-key",
        "CUSTOM_SETTING": "preserved",
    }
    with engine_environment_scope(supplied):
        active = current_engine_environment("gold")
        assert dict(active) == supplied
        assert engine_env_get("CUSTOM_SETTING") == "preserved"
    env_file = tmp_path / "gold.env"
    env_file.write_text("GOLD_LOCAL_SETTING=gold-file\n", encoding="utf-8")
    loaded = load_gold_environment(environ=supplied, env_file=env_file)
    assert loaded["GOLD_LOCAL_SETTING"] == "gold-file"
    assert loaded["CUSTOM_SETTING"] == "preserved"
