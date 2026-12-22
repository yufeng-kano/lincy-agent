"""Tests for Discord adapter behavior without a real gateway."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from lincy.agent.adapters.discord import DiscordAdapter
from lincy.agent.contact_map import ContactMap
from lincy.agent.discord_history import DiscordHistoryStore
from lincy.agent.schema import OutboundMessage
from lincy.core.schema import DiscordChannelConfig


class _FakeAgent:
    def __init__(self):
        self.enqueued = []
        self.recalls = []
        self.turn_context = None

    def enqueue(self, msg):
        self.enqueued.append(msg)

    def start_recall_prefetch(self, user_input, *, channel, sender, metadata):
        recall = MagicMock(user_input=user_input, channel=channel, sender=sender, metadata=metadata)
        self.recalls.append(recall)
        return recall


@dataclass
class _FakeGuild:
    id: int
    name: str


@dataclass
class _FakeUser:
    id: int
    name: str
    display_name: str | None = None
    global_name: str | None = None

    async def create_dm(self):
        return _FakeSendChannel(self.id, "dm")


class _FakeAttachment:
    def __init__(self, filename="img.png", content_type="image/png", data=b"img", url="https://x/y"):
        self.filename = filename
        self.content_type = content_type
        self.size = len(data)
        self.url = url
        self._data = data

    async def read(self):
        return self._data


class _FakeReference:
    def __init__(self, message_id=None, resolved=None):
        self.message_id = message_id
        self.resolved = resolved


class _FakeMessage:
    def __init__(
        self,
        *,
        message_id: int,
        channel,
        author,
        content: str,
        mentions=None,
        attachments=None,
        created_at=None,
        embeds=None,
        stickers=None,
        reference=None,
    ):
        self.id = message_id
        self.channel = channel
        self.author = author
        self.content = content
        self.mentions = mentions or []
        self.attachments = attachments or []
        self.created_at = created_at or datetime.now(timezone.utc)
        self.embeds = embeds or []
        self.stickers = stickers or []
        self.reference = reference


class _FakeInboundChannel:
    def __init__(self, channel_id: int, name: str, guild: _FakeGuild | None):
        self.id = channel_id
        self.name = name
        self.guild = guild


class _FakeSendChannel:
    def __init__(self, channel_id: int, name: str, guild: _FakeGuild | None = None):
        self.id = channel_id
        self.name = name
        self.guild = guild
        self.sent = []
        self._next_message_id = 1000

    async def send(self, content, **kwargs):
        self.sent.append((content, kwargs))
        msg_id = self._next_message_id
        self._next_message_id += 1
        return SimpleNamespace(
            id=msg_id,
            content=content,
            author=_FakeUser(id=999, name="agent", display_name="agent"),
            created_at=datetime.now(timezone.utc),
            channel=self,
        )

    def get_partial_message(self, message_id: int):
        return SimpleNamespace(id=message_id)

    async def typing(self):
        return None


def _make_adapter(tmp_path, **cfg_overrides):
    cfg = DiscordChannelConfig(**cfg_overrides)
    contact_map = ContactMap(tmp_path / "cache")
    history = DiscordHistoryStore(tmp_path / "cache")
    adapter = DiscordAdapter(
        token="token",
        contact_map=contact_map,
        config=cfg,
        history_store=history,
    )
    return adapter, contact_map, history


@pytest.mark.asyncio
class TestDiscordAdapterIngest:
    async def test_dm_respects_listen_dms_false(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path, listen_dms=False)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        ch = _FakeInboundChannel(1, "dm", None)
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="hi",
        )
        await adapter._handle_message(msg)

        assert history.read_events("1") == []
        assert adapter._agent.enqueued == []

    async def test_guild_mention_auto_registers_and_flushes_review(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        guild = _FakeGuild(7, "MyGuild")
        ch = _FakeInboundChannel(123, "general", guild)
        author = _FakeUser(id=1, name="alice", display_name="Alice")
        self_user = _FakeUser(id=999, name="agent")
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=author,
            content="@agent help",
            mentions=[self_user],
        )
        await adapter._handle_message(msg)

        entry = history.get_channel_entry("123")
        assert entry is not None
        assert entry["filter"] == "mention_only"
        assert entry["source"] == "auto_mention"
        assert entry["alias"] == "#general @ MyGuild"
        # Mention review is debounce-triggered; flush directly for deterministic test.
        adapter._flush_mention_review("123")
        assert len(adapter._agent.enqueued) == 1
        inbound = adapter._agent.enqueued[0]
        assert inbound.channel == "discord"
        assert inbound.sender == "#general @ MyGuild"
        assert inbound.metadata["source"] == "guild_mention_review"
        assert "[Message]" in inbound.content
        assert "@agent help" in inbound.content
        assert adapter._agent.recalls == []

    async def test_dm_recall_runs_during_the_debounce_and_follows_the_buffer(self, tmp_path):
        adapter, _, _ = _make_adapter(tmp_path)
        agent = adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"
        ch = _FakeInboundChannel(1, "dm", None)
        author = _FakeUser(id=1, name="alice", display_name="Alice")

        def message(message_id, content):
            return _FakeMessage(message_id=message_id, channel=ch, author=author, content=content)

        await adapter._handle_message(message(10, "did I eat"))
        assert agent.enqueued == []
        assert agent.recalls[0].user_input == "[Message]\ndid I eat"
        assert (agent.recalls[0].channel, agent.recalls[0].sender) == ("discord", "Alice")

        await adapter._handle_message(message(11, "yesterday"))
        await adapter._handle_message_edit(message(11, "on Monday"))
        assert [r.user_input for r in agent.recalls[1:]] == [
            "[Message]\ndid I eat\n[Message]\nyesterday",
            "[Message]\ndid I eat\n[Message]\non Monday",
        ]
        assert [r.cancel.called for r in agent.recalls] == [True, True, False]

        adapter._flush_dm_buffer("1")
        inbound = agent.enqueued[0]
        assert inbound.recall_prefetch is agent.recalls[2]
        assert inbound.content == agent.recalls[2].user_input

    async def test_hard_allowlist_blocks_unlisted_channel(self, tmp_path):
        adapter, _, history = _make_adapter(
            tmp_path,
            listen_channels=[{"channel_id": "777", "filter": "mention_only"}],
        )
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"
        adapter._hard_allowlist_filters = {"777": "mention_only"}

        guild = _FakeGuild(7, "MyGuild")
        ch = _FakeInboundChannel(123, "general", guild)
        self_user = _FakeUser(id=999, name="agent")
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="@agent help",
            mentions=[self_user],
        )
        await adapter._handle_message(msg)
        assert history.get_channel_entry("123") is None

    async def test_dm_typing_resets_timer(self, tmp_path):
        adapter, _, _ = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        ch = _FakeInboundChannel(1, "dm", None)
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="hi",
        )
        await adapter._handle_message(msg)
        old_handle = adapter._timers["dm:1"]
        adapter._handle_typing("1", "1")
        new_handle = adapter._timers["dm:1"]
        assert new_handle is not old_handle
        old_handle.cancel()
        new_handle.cancel()
        adapter._timers.clear()

    async def test_dm_burst_extends_debounce_delay(self, tmp_path):
        adapter, _, _ = _make_adapter(
            tmp_path,
            debounce_seconds=5,
            max_wait_seconds=30,
            dm_debounce_seconds=5,
            dm_max_wait_seconds=30,
            dm_typing_quiet_seconds=5,
        )
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        ch = _FakeInboundChannel(1, "dm", None)
        author = _FakeUser(id=1, name="alice", display_name="Alice")
        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=ch, author=author, content="hi")
        )
        h1 = adapter._timers["dm:1"]
        d1 = h1.when() - adapter._loop.time()

        await adapter._handle_message(
            _FakeMessage(message_id=11, channel=ch, author=author, content="and")
        )
        h2 = adapter._timers["dm:1"]
        d2 = h2.when() - adapter._loop.time()

        assert d2 > d1 + 0.5
        h1.cancel()
        h2.cancel()
        adapter._timers.clear()

    async def test_dm_debounce_respects_max_wait_cap(self, tmp_path):
        adapter, _, _ = _make_adapter(
            tmp_path,
            debounce_seconds=5,
            max_wait_seconds=30,
            dm_debounce_seconds=5,
            dm_max_wait_seconds=6,
            dm_typing_quiet_seconds=5,
        )
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        ch = _FakeInboundChannel(1, "dm", None)
        author = _FakeUser(id=1, name="alice", display_name="Alice")
        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=ch, author=author, content="hi")
        )
        buf = adapter._dm_buffers["1"]
        buf.first_seen_monotonic = adapter._loop.time() - 5.7
        adapter._reset_timer("dm:1", adapter._flush_dm_buffer, "1")
        handle = adapter._timers["dm:1"]
        delay = handle.when() - adapter._loop.time()
        assert 0 <= delay <= 0.5
        handle.cancel()
        adapter._timers.clear()

    async def test_dm_image_only_gets_extra_wait_without_typing(self, tmp_path):
        adapter, _, _ = _make_adapter(
            tmp_path,
            dm_debounce_seconds=5,
            dm_max_wait_seconds=30,
            dm_typing_quiet_seconds=5,
        )
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()

        buf = adapter._dm_buffers["1"] = adapter._dm_buffers.get("1") or None  # type: ignore[assignment]
        if buf is None:
            from lincy.agent.adapters.discord import _DebounceBuffer  # local import for test
            buf = _DebounceBuffer(first_seen_monotonic=adapter._loop.time())
            adapter._dm_buffers["1"] = buf
        buf.messages.append(
            {
                "raw_content": "",
                "attachments": [{"filename": "img.png"}],
            }
        )
        buf.last_message_monotonic = adapter._loop.time()

        delay = adapter._compute_dm_flush_delay(buf)
        assert delay >= 7.5
        assert delay <= 8.5

    async def test_non_image_attachment_downloads_and_surfaces_local_path(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        ch = _FakeInboundChannel(1, "dm", None)
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="",
            attachments=[_FakeAttachment(filename="note.txt", content_type="text/plain", data=b"hello")],
        )

        await adapter._handle_message(msg)
        adapter._flush_dm_buffer("1")

        assert len(adapter._agent.enqueued) == 1
        inbound = adapter._agent.enqueued[0]
        assert "[Message]" in inbound.content
        assert "[Attachments]" in inbound.content
        assert "- note.txt (text/plain) -> " in inbound.content

        events = history.read_events("1")
        local_path = events[0]["attachments"][0]["local_path"]
        assert local_path is not None
        assert Path(local_path).read_bytes() == b"hello"

    async def test_attachment_url_is_included_when_download_fails(self, tmp_path):
        adapter, _, _ = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"
        adapter._download_attachment = AsyncMock(return_value=None)  # type: ignore[method-assign]

        ch = _FakeInboundChannel(1, "dm", None)
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="",
            attachments=[_FakeAttachment(filename="note.txt", content_type="text/plain", data=b"hello")],
        )

        await adapter._handle_message(msg)
        adapter._flush_dm_buffer("1")

        assert len(adapter._agent.enqueued) == 1
        inbound = adapter._agent.enqueued[0]
        assert "url: https://x/y" in inbound.content

    async def test_image_attachment_still_downloads_when_auto_read_disabled(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path, auto_read_images=False)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        ch = _FakeInboundChannel(1, "dm", None)
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="",
            attachments=[_FakeAttachment(filename="img.png", content_type="image/png", data=b"png")],
        )

        await adapter._handle_message(msg)
        adapter._flush_dm_buffer("1")

        assert len(adapter._agent.enqueued) == 1
        inbound = adapter._agent.enqueued[0]
        assert "- img.png (image/png) -> " in inbound.content
        assert "image_summary:" not in inbound.content

        events = history.read_events("1")
        assert events[0]["attachments"][0]["local_path"] is not None

    async def test_large_attachment_is_not_downloaded_but_keeps_url(self, tmp_path):
        adapter, _, _ = _make_adapter(tmp_path, auto_download_attachment_max_mb=1)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        ch = _FakeInboundChannel(1, "dm", None)
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="",
            attachments=[_FakeAttachment(filename="large.bin", content_type="application/octet-stream", data=b"x" * (2 * 1024 * 1024))],
        )

        await adapter._handle_message(msg)
        adapter._flush_dm_buffer("1")

        assert len(adapter._agent.enqueued) == 1
        inbound = adapter._agent.enqueued[0]
        assert "- large.bin (application/octet-stream) [too large, not downloaded]" in inbound.content
        assert "url: https://x/y" in inbound.content

    async def test_dm_flush_includes_reply_preview_context(self, tmp_path):
        adapter, _, _ = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        ch = _FakeInboundChannel(1, "dm", None)
        ref_author = _FakeUser(id=2, name="lincy", display_name="Lincy")
        resolved_ref = _FakeMessage(
            message_id=9,
            channel=ch,
            author=ref_author,
            content="上一句內容",
        )
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="這句是回覆",
            reference=_FakeReference(message_id=9, resolved=resolved_ref),
        )

        await adapter._handle_message(msg)
        adapter._flush_dm_buffer("1")

        assert len(adapter._agent.enqueued) == 1
        inbound = adapter._agent.enqueued[0]
        assert "[Message]" in inbound.content
        assert "這句是回覆" in inbound.content
        assert "[Reply To]" in inbound.content
        assert "message_id: 9" in inbound.content
        assert "author: Lincy" in inbound.content
        assert "preview: 上一句內容" in inbound.content
        assert inbound.metadata["reply_to_message_id"] == "9"

    async def test_dm_flush_sender_uses_one_hop_alias_mapping(self, tmp_path):
        adapter, contact_map, _ = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        contact_map.update("discord", "1", "idksilver")
        contact_map.update("discord", "idksilver", "毓峰")

        ch = _FakeInboundChannel(1, "dm", None)
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="idksilver", display_name="idksilver"),
            content="hello",
        )
        await adapter._handle_message(msg)
        adapter._flush_dm_buffer("1")

        assert len(adapter._agent.enqueued) == 1
        inbound = adapter._agent.enqueued[0]
        assert inbound.sender == "毓峰"

    async def test_periodic_review_enqueues_batch_for_filter_all(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"
        history.upsert_channel(
            channel_id="123",
            guild_id="7",
            guild_name="MyGuild",
            channel_name="general",
            alias="#general @ MyGuild",
            filter_mode="all",
            source="auto_mention",
            review_interval_seconds=1,
        )
        history.append_message_create(
            channel_id="123",
            event={
                "event_time": "2026-02-24T10:00:00+00:00",
                "message_id": "m1",
                "message_time": "2026-02-24T10:00:00+00:00",
                "author_id": "u1",
                "author_name": "alice",
                "author_display_name": "Alice",
                "raw_content": "hello",
                "embeds": [],
                "stickers": [],
                "attachments": [],
                "normalized_text": "hello",
                "reply_to_message_id": None,
                "reply_to_author_id": None,
                "reply_to_author_name": None,
                "reply_to_preview_text": None,
            },
        )
        adapter._run_periodic_review_tick()
        assert len(adapter._agent.enqueued) == 1
        assert adapter._agent.enqueued[0].metadata["source"] == "guild_review"

    async def test_periodic_review_skips_batch_of_own_messages(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._self_user_id = "999"
        _register_all_channel(history, review_interval_seconds=60)
        history.append_message_create(channel_id="123", event=_guild_event("1", "999", "my reply"))

        adapter._run_periodic_review_tick()

        assert adapter._agent.enqueued == []
        cursor = history.get_cursor("123")
        assert cursor["last_reviewed_seq"] == 1
        # Skipping must not start the 60s throttle, or the next human
        # message would wait a full interval for nothing.
        assert cursor["last_review_at"] is None

        history.append_message_create(channel_id="123", event=_guild_event("2", "u1", "nice"))
        adapter._run_periodic_review_tick()

        assert len(adapter._agent.enqueued) == 1
        assert "nice" in adapter._agent.enqueued[0].content
        assert "my reply" not in adapter._agent.enqueued[0].content

    async def test_periodic_review_keeps_own_messages_as_context(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._self_user_id = "999"
        _register_all_channel(history, review_interval_seconds=60)
        history.append_message_create(channel_id="123", event=_guild_event("1", "999", "my reply"))
        history.append_message_create(channel_id="123", event=_guild_event("2", "u1", "nice"))

        adapter._run_periodic_review_tick()

        assert len(adapter._agent.enqueued) == 1
        content = adapter._agent.enqueued[0].content
        assert "my reply" in content and "nice" in content

    async def test_periodic_review_does_not_read_history_when_idle(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._self_user_id = "999"
        _register_all_channel(history, review_interval_seconds=0)
        history.append_message_create(channel_id="123", event=_guild_event("1", "u1", "hello"))
        adapter._run_periodic_review_tick()
        assert len(adapter._agent.enqueued) == 1

        with patch.object(history, "read_events", wraps=history.read_events) as read_events:
            adapter._run_periodic_review_tick()
            adapter._run_periodic_review_tick()

        read_events.assert_not_called()
        assert len(adapter._agent.enqueued) == 1

    async def test_backfill_after_edit_does_not_replay_stored_messages(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._self_user_id = "999"
        _register_all_channel(history, review_interval_seconds=60)
        history.append_message_create(channel_id="123", event=_guild_event("100", "u1", "first"))
        history.append_message_create(channel_id="123", event=_guild_event("200", "u1", "second"))
        history.append_message_edit(channel_id="123", event=_guild_event("100", "u1", "first, edited"))

        guild = _FakeGuild(7, "MyGuild")
        channel = _FakeInboundChannel(123, "general", guild)
        author = _FakeUser(id=1, name="u1")
        server_messages = [
            _FakeMessage(message_id=100, channel=channel, author=author, content="first, edited"),
            _FakeMessage(message_id=200, channel=channel, author=author, content="second"),
        ]

        async def history_fn(*, after, limit):
            for msg in server_messages:
                if msg.id > after.id:
                    yield msg

        channel.history = history_fn
        adapter._client = SimpleNamespace(get_channel=lambda cid: channel if cid == 123 else None)

        await adapter._backfill_missed_messages()

        creates = [e for e in history.read_events("123") if e["event_type"] == "message_create"]
        assert [e["message_id"] for e in creates] == ["100", "200"]

    async def test_backfilled_dms_share_one_recall(self, tmp_path):
        adapter, _, _ = _make_adapter(tmp_path)
        agent = adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"
        channel = _FakeInboundChannel(1, "dm", None)
        author = _FakeUser(id=1, name="alice", display_name="Alice")
        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=channel, author=author, content="before the outage"),
        )
        adapter._flush_dm_buffer("1")
        agent.recalls.clear()

        async def history_fn(*, after, limit):
            for message_id, content in ((11, "one"), (12, "two"), (13, "three")):
                yield _FakeMessage(message_id=message_id, channel=channel, author=author, content=content)

        channel.history = history_fn
        adapter._client = SimpleNamespace(get_channel=lambda cid: channel if cid == 1 else None)

        await adapter._backfill_missed_messages()
        adapter._flush_dm_buffer("1")

        assert [r.user_input for r in agent.recalls] == ["[Message]\none\n[Message]\ntwo\n[Message]\nthree"]
        assert agent.enqueued[-1].recall_prefetch is agent.recalls[0]

    async def test_backfill_skips_stored_messages_behind_an_old_cursor(self, tmp_path):
        # cursors.json written by older code can point behind stored messages.
        _, _, history = _make_adapter(tmp_path)
        _register_all_channel(history, review_interval_seconds=60)
        history.append_message_create(channel_id="123", event=_guild_event("100", "u1", "first"))
        history.append_message_create(channel_id="123", event=_guild_event("200", "u1", "second"))
        cursors_path = history.base_dir / "cursors.json"
        cursors = json.loads(cursors_path.read_text(encoding="utf-8"))
        cursors["123"]["last_seen_message_id"] = "100"
        cursors_path.write_text(json.dumps(cursors), encoding="utf-8")

        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._self_user_id = "999"
        guild = _FakeGuild(7, "MyGuild")
        channel = _FakeInboundChannel(123, "general", guild)
        author = _FakeUser(id=1, name="u1")
        server_messages = [
            _FakeMessage(message_id=200, channel=channel, author=author, content="second"),
            _FakeMessage(message_id=300, channel=channel, author=author, content="third"),
        ]

        async def history_fn(*, after, limit):
            for msg in server_messages:
                if msg.id > after.id:
                    yield msg

        channel.history = history_fn
        adapter._client = SimpleNamespace(get_channel=lambda cid: channel if cid == 123 else None)

        await adapter._backfill_missed_messages()

        creates = [e for e in history.read_events("123") if e["event_type"] == "message_create"]
        assert [e["message_id"] for e in creates] == ["100", "200", "300"]

    async def test_periodic_review_waits_for_own_user_id(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        _register_all_channel(history, review_interval_seconds=60)
        history.append_message_create(channel_id="123", event=_guild_event("1", "999", "my reply"))

        adapter._run_periodic_review_tick()
        assert adapter._agent.enqueued == []
        assert history.get_cursor("123")["last_reviewed_seq"] == 0

        adapter._self_user_id = "999"
        adapter._run_periodic_review_tick()
        assert adapter._agent.enqueued == []
        assert history.get_cursor("123")["last_reviewed_seq"] == 1

    async def test_periodic_review_moves_past_lost_history_line(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._self_user_id = "999"
        _register_all_channel(history, review_interval_seconds=0)
        history.append_message_create(channel_id="123", event=_guild_event("1", "u1", "hello"))
        # A partial write leaves a line that cannot be parsed.
        (history.history_dir / "123.jsonl").write_text('{"seq": 1, "message_id": "1"\n', encoding="utf-8")

        adapter._run_periodic_review_tick()
        assert adapter._agent.enqueued == []
        assert history.get_cursor("123")["last_reviewed_seq"] == 1

        with patch.object(history, "read_events", wraps=history.read_events) as read_events:
            adapter._run_periodic_review_tick()
        read_events.assert_not_called()


def _register_all_channel(history, *, review_interval_seconds):
    history.upsert_channel(
        channel_id="123",
        guild_id="7",
        guild_name="MyGuild",
        channel_name="general",
        alias="#general @ MyGuild",
        filter_mode="all",
        source="auto_mention",
        review_interval_seconds=review_interval_seconds,
    )


def _guild_event(message_id, author_id, text):
    return {
        "event_time": "2026-02-24T10:00:00+00:00",
        "message_id": message_id,
        "message_time": "2026-02-24T10:00:00+00:00",
        "author_id": author_id,
        "author_name": author_id,
        "author_display_name": author_id,
        "raw_content": text,
        "embeds": [],
        "stickers": [],
        "attachments": [],
        "normalized_text": text,
        "reply_to_message_id": None,
        "reply_to_author_id": None,
        "reply_to_author_name": None,
        "reply_to_preview_text": None,
    }


class _FakeHistoryChannel(_FakeInboundChannel):
    """Guild channel whose REST history() serves earlier messages."""

    def __init__(self, channel_id, name, guild, *, fail=False):
        super().__init__(channel_id, name, guild)
        self.server_messages = []
        self.history_calls = 0
        self._fail = fail

    async def history(self, *, before, limit):
        self.history_calls += 1
        if self._fail:
            raise RuntimeError("REST down")
        older = [m for m in self.server_messages if m.id < before.id]
        for msg in sorted(older, key=lambda m: m.id, reverse=True)[:limit]:
            yield msg


def _at(minute):
    return datetime(2026, 11, 2, 12, minute, tzinfo=timezone.utc)


_SELF = _FakeUser(id=999, name="agent", display_name="Lincy")
_ALICE = _FakeUser(id=1, name="alice", display_name="Alice")
_BOB = _FakeUser(id=2, name="bob", display_name="Bob")
_SPAMMER = _FakeUser(id=666, name="spam", display_name="Spam")


def _creates(history, channel_id):
    return [e["message_id"] for e in history.read_events(channel_id) if e["event_type"] == "message_create"]


@pytest.mark.asyncio
class TestDiscordListenFilters:
    def _adapter(self, tmp_path, **cfg):
        adapter, _, history = _make_adapter(tmp_path, **cfg)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"
        return adapter, history

    def _register(self, history, filter_mode, channel_id="123"):
        history.upsert_channel(
            channel_id=channel_id,
            guild_id="7",
            guild_name="MyGuild",
            channel_name="general",
            alias="#general @ MyGuild",
            filter_mode=filter_mode,
            source="auto_mention",
            review_interval_seconds=0,
        )

    async def test_first_tag_listens_to_tags_only(self, tmp_path):
        adapter, history = self._adapter(tmp_path)
        ch = _FakeInboundChannel(123, "general", _FakeGuild(7, "MyGuild"))

        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=ch, author=_ALICE, content="@agent hi", mentions=[_SELF])
        )
        await adapter._handle_message(
            _FakeMessage(message_id=11, channel=ch, author=_BOB, content="chatter")
        )

        assert history.get_channel_entry("123")["filter"] == "mention_only"
        assert _creates(history, "123") == ["10"]
        adapter._run_periodic_review_tick()
        assert adapter._agent.enqueued == []

    async def test_tag_stores_lead_up_before_the_tag(self, tmp_path):
        adapter, history = self._adapter(tmp_path, ignore_users=["666"])
        ch = _FakeHistoryChannel(123, "general", _FakeGuild(7, "MyGuild"))
        ch.server_messages = [
            _FakeMessage(
                message_id=5, channel=ch, author=_ALICE, content="look at this", created_at=_at(1),
                attachments=[_FakeAttachment(filename="pic.png", content_type="image/png")],
            ),
            _FakeMessage(message_id=6, channel=ch, author=_SPAMMER, content="spam", created_at=_at(2)),
            _FakeMessage(message_id=7, channel=ch, author=_SELF, content="my earlier note", created_at=_at(3)),
            _FakeMessage(message_id=8, channel=ch, author=_BOB, content="the one above", created_at=_at(4)),
        ]
        tag = _FakeMessage(
            message_id=10, channel=ch, author=_ALICE, content="@agent what is it?",
            mentions=[_SELF], created_at=_at(5),
        )

        await adapter._handle_message(tag)

        assert _creates(history, "123") == ["5", "7", "8", "10"]
        picture = history.read_events("123")[0]["attachments"][0]
        assert picture["local_path"]
        assert picture["needs_summary"] is False

        adapter._flush_mention_review("123")
        content = adapter._agent.enqueued[0].content
        assert content.index("look at this") < content.index("the one above") < content.index("@agent what is it?")
        assert "spam" not in content

    async def test_next_tag_does_not_store_lead_up_twice(self, tmp_path):
        adapter, history = self._adapter(tmp_path)
        ch = _FakeHistoryChannel(123, "general", _FakeGuild(7, "MyGuild"))
        first = _FakeMessage(message_id=10, channel=ch, author=_ALICE, content="@agent a", mentions=[_SELF], created_at=_at(2))
        ch.server_messages = [
            _FakeMessage(message_id=8, channel=ch, author=_BOB, content="before", created_at=_at(1)),
            first,
            _FakeMessage(message_id=11, channel=ch, author=_BOB, content="between", created_at=_at(3)),
        ]
        await adapter._handle_message(first)
        second = _FakeMessage(message_id=12, channel=ch, author=_ALICE, content="@agent b", mentions=[_SELF], created_at=_at(4))
        await adapter._handle_message(second)

        assert _creates(history, "123") == ["8", "10", "11", "12"]

    async def test_tag_in_all_channel_fetches_nothing(self, tmp_path):
        adapter, history = self._adapter(tmp_path)
        self._register(history, "all")
        ch = _FakeHistoryChannel(123, "general", _FakeGuild(7, "MyGuild"))

        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=ch, author=_ALICE, content="@agent hi", mentions=[_SELF])
        )

        assert ch.history_calls == 0
        assert _creates(history, "123") == ["10"]

    async def test_lead_up_fetch_failure_still_stores_the_tag(self, tmp_path):
        adapter, history = self._adapter(tmp_path)
        ch = _FakeHistoryChannel(123, "general", _FakeGuild(7, "MyGuild"), fail=True)

        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=ch, author=_ALICE, content="@agent hi", mentions=[_SELF])
        )

        assert ch.history_calls == 1
        assert _creates(history, "123") == ["10"]

    async def test_lead_up_fetch_can_be_turned_off(self, tmp_path):
        adapter, history = self._adapter(tmp_path, mention_context_messages=0)
        ch = _FakeHistoryChannel(123, "general", _FakeGuild(7, "MyGuild"))
        ch.server_messages = [_FakeMessage(message_id=8, channel=ch, author=_BOB, content="before")]

        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=ch, author=_ALICE, content="@agent hi", mentions=[_SELF])
        )

        assert ch.history_calls == 0
        assert _creates(history, "123") == ["10"]

    async def test_muted_channel_ignores_tags(self, tmp_path):
        adapter, history = self._adapter(tmp_path)
        self._register(history, "mute")
        ch = _FakeHistoryChannel(123, "general", _FakeGuild(7, "MyGuild"))

        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=ch, author=_ALICE, content="@agent hi", mentions=[_SELF])
        )

        assert history.read_events("123") == []
        assert ch.history_calls == 0
        assert "123" not in adapter._mention_buffers

    async def test_unknown_stored_filter_value_acts_as_mention_only(self, tmp_path):
        # e.g. the retired from_contacts value in an old channel_registry.json
        adapter, history = self._adapter(tmp_path)
        self._register(history, "from_contacts")
        ch = _FakeInboundChannel(123, "general", _FakeGuild(7, "MyGuild"))

        await adapter._handle_message(_FakeMessage(message_id=10, channel=ch, author=_BOB, content="chatter"))
        await adapter._handle_message(
            _FakeMessage(message_id=11, channel=ch, author=_ALICE, content="@agent hi", mentions=[_SELF])
        )

        assert _creates(history, "123") == ["11"]

    async def test_edits_follow_the_channel_filter(self, tmp_path):
        adapter, history = self._adapter(tmp_path, ignore_users=["666"])
        self._register(history, "mention_only", channel_id="123")
        self._register(history, "mute", channel_id="124")
        self._register(history, "all", channel_id="125")
        guild = _FakeGuild(7, "MyGuild")
        quiet = _FakeInboundChannel(123, "general", guild)
        muted = _FakeInboundChannel(124, "muted", guild)
        busy = _FakeInboundChannel(125, "busy", guild)

        await adapter._handle_message_edit(_FakeMessage(message_id=1, channel=quiet, author=_BOB, content="edited"))
        await adapter._handle_message_edit(
            _FakeMessage(message_id=2, channel=quiet, author=_ALICE, content="@agent edited", mentions=[_SELF])
        )
        await adapter._handle_message_edit(
            _FakeMessage(message_id=3, channel=muted, author=_ALICE, content="@agent edited", mentions=[_SELF])
        )
        await adapter._handle_message_edit(_FakeMessage(message_id=4, channel=busy, author=_SPAMMER, content="edited"))
        await adapter._handle_message_edit(_FakeMessage(message_id=5, channel=busy, author=_BOB, content="edited"))

        assert [e["message_id"] for e in history.read_events("123")] == ["2"]
        assert history.read_events("124") == []
        assert [e["message_id"] for e in history.read_events("125")] == ["5"]

    async def test_edit_outside_hard_allowlist_is_dropped(self, tmp_path):
        adapter, history = self._adapter(tmp_path, listen_channels=[{"channel_id": "777", "filter": "all"}])
        adapter._hard_allowlist_filters = {"777": "all"}
        self._register(history, "all", channel_id="123")
        ch = _FakeInboundChannel(123, "general", _FakeGuild(7, "MyGuild"))

        await adapter._handle_message_edit(_FakeMessage(message_id=1, channel=ch, author=_BOB, content="edited"))

        assert history.read_events("123") == []

    async def test_edit_never_registers_a_channel(self, tmp_path):
        adapter, history = self._adapter(tmp_path)
        ch = _FakeInboundChannel(123, "general", _FakeGuild(7, "MyGuild"))

        await adapter._handle_message_edit(
            _FakeMessage(message_id=1, channel=ch, author=_ALICE, content="@agent hi", mentions=[_SELF])
        )

        assert history.get_channel_entry("123") is None
        assert history.read_events("123") == []

    async def test_dropped_messages_still_move_the_backfill_cursor(self, tmp_path):
        # Otherwise a restart re-reads old chatter and its newest tag can be
        # pushed out of the backfill window.
        adapter, history = self._adapter(tmp_path)
        self._register(history, "mention_only", channel_id="123")
        self._register(history, "mute", channel_id="124")
        guild = _FakeGuild(7, "MyGuild")

        await adapter._handle_message(
            _FakeMessage(message_id=11, channel=_FakeInboundChannel(123, "general", guild), author=_BOB, content="chatter")
        )
        await adapter._handle_message(
            _FakeMessage(
                message_id=12, channel=_FakeInboundChannel(124, "muted", guild), author=_ALICE,
                content="@agent hi", mentions=[_SELF],
            )
        )

        assert history.read_events("123") == [] and history.read_events("124") == []
        assert history.get_cursor("123")["last_seen_message_id"] == "11"
        assert history.get_cursor("124")["last_seen_message_id"] == "12"

    async def test_message_in_flight_is_handled_once(self, tmp_path):
        # The gateway event, the startup backfill and a tag's lead-up fetch can
        # all reach the same message while its handler awaits downloads.
        adapter, history = self._adapter(tmp_path)
        ch = _FakeHistoryChannel(123, "general", _FakeGuild(7, "MyGuild"))
        slow = _FakeMessage(message_id=8, channel=ch, author=_BOB, content="slow one", created_at=_at(1))
        ch.server_messages = [slow]
        adapter._handling_ids.add("8")

        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=ch, author=_ALICE, content="@agent hi", mentions=[_SELF], created_at=_at(2))
        )
        await adapter._handle_message(slow)

        assert ch.history_calls == 1
        assert _creates(history, "123") == ["10"]

    async def test_concurrent_lead_up_fetches_store_each_message_once(self, tmp_path):
        adapter, history = self._adapter(tmp_path)
        ch = _FakeHistoryChannel(123, "general", _FakeGuild(7, "MyGuild"))
        before = _FakeMessage(message_id=8, channel=ch, author=_BOB, content="before", created_at=_at(1))
        first = _FakeMessage(message_id=10, channel=ch, author=_ALICE, content="@agent a", mentions=[_SELF], created_at=_at(2))
        second = _FakeMessage(message_id=11, channel=ch, author=_ALICE, content="@agent b", mentions=[_SELF], created_at=_at(3))
        ch.server_messages = [before, first]
        entered, release = asyncio.Event(), asyncio.Event()
        original = adapter._snapshot_message

        async def slow_snapshot(message, **kwargs):
            # Hold the first fetch on message 8, as a slow attachment would;
            # any later snapshot of it goes straight through.
            if str(message.id) == "8" and not entered.is_set():
                entered.set()
                await release.wait()
            return await original(message, **kwargs)

        adapter._snapshot_message = slow_snapshot
        first_task = asyncio.create_task(adapter._handle_message(first))
        await entered.wait()
        await adapter._handle_message(second)
        release.set()
        await first_task

        assert sorted(_creates(history, "123")) == ["10", "11", "8"]
        assert "8" not in adapter._handling_ids

    async def test_mute_drops_a_tag_still_waiting_for_review(self, tmp_path):
        adapter, history = self._adapter(tmp_path)
        ch = _FakeInboundChannel(123, "general", _FakeGuild(7, "MyGuild"))
        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=ch, author=_ALICE, content="@agent hi", mentions=[_SELF])
        )
        assert "123" in adapter._mention_buffers

        history.set_channel_filter("123", "mute")
        adapter._flush_mention_review("123")

        assert adapter._agent.enqueued == []
        cursor = history.get_cursor("123")
        assert cursor["last_reviewed_seq"] == cursor["next_event_seq"] - 1
        # Unmuting later does not resend the dropped tag.
        history.set_channel_filter("123", "mention_only")
        adapter._catchup_unreviewed_mentions()
        assert adapter._agent.enqueued == []

    async def test_startup_catchup_reviews_an_unflushed_tag(self, tmp_path):
        adapter, history = self._adapter(tmp_path)
        ch = _FakeInboundChannel(123, "general", _FakeGuild(7, "MyGuild"))
        await adapter._handle_message(
            _FakeMessage(message_id=10, channel=ch, author=_ALICE, content="@agent still there?", mentions=[_SELF])
        )
        # Simulate a crash before the mention debounce fired.
        adapter._mention_buffers.clear()
        adapter._agent.enqueued.clear()

        adapter._catchup_unreviewed_mentions()

        assert len(adapter._agent.enqueued) == 1
        assert "still there?" in adapter._agent.enqueued[0].content
        adapter._agent.enqueued.clear()
        adapter._catchup_unreviewed_mentions()
        assert adapter._agent.enqueued == []

    async def test_startup_catchup_skips_channels_without_a_pending_tag(self, tmp_path):
        adapter, history = self._adapter(tmp_path)
        self._register(history, "mention_only", channel_id="123")
        self._register(history, "all", channel_id="125")
        base = {"event_time": "2026-11-02T12:00:00+00:00", "author_id": "1", "mentions_self": True}
        history.append_message_create(channel_id="125", event={**base, "message_id": "1"})
        history.append_message_create(
            channel_id="123", event={**base, "message_id": "2", "author_id": "999"},
        )

        adapter._catchup_unreviewed_mentions()

        assert adapter._agent.enqueued == []

    async def test_stored_history_of_a_channel_now_outside_the_allowlist_is_not_replayed(self, tmp_path):
        # listen_channels can shrink across a restart; leftovers stay unsent.
        adapter, history = self._adapter(tmp_path)
        self._register(history, "mention_only", channel_id="123")
        self._register(history, "all", channel_id="125")
        base = {"event_time": "2026-11-02T12:00:00+00:00", "author_id": "1", "mentions_self": True}
        history.append_message_create(channel_id="123", event={**base, "message_id": "1"})
        history.append_message_create(channel_id="125", event={**base, "message_id": "2"})
        adapter._hard_allowlist_filters = {"777": "all"}

        adapter._catchup_unreviewed_mentions()
        adapter._run_periodic_review_tick()

        assert adapter._agent.enqueued == []


@pytest.mark.asyncio
class TestDiscordAdapterSend:
    async def test_async_send_splits_and_references(self, tmp_path):
        adapter, _, _ = _make_adapter(tmp_path, send_delay_min=0, send_delay_max=0)
        send_channel = _FakeSendChannel(123, "general", _FakeGuild(7, "Guild"))
        fake_client = SimpleNamespace(
            get_channel=lambda cid: send_channel if cid == 123 else None,
            fetch_channel=None,
        )
        adapter._client = fake_client

        body = "a" * 2100
        await adapter._async_send(
            OutboundMessage(
                channel="discord",
                content=body,
                metadata={"channel_id": "123", "message_id": "456"},
            )
        )

        assert len(send_channel.sent) == 2
        first_kwargs = send_channel.sent[0][1]
        assert "reference" in first_kwargs
        assert first_kwargs["reference"].id == 456

    async def test_async_send_preserves_markdown(self, tmp_path):
        adapter, _, _ = _make_adapter(tmp_path, send_delay_min=0, send_delay_max=0)
        send_channel = _FakeSendChannel(123, "general", _FakeGuild(7, "Guild"))
        adapter._client = SimpleNamespace(
            get_channel=lambda cid: send_channel if cid == 123 else None,
            fetch_channel=None,
        )

        body = "## Hello **world**"
        await adapter._async_send(
            OutboundMessage(
                channel="discord",
                content=body,
                metadata={"channel_id": "123"},
            )
        )

        assert len(send_channel.sent) == 1
        assert send_channel.sent[0][0] == body

    async def test_async_send_records_outbound_in_history(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path, send_delay_min=0, send_delay_max=0)
        adapter._self_user_id = "999"
        send_channel = _FakeSendChannel(123, "general", _FakeGuild(7, "Guild"))
        adapter._client = SimpleNamespace(
            get_channel=lambda cid: send_channel if cid == 123 else None,
            fetch_channel=None,
        )

        await adapter._async_send(
            OutboundMessage(
                channel="discord",
                content="hi",
                metadata={"channel_id": "123"},
            )
        )

        events = history.read_events("123")
        assert len(events) == 1
        assert events[0]["event_type"] == "message_create"
        assert events[0]["author_id"] == "999"

    async def test_async_send_multi_chunk_records_each(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path, send_delay_min=0, send_delay_max=0)
        adapter._self_user_id = "999"
        send_channel = _FakeSendChannel(123, "general", _FakeGuild(7, "Guild"))
        adapter._client = SimpleNamespace(
            get_channel=lambda cid: send_channel if cid == 123 else None,
            fetch_channel=None,
        )

        await adapter._async_send(
            OutboundMessage(
                channel="discord",
                content="a" * 2100,
                metadata={"channel_id": "123"},
            )
        )

        events = history.read_events("123")
        assert len(events) == 2
        assert len({e["message_id"] for e in events}) == 2

    async def test_async_send_history_failure_does_not_break_send(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path, send_delay_min=0, send_delay_max=0)
        adapter._self_user_id = "999"
        send_channel = _FakeSendChannel(123, "general", _FakeGuild(7, "Guild"))
        adapter._client = SimpleNamespace(
            get_channel=lambda cid: send_channel if cid == 123 else None,
            fetch_channel=None,
        )
        history.append_message_create = MagicMock(side_effect=RuntimeError("boom"))  # type: ignore[method-assign]

        await adapter._async_send(
            OutboundMessage(
                channel="discord",
                content="hi",
                metadata={"channel_id": "123"},
            )
        )

        assert len(send_channel.sent) == 1

    async def test_async_send_shows_typing_during_send_delay(self, tmp_path):
        adapter, _, _ = _make_adapter(tmp_path, send_delay_min=1, send_delay_max=1)
        send_channel = _FakeSendChannel(123, "general", _FakeGuild(7, "Guild"))
        send_channel.typing = AsyncMock()
        adapter._client = SimpleNamespace(
            get_channel=lambda cid: send_channel if cid == 123 else None,
            fetch_channel=None,
        )

        with patch("asyncio.sleep", AsyncMock()):
            await adapter._async_send(
                OutboundMessage(channel="discord", content="hi", metadata=dict(channel_id="123"))
            )

        assert send_channel.typing.await_count >= 1
        assert len(send_channel.sent) == 1


@pytest.mark.asyncio
class TestDiscordPresence:
    async def test_presence_auto_marks_online_when_active(self, tmp_path):
        adapter, _, _ = _make_adapter(tmp_path, presence_mode="auto")
        adapter._client = SimpleNamespace(change_presence=AsyncMock())
        adapter._client_ready.set()
        adapter._presence_last_status = None

        await adapter._refresh_presence_once()

        assert adapter._client.change_presence.await_count == 1
        assert adapter._presence_last_status == "online"

    async def test_dm_flush_marks_reviewed_seq(self, tmp_path):
        """DM flush should call mark_reviewed so startup catchup can detect gaps."""
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        ch = _FakeInboundChannel(1, "dm", None)
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="hello",
        )
        await adapter._handle_message(msg)
        adapter._flush_dm_buffer("1")

        cursor = history.get_cursor("1")
        assert cursor["last_reviewed_seq"] >= 1

    async def test_flush_all_pending_buffers_on_shutdown(self, tmp_path):
        """Graceful shutdown should flush all pending DM/mention buffers."""
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"

        ch = _FakeInboundChannel(1, "dm", None)
        msg = _FakeMessage(
            message_id=10,
            channel=ch,
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="important message",
        )
        await adapter._handle_message(msg)
        assert len(adapter._dm_buffers) == 1
        assert len(adapter._agent.enqueued) == 0

        adapter._flush_all_pending_buffers()

        assert len(adapter._dm_buffers) == 0
        assert len(adapter._agent.enqueued) == 1
        assert "important message" in adapter._agent.enqueued[0].content

    async def test_catchup_unreviewed_dm_events(self, tmp_path):
        """Startup catchup should enqueue unreviewed DM events from history."""
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._self_user_id = "999"

        # Simulate a DM channel that had messages flushed (last_reviewed_seq=1)
        history.upsert_channel(
            channel_id="1",
            guild_id=None,
            guild_name=None,
            channel_name="dm",
            alias="Alice",
            filter_mode="all",
            source="dm",
            extra={"dm_peer_user_id": "42"},
        )
        history.append_message_create(
            channel_id="1",
            event={
                "event_time": "2026-03-05T10:00:00+00:00",
                "message_id": "m1",
                "message_time": "2026-03-05T10:00:00+00:00",
                "author_id": "42",
                "author_name": "alice",
                "author_display_name": "Alice",
                "raw_content": "first msg",
                "embeds": [],
                "stickers": [],
                "attachments": [],
                "normalized_text": "first msg",
                "reply_to_message_id": None,
                "reply_to_author_id": None,
                "reply_to_author_name": None,
                "reply_to_preview_text": None,
            },
        )
        # Mark first message as reviewed (simulates a successful flush)
        history.mark_reviewed("1", seq=1)

        # Simulate a second message that was NOT flushed (crash during debounce)
        history.append_message_create(
            channel_id="1",
            event={
                "event_time": "2026-03-05T10:01:00+00:00",
                "message_id": "m2",
                "message_time": "2026-03-05T10:01:00+00:00",
                "author_id": "42",
                "author_name": "alice",
                "author_display_name": "Alice",
                "raw_content": "lost message",
                "embeds": [],
                "stickers": [],
                "attachments": [],
                "normalized_text": "lost message",
                "reply_to_message_id": None,
                "reply_to_author_id": None,
                "reply_to_author_name": None,
                "reply_to_preview_text": None,
            },
        )

        adapter._catchup_unreviewed_dm_events()

        assert len(adapter._agent.enqueued) == 1
        inbound = adapter._agent.enqueued[0]
        assert inbound.metadata["source"] == "dm_startup_catchup"
        assert inbound.metadata["is_dm"] is True
        assert inbound.metadata["reply_to"] == "42"
        assert "lost message" in inbound.content

    @staticmethod
    def _seed_dm_channel(history, count):
        history.upsert_channel(
            channel_id="1",
            guild_id=None,
            guild_name=None,
            channel_name="dm",
            alias="Alice",
            filter_mode="all",
            source="dm",
            extra={"dm_peer_user_id": "42"},
        )
        for i in range(1, count + 1):
            history.append_message_create(
                channel_id="1",
                event={
                    "event_time": "2026-03-01T10:00:00+00:00",
                    "message_id": f"m{i}",
                    "message_time": "2026-03-01T10:00:00+00:00",
                    "author_id": "42",
                    "author_name": "alice",
                    "author_display_name": "Alice",
                    "raw_content": f"old message {i}",
                    "embeds": [],
                    "stickers": [],
                    "attachments": [],
                    "normalized_text": f"old message {i}",
                    "reply_to_message_id": None,
                    "reply_to_author_id": None,
                    "reply_to_author_name": None,
                    "reply_to_preview_text": None,
                },
            )

    async def test_catchup_without_review_position_sets_baseline_instead_of_replaying(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._self_user_id = "999"
        self._seed_dm_channel(history, 1)

        adapter._catchup_unreviewed_dm_events()

        assert adapter._agent.enqueued == []
        assert history.get_cursor("1")["last_reviewed_seq"] == 1

    async def test_catchup_after_lost_cursors_file_does_not_replay_history(self, tmp_path):
        _, _, history = _make_adapter(tmp_path)
        self._seed_dm_channel(history, 30)
        history.mark_reviewed("1", seq=30)
        # cursors.json is rewritten in place; a crash mid-write leaves it
        # empty and it then loads as {}.
        (history.base_dir / "cursors.json").write_text("", encoding="utf-8")

        adapter, _, history = _make_adapter(tmp_path)
        adapter._agent = _FakeAgent()
        adapter._self_user_id = "999"
        adapter._catchup_unreviewed_dm_events()

        assert adapter._agent.enqueued == []


@pytest.mark.asyncio
class TestDiscordAudioAttachments:
    async def _ingest(self, adapter, *, content_type="audio/ogg", data=b"OggS", filename="voice-message.ogg"):
        adapter._agent = _FakeAgent()
        adapter._loop = asyncio.get_running_loop()
        adapter._self_user_id = "999"
        msg = _FakeMessage(
            message_id=10,
            channel=_FakeInboundChannel(1, "dm", None),
            author=_FakeUser(id=1, name="alice", display_name="Alice"),
            content="",
            attachments=[_FakeAttachment(filename=filename, content_type=content_type, data=data)],
        )
        await adapter._handle_message(msg)
        adapter._flush_dm_buffer("1")
        return adapter._agent.enqueued[0].content

    async def test_voice_message_gets_pending_audio_hint(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)

        content = await self._ingest(adapter)

        att = history.read_events("1")[0]["attachments"][0]
        assert att["is_audio"] is True
        assert att["needs_audio_summary"] is True
        assert "- voice-message.ogg (audio/ogg) -> " in content
        assert f"audio_summary: [pending] Use read_audio_by_subagent on {att['local_path']}" in content
        assert "[Discord audio hint]" in content
        assert "image_summary" not in content

    async def test_audio_hint_respects_disable_flag(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path, auto_read_audio=False)

        content = await self._ingest(adapter)

        att = history.read_events("1")[0]["attachments"][0]
        assert att["is_audio"] is True
        assert att["needs_audio_summary"] is False
        assert att["local_path"] is not None
        assert "audio_summary" not in content
        assert "[Discord audio hint]" not in content

    async def test_audio_over_size_cap_is_downloaded_without_hint(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path, auto_read_audio_max_mb=1)

        content = await self._ingest(adapter, data=b"x" * (1024 * 1024 + 1))

        att = history.read_events("1")[0]["attachments"][0]
        assert att["local_path"] is not None
        assert att["needs_audio_summary"] is False
        assert "audio_summary" not in content

    async def test_audio_format_the_tool_rejects_gets_no_hint(self, tmp_path):
        adapter, _, history = _make_adapter(tmp_path)

        content = await self._ingest(adapter, content_type="audio/webm", filename="clip.webm")

        att = history.read_events("1")[0]["attachments"][0]
        assert att["is_audio"] is True
        assert att["local_path"] is not None
        assert att["needs_audio_summary"] is False
        assert "audio_summary" not in content
