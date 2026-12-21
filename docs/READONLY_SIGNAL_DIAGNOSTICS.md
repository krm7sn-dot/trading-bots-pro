# Gold read-only signal diagnostics

Run from the repository root after reviewing the pull request:

```powershell
..venv\Scripts\python.exe -m tools.signal_diagnostics --confirm-read-only
```

The command requires `UNIFIED_DRY_RUN=1` (the default) and a Twelve Data
API key in the existing Gold/root environment configuration. It performs only
HTTPS GET requests to Twelve Data (`api.twelvedata.com`) and the Forex Factory
calendar (`nfs.faireconomy.media`). Provider authorization is a context-local
capability and is revoked in a `finally` path; it does not change the process
environment or configure/disable the global SafetyGate.

The CLI imports the pure Gold technical engine modules, not
`gold_bot.gold_bot`. It does not import Telegram, the signal tracker, radar,
outbox, broadcast, Gemini, or broker execution modules. It does not open a
signal-history database. Consequently, daily drawdown history is deliberately
not evaluated and the report always keeps `final_decision=WAIT`; any CALL/PUT
is displayed only as an unapproved technical candidate.

No scanner, polling loop, background worker, message dispatch, signal
persistence, or trading operation is started. Provider failures are reported
without exception text so request URLs and credentials are not exposed.

Offline tests:

```powershell
..venv\Scripts\python.exe -m pytest -q tests/test_signal_diagnostics.py tests/test_provider.py tests/test_safety_gate.py
```
