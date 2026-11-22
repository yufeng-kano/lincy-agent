"""Task list formatting: where the description is and is not shown."""

from types import SimpleNamespace

from lincy.agent.core import AgentCore
from lincy.agent.schema import InboundMessage
from lincy.agent.task_store import TaskStore


def _store(tmp_path):
    store = TaskStore(tmp_path)
    pending = store.create(title="Call the clinic", description="Ask about\nthe refill")
    done = store.create(title="Old errand", description="finished long ago")
    store.complete(done.id)
    return store, pending, done


def test_list_shows_description_of_pending_tasks_only(tmp_path):
    store, pending, done = _store(tmp_path)

    text = store.format_task_list(store.list_all(), with_description=True)

    assert f"- [{pending.id}] Call the clinic" in text
    assert "  Ask about\n  the refill" in text
    assert "finished long ago" not in text


def test_heartbeat_block_stays_compact(tmp_path):
    store, _, _ = _store(tmp_path)

    assert "Ask about" not in store.format_task_list(store.list_pending())


def _core(store):
    core = AgentCore.__new__(AgentCore)
    core.task_store = store
    return core


def test_task_due_wakeup_carries_the_current_description(tmp_path):
    store, pending, _ = _store(tmp_path)
    # Edited after the wake-up message was queued.
    store.update(pending.id, description="Ask about the new dose")
    msg = InboundMessage(
        channel="system", content="[TASK DUE]", priority=3, sender="system",
        metadata={"task_id": pending.id, "task_due": True},
    )

    content = _core(store)._inject_task_context(msg, msg.content)

    assert "Description:\n  Ask about the new dose" in content
    assert content.index("Description:") < content.index("## Tasks (1)")


def test_stale_wakeup_of_a_completed_task_carries_no_description(tmp_path):
    store, _, done = _store(tmp_path)
    msg = InboundMessage(
        channel="system", content="[TASK DUE]", priority=3, sender="system",
        metadata={"task_id": done.id, "task_due": True},
    )

    assert "Description:" not in _core(store)._inject_task_context(msg, msg.content)


def test_heartbeat_gets_the_list_without_descriptions(tmp_path):
    store, _, _ = _store(tmp_path)
    msg = SimpleNamespace(metadata={"system": True, "recurring": True})

    content = _core(store)._inject_task_context(msg, "[HEARTBEAT]")

    assert "## Tasks (1)" in content
    assert "Ask about" not in content
