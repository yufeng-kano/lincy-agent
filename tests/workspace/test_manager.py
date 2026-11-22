"""Tests for WorkspaceManager."""

import pytest
from pathlib import Path
import yaml

from lincy.workspace import WorkspaceManager


def _create_agent_prompt(tmp_path: Path, agent: str, prompt: str, content: str) -> None:
    """Helper to create an agent prompt file."""
    d = tmp_path / "kernel" / "agents" / agent / "prompts"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{prompt}.md").write_text(content)


class TestWorkspaceManager:
    def test_is_initialized_false(self, tmp_path: Path):
        """is_initialized returns False for empty directory."""
        manager = WorkspaceManager(tmp_path)
        assert manager.is_initialized() is False

    def test_is_initialized_true(self, tmp_path: Path):
        """is_initialized returns True when info.yaml exists."""
        (tmp_path / "kernel").mkdir()
        (tmp_path / "kernel" / "info.yaml").write_text("version: '0.1.0'")

        manager = WorkspaceManager(tmp_path)
        assert manager.is_initialized() is True

    def test_get_kernel_version(self, tmp_path: Path):
        """get_kernel_version reads version from info.yaml."""
        kernel = tmp_path / "kernel"
        kernel.mkdir()
        (kernel / "info.yaml").write_text(yaml.dump({"version": "1.2.3"}))

        manager = WorkspaceManager(tmp_path)
        assert manager.get_kernel_version() == "1.2.3"

    def test_get_kernel_version_not_initialized(self, tmp_path: Path):
        """get_kernel_version raises for uninitialized workspace."""
        manager = WorkspaceManager(tmp_path)
        with pytest.raises(FileNotFoundError):
            manager.get_kernel_version()

    # --- get_agent_prompt ---

    def test_get_agent_prompt(self, tmp_path: Path):
        """get_agent_prompt loads and injects agent_os_dir."""
        _create_agent_prompt(tmp_path, "brain", "system", "Memory at: {agent_os_dir}/memory")

        manager = WorkspaceManager(tmp_path)
        prompt = manager.get_agent_prompt("brain", "system")

        assert str(tmp_path) in prompt
        assert "{agent_os_dir}" not in prompt

    def test_get_agent_prompt_not_found(self, tmp_path: Path):
        """get_agent_prompt raises for missing prompt."""
        (tmp_path / "kernel" / "agents").mkdir(parents=True)

        manager = WorkspaceManager(tmp_path)
        with pytest.raises(FileNotFoundError):
            manager.get_agent_prompt("brain", "nonexistent")

    # --- get_system_prompt (raw, no resolution) ---

    def test_get_system_prompt(self, tmp_path: Path):
        """get_system_prompt returns raw template without resolution."""
        _create_agent_prompt(tmp_path, "brain", "system", "Memory at: {agent_os_dir}")

        manager = WorkspaceManager(tmp_path)
        prompt = manager.get_system_prompt("brain")

        assert prompt == "Memory at: {agent_os_dir}"

    def test_get_system_prompt_not_found(self, tmp_path: Path):
        """get_system_prompt raises for missing prompt."""
        (tmp_path / "kernel" / "agents").mkdir(parents=True)

        manager = WorkspaceManager(tmp_path)
        with pytest.raises(FileNotFoundError):
            manager.get_system_prompt("nonexistent")
