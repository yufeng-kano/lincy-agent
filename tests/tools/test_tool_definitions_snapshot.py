"""Snapshot of every model-facing tool schema the runtime can register.

Kernel prompts quote these schemas (maxItems, required keys, enums), so a
change here must be deliberate. Regenerate the fixture after an intended
change with:

    UPDATE_TOOL_SNAPSHOT=1 uv run pytest tests/tools/test_tool_definitions_snapshot.py
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import pkgutil

import lincy.tools.builtin
from lincy.llm.schema import ToolDefinition

FIXTURE = Path(__file__).parent / "fixtures" / "tool_definitions.json"

# Modules outside tools/builtin that define tool schemas at module level.
_EXTRA_MODULES = [
    "lincy.agent.tool_setup",
    "lincy.gui.manager",
    "lincy.gui.tool_adapter",
    "lincy.memory.bm25_search",
    "lincy.memory.tool_adapter",
    "lincy.worker.notes",
    "lincy.worker.tool_adapter",
]


def _module_names() -> list[str]:
    builtin = [
        info.name
        for info in pkgutil.walk_packages(lincy.tools.builtin.__path__, prefix="lincy.tools.builtin.")
    ]
    return sorted(set(["lincy.tools.builtin"] + builtin + _EXTRA_MODULES))


def _collect() -> list[dict]:
    # Keyed by content, not name: sub-agents have their own tools under names
    # the brain also uses (the recall agent's read_file, for one).
    seen: dict[str, dict] = dict()
    for module_name in _module_names():
        module = importlib.import_module(module_name)
        for value in vars(module).values():
            candidates = value if isinstance(value, (list, tuple)) else [value]
            for definition in candidates:
                if isinstance(definition, ToolDefinition):
                    data = definition.model_dump(mode="json", exclude_none=True)
                    seen[json.dumps(data, sort_keys=True)] = data
    return [seen[key] for key in sorted(seen, key=lambda key: (seen[key]["name"], key))]


def test_tool_definitions_match_snapshot():
    actual = json.dumps(_collect(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if os.environ.get("UPDATE_TOOL_SNAPSHOT") == "1":
        FIXTURE.write_text(actual, encoding="utf-8")
    expected = FIXTURE.read_text(encoding="utf-8") if FIXTURE.exists() else ""
    assert actual == expected, (
        f"Tool schemas differ from {FIXTURE.name}. If the change is intended, regenerate it with "
        "UPDATE_TOOL_SNAPSHOT=1 uv run pytest tests/tools/test_tool_definitions_snapshot.py "
        "and review the fixture diff."
    )
