"""Deploy the builtin gmail-triage skill.

Only kernel files are touched. Moving the user's personal mail rules into
memory and retiring the old personal skill are left to the agent through
the summary: those files are the agent's own and differ per workspace.
"""

from pathlib import Path
import shutil

from .base import Migration

_SKILL_DIR = "builtin-skills/gmail-triage"
_INDEX = "builtin-skills/index.md"


class M0193BuiltinGmailTriage(Migration):
    """Copy the gmail-triage skill and the updated builtin skill index."""

    version = "0.89.0"
    summary = (
        "郵件流程改版：新增內建 skill `gmail-triage`"
        "（`kernel/builtin-skills/gmail-triage/SKILL.md`）。"
        "腳本取信並列成編號清單，worker 依規則分類、執行與驗證，"
        "你只看寄件人／標題清單與 worker 摘要，並親讀學校、實驗室、金流、帳號安全、"
        "截止相關，以及 worker 標成重要或沒把握的信；其他信不讀內文。"
        "腳本直接執行 skill 目錄裡的原檔，不再複製；Message-ID 由腳本對回，模型不再抄寫。"
        "請你自己處理三件事："
        "(1) 把 `personal-skills/gmail-triage/SKILL.md` 裡的個人規則整理進 "
        "`memory/agent/long-term-ops-mail.md`：動作代碼與標籤 ID 對照、"
        "2026-11-22 不移出收件匣、2026-12-01 通知類收到 24 小時後封存與自行判斷的標準、"
        "E3 作業截止建提醒的規則。動作代碼表要寫成新 skill「個人規則放哪裡」一節規定的 "
        "`gmail-actions` code block，`build_plan.py` 直接從記憶檔讀它。"
        "(2) 舊的 `personal-skills/gmail-triage/` 先保留：現有郵件整理任務還在用它的腳本，"
        "等使用者安排試跑、任務切換到新流程後，再移除或封存。"
        "同名期間內建 skill 優先，personal 版會被跳過並記 warning，"
        "舊流程要用時直接 `read_file` 它的 `SKILL.md`。"
        "(3) 以後新的郵件規則寫進 `long-term-ops-mail.md`，不要改內建 skill，"
        "它會隨系統升級覆寫。"
        "在使用者明確說要切換之前，現有郵件整理任務照舊流程跑，不要改任務描述；"
        "新的內建 skill 只在使用者要求試跑時，以「只分類、不執行」模式使用。"
    )

    def upgrade(self, kernel_dir: Path, templates_dir: Path) -> None:
        shutil.copytree(
            templates_dir / _SKILL_DIR,
            kernel_dir / _SKILL_DIR,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        shutil.copy2(templates_dir / _INDEX, kernel_dir / _INDEX)
