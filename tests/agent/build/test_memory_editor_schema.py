from lincy.agent import build as build_module
from lincy.core.schema import AgentConfig, AnthropicConfig, OllamaNativeConfig


def test_agent_supports_response_schema_requires_all_fallback_candidates():
    agent_config = AgentConfig(
        llm=OllamaNativeConfig(
            provider="ollama",
            model="qwen3.5:9b",
            thinking={"mode": "toggle", "enabled": False},
        ),
        llm_fallbacks=[
            AnthropicConfig(
                provider="anthropic",
                model="claude-haiku-4-5",
            )
        ],
    )

    assert build_module._agent_supports_response_schema(agent_config) is False
