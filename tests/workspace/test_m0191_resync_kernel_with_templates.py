"""Tests for m0191: a drifted live kernel ends up equal to the templates."""

from importlib import resources
from pathlib import Path
import shutil

from lincy.workspace.migrations.m0191_resync_kernel_with_templates import (
    M0191ResyncKernelWithTemplates,
)

_TEMPLATES_KERNEL = Path(str(resources.files("lincy.workspace"))) / "templates" / "kernel"
_SKILL = "builtin-skills/memory-maintenance/SKILL.md"


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.name not in ("info.yaml", ".DS_Store")
    }


def _drifted_kernel(tmp_path: Path) -> Path:
    kernel = tmp_path / "kernel"
    shutil.copytree(_TEMPLATES_KERNEL, kernel)
    (kernel / _SKILL).write_text("stale skill text\n")
    (kernel / "agents/init/prompts/system.md").unlink()
    (kernel / "builtin-skills/memory-maintenance/SKILL 2.md").write_text("conflict copy\n")
    (kernel / "builtin-skills/memory-maintenance/references/rules 2.md").write_text("x\n")
    return kernel


def test_drifted_kernel_ends_up_equal_to_templates(tmp_path):
    kernel = _drifted_kernel(tmp_path)

    M0191ResyncKernelWithTemplates().upgrade(kernel, _TEMPLATES_KERNEL)

    assert _tree(kernel) == _tree(_TEMPLATES_KERNEL)


def test_numbered_file_without_a_canonical_sibling_is_kept(tmp_path):
    kernel = _drifted_kernel(tmp_path)
    lone = kernel / "builtin-skills/memory-maintenance/draft 2.md"
    lone.write_text("not a conflict copy: there is no draft.md\n")

    M0191ResyncKernelWithTemplates().upgrade(kernel, _TEMPLATES_KERNEL)

    assert lone.exists()


def test_running_twice_changes_nothing(tmp_path):
    kernel = _drifted_kernel(tmp_path)
    migration = M0191ResyncKernelWithTemplates()
    migration.upgrade(kernel, _TEMPLATES_KERNEL)
    first = _tree(kernel)

    migration.upgrade(kernel, _TEMPLATES_KERNEL)

    assert _tree(kernel) == first
