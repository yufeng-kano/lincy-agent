"""Every checked-in LLM profile must resolve against the current schema.

Guards against schema refactors silently breaking cfgs/llm/* (e.g. a field
removed from a capabilities model while strict validation stays on).
"""

from pathlib import Path

import pytest

from lincy.core.config import resolve_llm_config

_CFGS_DIR = Path(__file__).resolve().parents[2] / "cfgs"

_PROFILES = sorted(
    str(path.relative_to(_CFGS_DIR))
    for path in (_CFGS_DIR / "llm").rglob("*.yaml")
)


@pytest.mark.parametrize("rel_path", _PROFILES)
def test_llm_profile_resolves(rel_path: str):
    resolve_llm_config(rel_path)
