"""Tests for the kernel migration framework."""

from importlib import resources
from pathlib import Path

import pytest
import yaml

from lincy.workspace import migrator as migrator_module
from lincy.workspace.migrations import ALL_MIGRATIONS, BASELINE_VERSION
from lincy.workspace.migrations.base import Migration
from lincy.workspace.migrator import (
    KERNEL_VERSION,
    MigrationResult,
    Migrator,
    UnsupportedKernelVersion,
    _parse_version,
)


class StubMigration(Migration):
    """Test migration that creates a marker file."""

    def __init__(self, version: str, summary: str = ""):
        self.version = version
        self.summary = summary

    def upgrade(self, kernel_dir: Path, templates_dir: Path) -> None:
        (kernel_dir / f"migrated-{self.version}").touch()


def test_parse_version_compares_numerically():
    """0.1.10 > 0.1.9 must hold (string comparison would fail)."""
    assert _parse_version("0.1.10") > _parse_version("0.1.9")


class TestKernelVersion:
    def test_derived_from_migrations(self):
        assert KERNEL_VERSION == (ALL_MIGRATIONS[-1].version if ALL_MIGRATIONS else BASELINE_VERSION)

    def test_registry_is_ordered_and_above_baseline(self):
        versions = [_parse_version(m.version) for m in ALL_MIGRATIONS]
        assert versions == sorted(versions)
        assert all(v > _parse_version(BASELINE_VERSION) for v in versions)

    def test_matches_template_kernel_info_version(self):
        """Template kernel/info.yaml version must stay in sync with migrations."""
        templates_dir = Path(str(resources.files("lincy.workspace"))) / "templates"
        info = yaml.safe_load((templates_dir / "kernel" / "info.yaml").read_text())
        assert info["version"] == KERNEL_VERSION


class TestMigrator:
    @pytest.fixture
    def kernel_dir(self, tmp_path: Path) -> Path:
        d = tmp_path / "kernel"
        d.mkdir()
        return d

    @pytest.fixture
    def migrator(self, kernel_dir: Path, tmp_path: Path, monkeypatch) -> Migrator:
        monkeypatch.setattr(migrator_module, "BASELINE_VERSION", "1.0.0")
        monkeypatch.setattr(
            migrator_module,
            "ALL_MIGRATIONS",
            [StubMigration("1.1.0", "first"), StubMigration("1.2.0", "second")],
        )
        return Migrator(kernel_dir, tmp_path / "templates")

    @staticmethod
    def _write_info(kernel_dir: Path, info: dict) -> None:
        info_path = kernel_dir / "info.yaml"
        info_path.write_text(yaml.safe_dump(info))

    def test_get_current_version(self, kernel_dir, migrator):
        self._write_info(kernel_dir, dict(version="1.2.3"))
        assert migrator.get_current_version() == "1.2.3"

    def test_pending_selects_only_newer_migrations(self, kernel_dir, migrator):
        self._write_info(kernel_dir, dict(version="1.1.0"))
        pending = migrator.get_pending_migrations()
        assert [m.version for m in pending] == ["1.2.0"]

    def test_nothing_pending_at_latest(self, kernel_dir, migrator):
        self._write_info(kernel_dir, dict(version="1.2.0"))
        assert migrator.needs_migration() is False

    def test_below_baseline_fails_fast(self, kernel_dir, migrator):
        self._write_info(kernel_dir, dict(version="0.9.9"))
        with pytest.raises(UnsupportedKernelVersion, match="baseline 1.0.0"):
            migrator.needs_migration()

    def test_missing_info_counts_as_below_baseline(self, migrator):
        with pytest.raises(UnsupportedKernelVersion):
            migrator.get_pending_migrations()

    def test_run_migrations_applies_in_order_and_updates_version(self, kernel_dir, migrator):
        self._write_info(kernel_dir, dict(version="1.0.0", custom="keep-me"))

        result = migrator.run_migrations()

        assert result.applied_versions == ["1.1.0", "1.2.0"]
        assert result.summaries == ["first", "second"]
        assert result.old_version == "1.0.0"
        assert result.new_version == "1.2.0"
        assert (kernel_dir / "migrated-1.1.0").exists()
        assert (kernel_dir / "migrated-1.2.0").exists()
        info = yaml.safe_load((kernel_dir / "info.yaml").read_text())
        assert info == dict(version="1.2.0", custom="keep-me")
        assert migrator.needs_migration() is False

    def test_run_migrations_none_pending(self, kernel_dir, migrator):
        self._write_info(kernel_dir, dict(version="1.2.0"))
        result = migrator.run_migrations()
        assert not result.upgraded
        assert result.format_startup_message() == ""


def test_format_startup_message():
    result = MigrationResult(
        applied_versions=["1.1.0", "1.2.0"],
        summaries=["first", "second"],
        old_version="1.0.0",
        new_version="1.2.0",
    )
    assert result.format_startup_message() == (
        "[STARTUP after upgrade]\n"
        "version: 1.0.0 -> 1.2.0\n"
        "changes:\n"
        "- first\n"
        "- second"
    )
