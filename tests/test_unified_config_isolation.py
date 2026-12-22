import pytest
from unified_bot.config import EngineConfig, UnifiedConfig, engine_environment_scope, current_engine_environment, load_config, load_engine_config


def test_unified_gold_snapshot_does_not_contain_forex_settings():
    gold = load_engine_config("gold", {"GOLD_BOT_TOKEN": "gold-token", "TD_API_KEY": "shared-market-key", "QAWI_BOT_TOKEN": "forex-token", "QAWI_SIGNAL_DB_PATH": "forex.sqlite3", "FOREX_CLIENT_SECRET": "forex-secret", "FX_ACCOUNT_ID": "123", "MARSHAL_TOKEN": "legacy-forex-token"})
    assert gold.values["GOLD_BOT_TOKEN"] == "gold-token"
    assert gold.values["TD_API_KEY"] == "shared-market-key"
    assert not any(k.startswith(("QAWI_", "FOREX_", "FX_", "MARSHAL_")) for k in gold.values)


def test_engine_config_always_enforces_namespace_isolation():
    gold = EngineConfig(name="gold", values={"GOLD_SETTING": "gold", "QAWI_SETTING": "forex"})
    assert gold.values == {"GOLD_SETTING": "gold"}
    with engine_environment_scope(gold):
        assert current_engine_environment("gold")["GOLD_SETTING"] == "gold"
        with pytest.raises(ValueError, match="does not match"):
            current_engine_environment("forex")


def test_config_repr_never_exposes_secret_values():
    token, api_key = "telegram-secret-token-value", "twelve-data-secret-key-value"
    config = load_config({"ZAQORA_BOT_TOKEN": token, "ADMIN_ID": "123", "TD_API_KEY": api_key, "UNIFIED_DRY_RUN": "1"})
    engine = EngineConfig(name="gold", values={"GOLD_BOT_TOKEN": token, "TD_API_KEY": api_key})
    assert token not in repr(config) and api_key not in repr(config)
    assert token not in repr(engine) and api_key not in repr(engine)
    assert "GOLD_BOT_TOKEN" in repr(engine)


def test_engine_config_rejects_unknown_engine_name():
    with pytest.raises(ValueError, match="Unsupported engine"):
        EngineConfig(name="not-an-engine", values={})


def test_unified_forex_snapshot_does_not_contain_gold_settings():
    forex = load_engine_config("forex", {"QAWI_BOT_TOKEN": "forex-token", "TD_API_KEY": "shared-market-key", "GOLD_BOT_TOKEN": "gold-token", "GOLD_SIGNAL_DB_PATH": "gold.sqlite3"})
    assert forex.values["QAWI_BOT_TOKEN"] == "forex-token"
    assert forex.values["TD_API_KEY"] == "shared-market-key"
    assert not any(k.startswith("GOLD_") for k in forex.values)


def test_typed_configuration_objects_reject_invalid_values():
    with pytest.raises(TypeError, match="keys and values must be strings"):
        EngineConfig(name="gold", values={"GOOD_KEY": 7})
    with pytest.raises(ValueError, match="positive Telegram user ID"):
        UnifiedConfig(token="token", admin_id=0, td_api_key="key")
    with pytest.raises(TypeError, match="dry_run must be a bool"):
        UnifiedConfig(token="token", admin_id=7, td_api_key="key", dry_run="yes")

@pytest.mark.parametrize(
    ("engine_name", "foreign_key"),
    [
        ("gold", "QAWI_BOT_TOKEN"),
        ("gold", "FOREX_CLIENT_SECRET"),
        ("gold", "FX_ACCOUNT_ID"),
        ("gold", "MARSHAL_TOKEN"),
        ("forex", "GOLD_BOT_TOKEN"),
    ],
)
def test_engine_env_get_rejects_foreign_keys_even_with_explicit_mapping(
    engine_name, foreign_key
):
    config = EngineConfig(name=engine_name, values={"SAFE_SETTING": "allowed"})
    with engine_environment_scope(config):
        with pytest.raises(ValueError, match="cannot access a setting owned by the other engine"):
            engine_env_get(foreign_key, environ={foreign_key: "must-not-be-readable"})


def test_engine_env_get_keeps_explicit_values_inside_the_active_engine_scope():
    config = EngineConfig(name="gold", values={"GOLD_SETTING": "scoped"})
    with engine_environment_scope(config):
        assert engine_env_get("GOLD_SETTING", environ={"GOLD_SETTING": "explicit"}) == "explicit"
        assert engine_env_get("GOLD_SETTING") == "scoped"
