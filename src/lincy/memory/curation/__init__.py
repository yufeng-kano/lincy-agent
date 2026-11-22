"""Memory file curation: deterministic scaffolding + worker-driven execution.

Queue, budget rules, and archive-snapshot handling here are pure filesystem
bookkeeping with no LLM calls -- they are the zero-loss guarantee described
in docs/dev/memory-curation.md. The actual rewrite/split of an over-budget
file is produced by the worker subagent (worker_dispatch.py); there is no
dedicated curator agent anymore.
"""

from .scan import scan_over_budget_files
from .worker_dispatch import curate_queue_via_worker

__all__ = [
    "scan_over_budget_files",
    "curate_queue_via_worker",
]
