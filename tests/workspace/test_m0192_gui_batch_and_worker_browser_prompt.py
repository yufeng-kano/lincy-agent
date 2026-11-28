"""Tests for m0192: deploy GUI batching and worker browser-direct-to-GUI prompts."""

from importlib import resources
from pathlib import Path

import yaml

from lincy.workspace.migrations.m0192_gui_batch_and_worker_browser_prompt import (
    M0192GuiBatchAndWorkerBrowserPrompt,
)
from lincy.workspace.migrator import Migrator

_TEMPLATES_KERNEL = Path(str(resources.files("lincy.workspace"))) / "templates" / "kernel"


def test_m0192_updates_gui_manager_and_worker_prompts(tmp_path: Path):
    kernel_dir = tmp_path / "kernel"
    (kernel_dir / "agents" / "gui_manager" / "prompts").mkdir(parents=True)
    (kernel_dir / "agents" / "worker" / "prompts").mkdir(parents=True)
    (kernel_dir / "info.yaml").write_text('version: "0.88.1"\n', encoding="utf-8")
    (kernel_dir / "agents" / "gui_manager" / "prompts" / "system.md").write_text(
        "old gui prompt\n", encoding="utf-8",
    )
    (kernel_dir / "agents" / "worker" / "prompts" / "system.md").write_text(
        "old worker prompt\n", encoding="utf-8",
    )

    result = Migrator(kernel_dir, _TEMPLATES_KERNEL).run_migrations()

    assert result.applied_versions == [M0192GuiBatchAndWorkerBrowserPrompt.version]
    live_info = yaml.safe_load((kernel_dir / "info.yaml").read_text(encoding="utf-8"))
    assert live_info["version"] == "0.88.2"
    assert (
        (kernel_dir / "agents" / "gui_manager" / "prompts" / "system.md").read_text(encoding="utf-8")
        == (_TEMPLATES_KERNEL / "agents" / "gui_manager" / "prompts" / "system.md").read_text(encoding="utf-8")
    )
    assert (
        (kernel_dir / "agents" / "worker" / "prompts" / "system.md").read_text(encoding="utf-8")
        == (_TEMPLATES_KERNEL / "agents" / "worker" / "prompts" / "system.md").read_text(encoding="utf-8")
    )
