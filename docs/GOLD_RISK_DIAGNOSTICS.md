# Gold risk diagnostics (local and read-only)

Run from the repository root.

Termux / Linux:

```bash
.venv/bin/python -m tools.gold_risk_diagnostics
```

Windows PowerShell:

```powershell
.\\.venv\\Scripts\\python.exe -m tools.gold_risk_diagnostics
```

The command builds a Gold configuration snapshot from the project's dotenv files without inheriting shell-exported risk variables. It validates the required XAU/USD cost configuration and, only when valid, reads today's Gold signal ledger using SQLite read-only mode.

If process-level risk variables differ from the dotenv snapshot, the report lists their **names only** in `ignored_process_overrides`; it never prints their values. No Telegram, market-data, calendar, Gemini, or trading requests are made.

This isolation is diagnostic-only. It does not alter runtime configuration precedence or silently repair invalid environment variables for the live bot. The bot's risk checks remain fail-closed when its effective runtime configuration is invalid.

Do not use `source .env` or `source gold_bot/.env` before running Python commands. The dotenv loader reads those files itself; shell parsing can alter JSON quoting and export malformed values.
