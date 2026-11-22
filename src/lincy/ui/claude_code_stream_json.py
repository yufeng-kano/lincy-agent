"""Parser for Claude Code ``--output-format stream-json --verbose`` events.

Each line from the subprocess stdout is a JSON object.  The format is
Claude Code's own envelope (NOT Anthropic API streaming events):

- ``{"type":"system","subtype":"init",...}``  -- session init
- ``{"type":"assistant","message":{"content":[...]}}``  -- assistant turn
  Content blocks may be ``{"type":"tool_use","name":"Edit",...}`` or
  ``{"type":"text","text":"..."}`` etc.
- ``{"type":"user","message":{...}}``  -- tool results fed back
- ``{"type":"result","result":"final clean text",...}``  -- final output
"""

import json


def claude_code_stream_json_tool_name(line: str) -> str | None:
    """Name of the first tool_use block in an assistant stream-json line.

    Returns None for every other line (plain text, system, result, user),
    since only tool starts are shown during real-time streaming.
    """
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return None
    if obj.get("type") != "assistant":
        return None
    content = obj.get("message", {}).get("content", [])
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                return block.get("name", "?")
    return None


def extract_text_from_claude_code_stream_json_lines(lines: list[str]) -> str:
    """Extract the final text response from collected stream-json lines.

    Looks for the ``type: "result"`` event and returns its ``result``
    field.  Falls back to joining non-JSON lines if no result event
    is found (plain command output).
    """
    plain_lines: list[str] = []
    assistant_texts: list[str] = []
    tool_result_errors: list[str] = []

    for line in lines:
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            plain_lines.append(line)
            continue

        if obj.get("type") == "result":
            return obj.get("result", "")

        if obj.get("type") == "assistant":
            message = obj.get("message", {})
            content = message.get("content", [])
            if isinstance(content, list):
                for block in content:
                    if (
                        isinstance(block, dict)
                        and block.get("type") == "text"
                        and isinstance(block.get("text"), str)
                    ):
                        assistant_texts.append(block["text"])

        if obj.get("type") == "user":
            tool_use_result = obj.get("tool_use_result")
            if isinstance(tool_use_result, str) and tool_use_result.strip():
                tool_result_errors.append(tool_use_result)
                continue
            message = obj.get("message", {})
            content = message.get("content", [])
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") != "tool_result":
                        continue
                    if not block.get("is_error"):
                        continue
                    text = block.get("content")
                    if isinstance(text, str) and text.strip():
                        tool_result_errors.append(text)

    # No result event:
    # 1) normal command output (plain text)
    # 2) partial Claude stream-json (return readable fallback)
    if plain_lines:
        return "\n".join(plain_lines)

    readable: list[str] = []
    if tool_result_errors:
        readable.extend(tool_result_errors)
    if assistant_texts:
        readable.extend(assistant_texts)
    if readable:
        return "\n".join(readable)

    # Last resort: preserve JSON lines for debugging instead of returning empty.
    return "\n".join(lines)
