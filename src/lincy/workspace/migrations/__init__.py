"""Kernel migrations registry."""

from .base import Migration
from .m0190_remove_unused_prompt_files import M0190RemoveUnusedPromptFiles

# Migrations up to this version were squashed. A kernel older than this has
# no upgrade path and must be re-initialized.
BASELINE_VERSION = "0.87.1"

ALL_MIGRATIONS: list[Migration] = [
    M0190RemoveUnusedPromptFiles(),
]
