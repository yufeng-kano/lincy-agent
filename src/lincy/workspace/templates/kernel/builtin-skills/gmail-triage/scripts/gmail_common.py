"""Shared helpers for the gmail-triage scripts (stdlib only).

The scripts run as `uv run python <script> <job_dir>`, so this module is
importable because Python puts the script directory on sys.path.
"""

import csv
import json
import subprocess
import sys
from pathlib import Path

GWS_TIMEOUT_SECONDS = 60
THREADS = 8  # keeps one batch well under the 180 s shell timeout

MESSAGES_FIELDS = ["no", "message_id", "gmail_id", "date", "from", "subject", "labels", "body"]
PLAN_FIELDS = ["no", "message_id", "gmail_id", "action", "add_labels", "remove_labels", "note"]


class NotFound(Exception):
    """Gmail answered 404 for the requested message."""


def gws(args: list[str]) -> dict:
    result = subprocess.run(
        ["gws", *args], capture_output=True, text=True, timeout=GWS_TIMEOUT_SECONDS,
    )
    out = result.stdout.strip()
    if result.returncode != 0:
        # gws prints API errors as JSON on stdout with a non-zero exit code.
        try:
            code = json.loads(out).get("error", {}).get("code")
        except (json.JSONDecodeError, AttributeError):
            code = None
        if code == 404:
            raise NotFound(out)
        raise RuntimeError(result.stderr.strip() or out or f"gws exit {result.returncode}")
    return json.loads(out) if out else {}


def message_params(gmail_id: str, **extra: str) -> str:
    return json.dumps({"userId": "me", "id": gmail_id, **extra})


def job_dir_arg(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        sys.exit(f"job_dir must be an absolute path, got: {value}")
    return path


def read_tsv(path: Path, fields: list[str]) -> list[dict]:
    if not path.exists():
        sys.exit(f"missing {path}")
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        if reader.fieldnames != fields:
            sys.exit(f"{path.name}: expected header {fields}, got {reader.fieldnames}")
        return list(reader)


def write_tsv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def split_labels(value: str) -> list[str]:
    return [label for label in value.split(",") if label]
