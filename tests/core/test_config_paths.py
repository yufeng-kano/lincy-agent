from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from lincy.core import config as config_module


def _write_yaml(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False))


def test_resolve_llm_config_accepts_cfgs_prefix(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "openai" / "profile.yaml",
        {
            "provider": "openai",
            "model": "gpt-4o",
            "api_key": "test-key",
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.resolve_llm_config("cfgs/llm/openai/profile.yaml")
    assert config.model == "gpt-4o"


def test_load_config_accepts_cfgs_prefixed_llm_path(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "openai" / "profile.yaml",
        {
            "provider": "openai",
            "model": "gpt-4o",
            "api_key": "test-key",
        },
    )
    _write_yaml(
        tmp_path / "basic.yaml",
        {"agents": {"brain": {"llm": "cfgs/llm/openai/profile.yaml"}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["brain"].llm.model == "gpt-4o"


def test_load_config_resolves_llm_fallback_paths(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "primary.yaml",
        {
            "provider": "openai",
            "model": "gpt-4o",
            "api_key": "primary-key",
        },
    )
    _write_yaml(
        tmp_path / "llm" / "fallback.yaml",
        {
            "provider": "openrouter",
            "model": "anthropic/claude-sonnet-4.6",
            "api_key": "fallback-key",
            "site_url": "https://chat-agent.local",
        },
    )
    _write_yaml(
        tmp_path / "basic.yaml",
        {
            "agents": {
                "brain": {
                    "llm": "llm/primary.yaml",
                    "llm_fallbacks": ["cfgs/llm/fallback.yaml"],
                }
            }
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")

    assert config.agents["brain"].llm.model == "gpt-4o"
    assert len(config.agents["brain"].llm_fallbacks) == 1
    assert config.agents["brain"].llm_fallbacks[0].provider == "openrouter"
    assert config.agents["brain"].llm_fallbacks[0].site_url == (
        "https://chat-agent.local/brain"
    )


def test_resolve_llm_config_reads_ollama_api_key_from_env(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "ollama" / "cloud.yaml",
        {
            "provider": "ollama",
            "model": "gpt-oss:20b-cloud",
            "base_url": "https://ollama.com",
            "api_key_env": "OLLAMA_API_KEY",
            "thinking": {"mode": "effort", "effort": "medium"},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)
    monkeypatch.setattr(config_module, "_dotenv_values", {})
    monkeypatch.setenv("OLLAMA_API_KEY", "env-ollama-key")

    config = config_module.resolve_llm_config("llm/ollama/cloud.yaml")
    assert config.api_key == "env-ollama-key"


def test_repo_agent_config_enables_shell_handoff_rules():
    config = config_module.load_config("agent.yaml", apply_override=False)

    handoff = config.tools.shell.handoff
    assert handoff.enabled is True
    assert [rule.id for rule in handoff.rules] == [
        "auth_browser_url",
        "auth_code_prompt",
        "press_enter_to_continue",
        "interactive_menu_prompt",
    ]


def _write_base_agent_config(tmp_path: Path) -> None:
    _write_yaml(
        tmp_path / "llm" / "openai" / "base.yaml",
        {"provider": "openai", "model": "gpt-4o", "api_key": "k"},
    )
    _write_yaml(
        tmp_path / "llm" / "openai" / "local.yaml",
        {"provider": "openai", "model": "gpt-4o-mini", "api_key": "k"},
    )
    _write_yaml(
        tmp_path / "agent.yaml",
        {
            "app": {"timezone": "UTC+8"},
            "agents": {
                "brain": {
                    "llm": "llm/openai/base.yaml",
                    "llm_fallbacks": ["llm/openai/base.yaml"],
                    "llm_request_timeout": 600,
                }
            },
        },
    )


def test_override_merges_into_agent_config(monkeypatch, tmp_path: Path):
    _write_base_agent_config(tmp_path)
    _write_yaml(
        tmp_path / "agent.override.yaml",
        {"agents": {"brain": {"llm": "llm/openai/local.yaml"}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("agent.yaml")
    brain = config.agents["brain"]
    assert brain.llm.model == "gpt-4o-mini"
    # Untouched sibling keys survive the merge.
    assert brain.llm_request_timeout == 600
    assert [cfg.model for cfg in brain.llm_fallbacks] == ["gpt-4o"]


def test_override_replaces_lists_wholesale(monkeypatch, tmp_path: Path):
    _write_base_agent_config(tmp_path)
    _write_yaml(
        tmp_path / "agent.override.yaml",
        {"agents": {"brain": {"llm_fallbacks": []}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("agent.yaml")
    assert config.agents["brain"].llm_fallbacks == []


def test_override_can_be_disabled(monkeypatch, tmp_path: Path):
    _write_base_agent_config(tmp_path)
    _write_yaml(
        tmp_path / "agent.override.yaml",
        {"agents": {"brain": {"llm": "llm/openai/local.yaml"}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("agent.yaml", apply_override=False)
    assert config.agents["brain"].llm.model == "gpt-4o"


def test_missing_override_is_a_no_op(monkeypatch, tmp_path: Path):
    _write_base_agent_config(tmp_path)
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("agent.yaml")
    assert config.agents["brain"].llm.model == "gpt-4o"


def test_empty_override_is_a_silent_no_op(monkeypatch, tmp_path: Path, caplog):
    _write_base_agent_config(tmp_path)
    (tmp_path / "agent.override.yaml").write_text("")
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("agent.yaml")

    assert config.agents["brain"].llm.model == "gpt-4o"
    assert "Applied agent.override.yaml" not in caplog.text


@pytest.mark.parametrize("payload", [[], False])
def test_falsey_non_mapping_override_raises(monkeypatch, tmp_path: Path, payload):
    _write_base_agent_config(tmp_path)
    _write_yaml(tmp_path / "agent.override.yaml", payload)
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(SystemExit, match="must contain a YAML mapping"):
        config_module.load_config("agent.yaml")


def test_shipped_config_leaves_debug_retention_to_the_default():
    """cfgs/agent.yaml must not pin debug_retention_days, or a short override breaks startup."""
    shipped = Path(__file__).resolve().parents[2] / "cfgs" / "agent.yaml"
    raw = yaml.safe_load(shipped.read_text(encoding="utf-8"))
    assert "debug_retention_days" not in raw["maintenance"]["session_file_cleanup"]


def test_unknown_override_key_still_fails_loudly(monkeypatch, tmp_path: Path):
    _write_base_agent_config(tmp_path)
    _write_yaml(
        tmp_path / "agent.override.yaml",
        {"agents": {"brain": {"stagd_planning": {"enabled": True}}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(ValidationError, match="stagd_planning"):
        config_module.load_config("agent.yaml")


@pytest.mark.parametrize(
    ("agent", "provider", "model", "fallbacks"),
    [
        ("brain", "kano_proxy", "brain-agent", [("anthropic", "claude-opus-5")]),
        ("worker", "kano_proxy", "worker-agent", [("anthropic", "claude-opus-5")]),
        ("memory_editor", "kano_proxy", "memory-editor-agent", [("anthropic", "claude-haiku-4-5-20251001")]),
        ("recall", "kano_proxy", "recall-agent", []),
    ],
)
def test_repo_agent_config_pins_agent_models(agent, provider, model, fallbacks):
    # The checked-in agent.yaml, without the local override; nothing here
    # resolves or touches agent_os_dir.
    config = config_module.load_config("agent.yaml", apply_override=False)

    agent_config = config.agents[agent]
    assert (agent_config.llm.provider, agent_config.llm.model) == (provider, model)
    assert [(cfg.provider, cfg.model) for cfg in agent_config.llm_fallbacks] == fallbacks
