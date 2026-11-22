"""Tests for m0190: drop unused brain prompt fragments and the gui_worker layout prompt."""

from importlib import resources
from pathlib import Path

from lincy.workspace.migrations.m0190_remove_unused_prompt_files import (
    M0190RemoveUnusedPromptFiles,
)

_TEMPLATES_KERNEL = Path(str(resources.files("lincy.workspace"))) / "templates" / "kernel"


def test_deploys_brain_prompt_and_removes_dead_prompt_files(tmp_path: Path):
    kernel_dir = tmp_path / "kernel"
    brain_prompts = kernel_dir / "agents" / "brain" / "prompts"
    fragments = brain_prompts / "fragments"
    fragments.mkdir(parents=True)
    for name in ("icloud-sync-awareness.md", "send-message-batch-guidance.md"):
        fragment = fragments / name
        fragment.write_text("fragment")
    brain_prompt = brain_prompts / "system.md"
    brain_prompt.write_text("old prompt with placeholders")
    gui_prompts = kernel_dir / "agents" / "gui_worker" / "prompts"
    gui_prompts.mkdir(parents=True)
    layout = gui_prompts / "layout.md"
    layout.write_text("layout")
    describe = gui_prompts / "describe.md"
    describe.write_text("describe")

    M0190RemoveUnusedPromptFiles().upgrade(kernel_dir, _TEMPLATES_KERNEL)

    assert not fragments.exists()
    assert not layout.exists()
    assert describe.exists()
    expected = _TEMPLATES_KERNEL / "agents" / "brain" / "prompts" / "system.md"
    assert brain_prompt.read_text() == expected.read_text()
    assert "_awareness}" not in brain_prompt.read_text()
    assert "_guidance}" not in brain_prompt.read_text()


def test_tolerates_already_clean_kernel(tmp_path: Path):
    kernel_dir = tmp_path / "kernel"
    kernel_dir.mkdir()

    M0190RemoveUnusedPromptFiles().upgrade(kernel_dir, _TEMPLATES_KERNEL)

    assert kernel_dir.joinpath("agents", "brain", "prompts", "system.md").exists()
