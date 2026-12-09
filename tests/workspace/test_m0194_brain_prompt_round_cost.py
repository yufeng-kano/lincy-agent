"""Tests for m0194: deploy the brain prompt with the measured round cost."""

from importlib import resources
from pathlib import Path

import yaml

from lincy.workspace.migrations.m0194_brain_prompt_round_cost import M0194BrainPromptRoundCost
from lincy.workspace.migrator import Migrator

_TEMPLATES_KERNEL = Path(str(resources.files("lincy.workspace"))) / "templates" / "kernel"
_PROMPT = Path("agents") / "brain" / "prompts" / "system.md"


def test_m0194_replaces_the_brain_prompt_only(tmp_path: Path):
    kernel_dir = tmp_path / "kernel"
    (kernel_dir / _PROMPT).parent.mkdir(parents=True)
    (kernel_dir / "info.yaml").write_text('version: "0.89.0"\n', encoding="utf-8")
    (kernel_dir / _PROMPT).write_text("old brain prompt\n", encoding="utf-8")

    result = Migrator(kernel_dir, _TEMPLATES_KERNEL).run_migrations()

    assert result.applied_versions == [M0194BrainPromptRoundCost.version]
    assert yaml.safe_load((kernel_dir / "info.yaml").read_text())["version"] == "0.89.1"
    assert (kernel_dir / _PROMPT).read_bytes() == (_TEMPLATES_KERNEL / _PROMPT).read_bytes()
    assert sorted(p.name for p in kernel_dir.rglob("*") if p.is_file()) == ["info.yaml", "system.md"]


def test_brain_prompt_no_longer_quotes_the_stale_size():
    prompt = (_TEMPLATES_KERNEL / _PROMPT).read_text(encoding="utf-8")

    assert "100k tokens" not in prompt
