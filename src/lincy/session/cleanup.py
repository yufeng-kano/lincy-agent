"""Shared session cleanup for brain and GUI sessions."""

import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from ..timezone_utils import get_tz, now as tz_now

logger = logging.getLogger(__name__)

# Session ID prefix format: YYYYMMDD_HHMMSS
_TIMESTAMP_FORMAT = "%Y%m%d_%H%M%S"
_TIMESTAMP_PREFIX_LEN = 15  # len("20260215_120000")

# Full LLM request dumps run to hundreds of MB per day and are only useful
# for short-term debugging; transcript.jsonl keeps the conversation itself.
# responses.jsonl stays for the whole retention: it is small and the web
# dashboard reads cost and token usage from it.
_DEBUG_DUMP_FILES = ("requests.jsonl",)


def _parse_session_timestamp(name: str) -> datetime | None:
    """Extract the creation timestamp from a session ID / filename.

    IDs are generated in the app timezone without a marker.
    """
    prefix = name[:_TIMESTAMP_PREFIX_LEN]
    try:
        parsed = datetime.strptime(prefix, _TIMESTAMP_FORMAT)
    except ValueError:
        return None
    return parsed.replace(tzinfo=get_tz())


def cleanup_sessions(
    session_base_dir: Path,
    *,
    retention_days: int,
    debug_retention_days: int,
) -> int:
    """Remove expired sessions under session/brain/ and session/gui/.

    Brain sessions older than ``debug_retention_days`` (but not yet expired)
    lose only their requests.jsonl dump. Returns the number of deleted
    entries (session directories, GUI files, dump files).
    """
    now_local = tz_now()
    cutoff = now_local - timedelta(days=retention_days)
    debug_cutoff = now_local - timedelta(days=debug_retention_days)
    deleted = 0

    # Brain sessions: each session is a directory
    brain_dir = session_base_dir / "brain"
    if brain_dir.is_dir():
        for entry in brain_dir.iterdir():
            if not entry.is_dir():
                continue
            ts = _parse_session_timestamp(entry.name)
            if ts is None:
                continue
            if ts < cutoff:
                try:
                    shutil.rmtree(entry)
                    deleted += 1
                except OSError:
                    logger.warning("Failed to remove brain session: %s", entry)
                continue
            if ts < debug_cutoff:
                for name in _DEBUG_DUMP_FILES:
                    dump = entry / name
                    if not dump.is_file():
                        continue
                    try:
                        dump.unlink()
                        deleted += 1
                    except OSError:
                        logger.warning("Failed to remove debug dump: %s", dump)

    # GUI sessions: <id>.json plus the <id>.steps.jsonl and <id>.jpg
    # files written alongside it; the id is the part before the first dot.
    gui_dir = session_base_dir / "gui"
    if gui_dir.is_dir():
        for entry in gui_dir.iterdir():
            if not entry.is_file():
                continue
            ts = _parse_session_timestamp(entry.name.split(".", 1)[0])
            if ts is None:
                continue
            if ts < cutoff:
                try:
                    entry.unlink()
                    deleted += 1
                except OSError:
                    logger.warning("Failed to remove GUI session file: %s", entry)

    return deleted
