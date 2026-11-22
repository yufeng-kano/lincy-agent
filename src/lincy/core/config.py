import logging
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import yaml
from dotenv import dotenv_values
from pydantic import TypeAdapter, ValidationError

from .provider_schema import LLMConfig, OpenRouterConfig
from .schema import AppConfig

_dotenv_values = dotenv_values()

CFGS_DIR = Path(__file__).parent.parent.parent.parent / "cfgs"

logger = logging.getLogger(__name__)


def _load_yaml(path: Path) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def _resolve_api_key(config: LLMConfig) -> LLMConfig:
    """Resolve api_key from environment variable if api_key_env is set."""
    if config.api_key_env is None:
        return config

    api_key = _dotenv_values.get(config.api_key_env) or os.getenv(config.api_key_env)
    return config.model_copy(update={"api_key": api_key, "api_key_env": None})


def _derive_agent_site_url(base_url: str, agent_name: str) -> str:
    """Append agent path for per-agent OpenRouter attribution."""
    base = base_url.strip()
    if not base:
        return agent_name

    parts = urlsplit(base)
    if parts.scheme and parts.netloc:
        path = parts.path.rstrip("/")
        new_path = f"{path}/{agent_name}" if path else f"/{agent_name}"
        return urlunsplit(
            (parts.scheme, parts.netloc, new_path, parts.query, parts.fragment)
        )

    trimmed = base.rstrip("/")
    if not trimmed:
        return agent_name
    return f"{trimmed}/{agent_name}"


def _resolve_cfg_relative_path(config_path: str) -> Path:
    """Resolve config path under CFGS_DIR.

    Accepts both paths relative to cfgs/ (e.g. ``llm/x.yaml``) and paths
    copied from the repo root with a leading ``cfgs/`` segment.
    """
    relative = Path(config_path)
    if relative.parts[:1] == ("cfgs",):
        relative = Path(*relative.parts[1:])
    return CFGS_DIR / relative


def _merge_override(base: dict, override: dict, *, prefix: str = "") -> list[str]:
    """Deep-merge ``override`` into ``base`` in place; return overridden paths.

    Only dicts merge recursively. Lists and scalars replace wholesale, because
    element-level merging of things like ``llm_fallbacks`` has no predictable
    semantics -- write the full list (or ``[]``) to change it.
    """
    applied: list[str] = []
    for key, value in override.items():
        path = f"{prefix}{key}"
        current = base.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            applied.extend(_merge_override(current, value, prefix=f"{path}."))
            continue
        base[key] = value
        applied.append(path)
    return applied


def load_raw_agent_config(
    config_path: str = "agent.yaml",
    *,
    apply_override: bool = True,
) -> dict:
    """Read the agent config as a raw dict, merging its local override file.

    All agent.yaml readers go through here so the agent, the web dashboard and
    the CLI client commands never disagree about values such as ``app.agent_os_dir``.
    """
    full_path = _resolve_cfg_relative_path(config_path)
    raw = _load_yaml(full_path) or {}

    if not apply_override:
        return raw

    override_path = full_path.with_name(f"{full_path.stem}.override.yaml")
    if not override_path.exists():
        return raw

    override = _load_yaml(override_path)
    if override is None:
        return raw
    if not isinstance(override, dict):
        raise SystemExit(f"Config error: {override_path} must contain a YAML mapping")

    applied = _merge_override(raw, override)
    if applied:
        logger.info("Applied %s: %s", override_path.name, ", ".join(sorted(applied)))
    return raw


def resolve_llm_config(llm_path: str) -> LLMConfig:
    """Load and validate LLM config from path relative to cfgs/."""
    full_path = _resolve_cfg_relative_path(llm_path)
    raw = _load_yaml(full_path)

    adapter = TypeAdapter(LLMConfig)
    try:
        config = adapter.validate_python(raw)
    except ValidationError as exc:
        # The pydantic message names the field but not which profile file.
        raise ValueError(f"{full_path}: {exc}") from exc
    config = config.validate_reasoning(source_path=full_path)
    return _resolve_api_key(config)


