"""Kernel migration runner."""

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .migrations import ALL_MIGRATIONS, BASELINE_VERSION
from .migrations.base import Migration


def _parse_version(v: str) -> tuple[int, ...]:
    """Parse semver string to comparable tuple."""
    return tuple(int(x) for x in v.split("."))


KERNEL_VERSION = ALL_MIGRATIONS[-1].version if ALL_MIGRATIONS else BASELINE_VERSION


class UnsupportedKernelVersion(RuntimeError):
    """The workspace kernel predates the squashed migration baseline."""


@dataclass
class MigrationResult:
    """Result of running migrations."""

    applied_versions: list[str] = field(default_factory=list)
    summaries: list[str] = field(default_factory=list)
    old_version: str = ""
    new_version: str = ""

    @property
    def upgraded(self) -> bool:
        return len(self.applied_versions) > 0

    def format_startup_message(self) -> str:
        """Format upgrade info for injection into STARTUP message."""
        if not self.upgraded:
            return ""
        lines = [
            "[STARTUP after upgrade]",
            f"version: {self.old_version} -> {self.new_version}",
        ]
        if self.summaries:
            lines.append("changes:")
            for s in self.summaries:
                lines.append(f"- {s}")
        return "\n".join(lines)


class Migrator:
    """Runs kernel migrations sequentially."""

    def __init__(self, kernel_dir: Path, templates_dir: Path):
        self.kernel_dir = kernel_dir
        self.templates_dir = templates_dir

    def get_current_version(self) -> str:
        """Read version from kernel/info.yaml."""
        info_path = self.kernel_dir / "info.yaml"
        if not info_path.exists():
            return "0.0.0"

        with open(info_path) as f:
            info = yaml.safe_load(f)
        return info.get("version", "0.0.0")

    def get_pending_migrations(self) -> list[Migration]:
        """Return migrations newer than current version."""
        version = self.get_current_version()
        current = _parse_version(version)
        if current < _parse_version(BASELINE_VERSION):
            # `lincy init` never rebuilds an existing kernel, so name the two
            # routes that actually work instead of "re-initialize".
            raise UnsupportedKernelVersion(
                f"Kernel version {version} at {self.kernel_dir} is older than the "
                f"migration baseline {BASELINE_VERSION} and this release cannot upgrade it. "
                f"Either upgrade it first with a release that still ships the migrations "
                f"up to {BASELINE_VERSION}, or move {self.kernel_dir} aside and run "
                "`uv run lincy init` for a fresh kernel (memory/ and personal-skills/ are "
                "kept, but memory changes made by the skipped migrations are not applied)."
            )
        return [m for m in ALL_MIGRATIONS if _parse_version(m.version) > current]

    def needs_migration(self) -> bool:
        """Check if any migrations are pending."""
        return len(self.get_pending_migrations()) > 0

    def run_migrations(self) -> MigrationResult:
        """Run all pending migrations in order.

        Returns:
            MigrationResult with applied versions and summaries.
        """
        old_version = self.get_current_version()
        pending = self.get_pending_migrations()
        result = MigrationResult(old_version=old_version)

        for migration in pending:
            migration.upgrade(self.kernel_dir, self.templates_dir)
            self._update_version(migration.version)
            result.applied_versions.append(migration.version)
            if migration.summary:
                result.summaries.append(migration.summary)

        if result.applied_versions:
            result.new_version = result.applied_versions[-1]

        return result

    def _update_version(self, version: str) -> None:
        """Update version in kernel/info.yaml."""
        info_path = self.kernel_dir / "info.yaml"
        if info_path.exists():
            with open(info_path) as f:
                info = yaml.safe_load(f) or {}
        else:
            info = {}

        info["version"] = version
        with open(info_path, "w") as f:
            yaml.dump(info, f, default_flow_style=False)
