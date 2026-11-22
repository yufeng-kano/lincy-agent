"""Tests for m0190: kernel prompts follow the code after the dead-code sweep."""

from importlib import resources
from pathlib import Path
import shutil

import yaml

from lincy.workspace.migrations.m0190_sync_prompts_with_code import (
    M0190SyncPromptsWithCode,
)
from lincy.workspace.migrator import Migrator

_TEMPLATES_KERNEL = Path(str(resources.files("lincy.workspace"))) / "templates" / "kernel"

# Files a 0.87.1 kernel has that the templates no longer ship.
_REMOVED_FILES = [
    "agents/brain/prompts/fragments/icloud-sync-awareness.md",
    "agents/brain/prompts/fragments/send-message-batch-guidance.md",
    "agents/gui_worker/prompts/layout.md",
    "agents/gui_worker/prompts/system.md",
]
# Files whose 0.87.1 content differs from the templates.
_CHANGED_FILES = [
    "agents/brain/prompts/system.md",
    "agents/gui_manager/prompts/system.md",
    "builtin-skills/skill-creator/SKILL.md",
    "builtin-skills/skill-installer/SKILL.md",
]


def _tree(root: Path) -> dict[str, bytes]:
    """Every kernel file except info.yaml, which the migrator rewrites itself."""
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.name != "info.yaml":
            files[str(path.relative_to(root))] = path.read_bytes()
    return files


def _kernel_0_87_1(tmp_path: Path) -> Path:
    kernel_dir = tmp_path / "kernel"
    shutil.copytree(_TEMPLATES_KERNEL, kernel_dir)
    (kernel_dir / "info.yaml").write_text('version: "0.87.1"\nupdated: "2026-11-16"\n')
    for rel in _REMOVED_FILES:
        path = kernel_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("removed in 0.88.0")
    for rel in _CHANGED_FILES:
        (kernel_dir / rel).write_text("0.87.1 content")
    return kernel_dir


def test_upgrade_from_0_87_1_matches_templates(tmp_path: Path):
    kernel_dir = _kernel_0_87_1(tmp_path)
    assert _tree(kernel_dir) != _tree(_TEMPLATES_KERNEL)

    # m0190 on its own, so a later full resync cannot mask a gap in it.
    M0190SyncPromptsWithCode().upgrade(kernel_dir, _TEMPLATES_KERNEL)

    assert _tree(kernel_dir) == _tree(_TEMPLATES_KERNEL)
    assert not (kernel_dir / "agents" / "brain" / "prompts" / "fragments").exists()

    result = Migrator(kernel_dir, _TEMPLATES_KERNEL).run_migrations()

    assert result.applied_versions[0] == "0.88.0"
    template_info = yaml.safe_load((_TEMPLATES_KERNEL / "info.yaml").read_text())
    live_info = yaml.safe_load((kernel_dir / "info.yaml").read_text())
    assert live_info["version"] == template_info["version"]


def test_tolerates_already_clean_kernel(tmp_path: Path):
    kernel_dir = tmp_path / "kernel"
    shutil.copytree(_TEMPLATES_KERNEL, kernel_dir)

    M0190SyncPromptsWithCode().upgrade(kernel_dir, _TEMPLATES_KERNEL)
    M0190SyncPromptsWithCode().upgrade(kernel_dir, _TEMPLATES_KERNEL)

    assert _tree(kernel_dir) == _tree(_TEMPLATES_KERNEL)