def _apply_agent_openrouter_defaults(
    config: LLMConfig,
    *,
    raw_root: dict,
    agent_name: str,
) -> LLMConfig:
    if not isinstance(config, OpenRouterConfig):
        return config

    app_site_name = raw_root.get("app", {}).get(
        "openrouter_site_name",
    )

    site_name = config.site_name
    if site_name is None:
        site_name = app_site_name or agent_name

    site_url = config.site_url
    if site_url is not None:
        site_url = _derive_agent_site_url(site_url, agent_name)

    return config.model_copy(
        update={"site_name": site_name, "site_url": site_url}
    )


def _resolve_agent_llm_reference(
    raw_value: object,
    *,
    raw_root: dict,
    agent_name: str,
    field_path: str,
) -> object:
    if not isinstance(raw_value, str):
        return raw_value

    try:
        config = resolve_llm_config(raw_value)
    except FileNotFoundError:
        raise SystemExit(
            f"Config error: {field_path} references '{raw_value}' which does not exist"
        )

    config = _apply_agent_openrouter_defaults(
        config,
        raw_root=raw_root,
        agent_name=agent_name,
    )
    return config.model_dump()


def load_config(
    config_path: str = "agent.yaml",
    *,
    apply_override: bool = True,
) -> AppConfig:
    """Load and validate main config."""
    # Merge before resolving LLM references, while `llm` fields are still
    # plain path strings on both sides.
    raw = load_raw_agent_config(config_path, apply_override=apply_override)

    # Resolve LLM config paths to actual configs
    if "agents" in raw:
        for agent_name, agent_config in raw["agents"].items():
            if not isinstance(agent_config, dict):
                continue
            if "llm" in agent_config:
                agent_config["llm"] = _resolve_agent_llm_reference(
                    agent_config["llm"],
                    raw_root=raw,
                    agent_name=agent_name,
                    field_path=f"agents.{agent_name}.llm",
                )
            raw_fallbacks = agent_config.get("llm_fallbacks")
            if isinstance(raw_fallbacks, list):
                agent_config["llm_fallbacks"] = [
                    _resolve_agent_llm_reference(
                        item,
                        raw_root=raw,
                        agent_name=agent_name,
                        field_path=f"agents.{agent_name}.llm_fallbacks[{index}]",
                    )
                    for index, item in enumerate(raw_fallbacks)
                ]

    config = AppConfig.model_validate(raw)
    _validate_vision_coverage(config)
    _validate_audio_agent(config)
    return config


def _validate_vision_coverage(config: AppConfig) -> None:
    """Fail fast when the primary LLM cannot see images but the agent is
    configured to read them itself.

    Fallbacks are not checked. With ``use_own_vision_ability=true``, each
    failover candidate is handled on its own: vision-capable models keep own
    vision; non-vision models are treated like ``use_own_vision_ability=false``
    (sub-agent path). Failover already misses content cache, so mixed chains
    are allowed.
    """
    for agent_name, agent_config in config.agents.items():
        if not agent_config.use_own_vision_ability:
            continue
        model = agent_config.llm
        if not model.get_vision():
            raise SystemExit(
                f"Config error: agents.{agent_name}.llm "
                f"(provider={model.provider}, model={model.model}) does not "
                f"support vision, but agents.{agent_name}.use_own_vision_ability "
                "is true"
            )


def _validate_audio_agent(config: AppConfig) -> None:
    """Fail fast when the audio sub-agent's primary LLM cannot take audio.

    Every candidate in its chain is checked: the audio agent exists only to
    listen, so a candidate that cannot carry audio parts can never serve it.
    """
    agent_config = config.agents.get("audio")
    if agent_config is None or not agent_config.enabled:
        discord = config.channels.discord
        if discord.enabled and discord.auto_read_audio:
            raise SystemExit(
                "Config error: channels.discord.auto_read_audio is true but "
                "agents.audio is missing or disabled; the brain would be told "
                "to call read_audio_by_subagent, which is not registered"
            )
        return
    for index, model in enumerate([agent_config.llm, *agent_config.llm_fallbacks]):
        if model.get_audio():
            continue
        field = "llm" if index == 0 else f"llm_fallbacks[{index - 1}]"
        raise SystemExit(
            f"Config error: agents.audio.{field} "
            f"(provider={model.provider}, model={model.model}) does not "
            "support audio input"
        )

