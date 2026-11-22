"""Bring kernel prompts and builtin skills in line with the dead-code sweep."""

from pathlib import Path
import shutil

from .base import Migration

_FILES = [
    "agents/brain/prompts/system.md",
    "agents/gui_manager/prompts/system.md",
    "builtin-skills/skill-creator/SKILL.md",
    "builtin-skills/skill-installer/SKILL.md",
]
_REMOVED_DIRS = ["agents/brain/prompts/fragments"]
# GUIWorker only loads describe.md now; nothing reads these.
_REMOVED_FILES = [
    "agents/gui_worker/prompts/layout.md",
    "agents/gui_worker/prompts/system.md",
]


class M0190SyncPromptsWithCode(Migration):
    """Deploy prompts that match the current tools and runtime; delete dead prompt files."""

    version = "0.88.0"
    summary = (
        "kernel prompt 與現行程式對齊："
        "(1) brain system prompt：一般重新啟動不再喚醒你，只有 kernel 升級後會收到一次 "
        "`[STARTUP after upgrade]`（就是這則），可以不回覆；"
        "鐵則第 7 條的查證工具改為 `read_file` 或 `recall`（你沒有 `grep` 工具）；"
        "刪除「LINE 頻道」段落（沒有 LINE 頻道，你的帳號是 Gmail 與 Discord）；"
        "`basic-info.md` 的說明改為用 `pin_context` 釘選後才會每輪載入；"
        "另移除兩個從未啟用的片段佔位。"
        "(2) GUI 子代理的 prompt 移除已不存在的 `wait` 工具。"
        "(3) 內建 skill：skill-installer 改為外部 skill 要等下次重新啟動才生效；"
        "skill-creator 刪掉「空目錄會被自動清掉」的錯誤說法。"
        "(4) 刪除沒有用到的 prompt 檔（brain 的 fragments/、gui_worker 的 system.md 與 layout.md）。"
        "(5) `agent_task` 的 `description` 現在讀得回來：`list` 會列在 pending 任務下方，"
        "`[TASK DUE]` 也會附上到期任務的 description；心跳附帶的任務清單仍不含 description。"
        "其餘工具行為不變。"
    )

    def upgrade(self, kernel_dir: Path, templates_dir: Path) -> None:
        for rel in _FILES:
            dst = kernel_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(templates_dir / rel, dst)
        for rel in _REMOVED_DIRS:
            shutil.rmtree(kernel_dir / rel, ignore_errors=True)
        for rel in _REMOVED_FILES:
            (kernel_dir / rel).unlink(missing_ok=True)
