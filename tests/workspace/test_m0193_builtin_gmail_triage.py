"""Tests for m0193: deploy the builtin gmail-triage skill, nothing else."""

from importlib import resources
from pathlib import Path

import yaml

from lincy.workspace.migrations.m0193_builtin_gmail_triage import M0193BuiltinGmailTriage
from lincy.workspace.migrator import Migrator

_TEMPLATES_KERNEL = Path(str(resources.files("lincy.workspace"))) / "templates" / "kernel"
_SKILL = "builtin-skills/gmail-triage"


def _files(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }


def test_m0193_deploys_skill_and_index_only(tmp_path: Path):
    agent_os = tmp_path / "agent_os"
    kernel_dir = agent_os / "kernel"
    (kernel_dir / "builtin-skills").mkdir(parents=True)
    (kernel_dir / "info.yaml").write_text('version: "0.88.2"\n', encoding="utf-8")
    (kernel_dir / "builtin-skills" / "index.md").write_text("old index\n", encoding="utf-8")
    personal = agent_os / "personal-skills" / "gmail-triage" / "SKILL.md"
    personal.parent.mkdir(parents=True)
    personal.write_text("personal rules\n", encoding="utf-8")
    memory = agent_os / "memory" / "agent" / "long-term-ops-mail.md"
    memory.parent.mkdir(parents=True)
    memory.write_text("mail rules\n", encoding="utf-8")

    result = Migrator(kernel_dir, _TEMPLATES_KERNEL).run_migrations()

    assert result.applied_versions == [M0193BuiltinGmailTriage.version]
    assert yaml.safe_load((kernel_dir / "info.yaml").read_text())["version"] == "0.89.0"
    assert _files(kernel_dir / _SKILL) == _files(_TEMPLATES_KERNEL / _SKILL)
    assert {"SKILL.md", "scripts/fetch.py", "scripts/build_plan.py", "scripts/apply.py",
            "scripts/verify.py", "scripts/gmail_common.py"} <= set(_files(kernel_dir / _SKILL))
    index = (kernel_dir / "builtin-skills" / "index.md").read_text(encoding="utf-8")
    assert "gmail-triage" in index
    assert personal.read_text(encoding="utf-8") == "personal rules\n"
    assert memory.read_text(encoding="utf-8") == "mail rules\n"


def test_m0193_skips_pycache_and_tolerates_rerun(tmp_path: Path):
    templates = tmp_path / "templates"
    (templates / _SKILL / "scripts" / "__pycache__").mkdir(parents=True)
    (templates / _SKILL / "SKILL.md").write_text("skill\n")
    (templates / _SKILL / "scripts" / "fetch.py").write_text("print()\n")
    (templates / _SKILL / "scripts" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    (templates / "builtin-skills" / "index.md").write_text("index\n")
    kernel = tmp_path / "kernel"
    (kernel / "builtin-skills").mkdir(parents=True)

    M0193BuiltinGmailTriage().upgrade(kernel, templates)
    M0193BuiltinGmailTriage().upgrade(kernel, templates)

    assert not (kernel / _SKILL / "scripts" / "__pycache__").exists()
    assert (kernel / _SKILL / "scripts" / "fetch.py").read_text() == "print()\n"


def test_m0193_summary_names_the_follow_up_steps():
    summary = M0193BuiltinGmailTriage.summary
    for needle in ("long-term-ops-mail.md", "personal-skills/gmail-triage/", "gmail-actions"):
        assert needle in summary
