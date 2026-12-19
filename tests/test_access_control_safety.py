import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PROTECTED_HANDLERS = {
    "gold_bot/gold_bot.py": (
        "start",
        "save_custom_media",
        "on_button",
        "stats_cmd",
    ),
    "qawi_bot/signal_bot.py": (
        "start",
        "save_sticker",
        "on_button",
        "scan_pairs_photo",
        "receive_otc_closes",
        "stats_cmd",
    ),
}


def _first_executable_statement(function):
    statements = function.body
    if (
        statements
        and isinstance(statements[0], ast.Expr)
        and isinstance(statements[0].value, ast.Constant)
        and isinstance(statements[0].value.value, str)
    ):
        statements = statements[1:]
    return statements[0] if statements else None


def _starts_with_admin_guard(statement):
    if not isinstance(statement, ast.If):
        return False
    test = statement.test
    return (
        isinstance(test, ast.UnaryOp)
        and isinstance(test.op, ast.Not)
        and isinstance(test.operand, ast.Call)
        and isinstance(test.operand.func, ast.Name)
        and test.operand.func.id == "is_admin"
    )


def test_sensitive_telegram_handlers_start_with_admin_guard():
    for relative_path, handler_names in PROTECTED_HANDLERS.items():
        source_path = ROOT / relative_path
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        functions = {
            node.name: node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }

        for handler_name in handler_names:
            assert handler_name in functions, (
                f"{relative_path}: missing protected handler {handler_name}"
            )
            first_statement = _first_executable_statement(functions[handler_name])
            assert _starts_with_admin_guard(first_statement), (
                f"{relative_path}:{handler_name} must check is_admin first"
            )
