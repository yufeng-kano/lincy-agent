"""A recall running on its own thread, ahead of the turn that needs it."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future


class RecallPrefetch:
    """Handle for one running recall: wait for it, or cancel it.

    Runs on a daemon thread because executor threads are joined at interpreter
    exit, which would hold up a restart for a search nobody will read.
    """

    def __init__(
        self, run: Callable[[threading.Event], str | None], *, conversation_length: int,
    ) -> None:
        # Entries in the conversation when the run started; a different length
        # at turn start means another turn ran in between.
        self.conversation_length = conversation_length
        self._cancelled = threading.Event()
        self._future: Future[str | None] = Future()
        threading.Thread(
            target=self._run, args=(run,), name="recall-prefetch", daemon=True,
        ).start()

    def _run(self, run: Callable[[threading.Event], str | None]) -> None:
        try:
            self._future.set_result(run(self._cancelled))
        except Exception as exc:
            self._future.set_exception(exc)

    def cancel(self) -> None:
        """Ask the run to stop at its next round; its result is not used."""
        self._cancelled.set()

    def result(self) -> str | None:
        """Block until the run ends; raises whatever the run raised."""
        return self._future.result()
