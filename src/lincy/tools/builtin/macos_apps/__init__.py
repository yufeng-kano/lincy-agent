"""macOS personal-app tools for Calendar, Reminders, Notes, Photos, and Mail."""

from .bridge import _BridgeBase
from .calendar import CALENDAR_TOOL_DEFINITION, MacOSAppBridge as _CalendarBridge, create_calendar_tool
from .reminders import REMINDERS_TOOL_DEFINITION, MacOSAppBridge as _RemindersBridge, create_reminders_tool
from .notes import NOTES_TOOL_DEFINITION, MacOSAppBridge as _NotesBridge, create_notes_tool
from .photos import PHOTOS_TOOL_DEFINITION, MacOSAppBridge as _PhotosBridge, create_photos_tool
from .mail import MAIL_TOOL_DEFINITION, MacOSAppBridge as _MailBridge, create_mail_tool


class MacOSAppBridge(
    _BridgeBase, _CalendarBridge, _RemindersBridge, _NotesBridge, _PhotosBridge, _MailBridge,
):
    """One bridge object carrying every app tool's methods and the shared runtime."""


__all__ = [
    "CALENDAR_TOOL_DEFINITION", "REMINDERS_TOOL_DEFINITION", "NOTES_TOOL_DEFINITION",
    "PHOTOS_TOOL_DEFINITION", "MAIL_TOOL_DEFINITION", "MacOSAppBridge",
    "create_calendar_tool", "create_reminders_tool", "create_notes_tool",
    "create_photos_tool", "create_mail_tool",
]
