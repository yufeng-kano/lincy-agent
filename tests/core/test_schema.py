"""Tests for config schema validators."""

import pytest
from pydantic import ValidationError

from lincy.core.schema import AgentConfig, AppConfig


def _ollama_llm() -> dict[str, object]:
    return {
        "provider": "ollama",
        "model": "test-model",
        "thinking": {"mode": "toggle", "enabled": False},
    }


def test_debug_retention_follows_short_retention_and_is_capped():
    short = AppConfig.model_validate(
        {
            "maintenance": {"session_file_cleanup": {"retention_days": 3}},
            "agents": {"brain": {"llm": _ollama_llm()}},
        }
    )
    assert short.maintenance.session_file_cleanup.debug_retention_days == 3

    with pytest.raises(ValidationError):
        AppConfig.model_validate(
            {
                "maintenance": {"session_file_cleanup": {"retention_days": 3, "debug_retention_days": 7}},
                "agents": {"brain": {"llm": _ollama_llm()}},
            }
        )


def test_shell_handoff_rule_requires_matcher():
    with pytest.raises(ValidationError):
        AppConfig.model_validate(
            {
                "tools": {
                    "shell": {
                        "handoff": {
                            "enabled": True,
                            "rules": [
                                {
                                    "id": "empty",
                                    "outcome": "waiting_user_input",
                                }
                            ],
                        }
                    }
                },
                "agents": {
                    "brain": {
                        "llm": _ollama_llm(),
                    }
                },
            }
        )


def test_shell_handoff_rule_rejects_invalid_regex():
    with pytest.raises(ValidationError):
        AppConfig.model_validate(
            {
                "tools": {
                    "shell": {
                        "handoff": {
                            "enabled": True,
                            "rules": [
                                {
                                    "id": "broken",
                                    "outcome": "waiting_external_action",
                                    "any_text": ["("],
                                }
                            ],
                        }
                    }
                },
                "agents": {
                    "brain": {
                        "llm": _ollama_llm(),
                    }
                },
            }
        )


@pytest.mark.parametrize("field", ["max_value_chars", "max_notes"])
def test_agent_note_tool_config_rejects_non_positive_values(field: str):
    with pytest.raises(ValidationError):
        AppConfig.model_validate(
            {
                "tools": {
                    "agent_note": {
                        field: 0,
                    }
                },
                "agents": {
                    "brain": {
                        "llm": _ollama_llm(),
                    }
                },
            }
        )


def test_discord_channel_config_validates_ranges():
    with pytest.raises(ValidationError):
        AppConfig.model_validate(
            {
                "channels": {
                    "discord": {
                        "send_delay_min": 5,
                        "send_delay_max": 1,
                    }
                },
                "agents": {
                    "brain": {
                        "llm": _ollama_llm(),
                    }
                },
            }
        )
    with pytest.raises(ValidationError):
        AppConfig.model_validate(
            {
                "channels": {
                    "discord": {
                        "dm_debounce_seconds": 200,
                        "dm_max_wait_seconds": 100,
                    }
                },
                "agents": {
                    "brain": {
                        "llm": _ollama_llm(),
                    }
                },
            }
        )
    with pytest.raises(ValidationError):
        AppConfig.model_validate(
            {
                "channels": {
                    "discord": {
                        "debounce_seconds": 20,
                        "max_wait_seconds": 10,
                    }
                },
                "agents": {
                    "brain": {
                        "llm": _ollama_llm(),
                    }
                },
            }
        )


def test_discord_listen_channels_reject_from_contacts():
    from lincy.core.schema import DiscordChannelConfig

    DiscordChannelConfig(listen_channels=[{"channel_id": "1", "filter": "all"}])
    with pytest.raises(ValidationError):
        DiscordChannelConfig(listen_channels=[{"channel_id": "1", "filter": "from_contacts"}])
    with pytest.raises(ValidationError):
        DiscordChannelConfig(listen_channels=[{"channel_id": "1", "filter": "mute"}])


@pytest.mark.parametrize("value", ["UTC+8", "UTC+08:00", "Asia/Taipei"])
def test_app_config_accepts_timezone_formats(value: str):
    config = AppConfig.model_validate(
        {
            "app": {"timezone": value},
            "agents": {
                "brain": {
                    "llm": _ollama_llm(),
                }
            },
        }
    )
    assert config.app.timezone == value


@pytest.mark.parametrize("value", ["UTC+25", "Taipei", "UTC+8:99"])
def test_app_config_rejects_invalid_timezone(value: str):
    with pytest.raises(ValidationError):
        AppConfig.model_validate(
            {
                "app": {"timezone": value},
                "agents": {
                    "brain": {
                        "llm": _ollama_llm(),
                    }
                },
            }
        )


def test_worker_notes_config_rejects_max_chars_at_or_above_threshold():
    with pytest.raises(ValidationError, match="max_chars"):
        AgentConfig.model_validate(
            {"llm": _ollama_llm(), "notes": {"compress_threshold_chars": 1000, "max_chars": 1000}}
        )


@pytest.mark.parametrize(
    "path", ["memory/notes.md", "Memory/x.md", "/tmp/notes.md", "../notes.md"]
)
def test_worker_notes_config_rejects_paths_outside_workspace_or_in_memory(path):
    with pytest.raises(ValidationError, match="notes.path"):
        AgentConfig.model_validate({"llm": _ollama_llm(), "notes": {"path": path}})
