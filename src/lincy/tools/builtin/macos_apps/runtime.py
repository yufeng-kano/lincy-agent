"""Helpers shared by the macOS personal-app tools."""

from __future__ import annotations

from datetime import datetime
import json
import logging
from pathlib import Path
from typing import Any

from ....timezone_utils import get_tz

logger = logging.getLogger(__name__)


def _json_output(payload: dict[str, Any]) -> str:
    """Render tool output as stable JSON text or the standard error form."""
    if not payload.get("ok", True):
        return _error(str(payload.get("error") or "macOS app operation failed"))
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)


def _error(message: str) -> str:
    """Build a standard tool error string."""
    return f"Error: {message}"


def _datetime_in_app_tz(value: datetime) -> datetime:
    """Normalize a datetime to the configured app timezone."""
    app_tz = get_tz()
    if value.tzinfo is None:
        return value.replace(tzinfo=app_tz)
    return value.astimezone(app_tz)


def _parse_local_datetime(value: str, *, field_name: str) -> datetime:
    """Parse ISO datetime input; a value without an offset is app-local time."""
    try:
        return _datetime_in_app_tz(datetime.fromisoformat(value))
    except ValueError as exc:
        raise ValueError(f"invalid {field_name}: {value!r}") from exc


def _datetime_to_app_iso(value: datetime) -> str:
    """Render a datetime with the configured app timezone and explicit offset."""
    return _datetime_in_app_tz(value).isoformat(timespec="seconds")


def _unique_path(directory: Path, name: str) -> Path:
    """Return directory/name, or 'stem (2).ext', 'stem (3).ext', ... if it exists."""
    target = directory / name
    stem, suffix = Path(name).stem, Path(name).suffix
    counter = 2
    while target.exists():
        target = directory / f"{stem} ({counter}){suffix}"
        counter += 1
    return target
