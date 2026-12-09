"""Deploy the brain prompt with the measured per-round prompt size.

The tool-call efficiency section still quoted the size from when it was
written. The figure is the model's only basis for weighing one more round
against delegating or batching, so it has to match what is actually sent.
"""

from pathlib import Path
import shutil

from .base import Migration

_PROMPT = "agents/brain/prompts/system.md"


class M0194BrainPromptRoundCost(Migration):
    """Copy the brain system prompt."""

    version = "0.89.1"
    summary = (
        "brain prompt「工具呼叫效率」一節的成本說明更新為實測值："
        "每一輪回應重送的 prompt 中位數約 24 萬 tokens（原文寫約 100k），"
        "其中約 97% 為快取讀取；計算單位是「輪」，同一輪平行發出的多個工具呼叫只算一輪。"
        "規則本身沒有改變，你不需要做任何事。"
    )

    def upgrade(self, kernel_dir: Path, templates_dir: Path) -> None:
        dst = kernel_dir / _PROMPT
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(templates_dir / _PROMPT, dst)
