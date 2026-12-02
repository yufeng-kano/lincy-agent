"""Check every row of JOB_DIR/plan.tsv against Gmail and write JOB_DIR/log.txt.

Usage:
  uv run python verify.py JOB_DIR

A row is ok when the message has every label in add_labels (TRASH included)
and none in remove_labels. The last line of log.txt and of stdout is:
  total=N <action>=<count> ... mismatches=M notfound=K
"""

import argparse
from collections import Counter
import sys
from concurrent.futures import ThreadPoolExecutor

# Keep __pycache__ out of the synced kernel skill directory.
sys.dont_write_bytecode = True
from gmail_common import (  # noqa: E402
    PLAN_FIELDS, THREADS, NotFound, gws, job_dir_arg, message_params, read_tsv, split_labels,
)


def check(row: dict) -> tuple[str, str]:
    prefix = f"{row['no']} | {row['gmail_id']} | {row['action']}"
    try:
        msg = gws(["gmail", "users", "messages", "get", "--params",
                   message_params(row["gmail_id"], format="minimal")])
    except NotFound:
        return "notfound", f"{prefix} | - | notfound"
    except Exception as e:  # noqa: BLE001 - reported as mismatch so the retry rule kicks in
        return "mismatch", f"{prefix} | ERROR {e} | mismatch"
    labels = msg.get("labelIds") or []
    ok = (all(label in labels for label in split_labels(row["add_labels"]))
          and not any(label in labels for label in split_labels(row["remove_labels"])))
    status = "ok" if ok else "mismatch"
    return status, f"{prefix} | [{','.join(labels)}] | {status}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("job_dir", type=job_dir_arg)
    args = parser.parse_args()

    rows = read_tsv(args.job_dir / "plan.tsv", PLAN_FIELDS)
    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        results = list(pool.map(check, rows))

    statuses = Counter(status for status, _ in results)
    actions = Counter(row["action"] for row in rows)
    summary = (
        f"total={len(rows)} "
        + "".join(f"{k}={v} " for k, v in sorted(actions.items()))
        + f"mismatches={statuses['mismatch']} notfound={statuses['notfound']}"
    )
    lines = [line for _, line in results]
    (args.job_dir / "log.txt").write_text("\n".join(lines + [summary]) + "\n", encoding="utf-8")
    for status, line in results:
        if status != "ok":
            print(line)
    print(summary)


if __name__ == "__main__":
    main()
