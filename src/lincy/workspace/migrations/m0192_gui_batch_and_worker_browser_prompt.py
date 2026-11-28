"""Deploy GUI batching prompt and worker browser-direct-to-GUI prompt."""

from pathlib import Path
import shutil

from .base import Migration

_FILES = [
    "agents/gui_manager/prompts/system.md",
    "agents/worker/prompts/system.md",
]


class M0192GuiBatchAndWorkerBrowserPrompt(Migration):
    """Sync gui_manager and worker system prompts with GUI batching and browser rules."""

    version = "0.88.2"
    summary = (
        "GUI 操作加速升級："
        "(1) `gui_manager` 現支援同畫面批次動作（例如連續填多個可見欄位再捲動），"
        "並在程式碼強制執行批次上限、barrier 動作中斷、視窗／標題／焦點變化即停，"
        "以及不可逆提交與終止工具隔離。"
        "(2) `worker` 規則更新：凡涉及網頁互動、填表、上傳檔案或登入後操作，"
        "直接呼叫 `gui_task`，不再先用 CLI 或 Chrome AppleScript 繞路探測。"
        "對你的派工方式沒有影響。"
    )

    def upgrade(self, kernel_dir: Path, templates_dir: Path) -> None:
        for rel in _FILES:
            dst = kernel_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(templates_dir / rel, dst)
