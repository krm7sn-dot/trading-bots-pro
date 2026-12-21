import pytest

from gold_bot.config import (
    current_engine_environment,
    engine_env_get,
    load_gold_environment,
    parse_bool,
)


def test_gold_env_file_is_used_without_root_env(tmp_path):
    env_file = tmp_path / "gold.env"
    env_file.write_text(
        "GOLD_SETTING=from-gold\nSHARED_SETTING=gold-value\n",
        encoding="utf-8",
    )
    env = load_gold_environment(
        environ={"PROCESS_SETTING": "from-process"},
        env_file=env_file,
    )
    assert env["GOLD_SETTING"] == "from-gold"
    assert env["SHARED_SETTING"] == "gold-value"
    assert env["PROCESS_SETTING"] == "from-process"
    assert "ROOT_ONLY_SETTING" not in env


def test_process_environment_overrides_gold_env(tmp_path):
    env_file = tmp_path / "gold.env"
    env_file.write_text("SHARED_SETTING=from-gold\n", encoding="utf-8")
    env = load_gold_environment(
        environ={"SHARED_SETTING": "from-process"},
        env_file=env_file,
    )
    assert env["SHARED_SETTING"] == "from-process"


def test_gold_environment_does_not_mutate_supplied_mapping(tmp_path):
    env_file = tmp_path / "gold.env"
    env_file.write_text("FILE_SETTING=value\n", encoding="utf-8")
    supplied = {"PROCESS_SETTING": "value"}
    load_gold_environment(environ=supplied, env_file=env_file)
    assert supplied == {"PROCESS_SETTING": "value"}


def test_gold_engine_environment_rejects_other_engines():
    with pytest.raises(ValueError):
        current_engine_environment("another_engine")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1", True), ("true", True), ("yes", True), ("on", True),
        ("0", False), ("false", False), ("no", False), ("off", False),
    ],
)
def test_parse_bool_preserves_existing_behavior(value, expected):
    assert parse_bool(value, name="TEST_FLAG") is expected


@pytest.mark.parametrize("value", ["", "maybe", "2"])
def test_parse_bool_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        parse_bool(value, name="TEST_FLAG")


def test_engine_env_get_uses_supplied_snapshot():
    assert engine_env_get(
        "GOLD_SETTING", "default", {"GOLD_SETTING": "snapshot"}
    ) == "snapshot"
