"""Tests for per-provider reasoning validation via config.validate_reasoning()."""

from pathlib import Path

import pytest
import yaml

from lincy.core import config as config_module


def _write_yaml(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False))


def test_resolve_llm_config_rejects_extra_fields(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "ollama",
            "model": "test-model",
            "unknown_key": "boom",
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    # The error names the profile file, not only the field.
    with pytest.raises(ValueError, match=r"(?s)x\.yaml: .*Extra inputs are not permitted"):
        config_module.resolve_llm_config("llm/x.yaml")


def test_ollama_requires_thinking_config(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "ollama",
            "model": "test-model",
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(ValueError, match="ollama.thinking"):
        config_module.resolve_llm_config("llm/x.yaml")


def test_ollama_accepts_effort_mode_for_non_gpt_oss(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "ollama",
            "model": "test-model",
            "thinking": {"mode": "effort", "effort": "xhigh"},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.resolve_llm_config("llm/x.yaml")

    assert config.thinking.mode == "effort"
    assert config.thinking.effort == "xhigh"


def test_ollama_accepts_max_effort_for_gpt_oss(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "ollama",
            "model": "gpt-oss:20b-cloud",
            "thinking": {"mode": "effort", "effort": "max"},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.resolve_llm_config("llm/x.yaml")

    assert config.thinking.mode == "effort"
    assert config.thinking.effort == "max"


def test_openrouter_rejects_effort_and_max_tokens_together(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "openrouter",
            "model": "provider/model",
            "api_key": "test-key",
            "reasoning": {
                "effort": "high",
                "max_tokens": 2048,
                "supported_efforts": ["low", "medium", "high"],
            },
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(ValueError, match="mutually exclusive"):
        config_module.resolve_llm_config("llm/x.yaml")


def test_openrouter_provider_routing_rejects_empty_order(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "openrouter",
            "model": "anthropic/claude-sonnet-4.6",
            "api_key": "test-key",
            "provider_routing": {"order": []},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(ValueError, match="provider_routing.order must not be empty"):
        config_module.resolve_llm_config("llm/x.yaml")


def test_openrouter_provider_routing_null_is_allowed(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "openrouter",
            "model": "anthropic/claude-sonnet-4.6",
            "api_key": "test-key",
            "provider_routing": None,
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.resolve_llm_config("llm/x.yaml")
    assert config.provider_routing is None


def test_openrouter_provider_routing_accepts_google_vertex(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "openrouter",
            "model": "anthropic/claude-sonnet-4.6",
            "api_key": "test-key",
            "provider_routing": {
                "order": ["google-vertex"],
                "allow_fallbacks": False,
            },
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.resolve_llm_config("llm/x.yaml")
    assert config.provider_routing is not None
    assert config.provider_routing.order == ["google-vertex"]
    assert config.provider_routing.allow_fallbacks is False


def test_openai_validates_reasoning(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "openai" / "profile.yaml",
        {
            "provider": "openai",
            "model": "gpt-4o",
            "api_key": "test-key",
            "reasoning": {"effort": "high"},
            "capabilities": {
                "reasoning": {"supports_toggle": True}
            },
        },
    )
    _write_yaml(
        tmp_path / "basic.yaml",
        {"agents": {"brain": {"llm": "llm/openai/profile.yaml"}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["brain"].llm.reasoning.effort == "high"


def test_anthropic_accepts_native_thinking_and_effort(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "anthropic",
            "model": "claude-sonnet-5",
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": "xhigh"},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.resolve_llm_config("llm/x.yaml")
    assert config.thinking is not None
    assert config.thinking.type == "adaptive"
    assert config.output_config.effort == "xhigh"


def test_anthropic_budget_tokens_requires_enabled_type(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "anthropic",
            "model": "claude-sonnet-5",
            "thinking": {"type": "adaptive", "budget_tokens": 2048},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(Exception):
        config_module.resolve_llm_config("llm/x.yaml")


def test_anthropic_budget_tokens_rejects_below_minimum(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "anthropic",
            "model": "claude-sonnet-5",
            "thinking": {"type": "enabled", "budget_tokens": 512},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(Exception):
        config_module.resolve_llm_config("llm/x.yaml")


@pytest.mark.parametrize("effort", ["xhigh", "max"])
def test_anthropic_rejects_disabled_high_effort_on_opus_5(
    monkeypatch, tmp_path: Path, effort: str
):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "anthropic",
            "model": "claude-opus-5",
            "thinking": {"type": "disabled"},
            "output_config": {"effort": effort},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(ValueError, match="only works at effort high or below"):
        config_module.resolve_llm_config("llm/x.yaml")


def test_anthropic_allows_unknown_model_effort(monkeypatch, tmp_path: Path):
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "anthropic",
            "model": "claude-future-9",
            "output_config": {"effort": "max"},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.resolve_llm_config("llm/x.yaml")
    assert config.output_config.effort == "max"


def test_load_config_site_name_fallback_to_agent_name(monkeypatch, tmp_path: Path):
    """site_name defaults to agent name when null in YAML."""
    _write_yaml(
        tmp_path / "llm" / "or.yaml",
        {"provider": "openrouter", "model": "test/model"},
    )
    _write_yaml(
        tmp_path / "basic.yaml",
        {"agents": {"brain": {"llm": "llm/or.yaml"}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["brain"].llm.site_name == "brain"


def test_load_config_yaml_site_name_preserved(monkeypatch, tmp_path: Path):
    """site_name set in YAML is preserved (no override)."""
    _write_yaml(
        tmp_path / "llm" / "or.yaml",
        {"provider": "openrouter", "model": "test/model", "site_name": "from-yaml"},
    )
    _write_yaml(
        tmp_path / "basic.yaml",
        {"agents": {"brain": {"llm": "llm/or.yaml"}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["brain"].llm.site_name == "from-yaml"


def test_load_config_app_openrouter_site_name_global(monkeypatch, tmp_path: Path):
    """app.openrouter_site_name overrides agent_name fallback for all agents."""
    _write_yaml(
        tmp_path / "llm" / "or.yaml",
        {"provider": "openrouter", "model": "test/model"},
    )
    _write_yaml(
        tmp_path / "basic.yaml",
        {
            "app": {"openrouter_site_name": "MyApp"},
            "agents": {"brain": {"llm": "llm/or.yaml"}},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["brain"].llm.site_name == "MyApp"


def test_load_config_site_url_appends_agent_name(monkeypatch, tmp_path: Path):
    """site_url defaults to per-agent path when set in shared LLM config."""
    _write_yaml(
        tmp_path / "llm" / "or.yaml",
        {
            "provider": "openrouter",
            "model": "test/model",
            "site_url": "https://chat-agent.local",
        },
    )
    _write_yaml(
        tmp_path / "basic.yaml",
        {"agents": {"brain": {"llm": "llm/or.yaml"}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["brain"].llm.site_url == "https://chat-agent.local/brain"


def test_load_config_site_url_preserves_existing_path(monkeypatch, tmp_path: Path):
    """site_url keeps existing path and appends agent segment."""
    _write_yaml(
        tmp_path / "llm" / "or.yaml",
        {
            "provider": "openrouter",
            "model": "test/model",
            "site_url": "https://chat-agent.local/base/",
        },
    )
    _write_yaml(
        tmp_path / "basic.yaml",
        {"agents": {"brain": {"llm": "llm/or.yaml"}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["brain"].llm.site_url == "https://chat-agent.local/base/brain"


def test_openrouter_max_tokens_rejects_zero(monkeypatch, tmp_path: Path):
    """max_tokens=0 should be rejected at config level."""
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {"provider": "openrouter", "model": "test/model", "max_tokens": 0},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(Exception):
        config_module.resolve_llm_config("llm/x.yaml")


def test_openrouter_reasoning_max_tokens_rejects_below_1024(monkeypatch, tmp_path: Path):
    """reasoning.max_tokens below 1024 should be rejected."""
    _write_yaml(
        tmp_path / "llm" / "x.yaml",
        {
            "provider": "openrouter",
            "model": "test/model",
            "reasoning": {"max_tokens": 512},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(Exception):
        config_module.resolve_llm_config("llm/x.yaml")


# --- use_own_vision_ability vision coverage ---


def _write_ollama_profile(path: Path, *, model: str, vision: bool) -> None:
    _write_yaml(
        path,
        {
            "provider": "ollama",
            "model": model,
            "vision": vision,
            "thinking": {"mode": "toggle", "enabled": False},
        },
    )


def test_load_config_allows_vision_gap_in_fallback_when_use_own_vision_ability(
    monkeypatch, tmp_path: Path
):
    """Non-vision fallbacks are allowed; failover already misses content cache."""
    _write_ollama_profile(tmp_path / "llm" / "vision-ok.yaml", model="a", vision=True)
    _write_ollama_profile(tmp_path / "llm" / "no-vision.yaml", model="b", vision=False)
    _write_yaml(
        tmp_path / "basic.yaml",
        {
            "agents": {
                "brain": {
                    "llm": "llm/vision-ok.yaml",
                    "llm_fallbacks": ["llm/no-vision.yaml"],
                    "use_own_vision_ability": True,
                }
            }
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["brain"].use_own_vision_ability is True
    assert config.agents["brain"].llm.get_vision() is True
    assert config.agents["brain"].llm_fallbacks[0].get_vision() is False


def test_load_config_rejects_vision_gap_in_primary_when_use_own_vision_ability(
    monkeypatch, tmp_path: Path
):
    _write_ollama_profile(tmp_path / "llm" / "no-vision.yaml", model="a", vision=False)
    _write_yaml(
        tmp_path / "basic.yaml",
        {
            "agents": {
                "brain": {
                    "llm": "llm/no-vision.yaml",
                    "use_own_vision_ability": True,
                }
            }
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(SystemExit, match="agents.brain.llm.*does not support vision"):
        config_module.load_config("basic.yaml")


def test_load_config_allows_vision_gap_when_use_own_vision_ability_false(
    monkeypatch, tmp_path: Path
):
    _write_ollama_profile(tmp_path / "llm" / "vision-ok.yaml", model="a", vision=True)
    _write_ollama_profile(tmp_path / "llm" / "no-vision.yaml", model="b", vision=False)
    _write_yaml(
        tmp_path / "basic.yaml",
        {
            "agents": {
                "brain": {
                    "llm": "llm/vision-ok.yaml",
                    "llm_fallbacks": ["llm/no-vision.yaml"],
                    "use_own_vision_ability": False,
                }
            }
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["brain"].use_own_vision_ability is False


def test_load_config_accepts_full_vision_coverage_when_use_own_vision_ability(
    monkeypatch, tmp_path: Path
):
    _write_ollama_profile(tmp_path / "llm" / "vision-ok.yaml", model="a", vision=True)
    _write_ollama_profile(tmp_path / "llm" / "vision-ok-2.yaml", model="b", vision=True)
    _write_yaml(
        tmp_path / "basic.yaml",
        {
            "agents": {
                "brain": {
                    "llm": "llm/vision-ok.yaml",
                    "llm_fallbacks": ["llm/vision-ok-2.yaml"],
                    "use_own_vision_ability": True,
                }
            }
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["brain"].use_own_vision_ability is True
    assert config.agents["brain"].llm_fallbacks[0].get_vision() is True


def _write_openai_profile(path: Path, *, audio: bool) -> None:
    _write_yaml(
        path,
        {
            "provider": "openai",
            "model": "gw-model",
            "api_key": "k",
            "capabilities": {
                "vision": True,
                "audio": audio,
                "reasoning": {"supports_toggle": False},
            },
        },
    )


def test_load_config_rejects_audio_agent_without_audio_capable_primary(
    monkeypatch, tmp_path: Path
):
    _write_ollama_profile(tmp_path / "llm" / "brain.yaml", model="b", vision=True)
    _write_openai_profile(tmp_path / "llm" / "text-only.yaml", audio=False)
    _write_yaml(
        tmp_path / "basic.yaml",
        {"agents": {"brain": {"llm": "llm/brain.yaml"}, "audio": {"llm": "llm/text-only.yaml"}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(SystemExit, match="agents.audio.llm .*does not support audio"):
        config_module.load_config("basic.yaml")


def test_load_config_rejects_audio_agent_fallback_without_audio(
    monkeypatch, tmp_path: Path
):
    _write_ollama_profile(tmp_path / "llm" / "brain.yaml", model="b", vision=True)
    _write_openai_profile(tmp_path / "llm" / "audio.yaml", audio=True)
    _write_ollama_profile(tmp_path / "llm" / "no-audio.yaml", model="a", vision=True)
    _write_yaml(
        tmp_path / "basic.yaml",
        {
            "agents": {
                "brain": {"llm": "llm/brain.yaml"},
                "audio": {"llm": "llm/audio.yaml", "llm_fallbacks": ["llm/no-audio.yaml"]},
            }
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(SystemExit, match=r"agents.audio.llm_fallbacks\[0\] .*does not support audio"):
        config_module.load_config("basic.yaml")


def test_load_config_accepts_audio_agent_with_audio_capable_chain(
    monkeypatch, tmp_path: Path
):
    _write_ollama_profile(tmp_path / "llm" / "brain.yaml", model="b", vision=True)
    _write_openai_profile(tmp_path / "llm" / "audio.yaml", audio=True)
    _write_yaml(
        tmp_path / "basic.yaml",
        {"agents": {"brain": {"llm": "llm/brain.yaml"}, "audio": {"llm": "llm/audio.yaml"}}},
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    config = config_module.load_config("basic.yaml")
    assert config.agents["audio"].llm.get_audio() is True


def test_load_config_rejects_discord_auto_read_audio_without_audio_agent(
    monkeypatch, tmp_path: Path
):
    _write_ollama_profile(tmp_path / "llm" / "brain.yaml", model="b", vision=True)
    _write_yaml(
        tmp_path / "basic.yaml",
        {
            "channels": {"discord": {"enabled": True}},
            "agents": {"brain": {"llm": "llm/brain.yaml"}},
        },
    )
    monkeypatch.setattr(config_module, "CFGS_DIR", tmp_path)

    with pytest.raises(SystemExit, match="auto_read_audio is true but agents.audio"):
        config_module.load_config("basic.yaml")


def test_openai_style_configs_reject_top_level_vision():
    """get_vision() reads capabilities.vision; a top-level flag must not be
    accepted and then ignored."""
    from pydantic import ValidationError

    from lincy.core.provider_schema import KanoProxyOpenAIConfig, OpenAIConfig

    for cls, provider in ((OpenAIConfig, "openai"), (KanoProxyOpenAIConfig, "kano_proxy_openai")):
        with pytest.raises(ValidationError, match="capabilities.vision"):
            cls.model_validate({"provider": provider, "model": "m", "vision": True})
        ok = cls.model_validate(
            {
                "provider": provider,
                "model": "m",
                "capabilities": {"vision": True, "reasoning": {"supports_toggle": False}},
            }
        )
        assert ok.get_vision() is True
        # The loader re-validates dumped configs, so the default must round-trip.
        assert cls.model_validate(ok.model_dump()).get_vision() is True
