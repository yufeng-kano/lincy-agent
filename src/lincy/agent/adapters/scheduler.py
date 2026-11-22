"""Scheduler channel adapter: heartbeat and scheduled wake-up messages.

On startup, clears old system heartbeats from pending/ and seeds a delayed
one. After each heartbeat turn completes, AgentCore._process_inbound
auto-creates the next one with a random delay.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ..heartbeat import apply_quiet_hours, make_heartbeat_message, random_delay
from ..schema import InboundMessage, OutboundMessage
from ...timezone_utils import now as tz_now

if TYPE_CHECKING:
    from ..core import AgentCore

logger = logging.getLogger(__name__)

def make_upgrade_notice_message(
    *,
    content: str,
    not_before=None,
) -> InboundMessage:
    """Create a one-shot system message carrying kernel upgrade notes."""
    return InboundMessage(
        channel="system",
        content=content,
        priority=5,
        sender="system",
        metadata={
            "system": True,
            "upgrade_notice": True,
        },
        not_before=not_before,
    )


class SchedulerAdapter:
    """System channel adapter for heartbeat and scheduled actions.

    Thin adapter: ``start()`` seeds the queue with a delayed heartbeat. The
    recurring logic lives in ``AgentCore._process_inbound``.
    """

    channel_name = "system"
    priority = 5

    def __init__(
        self,
        *,
        interval: str = "2h-5h",
        upgrade_message: str = "",
        quiet_windows: list[tuple] | None = None,
    ) -> None:
        self.interval = interval
        self._upgrade_message = upgrade_message
        self._quiet_windows = quiet_windows or []

    def start(self, agent: AgentCore) -> None:
        """Seed the recurring heartbeat chain.

        Preserves a still-future pending heartbeat across restart: clearing
        and reseeding it could leave a gap longer than the prompt-cache TTL.
        """
        q = agent._queue
        if q is None:
            return

        # Scan pending system messages from previous run.
        system_pending = [
            (fp, msg) for fp, msg in q.scan_pending(channel="system")
            if msg.metadata.get("system")
        ]

        now = tz_now()
        if self._upgrade_message:
            upgrade_at = self._apply_quiet_hours(now)
            agent.enqueue(
                make_upgrade_notice_message(
                    content=self._upgrade_message,
                    not_before=upgrade_at if upgrade_at > now else None,
                )
            )
            if upgrade_at > now:
                logger.info("Upgrade notice deferred to %s", upgrade_at.isoformat())
            else:
                logger.info("Upgrade notice enqueued")

        if any(
            msg.metadata.get("recurring")
            and msg.not_before
            and msg.not_before > now
            and msg.metadata.get("recur_spec") == self.interval
            for _, msg in system_pending
        ):
            logger.info(
                "Preserved %d pending system message(s) from previous run",
                len(system_pending),
            )
            return

        # Clear stale system messages from previous run.
        for filepath, _ in system_pending:
            q.remove_pending(filepath)
        if system_pending:
            logger.info("Cleared %d old system heartbeat(s)", len(system_pending))

        next_time = self._apply_quiet_hours(tz_now() + random_delay(self.interval))
        agent.enqueue(make_heartbeat_message(not_before=next_time, interval_spec=self.interval))
        logger.info("Seeded delayed heartbeat")

    def _apply_quiet_hours(self, dt):
        return apply_quiet_hours(dt, self._quiet_windows)

    def send(self, message: OutboundMessage) -> None:
        """No-op: system channel does not send outbound messages."""

    def on_turn_start(self, channel: str) -> None:
        pass

    def on_turn_complete(self) -> None:
        pass

    def stop(self) -> None:
        pass
