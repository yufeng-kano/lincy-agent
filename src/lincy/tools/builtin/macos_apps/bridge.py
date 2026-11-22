"""Shared macOS app bridge runtime."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from typing import Any

from ...security import resolve_allowed_path
from .runtime import logger

_SLOW_APP_TOOL_SECONDS = 5.0
# Keys whose values identify where a call went without revealing content.
_LOGGED_VALUE_KEYS = frozenset(
    {"folder_id", "folder_path", "target_folder_id", "target_folder_path", "note_id", "reminder_id", "flagged"}
)
_JXA_PRELUDE = """
ObjC.import("stdlib");
function readPayload() {
  const raw = $.getenv("CHAT_AGENT_APP_TOOL_PAYLOAD");
  return raw ? JSON.parse(ObjC.unwrap(raw)) : {};
}
function valueOrNull(value) {
  return value === undefined ? null : value;
}
function safe(fn, fallback) {
  try {
    const value = fn();
    return value === undefined ? fallback : value;
  } catch (error) {
    return fallback;
  }
}
"""
_APPLESCRIPT_READ_UTF8 = """
on readUtf8EnvFile(envName)
  set filePath to system attribute (envName & "_FILE")
  try
    return read (POSIX file filePath) as «class utf8»
  on error number -39
    return ""
  end try
end readUtf8EnvFile

"""


def _format_app_tool_log_details(details: dict[str, Any] | None) -> str:
    """Render a privacy-aware summary for Apple app tool diagnostics."""
    if not details:
        return "-"
    safe_pairs: list[str] = []
    for key, value in details.items():
        if value in (None, "", [], {}):
            continue
        if key in _LOGGED_VALUE_KEYS:
            safe_pairs.append(f"{key}={value!r}")
        elif isinstance(value, str):
            safe_pairs.append(f"{key}_chars={len(value)}")
        elif isinstance(value, (list, dict)):
            safe_pairs.append(f"{key}_count={len(value)}")
        else:
            safe_pairs.append(f"{key}={value!r}")
    return ", ".join(safe_pairs) if safe_pairs else "-"


class _BridgeBase:
    def __init__(
        self,
        *,
        base_dir: Path,
        allowed_paths: list[str],
        timeout_seconds: float,
        max_search_results: int,
        photos_export_dir: str,
        mail_export_dir: str,
        vision_agent: Any | None = None,
        notes_summarizer: Any | None = None,
    ) -> None:
        self._base_dir = base_dir
        self._allowed_paths = allowed_paths
        self._timeout_seconds = timeout_seconds
        self._max_search_results = max_search_results
        self._photos_export_dir = photos_export_dir
        self._mail_export_dir = mail_export_dir
        self._vision_agent = vision_agent
        self._notes_summarizer = notes_summarizer
        self._apple_notes_cache_dir = self._base_dir / "cache" / "apple_notes"
        self._apple_notes_cache_dir.mkdir(parents=True, exist_ok=True)

    def _search_limit(self, limit: int | None) -> int:
        """Clamp a requested result count to 1..max_search_results; None means the max."""
        return max(1, min(limit or self._max_search_results, self._max_search_results))

    def _prepare_export_dir(self, destination_dir: str | None, configured_subdir: str) -> Path:
        """Resolve and validate an export directory; the default is a fresh timestamped one."""
        candidate = Path(destination_dir) if destination_dir else (
            self._base_dir / configured_subdir / datetime.now().strftime("%Y%m%d-%H%M%S")
        )
        target = resolve_allowed_path(str(candidate), self._allowed_paths, self._base_dir)
        if target is None:
            raise ValueError(f"destination_dir is outside allowed paths: {candidate}")
        return target

    def _run_osascript(
        self,
        args: list[str],
        script: str,
        *,
        env: dict[str, str],
        engine: str,
        operation: str,
        log_details: dict[str, Any] | None,
    ) -> str:
        """Run osascript with the configured timeout, log slow or failed calls, return stdout."""
        started = time.monotonic()
        try:
            completed = subprocess.run(
                ["osascript", *args],
                input=script,
                text=True,
                capture_output=True,
                env=env,
                timeout=self._timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            logger.warning(
                "macOS app tool timeout engine=%s operation=%s elapsed=%.2fs details=%s",
                engine,
                operation,
                time.monotonic() - started,
                _format_app_tool_log_details(log_details),
            )
            raise RuntimeError(f"{operation} timed out after {self._timeout_seconds:.1f} seconds") from exc
        elapsed = time.monotonic() - started
        if elapsed >= _SLOW_APP_TOOL_SECONDS:
            logger.warning(
                "macOS app tool slow engine=%s operation=%s elapsed=%.2fs details=%s",
                engine,
                operation,
                elapsed,
                _format_app_tool_log_details(log_details),
            )
        if completed.returncode != 0:
            error = (completed.stderr or completed.stdout).strip() or f"{engine} command failed"
            logger.warning(
                "macOS app tool failure engine=%s operation=%s elapsed=%.2fs details=%s error=%s",
                engine,
                operation,
                elapsed,
                _format_app_tool_log_details(log_details),
                error,
            )
            raise RuntimeError(error)
        return completed.stdout.strip()

    def _run_jxa_json(
        self,
        body: str,
        *,
        payload: dict[str, Any] | None = None,
        operation: str,
        log_details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run a JXA function body (payload available via readPayload()) and parse its JSON result."""
        env = os.environ.copy()
        env["CHAT_AGENT_APP_TOOL_PAYLOAD"] = json.dumps(payload or {})
        output = self._run_osascript(
            ["-l", "JavaScript"],
            _JXA_PRELUDE + "\nfunction main() {\n" + body + "\n}\nJSON.stringify(main());\n",
            env=env,
            engine="JXA",
            operation=operation,
            log_details=log_details or payload,
        )
        if not output:
            logger.warning("macOS app tool empty-output engine=JXA operation=%s", operation)
            raise RuntimeError("JXA command returned no output")
        return json.loads(output)

    def _run_applescript(
        self,
        script: str,
        *,
        env: dict[str, str] | None = None,
        utf8_files: dict[str, str] | None = None,
        operation: str,
        log_details: dict[str, Any] | None = None,
    ) -> str:
        """Run an AppleScript snippet and return stdout.

        utf8_files are written to temp files that the script reads back with
        readUtf8EnvFile, because osascript garbles non-ASCII text passed
        through the environment.
        """
        merged_env = os.environ.copy()
        merged_env.update(env or {})
        with tempfile.TemporaryDirectory(prefix="chat-agent-osascript-") as temp_dir:
            if utf8_files:
                script = _APPLESCRIPT_READ_UTF8 + script
                for key, value in utf8_files.items():
                    path = Path(temp_dir) / f"{key}.txt"
                    path.write_text(value, encoding="utf-8")
                    merged_env[f"{key}_FILE"] = str(path)
            return self._run_osascript(
                [], script, env=merged_env, engine="AppleScript", operation=operation, log_details=log_details
            )
