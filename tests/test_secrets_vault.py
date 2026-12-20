from __future__ import annotations
import json
import pytest
from tools.secrets_vault import VaultError, decrypt_values, encrypt_values, export_env, import_env, parse_env

def test_encrypt_decrypt_round_trip_hides_plaintext():
 values={"ZAQORA_BOT_TOKEN":"test-token-value","ADMIN_ID":"123456"}
 blob=encrypt_values(values,"a-long-test-passphrase")
 assert b"test-token-value" not in blob
 assert decrypt_values(blob,"a-long-test-passphrase")==values

def test_wrong_password_and_tampering_fail_closed():
 blob=encrypt_values({"TD_API_KEY":"sample-key"},"a-long-test-passphrase")
 with pytest.raises(VaultError): decrypt_values(blob,"a-different-passphrase")
 payload=json.loads(blob); payload["ciphertext"]=payload["ciphertext"][:-4]+"AAAA"
 with pytest.raises(VaultError): decrypt_values(json.dumps(payload).encode(),"a-long-test-passphrase")

def test_rejects_unknown_keys_and_short_passphrases():
 with pytest.raises(VaultError): encrypt_values({"UNRELATED_SECRET":"value"},"a-long-test-passphrase")
 with pytest.raises(VaultError): encrypt_values({"ADMIN_ID":"123"},"short")

def test_parse_env_only_keeps_supported_nonempty_values():
 assert parse_env("ZAQORA_BOT_TOKEN=abc\nADMIN_ID=\nUNKNOWN_SECRET=hide\nGOLD_AI_SHADOW_ENABLED=0\n")=={
  "ZAQORA_BOT_TOKEN":"abc","GOLD_AI_SHADOW_ENABLED":"0"}

def test_import_export_round_trip(tmp_path):
 source=tmp_path/".env"; vault=tmp_path/".secrets.vault"
 template=tmp_path/".env.example"; output=tmp_path/"restored.env"
 source.write_text("ZAQORA_BOT_TOKEN=secret-token\nADMIN_ID=42\n",encoding="utf-8")
 template.write_text("# config\nZAQORA_BOT_TOKEN=\nADMIN_ID=\nTD_API_KEY=\nGOLD_AI_SHADOW_ENABLED=0\n",encoding="utf-8")
 assert import_env(source,vault,"a-long-test-passphrase")==["ADMIN_ID","ZAQORA_BOT_TOKEN"]
 assert export_env(vault,template,output,"a-long-test-passphrase")==["ADMIN_ID","ZAQORA_BOT_TOKEN"]
 result=output.read_text(encoding="utf-8")
 assert "ZAQORA_BOT_TOKEN=secret-token" in result and "ADMIN_ID=42" in result
 assert "TD_API_KEY=" in result and "GOLD_AI_SHADOW_ENABLED=0" in result


def test_password_prompt_matches_encryption_minimum(monkeypatch):
 from tools import secrets_vault

 monkeypatch.setattr(secrets_vault.getpass, "getpass", lambda prompt: "x" * 19)
 with pytest.raises(VaultError, match="at least 20"):
  secrets_vault._password()

 monkeypatch.setattr(secrets_vault.getpass, "getpass", lambda prompt: "x" * 20)
 assert secrets_vault._password() == "x" * 20


def test_docker_build_context_excludes_all_dotenv_variants():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    patterns = (root / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in patterns
    assert "**/.env" in patterns
    assert ".env.*" in patterns
    assert "**/.env.*" in patterns



def test_vault_allowlist_covers_all_supported_env_template_settings():
    from tools.secrets_vault import ALLOWED_KEYS

    supported = {
        "ZAQORA_BOT_TOKEN", "ADMIN_ID", "TD_API_KEY", "UNIFIED_DRY_RUN",
        "GOLD_SIGNAL_DB_PATH", "QAWI_SIGNAL_DB_PATH",
        "GOLD_RUNTIME_DATA_DIR", "QAWI_RUNTIME_DATA_DIR",
        "GOLD_RISK_MAX_DAILY_DRAWDOWN_PCT", "GOLD_RISK_COSTS_JSON",
        "QAWI_RISK_MAX_DAILY_DRAWDOWN_PCT", "QAWI_RISK_COSTS_JSON",
        "GOLD_AI_SHADOW_ENABLED", "QAWI_AI_SHADOW_ENABLED",
        "GEMINI_API_KEY", "GEMINI_MODEL", "GOLD_AUTO_SCANNER_ENABLED",
        "GOLD_BROADCAST_ENABLED", "GOLD_BOT_TOKEN", "QAWI_BOT_TOKEN",
        "SIGNAL_DB_PATH", "RISK_MAX_DAILY_DRAWDOWN_PCT",
        "RISK_COSTS_JSON", "AI_SHADOW_ENABLED",
    }
    assert supported <= ALLOWED_KEYS
    parsed = parse_env("\n".join(f"{key}=configured" for key in supported))
    assert set(parsed) == supported


def test_git_and_docker_ignore_sqlite_database_and_sidecar_files():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    expected = {
        "*.sqlite", "*.sqlite3", "*.db",
        "*.sqlite-wal", "*.sqlite-shm", "*.sqlite-journal",
        "*.sqlite3-wal", "*.sqlite3-shm", "*.sqlite3-journal",
        "*.db-wal", "*.db-shm", "*.db-journal",
    }
    for filename in (".gitignore", ".dockerignore"):
        patterns = set((root / filename).read_text(encoding="utf-8").splitlines())
        assert expected <= patterns, (filename, expected - patterns)
