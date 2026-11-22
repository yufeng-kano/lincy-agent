"""Queue-backed background task dispatch."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any


def dispatch_background_task(
    queue: Any,
    slots: threading.BoundedSemaphore,
    run_fn: Callable[[], Any],
    format_fn: Callable[[Any | None, Exception | None], Any],
) -> bool:
    """Run *run_fn* in a thread and put its formatted result on *queue*.

    Returns False without starting anything when no concurrency slot is free.
    """
    if not slots.acquire(blocking=False):
        return False

    def run() -> None:
        try:
            queue.put(format_fn(run_fn(), None))
        except Exception as exc:
            queue.put(format_fn(None, exc))
        finally:
            slots.release()

    thread = threading.Thread(target=run, daemon=True)
    try:
        thread.start()
    except Exception:
        slots.release()
        raise
    return True
