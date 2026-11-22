"""Make the live kernel equal the templates.

The squash to a 0.87.1 baseline assumed a live kernel at that version already
matched the templates. It did not everywhere: some template edits had shipped
without a migration that deployed them, and iCloud left numbered conflict
copies ("SKILL 2.md") next to managed files.
"""

from pathlib import Path
import re
import shutil

from .base import Migration

# "<stem> <n><suffix>" beside an existing "<stem><suffix>" is a Finder/iCloud
# conflict copy, not a file anything loads.
_CONFLICT_COPY = re.compile(r"^(?P<stem>.+) \d+(?P<suffix>\.[^.]+)$")
# info.yaml is written by the migrator itself.
_SKIPPED_NAMES = {"info.yaml", ".DS_Store"}


class M0191ResyncKernelWithTemplates(Migration):
    """Copy every template file that differs; delete conflict copies."""

    version = "0.88.1"
    summary = (
        "kernel 與模板重新對齊：(1) `memory-maintenance` skill 更新到現行版本："
        "`file_too_long` warning 由每日 maintenance 自動排入佇列處理，"
        "你看到這個 warning 不需要、也不應該派工；這個 skill 只在收到 "
        "`possible_duplicates` warning 或用戶明確要求整理記憶檔案時使用。"
        "(2) 同步 init 子代理的 prompt，並清掉 kernel 裡 iCloud 產生的重複檔"
        "（`SKILL 2.md` 這類），對你沒有影響。"
    )

    def upgrade(self, kernel_dir: Path, templates_dir: Path) -> None:
        for src in sorted(templates_dir.rglob("*")):
            if not src.is_file() or src.name in _SKIPPED_NAMES:
                continue
            dst = kernel_dir / src.relative_to(templates_dir)
            if dst.exists() and dst.read_bytes() == src.read_bytes():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

        for path in sorted(kernel_dir.rglob("*")):
            match = _CONFLICT_COPY.match(path.name)
            if not path.is_file() or match is None:
                continue
            if path.with_name(match["stem"] + match["suffix"]).exists():
                path.unlink()
