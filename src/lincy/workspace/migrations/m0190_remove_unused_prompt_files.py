"""Drop the unused brain prompt fragments and the gui_worker layout prompt."""

from pathlib import Path
import shutil

from .base import Migration

_FILES = ["agents/brain/prompts/system.md"]
_REMOVED_DIRS = ["agents/brain/prompts/fragments"]
_REMOVED_FILES = ["agents/gui_worker/prompts/layout.md"]


class M0190RemoveUnusedPromptFiles(Migration):
    """Deploy the brain prompt without fragment placeholders; delete dead prompt files."""

    version = "0.88.0"
    summary = (
        "內部清理：brain system prompt 移除兩個從未啟用的片段佔位"
        "（iCloud 同步提示、send_message 批次發送提示），"
        "並刪除對應的 fragments/ 與沒有用到的 gui_worker layout prompt。"
        "實際送出的 prompt 內容與行為不變。"
    )

    def upgrade(self, kernel_dir: Path, templates_dir: Path) -> None:
        for rel in _FILES:
            src = templates_dir / rel
            dst = kernel_dir / rel
            if src.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        for rel in _REMOVED_DIRS:
            shutil.rmtree(kernel_dir / rel, ignore_errors=True)
        for rel in _REMOVED_FILES:
            (kernel_dir / rel).unlink(missing_ok=True)
