"""Shared Anthropic Messages payload and response mapping."""

from __future__ import annotations

from typing import Any, Mapping, TypeVar

from ..schema import AnthropicResponse, ContentPart, LLMResponse, Message, ToolCall

PayloadT = TypeVar("PayloadT")


def map_thinking(thinking: Any | None) -> dict[str, Any] | None:
    if thinking is None:
        return None
    payload: dict[str, Any] = {"type": thinking.type}
    budget_tokens = getattr(thinking, "budget_tokens", None)
    if budget_tokens is not None:
        payload["budget_tokens"] = budget_tokens
    return payload


def map_output_config(output_config: Any | None) -> dict[str, Any] | None:
    if output_config is None or output_config.effort is None:
        return None
    return {"effort": output_config.effort}


def has_active_thinking(thinking: dict[str, Any] | None) -> bool:
    return thinking is not None and thinking.get("type") != "disabled"


def content_parts_to_blocks(parts: list[ContentPart]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for part in parts:
        if part.type == "audio":
            raise ValueError("Anthropic Messages API has no audio content block")
        if part.type == "text" and part.text is not None:
            block: dict[str, Any] = {"type": "text", "text": part.text}
            if part.cache_control is not None:
                block["cache_control"] = part.cache_control
            blocks.append(block)
        elif part.type == "image" and part.data and part.media_type:
            block = {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": part.media_type,
                    "data": part.data,
                },
            }
            if part.cache_control is not None:
                block["cache_control"] = part.cache_control
            blocks.append(block)
    return blocks


THINKING_BLOCK_TYPES = ("thinking", "redacted_thinking")

# Kano Proxy names the target behind a model group on non-stream responses
# (kano-proxy docs/api.md, "Served upstream headers"). A plain Anthropic
# endpoint sends neither.
UPSTREAM_PROVIDER_HEADER = "x-kano-upstream-provider"
UPSTREAM_MODEL_HEADER = "x-kano-upstream-model"


def served_upstream(headers: Mapping[str, str]) -> str | None:
    provider = headers.get(UPSTREAM_PROVIDER_HEADER)
    model = headers.get(UPSTREAM_MODEL_HEADER)
    return f"{provider}/{model}" if provider and model else None


def thinking_blocks(message: Message) -> list[dict[str, Any]]:
    """Signed thinking blocks captured from an earlier response, replay-ready.

    Anthropic requires the thinking blocks of a tool-use turn to come back
    unmodified, and gateways that front Gemini carry the functionCall
    thoughtSignature on the adjacent thinking block, so dropping them breaks
    the next tool round on both. Unsigned blocks are not replayable.
    """
    blocks: list[dict[str, Any]] = []
    for raw in message.reasoning_details or []:
        if raw.get("type") == "thinking" and raw.get("signature"):
            blocks.append({"type": "thinking", "thinking": raw.get("thinking") or "", "signature": raw["signature"]})
        elif raw.get("type") == "redacted_thinking" and raw.get("data"):
            blocks.append({"type": "redacted_thinking", "data": raw["data"]})
    return blocks


def convert_messages(
    messages: list[Message], payload_type: type[PayloadT], *, replay_thinking: bool = False
) -> tuple[list[dict[str, Any]], list[PayloadT]]:
    system_blocks: list[dict[str, Any]] = []
    result: list[PayloadT] = []
    pending_tool_result_index: int | None = None
    for message in messages:
        if message.role == "system":
            if isinstance(message.content, list):
                system_blocks.extend(content_parts_to_blocks(message.content))
            elif isinstance(message.content, str) and message.content:
                block = {"type": "text", "text": message.content}
                if message.cache_control is not None:
                    block["cache_control"] = message.cache_control
                system_blocks.append(block)
            continue
        if message.role == "tool":
            content: str | list[dict[str, Any]]
            if isinstance(message.content, list):
                content = [{"type": "tool_result", "tool_use_id": message.tool_call_id or "", "content": content_parts_to_blocks(message.content)}]
            else:
                content = [{"type": "tool_result", "tool_use_id": message.tool_call_id or "", "content": message.content or ""}]
            if message.cache_control is not None:
                content[0]["cache_control"] = message.cache_control
            # Messages API requires all results from a parallel tool-use turn in one user message.
            if pending_tool_result_index is not None:
                pending = result[pending_tool_result_index]
                if isinstance(pending.content, list):
                    pending.content.extend(content)
                    continue
            result.append(payload_type(role="user", content=content))
            pending_tool_result_index = len(result) - 1
            continue
        if message.role == "assistant" and message.tool_calls:
            blocks = thinking_blocks(message) if replay_thinking else []
            if isinstance(message.content, list):
                blocks.extend(content_parts_to_blocks(message.content))
            elif isinstance(message.content, str) and message.content:
                block = {"type": "text", "text": message.content}
                if message.cache_control is not None:
                    block["cache_control"] = message.cache_control
                blocks.append(block)
            blocks.extend({"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments} for call in message.tool_calls)
            result.append(payload_type(role="assistant", content=blocks))
        else:
            if isinstance(message.content, list):
                content = content_parts_to_blocks(message.content)
            else:
                block = {"type": "text", "text": message.content or ""}
                if message.cache_control is not None:
                    block["cache_control"] = message.cache_control
                content = [block]
            if message.role == "assistant" and replay_thinking:
                content = thinking_blocks(message) + content
            result.append(payload_type(role=message.role, content=content))
        pending_tool_result_index = None
    return system_blocks, result


def parse_response(response: AnthropicResponse) -> LLMResponse:
    text_blocks: list[str] = []
    tool_calls: list[ToolCall] = []
    reasoning_details: list[dict[str, Any]] = []
    for block in response.content:
        if block.type == "text" and block.text:
            text_blocks.append(block.text)
        elif block.type == "tool_use" and block.id and block.name:
            tool_calls.append(ToolCall(id=block.id, name=block.name, arguments=block.input or {}))
        elif block.type in THINKING_BLOCK_TYPES:
            reasoning_details.append(block.model_dump(exclude_none=True))
    reasoning_content = "".join(b.get("thinking") or "" for b in reasoning_details) or None
    prompt_tokens = completion_tokens = total_tokens = None
    cache_read = cache_write = 0
    usage_available = response.usage is not None
    if response.usage is not None:
        cache_read = response.usage.cache_read_input_tokens or 0
        cache_write = response.usage.cache_creation_input_tokens or 0
        prompt_tokens = (response.usage.input_tokens or 0) + cache_read + cache_write
        completion_tokens = response.usage.output_tokens
        total_tokens = prompt_tokens + (completion_tokens or 0)
    return LLMResponse(content="".join(text_blocks) or None, reasoning_content=reasoning_content, reasoning_details=reasoning_details or None, tool_calls=tool_calls, finish_reason=response.stop_reason, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, total_tokens=total_tokens, usage_available=usage_available, cache_read_tokens=cache_read, cache_write_tokens=cache_write)
