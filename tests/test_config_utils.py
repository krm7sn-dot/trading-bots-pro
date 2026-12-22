from config_utils import add_env_file_defaults


def test_add_env_file_defaults_preserves_existing_values_and_parses_simple_dotenv(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text('# comment\n\nEXISTING=from-file\nNEW_KEY = "new value"\nEMPTY_KEY=\n', encoding="utf-8")
    values = {"EXISTING": "from-process"}
    add_env_file_defaults(env_file, values)
    assert values == {"EXISTING": "from-process", "NEW_KEY": "new value", "EMPTY_KEY": ""}
