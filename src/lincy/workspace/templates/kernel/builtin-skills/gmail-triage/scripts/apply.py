"""Apply JOB_DIR/plan.tsv to Gmail in parallel and write JOB_DIR/apply_log.txt.

Usage:
  uv run python apply.py JOB_DIR

Each row acts on its Gmail id: add_labels "TRASH" moves the message to trash,
other labels are added / removed with one modify call, and a row with no
labels is skipped. Idempotent: safe to re-run after errors.
"""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor

# Keep __pycache__ out of the synced kernel skill directory.
sys.dont_write_bytecode = True
from gmail_common import (  # noqa: E402
    PLAN_FIELDS, THREADS, NotFound, gws, job_dir_arg, message_params, read_tsv, split_labels,
)


def apply_row(row: dict) -> str:
    add_labels = split_labels(row["add_labels"])
    remove_labels = split_labels(row["remove_labels"])
    prefix = f"{row['no']}\t{row['gmail_id']}\t{row['action']}"
    params = message_params(row["gmail_id"])
    try:
        if add_labels == ["TRASH"]:
            gws(["gmail", "users", "messages", "trash", "--params", params])
        elif add_labels or remove_labels:
            # Send only non-empty keys: the payload shape proven against Gmail.
            body = {"addLabelIds": add_labels, "removeLabelIds": remove_labels}
            body = json.dumps({key: value for key, value in body.items() if value})
            gws(["gmail", "users", "messages", "modify", "--params", params, "--json", body])
        else:
            return f"{prefix}\tskip"
        return f"{prefix}\tdone"
    except NotFound:
        return f"{prefix}\tnotfound"
    except Exception as e:  # noqa: BLE001 - every failure is logged, then retried by re-running
        return f"{prefix}\tERROR {e}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("job_dir", type=job_dir_arg)
    args = parser.parse_args()

    rows = read_tsv(args.job_dir / "plan.tsv", PLAN_FIELDS)
    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        out = list(pool.map(apply_row, rows))
    (args.job_dir / "apply_log.txt").write_text("\n".join(out) + "\n", encoding="utf-8")
    bad = [line for line in out if line.endswith("notfound") or "\tERROR " in line]
    for line in bad:
        print(line)
    print(f"applied={len(out)} bad={len(bad)}")


if __name__ == "__main__":
    main()
