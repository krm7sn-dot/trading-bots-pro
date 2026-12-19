"""Bounded shutdown helpers for engine-owned asyncio tasks."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable


async def cancel_and_wait(
    tasks: Iterable[asyncio.Task],
    *,
    engine: str,
    timeout: float = 15.0,
    cancel: Iterable[asyncio.Task] | None = None,
) -> None:
    """Wait at most timeout seconds; cancel only explicitly designated tasks."""
    selected = tuple(task for task in tasks if task is not None)
    if not selected:
        return
    to_cancel = tuple(task for task in (cancel if cancel is not None else selected) if task is not None)
    for task in to_cancel:
        if not task.done():
            task.cancel()
    done, pending = await asyncio.wait(selected, timeout=timeout)
    for task in done:
        if task.cancelled():
            logging.debug("%s background task cancelled during shutdown: %s", engine, task.get_name())
            continue
        try:
            error = task.exception()
        except asyncio.CancelledError:
            logging.debug("%s background task cancelled during shutdown: %s", engine, task.get_name())
            continue
        if error is not None:
            logging.error(
                "%s background task failed during shutdown (%s)",
                engine, type(error).__name__,
            )
    for task in pending:
        logging.error(
            "%s background task did not stop within %.1f seconds: %s",
            engine, timeout, task.get_name(),
        )
        task.cancel()
