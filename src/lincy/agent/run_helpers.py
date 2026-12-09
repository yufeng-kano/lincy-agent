"""Shared helpers for agent turn execution."""

from __future__ import annotations

from collections.abc import Callable
import logging
import re

import httpx

from ..llm import LLMResponse
from ..llm.http_error import format_http_status_error
from ..session.schema import SessionEntry
from .ui_event_console import AgentUiPort

# The prompt timestamp format_local_stamp renders: [YYYY-MM-DD (Mon) HH:MM].
_TIMESTAMP_PREFIX_RE = re.compile(
    r"^(?:\[\d{4}-\d{2}-\d{2} \((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\) \d{2}:\d{2}\]\s*)+"
)
_DEBUG_RESPONSE_PREVIEW_CHARS = 4000
_THINKING_PREVIEW_CHARS = 12000
_SENSITIVE_URL_PARAM_RE = re.compile(
    r"([?&](?:key|api_key|token|access_token)=)[^&\s]+",
    re.IGNORECASE,
)
_GOOGLE_API_KEY_RE = re.compile(r"AIza[0-9A-Za-z_-]{20,}")
# Stop reasons that mean the output is not what the model meant to produce:
# cut off by the output cap or the context window, or declined by a safety
# layer. Anthropic names first, then the OpenAI-compatible equivalents.
_ABNORMAL_FINISH_REASONS = frozenset({
    "max_tokens",
    "refusal",
    "model_context_window_exceeded",
    "length",
    "content_filter",
})
logger = logging.getLogger(__name__)


def _raise_if_cancel_requested(
    is_cancel_requested: Callable[[], bool] | None,
    *,
    on_pending: Callable[[], None] | None = None,
) -> None:
    """Raise KeyboardInterrupt when a turn-level cancel has been requested."""
    if is_cancel_requested is None:
        return
    if not is_cancel_requested():
        return
    if on_pending is not None:
        on_pending()
    raise KeyboardInterrupt


def _strip_timestamp_prefix(text: str) -> str:
    """Strip all consecutive leading timestamp prefixes the LLM may echo."""
    return _TIMESTAMP_PREFIX_RE.sub("", text)


def _latest_nonempty_assistant_content(messages: list[SessionEntry]) -> str:
    """Return the newest non-empty assistant content from non-tool messages."""
    for msg in reversed(messages):
        if msg.role != "assistant" or msg.tool_calls:
            continue
        content = (msg.content or "").strip()
        if content:
            return msg.content or ""
    return ""


def _latest_intermediate_text(messages: list[SessionEntry]) -> str:
    """Return newest non-empty content from assistant messages that have tool_calls."""
    for msg in reversed(messages):
        if msg.role != "assistant" or not msg.tool_calls:
            continue
        content = (msg.content or "").strip()
        if content:
            return msg.content or ""
    return ""


def _resolve_final_content(
    response_content: str | None,
    turn_messages: list[SessionEntry],
) -> tuple[str, bool]:
    """Resolve user-visible content; fallback to prior assistant text."""
    if isinstance(response_content, str) and response_content.strip():
        return response_content, False

    fallback = _latest_nonempty_assistant_content(turn_messages)
    if fallback:
        return fallback, True

    intermediate = _latest_intermediate_text(turn_messages)
    if intermediate:
        return intermediate, True

    return "", False


def _sanitize_error_message(message: str) -> str:
    """Redact known sensitive tokens from surfaced error messages."""
    redacted = _SENSITIVE_URL_PARAM_RE.sub(r"\1***", message)
    return _GOOGLE_API_KEY_RE.sub("***", redacted)


def _surface_error_message(error: Exception | str) -> str:
    """Format user-visible errors with HTTP classification when available."""
    if isinstance(error, httpx.HTTPStatusError):
        return _sanitize_error_message(format_http_status_error(error))
    return _sanitize_error_message(str(error))


def _debug_print_responder_output(
    console: AgentUiPort,
    response: LLMResponse,
    *,
    label: str,
) -> None:
    """Print responder model output details for debug investigations."""
    cache_read = response.cache_read_tokens
    cache_write = response.cache_write_tokens
    prompt_tokens = response.prompt_tokens or 0
    if response.usage_available and response.prompt_tokens is not None:
        read_pct = (cache_read / prompt_tokens * 100) if prompt_tokens > 0 else 0
        logger.info(
            "cache: read=%d prompt=%d rate=%.0f%% write=%d",
            cache_read,
            prompt_tokens,
            read_pct,
            cache_write,
        )

    if response.finish_reason in _ABNORMAL_FINISH_REASONS:
        # These arrive as a normal HTTP 200; without this the turn just ends
        # (or runs a cut-off tool call) with nothing pointing at the cause.
        message = (
            f"{label} response ended abnormally: finish_reason={response.finish_reason}, "
            f"tool_calls={len(response.tool_calls)}, completion_tokens={response.completion_tokens}"
        )
        logger.warning(message)
        console.print_warning(message)

    if not console.debug:
        return

    tool_calls = response.tool_calls or []
    tool_names = ", ".join(tc.name for tc in tool_calls) if tool_calls else "(none)"
    content = response.content or ""
    reasoning = response.reasoning_content or ""
    finish = response.finish_reason or "?"
    console.print_debug(
        label,
        f"content_chars={len(content)}, tool_calls={len(tool_calls)}, "
        f"reasoning_chars={len(reasoning)}, finish={finish}, tools=[{tool_names}], "
        f"cache_read={cache_read}, cache_write={cache_write}",
    )

    if not content.strip():
        if tool_calls:
            console.print_debug(
                f"{label} output",
                "(tool-only response; no textual content)",
            )
        else:
            console.print_debug(
                f"{label} output",
                "(empty; no textual content and no tool calls)",
            )
        return

    preview = content
    if len(preview) > _DEBUG_RESPONSE_PREVIEW_CHARS:
        preview = preview[:_DEBUG_RESPONSE_PREVIEW_CHARS] + "\n...[truncated]"
    console.print_debug(f"{label} output", preview)


def _emit_reasoning_block_if_needed(
    console: AgentUiPort,
    response: LLMResponse,
    *,
    channel: str | None,
    sender: str | None,
) -> None:
    """Show tool-loop reasoning in the UI event stream as a side-channel block."""
    if not response.has_tool_calls():
        return
    text = (response.reasoning_content or "").strip()
    if not text:
        return
    total_chars = len(text)
    preview = text
    if len(preview) > _THINKING_PREVIEW_CHARS:
        preview = preview[:_THINKING_PREVIEW_CHARS] + "\n...[truncated]"
    console.print_inner_thoughts(
        channel or "internal",
        sender,
        f"[THINKING][chars={total_chars}]\n{preview}",
    )
