"""GUI desktop automation module.

- Brain/worker call gui_task (tool_adapter.py)
- GUIManager runs a governed tool loop (manager.py) over DesktopBackend
  (desktop.py): AX tree with screen bboxes (ax.py), screenshots
  (capture.py), real mouse/keyboard input (input.py, input_source.py)
- GUISessionStore persists sessions for resume (session.py)
- GUIWorker remains only as the vision describer behind
  screenshot_by_subagent (worker.py)
"""

from .desktop import DesktopBackend
from .manager import GUIManager
from .session import GUISessionStore
from .tool_adapter import (
    SCREENSHOT_BY_SUBAGENT_DEFINITION,
    SCREENSHOT_DEFINITION,
    create_screenshot,
    create_screenshot_adaptive,
    create_screenshot_by_subagent,
)
from .worker import GUIWorker

__all__ = [
    "DesktopBackend",
    "GUIManager",
    "GUISessionStore",
    "GUIWorker",
    "SCREENSHOT_BY_SUBAGENT_DEFINITION",
    "SCREENSHOT_DEFINITION",
    "create_screenshot",
    "create_screenshot_adaptive",
    "create_screenshot_by_subagent",
]
