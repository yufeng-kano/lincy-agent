"""Workspace management utilities."""

from pathlib import Path

import yaml


class WorkspaceManager:
    """Manages the workspace directory (kernel + memory + personal skills).

    The workspace contains:
    - kernel/ - Upgradable system core (system prompts, version info)
    - memory/ - User data (preserved during upgrades)
    - personal-skills/ - Agent-managed local skill packages
    """

    def __init__(self, agent_os_dir: Path):
        self.agent_os_dir = agent_os_dir
        self.kernel_dir = agent_os_dir / "kernel"
        self.memory_dir = agent_os_dir / "memory"
        self.personal_skills_dir = agent_os_dir / "personal-skills"

    @property
    def agents_dir(self) -> Path:
        """Path to agents directory within kernel."""
        return self.kernel_dir / "agents"

    def is_initialized(self) -> bool:
        """Check if workspace is initialized (kernel/info.yaml exists)."""
        return (self.kernel_dir / "info.yaml").exists()

    def get_kernel_version(self) -> str:
        """Read version from kernel/info.yaml."""
        info_path = self.kernel_dir / "info.yaml"
        if not info_path.exists():
            raise FileNotFoundError("Workspace not initialized")

        with open(info_path) as f:
            info = yaml.safe_load(f)
        return info.get("version", "unknown")

    def get_agent_prompt(self, agent_name: str, prompt_name: str) -> str:
        """Load prompt from agents/{agent}/prompts/{prompt}.md, filling {agent_os_dir}."""
        prompt_path = self.agents_dir / agent_name / "prompts" / f"{prompt_name}.md"
        if not prompt_path.exists():
            raise FileNotFoundError(f"Prompt not found: {agent_name}/{prompt_name}")
        return prompt_path.read_text().replace("{agent_os_dir}", str(self.agent_os_dir))

    def get_system_prompt(self, agent_name: str) -> str:
        """Load raw system prompt for specified agent.

        System prompts are static templates; runtime values are injected
        separately via ContextBuilder.
        """
        prompt_path = self.agents_dir / agent_name / "prompts" / "system.md"
        if not prompt_path.exists():
            raise FileNotFoundError(f"System prompt not found: {agent_name}")
        return prompt_path.read_text()
