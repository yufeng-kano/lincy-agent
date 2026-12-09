"""Kernel migrations registry."""

from .base import Migration
from .m0190_sync_prompts_with_code import M0190SyncPromptsWithCode
from .m0191_resync_kernel_with_templates import M0191ResyncKernelWithTemplates
from .m0192_gui_batch_and_worker_browser_prompt import M0192GuiBatchAndWorkerBrowserPrompt
from .m0193_builtin_gmail_triage import M0193BuiltinGmailTriage
from .m0194_brain_prompt_round_cost import M0194BrainPromptRoundCost

# Migrations up to this version were squashed. A kernel older than this has
# no upgrade path and must be re-initialized.
BASELINE_VERSION = "0.87.1"

ALL_MIGRATIONS: list[Migration] = [
    M0190SyncPromptsWithCode(),
    M0191ResyncKernelWithTemplates(),
    M0192GuiBatchAndWorkerBrowserPrompt(),
    M0193BuiltinGmailTriage(),
    M0194BrainPromptRoundCost(),
]
