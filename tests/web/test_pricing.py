from __future__ import annotations

import pytest

from lincy.web.pricing import (
    ModelPricing,
    compute_request_cost,
    resolve_model_key,
)


_RATE = ModelPricing(input_cost_per_token=1e-06, output_cost_per_token=2e-06)


@pytest.mark.parametrize(
    ("served_upstream", "table_keys", "expected"),
    [
        ("claude-code/claude-opus-5-5", ["claude-opus-5-5"], "claude-opus-5-5"),
        ("ant-official/claude-haiku-5-5", ["claude-haiku-5-5"], "claude-haiku-5-5"),
        ("claude-code/claude-opus-5-5[1m]", ["claude-opus-5-5"], "claude-opus-5-5"),
        ("antigravity/gemini-3.8-flash-high", ["gemini-3.8-flash"], "gemini-3.8-flash"),
        ("antigravity/gemini-4-argon-medium", ["gemini/gemini-4-argon"], "gemini/gemini-4-argon"),
        ("antigravity/gemini-3.8-flash-thinking-low", ["gemini-3.8-flash"], "gemini-3.8-flash"),
        ("antigravity/gemini-4-argon", ["gemini-4-argon-preview"], "gemini-4-argon-preview"),
        ("codex/gpt-6-sol", ["openai/gpt-6-sol"], "openai/gpt-6-sol"),
        ("mygw/vendor/claude-sonnet-5-5", ["claude-sonnet-5-5"], "claude-sonnet-5-5"),
        # The effort fold is Gemini-only: a non-Gemini `-high` is never priced as its base.
        ("codex/gpt-6-sol-high", ["gpt-6-sol"], None),
        ("openrouter/x-ai/grok-4.5", ["openrouter/x-ai/grok-4.5"], "openrouter/x-ai/grok-4.5"),
        ("openrouter/x-ai/grok-4.5", ["grok-4.5"], None),
    ],
)
def test_served_upstream_resolves_like_kano_proxy(served_upstream, table_keys, expected):
    pricing = {key: _RATE for key in table_keys}

    assert resolve_model_key("brain-agent", pricing, served_upstream=served_upstream) == expected


def test_unpriced_upstream_does_not_fall_back_to_the_profile_model():
    pricing = {"brain-agent": _RATE}

    assert resolve_model_key("brain-agent", pricing, served_upstream="claude-code/claude-opus-9") is None


def test_profile_model_prices_records_without_an_upstream():
    pricing = {"claude-opus-5": _RATE}

    assert resolve_model_key("claude-opus-5", pricing) == "claude-opus-5"
    assert resolve_model_key("brain-agent", pricing) is None


def test_cache_tokens_fall_back_to_the_input_rate_without_a_cache_price():
    cost = compute_request_cost(
        _RATE,
        prompt_tokens=1000,
        completion_tokens=100,
        cache_read_tokens=300,
        cache_write_tokens=200,
    )

    assert cost == pytest.approx(1000 * 1e-06 + 100 * 2e-06)
