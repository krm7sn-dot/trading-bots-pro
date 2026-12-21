"""Offline signal-ledger evaluation with explicit transaction costs.

This tool does not fetch market data, execute trades, or import Telegram bots.
The result is an equal-notional signal proxy and must not be presented as
broker execution or audited investment performance.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import tempfile
import os
from contextlib import closing
from pathlib import Path
from typing import Iterable


RESOLVED_RESULTS = frozenset({"WIN", "LOSS", "TIE", "NO_DATA"})


def _finite(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _integer(value, *, positive: bool = False) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        number = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text or not text.lstrip("+-").isdigit():
            return None
        try:
            number = int(text)
        except (TypeError, ValueError, OverflowError):
            return None
    else:
        return None
    if positive and number <= 0:
        return None
    if not positive and number < 0:
        return None
    return number


def _cost_for(costs: dict, symbol: str) -> tuple[float, float] | None:
    config = costs.get(symbol) if isinstance(costs, dict) else None
    if not isinstance(config, dict):
        return None
    spread = _finite(config.get("spread_price"))
    commission = _finite(config.get("commission_bps_round_turn"))
    if spread is None or commission is None or spread < 0 or commission < 0:
        return None
    return spread, commission


def _validate_outcome(direction: str, entry: float, exit_price: float, result: str) -> bool:
    if exit_price == entry:
        expected = "TIE"
    elif (
        (direction == "CALL" and exit_price > entry)
        or (direction == "PUT" and exit_price < entry)
    ):
        expected = "WIN"
    else:
        expected = "LOSS"
    return result == expected


def _summary(trades: list[dict]) -> dict:
    wins = [trade["net_return_pct"] for trade in trades if trade["result"] == "WIN"]
    losses = [trade["net_return_pct"] for trade in trades if trade["result"] == "LOSS"]
    ties = [trade["net_return_pct"] for trade in trades if trade["result"] == "TIE"]

    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    losing_streak = 0
    max_losing_streak = 0
    calculation_overflow = False
    for trade in trades:
        if trade["result"] == "LOSS":
            losing_streak += 1
        else:
            losing_streak = 0
        max_losing_streak = max(max_losing_streak, losing_streak)
        next_equity = equity + trade["net_return_pct"] / 100.0
        if not math.isfinite(next_equity):
            calculation_overflow = True
            break
        equity = max(0.0, next_equity)
        peak = max(peak, equity)
        drawdown = (equity / peak - 1.0) * 100.0 if peak else -100.0
        if math.isfinite(drawdown):
            max_drawdown = min(max_drawdown, drawdown)

    def finite_sum(values: list[float]) -> float | None:
        try:
            value = math.fsum(values)
        except (OverflowError, ValueError):
            return None
        return value if math.isfinite(value) else None

    gross_profit = finite_sum(wins)
    gross_loss_value = finite_sum(losses)
    gross_loss = abs(gross_loss_value) if gross_loss_value is not None else None
    gross = finite_sum([trade["gross_return_pct"] for trade in trades])
    spread = finite_sum([trade["spread_cost_pct"] for trade in trades])
    commission = finite_sum([trade["commission_cost_pct"] for trade in trades])
    net = finite_sum([trade["net_return_pct"] for trade in trades])
    wins_count = len(wins)
    losses_count = len(losses)
    resolved = wins_count + losses_count + len(ties)
    profit_factor = (
        gross_profit / gross_loss
        if gross_profit is not None and gross_loss is not None and gross_loss > 0
        else None
    )
    return {
        "trades": len(trades),
        "resolved_trades": resolved,
        "wins": wins_count,
        "losses": losses_count,
        "ties": len(ties),
        "win_rate_pct": (
            wins_count / (wins_count + losses_count) * 100.0
            if wins_count + losses_count
            else None
        ),
        "gross_return_pct": gross,
        "spread_cost_pct": spread,
        "commission_cost_pct": commission,
        "net_return_pct": net,
        "expectancy_pct": net / resolved if net is not None and resolved else None,
        "profit_factor": profit_factor,
        "max_drawdown_pct": None if calculation_overflow else max_drawdown,
        "max_losing_streak": max_losing_streak,
    }


def evaluate_signal_ledger(
    db_path: str | Path,
    costs: dict,
    *,
    bots: Iterable[str] = (),
    since: int | None = None,
    until: int | None = None,
) -> dict:
    """Evaluate evaluated ledger events as an equal-notional signal proxy."""
    if not isinstance(costs, dict):
        raise ValueError("costs must be a JSON object")
    if since is not None and (type(since) is not int or since < 0):
        raise ValueError("since must be a non-negative integer epoch timestamp")
    if until is not None and (type(until) is not int or until < 0):
        raise ValueError("until must be a non-negative integer epoch timestamp")
    if since is not None and until is not None and since > until:
        raise ValueError("since must not be later than until")

    database = Path(db_path).expanduser().resolve()
    bot_list = tuple(str(bot) for bot in bots if str(bot))

    uri = database.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='signal_events'"
        ).fetchone()
        if exists is None:
            raise ValueError("signal_events ledger table is not present")
        query = (
            "SELECT event_id, signal_id, event_type, event_ts, bot, symbol, tf, "
            "direction, entry_price, exit_price, result, reason "
            "FROM signal_events ORDER BY signal_id, event_id"
        )
        rows = connection.execute(query).fetchall()

    trades: list[dict] = []
    rejected = 0
    unpriced: set[str] = set()
    latest_event: dict[int, sqlite3.Row] = {}
    for row in rows:
        signal_id = _integer(row["signal_id"], positive=True)
        event_id = _integer(row["event_id"], positive=True)
        if signal_id is None or event_id is None:
            rejected += 1
            continue
        previous = latest_event.get(signal_id)
        if previous is None:
            latest_event[signal_id] = row
            continue
        previous_id = _integer(previous["event_id"], positive=True)
        if previous_id is None or event_id > previous_id:
            latest_event[signal_id] = row

    for row in latest_event.values():
        event_ts = _integer(row["event_ts"])
        if event_ts is None:
            rejected += 1
            continue
        if since is not None and event_ts < since:
            continue
        if until is not None and event_ts >= until:
            continue
        bot = str(row["bot"] or "")
        if bot_list and bot not in bot_list:
            continue
        if str(row["event_type"] or "") != "SIGNAL_EVALUATED":
            continue
        symbol = str(row["symbol"] or "")
        direction = str(row["direction"] or "")
        result = str(row["result"] or "")
        if result == "NO_DATA":
            continue
        entry = _finite(row["entry_price"])
        exit_price = _finite(row["exit_price"])
        signal_id = _integer(row["signal_id"], positive=True)
        if signal_id is None:
            continue
        if (
            not symbol
            or direction not in {"CALL", "PUT"}
            or result not in RESOLVED_RESULTS
            or entry is None
            or exit_price is None
            or entry <= 0
            or exit_price <= 0
            or not _validate_outcome(direction, entry, exit_price, result)
        ):
            rejected += 1
            continue
        cost = _cost_for(costs, symbol)
        if cost is None:
            unpriced.add(symbol)
            continue
        spread_price, commission_bps = cost
        gross = (
            (exit_price - entry) if direction == "CALL" else (entry - exit_price)
        ) / entry * 100.0
        spread_cost = spread_price / entry * 100.0
        commission_cost = commission_bps / 100.0
        net = gross - spread_cost - commission_cost
        if not all(
            math.isfinite(value)
            for value in (gross, spread_cost, commission_cost, net)
        ):
            rejected += 1
            continue
        trades.append({
            "signal_id": signal_id,
            "event_ts": event_ts,
            "bot": str(row["bot"] or ""),
            "symbol": symbol,
            "tf": str(row["tf"] or ""),
            "direction": direction,
            "result": result,
            "gross_return_pct": gross,
            "spread_cost_pct": spread_cost,
            "commission_cost_pct": commission_cost,
            "net_return_pct": net,
        })

    trades.sort(key=lambda trade: (int(trade["event_ts"]), int(trade["signal_id"])))
    overall = _summary(trades)
    by_bot: dict[str, dict] = {}
    by_symbol: dict[str, dict] = {}
    by_timeframe: dict[str, dict] = {}
    for group_name, field, destination in (
        ("bot", "bot", by_bot),
        ("symbol", "symbol", by_symbol),
        ("timeframe", "tf", by_timeframe),
    ):
        del group_name
        grouped: dict[str, list[dict]] = {}
        for trade in trades:
            grouped.setdefault(str(trade[field]), []).append(trade)
        for name, rows in sorted(grouped.items()):
            destination[name] = _summary(rows)

    return {
        "method": "equal_notional_signal_proxy",
        "not_a_backtest": True,
        "not_broker_execution": True,
        "trades_considered": len(trades),
        "rejected_rows": rejected,
        "unpriced_symbols": sorted(unpriced),
        "costs_complete": rejected == 0 and not unpriced,
        "since": since,
        "until": until,
        "bots": list(bot_list),
        "overall": overall,
        "by_bot": by_bot,
        "by_symbol": by_symbol,
        "by_timeframe": by_timeframe,
    }


def write_report(
    report: dict,
    output_path: str | Path,
    *,
    db_path: str | Path | None = None,
    overwrite: bool = False,
) -> None:
    output = Path(output_path).expanduser().absolute()
    if db_path is not None:
        database = Path(db_path).expanduser().resolve()
        canonical_output = output.parent.resolve() / output.name
        if database == canonical_output:
            raise ValueError("output path must differ from database path")
        protected = {
            database,
            Path(str(database) + "-journal"),
            Path(str(database) + "-wal"),
            Path(str(database) + "-shm"),
        }
        if canonical_output in protected:
            raise ValueError("output path must not replace a SQLite database or sidecar")
    if output.exists() and not overwrite:
        raise FileExistsError("output already exists; pass overwrite=True to replace it")
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.", suffix=".tmp", dir=str(output.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(
                report,
                handle,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if output.exists() and not overwrite:
            raise FileExistsError("output already exists; pass overwrite=True to replace it")
        if overwrite:
            os.replace(temporary, output)
        else:
            try:
                os.link(temporary, output)
            except AttributeError:
                if os.name == "nt":
                    # Same-volume rename is atomic on Windows and refuses to
                    # overwrite an existing destination (unlike os.replace).
                    try:
                        os.rename(temporary, output)
                    except FileExistsError:
                        raise FileExistsError("output already exists") from None
                else:
                    # Some Android/Python builds omit hard-link support. Reserve
                    # the destination exclusively before replacing the
                    # placeholder with the fully flushed temporary file.
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                    reserve_fd = os.open(output, flags, 0o600)
                    try:
                        os.replace(temporary, output)
                    except Exception:
                        try:
                            reserved = os.fstat(reserve_fd)
                            current = os.stat(output, follow_symlinks=False)
                            if (reserved.st_dev, reserved.st_ino) == (current.st_dev, current.st_ino):
                                os.unlink(output)
                        except OSError:
                            pass
                        raise
                    finally:
                        os.close(reserve_fd)
            except FileExistsError:
                raise FileExistsError("output already exists") from None
            else:
                temporary.unlink(missing_ok=True)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate an append-only signal ledger offline. Output is a signal "
            "proxy, not a backtest or broker execution report."
        )
    )
    parser.add_argument("--db", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--costs-json", default="{}")
    parser.add_argument("--costs-file")
    parser.add_argument("--bot", action="append", default=[])
    parser.add_argument("--since", type=int)
    parser.add_argument("--until", type=int)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    try:
        raw_costs = args.costs_json
        if args.costs_file:
            raw_costs = Path(args.costs_file).read_text(encoding="utf-8")
        def reject_constant(value: str) -> None:
            raise ValueError(f"non-finite JSON number is not allowed: {value}")

        costs = json.loads(raw_costs, parse_constant=reject_constant)
        report = evaluate_signal_ledger(
            args.db, costs, bots=args.bot, since=args.since, until=args.until
        )
        write_report(
            report, args.output, db_path=args.db, overwrite=args.overwrite
        )
    except (OSError, sqlite3.Error, json.JSONDecodeError, ValueError, FileExistsError) as exc:
        parser.error(str(exc))
    print(
        "Evaluated "
        f"{report['trades_considered']} resolved signal rows "
        f"to {args.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
