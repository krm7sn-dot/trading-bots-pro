"""Qawi/Forex environment isolation regression tests."""
from qawi_bot.config import load_qawi_environment


def test_qawi_environment_reads_only_the_explicit_engine_file(tmp_path):
    local = tmp_path / "qawi.env"
    local.write_text(
        "QAWI_BOT_TOKEN=local-token\nQAWI_SIGNAL_DB_PATH=local.sqlite3\n",
        encoding="utf-8",
    )
    root = tmp_path / ".env"
    root.write_text("ROOT_ONLY=must-not-leak\n", encoding="utf-8")

    environment = load_qawi_environment(environ={}, env_file=local)

    assert environment["QAWI_BOT_TOKEN"] == "local-token"
    assert environment["QAWI_SIGNAL_DB_PATH"] == "local.sqlite3"
    assert "ROOT_ONLY" not in environment


def test_qawi_process_environment_takes_precedence_over_local_file(tmp_path):
    local = tmp_path / "qawi.env"
    local.write_text("QAWI_SIGNAL_DB_PATH=from-file.sqlite3\n", encoding="utf-8")

    environment = load_qawi_environment(
        environ={"QAWI_SIGNAL_DB_PATH": "from-process.sqlite3"},
        env_file=local,
    )

    assert environment["QAWI_SIGNAL_DB_PATH"] == "from-process.sqlite3"


def test_qawi_environment_snapshot_is_immutable(tmp_path):
    local = tmp_path / "qawi.env"
    local.write_text("QAWI_MODE=isolated\n", encoding="utf-8")
    environment = load_qawi_environment(environ={}, env_file=local)

    try:
        environment["QAWI_MODE"] = "changed"
    except TypeError:
        pass
    else:
        raise AssertionError("Qawi environment snapshot must be immutable.")
