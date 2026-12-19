"""Standalone-safe primitives for deterministic SQLite and durable delivery.

This module does not create connections, threads, tasks, or network requests
at import time. Engines must explicitly invoke these primitives.
"""
from __future__ import annotations

import asyncio
from contextlib import closing, contextmanager
from typing import Callable, Iterator, TypeVar

T = TypeVar("T")


@contextmanager
def managed_connection(connect: Callable[[], T]) -> Iterator[T]:
    """Commit on success, roll back on error, close on every exit path.

    The sqlite3 connection context manager only manages a transaction. Its
    __exit__ does not close the connection, hence the outer closing context.
    """
    with closing(connect()) as connection:
        with connection:
            yield connection


class SignalPersistenceError(RuntimeError):
    """Safe-to-display exception whose message contains no provider secrets."""


async def persist_before_delivery(
    recorder: Callable[..., bool],
    delivery: Callable[[], object],
    *record_args: object,
) -> object:
    """Deliver only after the recorder confirms a durable commit.

    The recorder must return True *after* the SQLite transaction commits.
    Legacy recorders that return None are deliberately rejected: None is also
    returned by paths that skip recording, so it is not proof of persistence.
    """
    try:
        persisted = await asyncio.to_thread(recorder, *record_args)
    except Exception as exc:
        raise SignalPersistenceError("Signal persistence failed; delivery blocked") from None
    if persisted is not True:
        raise SignalPersistenceError("Signal persistence not confirmed; delivery blocked")
    return await delivery()
