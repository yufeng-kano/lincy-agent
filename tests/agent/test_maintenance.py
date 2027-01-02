"""Tests for daily maintenance scheduling and its queue consumer."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from lincy.agent import maintenance
from lincy.agent.core import AgentCore
from lincy.agent.maintenance import MaintenanceScheduler
from lincy.agent.queue import PersistentPriorityQueue
from lincy.agent.schema import MaintenanceSentinel, ShutdownSentinel
from lincy.core.schema import MaintenanceConfig

_START = datetime(2026, 10, 6, 3, 0, tzinfo=timezone(timedelta(hours=8)))


@pytest.fixture
def clock(monkeypatch):
    """Settable wall clock for the maintenance module."""
    state = SimpleNamespace(now=_START)

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return state.now

    monkeypatch.setattr(maintenance, "datetime", FakeDatetime)
    return state


def _run_core(monkeypatch, queue, on_maintenance):
    """Drain the queue through AgentCore.run() with stub maintenance."""
    real_get = queue.get
    # Shut down only once the queue is empty: a queued shutdown would count as
    # pending inbound and keep the maintenance branch from running.
    monkeypatch.setattr(
        queue,
        "get",
        lambda: (ShutdownSentinel(graceful=False), None) if queue._mem.empty() else real_get(),
    )
    monkeypatch.setattr(MaintenanceScheduler, "start", lambda self: None)
    core = AgentCore.__new__(AgentCore)
    core._queue = queue
    core.adapters = {}
    core.config = SimpleNamespace(maintenance=MaintenanceConfig())
    core._maintenance_scheduler = None
    monkeypatch.setattr(
        core, "_perform_maintenance", lambda: on_maintenance(core._maintenance_scheduler)
    )
    core.run()


def test_retry_queued_during_long_maintenance_is_dropped(tmp_path, monkeypatch, clock):
    queue = PersistentPriorityQueue(tmp_path / "q")
    queue.put(MaintenanceSentinel())
    runs = []

    def long_maintenance(scheduler):
        runs.append(clock.now)
        clock.now += timedelta(minutes=12)
        scheduler._loop_once()  # retry timer fires while this run is active
        scheduler.mark_done(_START.date())

    _run_core(monkeypatch, queue, long_maintenance)

    assert len(runs) == 1


def test_failed_maintenance_is_still_retried(tmp_path, monkeypatch, clock):
    queue = PersistentPriorityQueue(tmp_path / "q")
    queue.put(MaintenanceSentinel())
    runs = []

    def flaky_maintenance(scheduler):
        runs.append(clock.now)
        if len(runs) == 1:
            clock.now += timedelta(minutes=12)
            scheduler._loop_once()
            return
        scheduler.mark_done(_START.date())

    _run_core(monkeypatch, queue, flaky_maintenance)

    assert len(runs) == 2


def test_completed_today_resets_next_day_and_ignores_skipped_window(tmp_path, clock):
    scheduler = MaintenanceScheduler(
        PersistentPriorityQueue(tmp_path / "q"), MaintenanceConfig()
    )
    clock.now = _START.replace(hour=6)
    assert not scheduler._loop_once()  # window passed without a run
    assert not scheduler.completed_today()

    scheduler.mark_done(_START.date())
    assert scheduler.completed_today()

    clock.now = _START + timedelta(days=1)
    assert not scheduler.completed_today()
    assert scheduler._loop_once()


def test_run_finishing_after_midnight_keeps_next_day(tmp_path, clock):
    scheduler = MaintenanceScheduler(
        PersistentPriorityQueue(tmp_path / "q"), MaintenanceConfig()
    )
    assert scheduler._loop_once()
    clock.now = _START.replace(hour=0) + timedelta(days=1)
    assert not scheduler._loop_once()  # new day, before the window

    scheduler.mark_done(_START.date())

    clock.now = _START + timedelta(days=1)
    assert not scheduler.completed_today()
    assert scheduler._loop_once()
